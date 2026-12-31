"""Offline same-revision release evidence review; never authorize or deploy a release."""

import argparse
import hashlib
import importlib.util
import json
import re
import sys
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path, PurePosixPath

_spec = importlib.util.spec_from_file_location(
    "release_bundle", Path(__file__).with_name("release_bundle.py")
)
bundles = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(bundles)
WORKSPACE_MODULES = {
    "test_account_browser",
    "test_source_dashboard",
    "test_workspace_browser",
    "test_evidence_dashboard_browser",
    "test_private_workspace_browser",
}
PENDING = (
    "clean_host_worker_setup",
    "deployment_configuration_review",
    "independent_sandbox_security_review",
    "full_accessibility_and_real_device_review",
    "operator_release_authorization",
)


class ReviewError(ValueError):
    pass


def require(condition, reason):
    if not condition:
        raise ReviewError(reason)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode()


def read(path, limit=4 * 1024 * 1024):
    return bundles.read_file(path, limit)


def unique(root, name):
    require(root.is_dir() and not root.is_symlink(), "artifact_directory_missing")
    matches = list(root.rglob(name))
    require(len(matches) == 1, "artifact_missing_or_ambiguous")
    path = matches[0]
    require(
        not any(
            parent.is_symlink() for parent in (path, *path.parents) if parent.is_relative_to(root)
        ),
        "artifact_symlink_refused",
    )
    return path


def proof(path, expected):
    require(
        isinstance(expected, dict)
        and type(expected.get("size_bytes")) is int
        and 0 < expected["size_bytes"] <= 5 * 1024 * 1024
        and isinstance(expected.get("sha256"), str)
        and bundles.SHA.fullmatch(expected["sha256"]),
        "invalid_artifact_proof",
    )
    data = read(path, 5 * 1024 * 1024)
    require(
        len(data) == expected["size_bytes"] and sha(data) == expected["sha256"],
        "artifact_checksum_mismatch",
    )
    return len(data)


def relative(root, name):
    require(
        isinstance(name, str)
        and "\\" not in name
        and not PurePosixPath(name).is_absolute()
        and all(part not in {"", ".", ".."} for part in name.split("/")),
        "unsafe_artifact_path",
    )
    path = root.joinpath(*name.split("/"))
    require(
        not any(p.is_symlink() for p in (path, *path.parents) if p.is_relative_to(root)),
        "artifact_symlink_refused",
    )
    return path


def run_identity(path, source, repository, *, container=False):
    raw = read(path)
    data = json.loads(raw)
    workflow = (
        ".github/workflows/preflight-fixture.yml" if container else ".github/workflows/ci.yml"
    )
    require(
        data["repository"]["full_name"].casefold() == repository.casefold()
        and data["head_sha"] == source
        and data["path"].split("@")[0] == workflow,
        "workflow_source_mismatch",
    )
    require(
        data["status"] == "completed"
        and data["conclusion"] == "success"
        and type(data["id"]) is int
        and data["id"] > 0,
        "workflow_not_successful",
    )
    require(
        data["event"] in ({"push", "workflow_dispatch"} if container else {"push"}),
        "workflow_event_not_supported",
    )
    return {
        "run_id": data["id"],
        "metadata_sha256": sha(raw),
        "url": f"https://github.com/{repository}/actions/runs/{data['id']}",
    }


def installed(root, source, python):
    directory = root / "ci" / ("installed-wheel-python-" + python)
    report_bytes = read(unique(directory, "installed-wheel-report.json"))
    report = json.loads(report_bytes)
    require(
        report["status"] == "passed"
        and report["source_commit"] == source
        and report["scope"] == "installed_wheel_runtime_acceptance"
        and report["python"].startswith(python + "."),
        "installed_report_mismatch",
    )
    checks = report["checks"]
    require(
        isinstance(checks, list)
        and len(checks) == len(set(checks))
        and {
            "standalone_release_verification",
            "installed_wheel_from_verified_bundle",
            "installed_distribution_matches_release",
            "installed_files_match_wheel",
            "runtime_only_dependencies",
        }
        <= set(checks),
        "installed_checks_incomplete",
    )
    archive = unique(directory, "testatlas-release.zip")
    manifest, payloads = bundles.verify(archive, source)
    wheel = next(name for name in manifest["files"] if name.endswith(".whl"))
    require(
        sha(payloads[wheel]) == report["wheel_sha256"]
        and sha(payloads["release.json"]) == report["release"]["manifest_sha256"]
        and sha(payloads["requirements-runtime.txt"]) == report["release"]["requirements_sha256"]
        and report["release"]["source_commit"] == source
        and report["release"]["payload_files_verified"] == 4
        and type(report["package_files_verified"]) is int
        and report["package_files_verified"] > 0,
        "installed_bundle_mismatch",
    )
    return {
        "python": report["python"],
        "checks": len(checks),
        "package_files_verified": report["package_files_verified"],
        "report_sha256": sha(report_bytes),
        "bundle_sha256": sha(read(archive, bundles.MAX_ARCHIVE)),
        "wheel_sha256": report["wheel_sha256"],
        "version": manifest["version"],
    }


