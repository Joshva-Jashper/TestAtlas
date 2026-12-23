"""Known-fault calibration of one unchanged generated suite through real Playwright."""

import io
import json
import os
import re
import subprocess
import sys
import tarfile
import threading
import xml.etree.ElementTree as ET
import zipfile
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
from known_defect_fixture import SENTINEL, cases, fixture_server, reference_sources

from testatlas.domain.modules import discover_repository_modules
from testatlas.domain.repository import GitHubRepositoryRef
from testatlas.domain.setup import RepositorySetupPlan
from testatlas.sandbox.evidence import validate_evidence
from testatlas.services.smoke_suite import build_run_plan, export_smoke_bundle
from testatlas.services.source_analysis import analyze_sources, contract_proposals
from testatlas.services.test_compilation import (
    CompilationRequest,
    compilation_preview,
    compile_plan,
    proposal_digest,
)

pytestmark = pytest.mark.skipif(
    os.environ.get("TESTATLAS_DASHBOARD_BROWSER") != "1",
    reason="Opt-in real Chromium defect benchmark required",
)
BUDGET = 20 * 1024 * 1024


def reference_plan():
    sources = reference_sources()
    original = build_run_plan(
        uuid4(),
        discover_repository_modules(
            GitHubRepositoryRef("example", "known-defects"), "a" * 40, tuple(sources)
        ),
        RepositorySetupPlan(status="ready", commit_sha="a" * 40),
    )
    analysis = analyze_sources(original, tuple(sources), 0, sources)
    batch = contract_proposals(analysis)
    selected = []
    for item in compilation_preview(analysis, batch)["cases"]:
        if not item["supported"]:
            continue
        test = item["test"]
        if (
            test["kind"] == "api"
            or test["path"] == "/select.html"
            or ("auto-form-" in test["module_id"])
        ):
            selected.append(item["case_id"])
    plan = compile_plan(
        original,
        analysis,
        batch,
        CompilationRequest(
            analysis_id=analysis.analysis_id,
            proposal_digest=proposal_digest(batch),
            case_ids=tuple(selected),
            reviewed=True,
        ),
    )
    roles = {
        test.test_id: {"/api/profile": "api", "/form.html": "form", "/select.html": "select"}[
            test.path
        ]
        for test in plan.tests
    }
    assert len(plan.tests) == 3 and set(roles.values()) == {"api", "form", "select"}
    return plan, roles


def validate_run(directory, plan, returncode):
    evidence = directory / "evidence"
    junit = ET.parse(evidence / "junit.xml")
    tests = []
    for node in junit.iter("testcase"):
        match = re.fullmatch(r"test_smoke\[([a-f0-9]{24})\]", node.attrib["name"])
        assert match and node.find("error") is None and node.find("skipped") is None
        tests.append(
            {
                "test_id": match[1],
                "status": "failed" if node.find("failure") is not None else "passed",
            }
        )
    attempt_id = uuid4()
    manifest = json.dumps(
        {
            "run_id": str(plan.run_id),
            "attempt_id": str(attempt_id),
            "commit_sha": plan.inventory.commit_sha,
            "tests": tests,
        }
    ).encode()
    archive = io.BytesIO()
    with tarfile.open(fileobj=archive, mode="w") as stream:

        def add(name, body):
            info = tarfile.TarInfo(name)
            info.size = len(body)
            stream.addfile(info, io.BytesIO(body))

        (evidence / "results.json").write_bytes(manifest)
        for path in sorted(evidence.rglob("*")):
            if path.is_file():
                add(path.relative_to(evidence).as_posix(), path.read_bytes())
    return validate_evidence(archive.getvalue(), plan, returncode, BUDGET, attempt_id=attempt_id)


