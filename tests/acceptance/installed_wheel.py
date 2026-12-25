"""Runtime-only acceptance probe, run with python -I from a fresh wheel environment.

Uses controlled GitHub metadata and no AI provider or application container.
"""

import argparse
import base64
import hashlib
import importlib.metadata
import importlib.util
import io
import json
import os
import platform
import signal
import socket
import subprocess
import sys
import sysconfig
import tempfile
import time
import zipfile
from pathlib import Path

OWNER = ("testatlas", "installed-wheel-fixture-" + "x" * 32)
SHA = "a" * 40


class AcceptanceFailure(RuntimeError):
    pass


class Probe:
    def __init__(self):
        self.checks = []
        self.current = "initialization"

    def check(self, name, condition):
        self.current = name
        if not condition:
            raise AcceptanceFailure(name)
        self.checks.append(name)

    def phase(self, name):
        self.current = name


def package_origin(probe, wheel):
    probe.phase("installed_package_origin")
    import testatlas

    root = Path(testatlas.__file__).resolve().parent
    purelib = Path(sysconfig.get_paths()["purelib"]).resolve()
    probe.check(
        "isolated_virtual_environment", sys.prefix != sys.base_prefix and sys.flags.isolated
    )
    probe.check("package_from_site_packages", root.is_relative_to(purelib))
    probe.check(
        "runtime_only_dependencies",
        all(importlib.util.find_spec(name) is None for name in ("pytest", "playwright", "ruff")),
    )
    with zipfile.ZipFile(wheel) as archive:
        files = [
            name
            for name in archive.namelist()
            if name.startswith("testatlas/") and not name.endswith("/")
        ]
        probe.check("wheel_package_files_present", bool(files))
        probe.check(
            "installed_files_match_wheel",
            all(
                ".." not in Path(name).parts and (purelib / name).read_bytes() == archive.read(name)
                for name in files
            ),
        )
    return len(files)


