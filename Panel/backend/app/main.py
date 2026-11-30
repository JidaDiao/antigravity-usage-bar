from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.config import APP_VERSION, Settings
from app.db import Database
from app.deps import AppRuntime
from app.routers import admin, auth, dashboard, ingest
from app.security import RateLimiter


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

    @app.middleware("http")
    async def enforce_body_limit_and_security_headers(request: Request, call_next):
        max_bytes = resolved_settings.max_body_bytes
        content_length = request.headers.get("content-length")
        if content_length is not None:
            try:
                if int(content_length) > max_bytes:
                    return JSONResponse(
                        status_code=413,
                        content={"error": f"payload exceeds limit of {max_bytes} bytes"},
                    )
            except ValueError:
                return JSONResponse(
                    status_code=400,
                    content={"error": "invalid Content-Length header"},
                )

        if request.method in ("POST", "PUT", "PATCH"):
            body = await request.body()
            if len(body) > max_bytes:
                return JSONResponse(
                    status_code=413,
                    content={"error": f"payload exceeds limit of {max_bytes} bytes"},
                )

        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "same-origin")
        return response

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
        candidate = (static_dir / full_path).resolve()
        static_root = static_dir.resolve()
        if full_path and str(candidate).startswith(str(static_root)) and candidate.is_file():
            return FileResponse(candidate)
        index_html = static_root / "index.html"
        if index_html.is_file():
            return FileResponse(index_html, headers={"Cache-Control": "no-cache"})
        return JSONResponse(status_code=404, content={"error": "index.html not found"})

    return app


app = create_app(init_db=False)
