"""Authenticated private intake and execution with request-only GitHub credentials."""

import asyncio
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, model_validator

from testatlas.api.runs import _get, _store, require_run_access
from testatlas.api.source_plans import analyze_with_client
from testatlas.domain.dom_discovery import BrowserDiscoveryRequest
from testatlas.domain.execution import ExecutionAttempt
from testatlas.domain.modules import discover_repository_modules
from testatlas.domain.preflight import PreflightAttempt
from testatlas.domain.repository import GitHubRepositoryRef, parse_github_repository_url
from testatlas.domain.run_plan import SavedRunPlan
from testatlas.domain.source_analysis import SourceAnalysis
from testatlas.domain.test_credentials import TestCredentials
from testatlas.sandbox.private_source import PrivateGitHubSource
from testatlas.services.browser_discovery import discovery_plan
from testatlas.services.github_metadata import (
    GitHubRateLimited,
    GitHubUpstreamUnavailable,
    RepositoryUnavailable,
)
from testatlas.services.preflight import PreflightBusy
from testatlas.services.private_github import (
    PrivateGitHubAccess,
    PrivateRepositoryRequest,
    private_client,
)
from testatlas.services.setup_inference import infer_repository_setup
from testatlas.services.smoke_suite import build_run_plan
from testatlas.services.worker_tasks import durable_write

router = APIRouter(tags=["private repositories"], dependencies=[Depends(require_run_access)])


@router.post("/api/v1/private-repositories/runs", response_model=SavedRunPlan, status_code=201)
async def create_private_run(payload: PrivateRepositoryRequest, request: Request):
    plan = await inspect_private_repository(payload, request)
    await durable_write(_store(request).save, plan)
    return plan


async def inspect_private_repository(payload: PrivateRepositoryRequest, request: Request):
    try:
        repository = parse_github_repository_url(payload.repository_url)
    except ValueError:
        raise HTTPException(422, "Enter a supported GitHub repository URL.") from None
    try:
        async with asyncio.timeout(request.app.state.github_total_timeout_seconds):
            async with private_client(request, repository, payload) as client:
                metadata = await client.inspect(repository)
                if not metadata.private:
                    raise HTTPException(409, "Use public intake for public repositories.")
                snapshot = await client.inspect_setup(repository, metadata.default_branch)
                paths = await client.list_commit_files(repository, snapshot.commit_sha)
        plan = build_run_plan(
            uuid4(),
            discover_repository_modules(repository, snapshot.commit_sha, paths),
            infer_repository_setup(snapshot),
        )
        plan = plan.model_copy(
            update={
                "repository_access": "private",
                "limitations": (
                    *plan.limitations,
                    "Private source analysis requires request-only GitHub credentials. "
                    "Immediate checkout and execution require a new request-only credential; "
                    "queued private execution is not supported.",
                ),
            }
        )
        return plan
    except TimeoutError:
        raise HTTPException(504, "Private repository inspection exceeded the time limit.") from None
    except RepositoryUnavailable:
        raise HTTPException(
            404, "Private repository access is unavailable or unauthorized."
        ) from None
    except GitHubRateLimited:
        raise HTTPException(503, "GitHub API rate limit reached; try again later.") from None
    except GitHubUpstreamUnavailable:
        raise HTTPException(502, "Private repository inspection could not be verified.") from None
    except ValueError:
        raise HTTPException(
            422, "Private repository setup exceeds the supported profile."
        ) from None


@router.post(
    "/api/v1/runs/{run_id}/private-analysis", response_model=SourceAnalysis, status_code=201
)
async def analyze_private_run(run_id: UUID, payload: PrivateGitHubAccess, request: Request):
    plan = await _get(request, run_id)
    if plan.repository_access != "private":
        raise HTTPException(409, "Use public analysis for this saved run.")
    repository = GitHubRepositoryRef(*plan.inventory.repository.split("/"))
    async with private_client(request, repository, payload) as client:
        return await analyze_with_client(plan, request, client)


