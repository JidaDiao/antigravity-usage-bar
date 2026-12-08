from __future__ import annotations

from datetime import datetime, timedelta
import hashlib
import json
import sqlite3
from typing import Any
from zoneinfo import ZoneInfo

from app.db import get_app_settings


SCOPE_PRIORITY: dict[str, int] = {
    "device": 0,
    "user_pool": 1,
    "user": 2,
    "account": 3,
    "pool": 4,
}

WINDOW_LABELS: dict[str, str] = {
    "5h": "近 5 个整点小时",
    "today": "今日",
    "week": "本周",
    "month": "本月",
}

METRIC_LABELS: dict[str, str] = {
    "total_tokens": "总 Tokens",
    "weighted_usage": "加权 Tokens",
}

SCOPE_LABELS: dict[str, str] = {
    "device": "设备",
    "user": "成员",
    "account": "账号",
    "pool": "订阅池",
    "user_pool": "成员在池内份额",
}


def format_token_compact(value: int) -> str:
    if value >= 1_000_000_000:
        return f"{value / 1_000_000_000:.2f}B"
    if value >= 1_000_000:
        return f"{value / 1_000_000:.2f}M"
    if value >= 1_000:
        return f"{value / 1_000:.1f}K"
    return str(value)


def _format_reset_hint(reset_at_iso: str, window_kind: str, current: datetime) -> str:
    try:
        dt = datetime.fromisoformat(reset_at_iso)
    except ValueError:
        return reset_at_iso
    if window_kind == "5h":
        return dt.strftime("%H:%M")
    if window_kind == "today":
        return "明日 00:00"
    if window_kind == "week":
        return f"下周一 ({dt.strftime('%m-%d')}) 00:00"
    return f"下月 1 日 ({dt.strftime('%m-%d')}) 00:00"


def _five_hour_slot_iso(current: datetime) -> list[str]:
    current_hour = current.replace(minute=0, second=0, microsecond=0)
    return [
        (current_hour - timedelta(hours=offset)).isoformat(timespec="seconds")
        for offset in range(4, -1, -1)
    ]


def _window_reset_iso(window_kind: str, current: datetime) -> str:
    if window_kind == "5h":
        return (current.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)).isoformat(
            timespec="seconds"
        )
    today_midnight = current.replace(hour=0, minute=0, second=0, microsecond=0)
    if window_kind == "today":
        return (today_midnight + timedelta(days=1)).isoformat(timespec="seconds")
    if window_kind == "week":
        days_until_monday = 7 - current.date().weekday()
        return (today_midnight + timedelta(days=days_until_monday)).isoformat(timespec="seconds")
    # month
    if current.month == 12:
        next_month = today_midnight.replace(year=current.year + 1, month=1, day=1)
    else:
        next_month = today_midnight.replace(month=current.month + 1, day=1)
    return next_month.isoformat(timespec="seconds")


def _build_scope_clause(rule: sqlite3.Row) -> tuple[str, list[Any]] | None:
    scope = str(rule["scope_type"])
    if scope == "device":
        if not rule["device_id"]:
            return None
        return "device_id = ?", [str(rule["device_id"])]
    if scope == "user":
        if rule["user_id"] is None:
            return None
        return "device_id IN (SELECT device_id FROM devices WHERE user_id = ?)", [int(rule["user_id"])]
    if scope == "account":
        if rule["account_id"] is None:
            return None
        return "account_id = ?", [int(rule["account_id"])]
    if scope == "pool":
        if rule["pool_id"] is None:
            return None
        return "account_id IN (SELECT id FROM accounts WHERE pool_id = ?)", [int(rule["pool_id"])]
    if scope == "user_pool":
        if rule["user_id"] is None or rule["pool_id"] is None:
            return None
        return (
            "device_id IN (SELECT device_id FROM devices WHERE user_id = ?) "
            "AND account_id IN (SELECT id FROM accounts WHERE pool_id = ?)",
            [int(rule["user_id"]), int(rule["pool_id"])],
        )
    return None


