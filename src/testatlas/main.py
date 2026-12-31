from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic_ai import Agent
from starlette.exceptions import HTTPException as StarletteHTTPException

from testatlas.ai.planning import CandidateTestSet
from testatlas.ai.provider_config import (
    build_configured_candidate_test_agent,
    close_configured_candidate_test_agent,
)
from testatlas.api.accounts import router as accounts_router
from testatlas.api.evidence_downloads import router as evidence_download_router
from testatlas.api.execution_comparisons import router as comparison_router
from testatlas.api.failure_explanations import router as failure_router
from testatlas.api.health import router as health_router
from testatlas.api.private_repositories import router as private_repository_router
from testatlas.api.repositories import router as repositories_router
from testatlas.api.runs import router as runs_router
from testatlas.api.source_plans import router as source_plans_router
from testatlas.api.tenant_ai_proposals import router as tenant_ai_router
from testatlas.api.tenant_evidence_retention import router as tenant_retention_router
from testatlas.api.tenant_evidence_storage import router as tenant_storage_router
from testatlas.api.tenant_execution import router as tenant_execution_router
from testatlas.api.tenant_execution_history import router as tenant_history_router
from testatlas.api.tenant_failure_prioritization import router as tenant_failure_router
from testatlas.api.tenant_private_repositories import router as tenant_private_router
from testatlas.api.tenant_reads import router as tenant_reads_router
from testatlas.api.tenant_source_plans import router as tenant_source_router
from testatlas.config import Settings, get_settings
from testatlas.domain.modules import RepositoryModuleMap
from testatlas.services.artifact_grants import ArtifactGrants
from testatlas.services.artifact_links import ArtifactLinkStore
from testatlas.services.execution import ExecutionService
from testatlas.services.github_metadata import GitHubMetadataClient, build_github_http_client
from testatlas.services.preflight import PreflightService, SetupBackend, WorkerPolicy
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
    workspace_connection_factory=None,
    tenant_identity_verifier=None,
    tenant_postgres_connection_factory=None,
    tenant_plan_creation_enabled: bool = False,
    tenant_execution_enabled: bool = False,
) -> FastAPI:
    app_settings = settings or get_settings()
    from testatlas.services.tenant_runtime import build_tenant_runtime

    configured_verifier, configured_factory = build_tenant_runtime(app_settings)
    if configured_verifier is not None and (
        tenant_identity_verifier is not None
        or tenant_postgres_connection_factory is not None
        or tenant_plan_creation_enabled is True
        or tenant_execution_enabled is True
    ):
        raise ValueError("Tenant runtime configuration cannot mix with injected tenant components.")
    if configured_verifier is not None:
        tenant_identity_verifier = configured_verifier
        tenant_postgres_connection_factory = configured_factory
        tenant_plan_creation_enabled = app_settings.tenant_plan_creation_enabled
        tenant_execution_enabled = app_settings.tenant_execution_enabled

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
        app.state.artifact_grants = (
            ArtifactGrants(app_settings.artifact_link_secret)
            if app_settings.artifact_link_secret
            else None
        )
        app.state.run_access_token = app_settings.run_access_token
        if app_settings.run_access_token is not None:
            from testatlas.services.tenant_runtime import build_workspace_store

            app.state.run_plan_store = build_workspace_store(
                app_settings, workspace_connection_factory
            )
            app.state.artifact_links = ArtifactLinkStore(app.state.run_plan_store)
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
    app.state.github_transport = github_transport
    app.state.dashboard_module_source = dashboard_module_source or EmptyDashboardModuleSource()
    app.state.candidate_test_agent = candidate_test_agent
    app.state.source_test_agent = source_test_agent
    app.state.failure_test_agent = failure_test_agent
    app.state.account_public_config = (
        {
            "url": f"https://{app_settings.tenant_project_ref}.supabase.co",
            "publishable_key": app_settings.tenant_publishable_key.get_secret_value(),
        }
        if app_settings.tenant_project_ref is not None
        else None
    )
    app.state.tenant_identity_verifier = tenant_identity_verifier
    app.state.tenant_postgres_connection_factory = tenant_postgres_connection_factory
    app.state.tenant_plan_creation_enabled = tenant_plan_creation_enabled is True
    app.state.tenant_execution_enabled = tenant_execution_enabled is True
    app.state.tenant_immediate_controls_enabled = app_settings.tenant_immediate_controls_enabled
    app.state.tenant_password_recovery_enabled = app_settings.tenant_password_recovery_enabled
    app.state.tenant_oauth_providers = app_settings.tenant_oauth_providers

    from testatlas.ai.byok import provider_registry

    app.state.provider_registry = provider_registry(app_settings.ai_compatible_endpoints)
    app.state.planning_total_timeout_seconds = app_settings.planning_total_timeout_seconds

    @app.get("/", include_in_schema=False)
    async def workspace_home():
        destination = (
            "/account"
            if (
                app.state.account_public_config is not None
                and app.state.tenant_postgres_connection_factory is not None
            )
            else "/dashboard/runs"
        )
        return RedirectResponse(destination, headers={"Cache-Control": "no-store"})

    @app.exception_handler(StarletteHTTPException)
    async def workspace_errors(request: Request, exc: StarletteHTTPException):
        if request.url.path.startswith("/dashboard/"):
            from html import escape

            from testatlas.api.runs import _page
            from testatlas.web.workspace import document

            response = _page(
                document(
                    "Workspace unavailable",
                    '<section class="panel"><h1>Workspace unavailable</h1>'
                    f'<p role="alert">{escape(str(exc.detail))}</p>'
                    "<p>Saved work is unchanged. Check your private run access configuration "
                    'or return to your saved runs.</p><a class="button" href="/dashboard/runs">'
                    "Open saved runs</a></section>",
                    script=False,
                ),
            )
            response.status_code = exc.status_code
            response.headers.update(exc.headers or {})
            return response
        return JSONResponse(
            {"detail": exc.detail}, status_code=exc.status_code, headers=exc.headers
        )

    @app.exception_handler(RequestValidationError)
    async def private_request_errors(request: Request, exc: RequestValidationError):
        if request.method == "POST" and request.url.path.startswith("/api/v2/"):
            return JSONResponse(status_code=422, content={"detail": "Invalid tenant request."})
        # Never echo request inputs, especially a BYOK credential, in validation responses.
        if request.method == "POST" and request.url.path.endswith(("/executions", "/jobs")):
            # Dynamic credential-map keys and unknown-field locations are also untrusted inputs.
            return JSONResponse(
                status_code=422,
                content={"detail": "Invalid execution credentials or run identifier."},
            )
        if request.url.path.startswith("/api/v1/private-repositories") or request.url.path.endswith(
            (
                "/private-analysis",
                "/private-preflight",
                "/private-executions",
                "/private-browser-discovery",
            )
        ):
            return JSONResponse(
                status_code=422, content={"detail": "Invalid private repository request."}
            )
        if request.url.path == "/api/v1/evidence-storage":
            return JSONResponse(
                status_code=422, content={"detail": "Invalid evidence storage policy request."}
            )
        if request.method == "POST" and request.url.path.endswith("/link"):
            return JSONResponse(
                status_code=422, content={"detail": "Invalid evidence link request."}
            )
        errors = [{key: error[key] for key in ("loc", "msg", "type")} for error in exc.errors()]
        return JSONResponse(status_code=422, content={"detail": errors})

    app.include_router(accounts_router)
    app.include_router(repositories_router)
    app.include_router(source_plans_router)
    app.include_router(comparison_router)
    app.include_router(failure_router)
    app.include_router(health_router)
    app.include_router(tenant_reads_router)
    app.include_router(tenant_source_router)
    app.include_router(tenant_private_router)
    app.include_router(tenant_ai_router)
    app.include_router(tenant_execution_router)
    app.include_router(tenant_history_router)
    app.include_router(tenant_failure_router)
    app.include_router(tenant_storage_router)
    app.include_router(tenant_retention_router)
    app.include_router(runs_router)
    app.include_router(private_repository_router)
    app.include_router(evidence_download_router)

    @app.middleware("http")
    async def private_run_responses(request: Request, call_next):
        response = await call_next(request)
        if request.url.path.startswith(
            (
                "/api/v1/runs",
                "/api/v2/",
                "/dashboard",
                "/api/v1/evidence-downloads",
                "/api/v1/evidence-storage",
                "/api/v1/private-repositories",
                "/evidence-download",
                "/health/ready",
            )
        ):
            response.headers["Cache-Control"] = "no-store"
            response.headers["Referrer-Policy"] = "no-referrer"
        if request.url.path.startswith("/api/v2/"):
            response.headers.add_vary_header("Authorization")
        return response

    app.include_router(dashboard_router)

    @app.get("/health/live", tags=["health"])
    async def live() -> dict[str, str]:
        return {"status": "ok"}

    return app


app = create_app()
