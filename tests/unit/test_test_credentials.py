import io
import json
import tarfile
from dataclasses import replace

import pytest
from pydantic import ValidationError
from test_execution import evidence_tar, mixed_plan, pack
from test_source_analysis import plan as original_plan
from test_ui_flows import analyzed, flow

from testatlas.domain.test_credentials import TestCredentials as Credentials
from testatlas.domain.test_credentials import required_secrets
from testatlas.sandbox.evidence import EvidenceRejected, revalidate_bundle, validate_evidence
from testatlas.services.hosted_suite import hosted_suite_tar
from testatlas.services.source_analysis import analyze_sources, contract_proposals, supported_bearer
from testatlas.services.test_compilation import CompilationRequest, compile_plan, proposal_digest

PASSWORD = "disposable-password-not-for-storage-7731"


def secret_plan():
    data = flow()
    data["actions"][0].pop("value")
    data["actions"][0]["secret_ref"] = "login_name"
    original, analysis, batch = analyzed({"version": 1, "flows": [data]})
    return compile_plan(
        original,
        analysis,
        batch,
        CompilationRequest(
            analysis_id=analysis.analysis_id,
            proposal_digest=proposal_digest(batch),
            case_ids=(batch.proposals[0].case_id,),
            reviewed=True,
        ),
    )


def credentials(plan=None):
    return Credentials(allow_test_credentials=True, values={"login_name": PASSWORD})


def test_named_references_compile_and_values_never_serialize():
    plan = secret_plan()
    value = credentials()
    assert value.bind(plan) is value
    assert required_secrets(plan) == {"login_name"}
    assert PASSWORD not in repr(value) + value.model_dump_json() + plan.model_dump_json()
    assert json.loads(value.runner_bytes())["values"] == {"login_name": PASSWORD}
    with pytest.raises(ValueError):
        value.bind(mixed_plan())
    missing = Credentials(allow_test_credentials=True, api_bearer={"a" * 24: "token"})
    with pytest.raises(ValueError):
        missing.bind(plan)
    for change in (
        {"value": "public", "secret_ref": "login_name"},
        {"action": "click", "secret_ref": "login_name"},
    ):
        from testatlas.domain.ui_flow import UiAction

        with pytest.raises(ValidationError):
            UiAction.model_validate(
                {"action": "fill", "locator": {"by": "label", "name": "Name"}, **change}
            )


@pytest.mark.parametrize(
    "body",
    [
        {"allow_test_credentials": False, "values": {"login_name": PASSWORD}},
        {"values": {"login_name": PASSWORD}},
        {"allow_test_credentials": True},
        {"allow_test_credentials": True, "values": {"bad ref": PASSWORD}},
        {"allow_test_credentials": True, "values": {"login_name": ""}},
        {"allow_test_credentials": True, "values": {"login_name": "x\nsecret"}},
        {"allow_test_credentials": True, "values": {"login_name": "x" * 4097}},
        {"allow_test_credentials": True, "api_bearer": {"a" * 24: "bad token"}},
        {"allow_test_credentials": True, "api_bearer": {"not-an-id": PASSWORD}},
    ],
)
def test_invalid_credentials_fail_without_input_echo(body):
    with pytest.raises(ValidationError) as error:
        Credentials.model_validate(body)
    assert PASSWORD not in str(error.value)


def bearer_plan():
    document = {
        "openapi": "3.1.0",
        "security": [{"session": []}],
        "components": {"securitySchemes": {"session": {"type": "http", "scheme": "bearer"}}},
        "paths": {"/private": {"get": {"responses": {"200": {"description": "OK"}}}}},
    }
    original = original_plan()
    analysis = analyze_sources(
        original, ("openapi.json",), 0, {"openapi.json": json.dumps(document)}
    )
    batch = contract_proposals(analysis)
    assert len(batch.proposals) == 1 and analysis.facts[0].requires_bearer
    return compile_plan(
        original,
        analysis,
        batch,
        CompilationRequest(
            analysis_id=analysis.analysis_id,
            proposal_digest=proposal_digest(batch),
            case_ids=(batch.proposals[0].case_id,),
            reviewed=True,
        ),
    )


def test_explicit_bearer_contract_requires_token_and_rejects_wrong_test():
    plan = bearer_plan()
    case = plan.tests[0]
    assert case.requires_bearer
    value = Credentials(allow_test_credentials=True, api_bearer={case.test_id: PASSWORD})
    assert value.bind(plan) is value
    for other in (
        credentials(),
        Credentials(allow_test_credentials=True, api_bearer={"a" * 24: PASSWORD}),
    ):
        with pytest.raises(ValueError):
            other.bind(plan)
    ui = secret_plan()
    with pytest.raises(ValueError):
        Credentials(
            allow_test_credentials=True,
            values={"login_name": PASSWORD},
            api_bearer={ui.tests[0].test_id: PASSWORD},
        ).bind(ui)
    from testatlas.domain.run_plan import SavedRunPlan

    with pytest.raises(ValidationError):
        SavedRunPlan.model_validate(
            {**ui.model_dump(), "tests": [{**ui.tests[0].model_dump(), "requires_bearer": True}]}
        )


@pytest.mark.parametrize(
    "security,components",
    [
        ([], {}),
        ([{"session": ["scope"]}], {}),
        ([{"session": []}, {"other": []}], {}),
        ([{"session": [], "other": []}], {}),
        (["session"], {}),
        ([{"session": []}], []),
        ([{"session": []}], {"securitySchemes": []}),
        (
            [{"session": []}],
            {"securitySchemes": {"session": {"type": "apiKey", "scheme": "bearer"}}},
        ),
        (
            [{"session": []}],
            {"securitySchemes": {"session": {"type": "http", "scheme": "bearer", "$ref": "x"}}},
        ),
    ],
)
def test_other_authentication_is_not_inferred(security, components):
    assert not supported_bearer({"components": components}, security)