def compute_rule_used_value(
    conn: sqlite3.Connection,
    rule: sqlite3.Row,
    *,
    current: datetime,
) -> int:
    scope_built = _build_scope_clause(rule)
    if scope_built is None:
        return 0
    scope_sql, scope_params = scope_built
    metric = str(rule["metric"] or "total_tokens")
    if metric == "weighted_usage":
        expr = "COALESCE(SUM(input_tokens + 4.0 * output_tokens + 0.1 * cache_read_tokens), 0)"
    else:
        expr = "COALESCE(SUM(total_tokens), 0)"

    window_kind = str(rule["window_kind"])
    today_date = current.date()
    today_str = today_date.isoformat()

    if window_kind == "5h":
        slots = _five_hour_slot_iso(current)
        slot_ph = ",".join("?" for _ in slots)
        row = conn.execute(
            f"""
            SELECT {expr} AS val
            FROM account_usage_hourly
            WHERE bucket_start IN ({slot_ph}) AND {scope_sql}
            """,
            [*slots, *scope_params],
        ).fetchone()
        return int(round(float(row["val"] or 0))) if row is not None else 0

    if window_kind == "today":
        start_str = today_str
    elif window_kind == "week":
        start_str = (today_date - timedelta(days=today_date.weekday())).isoformat()
    else:
        start_str = today_date.replace(day=1).isoformat()

    row = conn.execute(
        f"""
        SELECT {expr} AS val
        FROM account_usage_daily
        WHERE date >= ? AND date <= ? AND {scope_sql}
        """,
        [start_str, today_str, *scope_params],
    ).fetchone()
    return int(round(float(row["val"] or 0))) if row is not None else 0


def _evaluate_rule_row(
    conn: sqlite3.Connection,
    rule: sqlite3.Row,
    *,
    current: datetime,
) -> dict[str, Any]:
    used = compute_rule_used_value(conn, rule, current=current)
    limit_val = max(1, int(rule["limit_value"]))
    warn_ratio = float(rule["warn_ratio"] or 0.8)
    ratio = used / limit_val
    if ratio >= 1.0:
        status = "exceeded"
    elif ratio >= warn_ratio:
        status = "warning"
    else:
        status = "ok"

    window_kind = str(rule["window_kind"])
    reset_at = _window_reset_iso(window_kind, current)
    return {
        "id": int(rule["id"]),
        "name": str(rule["name"]),
        "scope_type": str(rule["scope_type"]),
        "device_id": rule["device_id"],
        "user_id": int(rule["user_id"]) if rule["user_id"] is not None else None,
        "account_id": int(rule["account_id"]) if rule["account_id"] is not None else None,
        "pool_id": int(rule["pool_id"]) if rule["pool_id"] is not None else None,
        "window_kind": window_kind,
        "window_label": WINDOW_LABELS.get(window_kind, window_kind),
        "metric": str(rule["metric"]),
        "metric_label": METRIC_LABELS.get(str(rule["metric"]), str(rule["metric"])),
        "action": str(rule["action"]),
        "warn_ratio": round(warn_ratio, 4),
        "used": used,
        "limit": limit_val,
        "ratio": round(ratio, 4),
        "status": status,
        "reset_at": reset_at,
    }


def _resolve_device_context(conn: sqlite3.Connection, device_id: str) -> dict[str, Any] | None:
    dev = conn.execute(
        "SELECT device_id, user_id, observed_account_id, manual_account_id FROM devices WHERE device_id = ?",
        (device_id,),
    ).fetchone()
    if dev is None:
        return None
    user_id = int(dev["user_id"]) if dev["user_id"] is not None else None
    eff_account_id = (
        int(dev["manual_account_id"])
        if dev["manual_account_id"] is not None
        else (int(dev["observed_account_id"]) if dev["observed_account_id"] is not None else None)
    )
    pool_id: int | None = None
    if eff_account_id is not None and eff_account_id > 0:
        acc = conn.execute("SELECT pool_id FROM accounts WHERE id = ?", (eff_account_id,)).fetchone()
        if acc is not None and acc["pool_id"] is not None:
            pool_id = int(acc["pool_id"])
    return {
        "device_id": str(dev["device_id"]),
        "user_id": user_id,
        "account_id": eff_account_id,
        "pool_id": pool_id,
    }


