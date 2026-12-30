from __future__ import annotations

from datetime import datetime, timedelta
import json
import shlex
import sqlite3
from urllib.parse import quote, urlencode
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status

from app.db import ACCOUNT_ROLES, MEMBER_COLOR_TOKENS, POOL_PLAN_TYPES, get_app_settings, pick_member_color
from app.deps import get_runtime, is_https_request, require_admin
from app.ingest import reattribute_device_account_history, refresh_quota_cycles
from app.queries import _account_display_name, _device_display_name, _effective_account_id, _parse_account_live_quota, _parse_iso
from app.quota_policy import list_quota_rules_with_usage
from app.tiers import check_tier_mismatch, infer_account_plan_type
from app.schemas import (
    CreateAccountRequest,
    CreatePoolRequest,
    CreatePushTokenRequest,
    CreateQuotaRuleRequest,
    CreateUserRequest,
    MergeUsersRequest,
    UpdateAccountRequest,
    UpdateDeviceRequest,
    UpdatePoolRequest,
    UpdateQuotaRuleRequest,
    UpdateSettingsRequest,
    UpdateUserRequest,
)
from app.security import (
    SESSION_COOKIE_NAME,
    SessionClaims,
    create_session_cookie,
    generate_token,
    hash_password,
    hash_token,
    token_preview,
)


router = APIRouter(prefix="/api/admin", tags=["admin"])


def _serialize_settings(row: sqlite3.Row) -> dict[str, object]:
    return {
        "group_name": str(row["group_name"]),
        "monthly_plan_cost": float(row["monthly_plan_cost"]) if row["monthly_plan_cost"] is not None else None,
        "cost_currency": str(row["cost_currency"]),
        "cost_split_mode": str(row["cost_split_mode"]),
        "daily_member_token_limit": row["daily_member_token_limit"],
        "monthly_member_token_limit": row["monthly_member_token_limit"],
        "group_monthly_token_limit": row["group_monthly_token_limit"],
        "online_threshold_minutes": int(row["online_threshold_minutes"]),
        "expose_group_token_to_viewers": bool(row["expose_group_token_to_viewers"]),
        "guard_enabled": bool(row["guard_enabled"]),
        "guard_policy_ttl_seconds": int(row["guard_policy_ttl_seconds"] or 600),
        "guard_fast_sync_ratio": float(row["guard_fast_sync_ratio"] or 0.85),
        "guard_fast_sync_interval_seconds": int(row["guard_fast_sync_interval_seconds"] or 60),
        "guard_fail_mode": str(row["guard_fail_mode"] or "open"),
        "group_ingest_token": str(row["group_ingest_token"]),
        "group_ingest_token_preview": token_preview(str(row["group_ingest_token"])),
        "updated_at": str(row["updated_at"]),
    }


def _next_color(conn: sqlite3.Connection, table: str) -> str:
    row = conn.execute(f"SELECT COUNT(*) AS cnt FROM {table}").fetchone()
    return pick_member_color(int(row["cnt"]) if row else 0)


def _sync_pool_primary_account(
    conn: sqlite3.Connection,
    *,
    pool_id: int,
    primary_account_id: int | None,
    now_iso: str,
) -> None:
    """Keep subscription_pools.primary_account_id and accounts(pool_id, role='primary') bidirectionally consistent."""
    if primary_account_id is None:
        conn.execute(
            """
            UPDATE accounts
            SET role = 'family_member', updated_at = ?
            WHERE pool_id = ? AND role = 'primary'
            """,
            (now_iso, pool_id),
        )
        conn.execute(
            "UPDATE subscription_pools SET primary_account_id = NULL, updated_at = ? WHERE id = ?",
            (now_iso, pool_id),
        )
        return

    # Clear any other pool that previously pointed to this account as its primary.
    conn.execute(
        """
        UPDATE subscription_pools
        SET primary_account_id = NULL, updated_at = ?
        WHERE primary_account_id = ? AND id != ?
        """,
        (now_iso, primary_account_id, pool_id),
    )
    # Demote any previous primary account in the target pool so each pool has at most one primary.
    conn.execute(
        """
        UPDATE accounts
        SET role = 'family_member', updated_at = ?
        WHERE pool_id = ? AND role = 'primary' AND id != ?
        """,
        (now_iso, pool_id, primary_account_id),
    )
    conn.execute(
        "UPDATE accounts SET pool_id = ?, role = 'primary', updated_at = ? WHERE id = ?",
        (pool_id, now_iso, primary_account_id),
    )
    conn.execute(
        "UPDATE subscription_pools SET primary_account_id = ?, updated_at = ? WHERE id = ?",
        (primary_account_id, now_iso, pool_id),
    )


# --- Global Settings ---


@router.get("/settings")
def get_admin_settings(
    request: Request,
    _: SessionClaims = Depends(require_admin),
) -> dict[str, object]:
    runtime = get_runtime(request)
    with runtime.db.read_connection() as conn:
        return _serialize_settings(get_app_settings(conn))


