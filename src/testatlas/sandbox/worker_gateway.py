"""Opt-in loopback control API for one explicitly assigned execution worker."""

import asyncio
import re
from contextlib import asynccontextmanager
from typing import Annotated, Literal
from urllib.parse import urlsplit
from uuid import UUID

from fastapi import Depends, FastAPI, HTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator

from testatlas.api.tenant_reads import identity
from testatlas.domain.execution import ExecutionAttempt
from testatlas.domain.execution_job import QueueExecutionRequest
from testatlas.domain.test_credentials import TestCredentials, required_secrets
from testatlas.sandbox.private_source import PrivateGitHubSource
from testatlas.services.execution_identity import validate_execution_identity
from testatlas.services.preflight import PreflightBusy
from testatlas.services.private_github import PrivateGitHubAccess
from testatlas.services.reviewed_execution import ExecutionReviewChanged, read_execution_review
from testatlas.services.supabase_identity import SupabaseIdentity, SupabaseIdentityVerifier

MAX_GATEWAY_BODY = 256 * 1024


def browser_origin(value):
    try:
        url = urlsplit(value)
        port = url.port
        if (
            not value.isascii()
            or any(c.isspace() for c in value)
            or url.username is not None
            or url.password is not None
            or not url.hostname
            or url.query
            or url.fragment
            or url.path not in ("", "/")
            or not re.fullmatch(r"[a-z0-9.-]+|::1", url.hostname)
            or (port is not None and not 1 <= port <= 65535)
            or not (
                url.scheme == "https"
                or (url.scheme == "http" and url.hostname in {"localhost", "127.0.0.1", "::1"})
            )
        ):
            raise ValueError()
    except (ValueError, AttributeError, TypeError):
        raise ValueError("Configure one HTTPS browser origin or HTTP loopback origin.") from None
    return value.rstrip("/")


class GatewayBoundary:
    """Bound request bodies and hide inputs/errors on every control response."""

    def __init__(self, app, *, origin):
        self.app, self.origin = app, origin

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        started = False

        async def private_send(message):
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
                headers = [
                    (k, v)
                    for k, v in message["headers"]
                    if k.lower()
                    not in {
                        b"cache-control",
                        b"referrer-policy",
                        b"vary",
                        b"x-content-type-options",
                    }
                ]
                message = {
                    **message,
                    "headers": [
                        *headers,
                        (b"cache-control", b"no-store"),
                        (b"referrer-policy", b"no-referrer"),
                        (b"vary", b"Authorization"),
                        (b"x-content-type-options", b"nosniff"),
                    ],
                }
            await send(message)

        async def error(code, detail):
            await JSONResponse({"detail": detail}, status_code=code)(scope, receive, private_send)

        headers = [(k.lower(), v) for k, v in scope["headers"]]
        origins = [v.decode("latin-1") for k, v in headers if k == b"origin"]
        if (
            len(origins) > 1
            or (origins and origins != [self.origin])
            or (b"sec-fetch-site", b"cross-site") in headers
        ):
            return await error(403, "Cross-origin worker requests are not allowed.")
        if scope["method"] == "POST" and [
            v.split(b";", 1)[0].strip().lower() for k, v in headers if k == b"content-type"
        ] != [b"application/json"]:
            return await error(415, "Worker requests require JSON.")
        body = bytearray()
        try:
            async with asyncio.timeout(10):
                while True:
                    message = await receive()
                    if message["type"] == "http.disconnect":
                        return
                    chunk = message.get("body", b"")
                    if len(body) + len(chunk) > MAX_GATEWAY_BODY:
                        return await error(413, "Worker request exceeds the size limit.")
                    body.extend(chunk)
                    if not message.get("more_body", False):
                        break
        except TimeoutError:
            return await error(408, "Worker request timed out.")
        delivered = False

        async def replay():
            nonlocal delivered
            if not delivered:
                delivered = True
                return {"type": "http.request", "body": bytes(body), "more_body": False}
            return await receive()

        try:
            await self.app(scope, replay, private_send)
        except Exception:
            if not started:
                await error(503, "Worker control unavailable.")
            # JSON control routes do not stream. Never log an upstream exception
            # that could contain request credentials; incomplete responses fail closed.


class ReviewedExecutionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    plan_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    latest_attempt_id: UUID | None
    allow_execution: Literal[True]
    private_access: PrivateGitHubAccess | None = Field(default=None, exclude=True, repr=False)
    test_credentials: TestCredentials | None = Field(default=None, exclude=True, repr=False)

    @field_validator("allow_execution", mode="before")
    @classmethod
    def explicit_execution(cls, value):
        if value is not True:
            raise ValueError("Explicit execution consent is required.")
        return value


