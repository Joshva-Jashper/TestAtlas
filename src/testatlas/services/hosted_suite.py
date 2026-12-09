"""Only platform-owned pytest code is staged; repository values are JSON data."""

import io
import json
import tarfile
from uuid import UUID

from testatlas.domain.run_plan import SavedRunPlan
from testatlas.services.smoke_suite import _TEST_SOURCE

_PLUGIN = """import json
from pathlib import Path

_REPORTS = []
_PLAN = json.loads(Path(__file__).with_name("plan.json").read_text())
_IDENTITY = {"run_id": _PLAN["run_id"], "attempt_id": _PLAN["execution_attempt_id"],
             "commit_sha": _PLAN["inventory"]["commit_sha"]}


def pytest_runtest_logreport(report):
    if report.when == "call" or (report.when == "setup" and report.outcome != "passed"):
        _REPORTS.append({"test_id": report.nodeid.rsplit("[", 1)[-1].removesuffix("]"),
                         "status": report.outcome})


def pytest_sessionfinish(session, exitstatus):
    Path("/evidence/results.json").write_text(json.dumps({**_IDENTITY, "tests": _REPORTS}))
"""


def hosted_suite_tar(
    plan: SavedRunPlan, attempt_id: UUID | None = None, *, restricted=False
) -> bytes:
    manifest = plan.model_dump(mode="json")
    manifest["restricted_evidence"] = restricted
    manifest["execution_attempt_id"] = str(attempt_id or plan.run_id)
    data = {
        "plan.json": json.dumps(manifest),
        "test_smoke.py": _TEST_SOURCE,
        "conftest.py": _PLUGIN,
        "pytest.ini": "[pytest]\naddopts = --junitxml=/evidence/junit.xml\n",
    }
    if restricted:
        data["pytest.ini"] = "[pytest]\naddopts = --tb=no --show-capture=no\n"
    if any(case.discover_dom for case in plan.tests):
        from testatlas.services.dom_probe import DOM_PROBE_SOURCE

        data["dom_probe.py"] = DOM_PROBE_SOURCE
    output = io.BytesIO()
    with tarfile.open(fileobj=output, mode="w") as archive:
        for path, text in data.items():
            content = text.encode()
            member = tarfile.TarInfo(path)
            member.size, member.mode = len(content), 0o644
            archive.addfile(member, io.BytesIO(content))
    return output.getvalue()