@router.patch("/settings")
def update_admin_settings(
    body: UpdateSettingsRequest,
    request: Request,
    response: Response,
    _: SessionClaims = Depends(require_admin),
) -> dict[str, object]:
    runtime = get_runtime(request)
    now_iso = datetime.now(runtime.settings.timezone).isoformat(timespec="seconds")

    with runtime.db.write_connection() as conn:
        current = get_app_settings(conn)
        updates: dict[str, object] = {"updated_at": now_iso}
        password_changed = False

        if body.group_name is not None:
            cleaned = body.group_name.strip()
            if not cleaned:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="面板标题不能为空")
            updates["group_name"] = cleaned

        if body.clear_monthly_plan_cost:
            updates["monthly_plan_cost"] = None
        elif body.monthly_plan_cost is not None:
            updates["monthly_plan_cost"] = body.monthly_plan_cost

        if body.cost_currency is not None:
            updates["cost_currency"] = body.cost_currency
        if body.cost_split_mode is not None:
            updates["cost_split_mode"] = body.cost_split_mode

        if body.clear_daily_member_token_limit:
            updates["daily_member_token_limit"] = None
        elif body.daily_member_token_limit is not None:
            updates["daily_member_token_limit"] = body.daily_member_token_limit

        if body.clear_monthly_member_token_limit:
            updates["monthly_member_token_limit"] = None
        elif body.monthly_member_token_limit is not None:
            updates["monthly_member_token_limit"] = body.monthly_member_token_limit

        if body.clear_group_monthly_token_limit:
            updates["group_monthly_token_limit"] = None
        elif body.group_monthly_token_limit is not None:
            updates["group_monthly_token_limit"] = body.group_monthly_token_limit

        if body.online_threshold_minutes is not None:
            updates["online_threshold_minutes"] = body.online_threshold_minutes
        if body.expose_group_token_to_viewers is not None:
            updates["expose_group_token_to_viewers"] = 1 if body.expose_group_token_to_viewers else 0
        if body.guard_enabled is not None:
            updates["guard_enabled"] = 1 if body.guard_enabled else 0
        if body.guard_policy_ttl_seconds is not None:
            updates["guard_policy_ttl_seconds"] = body.guard_policy_ttl_seconds
        if body.guard_fast_sync_ratio is not None:
            updates["guard_fast_sync_ratio"] = body.guard_fast_sync_ratio
        if body.guard_fast_sync_interval_seconds is not None:
            updates["guard_fast_sync_interval_seconds"] = body.guard_fast_sync_interval_seconds
        if body.guard_fail_mode is not None:
            updates["guard_fail_mode"] = body.guard_fail_mode

        if body.new_viewer_password is not None:
            updates["viewer_password_hash"] = hash_password(body.new_viewer_password)
            password_changed = True
        if body.new_admin_password is not None:
            updates["admin_password_hash"] = hash_password(body.new_admin_password)
            password_changed = True

        new_auth_version = int(current["auth_version"]) + (1 if password_changed else 0)
        if password_changed:
            updates["auth_version"] = new_auth_version

        assignments = ", ".join(f"{col} = ?" for col in updates.keys())
        conn.execute(f"UPDATE app_settings SET {assignments} WHERE id = 1", list(updates.values()))
        updated = get_app_settings(conn)

    if password_changed:
        runtime.set_auth_version(new_auth_version)
        cookie_value = create_session_cookie(
            role="admin",
            auth_version=new_auth_version,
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

    return _serialize_settings(updated)


# --- Users (People, decoupled from email/accounts) ---


@router.get("/users")
@router.get("/members")
def list_admin_users(
    request: Request,
    _: SessionClaims = Depends(require_admin),
) -> dict[str, object]:
    runtime = get_runtime(request)
    tz = runtime.settings.timezone
    now = datetime.now(tz)

    with runtime.db.read_connection() as conn:
        settings_row = get_app_settings(conn)
        online_cutoff = now - timedelta(minutes=int(settings_row["online_threshold_minutes"] or 15))
        users = conn.execute("SELECT * FROM users ORDER BY id ASC").fetchall()
        devices = conn.execute("SELECT user_id, last_received_at FROM devices ORDER BY last_received_at DESC").fetchall()

        dev_by_user: dict[int, list[sqlite3.Row]] = {}
        for d in devices:
            if d["user_id"] is not None:
                dev_by_user.setdefault(int(d["user_id"]), []).append(d)

        items = []
        for u in users:
            uid = int(u["id"])
            u_devs = dev_by_user.get(uid, [])
            online_cnt = sum(
                1 for d in u_devs
                if (dt := _parse_iso(d["last_received_at"], tz)) is not None and dt >= online_cutoff
            )
            items.append(
                {
                    "id": uid,
                    "name": str(u["name"]),
                    "color": str(u["color"]),
                    "daily_token_limit": u["daily_token_limit"],
                    "monthly_token_limit": u["monthly_token_limit"],
                    "is_hidden": bool(u["is_hidden"]),
                    "note": u["note"],
                    "device_count": len(u_devs),
                    "online_device_count": online_cnt,
                    "created_at": str(u["created_at"]),
                    "updated_at": str(u["updated_at"]),
                }
            )
    return {"users": items, "members": items, "color_options": list(MEMBER_COLOR_TOKENS)}


@router.post("/users")
def create_admin_user(
    body: CreateUserRequest,
    request: Request,
    _: SessionClaims = Depends(require_admin),
) -> dict[str, object]:
    runtime = get_runtime(request)
    now_iso = datetime.now(runtime.settings.timezone).isoformat(timespec="seconds")

    with runtime.db.write_connection() as conn:
        color = body.color or _next_color(conn, "users")
        if color not in MEMBER_COLOR_TOKENS:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="不支持的颜色标签")
        note = body.note.strip() if body.note and body.note.strip() else None
        cursor = conn.execute(
            """
            INSERT INTO users (name, color, daily_token_limit, monthly_token_limit, is_hidden, note, created_at, updated_at)
            VALUES (?, ?, ?, ?, 0, ?, ?, ?)
            """,
            (body.name, color, body.daily_token_limit, body.monthly_token_limit, note, now_iso, now_iso),
        )
        uid = int(cursor.lastrowid)

    return {
        "id": uid,
        "name": body.name,
        "color": color,
        "daily_token_limit": body.daily_token_limit,
        "monthly_token_limit": body.monthly_token_limit,
        "is_hidden": False,
        "note": note,
        "device_count": 0,
        "online_device_count": 0,
        "created_at": now_iso,
        "updated_at": now_iso,
    }


@router.patch("/users/{user_id}")
@router.patch("/members/{user_id}")
def update_admin_user(
    user_id: int,
    body: UpdateUserRequest,
    request: Request,
    _: SessionClaims = Depends(require_admin),
) -> dict[str, object]:
    runtime = get_runtime(request)
    now_iso = datetime.now(runtime.settings.timezone).isoformat(timespec="seconds")

    with runtime.db.write_connection() as conn:
        existing = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        if existing is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="未找到该使用人")

        updates: dict[str, object] = {"updated_at": now_iso}
        incoming_name = body.name if body.name is not None else body.custom_name
        if incoming_name is not None:
            cleaned = incoming_name.strip()
            if not cleaned:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="使用人姓名不能为空")
            updates["name"] = cleaned

        if body.color is not None:
            if body.color not in MEMBER_COLOR_TOKENS:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="不支持的颜色标签")
            updates["color"] = body.color

        if body.clear_daily_token_limit:
            updates["daily_token_limit"] = None
        elif body.daily_token_limit is not None:
            updates["daily_token_limit"] = body.daily_token_limit

        if body.clear_monthly_token_limit:
            updates["monthly_token_limit"] = None
        elif body.monthly_token_limit is not None:
            updates["monthly_token_limit"] = body.monthly_token_limit

        if body.is_hidden is not None:
            updates["is_hidden"] = 1 if body.is_hidden else 0

        if body.clear_note:
            updates["note"] = None
        elif body.note is not None:
            cleaned_note = body.note.strip()
            updates["note"] = cleaned_note or None

        assignments = ", ".join(f"{col} = ?" for col in updates.keys())
        conn.execute(f"UPDATE users SET {assignments} WHERE id = ?", [*updates.values(), user_id])
        updated = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()

    return {
        "id": int(updated["id"]),
        "name": str(updated["name"]),
        "color": str(updated["color"]),
        "daily_token_limit": updated["daily_token_limit"],
        "monthly_token_limit": updated["monthly_token_limit"],
        "is_hidden": bool(updated["is_hidden"]),
        "note": updated["note"],
    }


@router.delete("/users/{user_id}")
def delete_admin_user(
    user_id: int,
    request: Request,
    _: SessionClaims = Depends(require_admin),
) -> dict[str, object]:
    runtime = get_runtime(request)
    with runtime.db.write_connection() as conn:
        existing = conn.execute("SELECT id FROM users WHERE id = ?", (user_id,)).fetchone()
        if existing is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="未找到该使用人")
        # Devices belonging to deleted user gracefully become unassigned (ON DELETE SET NULL).
        detached = conn.execute("UPDATE devices SET user_id = NULL WHERE user_id = ?", (user_id,)).rowcount
        conn.execute("UPDATE accounts SET default_user_id = NULL WHERE default_user_id = ?", (user_id,))
        conn.execute("UPDATE push_tokens SET bound_user_id = NULL WHERE bound_user_id = ?", (user_id,))
        conn.execute("DELETE FROM users WHERE id = ?", (user_id,))
    return {"ok": True, "deleted_user_id": user_id, "detached_devices": detached}