def _rule_matches_context(rule: sqlite3.Row, ctx: dict[str, Any]) -> bool:
    scope = str(rule["scope_type"])
    if scope == "device":
        return rule["device_id"] == ctx["device_id"]
    if scope == "user":
        return ctx["user_id"] is not None and rule["user_id"] == ctx["user_id"]
    if scope == "account":
        return ctx["account_id"] is not None and rule["account_id"] == ctx["account_id"]
    if scope == "pool":
        return ctx["pool_id"] is not None and rule["pool_id"] == ctx["pool_id"]
    if scope == "user_pool":
        return (
            ctx["user_id"] is not None
            and ctx["pool_id"] is not None
            and rule["user_id"] == ctx["user_id"]
            and rule["pool_id"] == ctx["pool_id"]
        )
    return False


def evaluate_device_quota_policy(
    conn: sqlite3.Connection,
    *,
    device_id: str,
    tz: ZoneInfo,
    now: datetime | None = None,
) -> dict[str, Any]:
    current = (now or datetime.now(tz)).astimezone(tz)
    settings_row = get_app_settings(conn)

    guard_enabled = bool(settings_row["guard_enabled"])
    ttl_seconds = max(60, int(settings_row["guard_policy_ttl_seconds"] or 600))
    fast_sync_ratio = float(settings_row["guard_fast_sync_ratio"] or 0.85)
    fast_sync_interval = max(15, int(settings_row["guard_fast_sync_interval_seconds"] or 60))
    fail_mode = str(settings_row["guard_fail_mode"] or "open")
    if fail_mode not in ("open", "closed"):
        fail_mode = "open"

    issued_at_iso = current.isoformat(timespec="seconds")
    expires_at_iso = (current + timedelta(seconds=ttl_seconds)).isoformat(timespec="seconds")

    ctx = _resolve_device_context(conn, device_id)
    evaluations: list[dict[str, Any]] = []
    if ctx is not None:
        all_enabled_rules = conn.execute(
            "SELECT * FROM quota_rules WHERE enabled = 1 ORDER BY id ASC"
        ).fetchall()
        for rule in all_enabled_rules:
            if _rule_matches_context(rule, ctx):
                evaluations.append(_evaluate_rule_row(conn, rule, current=current))

    highest_ratio = max((float(e["ratio"]) for e in evaluations), default=0.0)

    blocking_hits = [
        e for e in evaluations if e["action"] == "block" and e["used"] >= e["limit"]
    ]
    warning_hits = [
        e for e in evaluations if e["status"] in ("warning", "exceeded")
    ]

    def _rule_sort_key(item: dict[str, Any]) -> tuple[float, int, int]:
        return (
            -float(item["ratio"]),
            SCOPE_PRIORITY.get(str(item["scope_type"]), 99),
            int(item["id"]),
        )

    matched_rule: dict[str, Any] | None = None
    user_message: str | None = None

    if not guard_enabled:
        allowed = True
        decision = "disabled"
        if warning_hits:
            matched_rule = min(warning_hits, key=_rule_sort_key)
    elif blocking_hits:
        allowed = False
        decision = "block"
        matched_rule = min(blocking_hits, key=_rule_sort_key)
        win_label = matched_rule["window_label"]
        used_txt = format_token_compact(int(matched_rule["used"]))
        limit_txt = format_token_compact(int(matched_rule["limit"]))
        reset_hint = _format_reset_hint(str(matched_rule["reset_at"]), str(matched_rule["window_kind"]), current)
        metric_suffix = "加权 Tokens" if matched_rule["metric"] == "weighted_usage" else "Tokens"
        reset_action = "窗口滚动" if matched_rule["window_kind"] == "5h" else "重置"
        user_message = (
            f"已达到拼车预算「{matched_rule['name']}」（{win_label}）上限："
            f"{used_txt} / {limit_txt} {metric_suffix}，已自动暂停本机普通会话调用。"
            f"预计 {reset_hint} {reset_action}，或联系管理员调整限额。"
        )
    elif warning_hits:
        allowed = True
        decision = "warn"
        matched_rule = min(warning_hits, key=_rule_sort_key)
        win_label = matched_rule["window_label"]
        pct = round(float(matched_rule["ratio"]) * 100)
        user_message = (
            f"预算「{matched_rule['name']}」（{win_label}）已使用 {pct}%"
            f"（{format_token_compact(int(matched_rule['used']))} / {format_token_compact(int(matched_rule['limit']))}）。"
        )
    else:
        allowed = True
        decision = "allow"

    suggested_sync_interval_seconds: int | None = None
    if guard_enabled and (decision == "block" or highest_ratio >= fast_sync_ratio):
        suggested_sync_interval_seconds = fast_sync_interval

    digest_source = json.dumps(
        {
            "device_id": device_id,
            "guard_enabled": guard_enabled,
            "allowed": allowed,
            "decision": decision,
            "fail_mode": fail_mode,
            "matched_rule": matched_rule,
            "evaluations": evaluations,
        },
        sort_keys=True,
        ensure_ascii=False,
    )
    policy_id = hashlib.sha256(digest_source.encode("utf-8")).hexdigest()[:16]

    return {
        "policy_schema_version": 1,
        "policy_id": policy_id,
        "device_id": device_id,
        "guard_enabled": guard_enabled,
        "allowed": allowed,
        "decision": decision,
        "fail_mode": fail_mode,
        "scope_note": "自定义预算本机拦截（仅覆盖普通会话）",
        "highest_ratio": round(highest_ratio, 4),
        "suggested_sync_interval_seconds": suggested_sync_interval_seconds,
        "issued_at": issued_at_iso,
        "expires_at": expires_at_iso,
        "ttl_seconds": ttl_seconds,
        "user_message": user_message,
        "matched_rule": matched_rule,
        "evaluations": evaluations,
    }


