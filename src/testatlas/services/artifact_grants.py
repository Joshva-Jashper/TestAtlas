"""Fixed-algorithm, short-lived capabilities for exactly one saved artifact."""

import base64
import binascii
import hashlib
import hmac
import json
import re
import secrets
import time
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, SecretStr


class InvalidArtifactGrant(ValueError):
    pass


class ArtifactGrant(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    version: int = Field(strict=True, ge=1, le=2)
    run_id: UUID
    attempt_id: UUID
    artifact_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    metadata_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    issued_at: int = Field(strict=True, ge=0)
    expires_at: int = Field(strict=True, ge=0)
    nonce: str = Field(pattern=r"^[0-9a-f]{32}$")


def metadata_digest(artifact):
    return hashlib.sha256(artifact.model_dump_json().encode()).hexdigest()


def encode(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


class ArtifactGrants:
    def __init__(self, key: SecretStr, *, clock=None):
        value = key.get_secret_value()
        if not 32 <= len(value) <= 256 or len(value.strip()) < 32:
            raise ValueError("Evidence link secret exceeds the supported profile.")
        self._key = value.encode()
        self.clock = clock or time.time

    def issue(self, run_id, attempt_id, artifact, *, lifetime_seconds=120):
        if type(lifetime_seconds) is not int or not 30 <= lifetime_seconds <= 300:
            raise ValueError("Artifact grant lifetime is outside the supported profile.")
        now = int(self.clock())
        claims = ArtifactGrant(
            version=2,
            run_id=run_id,
            attempt_id=attempt_id,
            artifact_id=artifact.artifact_id,
            metadata_sha256=metadata_digest(artifact),
            issued_at=now,
            expires_at=now + lifetime_seconds,
            nonce=secrets.token_hex(16),
        )
        payload = encode(claims.model_dump_json().encode())
        signature = encode(
            hmac.digest(
                self._key, b"testatlas:artifact-download:v2:" + payload.encode("ascii"), "sha256"
            )
        )
        return payload + "." + signature, claims

    def verify(self, token):
        try:
            if (
                not isinstance(token, str)
                or len(token) > 2048
                or not re.fullmatch(r"[A-Za-z0-9_-]+\.[A-Za-z0-9_-]{43}", token)
            ):
                raise ValueError("Invalid token encoding")
            payload, signature = token.split(".")
            matched_version = None
            for version in (1, 2):
                expected = encode(
                    hmac.digest(
                        self._key,
                        f"testatlas:artifact-download:v{version}:".encode()
                        + payload.encode("ascii"),
                        "sha256",
                    )
                )
                if hmac.compare_digest(signature, expected):
                    matched_version = version
            if matched_version is None:
                raise ValueError("Invalid signature")
            decoded = base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4))
            if encode(decoded) != payload:
                raise ValueError("Noncanonical token")
            # Verify the signature before parsing any claims.
            claims = ArtifactGrant.model_validate(json.loads(decoded))
            now = int(self.clock())
            if not (
                claims.version == matched_version
                and claims.issued_at <= now < claims.expires_at
                and 30 <= claims.expires_at - claims.issued_at <= 300
            ):
                raise ValueError("Expired or future token")
            return claims
        except (ValueError, TypeError, binascii.Error, UnicodeError, RecursionError):
            raise InvalidArtifactGrant("Evidence link is invalid or expired.") from None