def browser(root, source, engine):
    raw = read(unique(root / "ci" / ("workspace-" + engine), "workspace-" + engine + ".xml"))
    require(
        b"<!DOCTYPE" not in raw.upper() and b"<!ENTITY" not in raw.upper(), "unsafe_browser_xml"
    )
    xml = ET.fromstring(raw)
    suites = xml.findall("testsuite")
    require(len(suites) == 1, "browser_report_incomplete")
    suite = suites[0]
    cases = suite.findall("testcase")
    require(
        int(suite.attrib["tests"]) == len(cases) > 0
        and all(int(suite.attrib[key]) == 0 for key in ("errors", "failures", "skipped"))
        and all(
            case.find(tag) is None for case in cases for tag in ("error", "failure", "skipped")
        ),
        "browser_report_incomplete",
    )
    props = suite.findall("./properties/property")

    def values(name):
        return {p.attrib["value"] for p in props if p.attrib["name"] == name}

    require(
        values("dashboard_browser") == {engine}
        and values("source_commit") == {source}
        and len(values("dashboard_browser_version")) == 1,
        "browser_source_mismatch",
    )
    workspace = [
        case for case in cases if case.attrib["classname"].split(".")[-1] in WORKSPACE_MODULES
    ]
    identities = {(case.attrib["classname"], case.attrib["name"]) for case in workspace}
    require(
        len(identities) == len(workspace) >= 11
        and {case.attrib["classname"].split(".")[-1] for case in workspace} == WORKSPACE_MODULES,
        "browser_workspace_incomplete",
    )
    return {
        "engine": engine,
        "versions": sorted(values("dashboard_browser_version")),
        "tests": len(cases),
        "workspace_tests": len(workspace),
        "report_sha256": sha(raw),
    }, identities


def benchmark(root, source):
    path = unique(root / "ci" / "known-defect-benchmark", "benchmark-report.json")
    raw = read(path)
    report = json.loads(raw)
    require(
        report["status"] == "passed"
        and report["source_commit"] == source
        and report["scope"] == "controlled_loopback_exported_suite",
        "benchmark_source_mismatch",
    )
    require(
        sha(read(unique(path.parent, "reviewed-plan.json"))) == report["plan_sha256"],
        "benchmark_plan_mismatch",
    )
    variants = report["variants"]
    require(
        len(variants) == 10
        and len({v["id"] for v in variants}) == 10
        and report["suite_test_count"] == 3,
        "benchmark_incomplete",
    )
    groups = {
        key: [v for v in variants if v["classification"] == key]
        for key in ("healthy_reference", "covered_fault", "known_blind_spot")
    }
    require([len(groups[k]) for k in groups] == [1, 8, 1], "benchmark_incomplete")
    artifact_count, total_bytes, seen, identities = 0, 0, set(), None
    for variant in variants:
        outcomes = variant["outcomes"]
        ids = {item["test_id"] for item in outcomes}
        require(
            len(ids) == len(outcomes) == 3
            and all(item["status"] in {"passed", "failed"} for item in outcomes),
            "benchmark_outcomes_incomplete",
        )
        require(identities is None or ids == identities, "benchmark_suite_changed")
        identities = ids
        failed = sorted(item["role"] for item in outcomes if item["status"] == "failed")
        require(
            variant["matches_oracle"] is True
            and failed == variant["actual_failed_roles"] == variant["expected_failed_roles"]
            and variant["plan_sha256"] == report["plan_sha256"],
            "benchmark_oracle_mismatch",
        )
        if variant["classification"] == "covered_fault":
            require(
                bool(failed)
                and all(
                    item["error_code"] == "assertion_failed"
                    for item in outcomes
                    if item["status"] == "failed"
                ),
                "benchmark_fault_not_detected",
            )
        else:
            require(
                not failed
                and variant["business_oracle"]
                == {
                    "reference_total": 42,
                    "observed_total": 42
                    if variant["classification"] == "healthy_reference"
                    else 41,
                    "total_asserted_by_generated_suite": False,
                },
                "benchmark_oracle_mismatch",
            )
        for item in variant["artifacts"]:
            require(item["path"] not in seen and artifact_count < 1024, "duplicate_artifact_proof")
            seen.add(item["path"])
            total_bytes += proof(relative(path.parent, item["path"]), item)
            require(total_bytes <= 64 * 1024 * 1024, "evidence_size_outside_profile")
            artifact_count += 1
    expected = {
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
    }
    require(report["summary"] == expected and artifact_count > 0, "benchmark_summary_mismatch")
    return {"summary": expected, "verified_artifacts": artifact_count, "report_sha256": sha(raw)}


