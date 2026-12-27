"""Online Supabase user identity verification; authorization never uses editable metadata."""

import asyncio
import json
import re
from dataclasses import dataclass
from uuid import UUID

import httpx
from pydantic import SecretStr


class AuthenticationRejected(ValueError):
    pass


class IdentityUnavailable(RuntimeError):
    pass


@dataclass(frozen=True)
class SupabaseIdentity:
    user_id: UUID


class SupabaseIdentityVerifier:
    def __init__(self, project_ref: str, publishable_key: SecretStr, *, transport=None):
        if not isinstance(project_ref, str) or not re.fullmatch(r"[a-z]{20}", project_ref):
            raise ValueError("A hosted Supabase project reference is required.")
        if not isinstance(publishable_key, SecretStr) or not re.fullmatch(
            r"sb_publishable_[A-Za-z0-9_-]{1,512}", publishable_key.get_secret_value()
        ):
            raise ValueError("A Supabase publishable key is required.")
        self._url = f"https://{project_ref}.supabase.co/auth/v1/user"
        self._key = publishable_key
        self._transport = transport

    async def verify(self, token: SecretStr) -> SupabaseIdentity:
        if not isinstance(token, SecretStr):
            raise AuthenticationRejected("Authentication rejected.")
        value = token.get_secret_value()
        if not 1 <= len(value) <= 8192 or any(not 33 <= ord(ch) <= 126 for ch in value):
            raise AuthenticationRejected("Authentication rejected.")
        try:
            return await asyncio.wait_for(self._lookup(value), timeout=10)
        except AuthenticationRejected:
            raise
        except (httpx.HTTPError, TimeoutError, ValueError, TypeError, KeyError, RecursionError):
            raise IdentityUnavailable("Identity service unavailable.") from None

    async def _lookup(self, value):
        async with httpx.AsyncClient(
            transport=self._transport,
            timeout=8,
            follow_redirects=False,
            headers={"apikey": self._key.get_secret_value(), "Authorization": f"Bearer {value}"},
        ) as client:
            async with client.stream("GET", self._url) as response:
                if response.status_code in {400, 401, 403}:
                    raise AuthenticationRejected("Authentication rejected.")
                if (
                    response.status_code != 200
                    or response.headers.get("content-type", "").split(";")[0].strip().lower()
                    != "application/json"
                ):
                    raise IdentityUnavailable("Identity service unavailable.")
                body = bytearray()
                async for chunk in response.aiter_bytes(chunk_size=8192):
                    body.extend(chunk)
                    if len(body) > 65536:
                        raise IdentityUnavailable("Identity service unavailable.")
        user = json.loads(body)
        if not isinstance(user, dict):
            raise IdentityUnavailable("Identity service unavailable.")
        if user.get("is_anonymous") is not False or user.get("role") != "authenticated":
            raise AuthenticationRejected("Authentication rejected.")
        if user.get("aud") != "authenticated" or not isinstance(user.get("id"), str):
            raise IdentityUnavailable("Identity service unavailable.")
        return SupabaseIdentity(user_id=UUID(user["id"]))
