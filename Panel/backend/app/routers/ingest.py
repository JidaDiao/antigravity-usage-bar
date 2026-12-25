from __future__ import annotations

from datetime import datetime, timedelta
import json
import sqlite3
from fastapi import APIRouter, HTTPException, Query, Request, status

from app.config import APP_VERSION
from app.db import get_app_settings
from app.deps import get_client_ip, get_runtime
from app.ingest import DeviceOwnershipError, ingest_usage_payload
from app.quota_policy import evaluate_device_quota_policy
from app.queries import build_device_cycle_summary
from app.schemas import RemoteUsagePushPayload
from app.security import constant_time_equals, extract_bearer_token, hash_token


router = APIRouter(prefix="/api/v1", tags=["ingest"])


def _authenticate_ingest_token(
    conn: sqlite3.Connection,
    *,
    bearer: str | None,
    now_iso: str,
    update_last_used: bool = True,
) -> tuple[str, int | None, int | None, str | None]:
    if not bearer:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="missing bearer token",
        )

    settings_row = get_app_settings(conn)
    group_token = str(settings_row["group_ingest_token"])
    if constant_time_equals(bearer, group_token):
        return "group", None, None, None

    digest = hash_token(bearer)
    token_row = conn.execute(
        """
        SELECT id, name, token_hash, bound_user_id, last_used_at
        FROM push_tokens
        WHERE token_hash = ? AND revoked_at IS NULL
        """,
        (digest,),
    ).fetchone()
    if token_row is not None and constant_time_equals(digest, str(token_row["token_hash"])):
        token_id = int(token_row["id"])
        bound_user_id = int(token_row["bound_user_id"]) if token_row["bound_user_id"] is not None else None
        prev_last_used = str(token_row["last_used_at"]) if token_row["last_used_at"] is not None else None
        if update_last_used:
            conn.execute(
                "UPDATE push_tokens SET last_used_at = ? WHERE id = ?",
                (now_iso, token_id),
            )
        return f"token:{token_row['name']}", bound_user_id, token_id, prev_last_used

    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="invalid bearer token",
    )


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
    tz = runtime.settings.timezone
    now = datetime.now(tz)
    now_iso = now.isoformat(timespec="seconds")

    with runtime.db.write_connection() as conn:
        token_label, bound_user_id, _, _ = _authenticate_ingest_token(
            conn, bearer=bearer, now_iso=now_iso, update_last_used=True
        )
        try:
            result = ingest_usage_payload(
                conn,
                payload=payload,
                tz=tz,
                token_label=token_label,
                bound_user_id=bound_user_id,
                now=now,
            )
        except DeviceOwnershipError as exc:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=str(exc) or "token is not authorized for this device",
            ) from exc
        policy = evaluate_device_quota_policy(
            conn,
            device_id=result.device_id,
            tz=tz,
            now=now,
        )
        conn.execute(
            """
            UPDATE devices
            SET last_policy_json = ?, last_policy_issued_at = ?
            WHERE device_id = ?
            """,
            (json.dumps(policy, ensure_ascii=False, separators=(",", ":")), now_iso, result.device_id),
        )

    return {
        "ok": True,
        "event_id": result.event_id,
        "device_id": result.device_id,
        "user_id": result.user_id,
        "member_id": result.user_id,
        "account_id": result.account_id,
        "duplicate": result.duplicate,
        "stale": result.stale,
        "hourly_upserted": result.hourly_upserted,
        "daily_upserted": result.daily_upserted,
        "policy": policy,
    }


