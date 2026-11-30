from __future__ import annotations

from dataclasses import dataclass
from fastapi import HTTPException, Request, status

from app.config import Settings
from app.db import Database, get_app_settings
from app.security import (
    RateLimiter,
    SESSION_COOKIE_NAME,
    SessionClaims,
    parse_session_cookie,
)


@dataclass
class AppRuntime:
    settings: Settings
    db: Database
    login_limiter: RateLimiter
    ingest_limiter: RateLimiter


def get_runtime(request: Request) -> AppRuntime:
    return request.app.state.runtime


def get_client_ip(request: Request) -> str:
    runtime = get_runtime(request)
    if runtime.settings.trust_proxy_headers:
        real_ip = request.headers.get("x-real-ip")
        if real_ip and real_ip.strip():
            return real_ip.strip()
        forwarded = request.headers.get("x-forwarded-for")
        if forwarded:
            first = forwarded.split(",", 1)[0].strip()
            if first:
                return first
    return request.client.host if request.client else "unknown"


def is_https_request(request: Request) -> bool:
    proto = request.headers.get("x-forwarded-proto", "").lower()
    if proto == "https":
        return True
    return request.url.scheme == "https"


def resolve_session(request: Request) -> SessionClaims | None:
    runtime = get_runtime(request)
    raw_cookie = request.cookies.get(SESSION_COOKIE_NAME)
    if not raw_cookie:
        return None
    with runtime.db.read_connection() as conn:
        settings_row = get_app_settings(conn)
        auth_version = int(settings_row["auth_version"])
    return parse_session_cookie(
        raw_cookie,
        secret=runtime.settings.session_secret,
        expected_auth_version=auth_version,
    )


def require_viewer(request: Request) -> SessionClaims:
    claims = resolve_session(request)
    if claims is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="请先输入拼车面板访问密码",
        )
    return claims


def require_admin(request: Request) -> SessionClaims:
    claims = require_viewer(request)
    if claims.role != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="需要车主管理员权限",
        )
    return claims