@router.post("/users/merge")
@router.post("/members/merge")
def merge_admin_users(
    body: MergeUsersRequest,
    request: Request,
    _: SessionClaims = Depends(require_admin),
) -> dict[str, object]:
    try:
        src_id, dst_id = body.resolved_pair()
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    if src_id == dst_id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="不能将使用人合并到自身")

    runtime = get_runtime(request)
    with runtime.db.write_connection() as conn:
        src = conn.execute("SELECT id FROM users WHERE id = ?", (src_id,)).fetchone()
        dst = conn.execute("SELECT id FROM users WHERE id = ?", (dst_id,)).fetchone()
        if src is None or dst is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="源使用人或目标使用人不存在")

        moved = conn.execute("UPDATE devices SET user_id = ? WHERE user_id = ?", (dst_id, src_id)).rowcount
        conn.execute("UPDATE accounts SET default_user_id = ? WHERE default_user_id = ?", (dst_id, src_id))
        conn.execute("UPDATE push_tokens SET bound_user_id = ? WHERE bound_user_id = ?", (dst_id, src_id))
        conn.execute("UPDATE quota_rules SET user_id = ? WHERE user_id = ?", (dst_id, src_id))
        conn.execute("UPDATE ingest_events SET user_id = ? WHERE user_id = ?", (dst_id, src_id))
        conn.execute("DELETE FROM users WHERE id = ?", (src_id,))

    return {
        "ok": True,
        "moved_devices": moved,
        "target_user_id": dst_id,
        "target_member_id": dst_id,
    }


# --- Subscription Pools (Primary Account Quota Pools) ---


@router.get("/pools")
def list_admin_pools(
    request: Request,
    _: SessionClaims = Depends(require_admin),
) -> dict[str, object]:
    runtime = get_runtime(request)
    with runtime.db.read_connection() as conn:
        pools = conn.execute("SELECT * FROM subscription_pools ORDER BY id ASC").fetchall()
        accounts = conn.execute(
            "SELECT id, email, pool_id, detected_tier_id, detected_tier_name FROM accounts ORDER BY id ASC"
        ).fetchall()
        acc_by_id = {int(a["id"]): a for a in accounts}
        acc_by_pool: dict[int, list[sqlite3.Row]] = {}
        for a in accounts:
            if a["pool_id"] is not None:
                acc_by_pool.setdefault(int(a["pool_id"]), []).append(a)

        items = []
        for p in pools:
            pid = int(p["id"])
            p_accs = acc_by_pool.get(pid, [])
            prim_id = int(p["primary_account_id"]) if p["primary_account_id"] is not None else None
            prim_acc = acc_by_id.get(prim_id) if prim_id is not None else None
            plan_type = str(p["plan_type"])
            tier_mismatch_count = sum(
                1
                for a in p_accs
                if check_tier_mismatch(plan_type, a["detected_tier_id"], a["detected_tier_name"])
            )
            items.append(
                {
                    "id": pid,
                    "name": str(p["name"]),
                    "plan_type": plan_type,
                    "primary_account_id": prim_id,
                    "primary_account_email": str(prim_acc["email"]) if prim_acc is not None else None,
                    "color": str(p["color"]),
                    "monthly_cost": float(p["monthly_cost"]) if p["monthly_cost"] is not None else None,
                    "cost_currency": str(p["cost_currency"]),
                    "cost_split_mode": str(p["cost_split_mode"]),
                    "window_5h_token_limit": p["window_5h_token_limit"],
                    "weekly_token_limit": p["weekly_token_limit"],
                    "monthly_token_limit": p["monthly_token_limit"],
                    "is_hidden": bool(p["is_hidden"]),
                    "note": p["note"],
                    "account_count": len(p_accs),
                    "tier_mismatch_count": tier_mismatch_count,
                    "created_at": str(p["created_at"]),
                    "updated_at": str(p["updated_at"]),
                }
            )
    return {
        "pools": items,
        "plan_types": list(POOL_PLAN_TYPES),
        "color_options": list(MEMBER_COLOR_TOKENS),
    }


@router.post("/pools")
def create_admin_pool(
    body: CreatePoolRequest,
    request: Request,
    _: SessionClaims = Depends(require_admin),
) -> dict[str, object]:
    runtime = get_runtime(request)
    now_iso = datetime.now(runtime.settings.timezone).isoformat(timespec="seconds")

    with runtime.db.write_connection() as conn:
        color = body.color or _next_color(conn, "subscription_pools")
        if color not in MEMBER_COLOR_TOKENS:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="不支持的颜色标签")
        if body.primary_account_id is not None:
            acc = conn.execute("SELECT id, pool_id FROM accounts WHERE id = ?", (body.primary_account_id,)).fetchone()
            if acc is None:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="指定的主账号不存在")

        note = body.note.strip() if body.note and body.note.strip() else None
        cursor = conn.execute(
            """
            INSERT INTO subscription_pools (
                name, plan_type, primary_account_id, color, monthly_cost, cost_currency,
                cost_split_mode, window_5h_token_limit, weekly_token_limit, monthly_token_limit,
                is_hidden, note, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?)
            """,
            (
                body.name,
                body.plan_type,
                body.primary_account_id,
                color,
                body.monthly_cost,
                body.cost_currency,
                body.cost_split_mode,
                body.window_5h_token_limit,
                body.weekly_token_limit,
                body.monthly_token_limit,
                note,
                now_iso,
                now_iso,
            ),
        )
        pool_id = int(cursor.lastrowid)

        # Keep primary account linked to this pool with bidirectional consistency.
        if body.primary_account_id is not None:
            _sync_pool_primary_account(
                conn,
                pool_id=pool_id,
                primary_account_id=body.primary_account_id,
                now_iso=now_iso,
            )
            refresh_quota_cycles(
                conn, tz=runtime.settings.timezone, pool_ids={pool_id, acc["pool_id"]} - {None},
                account_ids={body.primary_account_id},
            )

    return {"id": pool_id, "name": body.name, "plan_type": body.plan_type, "color": color}