def _describe_rule_target(
    rule: sqlite3.Row,
    *,
    devices_map: dict[str, sqlite3.Row],
    users_map: dict[int, sqlite3.Row],
    accounts_map: dict[int, sqlite3.Row],
    pools_map: dict[int, sqlite3.Row],
) -> str:
    scope = str(rule["scope_type"])
    if scope == "device":
        did = str(rule["device_id"] or "")
        d = devices_map.get(did)
        if d is not None:
            return str(d["custom_label"] or d["label"] or d["hostname"] or did[:8])
        return did[:12] or "未知设备"
    if scope == "user":
        uid = int(rule["user_id"]) if rule["user_id"] is not None else 0
        u = users_map.get(uid)
        return str(u["name"]) if u is not None else f"成员 #{uid}"
    if scope == "account":
        aid = int(rule["account_id"]) if rule["account_id"] is not None else 0
        a = accounts_map.get(aid)
        if a is not None:
            return str(a["label"] or a["account_name"] or a["email"])
        return f"账号 #{aid}"
    if scope == "pool":
        pid = int(rule["pool_id"]) if rule["pool_id"] is not None else 0
        p = pools_map.get(pid)
        return str(p["name"]) if p is not None else f"订阅池 #{pid}"
    if scope == "user_pool":
        uid = int(rule["user_id"]) if rule["user_id"] is not None else 0
        pid = int(rule["pool_id"]) if rule["pool_id"] is not None else 0
        u = users_map.get(uid)
        p = pools_map.get(pid)
        u_name = str(u["name"]) if u is not None else f"成员 #{uid}"
        p_name = str(p["name"]) if p is not None else f"订阅池 #{pid}"
        return f"{u_name} @ {p_name}"
    return "未知目标"