def test_unchanged_generated_suite_detects_known_faults_and_reports_its_blind_spot(tmp_path):
    pytest.importorskip("playwright.sync_api")
    output = Path(os.environ.get("TESTATLAS_BENCHMARK_OUTPUT", str(tmp_path / "benchmark")))
    output.mkdir(parents=True, exist_ok=True)
    plan, roles = reference_plan()
    exported = export_smoke_bundle(plan)
    with zipfile.ZipFile(io.BytesIO(exported)) as archive:
        plan_bytes = archive.read("plan.json")
    report = {
        "status": "incomplete",
        "scope": "controlled_loopback_exported_suite",
        "source_commit": os.environ.get("GITHUB_SHA", "local_unrecorded"),
        "container_execution": "not_exercised_by_this_benchmark",
        "plan_sha256": sha256(plan_bytes).hexdigest(),
        "bundle_sha256": sha256(exported).hexdigest(),
        "suite_test_count": len(plan.tests),
        "reference_source_sha256": {
            name: sha256(body.encode()).hexdigest() for name, body in reference_sources().items()
        },
        "variants": [],
    }
    (output / "reviewed-plan.json").write_bytes(plan_bytes)
    server = fixture_server()
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        for variant in cases():
            server.variant = variant["id"]
            directory = output / variant["id"]
            directory.mkdir()
            with zipfile.ZipFile(io.BytesIO(exported)) as bundle:
                bundle.extractall(directory)  # Platform-generated bundle only.
            assert (directory / "plan.json").read_text() == plan.model_dump_json(indent=2)
            business_oracle = None
            if variant["classification"] in {"healthy_reference", "known_blind_spot"}:
                response = httpx.get(
                    f"http://127.0.0.1:{server.server_port}/api/profile", trust_env=False
                )
                total = response.json()["total"]
                assert total == (42 if variant["classification"] == "healthy_reference" else 41)
                business_oracle = {
                    "reference_total": 42,
                    "observed_total": total,
                    "total_asserted_by_generated_suite": False,
                }
            result = subprocess.run(
                [sys.executable, "-m", "pytest", "-q"],
                cwd=directory,
                env={
                    **os.environ,
                    "TESTATLAS_TARGET_URL": f"http://127.0.0.1:{server.server_port}",
                },
                capture_output=True,
                text=True,
                timeout=90,
            )
            assert result.returncode in {0, 1}, result.stdout + result.stderr
            assert SENTINEL not in result.stdout + result.stderr
            bundle = validate_run(directory, plan, result.returncode)
            observed = {roles[case.test_id]: case for case in bundle.outcomes}
            failed = {role for role, case in observed.items() if case.status == "failed"}
            expected = {variant["role"]} if variant["classification"] == "covered_fault" else set()
            evidence = directory / "evidence"
            artifacts = []
            for metadata, content in bundle.artifacts:
                assert metadata.sha256 == sha256(content).hexdigest()
                if metadata.media_type in {"application/json", "application/xml"}:
                    assert SENTINEL.encode() not in content
                artifacts.append(
                    {
                        "path": variant["id"] + "/evidence/" + metadata.relative_path,
                        "sha256": metadata.sha256,
                        "size_bytes": metadata.size_bytes,
                    }
                )
            for role in ("form", "select"):
                case = observed[role]
                assert (evidence / case.test_id / "page.png").stat().st_size > 0
                with zipfile.ZipFile(evidence / case.test_id / "trace.zip") as trace:
                    assert trace.testzip() is None and trace.namelist()
            item = {
                **variant,
                "actual_failed_roles": sorted(failed),
                "expected_failed_roles": sorted(expected),
                "outcomes": [
                    {"role": roles[case.test_id], **case.model_dump(mode="json")}
                    for case in bundle.outcomes
                ],
                "artifacts": artifacts,
                "matches_oracle": failed == expected,
                "business_oracle": business_oracle,
                "plan_sha256": sha256((directory / "plan.json").read_bytes()).hexdigest(),
            }
            report["variants"].append(item)
            assert item["plan_sha256"] == report["plan_sha256"]
            assert failed == expected, item
            if expected:
                item["matches_oracle"] = False
                failure = observed[variant["role"]]
                assert failure.error_code == "assertion_failed"
                for key, value in variant.get("observation", {}).items():
                    assert getattr(failure, key) == value
                if "ui_failure_suffix" in variant:
                    assert failure.ui_failed_step.endswith(variant["ui_failure_suffix"])
            assert not server.submissions
            item["matches_oracle"] = True
        all_variants = report["variants"]
        healthy = next(v for v in all_variants if v["classification"] == "healthy_reference")
        covered = [v for v in all_variants if v["classification"] == "covered_fault"]
        blind = [v for v in all_variants if v["classification"] == "known_blind_spot"]
        report["summary"] = {
            "covered_faults": len(covered),
            "covered_faults_detected": sum(bool(v["actual_failed_roles"]) for v in covered),
            "known_blind_spots": len(blind),
            "known_blind_spots_missed": sum(not v["actual_failed_roles"] for v in blind),
            "all_known_faults": len(covered) + len(blind),
            "all_known_faults_detected": sum(
                bool(v["actual_failed_roles"]) for v in covered + blind
            ),
            "healthy_reference_tests": len(plan.tests),
            "healthy_reference_false_failures": len(healthy["actual_failed_roles"]),
            "executed_test_outcomes": sum(len(v["outcomes"]) for v in all_variants),
            "unexpected_failures": sum(
                len(set(v["actual_failed_roles"]) - set(v["expected_failed_roles"]))
                for v in all_variants
            ),
            "form_submissions": len(server.submissions),
        }
        report["status"] = "passed"
    finally:
        server.shutdown()
        thread.join(5)
        server.server_close()
        (output / "benchmark-report.json").write_text(json.dumps(report, indent=2) + "\n")