@router.patch("/pools/{pool_id}")
def update_admin_pool(
    pool_id: int,
    body: UpdatePoolRequest,
    request: Request,
    _: SessionClaims = Depends(require_admin),
) -> dict[str, object]:
    runtime = get_runtime(request)
    now_iso = datetime.now(runtime.settings.timezone).isoformat(timespec="seconds")

    with runtime.db.write_connection() as conn:
        existing = conn.execute("SELECT * FROM subscription_pools WHERE id = ?", (pool_id,)).fetchone()
        if existing is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="未找到该主账号订阅池")

        updates: dict[str, object] = {"updated_at": now_iso}
        if body.name is not None:
            cleaned = body.name.strip()
            if not cleaned:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="订阅池名称不能为空")
            updates["name"] = cleaned
        if body.plan_type is not None:
            updates["plan_type"] = body.plan_type
        if body.color is not None:
            if body.color not in MEMBER_COLOR_TOKENS:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="不支持的颜色标签")
            updates["color"] = body.color

        if body.clear_primary_account:
            updates["primary_account_id"] = None
        elif body.primary_account_id is not None:
            acc = conn.execute("SELECT id, pool_id FROM accounts WHERE id = ?", (body.primary_account_id,)).fetchone()
            if acc is None:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="指定的主账号不存在")
            updates["primary_account_id"] = body.primary_account_id

        if body.clear_monthly_cost:
            updates["monthly_cost"] = None
        elif body.monthly_cost is not None:
            updates["monthly_cost"] = body.monthly_cost
        if body.cost_currency is not None:
            updates["cost_currency"] = body.cost_currency
        if body.cost_split_mode is not None:
            updates["cost_split_mode"] = body.cost_split_mode

        if body.clear_window_5h_token_limit:
            updates["window_5h_token_limit"] = None
        elif body.window_5h_token_limit is not None:
            updates["window_5h_token_limit"] = body.window_5h_token_limit

        if body.clear_weekly_token_limit:
            updates["weekly_token_limit"] = None
        elif body.weekly_token_limit is not None:
            updates["weekly_token_limit"] = body.weekly_token_limit

        if body.clear_monthly_token_limit:
            updates["monthly_token_limit"] = None
        elif body.monthly_token_limit is not None:
            updates["monthly_token_limit"] = body.monthly_token_limit

        if body.is_hidden is not None:
            updates["is_hidden"] = 1 if body.is_hidden else 0

        if body.clear_note:
            updates["note"] = None
        elif body.note is not None:
            updates["note"] = body.note.strip() or None

        assignments = ", ".join(f"{col} = ?" for col in updates.keys())
        conn.execute(f"UPDATE subscription_pools SET {assignments} WHERE id = ?", [*updates.values(), pool_id])

        if body.clear_primary_account:
            _sync_pool_primary_account(
                conn,
                pool_id=pool_id,
                primary_account_id=None,
                now_iso=now_iso,
            )
        elif body.primary_account_id is not None:
            _sync_pool_primary_account(
                conn,
                pool_id=pool_id,
                primary_account_id=body.primary_account_id,
                now_iso=now_iso,
            )
            refresh_quota_cycles(
                conn, tz=runtime.settings.timezone, pool_ids={pool_id, acc["pool_id"]} - {None},
                account_ids={body.primary_account_id},
            )

    return {"ok": True, "pool_id": pool_id}


@router.delete("/pools/{pool_id}")
def delete_admin_pool(
    pool_id: int,
    request: Request,
    _: SessionClaims = Depends(require_admin),
) -> dict[str, object]:
    runtime = get_runtime(request)
    with runtime.db.write_connection() as conn:
        existing = conn.execute("SELECT id FROM subscription_pools WHERE id = ?", (pool_id,)).fetchone()
        if existing is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="未找到该主账号订阅池")
        account_ids = {row["id"] for row in conn.execute("SELECT id FROM accounts WHERE pool_id=?", (pool_id,))}
        detached = conn.execute("UPDATE accounts SET pool_id = NULL WHERE pool_id = ?", (pool_id,)).rowcount
        conn.execute("DELETE FROM subscription_pools WHERE id = ?", (pool_id,))
        refresh_quota_cycles(conn, tz=runtime.settings.timezone, account_ids=account_ids)
    return {"ok": True, "deleted_pool_id": pool_id, "detached_accounts": detached}


# --- Google Accounts (Decoupled from Users; linked to Subscription Pools) ---


@router.get("/accounts")
def list_admin_accounts(
    request: Request,
    _: SessionClaims = Depends(require_admin),
) -> dict[str, object]:
    runtime = get_runtime(request)
    tz = runtime.settings.timezone
    now = datetime.now(tz)

    with runtime.db.read_connection() as conn:
        accounts = conn.execute("SELECT * FROM accounts ORDER BY id ASC").fetchall()
        pools = {int(p["id"]): p for p in conn.execute("SELECT * FROM subscription_pools").fetchall()}
        users = {int(u["id"]): u for u in conn.execute("SELECT * FROM users").fetchall()}
        devices = conn.execute("SELECT observed_account_id, manual_account_id FROM devices").fetchall()

        dev_count_by_acc: dict[int, int] = {}
        for d in devices:
            eff = _effective_account_id(d)
            if eff is not None:
                dev_count_by_acc[eff] = dev_count_by_acc.get(eff, 0) + 1

        items = []
        for a in accounts:
            aid = int(a["id"])
            pid = int(a["pool_id"]) if a["pool_id"] is not None else None
            prow = pools.get(pid) if pid is not None else None
            duid = int(a["default_user_id"]) if a["default_user_id"] is not None else None
            durow = users.get(duid) if duid is not None else None
            pool_plan_type = str(prow["plan_type"]) if prow is not None else None
            inferred_plan = infer_account_plan_type(a["detected_tier_id"], a["detected_tier_name"])
            tier_mismatch = check_tier_mismatch(pool_plan_type, a["detected_tier_id"], a["detected_tier_name"])
            items.append(
                {
                    "id": aid,
                    "email": str(a["email"]),
                    "account_name": a["account_name"],
                    "label": a["label"],
                    "display_name": _account_display_name(a, is_admin=True),
                    "role": str(a["role"]),
                    "pool_id": pid,
                    "pool_name": str(prow["name"]) if prow is not None else None,
                    "pool_color": str(prow["color"]) if prow is not None else None,
                    "pool_plan_type": pool_plan_type,
                    "default_user_id": duid,
                    "default_user_name": str(durow["name"]) if durow is not None else None,
                    "detected_tier_id": a["detected_tier_id"],
                    "detected_tier_name": a["detected_tier_name"],
                    "inferred_plan_type": inferred_plan,
                    "tier_mismatch": tier_mismatch,
                    "live_quota": _parse_account_live_quota(a, current=now, tz=tz, is_admin=True),
                    "device_count": dev_count_by_acc.get(aid, 0),
                    "first_seen_at": str(a["first_seen_at"]),
                    "last_seen_at": str(a["last_seen_at"]),
                }
            )
    return {"accounts": items, "role_options": list(ACCOUNT_ROLES)}


