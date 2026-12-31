"""A release evidence index must reject mixed/partial inputs and never approve release."""

import importlib.util
import json
import stat
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest
from test_release_bundle import SOURCE
from test_release_bundle import inputs as inputs

TOOL = Path(__file__).resolve().parents[2] / "tools/release_review.py"
spec = importlib.util.spec_from_file_location("release_review", TOOL)
reviewer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(reviewer)
REPO = "Joshva-Jashper/TestAtlas"


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value))


def change(path, apply):
    value = json.loads(path.read_bytes())
    apply(value)
    path.write_text(json.dumps(value))


def file_proof(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return {"size_bytes": len(data), "sha256": reviewer.sha(data)}


@pytest.fixture
def evidence(tmp_path, inputs):
    root = tmp_path / "artifacts"
    for python in ("3.12", "3.13"):
        directory = root / "ci" / ("installed-wheel-python-" + python)
        directory.mkdir(parents=True)
        archive = directory / "testatlas-release.zip"
        reviewer.bundles.build(*inputs, SOURCE, archive)
        manifest, payloads = reviewer.bundles.verify(archive, SOURCE)
        wheel_sha = reviewer.sha(payloads[inputs[0].name])
        write_json(
            directory / "installed-wheel-report.json",
            {
                "status": "passed",
                "scope": "installed_wheel_runtime_acceptance",
                "python": python + ".0",
                "source_commit": SOURCE,
                "package_files_verified": 1,
                "wheel_sha256": wheel_sha,
                "checks": [
                    "standalone_release_verification",
                    "installed_wheel_from_verified_bundle",
                    "installed_distribution_matches_release",
                    "installed_files_match_wheel",
                    "runtime_only_dependencies",
                ],
                "release": {
                    "source_commit": SOURCE,
                    "payload_files_verified": 4,
                    "manifest_sha256": reviewer.sha(payloads["release.json"]),
                    "requirements_sha256": reviewer.sha(payloads["requirements-runtime.txt"]),
                },
                "private_payload": "do-not-copy",
            },
        )
    for engine in ("chromium", "firefox", "webkit"):
        directory = root / "ci" / ("workspace-" + engine)
        directory.mkdir()
        xml = ET.Element("testsuites")
        suite = ET.SubElement(xml, "testsuite", tests="15", errors="0", failures="0", skipped="0")
        props = ET.SubElement(suite, "properties")
        for name, value in (
            ("source_commit", SOURCE),
            ("dashboard_browser", engine),
            ("dashboard_browser_version", "123.0"),
        ):
            ET.SubElement(props, "property", name=name, value=value)
        for index in range(15):
            ET.SubElement(
                suite,
                "testcase",
                classname="tests.integration."
                + sorted(reviewer.WORKSPACE_MODULES)[index % len(reviewer.WORKSPACE_MODULES)],
                name="test_" + str(index),
            )
        ET.ElementTree(xml).write(directory / ("workspace-" + engine + ".xml"))
    benchmark = root / "ci" / "known-defect-benchmark"
    benchmark.mkdir(parents=True)
    (benchmark / "reviewed-plan.json").write_bytes(b"fixture-reviewed-plan")
    plan_sha = reviewer.sha(b"fixture-reviewed-plan")
    variants = []
    for index in range(10):
        classification = (
            "healthy_reference"
            if index == 0
            else ("known_blind_spot" if index == 9 else "covered_fault")
        )
        failed = ["api"] if classification == "covered_fault" else []
        relative = f"v{index}/evidence/capture.json"
        artifact = {
            "path": relative,
            **file_proof(benchmark / relative, f"fixture-{index}".encode()),
        }
        variants.append(
            {
                "id": "v" + str(index),
                "classification": classification,
                "matches_oracle": True,
                "actual_failed_roles": failed,
                "expected_failed_roles": failed,
                "business_oracle": (
                    {
                        "reference_total": 42,
                        "observed_total": 42 if index == 0 else 41,
                        "total_asserted_by_generated_suite": False,
                    }
                    if index in (0, 9)
                    else None
                ),
                "plan_sha256": plan_sha,
                "artifacts": [artifact],
                "outcomes": [
                    {
                        "test_id": str(i) * 24,
                        "role": role,
                        "status": "failed" if role in failed else "passed",
                        "error_code": "assertion_failed" if role in failed else None,
                    }
                    for i, role in enumerate(("form", "select", "api"))
                ],
            }
        )
    write_json(
        benchmark / "benchmark-report.json",
        {
            "status": "passed",
            "scope": "controlled_loopback_exported_suite",
            "source_commit": SOURCE,
            "suite_test_count": 3,
            "plan_sha256": plan_sha,
            "variants": variants,
            "summary": {
                "covered_faults": 8,
                "covered_faults_detected": 8,
                "known_blind_spots": 1,
                "known_blind_spots_missed": 1,
                "all_known_faults": 9,
                "all_known_faults_detected": 8,
                "healthy_reference_tests": 3,
                "healthy_reference_false_failures": 0,
                "executed_test_outcomes": 30,
                "unexpected_failures": 0,
                "form_submissions": 0,
            },
        },
    )
    container = root / "container"
    scenarios = []
    for name in ("healthy", "known_defect"):
        ids = ["1" * 24, "2" * 24] + (["3" * 24] if name == "known_defect" else [])
        status = "succeeded" if name == "healthy" else "failed"
        artifacts = []
        for identifier, media, suffix in (
            ("a" * 32, "image/png", ".png"),
            ("b" * 32, "application/zip", ".zip"),
        ):
            artifacts.append(
                {
                    "artifact_id": identifier,
                    "media_type": media,
                    **file_proof(
                        container / name / (identifier + suffix), (name + suffix).encode()
                    ),
                }
            )
        scenarios.append(
            {
                "scenario": name,
                "plan": {
                    "run_id": name,
                    "inventory": {"commit_sha": SOURCE},
                    "tests": [{"test_id": identity} for identity in ids],
                },
                "job": {
                    "run_id": name,
                    "attempt_id": name + "-attempt",
                    "cleanup_confirmed": True,
                    "status": status,
                },
                "execution": {
                    "run_id": name,
                    "attempt_id": name + "-attempt",
                    "commit_sha": SOURCE,
                    "status": status,
                    "cleanup_confirmed": True,
                    "artifacts": artifacts,
                    "outcomes": [
                        {
                            "test_id": identity,
                            "status": "failed" if i == 2 else "passed",
                            "error_code": "assertion_failed" if i == 2 else None,
                            "json_shape_matches": i != 2,
                        }
                        for i, identity in enumerate(ids)
                    ],
                },
            }
        )
    write_json(
        container / "report.json",
        {
            "status": "passed",
            "scope": "installed_wheel_container_acceptance",
            "source_commit": SOURCE,
            "production_security_acceptance": False,
            "wheel_sha256": wheel_sha,
            "package_files_verified": 1,
            "checks": [
                "queued_attempt_claimed",
                "queued_attempt_claimed",
                "queue_consumer_idle_after_attempt",
                "queue_consumer_idle_after_attempt",
            ],
            "configuration": {key: {"fixture": True} for key in ("security", "limits", "runner")},
            "scenarios": scenarios,
            "recovery": {
                "snapshot_sha256": "c" * 64,
                "restored_initial_sha256": "c" * 64,
                "requires_operator_review": True,
                "pending_jobs_preserved": 1,
                "pending_job_replayed": False,
                "verified_restored_artifacts": 4,
                "snapshot_counts": {"evidence": 4},
                "unexpired_old_link_rejected": True,
                "rotated_key_new_link_verified": True,
                "original_and_snapshot_unchanged": True,
            },
        },
    )
    for name, workflow, identity in (
        ("ci", "ci.yml", 1),
        ("container", "preflight-fixture.yml", 2),
    ):
        write_json(
            tmp_path / (name + ".json"),
            {
                "id": identity,
                "repository": {"full_name": REPO},
                "status": "completed",
                "conclusion": "success",
                "event": "push",
                "head_sha": SOURCE,
                "path": ".github/workflows/" + workflow,
                "private_payload": "do-not-copy",
            },
        )
    return root, tmp_path / "ci.json", tmp_path / "container.json"


def command(evidence, output):
    root, ci, container = evidence
    return [
        sys.executable,
        "-I",
        str(TOOL),
        "--artifacts",
        str(root),
        "--ci-metadata",
        str(ci),
        "--container-metadata",
        str(container),
        "--expected-source",
        SOURCE,
        "--output",
        str(output),
    ]


def test_all_proofs_verified_but_operator_gates_never_approved(tmp_path, evidence):
    root, ci, container = evidence
    before = {str(p.relative_to(root)): p.read_bytes() for p in root.rglob("*") if p.is_file()}
    report = reviewer.review(root, SOURCE, REPO, ci, container)
    assert report == reviewer.review(root, SOURCE, REPO, ci, container)
    assert report["status"] == "evidence_verified"
    assert (
        report["release_authorized"]
        is report["production_ready"]
        is report["authorship_verified"]
        is False
    )
    assert report["requires_operator_review"] and len(report["pending_gates"]) == 5
    assert report["benchmark"]["summary"]["known_blind_spots_missed"] == 1
    assert report["benchmark"]["verified_artifacts"] == 10
    assert report["container"]["verified_artifacts"] == 4
    assert report["container"]["checks"] == 4
    assert report["container"]["distinct_check_labels"] == 2
    assert "do-not-copy" not in json.dumps(report)
    output = tmp_path / "review.json"
    result = subprocess.run(command(evidence, output), capture_output=True, text=True, check=True)
    assert json.loads(result.stdout)["release_authorized"] is False
    assert (
        json.loads(output.read_bytes()) == report and stat.S_IMODE(output.stat().st_mode) == 0o600
    )
    assert {
        str(p.relative_to(root)): p.read_bytes() for p in root.rglob("*") if p.is_file()
    } == before
    again = subprocess.run(command(evidence, output), capture_output=True, text=True)
    assert again.returncode == 2 and json.loads(output.read_bytes()) == report


def test_matching_operator_only_reports_cannot_omit_all_account_scenarios(evidence):
    root, ci, container = evidence
    for engine in ("chromium", "firefox", "webkit"):
        path = root / "ci" / ("workspace-" + engine) / ("workspace-" + engine + ".xml")
        xml = ET.parse(path)
        suite = xml.find("testsuite")
        for case in list(suite.findall("testcase")):
            if case.attrib["classname"].endswith("test_account_browser"):
                suite.remove(case)
        # The remaining reports still agree and exceed the old 11-case floor.
        suite.set("tests", str(len(suite.findall("testcase"))))
        xml.write(path)
    with pytest.raises(reviewer.ReviewError, match="browser_workspace_incomplete"):
        reviewer.review(root, SOURCE, REPO, ci, container)


@pytest.mark.parametrize(
    "fault",
    [
        "source",
        "failed_run",
        "pull_request",
        "repository",
        "package",
        "checks",
        "missing_browser",
        "skipped_browser",
        "hidden_failure",
        "browser_source",
        "browser_case",
        "missing_account",
        "benchmark_miss",
        "benchmark_claimed_assertion",
        "benchmark_suite",
        "benchmark_bytes",
        "container_wheel",
        "cleanup",
        "outcomes",
        "evidence_bytes",
        "replayed",
        "rotation",
        "snapshot",
        "artifact_path",
    ],
)
def test_inconsistent_or_missing_proofs_block_without_success_output(tmp_path, evidence, fault):
    root, ci, container = evidence
    package = root / "ci/installed-wheel-python-3.12/installed-wheel-report.json"
    bench = root / "ci/known-defect-benchmark/benchmark-report.json"
    docker = root / "container/report.json"
    browser = root / "ci/workspace-webkit/workspace-webkit.xml"
    if fault in {"source", "failed_run", "pull_request", "repository"}:
        if fault == "repository":
            change(container, lambda d: d["repository"].update(full_name="other/repo"))
        else:
            key, value = {
                "source": ("head_sha", "f" * 40),
                "failed_run": ("conclusion", "failure"),
                "pull_request": ("event", "pull_request"),
            }[fault]
            change(ci, lambda d: d.update({key: value}))
    elif fault == "package":
        change(package, lambda d: d.update(source_commit="f" * 40))
    elif fault == "checks":
        change(package, lambda d: d.update(checks=[]))
    elif fault == "missing_browser":
        browser.unlink()
    elif fault in {
        "skipped_browser",
        "hidden_failure",
        "browser_source",
        "browser_case",
        "missing_account",
    }:
        xml = ET.parse(browser)
        if fault == "skipped_browser":
            xml.getroot().find("testsuite").set("skipped", "1")
        elif fault == "hidden_failure":
            ET.SubElement(xml.find(".//testcase"), "failure").text = "private-do-not-copy"
        elif fault == "browser_source":
            xml.find(".//property[@name='source_commit']").set("value", "f" * 40)
        elif fault == "missing_account":
            for case in xml.findall(".//testcase"):
                if case.attrib["classname"].endswith("test_account_browser"):
                    case.set("classname", "tests.integration.test_workspace_browser")
        else:
            xml.find(".//testcase").set("name", "different")
        xml.write(browser)
    elif fault == "benchmark_miss":
        change(bench, lambda d: d["summary"].update(known_blind_spots_missed=0))
    elif fault == "benchmark_claimed_assertion":
        change(
            bench,
            lambda d: d["variants"][-1]["business_oracle"].update(
                total_asserted_by_generated_suite=True
            ),
        )
    elif fault == "benchmark_suite":
        change(bench, lambda d: d["variants"][0].update(plan_sha256="f" * 64))
    elif fault == "benchmark_bytes":
        (bench.parent / "v0/evidence/capture.json").write_bytes(b"changed")
    elif fault == "container_wheel":
        change(docker, lambda d: d.update(wheel_sha256="f" * 64))
    elif fault == "cleanup":
        change(docker, lambda d: d["scenarios"][0]["execution"].update(cleanup_confirmed=False))
    elif fault == "outcomes":
        change(docker, lambda d: d["scenarios"][0]["execution"].update(outcomes=[]))
    elif fault == "evidence_bytes":
        (docker.parent / "healthy" / ("a" * 32 + ".png")).write_bytes(b"changed")
    elif fault == "artifact_path":
        change(bench, lambda d: d["variants"][0]["artifacts"][0].update(path="../outside"))
    else:
        key, value = {
            "replayed": ("pending_job_replayed", True),
            "rotation": ("unexpired_old_link_rejected", False),
            "snapshot": ("restored_initial_sha256", "f" * 64),
        }[fault]
        change(docker, lambda d: d["recovery"].update({key: value}))
    output = tmp_path / "never-review.json"
    result = subprocess.run(command(evidence, output), capture_output=True, text=True)
    assert result.returncode == 2 and not result.stderr
    assert json.loads(result.stdout)["status"] == "blocked"
    assert json.loads(result.stdout)["release_authorized"] is False
    assert not output.exists() and "do-not-copy" not in result.stdout