def container(root, source, wheel_sha, package_files):
    path = unique(root / "container", "report.json")
    raw = read(path)
    report = json.loads(raw)
    require(
        report["status"] == "passed"
        and report["source_commit"] == source
        and report["scope"] == "installed_wheel_container_acceptance"
        and report["production_security_acceptance"] is False
        and report["wheel_sha256"] == wheel_sha
        and report["package_files_verified"] == package_files,
        "container_source_mismatch",
    )
    require(
        isinstance(report["checks"], list)
        and bool(report["checks"])
        and all(isinstance(item, str) for item in report["checks"]),
        "container_checks_incomplete",
    )
    require(
        isinstance(report["configuration"], dict)
        and {"security", "limits", "runner"} <= set(report["configuration"])
        and all(
            isinstance(report["configuration"][key], dict) and bool(report["configuration"][key])
            for key in ("security", "limits", "runner")
        ),
        "container_configuration_incomplete",
    )
    scenarios = report["scenarios"]
    require(
        len(scenarios) == 2 and {s["scenario"] for s in scenarios} == {"healthy", "known_defect"},
        "container_scenarios_incomplete",
    )
    count, total = 0, 0
    for scenario in scenarios:
        attempt, plan, job = scenario["execution"], scenario["plan"], scenario["job"]
        require(
            attempt["cleanup_confirmed"] is True
            and job["cleanup_confirmed"] is True
            and attempt["run_id"] == plan["run_id"] == job["run_id"]
            and attempt["attempt_id"] == job["attempt_id"]
            and attempt["commit_sha"] == plan["inventory"]["commit_sha"],
            "container_identity_mismatch",
        )
        outcomes = attempt["outcomes"]
        ids = {item["test_id"] for item in outcomes}
        require(
            len(ids) == len(outcomes) and ids == {test["test_id"] for test in plan["tests"]},
            "container_outcomes_incomplete",
        )
        if scenario["scenario"] == "healthy":
            require(
                attempt["status"] == job["status"] == "succeeded"
                and len(outcomes) >= 2
                and all(item["status"] == "passed" for item in outcomes),
                "container_healthy_failed",
            )
        else:
            failed = [item for item in outcomes if item["status"] == "failed"]
            require(
                attempt["status"] == job["status"] == "failed"
                and len(failed) == 1
                and failed[0]["error_code"] == "assertion_failed"
                and failed[0]["json_shape_matches"] is False
                and all(item["status"] in {"passed", "failed"} for item in outcomes),
                "container_defect_not_observed",
            )
        artifacts = attempt["artifacts"]
        require(
            len({a["artifact_id"] for a in artifacts}) == len(artifacts) > 0,
            "container_artifacts_incomplete",
        )
        suffixes = {
            "image/png": ".png",
            "application/json": ".json",
            "application/xml": ".xml",
            "application/zip": ".zip",
        }
        require(
            {"image/png", "application/zip"} <= {a["media_type"] for a in artifacts},
            "container_artifacts_incomplete",
        )
        for item in artifacts:
            require(re.fullmatch(r"[0-9a-f]{32}", item["artifact_id"]), "invalid_artifact_id")
            filename = item["artifact_id"] + suffixes[item["media_type"]]
            total += proof(relative(path.parent, scenario["scenario"] + "/" + filename), item)
            count += 1
            require(count <= 200 and total <= 64 * 1024 * 1024, "evidence_size_outside_profile")
    recovery = report["recovery"]
    require(
        recovery["snapshot_sha256"] == recovery["restored_initial_sha256"]
        and bundles.SHA.fullmatch(recovery["snapshot_sha256"])
        and recovery["requires_operator_review"] is True
        and recovery["pending_jobs_preserved"] == 1
        and recovery["pending_job_replayed"] is False
        and recovery["verified_restored_artifacts"] == count
        and recovery["snapshot_counts"]["evidence"] == count
        and all(
            recovery[key] is True
            for key in (
                "unexpired_old_link_rejected",
                "rotated_key_new_link_verified",
                "original_and_snapshot_unchanged",
            )
        ),
        "recovery_proof_incomplete",
    )
    return {
        "checks": len(report["checks"]),
        "distinct_check_labels": len(set(report["checks"])),
        "verified_artifacts": count,
        "report_sha256": sha(raw),
        "configuration_sha256": sha(canonical(report["configuration"])),
        "recovery_requires_operator_review": True,
        "pending_job_replayed": False,
    }