@router.post("/accounts")
def create_admin_account(
    body: CreateAccountRequest,
    request: Request,
    _: SessionClaims = Depends(require_admin),
) -> dict[str, object]:
    runtime = get_runtime(request)
    now_iso = datetime.now(runtime.settings.timezone).isoformat(timespec="seconds")

    with runtime.db.write_connection() as conn:
        dup = conn.execute("SELECT id FROM accounts WHERE email = ?", (body.email,)).fetchone()
        if dup is not None:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="该邮箱账号已存在")
        if body.pool_id is not None:
            if conn.execute("SELECT id FROM subscription_pools WHERE id = ?", (body.pool_id,)).fetchone() is None:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="目标主账号订阅池不存在")
        if body.default_user_id is not None:
            if conn.execute("SELECT id FROM users WHERE id = ?", (body.default_user_id,)).fetchone() is None:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="指定的默认使用人不存在")

        label = body.label.strip() if body.label and body.label.strip() else None
        cursor = conn.execute(
            """
            INSERT INTO accounts (
                email, account_name, label, role, pool_id, default_user_id,
                detected_tier_id, detected_tier_name, last_quota_json,
                quota_observed_at, quota_observed_device_id,
                first_seen_at, last_seen_at, created_at, updated_at
            ) VALUES (?, NULL, ?, ?, ?, ?, NULL, NULL, NULL, NULL, NULL, ?, ?, ?, ?)
            """,
            (body.email, label, body.role, body.pool_id, body.default_user_id, now_iso, now_iso, now_iso, now_iso),
        )
        aid = int(cursor.lastrowid)

        if body.role == "primary" and body.pool_id is not None:
            _sync_pool_primary_account(
                conn,
                pool_id=body.pool_id,
                primary_account_id=aid,
                now_iso=now_iso,
            )

    return {"id": aid, "email": body.email, "role": body.role, "pool_id": body.pool_id}


@router.patch("/accounts/{account_id}")
def update_admin_account(
    account_id: int,
    body: UpdateAccountRequest,
    request: Request,
    _: SessionClaims = Depends(require_admin),
) -> dict[str, object]:
    runtime = get_runtime(request)
    now_iso = datetime.now(runtime.settings.timezone).isoformat(timespec="seconds")

    with runtime.db.write_connection() as conn:
        existing = conn.execute("SELECT * FROM accounts WHERE id = ?", (account_id,)).fetchone()
        if existing is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="未找到该账号")

        updates: dict[str, object] = {"updated_at": now_iso}
        if body.clear_label:
            updates["label"] = None
        elif body.label is not None:
            updates["label"] = body.label.strip() or None

        next_role = str(existing["role"])
        if body.role is not None:
            updates["role"] = body.role
            next_role = body.role

        next_pool_id = int(existing["pool_id"]) if existing["pool_id"] is not None else None
        if body.clear_pool:
            updates["pool_id"] = None
            next_pool_id = None
        elif body.pool_id is not None:
            if conn.execute("SELECT id FROM subscription_pools WHERE id = ?", (body.pool_id,)).fetchone() is None:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="目标主账号订阅池不存在")
            updates["pool_id"] = body.pool_id
            next_pool_id = body.pool_id

        if body.clear_default_user:
            updates["default_user_id"] = None
        elif body.default_user_id is not None:
            if conn.execute("SELECT id FROM users WHERE id = ?", (body.default_user_id,)).fetchone() is None:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="目标使用人不存在")
            updates["default_user_id"] = body.default_user_id

        assignments = ", ".join(f"{col} = ?" for col in updates.keys())
        conn.execute(f"UPDATE accounts SET {assignments} WHERE id = ?", [*updates.values(), account_id])

        # Synchronize primary_account_id and demote any displaced primary account cleanly.
        old_pool_id = int(existing["pool_id"]) if existing["pool_id"] is not None else None
        if old_pool_id is not None and (old_pool_id != next_pool_id or next_role != "primary"):
            conn.execute(
                "UPDATE subscription_pools SET primary_account_id = NULL, updated_at = ? WHERE id = ? AND primary_account_id = ?",
                (now_iso, old_pool_id, account_id),
            )
        if next_role == "primary" and next_pool_id is not None:
            _sync_pool_primary_account(
                conn,
                pool_id=next_pool_id,
                primary_account_id=account_id,
                now_iso=now_iso,
            )

        if old_pool_id != next_pool_id:
            refresh_quota_cycles(
                conn, tz=runtime.settings.timezone, pool_ids={old_pool_id, next_pool_id} - {None},
                account_ids={account_id},
            )

        auto_claimed_devices = 0
        if body.default_user_id is not None and not body.clear_default_user:
            # Automatically claim currently unassigned devices whose effective account is this account.
            auto_claimed_devices = conn.execute(
                """
                UPDATE devices
                SET user_id = ?
                WHERE user_id IS NULL
                  AND COALESCE(manual_account_id, observed_account_id) = ?
                """,
                (body.default_user_id, account_id),
            ).rowcount

    return {
        "ok": True,
        "account_id": account_id,
        "role": next_role,
        "pool_id": next_pool_id,
        "auto_claimed_devices": max(0, auto_claimed_devices),
    }


@router.delete("/accounts/{account_id}")
def delete_admin_account(
    account_id: int,
    request: Request,
    _: SessionClaims = Depends(require_admin),
) -> dict[str, object]:
    runtime = get_runtime(request)
    with runtime.db.write_connection() as conn:
        existing = conn.execute("SELECT id, pool_id FROM accounts WHERE id = ?", (account_id,)).fetchone()
        if existing is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="未找到该账号")

        # Merge any ledger rows referencing this account back to account_id = 0 to keep totals conserved.
        conn.execute(
            """
            INSERT INTO account_usage_hourly (
                device_id, account_id, bucket_start, date_key, source, model_key, model, display_name,
                input_tokens, output_tokens, cache_read_tokens, total_tokens, responses, tool_calls
            )
            SELECT device_id, 0, bucket_start, date_key, source, model_key, model, display_name,
                   input_tokens, output_tokens, cache_read_tokens, total_tokens, responses, tool_calls
            FROM account_usage_hourly
            WHERE account_id = ?
            ON CONFLICT(device_id, account_id, bucket_start, source, model_key) DO UPDATE SET
                input_tokens = account_usage_hourly.input_tokens + excluded.input_tokens,
                output_tokens = account_usage_hourly.output_tokens + excluded.output_tokens,
                cache_read_tokens = account_usage_hourly.cache_read_tokens + excluded.cache_read_tokens,
                total_tokens = account_usage_hourly.total_tokens + excluded.total_tokens,
                responses = account_usage_hourly.responses + excluded.responses,
                tool_calls = account_usage_hourly.tool_calls + excluded.tool_calls
            """,
            (account_id,),
        )
        conn.execute("DELETE FROM account_usage_hourly WHERE account_id = ?", (account_id,))

        conn.execute(
            """
            INSERT INTO account_usage_daily (
                device_id, account_id, date, source, model_key, model, display_name,
                input_tokens, output_tokens, cache_read_tokens, total_tokens, responses, tool_calls
            )
            SELECT device_id, 0, date, source, model_key, model, display_name,
                   input_tokens, output_tokens, cache_read_tokens, total_tokens, responses, tool_calls
            FROM account_usage_daily
            WHERE account_id = ?
            ON CONFLICT(device_id, account_id, date, source, model_key) DO UPDATE SET
                input_tokens = account_usage_daily.input_tokens + excluded.input_tokens,
                output_tokens = account_usage_daily.output_tokens + excluded.output_tokens,
                cache_read_tokens = account_usage_daily.cache_read_tokens + excluded.cache_read_tokens,
                total_tokens = account_usage_daily.total_tokens + excluded.total_tokens,
                responses = account_usage_daily.responses + excluded.responses,
                tool_calls = account_usage_daily.tool_calls + excluded.tool_calls
            """,
            (account_id,),
        )
        conn.execute("DELETE FROM account_usage_daily WHERE account_id = ?", (account_id,))

        conn.execute(
            """
            INSERT INTO account_prompts_hourly (device_id, account_id, bucket_start, date_key, source, user_prompts)
            SELECT device_id, 0, bucket_start, date_key, source, user_prompts
            FROM account_prompts_hourly
            WHERE account_id = ?
            ON CONFLICT(device_id, account_id, bucket_start, source) DO UPDATE SET
                user_prompts = account_prompts_hourly.user_prompts + excluded.user_prompts
            """,
            (account_id,),
        )
        conn.execute("DELETE FROM account_prompts_hourly WHERE account_id = ?", (account_id,))

        conn.execute(
            """
            INSERT INTO account_prompts_daily (device_id, account_id, date, source, user_prompts)
            SELECT device_id, 0, date, source, user_prompts
            FROM account_prompts_daily
            WHERE account_id = ?
            ON CONFLICT(device_id, account_id, date, source) DO UPDATE SET
                user_prompts = account_prompts_daily.user_prompts + excluded.user_prompts
            """,
            (account_id,),
        )
        conn.execute("DELETE FROM account_prompts_daily WHERE account_id = ?", (account_id,))

        conn.execute("UPDATE subscription_pools SET primary_account_id = NULL WHERE primary_account_id = ?", (account_id,))
        conn.execute(
            "UPDATE devices SET observed_account_id = NULL, account_email = NULL, account_name = NULL WHERE observed_account_id = ?",
            (account_id,),
        )
        conn.execute("UPDATE devices SET manual_account_id = NULL WHERE manual_account_id = ?", (account_id,))
        conn.execute("DELETE FROM accounts WHERE id = ?", (account_id,))
        if existing["pool_id"] is not None:
            refresh_quota_cycles(conn, tz=runtime.settings.timezone, pool_ids={existing["pool_id"]})

    return {"ok": True, "deleted_account_id": account_id}