class PrivateExecutionRequest(PrivateGitHubAccess):
    test_credentials: TestCredentials | None = Field(default=None, exclude=True, repr=False)


def checkout_source(plan, payload, request):
    if plan.repository_access != "private":
        raise HTTPException(409, "Use public execution for this saved run.")
    return PrivateGitHubSource(plan, payload, transport=request.app.state.github_transport)


@router.post(
    "/api/v1/runs/{run_id}/private-preflight", response_model=PreflightAttempt, status_code=202
)
async def private_preflight(run_id: UUID, payload: PrivateGitHubAccess, request: Request):
    plan = await _get(request, run_id)
    source = checkout_source(plan, payload, request)
    try:
        return await request.app.state.preflight_service.start(plan, private_source=source)
    except PreflightBusy as exc:
        raise HTTPException(409, str(exc)) from None


@router.post(
    "/api/v1/runs/{run_id}/private-executions", response_model=ExecutionAttempt, status_code=202
)
async def private_execution(run_id: UUID, payload: PrivateExecutionRequest, request: Request):
    plan = await _get(request, run_id)
    source = checkout_source(plan, payload, request)
    credentials = payload.test_credentials
    # Never forward the checkout credential as an application test secret.
    if credentials is not None and any(
        payload.github_token.get_secret_value() in value.get_secret_value()
        for value in (*credentials.values.values(), *credentials.api_bearer.values())
    ):
        source.discard()
        raise HTTPException(422, "Use separate application test credentials.")
    try:
        return await request.app.state.execution_service.start(
            plan, credentials, private_source=source
        )
    except PreflightBusy as exc:
        raise HTTPException(409, str(exc)) from None
    except ValueError:
        raise HTTPException(
            422, "Credentials do not match this run or worker capability."
        ) from None


class PrivateBrowserDiscoveryRequest(PrivateGitHubAccess):
    selection: BrowserDiscoveryRequest = Field(default_factory=BrowserDiscoveryRequest)

    @model_validator(mode="after")
    def credential_free_paths(self):
        if any(self.github_token.get_secret_value() in path for path in self.selection.paths):
            raise ValueError("Inspection paths must not contain the checkout credential.")
        return self


class StartedPrivateDiscovery(BaseModel):
    model_config = ConfigDict(extra="forbid")
    plan: SavedRunPlan
    attempt: ExecutionAttempt


@router.post(
    "/api/v1/runs/{run_id}/private-browser-discovery",
    response_model=StartedPrivateDiscovery,
    status_code=202,
)
async def start_private_browser_discovery(
    run_id: UUID, payload: PrivateBrowserDiscoveryRequest, request: Request
):
    parent = await _get(request, run_id)
    if parent.repository_access != "private":
        raise HTTPException(409, "Use public browser discovery for this saved run.")
    if parent.suite_kind == "discovery":
        raise HTTPException(409, "Start inspection from an application test plan.")
    if parent.setup.status != "ready":
        raise HTTPException(409, "Resolve application setup blockers before browser discovery.")
    service = request.app.state.execution_service
    if service.backend is None or service.policy is None:
        raise HTTPException(503, "Configure an isolated execution worker before browser discovery.")
    plan = discovery_plan(parent, payload.selection)
    source = checkout_source(plan, payload, request)
    try:
        await durable_write(_store(request).save, plan)
        attempt = await service.start(plan, private_source=source)
    except PreflightBusy:
        source.discard()
        # Keep a credential-free draft for retry; tell the caller its identity.
        raise HTTPException(
            409,
            {
                "message": "Worker busy or awaiting reconciliation; inspection draft was saved.",
                "run_id": str(plan.run_id),
            },
        ) from None
    except BaseException:
        source.discard()
        raise
    return StartedPrivateDiscovery(plan=plan, attempt=attempt)
