"""Public account entry points expose only the validated publishable Auth configuration."""

from importlib.resources import files

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response

from testatlas.api.runs import _page
from testatlas.web.accounts import account_page, oauth_callback_page

router = APIRouter(tags=["accounts"])


def available(request):
    state = request.app.state
    return (
        state.account_public_config is not None
        and state.tenant_identity_verifier is not None
        and state.tenant_postgres_connection_factory is not None
    )


@router.get("/api/v2/auth/config")
async def configuration(request: Request):
    if not available(request):
        raise HTTPException(503, "Account workspace is not configured.")
    return {
        **request.app.state.account_public_config,
        "plan_creation_enabled": request.app.state.tenant_plan_creation_enabled,
        "password_recovery_enabled": request.app.state.tenant_password_recovery_enabled,
        "oauth_providers": request.app.state.tenant_oauth_providers,
        "immediate_controls_enabled": request.app.state.tenant_immediate_controls_enabled,
    }


@router.get("/account", include_in_schema=False)
@router.get("/login", include_in_schema=False)
@router.get("/register", include_in_schema=False)
async def account(request: Request):
    response = _page(account_page(register=request.url.path == "/register"))
    origin = request.app.state.account_public_config
    policy = response.headers["Content-Security-Policy"]
    if origin is not None:
        policy = policy.replace("connect-src 'self'", f"connect-src 'self' {origin['url']}")
    response.headers["Content-Security-Policy"] = policy
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


@router.get("/assets/account.js", include_in_schema=False)
async def script():
    return Response(
        files("testatlas.web").joinpath("assets/account.js").read_bytes(),
        media_type="text/javascript",
        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
    )


@router.get("/account/oauth/callback", include_in_schema=False)
async def oauth_callback():
    response = _page(oauth_callback_page())
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


@router.get("/assets/oauth-callback.js", include_in_schema=False)
async def oauth_script():
    return Response(
        files("testatlas.web").joinpath("assets/oauth-callback.js").read_bytes(),
        media_type="text/javascript",
        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
    )