# --- Devices (Assign User & Account independently) ---


@router.get("/devices")
def list_admin_devices(
    request: Request,
    _: SessionClaims = Depends(require_admin),
) -> dict[str, object]:
    runtime = get_runtime(request)
    tz = runtime.settings.timezone
    now = datetime.now(tz)

    with runtime.db.read_connection() as conn:
        settings_row = get_app_settings(conn)
        online_cutoff = now - timedelta(minutes=int(settings_row["online_threshold_minutes"] or 15))
        users = {int(u["id"]): u for u in conn.execute("SELECT id, name, color FROM users").fetchall()}
        accounts = {
            int(a["id"]): a
            for a in conn.execute(
                "SELECT id, email, role, pool_id, detected_tier_id, detected_tier_name FROM accounts"
            ).fetchall()
        }
        pools = {
            int(p["id"]): p
            for p in conn.execute("SELECT id, name, plan_type FROM subscription_pools").fetchall()
        }
        devices = conn.execute(
            """
            SELECT device_id, user_id, observed_account_id, manual_account_id, custom_label,
                   label, hostname, platform, os_version, arch, client_kind, client_version,
                   member_display_name, account_source, last_received_at, last_trigger,
                   last_policy_json, last_policy_issued_at
            FROM devices
            ORDER BY (user_id IS NOT NULL) ASC, last_received_at DESC
            """
        ).fetchall()

        unassigned_ledger_by_dev = {
            str(r["device_id"]): int(r["tot"] or 0)
            for r in conn.execute(
                "SELECT device_id, SUM(total_tokens) AS tot FROM account_usage_daily WHERE account_id = 0 GROUP BY device_id"
            ).fetchall()
        }
        distinct_acc_by_dev = {
            str(r["device_id"]): int(r["cnt"] or 0)
            for r in conn.execute(
                "SELECT device_id, COUNT(DISTINCT account_id) AS cnt FROM account_usage_daily WHERE account_id > 0 GROUP BY device_id"
            ).fetchall()
        }

        items = []
        for d in devices:
            did = str(d["device_id"])
            uid = int(d["user_id"]) if d["user_id"] is not None else None
            urow = users.get(uid) if uid is not None else None
            obs_id = int(d["observed_account_id"]) if d["observed_account_id"] is not None else None
            man_id = int(d["manual_account_id"]) if d["manual_account_id"] is not None else None
            eff_id = man_id if man_id is not None else obs_id
            obs_acc = accounts.get(obs_id) if obs_id is not None else None
            eff_acc = accounts.get(eff_id) if eff_id is not None else None
            pid = int(eff_acc["pool_id"]) if (eff_acc is not None and eff_acc["pool_id"] is not None) else None
            prow = pools.get(pid) if pid is not None else None
            pool_plan_type = str(prow["plan_type"]) if prow is not None else None
            tier_mismatch = (
                check_tier_mismatch(pool_plan_type, eff_acc["detected_tier_id"], eff_acc["detected_tier_name"])
                if eff_acc is not None
                else False
            )

            last_dt = _parse_iso(d["last_received_at"], tz)
            guard_status = None
            guard_highest_ratio = None
            guard_matched_rule_name = None
            raw_policy = d["last_policy_json"]
            if raw_policy:
                try:
                    parsed_policy = json.loads(raw_policy)
                    if isinstance(parsed_policy, dict):
                        guard_status = parsed_policy.get("decision")
                        guard_highest_ratio = parsed_policy.get("highest_ratio")
                        mr = parsed_policy.get("matched_rule")
                        if isinstance(mr, dict):
                            guard_matched_rule_name = mr.get("name")
                except (ValueError, TypeError):
                    pass
            items.append(
                {
                    "device_id": did,
                    "user_id": uid,
                    "user_name": str(urow["name"]) if urow is not None else None,
                    "user_color": str(urow["color"]) if urow is not None else None,
                    "member_id": uid,
                    "member_name": str(urow["name"]) if urow is not None else "待分配设备",
                    "custom_label": d["custom_label"],
                    "label": d["label"],
                    "display_name": _device_display_name(d),
                    "hostname": d["hostname"],
                    "platform": d["platform"],
                    "os_version": d["os_version"],
                    "arch": d["arch"],
                    "client_kind": d["client_kind"],
                    "client_version": d["client_version"],
                    "member_display_name": d["member_display_name"],
                    "observed_account_id": obs_id,
                    "observed_account_email": str(obs_acc["email"]) if obs_acc is not None else None,
                    "manual_account_id": man_id,
                    "effective_account_id": eff_id,
                    "account_email": str(eff_acc["email"]) if eff_acc is not None else None,
                    "account_role": str(eff_acc["role"]) if eff_acc is not None else "unknown",
                    "account_source": d["account_source"],
                    "detected_tier_name": eff_acc["detected_tier_name"] if eff_acc is not None else None,
                    "pool_id": pid,
                    "pool_name": str(prow["name"]) if prow is not None else None,
                    "pool_plan_type": pool_plan_type,
                    "tier_mismatch": tier_mismatch,
                    "distinct_account_count": distinct_acc_by_dev.get(did, 0),
                    "unassigned_account_tokens": unassigned_ledger_by_dev.get(did, 0),
                    "last_received_at": d["last_received_at"],
                    "last_trigger": d["last_trigger"],
                    "is_online": last_dt is not None and last_dt >= online_cutoff,
                    "guard_status": guard_status,
                    "guard_highest_ratio": guard_highest_ratio,
                    "guard_matched_rule_name": guard_matched_rule_name,
                    "last_policy_issued_at": d["last_policy_issued_at"],
                }
            )
    return {"devices": items}


