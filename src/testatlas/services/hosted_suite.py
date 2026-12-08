"""Only platform-owned pytest code is staged; repository values are JSON data."""

import io
import tarfile

from testatlas.domain.run_plan import SavedRunPlan
from testatlas.services.smoke_suite import _TEST_SOURCE

_PLUGIN = """import json
from pathlib import Path

_REPORTS = []


def pytest_runtest_logreport(report):
    if report.when == "call" or (report.when == "setup" and report.outcome != "passed"):
        _REPORTS.append({"test_id": report.nodeid.rsplit("[", 1)[-1].removesuffix("]"),
                         "status": report.outcome})


def pytest_sessionfinish(session, exitstatus):
    Path("/evidence/results.json").write_text(json.dumps({"tests": _REPORTS}))
"""


def hosted_suite_tar(plan: SavedRunPlan) -> bytes:
    data = {
        "plan.json": plan.model_dump_json(),
        "test_smoke.py": _TEST_SOURCE,
        "conftest.py": _PLUGIN,
        "pytest.ini": "[pytest]\naddopts = --junitxml=/evidence/junit.xml\n",
    }
    output = io.BytesIO()
    with tarfile.open(fileobj=output, mode="w") as archive:
        for path, text in data.items():
            content = text.encode()
            member = tarfile.TarInfo(path)
            member.size, member.mode = len(content), 0o644
            archive.addfile(member, io.BytesIO(content))
    return output.getvalue()
