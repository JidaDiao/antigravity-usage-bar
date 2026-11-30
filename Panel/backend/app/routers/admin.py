from __future__ import annotations

from datetime import datetime, timedelta
from urllib.parse import quote, urlencode
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status

from app.db import MEMBER_COLOR_TOKENS, get_app_settings
from app.deps import get_runtime, is_https_request, require_admin
from app.ingest import _cleanup_orphaned_fallback_member
from app.queries import _member_display_label, _parse_iso
from app.schemas import (
    CreatePushTokenRequest,
    MergeMembersRequest,
    RebindDeviceRequest,
    UpdateMemberRequest,
    UpdateSettingsRequest,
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


def _serialize_settings(row) -> dict[str, object]:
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
        "group_ingest_token": str(row["group_ingest_token"]),
        "group_ingest_token_preview": token_preview(str(row["group_ingest_token"])),
        "updated_at": str(row["updated_at"]),
    }


@router.get("/settings")
def get_admin_settings(
    request: Request,
    _: SessionClaims = Depends(require_admin),
) -> dict[str, object]:
    runtime = get_runtime(request)
    with runtime.db.read_connection() as conn:
        row = get_app_settings(conn)
        return _serialize_settings(row)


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
        # Refresh the current admin's cookie so they stay logged in while older sessions expire immediately.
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


@router.get("/members")
def list_admin_members(
    request: Request,
    _: SessionClaims = Depends(require_admin),
) -> dict[str, object]:
    runtime = get_runtime(request)
    tz = runtime.settings.timezone
    now = datetime.now(tz)

    with runtime.db.read_connection() as conn:
        settings_row = get_app_settings(conn)
        online_cutoff = now - timedelta(minutes=int(settings_row["online_threshold_minutes"] or 15))
        members = conn.execute("SELECT * FROM members ORDER BY id ASC").fetchall()
        devices = conn.execute("SELECT * FROM devices ORDER BY last_received_at DESC").fetchall()

        dev_by_member: dict[int, list] = {}
        for d in devices:
            dev_by_member.setdefault(int(d["member_id"]), []).append(d)

        items = []
        for m in members:
            mid = int(m["id"])
            m_devs = dev_by_member.get(mid, [])
            online_cnt = sum(
                1 for d in m_devs
                if (dt := _parse_iso(d["last_received_at"], tz)) is not None and dt >= online_cutoff
            )
            items.append(
                {
                    "id": mid,
                    "name": _member_display_label(m, m_devs),
                    "custom_name": m["custom_name"],
                    "display_name": m["display_name"],
                    "account_name": m["account_name"],
                    "email": m["canonical_email"],
                    "fallback_key": m["fallback_key"],
                    "color": str(m["color"]),
                    "daily_token_limit": m["daily_token_limit"],
                    "monthly_token_limit": m["monthly_token_limit"],
                    "is_hidden": bool(m["is_hidden"]),
                    "device_count": len(m_devs),
                    "online_device_count": online_cnt,
                    "created_at": str(m["created_at"]),
                    "updated_at": str(m["updated_at"]),
                }
            )
    return {"members": items, "color_options": list(MEMBER_COLOR_TOKENS)}


@router.patch("/members/{member_id}")
def update_admin_member(
    member_id: int,
    body: UpdateMemberRequest,
    request: Request,
    _: SessionClaims = Depends(require_admin),
) -> dict[str, object]:
    runtime = get_runtime(request)
    now_iso = datetime.now(runtime.settings.timezone).isoformat(timespec="seconds")

    with runtime.db.write_connection() as conn:
        existing = conn.execute("SELECT * FROM members WHERE id = ?", (member_id,)).fetchone()
        if existing is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="未找到该成员")

        updates: dict[str, object] = {"updated_at": now_iso}
        if body.clear_custom_name:
            updates["custom_name"] = None
        elif body.custom_name is not None:
            cleaned = body.custom_name.strip()
            updates["custom_name"] = cleaned or None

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

        assignments = ", ".join(f"{col} = ?" for col in updates.keys())
        conn.execute(
            f"UPDATE members SET {assignments} WHERE id = ?",
            [*updates.values(), member_id],
        )
        updated = conn.execute("SELECT * FROM members WHERE id = ?", (member_id,)).fetchone()
        m_devs = conn.execute("SELECT * FROM devices WHERE member_id = ?", (member_id,)).fetchall()

    return {
        "id": int(updated["id"]),
        "name": _member_display_label(updated, m_devs),
        "custom_name": updated["custom_name"],
        "email": updated["canonical_email"],
        "color": str(updated["color"]),
        "daily_token_limit": updated["daily_token_limit"],
        "monthly_token_limit": updated["monthly_token_limit"],
        "is_hidden": bool(updated["is_hidden"]),
    }