def review(root, source, repository, ci_metadata, container_metadata):
    root = root.absolute()
    require(
        root.is_dir()
        and not root.is_symlink()
        and not (root / "ci").is_symlink()
        and not (root / "container").is_symlink(),
        "artifact_directory_missing",
    )
    require(
        bundles.COMMIT.fullmatch(source)
        and re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repository),
        "invalid_review_identity",
    )
    runs = {
        "ci": run_identity(ci_metadata, source, repository),
        "container": run_identity(container_metadata, source, repository, container=True),
    }
    packages = [installed(root, source, python) for python in ("3.12", "3.13")]
    require(
        len({p["wheel_sha256"] for p in packages}) == 1
        and len({p["bundle_sha256"] for p in packages}) == 1
        and len({p["package_files_verified"] for p in packages}) == 1,
        "release_builds_differ",
    )
    browsers = [browser(root, source, engine) for engine in ("chromium", "firefox", "webkit")]
    require(all(item[1] == browsers[0][1] for item in browsers), "workspace_scenarios_differ")
    return {
        "schema": 1,
        "status": "evidence_verified",
        "source_commit": source,
        "repository": repository,
        "workflow_runs": runs,
        "packages": packages,
        "browsers": [item[0] for item in browsers],
        "benchmark": benchmark(root, source),
        "container": container(
            root, source, packages[0]["wheel_sha256"], packages[0]["package_files_verified"]
        ),
        "requires_operator_review": True,
        "release_authorized": False,
        "production_ready": False,
        "authorship_verified": False,
        "pending_gates": list(PENDING),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--artifacts", type=Path, required=True)
    parser.add_argument("--ci-metadata", type=Path, required=True)
    parser.add_argument("--container-metadata", type=Path, required=True)
    parser.add_argument("--expected-source", required=True)
    parser.add_argument("--repository", default="Joshva-Jashper/TestAtlas")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        report = review(
            args.artifacts,
            args.expected_source,
            args.repository,
            args.ci_metadata,
            args.container_metadata,
        )
        bundles.exclusive_file(
            args.output, json.dumps(report, indent=2, sort_keys=True).encode() + b"\n"
        )
        print(
            json.dumps(
                {
                    "status": "evidence_verified",
                    "source_commit": args.expected_source,
                    "requires_operator_review": True,
                    "release_authorized": False,
                }
            )
        )
        return 0
    except (
        OSError,
        AttributeError,
        zipfile.BadZipFile,
        ValueError,
        TypeError,
        KeyError,
        RecursionError,
        StopIteration,
        ET.ParseError,
    ) as error:
        print(
            json.dumps(
                {
                    "status": "blocked",
                    "reason_code": str(error)
                    if isinstance(error, ReviewError)
                    else "evidence_unavailable_or_invalid",
                    "release_authorized": False,
                }
            )
        )
        return 2
    except KeyboardInterrupt:
        print(
            json.dumps(
                {"status": "blocked", "reason_code": "interrupted", "release_authorized": False}
            )
        )
        return 130


if __name__ == "__main__":
    sys.exit(main())