@router.patch("/devices/{device_id}")
def update_admin_device(
    device_id: str,
    body: UpdateDeviceRequest,
    request: Request,
    _: SessionClaims = Depends(require_admin),
) -> dict[str, object]:
    runtime = get_runtime(request)
    with runtime.db.write_connection() as conn:
        dev = conn.execute(
            "SELECT user_id, observed_account_id, manual_account_id FROM devices WHERE device_id = ?",
            (device_id,),
        ).fetchone()
        if dev is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="未找到该设备")

        updates: dict[str, object] = {}
        target_user_id = body.user_id if body.user_id is not None else body.member_id
        if body.clear_user:
            updates["user_id"] = None
        elif target_user_id is not None:
            if conn.execute("SELECT id FROM users WHERE id = ?", (target_user_id,)).fetchone() is None:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="目标使用人不存在")
            updates["user_id"] = target_user_id

        if body.clear_custom_label:
            updates["custom_label"] = None
        elif body.custom_label is not None:
            updates["custom_label"] = body.custom_label.strip() or None

        account_changed = False
        next_manual_acc = int(dev["manual_account_id"]) if dev["manual_account_id"] is not None else None
        obs_acc = int(dev["observed_account_id"]) if dev["observed_account_id"] is not None else None

        if body.clear_manual_account:
            updates["manual_account_id"] = None
            next_manual_acc = None
            account_changed = True
        elif body.manual_account_id is not None:
            if conn.execute("SELECT id FROM accounts WHERE id = ?", (body.manual_account_id,)).fetchone() is None:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="目标账号不存在")
            updates["manual_account_id"] = body.manual_account_id
            next_manual_acc = body.manual_account_id
            account_changed = True

        if updates:
            assignments = ", ".join(f"{col} = ?" for col in updates.keys())
            conn.execute(f"UPDATE devices SET {assignments} WHERE device_id = ?", [*updates.values(), device_id])

        reattributed_rows = 0
        next_effective_acc = next_manual_acc if next_manual_acc is not None else (obs_acc or 0)
        if account_changed or body.apply_history_mode:
            if body.history_mode == "reassign_all" and next_effective_acc <= 0:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="当前设备尚无生效账号，无法执行全量历史重归",
                )
            reattributed_rows = reattribute_device_account_history(
                conn,
                device_id=device_id,
                target_account_id=next_effective_acc,
                history_mode=body.history_mode,
            )

        refreshed = conn.execute(
            "SELECT user_id, observed_account_id, manual_account_id FROM devices WHERE device_id = ?",
            (device_id,),
        ).fetchone()

    return {
        "ok": True,
        "device_id": device_id,
        "user_id": refreshed["user_id"],
        "member_id": refreshed["user_id"],
        "manual_account_id": refreshed["manual_account_id"],
        "effective_account_id": refreshed["manual_account_id"] or refreshed["observed_account_id"],
        "reattributed_rows": reattributed_rows,
    }


@router.delete("/devices/{device_id}")
def delete_admin_device(
    device_id: str,
    request: Request,
    _: SessionClaims = Depends(require_admin),
) -> dict[str, object]:
    runtime = get_runtime(request)
    with runtime.db.write_connection() as conn:
        dev = conn.execute("SELECT device_id FROM devices WHERE device_id = ?", (device_id,)).fetchone()
        if dev is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="未找到该设备")
        conn.execute("DELETE FROM devices WHERE device_id = ?", (device_id,))
    return {"ok": True, "deleted_device_id": device_id}


# --- Push Tokens & Audit Logs ---


@router.get("/tokens")
def list_admin_tokens(
    request: Request,
    _: SessionClaims = Depends(require_admin),
) -> dict[str, object]:
    runtime = get_runtime(request)
    with runtime.db.read_connection() as conn:
        settings_row = get_app_settings(conn)
        group_token = str(settings_row["group_ingest_token"])
        users = {int(u["id"]): u for u in conn.execute("SELECT * FROM users").fetchall()}

        rows = conn.execute("SELECT * FROM push_tokens ORDER BY id DESC").fetchall()
        tokens = []
        for r in rows:
            uid = int(r["bound_user_id"]) if r["bound_user_id"] is not None else None
            user_name = str(users[uid]["name"]) if (uid is not None and uid in users) else None
            tokens.append(
                {
                    "id": int(r["id"]),
                    "name": str(r["name"]),
                    "token_prefix": str(r["token_prefix"]),
                    "bound_user_id": uid,
                    "bound_user_name": user_name,
                    "bound_member_id": uid,
                    "bound_member_name": user_name,
                    "revoked_at": r["revoked_at"],
                    "last_used_at": r["last_used_at"],
                    "created_at": str(r["created_at"]),
                }
            )
    return {
        "group_token": group_token,
        "group_token_preview": token_preview(group_token),
        "tokens": tokens,
    }