@router.get("/quota/check")
def check_quota_policy(
    request: Request,
    device_id: str | None = Query(default=None),
) -> dict[str, object]:
    runtime = get_runtime(request)
    client_ip = get_client_ip(request)
    allowed, retry_after = runtime.ingest_limiter.allow(f"ip:{client_ip}")
    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"too many requests, retry after {retry_after}s",
            headers={"Retry-After": str(retry_after)},
        )

    target_device_id = (device_id or request.headers.get("x-device-id") or "").strip()
    if not target_device_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="missing device_id",
        )

    bearer = extract_bearer_token(request.headers.get("authorization"))
    tz = runtime.settings.timezone
    now = datetime.now(tz)
    now_iso = now.isoformat(timespec="seconds")

    with runtime.db.read_connection() as conn:
        _, bound_user_id, token_id, prev_last_used = _authenticate_ingest_token(
            conn, bearer=bearer, now_iso=now_iso, update_last_used=False
        )
        dev_row = conn.execute(
            "SELECT device_id, user_id, last_policy_json FROM devices WHERE device_id = ?",
            (target_device_id,),
        ).fetchone()
        if bound_user_id is not None:
            if dev_row is None:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="token is not authorized for this device",
                )
            dev_user_id = int(dev_row["user_id"]) if dev_row["user_id"] is not None else None
            if dev_user_id != bound_user_id:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="token is not authorized for this device",
                )
        elif dev_row is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="device not found",
            )

        policy = evaluate_device_quota_policy(
            conn,
            device_id=target_device_id,
            tz=tz,
            now=now,
        )

        policy_changed = True
        raw_prev_policy = dev_row["last_policy_json"]
        if raw_prev_policy:
            try:
                prev_policy = json.loads(raw_prev_policy)
                if (
                    isinstance(prev_policy, dict)
                    and prev_policy.get("policy_id") == policy.get("policy_id")
                    and prev_policy.get("decision") == policy.get("decision")
                ):
                    policy_changed = False
            except (ValueError, TypeError):
                policy_changed = True

        token_last_used_stale = False
        if token_id is not None:
            if not prev_last_used:
                token_last_used_stale = True
            else:
                try:
                    prev_dt = datetime.fromisoformat(prev_last_used.replace("Z", "+00:00"))
                    if prev_dt.tzinfo is None:
                        prev_dt = prev_dt.replace(tzinfo=tz)
                    if (now - prev_dt.astimezone(tz)) > timedelta(minutes=5):
                        token_last_used_stale = True
                except ValueError:
                    token_last_used_stale = True

    if policy_changed or token_last_used_stale:
        with runtime.db.write_connection() as conn:
            if policy_changed:
                conn.execute(
                    """
                    UPDATE devices
                    SET last_policy_json = ?, last_policy_issued_at = ?
                    WHERE device_id = ?
                    """,
                    (json.dumps(policy, ensure_ascii=False, separators=(",", ":")), now_iso, target_device_id),
                )
            if token_last_used_stale and token_id is not None:
                conn.execute(
                    "UPDATE push_tokens SET last_used_at = ? WHERE id = ?",
                    (now_iso, token_id),
                )

    return {
        "ok": True,
        "policy": policy,
    }


@router.get("/cycle/summary")
def check_cycle_summary(
    request: Request,
    device_id: str | None = Query(default=None),
) -> dict[str, object]:
    runtime = get_runtime(request)
    client_ip = get_client_ip(request)
    allowed, retry_after = runtime.ingest_limiter.allow(f"ip:{client_ip}")
    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"too many requests, retry after {retry_after}s",
            headers={"Retry-After": str(retry_after)},
        )

    target_device_id = (device_id or request.headers.get("x-device-id") or "").strip()
    if not target_device_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="missing device_id",
        )

    bearer = extract_bearer_token(request.headers.get("authorization"))
    tz = runtime.settings.timezone
    now = datetime.now(tz)
    now_iso = now.isoformat(timespec="seconds")
    token_id: int | None = None
    prev_last_used: str | None = None

    with runtime.db.read_connection() as conn:
        _, bound_user_id, token_id, prev_last_used = _authenticate_ingest_token(
            conn,
            bearer=bearer,
            now_iso=now_iso,
            update_last_used=False,
        )
        dev_row = conn.execute(
            "SELECT device_id, user_id FROM devices WHERE device_id = ?",
            (target_device_id,),
        ).fetchone()
        if bound_user_id is not None:
            if dev_row is None or dev_row["user_id"] is None or int(dev_row["user_id"]) != bound_user_id:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="token is not authorized for this device",
                )
        elif dev_row is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="device not found",
            )
        payload = build_device_cycle_summary(
            conn,
            device_id=target_device_id,
            bound_user_id=bound_user_id,
            tz=tz,
            now=now,
        )

        token_last_used_stale = False
        if token_id is not None:
            if not prev_last_used:
                token_last_used_stale = True
            else:
                try:
                    prev_dt = datetime.fromisoformat(prev_last_used.replace("Z", "+00:00"))
                    if prev_dt.tzinfo is None:
                        prev_dt = prev_dt.replace(tzinfo=tz)
                    token_last_used_stale = (now - prev_dt.astimezone(tz)) > timedelta(minutes=5)
                except ValueError:
                    token_last_used_stale = True

    if token_last_used_stale and token_id is not None:
        with runtime.db.write_connection() as conn:
            conn.execute(
                "UPDATE push_tokens SET last_used_at = ? WHERE id = ?",
                (now_iso, token_id),
            )

    if payload is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN if bound_user_id is not None else status.HTTP_404_NOT_FOUND,
            detail="token is not authorized for this device" if bound_user_id is not None else "device not found",
        )
    return payload