def restricted_archive(plan, *, failed=False, extra=None, attempt_id=None):
    with tarfile.open(
        fileobj=io.BytesIO(evidence_tar(plan, failed=failed, attempt_id=attempt_id))
    ) as archive:
        files = {
            entry.name: archive.extractfile(entry).read() for entry in archive if entry.isfile()
        }
    files = {key: value for key, value in files.items() if not key.endswith((".png", ".zip"))}
    files["junit.xml"] = ("<secret>" + PASSWORD + "</secret>").encode()
    files.update(extra or {})
    return pack(files)


def test_restricted_evidence_rejects_raw_captures_and_normalizes_reports():
    plan = mixed_plan()
    bundle = validate_evidence(restricted_archive(plan), plan, 0, 1024**2, restricted=True)
    assert PASSWORD.encode() not in b"".join(body for _, body in bundle.artifacts)
    assert all(meta.relative_path.endswith((".json", ".xml")) for meta, _ in bundle.artifacts)
    assert revalidate_bundle(bundle, plan, 1024**2, restricted=True) == bundle
    for suffix, content in (
        ("page.png", b"\x89PNG\r\n\x1a\nsecret"),
        ("trace.zip", b"PK\x03\x04secret"),
        ("dom.json", b"{}"),
    ):
        with pytest.raises(EvidenceRejected, match="credential_evidence"):
            validate_evidence(
                restricted_archive(plan, extra={f"{plan.tests[0].test_id}/{suffix}": content}),
                plan,
                0,
                1024**2,
                restricted=True,
            )
    metadata, body = bundle.artifacts[0]
    with pytest.raises(EvidenceRejected):
        revalidate_bundle(
            replace(bundle, artifacts=((metadata, body + PASSWORD.encode()),)),
            plan,
            1024**2,
            restricted=True,
        )


def test_restricted_evidence_omits_dynamic_error_paths_and_unrecognized_failure_text():
    plan = mixed_plan()
    case = next(case for case in plan.tests if case.kind == "ui")
    observation = {
        "actual_http_status": 500,
        "duration_ms": 1,
        "error_code": "assertion_failed",
        "json_error_path": PASSWORD,
        "ui_failed_step": "navigation",
    }
    archive = restricted_archive(
        plan,
        failed=True,
        extra={f"{case.test_id}/observation.json": json.dumps(observation).encode()},
    )
    # Force every result to failed so this fixture's selected UI check agrees with the observation.
    with tarfile.open(fileobj=io.BytesIO(archive)) as source:
        files = {entry.name: source.extractfile(entry).read() for entry in source}
    report = json.loads(files["results.json"])
    for item in report["tests"]:
        item["status"] = "failed"
    files["results.json"] = json.dumps(report).encode()
    bundle = validate_evidence(pack(files), plan, 1, 1024**2, restricted=True)
    assert PASSWORD.encode() not in b"".join(body for _, body in bundle.artifacts)
    observation["ui_failed_step"] = PASSWORD
    files[f"{case.test_id}/observation.json"] = json.dumps(observation).encode()
    with pytest.raises(EvidenceRejected, match="credential_evidence"):
        validate_evidence(pack(files), plan, 1, 1024**2, restricted=True)


def test_hosted_restricted_template_has_no_raw_capture_or_credentials_in_archive():
    data = hosted_suite_tar(secret_plan(), restricted=True)
    with tarfile.open(fileobj=io.BytesIO(data)) as archive:
        files = {entry.name: archive.extractfile(entry).read() for entry in archive}
    assert not any("credential" in name for name in files)
    assert b"junitxml" not in files["pytest.ini"]
    assert json.loads(files["plan.json"])["restricted_evidence"] is True
    assert PASSWORD.encode() not in data


@pytest.mark.asyncio
async def test_coordinator_delivers_credentials_only_to_capable_backend_and_saves_safe_evidence(
    tmp_path,
):
    from test_execution import configured, mixed_plan

    class Backend:
        supports_credentials = True

        async def execute(self, request, source, plan, phase, *, credentials):
            assert json.loads(credentials.runner_bytes())["api_bearer"]
            await phase("testing")
            return validate_evidence(
                restricted_archive(plan, attempt_id=request.run_id),
                plan,
                0,
                1024**2,
                request.run_id,
                restricted=True,
            )

    plan = mixed_plan()
    value = Credentials(
        allow_test_credentials=True,
        api_bearer={next(c.test_id for c in plan.tests if c.kind == "api"): PASSWORD},
    )
    service = configured(tmp_path, Backend())
    service.store.save(plan)
    attempt = await service.start(plan, value)
    await service.tasks[plan.run_id]
    saved = service.store.latest_execution(plan.run_id)
    assert saved.status == "succeeded" and saved.restricted_evidence
    assert PASSWORD not in saved.model_dump_json()
    assert saved.attempt_id == attempt.attempt_id
    assert all(PASSWORD.encode() not in path.read_bytes() for path in tmp_path.glob("*.sqlite3*"))
    await service.close()
    with pytest.raises(ValueError):
        await configured(tmp_path).start(plan, value)
    with pytest.raises(ValueError):
        await configured(tmp_path).start(secret_plan())