def create_worker_gateway(service, verifier, *, origin, enabled=False, github_transport=None):
    if (
        not isinstance(service.store.owner_id, UUID)
        or not isinstance(verifier, SupabaseIdentityVerifier)
        or type(enabled) is not bool
    ):
        raise ValueError(
            "A fixed worker owner, verified Auth configuration and explicit mode are required."
        )
    origin = browser_origin(origin)

    @asynccontextmanager
    async def lifespan(app):
        try:
            yield
        finally:
            await service.close()

    app = FastAPI(
        lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None, redirect_slashes=False
    )
    app.state.tenant_identity_verifier = verifier
    app.state.immediate_execution_enabled = enabled
    app.add_middleware(GatewayBoundary, origin=origin)

    async def owner(user: Annotated[SupabaseIdentity, Depends(identity)]):
        if user.user_id != service.store.owner_id:
            raise HTTPException(404, "Worker unavailable.")

    @app.exception_handler(RequestValidationError)
    async def invalid(request, exc):
        return JSONResponse({"detail": "Invalid worker request."}, status_code=422)

    async def review(run_id):
        try:
            return await asyncio.to_thread(read_execution_review, service.store, run_id)
        except LookupError:
            raise HTTPException(404, "Saved plan not found.") from None
        except ValueError:
            raise HTTPException(409, "Saved execution review is inconsistent.") from None
        except Exception:
            raise HTTPException(503, "Saved execution review unavailable.") from None

    @app.get("/api/worker/v1/status", dependencies=[Depends(owner)])
    async def status():
        return {
            "enabled": app.state.immediate_execution_enabled,
            "backend_configured": service.backend is not None and service.policy is not None,
            "supports_credentials": getattr(service.backend, "supports_credentials", False) is True,
        }

    @app.get("/api/worker/v1/runs/{run_id}/requirements", dependencies=[Depends(owner)])
    async def requirements(run_id: UUID):
        plan, digest, latest = await review(run_id)
        return {
            "run_id": plan.run_id,
            "commit_sha": plan.inventory.commit_sha,
            "plan_sha256": digest,
            "latest_attempt_id": latest.attempt_id if latest else None,
            "latest_status": latest.status if latest else None,
            "repository_access": plan.repository_access,
            "suite_kind": plan.suite_kind,
            "test_count": len(plan.tests),
            "named_secrets": sorted(required_secrets(plan)),
            "api_bearer_tests": [case.test_id for case in plan.tests if case.requires_bearer],
        }

    @app.post(
        "/api/worker/v1/runs/{run_id}/executions",
        status_code=202,
        response_model=ExecutionAttempt,
        dependencies=[Depends(owner)],
    )
    async def start(run_id: UUID, payload: ReviewedExecutionRequest):
        if not app.state.immediate_execution_enabled:
            raise HTTPException(503, "Immediate execution is not enabled.")
        if service.backend is None or service.policy is None:
            raise HTTPException(503, "Isolated execution is not configured.")
        plan, digest, latest = await review(run_id)
        if digest != payload.plan_sha256 or payload.latest_attempt_id != (
            latest.attempt_id if latest else None
        ):
            raise HTTPException(409, "Execution review changed. Refresh requirements and history.")
        if (
            plan.suite_kind not in {"smoke", "contract", "interaction"}
            or not 1 <= len(plan.tests) <= 25
            or plan.setup.status != "ready"
        ):
            raise HTTPException(409, "A supported ready functional suite is required.")
        if (plan.repository_access == "private") != (payload.private_access is not None):
            raise HTTPException(422, "Supply private access only for a private plan.")
        credentials = payload.test_credentials
        if (
            payload.private_access is not None
            and credentials is not None
            and any(
                payload.private_access.github_token.get_secret_value() in v.get_secret_value()
                for v in (*credentials.values.values(), *credentials.api_bearer.values())
            )
        ):
            raise HTTPException(422, "Use separate application test credentials.")
        source = (
            PrivateGitHubSource(plan, payload.private_access, transport=github_transport)
            if payload.private_access
            else None
        )
        try:
            return await service.start(
                plan, credentials, private_source=source, review=(digest, payload.latest_attempt_id)
            )
        except ExecutionReviewChanged:
            raise HTTPException(
                409, "Execution review changed. Refresh requirements and history."
            ) from None
        except PreflightBusy:
            raise HTTPException(409, "Worker busy or awaiting cleanup reconciliation.") from None
        except ValueError:
            raise HTTPException(
                422, "Credentials do not match the reviewed suite or worker."
            ) from None
        except Exception:
            raise HTTPException(503, "Immediate execution admission unavailable.") from None

    async def saved_attempt(run_id, attempt_id):
        plan, _, _ = await review(run_id)
        try:
            attempt = await asyncio.to_thread(service.store.get_execution, run_id, attempt_id)
            if attempt is None:
                raise HTTPException(404, "Execution not found.")
            validate_execution_identity(plan, attempt, attempt_id)
            return attempt
        except ValueError:
            raise HTTPException(409, "Saved execution identity is inconsistent.") from None

    @app.get(
        "/api/worker/v1/runs/{run_id}/executions/{attempt_id}",
        response_model=ExecutionAttempt,
        dependencies=[Depends(owner)],
    )
    async def result(run_id: UUID, attempt_id: UUID):
        return await saved_attempt(run_id, attempt_id)

    @app.post(
        "/api/worker/v1/runs/{run_id}/executions/{attempt_id}/cancel",
        response_model=ExecutionAttempt,
        dependencies=[Depends(owner)],
    )
    async def cancel(run_id: UUID, attempt_id: UUID, payload: QueueExecutionRequest):
        attempt = await saved_attempt(run_id, attempt_id)
        async with service.lock:
            if attempt.status == "running":
                latest = await asyncio.to_thread(service.store.latest_execution, run_id)
                task = service.tasks.get(run_id)
                if latest is None or latest.attempt_id != attempt_id or task is None or task.done():
                    raise HTTPException(
                        409,
                        "Execution is not active here. Review history and reconciliation.",
                    )
                await service.cancel(run_id)
        return await saved_attempt(run_id, attempt_id)

    return app
