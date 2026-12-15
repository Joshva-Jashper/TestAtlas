import asyncio
import base64
import copy
import io
import tarfile

import httpx
import pytest
from test_execution import bundle_for
from test_preflight_backend import request_for
from test_preflight_service import FixtureBackend, make_plan

from testatlas.sandbox.private_source import PrivateGitHubSource, object_sha
from testatlas.sandbox.source import SourceRejected
from testatlas.services.execution import ExecutionService
from testatlas.services.preflight import PreflightBusy, PreflightService, WorkerPolicy
from testatlas.services.private_github import PrivateGitHubAccess
from testatlas.services.run_store import RunPlanStore

TOKEN = "github_pat_" + "p" * 70


def private_plan():
    return make_plan().model_copy(update={"repository_access": "private"})


def access():
    return PrivateGitHubAccess(github_token=TOKEN, allow_private_source=True)


def git_fixture(plan, files=None):
    files = files or {"package.json": b"{}", "src/app.js": b'console.log("hello")'}
    entries, blobs, directories = [], {}, {""}
    for path, content in files.items():
        parent = path.rpartition("/")[0]
        while parent:
            directories.add(parent)
            parent = parent.rpartition("/")[0]
        sha = object_sha("blob", content)
        entries.append(dict(path=path, mode="100644", type="blob", sha=sha, size=len(content)))
        blobs[sha] = dict(
            sha=sha,
            size=len(content),
            encoding="base64",
            content=base64.b64encode(content).decode(),
        )
    roots = {}
    for directory in sorted(directories, key=lambda p: p.count("/") + bool(p), reverse=True):
        children = [e for e in entries if e["path"].rpartition("/")[0] == directory]
        children.sort(
            key=lambda e: (
                e["path"].rsplit("/", 1)[-1].encode() + (b"/" if e["type"] == "tree" else b"")
            )
        )
        body = b"".join(
            e["mode"].lstrip("0").encode()
            + b" "
            + e["path"].rsplit("/", 1)[-1].encode()
            + b"\0"
            + bytes.fromhex(e["sha"])
            for e in children
        )
        roots[directory] = object_sha("tree", body)
        if directory:
            entries.append(dict(path=directory, type="tree", mode="040000", sha=roots[directory]))
    data = {
        "commit": {"sha": plan.inventory.commit_sha, "tree": {"sha": roots[""]}},
        "tree": {"sha": roots[""], "truncated": False, "tree": entries},
        "blobs": blobs,
    }
    calls = []

    def handle(request):
        calls.append(request)
        assert request.url.host == "api.github.com"
        assert request.headers["authorization"] == "Bearer " + TOKEN
        assert request.url.path.startswith("/repos/" + plan.inventory.repository + "/git/")
        if "status" in data:
            return httpx.Response(
                data["status"], headers={"Location": "https://outside.example/"}, text=TOKEN
            )
        kind, sha = request.url.path.split("/")[-2:]
        payload = (
            data["blobs"][sha]
            if kind == "blobs"
            else data["commit" if kind == "commits" else "tree"]
        )
        return httpx.Response(200, json=payload)

    return data, calls, httpx.MockTransport(handle)


@pytest.mark.asyncio
async def test_checkout_is_bound_one_shot_and_normalized():
    plan = private_plan()
    data, calls, transport = git_fixture(plan)
    source = PrivateGitHubSource(plan, access(), transport=transport)
    request = request_for()
    snapshot = await source.fetch(request)
    assert source._access is None and not source.matches(plan)
    assert snapshot.repository == request.repository and snapshot.commit_sha == request.commit_sha
    assert TOKEN.encode() not in snapshot.tar_bytes
    with tarfile.open(fileobj=io.BytesIO(snapshot.tar_bytes)) as archive:
        assert archive.getnames() == ["package.json", "src/app.js"]
        assert all(m.uid == request.security.run_uid and m.mode == 0o644 for m in archive)
        assert archive.extractfile("src/app.js").read() == b'console.log("hello")'
    assert len(calls) == 4
    with pytest.raises(SourceRejected, match="binding"):
        await source.fetch(request)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "failure",
    [
        "commit",
        "truncated",
        "path",
        "mode",
        "sha",
        "size",
        "blob",
        "encoding",
        "echo",
        "orphan",
        "duplicate",
        "tree_hash",
        "tree_type",
        "404",
        "401",
        "302",
        "429",
    ],
)
async def test_private_checkout_rejects_unverifiable_source(failure):
    plan = private_plan()
    data, calls, transport = git_fixture(plan)
    entries = data["tree"]["tree"]
    blob = next(iter(data["blobs"].values()))
    if failure == "commit":
        data["commit"]["sha"] = "b" * 40
    elif failure == "truncated":
        data["tree"]["truncated"] = True
    elif failure == "path":
        entries[0]["path"] = "../escape"
    elif failure == "mode":
        entries[0]["mode"] = "120000"
    elif failure == "sha":
        entries[0]["sha"] = "bad"
    elif failure == "size":
        entries[0]["size"] = 2 * 1024**2 + 1
    elif failure == "blob":
        blob["content"] = base64.b64encode(b"tampered").decode()
    elif failure == "encoding":
        blob["encoding"] = "utf-8"
    elif failure == "echo":
        blob["content"] = base64.b64encode(TOKEN.encode()).decode()
    elif failure == "orphan":
        entries[:] = [e for e in entries if e["type"] != "tree"]
    elif failure == "duplicate":
        entries.append(copy.copy(entries[0]))
    elif failure == "tree_hash":
        entries[0]["path"] = "renamed.json"
    elif failure == "tree_type":
        entries.append(None)
    else:
        data["status"] = int(failure)
    source = PrivateGitHubSource(plan, access(), transport=transport)
    with pytest.raises(SourceRejected):
        await source.fetch(request_for())
    assert source._access is None
    assert all(c.url.host == "api.github.com" for c in calls)