def list_quota_rules_with_usage(
    conn: sqlite3.Connection,
    *,
    tz: ZoneInfo,
    now: datetime | None = None,
) -> list[dict[str, Any]]:
    current = (now or datetime.now(tz)).astimezone(tz)
    rules = conn.execute("SELECT * FROM quota_rules ORDER BY id DESC").fetchall()
    devices_map = {
        str(r["device_id"]): r
        for r in conn.execute("SELECT device_id, custom_label, label, hostname FROM devices").fetchall()
    }
    users_map = {int(r["id"]): r for r in conn.execute("SELECT id, name FROM users").fetchall()}
    accounts_map = {
        int(r["id"]): r
        for r in conn.execute("SELECT id, label, account_name, email FROM accounts").fetchall()
    }
    pools_map = {
        int(r["id"]): r
        for r in conn.execute("SELECT id, name FROM subscription_pools").fetchall()
    }

    items: list[dict[str, Any]] = []
    for r in rules:
        ev = _evaluate_rule_row(conn, r, current=current)
        items.append(
            {
                **ev,
                "enabled": bool(r["enabled"]),
                "note": r["note"],
                "scope_label": SCOPE_LABELS.get(ev["scope_type"], ev["scope_type"]),
                "target_label": _describe_rule_target(
                    r,
                    devices_map=devices_map,
                    users_map=users_map,
                    accounts_map=accounts_map,
                    pools_map=pools_map,
                ),
                "created_at": str(r["created_at"]),
                "updated_at": str(r["updated_at"]),
            }
        )
    return items


def get_user_guard_summary(
    conn: sqlite3.Connection,
    *,
    user_id: int,
    tz: ZoneInfo,
    now: datetime | None = None,
) -> dict[str, Any]:
    current = (now or datetime.now(tz)).astimezone(tz)
    settings_row = get_app_settings(conn)
    guard_enabled = bool(settings_row["guard_enabled"])

    u_devices = conn.execute(
        "SELECT device_id, observed_account_id, manual_account_id FROM devices WHERE user_id = ?",
        (user_id,),
    ).fetchall()
    dev_ids = {str(d["device_id"]) for d in u_devices}
    acc_ids: set[int] = set()
    for d in u_devices:
        aid = d["manual_account_id"] if d["manual_account_id"] is not None else d["observed_account_id"]
        if aid is not None and int(aid) > 0:
            acc_ids.add(int(aid))

    pool_ids: set[int] = set()
    if acc_ids:
        ph = ",".join("?" for _ in acc_ids)
        for row in conn.execute(f"SELECT pool_id FROM accounts WHERE id IN ({ph}) AND pool_id IS NOT NULL", list(acc_ids)):
            pool_ids.add(int(row["pool_id"]))

    enabled_rules = conn.execute("SELECT * FROM quota_rules WHERE enabled = 1 ORDER BY id ASC").fetchall()
    matched_rules: list[sqlite3.Row] = []
    for r in enabled_rules:
        scope = str(r["scope_type"])
        if scope == "user" and r["user_id"] == user_id:
            matched_rules.append(r)
        elif scope == "user_pool" and r["user_id"] == user_id:
            matched_rules.append(r)
        elif scope == "device" and r["device_id"] in dev_ids:
            matched_rules.append(r)
        elif scope == "account" and r["account_id"] is not None and int(r["account_id"]) in acc_ids:
            matched_rules.append(r)
        elif scope == "pool" and r["pool_id"] is not None and int(r["pool_id"]) in pool_ids:
            matched_rules.append(r)

    evals = [_evaluate_rule_row(conn, r, current=current) for r in matched_rules]
    highest_ratio = max((float(e["ratio"]) for e in evals), default=0.0)
    if not guard_enabled:
        overall_status = "disabled"
    elif any(e["action"] == "block" and e["used"] >= e["limit"] for e in evals):
        overall_status = "block"
    elif any(e["status"] in ("warning", "exceeded") for e in evals):
        overall_status = "warn"
    else:
        overall_status = "allow"

    return {
        "guard_enabled": guard_enabled,
        "status": overall_status,
        "highest_ratio": round(highest_ratio, 4),
        "scope_note": "自定义预算本机拦截（仅覆盖普通会话）",
        "rules": [
            {
                "id": e["id"],
                "name": e["name"],
                "scope_type": e["scope_type"],
                "scope_label": SCOPE_LABELS.get(str(e["scope_type"]), str(e["scope_type"])),
                "window_kind": e["window_kind"],
                "window_label": e["window_label"],
                "metric": e["metric"],
                "action": e["action"],
                "used": e["used"],
                "limit": e["limit"],
                "ratio": e["ratio"],
                "status": e["status"],
                "reset_at": e["reset_at"],
            }
            for e in evals
        ],
    }