def release_provenance(probe, directory, wheel, source):
    checked = subprocess.run(
        [
            sys.executable,
            "-I",
            str(directory / "release.py"),
            "verify",
            "--directory",
            str(directory),
            "--expected-source",
            source,
        ],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    result = json.loads(checked.stdout)
    probe.check(
        "standalone_release_verification",
        checked.returncode == 0
        and result["status"] == "verified"
        and result["source_commit"] == source
        and result["payload_files_verified"] == 4
        and result["authorship_verified"] is False,
    )
    manifest_bytes = (directory / "release.json").read_bytes()
    manifest = json.loads(manifest_bytes)
    probe.check("installed_wheel_from_verified_bundle", wheel.parent == directory)
    probe.check(
        "installed_distribution_matches_release",
        importlib.metadata.version("testatlas") == manifest["version"]
        and importlib.metadata.metadata("testatlas")["Requires-Python"]
        == manifest["requires_python"]
        and hashlib.sha256(wheel.read_bytes()).hexdigest()
        == manifest["files"][wheel.name]["sha256"],
    )
    return {
        "source_commit": manifest["source_commit"],
        "manifest_sha256": hashlib.sha256(manifest_bytes).hexdigest(),
        "requirements_sha256": manifest["files"]["requirements-runtime.txt"]["sha256"],
        "payload_files_verified": len(manifest["files"]),
    }


def http_bootstrap(probe, work):
    import httpx

    probe.phase("packaged_http_startup")
    environment = {key: os.environ[key] for key in ("PATH", "LANG", "LC_ALL") if key in os.environ}
    environment.update(
        TESTATLAS_RUN_ACCESS_TOKEN=OWNER[1], TESTATLAS_RUN_DATABASE_PATH=str(work / "http.sqlite3")
    )
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        base = f"http://127.0.0.1:{listener.getsockname()[1]}"
        process = subprocess.Popen(
            [
                sys.executable,
                "-I",
                "-m",
                "uvicorn",
                "testatlas.main:app",
                "--fd",
                str(listener.fileno()),
                "--no-access-log",
                "--log-level",
                "error",
            ],
            pass_fds=(listener.fileno(),),
            cwd=work,
            env=environment,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            with httpx.Client(base_url=base, trust_env=False, timeout=1) as client:
                ready = False
                deadline = time.monotonic() + 20
                while time.monotonic() < deadline and process.poll() is None:
                    try:
                        ready = client.get("/health/live").json() == {"status": "ok"}
                        if ready:
                            break
                    except (httpx.HTTPError, ValueError):
                        time.sleep(0.05)
                probe.check("packaged_uvicorn_liveness", ready)
                probe.check(
                    "http_owner_authentication", client.get("/dashboard/runs").status_code == 401
                )
                probe.check(
                    "http_private_readiness", client.get("/health/ready").status_code == 401
                )
                readiness = client.get("/health/ready", auth=OWNER)
                probe.check(
                    "http_storage_readiness",
                    readiness.status_code == 200
                    and readiness.json()["status"] == "ready"
                    and readiness.json()["execution_verified"] is False
                    and readiness.json()["admission_guaranteed"] is False
                    and readiness.headers["cache-control"] == "no-store",
                )
                page = client.get("/dashboard/runs", auth=OWNER)
                probe.check(
                    "packaged_empty_dashboard",
                    page.status_code == 200
                    and "Your first run starts here" in page.text
                    and page.headers["cache-control"] == "no-store",
                )
                probe.check(
                    "packaged_keyboard_skip_target",
                    'id="workspace-content" tabindex="-1"' in page.text,
                )
                diagnostics = client.get("/api/v1/runs/workspace/status", auth=OWNER)
                probe.check(
                    "packaged_workspace_diagnostics",
                    diagnostics.status_code == 200
                    and diagnostics.json()["runtime_verified"] is False
                    and diagnostics.json()["admission_guaranteed"] is False
                    and diagnostics.json()["execution_assessment"] == "no_execution_route_observed",
                )
                storage = client.get("/dashboard/storage", auth=OWNER)
                probe.check(
                    "packaged_storage_workspace",
                    storage.status_code == 200
                    and "data-storage-policy" in storage.text
                    and storage.headers["cache-control"] == "no-store",
                )
                run_page = client.get("/api/v1/runs/page?limit=1", auth=OWNER)
                probe.check(
                    "packaged_saved_run_pagination",
                    run_page.status_code == 200
                    and run_page.json() == {"items": [], "next_before": None}
                    and run_page.headers["cache-control"] == "no-store",
                )
                for name in ("workspace.js", "planning.js"):
                    asset = client.get("/api/v1/runs/" + name, auth=OWNER)
                    probe.check(
                        "http_asset_" + name,
                        asset.status_code == 200
                        and "DOMContentLoaded" in asset.text
                        and asset.headers["cache-control"] == "no-store",
                    )
                database = work / "http.sqlite3"
                database.rename(work / "http-unavailable.sqlite3")
                unavailable = client.get("/health/ready", auth=OWNER)
                probe.check(
                    "http_missing_storage_not_ready",
                    unavailable.status_code == 503
                    and unavailable.json()["reason_code"] == "storage_unavailable"
                    and unavailable.headers["cache-control"] == "no-store"
                    and not database.exists(),
                )
                probe.check(
                    "http_storage_failure_does_not_fail_liveness",
                    client.get("/health/live").json() == {"status": "ok"},
                )
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)
            probe.check("packaged_http_shutdown", process.returncode in (0, -signal.SIGTERM))


def fixture_transport(files=None):
    import httpx

    files = (
        files
        if files is not None
        else {
            "package.json": json.dumps(
                {
                    "scripts": {"start": "vite", "build": "vite build"},
                    "devDependencies": {"vite": "8.3.5"},
                    "volta": {"node": "24.9.0"},
                }
            ),
            "package-lock.json": '{"lockfileVersion":3}',
            ".nvmrc": "24.9.0\n",
            "vite.config.js": "export default defineConfig({server:{port:3000}});",
            "index.html": '<label for="name">Name</label><input id="name" type="text">',
            "app/api/users/route.ts": "export function GET() { return Response.json({id:1}); }",
            "openapi.json": json.dumps(
                {
                    "openapi": "3.1.0",
                    "paths": {
                        "/users": {
                            "get": {
                                "responses": {
                                    "200": {
                                        "description": "Fixture response",
                                        "content": {
                                            "application/json": {
                                                "schema": {
                                                    "type": "object",
                                                    "required": ["id"],
                                                    "properties": {"id": {"type": "integer"}},
                                                }
                                            }
                                        },
                                    }
                                }
                            }
                        }
                    },
                }
            ),
        }
    )

    def handler(request):
        path = request.url.path
        if request.url.host != "api.github.com" or request.method != "GET":
            raise AcceptanceFailure("unexpected_fixture_request")
        if path == "/repos/example/fixture":
            return httpx.Response(
                200,
                json={
                    "id": 1,
                    "name": "fixture",
                    "full_name": "example/fixture",
                    "html_url": "https://github.com/example/fixture",
                    "default_branch": "main",
                    "private": False,
                    "size": 1,
                },
            )
        if path.endswith("/commits"):
            return httpx.Response(200, json=[{"sha": SHA}])
        if "/git/trees/" in path:
            return httpx.Response(
                200,
                json={
                    "sha": SHA,
                    "truncated": False,
                    "tree": [{"path": name, "mode": "100644", "type": "blob"} for name in files],
                },
            )
        if request.url.params.get("ref") != SHA:
            raise AcceptanceFailure("fixture_commit_not_pinned")
        if path.endswith("/contents"):
            return httpx.Response(
                200,
                json=[
                    {"name": name, "path": name, "type": "file", "size": len(body.encode())}
                    for name, body in files.items()
                    if "/" not in name
                ],
            )
        filename = path.split("/contents/", 1)[-1]
        if filename not in files:
            return httpx.Response(404)
        raw = files[filename].encode()
        return httpx.Response(
            200,
            json={
                "path": filename,
                "type": "file",
                "size": len(raw),
                "encoding": "base64",
                "content": base64.b64encode(raw).decode(),
                "sha": hashlib.sha1(
                    b"blob " + str(len(raw)).encode() + b"\0" + raw, usedforsecurity=False
                ).hexdigest(),
            },
        )

    return httpx.MockTransport(handler)


def controlled_workflow(probe, work):
    probe.phase("controlled_repository_workflow")
    from fastapi.testclient import TestClient

    from testatlas.config import Settings
    from testatlas.domain.source_analysis import SourceAnalysis, SourceProposalBatch
    from testatlas.main import create_app
    from testatlas.services.test_compilation import compilation_preview, proposal_digest

    database = work / "workflow.sqlite3"

    def application(path):
        return create_app(
            settings=Settings(_env_file=None, run_access_token=OWNER[1], run_database_path=path),
            github_transport=fixture_transport(),
        )

    probe.phase("controlled_repository_workflow")
    with TestClient(application(database)) as client:
        created = client.post(
            "/api/v1/runs",
            auth=OWNER,
            json={"repository_url": "https://github.com/example/fixture"},
        )
        probe.check("public_repository_intake", created.status_code == 201)
        parent = created.json()
        probe.check(
            "commit_pinned_supported_setup",
            parent["inventory"]["commit_sha"] == SHA
            and parent["setup"]["status"] == "ready"
            and parent["setup"]["profile"] == "node-npm-vite",
        )
        root = "/api/v1/runs/" + parent["run_id"]
        analyzed = client.post(root + "/analysis", auth=OWNER)
        probe.check("source_analysis", analyzed.status_code == 201)
        analysis = SourceAnalysis.model_validate(analyzed.json())
        candidates = client.get(root + "/candidates", auth=OWNER)
        probe.check("deterministic_proposals", candidates.status_code == 200)
        batch = SourceProposalBatch.model_validate(candidates.json())
        selected = {}
        for item in compilation_preview(analysis, batch)["cases"]:
            if item["supported"]:
                selected.setdefault(item["test"]["kind"], item["case_id"])
        probe.check("ui_and_api_reviewable_tests", {"ui", "api"} <= selected.keys())
        compiled = client.post(
            root + "/compile",
            auth=OWNER,
            json={
                "analysis_id": str(analysis.analysis_id),
                "proposal_digest": proposal_digest(batch),
                "case_ids": [selected["ui"], selected["api"]],
                "reviewed": True,
            },
        )
        probe.check("reviewed_compilation", compiled.status_code == 201)
        plan = compiled.json()
        root = "/api/v1/runs/" + plan["run_id"]
        bundle = client.get(root + "/bundle", auth=OWNER)
        probe.check("bundle_download", bundle.status_code == 200)
        with zipfile.ZipFile(io.BytesIO(bundle.content)) as archive:
            probe.check("export_plan_identity", json.loads(archive.read("plan.json")) == plan)
            compile(archive.read("test_smoke.py"), "exported_test_smoke.py", "exec")
            probe.check("exported_python_syntax", True)

        def terminal(start, url, name):
            probe.check(name + "_request_admitted", start.status_code == 202)
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                observed = client.get(url, auth=OWNER)
                if observed.status_code == 200 and observed.json()["status"] != "running":
                    probe.check(
                        name + "_attempt_identity",
                        observed.json()["attempt_id"] == start.json()["attempt_id"]
                        and observed.json()["cleanup_confirmed"],
                    )
                    return observed
                time.sleep(0.02)
            raise AcceptanceFailure(name + "_terminal_status")

        preflight = terminal(
            client.post(root + "/preflight", auth=OWNER), root + "/preflight", "preflight"
        )
        probe.check(
            "missing_worker_preflight_blocker",
            preflight.json()["status"] == "blocked"
            and preflight.json()["reason_code"] == "sandbox_not_configured",
        )
        attempt = terminal(
            client.post(root + "/executions", auth=OWNER), root + "/executions/latest", "execution"
        )
        probe.check(
            "missing_worker_execution_blocker",
            attempt.json()["status"] == "blocked"
            and attempt.json()["reason_code"] == "execution_not_configured"
            and not attempt.json()["outcomes"],
        )
        page = client.get("/dashboard/runs/" + plan["run_id"], auth=OWNER)
        probe.check(
            "saved_results_dashboard",
            page.status_code == 200
            and "execution_not_configured" in page.text
            and "Results &amp; evidence" in page.text,
        )
        snapshot = client.get(
            "/dashboard/runs/" + plan["run_id"] + "/executions/" + attempt.json()["attempt_id"],
            auth=OWNER,
        )
        probe.check(
            "packaged_execution_evidence_inventory",
            snapshot.status_code == 200
            and "data-evidence-inventory" in snapshot.text
            and "No evidence files were recorded for this attempt" in snapshot.text
            and snapshot.headers["cache-control"] == "no-store",
        )
        exported = client.get(
            root + "/executions/" + attempt.json()["attempt_id"] + "/report", auth=OWNER
        )
        probe.check(
            "installed_offline_execution_report",
            exported.status_code == 200
            and exported.headers["content-disposition"].startswith("attachment;")
            and exported.headers["cache-control"] == "no-store"
            and attempt.json()["attempt_id"] in exported.text
            and "execution_not_configured" in exported.text
            and "not recorded" in exported.text
            and 'http-equiv="Content-Security-Policy"' in exported.text
            and "<script" not in exported.text,
        )
    backup = work / "snapshot.sqlite3"
    restored = work / "restored.sqlite3"
    doctor_args = [sys.executable, "-I", "-m", "testatlas.sandbox.doctor"]
    for name in (
        "policy",
        "seccomp",
        "apparmor",
        "runner-policy",
        "runner-seccomp",
        "runner-apparmor",
    ):
        doctor_args.extend(["--" + name, str(work / "absent-worker-policy")])
    doctor_args.extend(["--apparmor-name", "app", "--runner-apparmor-name", "runner"])
    doctor = subprocess.run(
        doctor_args, cwd=work, capture_output=True, text=True, timeout=15, check=False
    )
    observed = json.loads(doctor.stdout)
    probe.check(
        "installed_worker_doctor_configuration_blocker",
        doctor.returncode == 1
        and not doctor.stderr
        and observed["status"] == "blocked"
        and observed["reason_code"] == "configuration_unavailable_or_invalid"
        and observed["runtime_verified"] is False,
    )

    def cli(*arguments):
        process = subprocess.run(
            [sys.executable, "-I", "-m", "testatlas.backup", *arguments],
            cwd=work,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        if process.returncode != 0 or process.stderr:
            raise AcceptanceFailure("installed_backup_cli")
        return json.loads(process.stdout)

    probe.phase("installed_backup_cli")
    report = cli(
        "create", "--database", str(database), "--output", str(backup), "--workers-stopped"
    )
    checked = cli("verify", "--database", str(backup))
    probe.check(
        "installed_snapshot_verification",
        report["status"] == "created"
        and checked["status"] == "verified"
        and report["sha256"] == checked["sha256"],
    )
    recovered = cli(
        "restore",
        "--database",
        str(backup),
        "--output",
        str(restored),
        "--workers-stopped",
        "--expected-sha256",
        checked["sha256"],
    )
    probe.check(
        "installed_restore_requires_review",
        recovered["status"] == "restored" and recovered["requires_operator_review"],
    )
    with TestClient(application(restored)) as client:
        probe.check("restored_plan_identity", client.get(root, auth=OWNER).json() == plan)
        latest = client.get(root + "/executions/latest", auth=OWNER)
        probe.check(
            "restored_blocked_attempt_identity",
            latest.status_code == 200 and latest.json() == attempt.json(),
        )
        probe.check("restored_owner_authentication", client.get(root).status_code == 401)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wheel", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--release-directory", type=Path)
    parser.add_argument("--source-commit", default="local_unrecorded")
    args = parser.parse_args()
    wheel, output = args.wheel.resolve(), args.output.resolve()
    if args.release_directory:
        args.release_directory = args.release_directory.resolve()
    probe = Probe()
    report = {
        "status": "failed",
        "python": platform.python_version(),
        "source_commit": args.source_commit,
        "scope": "installed_wheel_runtime_acceptance",
        "metadata_source": "controlled_fixture",
        "container_execution": "not_tested_by_this_probe",
        "checks": probe.checks,
    }
    # Acceptance is isolated from any operator configuration in the invoking environment.
    for key in tuple(os.environ):
        if key.startswith("TESTATLAS_"):
            del os.environ[key]
    try:
        with tempfile.TemporaryDirectory(prefix="testatlas-wheel-acceptance-") as directory:
            work = Path(directory)
            os.chdir(work)
            report["wheel_sha256"] = hashlib.sha256(wheel.read_bytes()).hexdigest()
            report["package_files_verified"] = package_origin(probe, wheel)
            report["version"] = importlib.metadata.version("testatlas")
            if args.release_directory:
                report["release"] = release_provenance(
                    probe, args.release_directory.resolve(), wheel, args.source_commit
                )
            http_bootstrap(probe, work)
            controlled_workflow(probe, work)
        report["status"] = "passed"
    except Exception as error:
        report["failed_check"] = (
            str(error) if isinstance(error, AcceptanceFailure) else probe.current
        )
        report["failure_type"] = type(error).__name__
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report))
    return 0 if report["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