@router.post("/members/merge")
def merge_admin_members(
    body: MergeMembersRequest,
    request: Request,
    _: SessionClaims = Depends(require_admin),
) -> dict[str, object]:
    if body.source_member_id == body.target_member_id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="不能将成员合并到自身")

    runtime = get_runtime(request)
    now_iso = datetime.now(runtime.settings.timezone).isoformat(timespec="seconds")

    with runtime.db.write_connection() as conn:
        src = conn.execute("SELECT * FROM members WHERE id = ?", (body.source_member_id,)).fetchone()
        dst = conn.execute("SELECT * FROM members WHERE id = ?", (body.target_member_id,)).fetchone()
        if src is None or dst is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="源成员或目标成员不存在")

        moved = conn.execute(
            "UPDATE devices SET member_id = ?, manual_member_override = 1 WHERE member_id = ?",
            (body.target_member_id, body.source_member_id),
        ).rowcount
        conn.execute(
            "UPDATE push_tokens SET bound_member_id = ? WHERE bound_member_id = ?",
            (body.target_member_id, body.source_member_id),
        )
        conn.execute(
            "UPDATE ingest_events SET member_id = ? WHERE member_id = ?",
            (body.target_member_id, body.source_member_id),
        )
        # Preserve email/name on target if target lacked them.
        if dst["canonical_email"] is None and src["canonical_email"] is not None:
            conn.execute(
                "UPDATE members SET canonical_email = NULL WHERE id = ?",
                (body.source_member_id,),
            )
            conn.execute(
                "UPDATE members SET canonical_email = ?, fallback_key = NULL, updated_at = ? WHERE id = ?",
                (src["canonical_email"], now_iso, body.target_member_id),
            )
        conn.execute("DELETE FROM members WHERE id = ?", (body.source_member_id,))

    return {
        "ok": True,
        "moved_devices": moved,
        "target_member_id": body.target_member_id,
    }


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
        members = {int(m["id"]): m for m in conn.execute("SELECT * FROM members").fetchall()}
        devices = conn.execute("SELECT * FROM devices ORDER BY last_received_at DESC").fetchall()
        dev_by_member: dict[int, list] = {}
        for d in devices:
            dev_by_member.setdefault(int(d["member_id"]), []).append(d)

        items = []
        for d in devices:
            mid = int(d["member_id"])
            mrow = members[mid]
            last_dt = _parse_iso(d["last_received_at"], tz)
            items.append(
                {
                    "device_id": d["device_id"],
                    "member_id": mid,
                    "member_name": _member_display_label(mrow, dev_by_member.get(mid, [])),
                    "member_color": str(mrow["color"]),
                    "manual_member_override": bool(d["manual_member_override"]),
                    "label": d["label"],
                    "display_name": d["label"] or d["hostname"],
                    "hostname": d["hostname"],
                    "platform": d["platform"],
                    "os_version": d["os_version"],
                    "arch": d["arch"],
                    "client_kind": d["client_kind"],
                    "client_version": d["client_version"],
                    "account_email": d["account_email"],
                    "account_source": d["account_source"],
                    "last_received_at": d["last_received_at"],
                    "last_trigger": d["last_trigger"],
                    "is_online": last_dt is not None and last_dt >= online_cutoff,
                }
            )
    return {"devices": items}