@router.post("/tokens")
def create_admin_token(
    body: CreatePushTokenRequest,
    request: Request,
    _: SessionClaims = Depends(require_admin),
) -> dict[str, object]:
    runtime = get_runtime(request)
    now_iso = datetime.now(runtime.settings.timezone).isoformat(timespec="seconds")
    name = body.name.strip()
    if not name:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="密钥名称不能为空")

    bound_uid = body.resolved_bound_user_id()
    raw_token = generate_token(prefix="agym_")
    digest = hash_token(raw_token)
    prefix = token_preview(raw_token)

    with runtime.db.write_connection() as conn:
        settings_row = get_app_settings(conn)
        group_name = str(settings_row["group_name"])
        if bound_uid is not None:
            if conn.execute("SELECT id FROM users WHERE id = ?", (bound_uid,)).fetchone() is None:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="绑定的使用人不存在")
        cursor = conn.execute(
            """
            INSERT INTO push_tokens (name, token_hash, token_prefix, bound_user_id, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (name, digest, prefix, bound_uid, now_iso),
        )
        token_id = int(cursor.lastrowid)

    import_uri = "agy-sync://v1?" + urlencode(
        [
            ("url", runtime.settings.push_endpoint_url),
            ("token", raw_token),
            ("interval", "5"),
            ("enable", "1"),
            ("name", group_name),
        ],
        quote_via=quote,
    )

    return {
        "id": token_id,
        "name": name,
        "token": raw_token,
        "token_prefix": prefix,
        "bound_user_id": bound_uid,
        "bound_member_id": bound_uid,
        "import_uri": import_uri,
        "linux_import_command": f"agy-usage sync import {shlex.quote(import_uri)} --push",
        "created_at": now_iso,
    }


@router.delete("/tokens/{token_id}")
def revoke_admin_token(
    token_id: int,
    request: Request,
    _: SessionClaims = Depends(require_admin),
) -> dict[str, object]:
    runtime = get_runtime(request)
    now_iso = datetime.now(runtime.settings.timezone).isoformat(timespec="seconds")
    with runtime.db.write_connection() as conn:
        row = conn.execute("SELECT id FROM push_tokens WHERE id = ?", (token_id,)).fetchone()
        if row is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="未找到该密钥")
        conn.execute(
            "UPDATE push_tokens SET revoked_at = COALESCE(revoked_at, ?) WHERE id = ?",
            (now_iso, token_id),
        )
    return {"ok": True, "token_id": token_id, "revoked_at": now_iso}


@router.post("/tokens/rotate-group")
def rotate_group_token(
    request: Request,
    _: SessionClaims = Depends(require_admin),
) -> dict[str, object]:
    runtime = get_runtime(request)
    now_iso = datetime.now(runtime.settings.timezone).isoformat(timespec="seconds")
    new_token = generate_token(prefix="agy_")
    with runtime.db.write_connection() as conn:
        conn.execute(
            "UPDATE app_settings SET group_ingest_token = ?, updated_at = ? WHERE id = 1",
            (new_token, now_iso),
        )
    return {
        "group_token": new_token,
        "group_token_preview": token_preview(new_token),
        "updated_at": now_iso,
    }


@router.get("/events")
def list_admin_events(
    request: Request,
    limit: int = 50,
    _: SessionClaims = Depends(require_admin),
) -> dict[str, object]:
    runtime = get_runtime(request)
    clamped = min(max(limit, 1), 200)
    with runtime.db.read_connection() as conn:
        rows = conn.execute(
            """
            SELECT e.event_id, e.device_id, e.user_id, e.account_id, e.trigger, e.sent_at,
                   e.received_at, e.status, e.token_label,
                   COALESCE(d.custom_label, d.label, d.hostname, e.device_id) AS device_name,
                   u.name AS user_name,
                   a.email AS account_email
            FROM ingest_events e
            LEFT JOIN devices d ON d.device_id = e.device_id
            LEFT JOIN users u ON u.id = e.user_id
            LEFT JOIN accounts a ON a.id = e.account_id
            ORDER BY e.received_at DESC
            LIMIT ?
            """,
            (clamped,),
        ).fetchall()
        events = [dict(r) for r in rows]
    return {"events": events}


# --- Quota Guard Rules ---


@router.get("/quota-rules")
def list_admin_quota_rules(
    request: Request,
    _: SessionClaims = Depends(require_admin),
) -> dict[str, object]:
    runtime = get_runtime(request)
    tz = runtime.settings.timezone
    with runtime.db.read_connection() as conn:
        rules = list_quota_rules_with_usage(conn, tz=tz)
    return {"rules": rules}


@router.post("/quota-rules", status_code=status.HTTP_201_CREATED)
def create_admin_quota_rule(
    body: CreateQuotaRuleRequest,
    request: Request,
    _: SessionClaims = Depends(require_admin),
) -> dict[str, object]:
    runtime = get_runtime(request)
    tz = runtime.settings.timezone
    now = datetime.now(tz)
    now_iso = now.isoformat(timespec="seconds")

    with runtime.db.write_connection() as conn:
        if body.device_id is not None:
            if conn.execute("SELECT 1 FROM devices WHERE device_id = ?", (body.device_id,)).fetchone() is None:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="目标设备不存在")
        if body.user_id is not None:
            if conn.execute("SELECT 1 FROM users WHERE id = ?", (body.user_id,)).fetchone() is None:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="目标成员不存在")
        if body.account_id is not None:
            if conn.execute("SELECT 1 FROM accounts WHERE id = ?", (body.account_id,)).fetchone() is None:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="目标账号不存在")
        if body.pool_id is not None:
            if conn.execute("SELECT 1 FROM subscription_pools WHERE id = ?", (body.pool_id,)).fetchone() is None:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="目标订阅池不存在")

        cursor = conn.execute(
            """
            INSERT INTO quota_rules (
                name, scope_type, device_id, user_id, account_id, pool_id,
                window_kind, metric, limit_value, warn_ratio, action, enabled, note,
                created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                body.name,
                body.scope_type,
                body.device_id,
                body.user_id,
                body.account_id,
                body.pool_id,
                body.window_kind,
                body.metric,
                body.limit_value,
                body.warn_ratio,
                body.action,
                1 if body.enabled else 0,
                body.note.strip() if body.note and body.note.strip() else None,
                now_iso,
                now_iso,
            ),
        )
        new_id = int(cursor.lastrowid)
        rules = list_quota_rules_with_usage(conn, tz=tz, now=now)
        created = next((r for r in rules if r["id"] == new_id), None)
    return created or {"id": new_id}


@router.patch("/quota-rules/{rule_id}")
def update_admin_quota_rule(
    rule_id: int,
    body: UpdateQuotaRuleRequest,
    request: Request,
    _: SessionClaims = Depends(require_admin),
) -> dict[str, object]:
    runtime = get_runtime(request)
    tz = runtime.settings.timezone
    now = datetime.now(tz)
    now_iso = now.isoformat(timespec="seconds")

    with runtime.db.write_connection() as conn:
        existing = conn.execute("SELECT id FROM quota_rules WHERE id = ?", (rule_id,)).fetchone()
        if existing is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="未找到该预算规则")

        updates: dict[str, object] = {"updated_at": now_iso}
        if body.name is not None:
            updates["name"] = body.name
        if body.window_kind is not None:
            updates["window_kind"] = body.window_kind
        if body.metric is not None:
            updates["metric"] = body.metric
        if body.limit_value is not None:
            updates["limit_value"] = body.limit_value
        if body.warn_ratio is not None:
            updates["warn_ratio"] = body.warn_ratio
        if body.action is not None:
            updates["action"] = body.action
        if body.enabled is not None:
            updates["enabled"] = 1 if body.enabled else 0
        if body.clear_note:
            updates["note"] = None
        elif body.note is not None:
            updates["note"] = body.note.strip() or None

        assignments = ", ".join(f"{col} = ?" for col in updates.keys())
        conn.execute(f"UPDATE quota_rules SET {assignments} WHERE id = ?", [*updates.values(), rule_id])
        rules = list_quota_rules_with_usage(conn, tz=tz, now=now)
        updated = next((r for r in rules if r["id"] == rule_id), None)
    return updated or {"ok": True, "id": rule_id}


@router.delete("/quota-rules/{rule_id}")
def delete_admin_quota_rule(
    rule_id: int,
    request: Request,
    _: SessionClaims = Depends(require_admin),
) -> dict[str, object]:
    runtime = get_runtime(request)
    with runtime.db.write_connection() as conn:
        existing = conn.execute("SELECT id FROM quota_rules WHERE id = ?", (rule_id,)).fetchone()
        if existing is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="未找到该预算规则")
        conn.execute("DELETE FROM quota_rules WHERE id = ?", (rule_id,))
    return {"ok": True, "deleted_rule_id": rule_id}
