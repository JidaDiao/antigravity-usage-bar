from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request, Response, status

from app.config import APP_VERSION
from app.db import get_app_settings
from app.deps import get_client_ip, get_runtime, is_https_request, resolve_session
from app.schemas import LoginRequest
from app.security import SESSION_COOKIE_NAME, create_session_cookie, verify_password


router = APIRouter(prefix="/api/auth", tags=["auth"])


@router.get("/me")
def get_me(request: Request) -> dict[str, object]:
    runtime = get_runtime(request)
    with runtime.db.read_connection() as conn:
        settings_row = get_app_settings(conn)
        group_name = str(settings_row["group_name"])
    claims = resolve_session(request)
    return {
        "authenticated": claims is not None,
        "role": claims.role if claims else None,
        "group_name": group_name,
        "version": APP_VERSION,
    }


@router.post("/login")
def login(body: LoginRequest, request: Request, response: Response) -> dict[str, object]:
    runtime = get_runtime(request)
    client_ip = get_client_ip(request)
    allowed, retry_after = runtime.login_limiter.allow(f"login:{client_ip}")
    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"尝试过于频繁，请 {retry_after} 秒后再试",
            headers={"Retry-After": str(retry_after)},
        )

    with runtime.db.read_connection() as conn:
        settings_row = get_app_settings(conn)
        admin_hash = str(settings_row["admin_password_hash"])
        viewer_hash = str(settings_row["viewer_password_hash"])
        auth_version = int(settings_row["auth_version"])
        group_name = str(settings_row["group_name"])

    role: str | None = None
    if verify_password(body.password, admin_hash):
        role = "admin"
    elif not body.require_admin and verify_password(body.password, viewer_hash):
        role = "viewer"

    if role is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="管理员密码错误" if body.require_admin else "访问密码错误",
        )

    cookie_value = create_session_cookie(
        role=role,
        auth_version=auth_version,
        secret=runtime.settings.session_secret,
        ttl_seconds=runtime.settings.session_ttl_seconds,
    )
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=cookie_value,
        max_age=runtime.settings.session_ttl_seconds,
        httponly=True,
        secure=is_https_request(request),
        samesite="lax",
        path="/",
    )
    return {
        "authenticated": True,
        "role": role,
        "group_name": group_name,
    }


@router.post("/logout")
def logout(request: Request, response: Response) -> dict[str, object]:
    response.delete_cookie(
        key=SESSION_COOKIE_NAME,
        path="/",
        httponly=True,
        secure=is_https_request(request),
        samesite="lax",
    )
    return {"ok": True}
