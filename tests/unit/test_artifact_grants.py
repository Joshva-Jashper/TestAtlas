import base64
import hashlib
import hmac
import json
from uuid import uuid4

import pytest
from pydantic import SecretStr, ValidationError

from testatlas.config import Settings
from testatlas.domain.execution import StoredArtifact
from testatlas.services.artifact_grants import ArtifactGrants, InvalidArtifactGrant, encode

KEY = "artifact-signing-fixture-" + "k" * 32


def artifact():
    return StoredArtifact(
        artifact_id="a" * 32,
        relative_path="case/report.json",
        media_type="application/json",
        size_bytes=2,
        sha256=hashlib.sha256(b"{}").hexdigest(),
    )


def service(now=1000, key=KEY):
    return ArtifactGrants(SecretStr(key), clock=lambda: now)


def test_exact_scoped_capability_expires_and_rotating_secret_revokes_it():
    run, attempt = uuid4(), uuid4()
    token, claims = service().issue(run, attempt, artifact())
    assert claims.run_id == run and claims.attempt_id == attempt
    assert claims.artifact_id == artifact().artifact_id and claims.expires_at == 1120
    assert service(1119.9).verify(token) == claims
    for verifier in (service(1120), service(999), service(key="different-" + KEY)):
        with pytest.raises(InvalidArtifactGrant, match="invalid or expired"):
            verifier.verify(token)
    second, _ = service().issue(run, attempt, artifact())
    assert second != token  # Independent nonce, not a one-time redemption promise.
    assert KEY not in repr(service()) and KEY not in token


@pytest.mark.parametrize("ttl", [0, 29, 301, True, "120"])
def test_owner_cannot_request_an_unbounded_lifetime(ttl):
    with pytest.raises(ValueError):
        service().issue(uuid4(), uuid4(), artifact(), lifetime_seconds=ttl)


@pytest.mark.parametrize(
    "bad",
    [
        None,
        "",
        "Bearer fake",
        "x" * 2049,
        "a.b",
        "a.\n" + "a" * 43,
        "é." + "a" * 43,
        "a.b.c",
        "a=" + "a" * 50 + "." + "a" * 43,
    ],
)
def test_malformed_tokens_fail_with_a_fixed_message(bad):
    with pytest.raises(InvalidArtifactGrant) as exc:
        service().verify(bad)
    assert str(exc.value) == "Evidence link is invalid or expired."


def test_tampered_payload_signature_and_wrong_signature_lengths_are_rejected():
    token, _ = service().issue(uuid4(), uuid4(), artifact())
    payload, signature = token.split(".")
    for bad in (
        "A" + payload[1:] + "." + signature,
        payload + "." + signature[:-1],
        payload + "." + ("A" if signature[0] != "A" else "B") + signature[1:],
    ):
        with pytest.raises(InvalidArtifactGrant):
            service().verify(bad)


@pytest.mark.parametrize(
    "change",
    [
        {"version": 3},
        {"issued_at": True},
        {"issued_at": "1000"},
        {"expires_at": 1400},
        {"expires_at": 1001},
        {"expires_at": 999},
        {"run_id": "not-a-uuid"},
        {"artifact_id": "../../secret"},
        {"extra": "private-input"},
    ],
)
def test_even_signed_claims_must_match_the_bounded_profile(change):
    _, claims = service().issue(uuid4(), uuid4(), artifact())
    raw = {**claims.model_dump(mode="json"), **change}
    payload = encode(json.dumps(raw).encode())
    signature = encode(
        hmac.digest(KEY.encode(), b"testatlas:artifact-download:v2:" + payload.encode(), "sha256")
    )
    with pytest.raises(InvalidArtifactGrant):
        service().verify(payload + "." + signature)


def test_signed_invalid_json_is_rejected_after_signature_verification():
    for raw in (b"not json", b"\xff", b"[]"):
        payload = encode(raw)
        signature = encode(
            hmac.digest(
                KEY.encode(), b"testatlas:artifact-download:v2:" + payload.encode(), "sha256"
            )
        )
        with pytest.raises(InvalidArtifactGrant):
            service().verify(payload + "." + signature)


@pytest.mark.parametrize(
    "key,access",
    [("short-private-fixture-value", "x" * 32), (" " * 32, "x" * 32), (KEY, None), (KEY, KEY)],
)
def test_link_configuration_requires_separate_masked_secrets(key, access):
    with pytest.raises(ValidationError) as exc:
        Settings(_env_file=None, run_access_token=access, artifact_link_secret=key)
    assert key not in str(exc.value)
    with pytest.raises(ValueError):
        ArtifactGrants(SecretStr("short"))
    settings = Settings(_env_file=None, run_access_token="x" * 32, artifact_link_secret=KEY)
    assert KEY not in repr(settings) and KEY not in settings.model_dump_json()


def test_signing_algorithm_is_fixed_and_expiry_is_part_of_the_signature():
    token, _ = service().issue(uuid4(), uuid4(), artifact(), lifetime_seconds=300)
    payload, _ = token.split(".")
    raw = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    raw["expires_at"] += 1
    tampered = encode(json.dumps(raw).encode()) + "." + token.split(".")[1]
    with pytest.raises(InvalidArtifactGrant):
        service().verify(tampered)


def legacy_token(claims):
    raw = {**claims.model_dump(mode="json"), "version": 1}
    payload = encode(json.dumps(raw).encode())
    signature = encode(
        hmac.digest(KEY.encode(), b"testatlas:artifact-download:v1:" + payload.encode(), "sha256")
    )
    return payload + "." + signature


def test_legacy_v1_grants_keep_their_expiry_and_versions_cannot_be_downgraded():
    token, claims = service().issue(uuid4(), uuid4(), artifact())
    assert claims.version == 2
    legacy = legacy_token(claims)
    assert service().verify(legacy).version == 1
    with pytest.raises(InvalidArtifactGrant):
        service(1120).verify(legacy)
    payload, _ = token.split(".")
    # A v2 payload signed with the legacy domain is still rejected.
    mismatched = encode(
        hmac.digest(KEY.encode(), b"testatlas:artifact-download:v1:" + payload.encode(), "sha256")
    )
    with pytest.raises(InvalidArtifactGrant):
        service().verify(payload + "." + mismatched)
