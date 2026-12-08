from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.config import APP_VERSION, Settings
from app.db import Database
from app.deps import AppRuntime
from app.routers import admin, auth, dashboard, ingest
from app.security import RateLimiter


class _BodyTooLargeError(Exception):
    pass


class BodySizeLimitMiddleware:
    """Streaming ASGI middleware that enforces max_body_bytes without full-body buffering and adds security headers."""

    def __init__(self, app: ASGIApp, *, max_body_bytes: int) -> None:
        self.app = app
        self.max_body_bytes = max_body_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        response_started = False
        body_limit_exceeded = False

        def _apply_security_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers.setdefault("X-Content-Type-Options", "nosniff")
                headers.setdefault("X-Frame-Options", "DENY")
                headers.setdefault("Referrer-Policy", "same-origin")

        async def send_with_security_headers(message: Message) -> None:
            nonlocal response_started
            if body_limit_exceeded and not response_started:
                return
            if message["type"] == "http.response.start":
                response_started = True
                _apply_security_headers(message)
            await send(message)

        async def send_error_with_security_headers(message: Message) -> None:
            _apply_security_headers(message)
            await send(message)

        req_headers = Headers(scope=scope)
        content_length = req_headers.get("content-length")
        if content_length is not None:
            try:
                parsed_len = int(content_length)
            except ValueError:
                resp = JSONResponse(
                    status_code=400,
                    content={"error": "invalid Content-Length header"},
                )
                await resp(scope, receive, send_error_with_security_headers)
                return
            if parsed_len < 0:
                resp = JSONResponse(
                    status_code=400,
                    content={"error": "invalid Content-Length header"},
                )
                await resp(scope, receive, send_error_with_security_headers)
                return
            if parsed_len > self.max_body_bytes:
                resp = JSONResponse(
                    status_code=413,
                    content={"error": f"payload exceeds limit of {self.max_body_bytes} bytes"},
                )
                await resp(scope, receive, send_error_with_security_headers)
                return

        method = scope.get("method", "GET")
        if method in ("POST", "PUT", "PATCH"):
            received_bytes = 0

            async def limited_receive() -> Message:
                nonlocal received_bytes, body_limit_exceeded
                message = await receive()
                if message["type"] == "http.request":
                    body_chunk = message.get("body", b"")
                    received_bytes += len(body_chunk)
                    if received_bytes > self.max_body_bytes:
                        body_limit_exceeded = True
                        raise _BodyTooLargeError()
                return message

            try:
                await self.app(scope, limited_receive, send_with_security_headers)
            except _BodyTooLargeError:
                pass
            if body_limit_exceeded and not response_started:
                resp = JSONResponse(
                    status_code=413,
                    content={"error": f"payload exceeds limit of {self.max_body_bytes} bytes"},
                )
                await resp(scope, receive, send_error_with_security_headers)
            return

        await self.app(scope, receive, send_with_security_headers)


def create_app(settings: Settings | None = None, *, init_db: bool = True) -> FastAPI:
    resolved_settings = settings or Settings.from_env()
    db = Database(resolved_settings)
    runtime = AppRuntime(
        settings=resolved_settings,
        db=db,
        login_limiter=RateLimiter(max_requests=10, window_seconds=300),
        ingest_limiter=RateLimiter(max_requests=120, window_seconds=60),
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        db.init()
        yield

    app = FastAPI(
        title="Antigravity Carpool Panel",
        version=APP_VERSION,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
    )
    app.state.runtime = runtime
    if init_db:
        db.init()

    app.add_middleware(BodySizeLimitMiddleware, max_body_bytes=resolved_settings.max_body_bytes)

    @app.exception_handler(HTTPException)
    async def http_exception_handler(_request: Request, exc: HTTPException):
        message = exc.detail if isinstance(exc.detail, str) else "request failed"
        return JSONResponse(
            status_code=exc.status_code,
            content={"error": message, "detail": exc.detail},
            headers=exc.headers,
        )

    @app.exception_handler(RequestValidationError)
    async def validation_exception_handler(_request: Request, exc: RequestValidationError):
        safe_errors = [
            {
                "loc": [str(part) for part in err.get("loc", [])],
                "msg": str(err.get("msg", "validation error")),
                "type": str(err.get("type", "value_error")),
            }
            for err in exc.errors()
        ]
        first = safe_errors[0] if safe_errors else None
        if first:
            loc = ".".join(part for part in first["loc"] if part != "body")
            summary = f"{loc}: {first['msg']}" if loc else first["msg"]
        else:
            summary = "invalid request payload"
        return JSONResponse(
            status_code=422,
            content={"error": summary, "detail": safe_errors},
        )

    app.include_router(ingest.router)
    app.include_router(auth.router)
    app.include_router(dashboard.router)
    app.include_router(admin.router)

    static_dir: Path = resolved_settings.static_dir
    assets_dir = static_dir / "assets"
    if assets_dir.is_dir():
        app.mount("/assets", StaticFiles(directory=assets_dir), name="assets")

    @app.get("/{full_path:path}")
    async def spa_fallback(full_path: str):
        if full_path.startswith("api/"):
            return JSONResponse(status_code=404, content={"error": "not found"})
        if not static_dir.is_dir():
            return JSONResponse(
                status_code=503,
                content={"error": "frontend dist not built yet"},
            )
        static_root = static_dir.resolve()
        candidate = (static_root / full_path).resolve()
        if (
            full_path
            and candidate.is_relative_to(static_root)
            and candidate != static_root
            and candidate.is_file()
        ):
            return FileResponse(candidate)
        index_html = static_root / "index.html"
        if index_html.is_file():
            return FileResponse(index_html, headers={"Cache-Control": "no-cache"})
        return JSONResponse(status_code=404, content={"error": "index.html not found"})

    return app


app = create_app(init_db=False)
