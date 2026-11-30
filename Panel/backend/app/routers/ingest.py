from __future__ import annotations

from datetime import datetime
from fastapi import APIRouter, HTTPException, Request, status

from app.config import APP_VERSION
from app.db import get_app_settings
from app.deps import get_client_ip, get_runtime
from app.ingest import ingest_usage_payload
from app.schemas import RemoteUsagePushPayload
from app.security import constant_time_equals, extract_bearer_token, hash_token


router = APIRouter(prefix="/api/v1", tags=["ingest"])


@router.get("/health")
def health_check(request: Request) -> dict[str, object]:
    runtime = get_runtime(request)
    with runtime.db.read_connection() as conn:
        conn.execute("SELECT 1").fetchone()
    return {
        "status": "ok",
        "version": APP_VERSION,
        "schema_version": 1,
    }


@router.post("/usage/push")
def push_usage(payload: RemoteUsagePushPayload, request: Request) -> dict[str, object]:
    runtime = get_runtime(request)
    client_ip = get_client_ip(request)
    allowed, retry_after = runtime.ingest_limiter.allow(f"ip:{client_ip}")
    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"too many requests, retry after {retry_after}s",
            headers={"Retry-After": str(retry_after)},
        )

    schema_header = request.headers.get("x-usage-schema-version")
    if schema_header is not None and schema_header.strip() != "1":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"unsupported X-Usage-Schema-Version: {schema_header.strip()}",
        )

    bearer = extract_bearer_token(request.headers.get("authorization"))
    if not bearer:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="missing bearer token",
        )

    tz = runtime.settings.timezone
    now = datetime.now(tz)
    now_iso = now.isoformat(timespec="seconds")

    with runtime.db.write_connection() as conn:
        settings_row = get_app_settings(conn)
        group_token = str(settings_row["group_ingest_token"])

        token_label = "group"
        bound_user_id: int | None = None
        authorized = constant_time_equals(bearer, group_token)

        if not authorized:
            digest = hash_token(bearer)
            token_row = conn.execute(
                """
                SELECT id, name, token_hash, bound_user_id
                FROM push_tokens
                WHERE token_hash = ? AND revoked_at IS NULL
                """,
                (digest,),
            ).fetchone()
            if token_row is not None and constant_time_equals(digest, str(token_row["token_hash"])):
                authorized = True
                token_label = f"token:{token_row['name']}"
                bound_user_id = int(token_row["bound_user_id"]) if token_row["bound_user_id"] is not None else None
                conn.execute(
                    "UPDATE push_tokens SET last_used_at = ? WHERE id = ?",
                    (now_iso, int(token_row["id"])),
                )

        if not authorized:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="invalid bearer token",
            )

        result = ingest_usage_payload(
            conn,
            payload=payload,
            tz=tz,
            token_label=token_label,
            bound_user_id=bound_user_id,
            now=now,
        )

    return {
        "ok": True,
        "event_id": result.event_id,
        "device_id": result.device_id,
        "user_id": result.user_id,
        "member_id": result.user_id,
        "account_id": result.account_id,
        "duplicate": result.duplicate,
        "hourly_upserted": result.hourly_upserted,
        "daily_upserted": result.daily_upserted,
    }
