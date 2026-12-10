from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic_ai import Agent

from testatlas.ai.planning import CandidateTestSet
from testatlas.ai.provider_config import (
    build_configured_candidate_test_agent,
    close_configured_candidate_test_agent,
)
from testatlas.api.execution_comparisons import router as comparison_router
from testatlas.api.failure_explanations import router as failure_router
from testatlas.api.repositories import router as repositories_router
from testatlas.api.runs import router as runs_router
from testatlas.api.source_plans import router as source_plans_router
from testatlas.config import Settings, get_settings
from testatlas.domain.modules import RepositoryModuleMap
from testatlas.services.execution import ExecutionService
from testatlas.services.github_metadata import GitHubMetadataClient, build_github_http_client
from testatlas.services.preflight import PreflightService, SetupBackend, WorkerPolicy
from testatlas.services.run_store import RunPlanStore
from testatlas.web.dashboard import (
    DashboardModuleSource,
    EmptyDashboardModuleSource,
)
from testatlas.web.dashboard import (
    router as dashboard_router,
)


def create_app(
    *,
    settings: Settings | None = None,
    github_transport: httpx.AsyncBaseTransport | None = None,
    dashboard_module_source: DashboardModuleSource | None = None,
    candidate_test_agent: Agent[RepositoryModuleMap, CandidateTestSet] | None = None,
    preflight_backend: SetupBackend | None = None,
    preflight_policy: WorkerPolicy | None = None,
    execution_backend=None,
    source_test_agent=None,
    failure_test_agent=None,
) -> FastAPI:
    app_settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        http_client = build_github_http_client(
            timeout_seconds=app_settings.github_timeout_seconds,
            user_agent=app_settings.github_user_agent,
            transport=github_transport,
        )
        app.state.github_http_client = http_client
        app.state.github_metadata_client = GitHubMetadataClient(http_client)
        app.state.github_total_timeout_seconds = app_settings.github_total_timeout_seconds
        app.state.run_access_token = app_settings.run_access_token
        if app_settings.run_access_token is not None:
            app.state.run_plan_store = RunPlanStore(app_settings.run_database_path)
            app.state.run_plan_store.initialize_analysis()
            app.state.run_plan_store.initialize_failure_rankings()
            app.state.preflight_service = PreflightService(
                app.state.run_plan_store, backend=preflight_backend, policy=preflight_policy
            )
            app.state.execution_service = ExecutionService(
                app.state.run_plan_store, backend=execution_backend, policy=preflight_policy
            )
        managed_agent = None
        try:
            if candidate_test_agent is None:
                managed_agent = build_configured_candidate_test_agent(app_settings)
                app.state.candidate_test_agent = managed_agent
            yield
        finally:
            try:
                if managed_agent is not None:
                    await close_configured_candidate_test_agent(managed_agent)
            finally:
                if app_settings.run_access_token is not None:
                    await app.state.preflight_service.close()
                    await app.state.execution_service.close()
                await http_client.aclose()

    app = FastAPI(
        title=app_settings.app_name,
        version="0.1.0",
        description="Repository intake and evidence-first automated testing.",
        lifespan=lifespan,
    )
    app.state.dashboard_module_source = dashboard_module_source or EmptyDashboardModuleSource()
    app.state.candidate_test_agent = candidate_test_agent
    app.state.source_test_agent = source_test_agent
    app.state.failure_test_agent = failure_test_agent
    from testatlas.ai.byok import provider_registry

    app.state.provider_registry = provider_registry(app_settings.ai_compatible_endpoints)
    app.state.planning_total_timeout_seconds = app_settings.planning_total_timeout_seconds

    @app.exception_handler(RequestValidationError)
    async def private_request_errors(request: Request, exc: RequestValidationError):
        # Never echo request inputs, especially a BYOK credential, in validation responses.
        if request.method == "POST" and request.url.path.endswith(("/executions", "/jobs")):
            # Dynamic credential-map keys and unknown-field locations are also untrusted inputs.
            return JSONResponse(
                status_code=422,
                content={"detail": "Invalid execution credentials or run identifier."},
            )
        errors = [{key: error[key] for key in ("loc", "msg", "type")} for error in exc.errors()]
        return JSONResponse(status_code=422, content={"detail": errors})

    app.include_router(repositories_router)
    app.include_router(source_plans_router)
    app.include_router(comparison_router)
    app.include_router(failure_router)
    app.include_router(runs_router)

    @app.middleware("http")
    async def private_run_responses(request: Request, call_next):
        response = await call_next(request)
        if request.url.path.startswith(("/api/v1/runs", "/dashboard/runs")):
            response.headers["Cache-Control"] = "no-store"
        return response

    app.include_router(dashboard_router)

    @app.get("/health/live", tags=["health"])
    async def live() -> dict[str, str]:
        return {"status": "ok"}

    return app


app = create_app()