@router.patch("/devices/{device_id}")
def rebind_admin_device(
    device_id: str,
    body: RebindDeviceRequest,
    request: Request,
    _: SessionClaims = Depends(require_admin),
) -> dict[str, object]:
    runtime = get_runtime(request)
    with runtime.db.write_connection() as conn:
        dev = conn.execute("SELECT member_id FROM devices WHERE device_id = ?", (device_id,)).fetchone()
        if dev is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="未找到该设备")
        target = conn.execute("SELECT id FROM members WHERE id = ?", (body.member_id,)).fetchone()
        if target is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="目标成员不存在")

        old_member_id = int(dev["member_id"])
        conn.execute(
            "UPDATE devices SET member_id = ?, manual_member_override = ? WHERE device_id = ?",
            (body.member_id, 1 if body.manual_override else 0, device_id),
        )
        if old_member_id != body.member_id:
            _cleanup_orphaned_fallback_member(conn, old_member_id)

    return {"ok": True, "device_id": device_id, "member_id": body.member_id}


@router.delete("/devices/{device_id}")
def delete_admin_device(
    device_id: str,
    request: Request,
    _: SessionClaims = Depends(require_admin),
) -> dict[str, object]:
    runtime = get_runtime(request)
    with runtime.db.write_connection() as conn:
        dev = conn.execute("SELECT member_id FROM devices WHERE device_id = ?", (device_id,)).fetchone()
        if dev is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="未找到该设备")
        old_member_id = int(dev["member_id"])
        conn.execute("DELETE FROM devices WHERE device_id = ?", (device_id,))
        _cleanup_orphaned_fallback_member(conn, old_member_id)
    return {"ok": True, "deleted_device_id": device_id}


@router.get("/tokens")
def list_admin_tokens(
    request: Request,
    _: SessionClaims = Depends(require_admin),
) -> dict[str, object]:
    runtime = get_runtime(request)
    with runtime.db.read_connection() as conn:
        settings_row = get_app_settings(conn)
        group_token = str(settings_row["group_ingest_token"])
        members = {int(m["id"]): m for m in conn.execute("SELECT * FROM members").fetchall()}
        devices = conn.execute("SELECT * FROM devices").fetchall()
        dev_by_member: dict[int, list] = {}
        for d in devices:
            dev_by_member.setdefault(int(d["member_id"]), []).append(d)

        rows = conn.execute("SELECT * FROM push_tokens ORDER BY id DESC").fetchall()
        tokens = []
        for r in rows:
            mid = int(r["bound_member_id"]) if r["bound_member_id"] is not None else None
            member_name = (
                _member_display_label(members[mid], dev_by_member.get(mid, []))
                if mid is not None and mid in members
                else None
            )
            tokens.append(
                {
                    "id": int(r["id"]),
                    "name": str(r["name"]),
                    "token_prefix": str(r["token_prefix"]),
                    "bound_member_id": mid,
                    "bound_member_name": member_name,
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

    raw_token = generate_token(prefix="agym_")
    digest = hash_token(raw_token)
    prefix = token_preview(raw_token)

    with runtime.db.write_connection() as conn:
        settings_row = get_app_settings(conn)
        group_name = str(settings_row["group_name"])
        if body.bound_member_id is not None:
            row = conn.execute("SELECT id FROM members WHERE id = ?", (body.bound_member_id,)).fetchone()
            if row is None:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="绑定的成员不存在")
        cursor = conn.execute(
            """
            INSERT INTO push_tokens (name, token_hash, token_prefix, bound_member_id, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (name, digest, prefix, body.bound_member_id, now_iso),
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
        "bound_member_id": body.bound_member_id,
        "import_uri": import_uri,
        "linux_import_command": f"agy-usage sync import '{import_uri}' --push",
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
            SELECT e.event_id, e.device_id, e.member_id, e.trigger, e.sent_at,
                   e.received_at, e.status, e.token_label,
                   COALESCE(d.label, d.hostname, e.device_id) AS device_name,
                   COALESCE(m.custom_name, m.display_name, m.account_name, m.canonical_email) AS member_name
            FROM ingest_events e
            LEFT JOIN devices d ON d.device_id = e.device_id
            LEFT JOIN members m ON m.id = e.member_id
            ORDER BY e.received_at DESC
            LIMIT ?
            """,
            (clamped,),
        ).fetchall()
        events = [dict(r) for r in rows]
    return {"events": events}
