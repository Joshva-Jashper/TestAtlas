"""Authenticated private intake and source review; no stored GitHub credentials or checkout."""

import asyncio
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Request

from testatlas.api.runs import _get, _store, require_run_access
from testatlas.api.source_plans import analyze_with_client
from testatlas.domain.modules import discover_repository_modules
from testatlas.domain.repository import GitHubRepositoryRef, parse_github_repository_url
from testatlas.domain.run_plan import SavedRunPlan
from testatlas.domain.source_analysis import SourceAnalysis
from testatlas.services.github_metadata import (
    GitHubRateLimited,
    GitHubUpstreamUnavailable,
    RepositoryUnavailable,
)
from testatlas.services.private_github import (
    PrivateGitHubAccess,
    PrivateRepositoryRequest,
    private_client,
)
from testatlas.services.setup_inference import infer_repository_setup
from testatlas.services.smoke_suite import build_run_plan

router = APIRouter(tags=["private repositories"], dependencies=[Depends(require_run_access)])


@router.post("/api/v1/private-repositories/runs", response_model=SavedRunPlan, status_code=201)
async def create_private_run(payload: PrivateRepositoryRequest, request: Request):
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
                    "Private repository checkout and execution are not enabled.",
                ),
            }
        )
        await asyncio.to_thread(_store(request).save, plan)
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
