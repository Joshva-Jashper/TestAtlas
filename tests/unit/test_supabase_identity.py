import asyncio
from uuid import UUID

import httpx
import pytest
from pydantic import SecretStr

from testatlas.services.supabase_identity import (
    AuthenticationRejected,
    IdentityUnavailable,
    SupabaseIdentityVerifier,
)

REF = "a" * 20
USER = {
    "id": "11111111-1111-4111-8111-111111111111",
    "aud": "authenticated",
    "role": "authenticated",
    "is_anonymous": False,
}


def verifier(handler):
    return SupabaseIdentityVerifier(
        REF, SecretStr("sb_publishable_fixture"), transport=httpx.MockTransport(handler)
    )


@pytest.mark.asyncio
async def test_auth_server_identity_ignores_user_metadata_and_preserves_no_token():
    def handler(request):
        assert str(request.url) == f"https://{REF}.supabase.co/auth/v1/user"
        assert request.method == "GET" and request.content == b""
        assert request.headers["authorization"] == "Bearer fixture-token"
        assert request.headers["apikey"] == "sb_publishable_fixture"
        return httpx.Response(200, json={**USER, "user_metadata": {"id": "other", "role": "admin"}})

    identity = await verifier(handler).verify(SecretStr("fixture-token"))
    assert identity.user_id == UUID(USER["id"])
    assert "fixture-token" not in repr(identity)


@pytest.mark.parametrize("status", [400, 401, 403, 302, 429, 500])
@pytest.mark.asyncio
async def test_error_responses_are_bounded_and_redirects_not_followed(status):
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(
            status,
            json={"detail": "private-upstream-detail"},
            headers={"location": "https://other.invalid/token"},
        )

    expected = AuthenticationRejected if status in {400, 401, 403} else IdentityUnavailable
    with pytest.raises(expected) as error:
        await verifier(handler).verify(SecretStr("fixture-token"))
    assert len(seen) == 1
    assert "private-upstream-detail" not in str(error.value)


@pytest.mark.parametrize(
    "changes", [{"is_anonymous": True}, {"is_anonymous": None}, {"role": "service_role"}]
)
@pytest.mark.asyncio
async def test_anonymous_or_privileged_principals_are_rejected(changes):
    with pytest.raises(AuthenticationRejected):
        await verifier(lambda _: httpx.Response(200, json={**USER, **changes})).verify(
            SecretStr("x")
        )


@pytest.mark.parametrize(
    "body", [[], {**USER, "id": "bad"}, {**USER, "id": 1}, {**USER, "aud": "other"}]
)
@pytest.mark.asyncio
async def test_malformed_user_is_unavailable(body):
    with pytest.raises(IdentityUnavailable):
        await verifier(lambda _: httpx.Response(200, json=body)).verify(SecretStr("x"))


@pytest.mark.parametrize(
    "token", ["raw-token", SecretStr(""), SecretStr("x\nheader"), SecretStr("x" * 8193)]
)
@pytest.mark.asyncio
async def test_invalid_token_never_leaves_service(token):
    def handler(_):
        pytest.fail("Invalid token must not be transmitted")

    with pytest.raises(AuthenticationRejected):
        await verifier(handler).verify(token)


@pytest.mark.parametrize(
    "content,media",
    [(b"{", "application/json"), (b"x" * 65537, "application/json"), (b"<html>", "text/html")],
)
@pytest.mark.asyncio
async def test_invalid_or_oversized_body_is_not_an_identity(content, media):
    with pytest.raises(IdentityUnavailable):
        await verifier(
            lambda _: httpx.Response(200, content=content, headers={"content-type": media})
        ).verify(SecretStr("x"))


@pytest.mark.asyncio
async def test_transport_error_does_not_expose_request_details():
    def handler(_):
        raise httpx.ConnectError("private-token-in-error")

    with pytest.raises(IdentityUnavailable) as error:
        await verifier(handler).verify(SecretStr("x"))
    assert str(error.value) == "Identity service unavailable."
    assert error.value.__suppress_context__


@pytest.mark.parametrize(
    "ref,key",
    [
        ("../other", SecretStr("sb_publishable_x")),
        (REF, SecretStr("sb_secret_not_allowed")),
        (REF, "raw"),
    ],
)
def test_config_rejects_other_hosts_and_privileged_keys(ref, key):
    with pytest.raises(ValueError):
        SupabaseIdentityVerifier(ref, key)


@pytest.mark.asyncio
async def test_total_deadline_cancels_slow_identity_lookup(monkeypatch):
    from testatlas.services import supabase_identity

    wait_for = asyncio.wait_for

    async def bounded_wait(awaitable, **kwargs):
        assert kwargs == {"timeout": 10}
        return await wait_for(awaitable, timeout=0.001)

    async def slow(_):
        await asyncio.sleep(1)
        return httpx.Response(200, json=USER)

    monkeypatch.setattr(supabase_identity.asyncio, "wait_for", bounded_wait)
    with pytest.raises(IdentityUnavailable):
        await verifier(slow).verify(SecretStr("x"))
