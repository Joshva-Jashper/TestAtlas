"""Validate untrusted runner output without extracting files on the host."""

import io
import re
import tarfile
from dataclasses import dataclass
from hashlib import sha256
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from testatlas.domain.api_workflow import valid_api_stage
from testatlas.domain.execution import StoredArtifact, TestOutcome
from testatlas.domain.run_plan import SavedRunPlan


class EvidenceRejected(ValueError):
    pass


class _Report(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    test_id: str
    status: str


class _Reports(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    run_id: UUID
    attempt_id: UUID
    commit_sha: str = Field(pattern=r"^[0-9a-f]{40}$")
    tests: tuple[_Report, ...] = Field(max_length=25)


class _Observation(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    actual_http_status: int | None = Field(default=None, ge=100, le=599)
    body_visible: bool | None = None
    dom_controls_found: int | None = Field(default=None, ge=0, le=10)
    api_steps_completed: int = Field(default=0, ge=0, le=8)
    api_failed_step: str | None = Field(default=None, max_length=80)
    api_last_http_status: int | None = Field(default=None, ge=100, le=599)
    api_cleanup_status: Literal["not_run", "passed", "failed", "unavailable"] = "not_run"
    api_cleanup_http_status: int | None = Field(default=None, ge=100, le=599)
    ui_steps_completed: int = Field(default=0, ge=0, le=25)
    ui_actions_completed: int = Field(default=0, ge=0, le=10)
    ui_assertions_passed: int = Field(default=0, ge=0, le=10)
    ui_failed_step: str | None = Field(default=None, max_length=80)
    json_shape_matches: bool | None = None
    json_error_path: str | None = Field(default=None, max_length=1200)
    error_code: str | None = None
    duration_ms: int = Field(ge=0, le=1800000)


@dataclass(frozen=True)
class ExecutionBundle:
    outcomes: tuple[TestOutcome, ...]
    artifacts: tuple[tuple[StoredArtifact, bytes], ...]


def validate_evidence(
    data: bytes,
    plan: SavedRunPlan,
    exit_code: int,
    budget: int,
    attempt_id: UUID | None = None,
    *,
    restricted: bool = False,
) -> ExecutionBundle:
    expected = {case.test_id: case for case in plan.tests}
    files: dict[str, bytes] = {}
    total = 0
    try:
        if len(data) > budget + 128 * 1024:
            raise EvidenceRejected("evidence_size_limit")
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:") as archive:
            for entry in archive:
                path = entry.name.removeprefix("./")
                if entry.isdir() and path in {".", "", *expected}:
                    continue
                allowed = (
                    path in {"results.json", "junit.xml"}
                    or re.fullmatch(
                        r"[0-9a-f]{24}/(?:observation.json|page.png|trace.zip|dom.json)", path
                    )
                    and path.split("/")[0] in expected
                )
                if not entry.isfile() or not allowed or path in files:
                    raise EvidenceRejected("evidence_path_invalid")
                if (
                    restricted
                    and path not in {"results.json", "junit.xml"}
                    and not path.endswith("/observation.json")
                ):
                    raise EvidenceRejected("credential_evidence_not_allowed")
                total += entry.size
                if (
                    entry.size < 1
                    or entry.size > 5 * 1024**2
                    or total > budget
                    or len(files) >= 100
                ):
                    raise EvidenceRejected("evidence_size_limit")
                stream = archive.extractfile(entry)
                body = stream.read(5 * 1024**2 + 1)
                if len(body) != entry.size:
                    raise EvidenceRejected("evidence_size_invalid")
                if path.endswith(".png") and not body.startswith(b"\x89PNG\r\n\x1a\n"):
                    raise EvidenceRejected("evidence_media_invalid")
                if path.endswith(".zip") and not body.startswith(b"PK\x03\x04"):
                    raise EvidenceRejected("evidence_media_invalid")
                if path.endswith("/dom.json"):
                    case = expected[path.split("/")[0]]
                    if not case.discover_dom:
                        raise EvidenceRejected("unexpected_dom_report")
                    from testatlas.domain.dom_discovery import validate_dom_report

                    validate_dom_report(body, plan, case, attempt_id or plan.run_id)
                files[path] = body
        reports = _Reports.model_validate_json(files["results.json"])
        if (
            reports.run_id != plan.run_id
            or reports.commit_sha != plan.inventory.commit_sha
            or reports.attempt_id != (attempt_id or plan.run_id)
        ):
            raise EvidenceRejected("result_identity_mismatch")
        ids = [test.test_id for test in reports.tests]
        if set(ids) != set(expected) or len(ids) != len(set(ids)):
            raise EvidenceRejected("result_identity_mismatch")
        if exit_code not in {0, 1} or (exit_code == 1) != any(
            t.status == "failed" for t in reports.tests
        ):
            raise EvidenceRejected("result_exit_mismatch")
        outcomes = []
        for report in reports.tests:
            observation = files.get(f"{report.test_id}/observation.json")
            if report.status == "passed" and observation is None:
                raise EvidenceRejected("result_observation_missing")
            observed = (
                _Observation.model_validate_json(observation)
                if observation
                else _Observation(duration_ms=0, error_code="runner_error")
            )
            if restricted:
                if report.status == "passed" and observed.json_error_path is not None:
                    raise EvidenceRejected("result_observation_mismatch")
                from testatlas.services.failure_explanations import valid_ui_stage

                if observed.ui_failed_step is not None and not valid_ui_stage(
                    expected[report.test_id], observed.ui_failed_step
                ):
                    raise EvidenceRejected("credential_evidence_not_allowed")
                if observed.api_failed_step is not None and not valid_api_stage(
                    expected[report.test_id], observed.api_failed_step
                ):
                    raise EvidenceRejected("credential_evidence_not_allowed")
                observed = observed.model_copy(update={"json_error_path": None})
                files[f"{report.test_id}/observation.json"] = observed.model_dump_json().encode()
            if report.status == "passed" and (
                observed.actual_http_status != expected[report.test_id].expected_http_status
                or (
                    expected[report.test_id].response_shape is not None
                    and observed.json_shape_matches is not True
                )
                or observed.json_shape_matches is False
                or observed.json_error_path is not None
                or observed.error_code is not None
                or (expected[report.test_id].kind == "ui" and observed.body_visible is not True)
            ):
                raise EvidenceRejected("result_observation_mismatch")
            case = expected[report.test_id]
            if (
                report.status == "passed"
                and case.ui_flow is not None
                and (
                    observed.ui_actions_completed != case.ui_flow.action_count
                    or observed.ui_assertions_passed != case.ui_flow.assertion_count
                    or observed.ui_failed_step is not None
                    or (
                        case.ui_flow.steps
                        and observed.ui_steps_completed != len(case.ui_flow.steps)
                    )
                    or (
                        not restricted
                        and (
                            f"{report.test_id}/page.png" not in files
                            or f"{report.test_id}/trace.zip" not in files
                        )
                    )
                )
            ):
                raise EvidenceRejected("result_ui_observation_mismatch")
            if case.api_workflow is not None:
                flow = case.api_workflow
                if observed.api_failed_step is not None and not valid_api_stage(
                    case, observed.api_failed_step
                ):
                    raise EvidenceRejected("result_api_observation_mismatch")
                if (
                    observed.api_steps_completed > len(flow.steps)
                    or (
                        observed.api_steps_completed > 0
                        and observed.actual_http_status != case.expected_http_status
                    )
                    or (
                        observed.api_failed_step is not None
                        and observed.api_steps_completed
                        != int(observed.api_failed_step.split(":")[1]) - 1
                    )
                    or (
                        observed.api_cleanup_status == "passed"
                        and observed.api_cleanup_http_status not in flow.cleanup.expected_statuses
                    )
                    or (
                        observed.api_cleanup_status in {"not_run", "unavailable"}
                        and (
                            observed.api_cleanup_http_status is not None
                            or observed.api_steps_completed > 0
                        )
                    )
                ):
                    raise EvidenceRejected("result_api_observation_mismatch")
                if report.status == "passed" and (
                    observed.api_steps_completed != len(flow.steps)
                    or observed.api_failed_step is not None
                    or observed.api_last_http_status != flow.steps[-1].expected_status
                    or observed.api_cleanup_status != "passed"
                    or observed.api_cleanup_http_status not in flow.cleanup.expected_statuses
                ):
                    raise EvidenceRejected("result_api_observation_mismatch")
            elif (
                observed.api_steps_completed
                or observed.api_failed_step is not None
                or observed.api_cleanup_status != "not_run"
                or observed.api_last_http_status is not None
                or observed.api_cleanup_http_status is not None
            ):
                raise EvidenceRejected("unexpected_api_workflow_observation")
            if report.status == "passed" and case.discover_dom:
                from testatlas.domain.dom_discovery import validate_dom_report

                dom = validate_dom_report(
                    files[f"{report.test_id}/dom.json"], plan, case, attempt_id or plan.run_id
                )
                if observed.dom_controls_found != len(dom.controls) or (
                    not restricted
                    and (
                        f"{report.test_id}/page.png" not in files
                        or f"{report.test_id}/trace.zip" not in files
                    )
                ):
                    raise EvidenceRejected("dom_observation_mismatch")
            outcomes.append(
                TestOutcome(
                    test_id=report.test_id,
                    status=report.status,
                    actual_http_status=observed.actual_http_status,
                    error_code=observed.error_code,
                    body_visible=observed.body_visible,
                    dom_controls_found=observed.dom_controls_found,
                    api_steps_completed=observed.api_steps_completed,
                    api_failed_step=observed.api_failed_step,
                    api_last_http_status=observed.api_last_http_status,
                    api_cleanup_status=observed.api_cleanup_status,
                    api_cleanup_http_status=observed.api_cleanup_http_status,
                    ui_steps_completed=observed.ui_steps_completed,
                    ui_actions_completed=observed.ui_actions_completed,
                    ui_assertions_passed=observed.ui_assertions_passed,
                    ui_failed_step=observed.ui_failed_step,
                    expected_http_status=expected[report.test_id].expected_http_status,
                    json_shape_matches=observed.json_shape_matches,
                    json_error_path=observed.json_error_path,
                    duration_ms=observed.duration_ms,
                )
            )
        if restricted:
            from xml.etree.ElementTree import Element, SubElement, tostring

            files["results.json"] = reports.model_dump_json().encode()
            suite = Element("testsuite", name="testatlas", tests=str(len(outcomes)))
            for outcome in outcomes:
                node = SubElement(suite, "testcase", name=outcome.test_id)
                if outcome.status == "failed":
                    SubElement(
                        node,
                        "failure",
                        message="Authenticated check failed; inspect structured outcome.",
                    )
                elif outcome.status == "skipped":
                    SubElement(node, "skipped")
            files["junit.xml"] = tostring(suite, encoding="utf-8")
        artifacts = []
        for path, content in sorted(files.items()):
            media = {
                "json": "application/json",
                "xml": "application/xml",
                "png": "image/png",
                "zip": "application/zip",
            }[path.rsplit(".", 1)[1]]
            metadata = StoredArtifact(
                artifact_id=sha256(path.encode()).hexdigest()[:32],
                relative_path=path,
                media_type=media,
                sha256=sha256(content).hexdigest(),
                size_bytes=len(content),
            )
            artifacts.append((metadata, content))
        return ExecutionBundle(tuple(outcomes), tuple(artifacts))
    except (ValueError, KeyError, OSError, tarfile.TarError, EOFError) as exc:
        if isinstance(exc, EvidenceRejected):
            raise
        raise EvidenceRejected("evidence_invalid") from exc


def revalidate_bundle(
    bundle: ExecutionBundle,
    plan: SavedRunPlan,
    budget: int,
    attempt_id: UUID | None = None,
    *,
    restricted: bool = False,
) -> ExecutionBundle:
    """Coordinator-side validation prevents an adapter from supplying unchecked metadata."""
    if len(bundle.artifacts) > 100 or sum(len(body) for _, body in bundle.artifacts) > budget:
        raise EvidenceRejected("evidence_size_limit")
    output = io.BytesIO()
    with tarfile.open(fileobj=output, mode="w") as archive:
        for metadata, content in bundle.artifacts:
            if (
                len(content) != metadata.size_bytes
                or sha256(content).hexdigest() != metadata.sha256
            ):
                raise EvidenceRejected("evidence_integrity_mismatch")
            entry = tarfile.TarInfo(metadata.relative_path)
            entry.size = len(content)
            archive.addfile(entry, io.BytesIO(content))
    exit_code = 1 if any(test.status == "failed" for test in bundle.outcomes) else 0
    checked = validate_evidence(
        output.getvalue(), plan, exit_code, budget, attempt_id, restricted=restricted
    )
    if checked != bundle:
        raise EvidenceRejected("result_metadata_mismatch")
    return checked