@pytest.mark.asyncio
@pytest.mark.parametrize("execute", [False, True])
async def test_private_service_uses_source_then_releases_credential(tmp_path, execute):
    plan = private_plan()
    data, calls, transport = git_fixture(plan)
    source = PrivateGitHubSource(plan, access(), transport=transport)
    request = request_for()

    class Backend(FixtureBackend):
        async def execute(self, request, snapshot, plan, phase):
            assert source._access is None and TOKEN.encode() not in snapshot.tar_bytes
            return bundle_for(plan, attempt_id=request.run_id)

        async def prepare(self, request, snapshot, phase):
            assert source._access is None and TOKEN.encode() not in snapshot.tar_bytes
            await super().prepare(request, snapshot, phase)

    store = RunPlanStore(tmp_path / "runs.sqlite3")
    service = (ExecutionService if execute else PreflightService)(
        store, backend=Backend(), policy=WorkerPolicy(request.security, request.limits)
    )
    store.save(plan)
    await service.start(plan, private_source=source)
    await service.tasks[plan.run_id]
    result = (store.latest_execution if execute else store.latest_preflight)(plan.run_id)
    assert result.status == ("succeeded" if execute else "ready")
    assert result.cleanup_confirmed and source._access is None
    assert TOKEN not in result.model_dump_json()
    assert TOKEN.encode() not in store.path.read_bytes()
    await service.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("execute", [False, True])
async def test_rejected_or_unconfigured_start_discards_private_access(tmp_path, execute):
    plan = private_plan()
    service = (ExecutionService if execute else PreflightService)(
        RunPlanStore(tmp_path / "runs.db")
    )
    source = PrivateGitHubSource(plan, access())
    with pytest.raises(PreflightBusy):
        await service.start(make_plan(), private_source=source)
    assert source._access is None
    source = PrivateGitHubSource(plan, access())
    await service.start(plan, private_source=source)
    await service.tasks[plan.run_id]
    assert source._access is None
    await service.close()


@pytest.mark.asyncio
async def test_checkout_cancellation_drops_access_and_joins_requests():
    plan = private_plan()
    entered, stopped = asyncio.Event(), asyncio.Event()

    async def handle(request):
        entered.set()
        try:
            await asyncio.Event().wait()
        finally:
            stopped.set()

    source = PrivateGitHubSource(plan, access(), transport=httpx.MockTransport(handle))
    task = asyncio.create_task(source.fetch(request_for()))
    await entered.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert stopped.is_set() and source._access is None


@pytest.mark.asyncio
async def test_hashed_source_containing_checkout_token_is_rejected():
    plan = private_plan()
    _, _, transport = git_fixture(plan, {"leak.txt": TOKEN.encode()})
    source = PrivateGitHubSource(plan, access(), transport=transport)
    with pytest.raises(SourceRejected, match="blob_invalid"):
        await source.fetch(request_for())
    assert source._access is None


@pytest.mark.asyncio
async def test_private_checkout_requires_exact_saved_commit():
    plan = private_plan()
    _, calls, transport = git_fixture(plan)
    source = PrivateGitHubSource(plan, access(), transport=transport)
    with pytest.raises(SourceRejected, match="binding"):
        await source.fetch(request_for().model_copy(update={"commit_sha": "b" * 40}))
    assert not calls and source._access is None


@pytest.mark.asyncio
@pytest.mark.parametrize("limit", ["files", "bytes", "entry_count", "empty"])
async def test_private_checkout_resource_limits_precede_blob_reads(limit):
    plan = private_plan()
    data, calls, transport = git_fixture(plan)
    if limit == "files":
        entries = [
            dict(path=f"f{i}", type="blob", mode="100644", sha="a" * 40, size=1) for i in range(257)
        ]
    elif limit == "bytes":
        entries = [
            dict(path=f"f{i}", type="blob", mode="100644", sha="a" * 40, size=2 * 1024**2)
            for i in range(9)
        ]
    elif limit == "entry_count":
        entries = [None] * 5001
    else:
        entries = []
    data["tree"]["tree"] = entries
    source = PrivateGitHubSource(plan, access(), transport=transport)
    with pytest.raises(SourceRejected, match="limit"):
        await source.fetch(request_for())
    assert len(calls) == 2


@pytest.mark.asyncio
async def test_private_execution_cannot_enter_queue_and_discards_access(tmp_path):
    service = ExecutionService(RunPlanStore(tmp_path / "runs.db"))
    plan = private_plan()
    source = PrivateGitHubSource(plan, access())
    with pytest.raises(ValueError, match="Queue"):
        await service.start(plan, job_id=plan.run_id, private_source=source)
    assert source._access is None
