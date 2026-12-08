from __future__ import annotations

from dataclasses import dataclass, field
from threading import Lock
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
    _cached_auth_version: int | None = field(default=None, init=False, repr=False)
    _auth_version_lock: Lock = field(default_factory=Lock, init=False, repr=False)

    def get_auth_version(self) -> int:
        with self._auth_version_lock:
            if self._cached_auth_version is not None:
                return self._cached_auth_version
        with self.db.read_connection() as conn:
            settings_row = get_app_settings(conn)
            auth_version = int(settings_row["auth_version"])
        with self._auth_version_lock:
            if self._cached_auth_version is None:
                self._cached_auth_version = auth_version
            return self._cached_auth_version

    def set_auth_version(self, auth_version: int) -> None:
        with self._auth_version_lock:
            self._cached_auth_version = int(auth_version)

    def invalidate_auth_version(self) -> None:
        with self._auth_version_lock:
            self._cached_auth_version = None


def get_runtime(request: Request) -> AppRuntime:
    return request.app.state.runtime


def _is_trusted_proxy(request: Request, runtime: AppRuntime) -> bool:
    if not runtime.settings.trust_proxy_headers:
        return False
    peer_host = request.client.host if request.client else None
    return peer_host is not None and peer_host in runtime.settings.trusted_proxies


def get_client_ip(request: Request) -> str:
    runtime = get_runtime(request)
    peer_host = request.client.host if request.client else None
    if _is_trusted_proxy(request, runtime):
        real_ip = request.headers.get("x-real-ip")
        if real_ip and real_ip.strip():
            return real_ip.strip()
        forwarded = request.headers.get("x-forwarded-for")
        if forwarded:
            parts = [p.strip() for p in forwarded.split(",") if p.strip()]
            for ip in reversed(parts):
                if ip not in runtime.settings.trusted_proxies:
                    return ip
            if parts:
                return parts[0]
    return peer_host or "unknown"


def is_https_request(request: Request) -> bool:
    runtime = get_runtime(request)
    if _is_trusted_proxy(request, runtime):
        proto = request.headers.get("x-forwarded-proto", "").lower()
        if proto == "https":
            return True
    return request.url.scheme == "https"


def resolve_session(request: Request) -> SessionClaims | None:
    runtime = get_runtime(request)
    raw_cookie = request.cookies.get(SESSION_COOKIE_NAME)
    if not raw_cookie:
        return None
    auth_version = runtime.get_auth_version()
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
