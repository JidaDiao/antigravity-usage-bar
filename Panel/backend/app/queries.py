from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta
import json
import sqlite3
from typing import Any
from zoneinfo import ZoneInfo

from app.db import get_app_settings
from app.pricing import classify_quota_family, estimate_api_cost_usd, quota_bucket_family
from app.quota_policy import get_user_guard_summary
from app.security import mask_email
from app.tiers import check_tier_mismatch, infer_account_plan_type


VALID_RANGES = ("cycle", "5h", "24h", "today", "week", "7d", "30d", "month", "all", "custom")
VALID_SOURCES = ("all", "App", "CLI")
MAX_CUSTOM_RANGE_DAYS = 366
MAX_SERIES_BUCKETS = 400
_CYCLE_MODEL_FAMILIES = ("gemini", "claude_gpt", "other")

_DEVICE_DISPLAY_COLS = (
    "device_id, user_id, observed_account_id, manual_account_id, custom_label, "
    "label, hostname, platform, os_version, arch, client_kind, client_version, "
    "member_display_name, account_email, account_name, account_source, "
    "account_observed_at, last_sent_at, last_received_at, last_trigger, "
    "file_count, read_failures"
)

_ACCOUNT_BASE_COLS = (
    "id, email, account_name, label, role, pool_id, default_user_id, "
    "detected_tier_id, detected_tier_name, quota_observed_at, quota_observed_device_id, "
    "first_seen_at, last_seen_at"
)
_ACCOUNT_QUOTA_COLS = f"{_ACCOUNT_BASE_COLS}, last_quota_json"


def _cache_share(input_tokens: int, cache_read_tokens: int) -> float | None:
    denom = input_tokens + cache_read_tokens
    if denom <= 0:
        return None
    return cache_read_tokens / denom


def _weighted_usage(input_tokens: int, output_tokens: int, cache_read_tokens: int) -> float:
    # Reflects typical LLM billing ratios: input=1x, output=4x, cache_read=0.1x.
    return float(input_tokens) + 4.0 * float(output_tokens) + 0.1 * float(cache_read_tokens)


def _distribute_cost(total_cost: float, weights: dict[Any, float], *, precision: int = 2) -> dict[Any, float]:
    """Largest-remainder distribution for rounded cents or fractional shares."""
    positive_sum = sum(w for w in weights.values() if w > 0)
    if total_cost <= 0 or positive_sum <= 0:
        return {key: 0.0 for key in weights}

    scale = 10 ** precision
    total_cents = round(total_cost * scale)
    raw_cents = {
        key: (total_cents * (w / positive_sum) if w > 0 else 0.0)
        for key, w in weights.items()
    }
    floored = {key: int(val) for key, val in raw_cents.items()}
    remainder = total_cents - sum(floored.values())

    order = sorted(
        (k for k, w in weights.items() if w > 0),
        key=lambda k: (raw_cents[k] - floored[k], weights[k], str(k)),
        reverse=True,
    )
    for idx in range(min(remainder, len(order))):
        floored[order[idx]] += 1

    return {key: round(cents / scale, precision) for key, cents in floored.items()}


def _quota_status(used: int, limit: int | None) -> dict[str, Any] | None:
    if limit is None or limit <= 0:
        return None
    ratio = used / limit
    if ratio >= 1.0:
        level = "exceeded"
    elif ratio >= 0.8:
        level = "warning"
    else:
        level = "ok"
    return {
        "used": used,
        "limit": limit,
        "ratio": round(ratio, 4),
        "level": level,
    }


def _parse_iso(ts: str | None, tz: ZoneInfo) -> datetime | None:
    if not isinstance(ts, str) or not ts:
        return None
    try:
        dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
        return dt.replace(tzinfo=tz) if dt.tzinfo is None else dt.astimezone(tz)
    except (ValueError, OverflowError):
        return None


def _week_start(d: date) -> date:
    return d - timedelta(days=d.weekday())


def _calendar_cycle_start(current: datetime, tz: ZoneInfo) -> datetime:
    """Return the Shanghai calendar-week fallback used when quota telemetry is unavailable."""
    local = current.astimezone(tz)
    monday = _week_start(local.date())
    return datetime(monday.year, monday.month, monday.day, tzinfo=tz)


def _rolling_hour_slot_keys(current: datetime, hours: int) -> list[datetime]:
    current_hour = current.replace(minute=0, second=0, microsecond=0)
    return [current_hour - timedelta(hours=offset) for offset in range(hours - 1, -1, -1)]


def _five_hour_slot_keys(current: datetime) -> list[datetime]:
    return _rolling_hour_slot_keys(current, 5)


def _device_display_name(device: sqlite3.Row) -> str:
    return str(device["custom_label"] or device["label"] or device["hostname"] or device["device_id"][:8])


def _effective_account_id(device: sqlite3.Row) -> int | None:
    if device["manual_account_id"] is not None:
        return int(device["manual_account_id"])
    if device["observed_account_id"] is not None:
        return int(device["observed_account_id"])
    return None


def _account_display_name(acc: sqlite3.Row, *, is_admin: bool) -> str:
    if acc["label"]:
        return str(acc["label"])
    if acc["account_name"]:
        return str(acc["account_name"])
    raw_email = str(acc["email"])
    return raw_email if is_admin else (mask_email(raw_email) or "***")


def _parse_account_live_quota(
    acc: sqlite3.Row,
    *,
    current: datetime,
    tz: ZoneInfo,
    is_admin: bool,
) -> dict[str, Any] | None:
    raw_json = acc["last_quota_json"]
    if not raw_json:
        return None
    try:
        parsed = json.loads(raw_json)
    except (ValueError, TypeError):
        return None
    if not isinstance(parsed, dict):
        return None
    raw_buckets = parsed.get("buckets")
    if not isinstance(raw_buckets, list) or not raw_buckets:
        return None

    observed_at = str(acc["quota_observed_at"] or parsed.get("observed_at") or "")
    observed_dt = _parse_iso(observed_at, tz)
    age_seconds = max(0, int((current - observed_dt).total_seconds())) if observed_dt else None

    window_rank = {"5h": 0, "weekly": 1, "daily": 2, "model": 3, "unknown": 4}
    buckets: list[dict[str, Any]] = []
    for item in raw_buckets:
        if not isinstance(item, dict):
            continue
        frac = item.get("remaining_fraction")
        if not isinstance(frac, (int, float)) or isinstance(frac, bool) or not 0 <= frac <= 1:
            continue
        reset_time = item.get("reset_time") if isinstance(item.get("reset_time"), str) else None
        reset_dt = _parse_iso(reset_time, tz)
        is_expired = reset_dt is not None and reset_dt <= current
        reset_in_seconds = (
            max(0, int((reset_dt - current).total_seconds()))
            if reset_dt is not None and not is_expired
            else (0 if is_expired else None)
        )
        window = str(item.get("window") or "unknown")
        buckets.append(
            {
                "bucket_id": str(item.get("bucket_id") or ""),
                "label": str(item.get("label") or "Models"),
                "window": window,
                "remaining_fraction": round(min(max(float(frac), 0.0), 1.0), 4),
                "reset_time": reset_time,
                "is_expired": is_expired,
                "reset_in_seconds": reset_in_seconds,
            }
        )
    if not buckets:
        return None

    buckets.sort(key=lambda b: (window_rank.get(b["window"], 9), b["label"], b["bucket_id"]))
    active_fracs = [b["remaining_fraction"] for b in buckets if not b["is_expired"]]
    min_remaining = round(min(active_fracs), 4) if active_fracs else None
    raw_email = str(acc["email"])
    source_name = str(parsed.get("source") or "live")
    has_weekly = any(b["window"] == "weekly" for b in buckets)
    return {
        "observed_at": observed_at or None,
        "age_seconds": age_seconds,
        "source": source_name,
        "has_weekly_bucket": has_weekly,
        "observed_from_account_id": int(acc["id"]) if is_admin else None,
        "observed_from_email": raw_email if is_admin else None,
        "observed_from_device_id": acc["quota_observed_device_id"] if is_admin else None,
        "buckets": buckets,
        "min_remaining_fraction": min_remaining,
        "mismatch_warning": False,
    }


def _select_pool_live_quota(
    pool_accounts: list[sqlite3.Row],
    *,
    current: datetime,
    tz: ZoneInfo,
    is_admin: bool,
) -> dict[str, Any] | None:
    parsed_list: list[tuple[datetime, int, dict[str, Any]]] = []
    for acc in pool_accounts:
        snap = _parse_account_live_quota(acc, current=current, tz=tz, is_admin=is_admin)
        if snap is None:
            continue
        obs_dt = _parse_iso(snap["observed_at"], tz) or datetime.min.replace(tzinfo=tz)
        parsed_list.append((obs_dt, int(acc["id"]), snap))

    if not parsed_list:
        return None

    # Prefer canonical RetrieveUserQuotaSummary (or weekly buckets) over legacy fallback snapshots
    # ONLY when canonical snapshots still have an active bucket or were observed within the last 24h.
    canonical_list = [
        item
        for item in parsed_list
        if item[2].get("source") == "quota_summary" or item[2].get("has_weekly_bucket")
    ]
    has_fresh_canonical = any(
        any(not b["is_expired"] for b in item[2]["buckets"])
        or (current - item[0]) <= timedelta(hours=24)
        for item in canonical_list
    )
    effective_list = canonical_list if has_fresh_canonical else parsed_list

    effective_list.sort(key=lambda item: item[0], reverse=True)
    _, _, latest_snap = effective_list[0]

    # Merge buckets across accounts by (label, window):
    # - Prefer non-expired buckets over expired ones even if the expired observation is slightly newer.
    # - Only flag mismatch_warning across DIFFERENT accounts (acc_id != ref_acc_id).
    merged_by_key: dict[tuple[str, str], tuple[datetime, int, dict[str, Any]]] = {}
    mismatch = False
    for obs_dt, acc_id, snap in effective_list:
        for b in snap["buckets"]:
            key = (str(b["label"]), str(b["window"]))
            if key not in merged_by_key:
                merged_by_key[key] = (obs_dt, acc_id, dict(b))
            else:
                ref_dt, ref_acc_id, ref_bucket = merged_by_key[key]
                if ref_bucket["is_expired"] and not b["is_expired"]:
                    merged_by_key[key] = (obs_dt, acc_id, dict(b))
                elif (
                    not ref_bucket["is_expired"]
                    and not b["is_expired"]
                    and acc_id != ref_acc_id
                    and abs((ref_dt - obs_dt).total_seconds()) <= 1800
                    and abs(ref_bucket["remaining_fraction"] - b["remaining_fraction"]) > 0.25
                ):
                    mismatch = True

    window_rank = {"5h": 0, "weekly": 1, "daily": 2, "model": 3, "unknown": 4}
    merged_buckets = [item[2] for item in merged_by_key.values()]
    merged_buckets.sort(key=lambda b: (window_rank.get(b["window"], 9), b["label"], b["bucket_id"]))

    active_fracs = [b["remaining_fraction"] for b in merged_buckets if not b["is_expired"]]
    min_remaining = round(min(active_fracs), 4) if active_fracs else None

    return {
        **latest_snap,
        "has_weekly_bucket": any(b["window"] == "weekly" for b in merged_buckets),
        "buckets": merged_buckets,
        "min_remaining_fraction": min_remaining,
        "mismatch_warning": mismatch,
    }


_WEEKLY_CANONICAL_LABEL_ORDER = {
    "Gemini Models": 0,
    "Claude and GPT models": 1,
}


def _prefer_weekly_bucket(candidate: dict[str, Any], current: dict[str, Any]) -> bool:
    """Keep the same weekly bucket when quota snapshots expose aliases or stale copies."""
    candidate_expired = bool(candidate.get("is_expired"))
    current_expired = bool(current.get("is_expired"))
    if candidate_expired != current_expired:
        return not candidate_expired

    candidate_canonical = str(candidate.get("label") or "") in _WEEKLY_CANONICAL_LABEL_ORDER
    current_canonical = str(current.get("label") or "") in _WEEKLY_CANONICAL_LABEL_ORDER
    if candidate_canonical != current_canonical:
        return candidate_canonical

    try:
        candidate_remaining = float(candidate.get("remaining_fraction"))
        current_remaining = float(current.get("remaining_fraction"))
    except (TypeError, ValueError):
        return False
    return candidate_remaining < current_remaining


def _normalize_weekly_buckets(
    raw_buckets: list[dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    """Deduplicate weekly quota aliases by model family."""
    by_family: dict[str, dict[str, Any]] = {}
    for bucket in raw_buckets:
        if bucket.get("window") != "weekly":
            continue
        family = quota_bucket_family(
            str(bucket.get("label") or ""),
            str(bucket.get("bucket_id") or ""),
        )
        current = by_family.get(family)
        if current is None or _prefer_weekly_bucket(bucket, current):
            by_family[family] = bucket

    return by_family


def _scope_key(pool_id: int | None, account_id: int) -> str:
    return f"pool:{pool_id}" if pool_id is not None else f"account:{account_id}"


_FAMILY_LABELS = {"gemini": "Gemini Models", "claude_gpt": "Claude and GPT models", "other": "All Models"}


def _resolve_scope_cycle_state(
    conn: sqlite3.Connection,
    *,
    scope: str,
    live_quota: dict[str, Any] | None,
    current: datetime,
    tz: ZoneInfo,
    open_rows: list[sqlite3.Row] | None = None,
    with_previous: bool = False,
) -> dict[str, dict[str, Any]]:
    """Resolve independent weekly clocks. Reading an expired clock must never mutate it."""
    if open_rows is None:
        open_rows = conn.execute(
            "SELECT * FROM quota_cycles WHERE scope_key=? AND status IN ('active','reset_idle','exhausted')",
            (scope,),
        ).fetchall()
    stored = {row["model_family"]: row for row in open_rows}
    by_family = _normalize_weekly_buckets((live_quota or {}).get("buckets", []))
    # A 5h-only push or a partial snapshot cannot erase a clock learned from another account.
    for family in stored:
        by_family.setdefault(family, {"label": _FAMILY_LABELS[family], "bucket_id": f"{family}:weekly"})
    windows = {}
    for family in _CYCLE_MODEL_FAMILIES:
        bucket = by_family.get(family)
        row = stored.get(family)
        start = _calendar_cycle_start(current, tz)
        reset = exhausted = previous = None
        state = "calendar_week"
        remaining = float(bucket.get("remaining_fraction", 1.0)) if bucket else 1.0
        if row:
            start = _parse_iso(row["cycle_start"], tz) or start
            reset = _parse_iso(row["cycle_reset_at"], tz)
            state = row["status"]
            remaining = row["last_remaining_fraction"]
            if reset and current >= reset:
                if with_previous:
                    previous = _cycle_statement(conn, row, end=reset, tz=tz)
                state, start, reset = "reset_idle", reset, None
            else:
                exhausted = _parse_iso(row["exhausted_at"], tz)
                if with_previous:
                    closed = conn.execute(
                        "SELECT * FROM quota_cycles WHERE scope_key=? AND model_family=? "
                        "AND status='closed' ORDER BY id DESC LIMIT 1", (scope, family),
                    ).fetchone()
                    if closed:
                        previous = _cycle_statement(conn, closed, end=current, tz=tz)
        elif bucket:
            # The only remaining weekly readings without a clock have no usable reset.
            # Keep the legacy calendar fallback, without extrapolating expired telemetry.
            if bucket.get("is_expired"):
                remaining = 1.0
        if state == "reset_idle":
            remaining = 1.0
        elif state == "exhausted":
            remaining = 0.0
        windows[family] = {
            "cycle_start": start,
            "cycle_end": min(current, exhausted) if exhausted else current,
            "cycle_reset_at": reset,
            "cycle_source": "calendar_week" if state == "calendar_week" else "live_quota",
            "cycle_state": state,
            "exhausted_at": exhausted,
            "previous_cycle": previous,
            "remaining_fraction": remaining,
            "has_weekly_quota": bucket is not None,
            "weekly_bucket": bucket,
            "model_family": family,
        }
    if set(by_family) == {"other"}:
        # Legacy All Models is a single clock and a single denominator.
        return dict.fromkeys(_CYCLE_MODEL_FAMILIES, windows["other"])
    return windows


def _resolve_cycle_windows(
    conn: sqlite3.Connection,
    *,
    current: datetime,
    tz: ZoneInfo,
) -> tuple[dict[tuple[str, str], dict[str, Any]], dict[int, str]]:
    accounts = conn.execute(f"SELECT {_ACCOUNT_QUOTA_COLS} FROM accounts ORDER BY id").fetchall()
    scopes = {0: "account:0"}
    members: dict[str, list[sqlite3.Row]] = defaultdict(list)
    members[scopes[0]] = []
    for account in accounts:
        scope = _scope_key(account["pool_id"], account["id"])
        scopes[account["id"]] = scope
        members[scope].append(account)
    hidden = {f"pool:{row['id']}" for row in conn.execute("SELECT id FROM subscription_pools WHERE is_hidden=1")}
    open_rows: dict[str, list[sqlite3.Row]] = defaultdict(list)
    for row in conn.execute("SELECT * FROM quota_cycles WHERE status IN ('active','reset_idle','exhausted')"):
        open_rows[row["scope_key"]].append(row)

    windows = {}
    for scope, group in members.items():
        live = _select_pool_live_quota(group, current=current, tz=tz, is_admin=False)
        states = _resolve_scope_cycle_state(
            conn, scope=scope, live_quota=live, current=current, tz=tz, open_rows=open_rows[scope],
        )
        for family, state in states.items():
            windows[scope, family] = {**state, "is_hidden_pool": scope in hidden}
    return windows, scopes


def _cycle_range_metadata(
    windows: dict[tuple[str, str], dict[str, Any]],
    *,
    current: datetime,
    tz: ZoneInfo,
    included_keys: set[tuple[str, str]] | None = None,
) -> dict[str, Any]:
    values = (
        [windows[key] for key in included_keys if key in windows]
        if included_keys is not None
        else list(windows.values())
    )
    if not values:
        values = [{"cycle_start": _calendar_cycle_start(current, tz), "cycle_source": "calendar_week"}]
    starts = sorted({item["cycle_start"] for item in values})
    resets = sorted({item["cycle_reset_at"] for item in values if item.get("cycle_reset_at") is not None})
    sources = {str(item["cycle_source"]) for item in values}
    return {
        "cycle_start": starts[0],
        "cycle_end": current.astimezone(tz),
        "cycle_reset_at": resets[0] if len(resets) == 1 else None,
        "cycle_source": next(iter(sources)) if len(sources) == 1 else (
            "live_quota" if "live_quota" in sources else "calendar_week"
        ),
        "has_multiple_cycles": len(starts) > 1,
    }


def _range_payload(range_key: str, range_spec: dict[str, Any]) -> dict[str, Any]:
    def format_dt(value: datetime | None) -> str | None:
        return value.isoformat(timespec="seconds") if value is not None else None

    return {
        "key": range_key,
        "from": range_spec["from_label"],
        "to": range_spec["to_label"],
        "chart_unit": range_spec["chart_unit"],
        "cycle_start": format_dt(range_spec.get("cycle_start")),
        "cycle_reset_at": format_dt(range_spec.get("cycle_reset_at")),
        "cycle_source": range_spec.get("cycle_source"),
        "has_multiple_cycles": bool(range_spec.get("has_multiple_cycles", False)),
    }


def _read_cycle_rows(
    conn: sqlite3.Connection,
    *,
    windows: dict[tuple[str, str], dict[str, Any]],
    scopes: dict[int, str],
    devices: list[str],
    include_prompts: bool = False,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Select each account/device/source/model/day once for all views, including charts.

    Prefer hours on both cutoffs. On complete days a partial hourly upload from an
    older client must not displace a larger daily total. Prompt buckets are model-less
    and are counted once over the union of relevant non-idle intervals.
    """
    if not devices or not scopes:
        return [], []
    relevant = set(scopes.values())
    intervals = {}
    for key, window in windows.items():
        if key[0] not in relevant or window["cycle_state"] == "reset_idle":
            continue
        start, end = window["cycle_start"], window["cycle_end"]
        if start <= end:
            intervals[key] = (
                start.replace(minute=0, second=0, microsecond=0).isoformat(timespec="seconds"),
                end.replace(minute=0, second=0, microsecond=0).isoformat(timespec="seconds"),
                window["cycle_state"] == "exhausted" or window.get("closing", False),
            )
    if not intervals:
        return [], []
    first = min(bounds[0][:10] for bounds in intervals.values())
    last = max(bounds[1][:10] for bounds in intervals.values())
    dev_ph = ",".join("?" for _ in devices)
    acc_ph = ",".join("?" for _ in scopes)
    params = [first, last, *devices, *scopes]
    used_keys = set()
    prompt_windows: dict[str, set[tuple[str, str, bool]]] = defaultdict(set)

    def read_table(*, prompts: bool) -> list[dict[str, Any]]:
        table = "account_prompts" if prompts else "account_usage"
        columns = "user_prompts AS prompts" if prompts else (
            "model_key, model, display_name, input_tokens AS inp, output_tokens AS outp, "
            "cache_read_tokens AS cache, total_tokens AS tot, responses AS resp, tool_calls AS tools"
        )
        metric = "prompts" if prompts else "tot"
        daily = {}
        hourly = defaultdict(list)
        for suffix, day, time in (("daily", "date", "date"), ("hourly", "date_key", "bucket_start")):
            rows = conn.execute(
                f"SELECT device_id, account_id, source, {time} AS time_key, {columns} "
                f"FROM {table}_{suffix} WHERE {day} BETWEEN ? AND ? "
                f"AND device_id IN ({dev_ph}) AND account_id IN ({acc_ph})", params,
            )
            for row in rows:
                key = (row["device_id"], row["account_id"], row["source"],
                       None if prompts else row["model_key"], row["time_key"][:10])
                if suffix == "hourly":
                    hourly[key].append(row)
                else:
                    daily[key] = row

        result = []
        for key in sorted(daily.keys() | hourly.keys()):
            _, aid, _, _, day = key
            scope = scopes[aid]
            hours = hourly.get(key, [])
            total = daily.get(key)
            if prompts:
                bounds = prompt_windows[scope]
            else:
                sample = total or hours[0]
                family = classify_quota_family(sample["model"], sample["display_name"])
                if (scope, family) not in intervals:
                    continue
                bounds = [intervals[scope, family]]
            spans = [(lo, hi, capped) for lo, hi, capped in bounds if lo[:10] <= day <= hi[:10]]
            if not spans:
                continue
            eligible = [r for r in hours if any(lo <= r["time_key"] <= hi for lo, hi, _ in spans)]
            boundary = any(lo[:10] == day or (capped and hi[:10] == day) for lo, hi, capped in spans)
            if hours and (
                boundary or len(eligible) != len(hours) or total is None
                or sum(r[metric] for r in hours) >= total[metric]
            ):
                chosen = eligible
            else:
                chosen = [total] if total else []
            if not prompts and chosen:
                used_keys.add((scope, family))
            result.extend(dict(row) for row in chosen)
        return result

    usage = read_table(prompts=False)
    if not include_prompts:
        return usage, []
    weekly_scopes = {scope for (scope, _), window in windows.items() if window.get("has_weekly_quota")}
    for key, bounds in intervals.items():
        if key in used_keys or windows[key].get("has_weekly_quota") or key[0] not in weekly_scopes:
            prompt_windows[key[0]].add(bounds)
    return usage, read_table(prompts=True) if prompt_windows else []


def _cycle_statement(
    conn: sqlite3.Connection, row: sqlite3.Row, *, end: datetime, tz: ZoneInfo,
) -> dict[str, Any]:
    """Read a frozen statement or calculate the same statement for expiry and write-time closure."""
    start = _parse_iso(row["cycle_start"], tz)
    reset = _parse_iso(row["cycle_reset_at"], tz)
    end = _parse_iso(row["closed_at"], tz) or end
    if reset:
        end = min(end, reset)
    exhausted = _parse_iso(row["exhausted_at"], tz)
    tokens, cost = row["final_tokens"], row["final_api_cost_usd"]
    if row["status"] != "closed":
        scope, family = row["scope_key"], row["model_family"]
        accounts = [row["account_id"]] if row["pool_id"] is None else [
            a["id"] for a in conn.execute("SELECT id FROM accounts WHERE pool_id=?", (row["pool_id"],))
        ]
        devices = [
            d["device_id"] for d in conn.execute(
                "SELECT device_id FROM devices LEFT JOIN users ON users.id=devices.user_id "
                "WHERE devices.user_id IS NULL OR users.is_hidden=0"
            )
        ]
        all_models = family == "other" and not conn.execute(
            "SELECT 1 FROM quota_cycles WHERE scope_key=? AND status!='closed' AND model_family!='other'",
            (scope,),
        ).fetchone()
        # A reset at an exact hour belongs to the next period, unlike the observed exhaustion hour.
        cutoff = min(end, exhausted) if exhausted else end
        if cutoff == reset:
            cutoff -= timedelta(microseconds=1)
        window = {"cycle_start": start, "cycle_end": cutoff, "cycle_state": row["status"], "closing": True}
        usage, _ = _read_cycle_rows(
            conn, devices=devices, scopes={aid: scope for aid in accounts},
            windows={(scope, f): window for f in (_CYCLE_MODEL_FAMILIES if all_models else (family,))},
        )
        tokens = sum(r["tot"] for r in usage)
        cost = round(sum(_row_api_cost(r) for r in usage), 2)
    return {
        "cycle_start": row["cycle_start"], "cycle_end": end.isoformat(timespec="seconds"),
        "cycle_tokens": tokens, "cycle_api_cost_usd": cost,
        "used_fraction": 1.0 if exhausted else round(1 - row["last_remaining_fraction"], 4),
        "exhausted_at": row["exhausted_at"],
    }


def _row_api_cost(row: dict[str, Any]) -> float:
    return estimate_api_cost_usd(
        row["model"], row["display_name"],
        input_tokens=row["inp"], output_tokens=row["outp"], cache_read_tokens=row["cache"],
    )


def _fetch_cycle_ledger_rows(
    conn: sqlite3.Connection,
    *,
    range_spec: dict[str, Any],
    allowed_devices: list[str],
    source_filter: str,
    filter_account_ids: list[int] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """The range probe, totals and chart share the same time-stamped records."""
    accounts = range_spec["account_scope_by_id"]
    if filter_account_ids is not None:
        accounts = {aid: accounts[aid] for aid in filter_account_ids if aid in accounts}
    key = (tuple(allowed_devices), tuple(accounts))
    cache = range_spec.setdefault("cycle_rows", {})
    if key not in cache:
        cache[key] = _read_cycle_rows(
            conn, windows=range_spec["cycle_windows"], scopes=accounts,
            devices=allowed_devices, include_prompts=True,
        )
    usage, prompts = cache[key]
    if source_filter == "all":
        return usage, prompts
    return ([r for r in usage if r["source"] == source_filter],
            [r for r in prompts if r["source"] == source_filter])


def _build_pool_weekly_breakdown(
    conn: sqlite3.Connection,
    *,
    pool_row: sqlite3.Row,
    pool_account_ids: list[int],
    live_quota: dict[str, Any] | None,
    allowed_devices: list[str],
    device_to_user_id: dict[str, int | None],
    user_by_id: dict[int, sqlite3.Row],
    participant_user_ids: set[int],
    viewer_user_id: int | None,
    source_filter: str = "all",
    current: datetime,
    tz: ZoneInfo,
) -> dict[str, Any]:
    """
    Combine scraped Weekly quota limits with per-user, per-family logged consumption over each
    weekly quota cycle to produce:
      - Used-vs-remaining weekly bars segmented by user share of used quota
      - Full-week (100%) extrapolated Token capacity and equivalent public API USD cost
      - Separated 5h buckets for optional expandable inspection
    Always queries source_filter="all" because scraped account weekly quotas reflect App + CLI combined.
    """
    _ = source_filter  # Weekly quota denominator is account-wide (App + CLI); always use all sources.
    monthly_cost = float(pool_row["monthly_cost"]) if pool_row["monthly_cost"] is not None else None
    cost_currency = str(pool_row["cost_currency"] or "USD")
    cost_split_mode = str(pool_row["cost_split_mode"] or "total_tokens")
    weekly_sub_cost = (
        round(monthly_cost * (7.0 / 30.0), 2)
        if (monthly_cost is not None and monthly_cost > 0)
        else None
    )

    raw_buckets = list(live_quota["buckets"]) if live_quota else []

    raw_5h = sorted(
        [b for b in raw_buckets if b.get("window") == "5h"],
        key=lambda b: (
            _WEEKLY_CANONICAL_LABEL_ORDER.get(str(b.get("label") or ""), 9),
            str(b.get("label") or ""),
            str(b.get("bucket_id") or ""),
        ),
    )

    five_hour_items = [
        {
            "bucket_id": str(b["bucket_id"]),
            "label": str(b["label"]),
            "family": quota_bucket_family(str(b.get("label") or ""), str(b.get("bucket_id") or "")),
            "window": "5h",
            "remaining_fraction": float(b["remaining_fraction"]),
            "used_fraction": 0.0
            if bool(b.get("is_expired"))
            else round(max(0.0, min(1.0, 1.0 - float(b["remaining_fraction"]))), 4),
            "reset_time": b.get("reset_time"),
            "is_expired": bool(b.get("is_expired")),
            "reset_in_seconds": b.get("reset_in_seconds"),
        }
        for b in raw_5h
    ]

    scope = f"pool:{pool_row['id']}"
    states = _resolve_scope_cycle_state(
        conn, scope=scope, live_quota=live_quota, current=current, tz=tz, with_previous=True,
    )
    usage, _ = _read_cycle_rows(
        conn, windows={(scope, f): state for f, state in states.items()},
        scopes={aid: scope for aid in pool_account_ids}, devices=allowed_devices,
    )
    summary_user_agg: dict[int | None, _AggTotals] = defaultdict(_AggTotals)
    summary_user_api_usd: dict[int | None, float] = defaultdict(float)
    family_tokens_by_user = defaultdict(lambda: defaultdict(int))
    family_cost_by_user = defaultdict(lambda: defaultdict(float))
    for r in usage:
        if r["tot"] <= 0:
            continue
        uid = device_to_user_id.get(r["device_id"])
        family = states[classify_quota_family(r["model"], r["display_name"])]["model_family"]
        family_tokens_by_user[family][uid] += r["tot"]
        family_cost_by_user[family][uid] += _row_api_cost(r)
        summary_user_agg[uid].add_usage(r["inp"], r["outp"], r["cache"], r["tot"], r["resp"], r["tools"])

    unique_states = {state["model_family"]: state for state in states.values()}
    weekly_bucket_items: list[dict[str, Any]] = []
    summary_cycle_starts: list[datetime] = []
    user_family_stats: dict[int | None, dict[str, dict[str, Any]]] = defaultdict(dict)
    for family, window in unique_states.items():
        bucket = window["weekly_bucket"]
        per_user_tokens = family_tokens_by_user[family]
        family_tokens = sum(per_user_tokens.values())
        per_user_cost = family_cost_by_user[family]
        family_api_usd = sum(per_user_cost.values(), 0.0)
        # Allocate rounded cents within a family so segment, participant and pool totals reconcile.
        costs = _distribute_cost(round(family_api_usd, 2), per_user_cost)
        for uid, cost in costs.items():
            summary_user_api_usd[uid] += cost
        if bucket or family_tokens:
            summary_cycle_starts.append(window["cycle_start"])
        if not bucket:
            continue

        state = window["cycle_state"]
        exhausted = state == "exhausted"
        bucket_expired = state == "calendar_week" and bool(bucket.get("is_expired"))
        remaining = round(window["remaining_fraction"], 4)
        used = round(1.0 - remaining, 4)
        reset = window["cycle_reset_at"]
        shares = _distribute_cost(1.0, per_user_tokens, precision=6)
        quota_shares = _distribute_cost(used, per_user_tokens, precision=6)
        segments = []
        for uid, tokens in per_user_tokens.items():
            user = user_by_id.get(uid)
            stats = {
                "tokens": tokens, "api_cost_usd": costs[uid],
                "share_of_used": shares[uid], "share_of_quota": quota_shares[uid],
            }
            user_family_stats[uid][family] = stats
            segments.append({
                "user_id": uid,
                "user_name": str(user["name"]) if user else "待分配设备",
                "user_color": str(user["color"]) if user else "amber",
                "is_self": viewer_user_id is not None and uid == viewer_user_id,
                **stats,
            })
        segments.sort(key=lambda s: (-s["tokens"], not s["is_self"], s["user_name"]))

        est_tokens = est_cost = None
        low_confidence = False
        if exhausted:
            est_tokens, est_cost = family_tokens, round(family_api_usd, 2)
        elif used > 0 and family_tokens > 0 and not bucket_expired:
            est_tokens = round(family_tokens / used)
            est_cost = round(family_api_usd / used, 2)
            low_confidence = used < 0.05
        weekly_bucket_items.append({
            "bucket_id": bucket["bucket_id"],
            "label": bucket["label"],
            "family": family,
            "remaining_fraction": remaining,
            "used_fraction": used,
            "reset_time": reset.isoformat(timespec="seconds") if reset else None,
            "is_expired": bucket_expired,
            "reset_in_seconds": max(0, int((reset - current).total_seconds())) if reset else None,
            "cycle_start": window["cycle_start"].isoformat(timespec="seconds"),
            "cycle_reset_at": reset.isoformat(timespec="seconds") if reset else None,
            "cycle_source": window["cycle_source"],
            "cycle_state": state,
            "is_exhausted": exhausted,
            "exhausted_at": window["exhausted_at"].isoformat(timespec="seconds") if exhausted else None,
            "previous_cycle": window["previous_cycle"],
            "cycle_tokens": family_tokens,
            "cycle_api_cost_usd": round(family_api_usd, 2),
            "estimated_full_week_tokens": est_tokens,
            "estimated_full_week_api_cost_usd": est_cost,
            "low_confidence": low_confidence,
            "unattributed_used_fraction": used if not family_tokens else 0.0,
            "segments": segments,
        })

    summary_total_tokens = sum(agg.total_tokens for agg in summary_user_agg.values())
    summary_total_api_usd = sum(summary_user_api_usd.values(), 0.0)
    has_weekly_quota = bool(weekly_bucket_items)
    estimated_buckets = [b for b in weekly_bucket_items if b["estimated_full_week_tokens"] is not None]
    summary_cycle_start = min(summary_cycle_starts, default=_calendar_cycle_start(current, tz))
    cycle_reset_values = {
        _parse_iso(item.get("cycle_reset_at"), tz)
        for item in weekly_bucket_items
        if item.get("cycle_reset_at") is not None
    }
    cycle_sources = {
        str(item.get("cycle_source"))
        for item in weekly_bucket_items
    }
    cycle_reset_at = next(iter(cycle_reset_values)) if len(cycle_reset_values) == 1 else None
    cycle_source = next(iter(cycle_sources)) if len(cycle_sources) == 1 else (
        "live_quota" if "live_quota" in cycle_sources else "calendar_week"
    )

    est_total_tokens: int | None = None
    est_total_api_usd: float | None = None
    is_partial_estimate = False
    summary_low_confidence = False

    if estimated_buckets:
        est_total_tokens = sum(int(b["estimated_full_week_tokens"]) for b in estimated_buckets)
        est_total_api_usd = round(
            sum(float(b["estimated_full_week_api_cost_usd"] or 0.0) for b in estimated_buckets),
            2,
        )
        is_partial_estimate = len(estimated_buckets) < len(weekly_bucket_items)
        summary_low_confidence = any(bool(b["low_confidence"]) for b in estimated_buckets)

    single = weekly_bucket_items[0] if len(weekly_bucket_items) == 1 else None
    overall_used_frac = single["used_fraction"] if single else None
    overall_rem_frac = single["remaining_fraction"] if single else None

    eff_cost_per_m: float | None = None
    if (
        not is_partial_estimate
        and weekly_sub_cost is not None
        and est_total_tokens is not None
        and est_total_tokens > 0
    ):
        eff_cost_per_m = round(weekly_sub_cost / (est_total_tokens / 1_000_000.0), 2)

    # Weekly AA cost distribution across participants based on weekly cycle usage.
    weekly_weights = {
        uid: agg.weight(cost_split_mode)
        for uid, agg in summary_user_agg.items()
        if agg.total_tokens > 0
    }
    weekly_aa_map = (
        _distribute_cost(weekly_sub_cost, weekly_weights)
        if (weekly_sub_cost is not None and weekly_sub_cost > 0 and summary_total_tokens > 0)
        else {}
    )

    all_p_uids: list[int | None] = sorted(
        participant_user_ids | {uid for uid in summary_user_agg if uid is not None and summary_user_agg[uid].total_tokens > 0}
    )
    if None in summary_user_agg:
        all_p_uids.append(None)

    shares = _distribute_cost(1.0, {uid: agg.total_tokens for uid, agg in summary_user_agg.items()}, precision=6)
    participant_rows: list[dict[str, Any]] = []
    for uid in all_p_uids:
        agg = summary_user_agg.get(uid, _AggTotals())
        urow = user_by_id.get(uid) if uid is not None else None
        share_of_used = shares.get(uid, 0.0)
        for item in weekly_bucket_items:
            user_family_stats[uid].setdefault(item["family"], {
                "tokens": 0, "api_cost_usd": 0.0, "share_of_used": 0.0, "share_of_quota": 0.0,
            })
        share_of_weekly_quota = user_family_stats[uid][single["family"]]["share_of_quota"] if single else None
        participant_rows.append(
            {
                "user_id": uid,
                "user_name": str(urow["name"]) if urow is not None else "待分配设备",
                "user_color": str(urow["color"]) if urow is not None else "amber",
                "is_self": viewer_user_id is not None and uid == viewer_user_id,
                "cycle_tokens": agg.total_tokens,
                "cycle_api_cost_usd": round(summary_user_api_usd.get(uid, 0.0), 2),
                "share_of_used": share_of_used,
                "share_of_weekly_quota": share_of_weekly_quota,
                "estimated_weekly_aa_cost": weekly_aa_map.get(uid)
                if (weekly_sub_cost is not None and summary_total_tokens > 0)
                else None,
                "by_family": user_family_stats.get(uid, {}),
            }
        )
    participant_rows.sort(key=lambda x: (-x["cycle_tokens"], not x["is_self"], x["user_name"]))

    return {
        "has_weekly_quota": has_weekly_quota,
        "observed_at": live_quota["observed_at"] if live_quota else None,
        "observed_from_email": live_quota["observed_from_email"] if live_quota else None,
        "mismatch_warning": bool(live_quota["mismatch_warning"]) if live_quota else False,
        "cycle_start": summary_cycle_start.isoformat(timespec="seconds"),
        "cycle_end": current.isoformat(timespec="seconds"),
        "cycle_reset_at": cycle_reset_at.isoformat(timespec="seconds") if cycle_reset_at is not None else None,
        "cycle_source": cycle_source,
        "has_multiple_cycles": len(set(summary_cycle_starts)) > 1,
        "cycle_total_tokens": summary_total_tokens,
        "cycle_api_cost_usd": round(summary_total_api_usd, 2),
        "overall_used_fraction": overall_used_frac,
        "overall_remaining_fraction": overall_rem_frac,
        "estimated_full_week_tokens": est_total_tokens,
        "estimated_full_week_api_cost_usd": est_total_api_usd,
        "is_partial_estimate": is_partial_estimate,
        "low_confidence": summary_low_confidence,
        "weekly_subscription_cost": weekly_sub_cost,
        "cost_currency": cost_currency,
        "effective_cost_per_million_tokens": eff_cost_per_m,
        "buckets": weekly_bucket_items,
        "five_hour_buckets": five_hour_items,
        "participants": participant_rows,
    }


def _extract_user_weekly_quota_fields(weekly_quota: dict[str, Any], user_id: int) -> dict[str, Any]:
    participant = next((p for p in weekly_quota["participants"] if p["user_id"] == user_id), {})
    by_family = participant.get("by_family", {})
    families = []
    for bucket in weekly_quota["buckets"]:
        stats = by_family.get(bucket["family"], {})
        families.append({
            "family": bucket["family"], "label": bucket["label"], "cycle_state": bucket["cycle_state"],
            "used_fraction": bucket["used_fraction"], "remaining_fraction": bucket["remaining_fraction"],
            "user_share_of_quota": stats.get("share_of_quota", 0.0),
            "user_share_of_used": stats.get("share_of_used", 0.0), "user_tokens": stats.get("tokens", 0),
        })
    return {
        "weekly_quota_share": families[0]["user_share_of_quota"] if len(families) == 1 else None,
        "pool_weekly_used_fraction": weekly_quota["overall_used_fraction"],
        "pool_weekly_remaining_fraction": weekly_quota["overall_remaining_fraction"],
        "weekly_by_family": families,
    }


@dataclass
class _AggTotals:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    total_tokens: int = 0
    responses: int = 0
    tool_calls: int = 0
    user_prompts: int = 0

    def add_usage(self, inp: int, out: int, cache: int, total: int, resp: int, tools: int) -> None:
        self.input_tokens += inp
        self.output_tokens += out
        self.cache_read_tokens += cache
        self.total_tokens += total
        self.responses += resp
        self.tool_calls += tools

    def add_other(self, other: "_AggTotals") -> None:
        self.input_tokens += other.input_tokens
        self.output_tokens += other.output_tokens
        self.cache_read_tokens += other.cache_read_tokens
        self.total_tokens += other.total_tokens
        self.responses += other.responses
        self.tool_calls += other.tool_calls
        self.user_prompts += other.user_prompts

    def weight(self, mode: str) -> float:
        if mode == "weighted_usage":
            return _weighted_usage(self.input_tokens, self.output_tokens, self.cache_read_tokens)
        return float(self.total_tokens)

    def to_dict(self) -> dict[str, Any]:
        return {
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "cache_read_tokens": self.cache_read_tokens,
            "total_tokens": self.total_tokens,
            "cache_share": _cache_share(self.input_tokens, self.cache_read_tokens),
            "responses": self.responses,
            "tool_calls": self.tool_calls,
            "user_prompts": self.user_prompts,
        }


def _resolve_range_spec(
    conn: sqlite3.Connection,
    *,
    range_key: str,
    from_date: str | None,
    to_date: str | None,
    current: datetime,
    tz: ZoneInfo,
    allowed_devices: list[str] | None = None,
    filter_account_ids: list[int] | None = None,
) -> dict[str, Any]:
    today = current.date()
    if range_key == "cycle":
        cycle_windows, account_scope_by_id = _resolve_cycle_windows(
            conn,
            current=current,
            tz=tz,
        )
        provisional_spec = {
            "mode": "cycle",
            "cycle_windows": cycle_windows,
            "account_scope_by_id": account_scope_by_id,
            "current": current.astimezone(tz),
        }
        probe_rows, _ = _fetch_cycle_ledger_rows(
            conn,
            range_spec=provisional_spec,
            allowed_devices=allowed_devices or [],
            source_filter="all",
            filter_account_ids=filter_account_ids,
        )
        used_keys: set[tuple[str, str]] = set()
        for row in probe_rows:
            if int(row.get("tot") or 0) <= 0:
                continue
            account_id = int(row["account_id"])
            scope = account_scope_by_id[account_id]
            family = classify_quota_family(row.get("model"), row.get("display_name"))
            used_keys.add((scope, family))

        relevant_scopes: set[str | None] | None = None
        if filter_account_ids is not None:
            relevant_scopes = {
                account_scope_by_id.get(int(account_id))
                for account_id in filter_account_ids
            }
        elif allowed_devices is not None:
            relevant_account_ids: set[int] = set()
            if allowed_devices:
                dev_ph = ",".join("?" for _ in allowed_devices)
                device_accounts = conn.execute(
                    f"""
                    SELECT observed_account_id, manual_account_id
                    FROM devices
                    WHERE device_id IN ({dev_ph})
                    """,
                    allowed_devices,
                ).fetchall()
                for device_row in device_accounts:
                    account_id = (
                        device_row["manual_account_id"]
                        if device_row["manual_account_id"] is not None
                        else device_row["observed_account_id"]
                    )
                    if account_id is not None:
                        relevant_account_ids.add(int(account_id))
            relevant_scopes = {
                account_scope_by_id.get(account_id)
                for account_id in relevant_account_ids
            }
        included_keys = {
            key for key, window in cycle_windows.items()
            if key in used_keys
            or (
                window.get("has_weekly_quota")
                and not window.get("is_hidden_pool", False)
                and (relevant_scopes is None or key[0] in relevant_scopes)
            )
        }
        metadata = _cycle_range_metadata(
            cycle_windows,
            current=current,
            tz=tz,
            included_keys=included_keys,
        )
        cycle_start: datetime = metadata["cycle_start"]
        span_hours = max(0.0, (current.astimezone(tz) - cycle_start.astimezone(tz)).total_seconds() / 3600.0)
        chart_unit = "hour" if span_hours <= 48.0 else "day"
        return {
            **provisional_spec,
            "start_date": cycle_start.date(),
            "end_date": today,
            "from_label": cycle_start.isoformat(timespec="seconds"),
            "to_label": current.astimezone(tz).isoformat(timespec="seconds"),
            "chart_unit": chart_unit,
            **metadata,
        }
    if range_key in ("5h", "24h"):
        hours = 5 if range_key == "5h" else 24
        slots = _rolling_hour_slot_keys(current, hours)
        return {
            "mode": range_key,
            "slots": slots,
            "slot_keys": [dt.isoformat(timespec="seconds") for dt in slots],
            "from_label": slots[0].strftime("%m-%d %H:00"),
            "to_label": slots[-1].strftime("%m-%d %H:59"),
            "chart_unit": "hour",
        }
    if range_key == "today":
        return {
            "mode": "daily",
            "start_date": today,
            "end_date": today,
            "from_label": today.isoformat(),
            "to_label": today.isoformat(),
            "chart_unit": "hour",
        }
    if range_key == "week":
        wk = _week_start(today)
        return {
            "mode": "daily",
            "start_date": wk,
            "end_date": today,
            "from_label": wk.isoformat(),
            "to_label": today.isoformat(),
            "chart_unit": "day",
        }
    if range_key == "7d":
        start = today - timedelta(days=6)
        return {
            "mode": "daily",
            "start_date": start,
            "end_date": today,
            "from_label": start.isoformat(),
            "to_label": today.isoformat(),
            "chart_unit": "day",
        }
    if range_key == "30d":
        start = today - timedelta(days=29)
        return {
            "mode": "daily",
            "start_date": start,
            "end_date": today,
            "from_label": start.isoformat(),
            "to_label": today.isoformat(),
            "chart_unit": "day",
        }
    if range_key == "month":
        start = today.replace(day=1)
        return {
            "mode": "daily",
            "start_date": start,
            "end_date": today,
            "from_label": start.isoformat(),
            "to_label": today.isoformat(),
            "chart_unit": "day",
        }
    if range_key == "custom":
        if not from_date or not to_date:
            raise ValueError("custom range requires both 'from' and 'to' dates (YYYY-MM-DD)")
        try:
            start = date.fromisoformat(from_date)
            end = date.fromisoformat(to_date)
        except ValueError as exc:
            raise ValueError("invalid date format, expected YYYY-MM-DD") from exc
        if start > end:
            raise ValueError("'from' date cannot be later than 'to' date")
        if (end - start).days + 1 > MAX_CUSTOM_RANGE_DAYS:
            raise ValueError(f"custom range cannot exceed {MAX_CUSTOM_RANGE_DAYS} days")
        chart_unit = "hour" if (start == end == today) else ("week" if (end - start).days + 1 > 90 else "day")
        return {
            "mode": "daily",
            "start_date": start,
            "end_date": end,
            "from_label": start.isoformat(),
            "to_label": end.isoformat(),
            "chart_unit": chart_unit,
        }

    # range_key == "all"
    if allowed_devices is not None:
        if not allowed_devices:
            row = None
        else:
            dev_ph = ",".join("?" for _ in allowed_devices)
            row = conn.execute(
                f"SELECT MIN(date) AS min_date, MAX(date) AS max_date FROM usage_daily WHERE device_id IN ({dev_ph})",
                allowed_devices,
            ).fetchone()
    else:
        row = conn.execute("SELECT MIN(date) AS min_date, MAX(date) AS max_date FROM usage_daily").fetchone()
    if row and row["min_date"]:
        start = date.fromisoformat(str(row["min_date"]))
        max_existing = date.fromisoformat(str(row["max_date"]))
        end = max(today, max_existing)
    else:
        start = today
        end = today
    span = (end - start).days + 1
    return {
        "mode": "daily",
        "start_date": start,
        "end_date": end,
        "from_label": start.isoformat(),
        "to_label": end.isoformat(),
        "chart_unit": "week" if span > 90 else "day",
    }


def _build_series(
    conn: sqlite3.Connection,
    *,
    range_spec: dict[str, Any],
    source_filter: str,
    allowed_devices: list[str],
    device_to_user_key: dict[str, str],
    account_to_pool_key: dict[int, str],
    filter_account_ids: list[int] | None,
    now: datetime,
    tz: ZoneInfo,
) -> dict[str, Any]:
    chart_unit = str(range_spec["chart_unit"])
    if not allowed_devices:
        return {"unit": chart_unit, "buckets": []}

    if range_spec["mode"] == "cycle":
        usage_rows, prompt_rows = _fetch_cycle_ledger_rows(
            conn,
            range_spec=range_spec,
            allowed_devices=allowed_devices,
            source_filter=source_filter,
            filter_account_ids=filter_account_ids,
        )
        current = range_spec["current"]
        current_hour = current.replace(minute=0, second=0, microsecond=0)
        cycle_start: datetime = range_spec["cycle_start"]
        # An idle scope can go offline indefinitely. Bound empty chart padding, not its true start.
        chart_floor = current.date() - timedelta(days=MAX_SERIES_BUCKETS - 1)
        bucket_totals: dict[str, _AggTotals] = defaultdict(_AggTotals)
        bucket_users: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
        bucket_pools: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
        bucket_accounts: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))

        def cycle_bucket_key(raw: str) -> str:
            if chart_unit == "hour":
                if "T" in raw:
                    parsed = _parse_iso(raw, tz) or current_hour
                    return parsed.replace(minute=0, second=0, microsecond=0).isoformat(timespec="seconds")
                if raw == range_spec["start_date"].isoformat():
                    return cycle_start.replace(minute=0, second=0, microsecond=0).isoformat(timespec="seconds")
                return datetime.fromisoformat(raw).replace(tzinfo=tz).isoformat(timespec="seconds")
            return raw.split("T", 1)[0]

        for row in usage_rows:
            key = cycle_bucket_key(str(row.get("time_key") or range_spec["start_date"].isoformat()))
            agg = bucket_totals[key]
            agg.add_usage(row["inp"], row["outp"], row["cache"], row["tot"], row["resp"], row["tools"])
            device_id = str(row["device_id"])
            account_id = int(row["account_id"])
            bucket_users[key][device_to_user_key.get(device_id, "unassigned")] += int(row["tot"])
            bucket_pools[key][account_to_pool_key.get(account_id, "unassigned")] += int(row["tot"])
            bucket_accounts[key][str(account_id)] += int(row["tot"])
        for row in prompt_rows:
            key = cycle_bucket_key(str(row.get("time_key") or range_spec["start_date"].isoformat()))
            bucket_totals[key].user_prompts += int(row["prompts"])

        buckets: list[dict[str, Any]] = []
        if chart_unit == "hour":
            cursor = cycle_start.replace(minute=0, second=0, microsecond=0)
            end_cursor = current_hour
            while cursor <= end_cursor:
                key = cursor.isoformat(timespec="seconds")
                agg = bucket_totals.get(key, _AggTotals())
                user_map = {k: v for k, v in sorted(bucket_users.get(key, {}).items()) if v > 0}
                pool_map = {k: v for k, v in sorted(bucket_pools.get(key, {}).items()) if v > 0}
                account_map = {k: v for k, v in sorted(bucket_accounts.get(key, {}).items()) if v > 0}
                buckets.append(
                    {
                        "key": key,
                        "label": cursor.strftime("%H:00"),
                        "detail_label": f"{cursor.strftime('%Y-%m-%d %H:00')}–{(cursor + timedelta(hours=1)).strftime('%H:00')}",
                        "is_current": cursor == current_hour,
                        "is_future": cursor > current_hour,
                        **agg.to_dict(),
                        "by_user": user_map,
                        "by_member": user_map,
                        "by_pool": pool_map,
                        "by_account": account_map,
                    }
                )
                cursor += timedelta(hours=1)
        else:
            cursor = max(cycle_start.date(), chart_floor)
            end_date = current.date()
            # Keep any actual historical usage outside the padding limit as sparse points.
            days = {cursor + timedelta(days=i) for i in range((end_date - cursor).days + 1)}
            days.update(date.fromisoformat(key) for key in bucket_totals)
            for cursor in sorted(days):
                key = cursor.isoformat()
                agg = bucket_totals.get(key, _AggTotals())
                user_map = {k: v for k, v in sorted(bucket_users.get(key, {}).items()) if v > 0}
                pool_map = {k: v for k, v in sorted(bucket_pools.get(key, {}).items()) if v > 0}
                account_map = {k: v for k, v in sorted(bucket_accounts.get(key, {}).items()) if v > 0}
                buckets.append(
                    {
                        "key": key,
                        "label": cursor.strftime("%m/%d"),
                        "detail_label": key,
                        "is_current": cursor == current.date(),
                        "is_future": cursor > current.date(),
                        **agg.to_dict(),
                        "by_user": user_map,
                        "by_member": user_map,
                        "by_pool": pool_map,
                        "by_account": account_map,
                    }
                )
        return {"unit": chart_unit, "buckets": buckets}

    dev_ph = ",".join("?" for _ in allowed_devices)
    source_clause = "" if source_filter == "all" else " AND source = ?"
    source_params: list[Any] = [] if source_filter == "all" else [source_filter]

    acc_clause = ""
    acc_params: list[Any] = []
    if filter_account_ids is not None:
        if not filter_account_ids:
            return {"unit": chart_unit, "buckets": []}
        acc_ph = ",".join("?" for _ in filter_account_ids)
        acc_clause = f" AND account_id IN ({acc_ph})"
        acc_params = list(filter_account_ids)

    current_hour = now.replace(minute=0, second=0, microsecond=0)

    if range_spec["mode"] in ("5h", "24h"):
        slots: list[datetime] = range_spec["slots"]
        slot_keys: list[str] = range_spec["slot_keys"]
        slot_ph = ",".join("?" for _ in slot_keys)

        rows = conn.execute(
            f"""
            SELECT device_id, account_id, bucket_start,
                   SUM(input_tokens) AS inp, SUM(output_tokens) AS outp,
                   SUM(cache_read_tokens) AS cache, SUM(total_tokens) AS tot,
                   SUM(responses) AS resp, SUM(tool_calls) AS tools
            FROM account_usage_hourly
            WHERE bucket_start IN ({slot_ph}) AND device_id IN ({dev_ph}){source_clause}{acc_clause}
            GROUP BY device_id, account_id, bucket_start
            """,
            [*slot_keys, *allowed_devices, *source_params, *acc_params],
        ).fetchall()
        prompt_rows = conn.execute(
            f"""
            SELECT bucket_start, SUM(user_prompts) AS prompts
            FROM account_prompts_hourly
            WHERE bucket_start IN ({slot_ph}) AND device_id IN ({dev_ph}){source_clause}{acc_clause}
            GROUP BY bucket_start
            """,
            [*slot_keys, *allowed_devices, *source_params, *acc_params],
        ).fetchall()

        bucket_totals: dict[str, _AggTotals] = defaultdict(_AggTotals)
        bucket_users: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
        bucket_pools: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
        bucket_accounts: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))

        for r in rows:
            key = str(r["bucket_start"])
            did = str(r["device_id"])
            aid = int(r["account_id"])
            tot = int(r["tot"])
            bucket_totals[key].add_usage(
                int(r["inp"]), int(r["outp"]), int(r["cache"]),
                tot, int(r["resp"]), int(r["tools"]),
            )
            ukey = device_to_user_key.get(did, "unassigned")
            pkey = account_to_pool_key.get(aid, "unassigned")
            bucket_users[key][ukey] += tot
            bucket_pools[key][pkey] += tot
            bucket_accounts[key][str(aid)] += tot

        for r in prompt_rows:
            bucket_totals[str(r["bucket_start"])].user_prompts += int(r["prompts"])

        buckets = []
        for slot_dt in slots:
            key = slot_dt.isoformat(timespec="seconds")
            agg = bucket_totals.get(key, _AggTotals())
            u_map = {k: v for k, v in sorted(bucket_users.get(key, {}).items()) if v > 0}
            p_map = {k: v for k, v in sorted(bucket_pools.get(key, {}).items()) if v > 0}
            a_map = {k: v for k, v in sorted(bucket_accounts.get(key, {}).items()) if v > 0}
            next_hour = (slot_dt + timedelta(hours=1)).strftime("%H:00")
            buckets.append(
                {
                    "key": key,
                    "label": slot_dt.strftime("%H:00"),
                    "detail_label": f"{slot_dt.strftime('%Y-%m-%d %H:00')}–{next_hour}",
                    "is_current": slot_dt == current_hour,
                    "is_future": slot_dt > current_hour,
                    **agg.to_dict(),
                    "by_user": u_map,
                    "by_member": u_map,
                    "by_pool": p_map,
                    "by_account": a_map,
                }
            )
        return {"unit": "hour", "buckets": buckets}

    start_date: date = range_spec["start_date"]
    end_date: date = range_spec["end_date"]

    if chart_unit == "hour":
        day_str = start_date.isoformat()
        rows = conn.execute(
            f"""
            SELECT device_id, account_id, bucket_start,
                   SUM(input_tokens) AS inp, SUM(output_tokens) AS outp,
                   SUM(cache_read_tokens) AS cache, SUM(total_tokens) AS tot,
                   SUM(responses) AS resp, SUM(tool_calls) AS tools
            FROM account_usage_hourly
            WHERE date_key = ? AND device_id IN ({dev_ph}){source_clause}{acc_clause}
            GROUP BY device_id, account_id, bucket_start
            """,
            [day_str, *allowed_devices, *source_params, *acc_params],
        ).fetchall()
        prompt_rows = conn.execute(
            f"""
            SELECT bucket_start, SUM(user_prompts) AS prompts
            FROM account_prompts_hourly
            WHERE date_key = ? AND device_id IN ({dev_ph}){source_clause}{acc_clause}
            GROUP BY bucket_start
            """,
            [day_str, *allowed_devices, *source_params, *acc_params],
        ).fetchall()

        bucket_totals = defaultdict(_AggTotals)
        bucket_users = defaultdict(lambda: defaultdict(int))
        bucket_pools = defaultdict(lambda: defaultdict(int))
        bucket_accounts = defaultdict(lambda: defaultdict(int))

        for r in rows:
            key = str(r["bucket_start"])
            did = str(r["device_id"])
            aid = int(r["account_id"])
            tot = int(r["tot"])
            bucket_totals[key].add_usage(
                int(r["inp"]), int(r["outp"]), int(r["cache"]),
                tot, int(r["resp"]), int(r["tools"]),
            )
            bucket_users[key][device_to_user_key.get(did, "unassigned")] += tot
            bucket_pools[key][account_to_pool_key.get(aid, "unassigned")] += tot
            bucket_accounts[key][str(aid)] += tot

        for r in prompt_rows:
            bucket_totals[str(r["bucket_start"])].user_prompts += int(r["prompts"])

        buckets = []
        day_start_dt = datetime(start_date.year, start_date.month, start_date.day, 0, 0, 0, tzinfo=tz)
        for hour in range(24):
            slot_dt = day_start_dt + timedelta(hours=hour)
            key = slot_dt.isoformat(timespec="seconds")
            agg = bucket_totals.get(key, _AggTotals())
            u_map = {k: v for k, v in sorted(bucket_users.get(key, {}).items()) if v > 0}
            p_map = {k: v for k, v in sorted(bucket_pools.get(key, {}).items()) if v > 0}
            a_map = {k: v for k, v in sorted(bucket_accounts.get(key, {}).items()) if v > 0}
            buckets.append(
                {
                    "key": key,
                    "label": f"{hour:02d}:00",
                    "detail_label": f"{day_str} {hour:02d}:00–{(hour + 1) % 24:02d}:00",
                    "is_current": slot_dt == current_hour,
                    "is_future": slot_dt > current_hour,
                    **agg.to_dict(),
                    "by_user": u_map,
                    "by_member": u_map,
                    "by_pool": p_map,
                    "by_account": a_map,
                }
            )
        return {"unit": "hour", "buckets": buckets}

    # Daily or weekly series from account_usage_daily.
    start_str = start_date.isoformat()
    end_str = end_date.isoformat()
    rows = conn.execute(
        f"""
        SELECT device_id, account_id, date,
               SUM(input_tokens) AS inp, SUM(output_tokens) AS outp,
               SUM(cache_read_tokens) AS cache, SUM(total_tokens) AS tot,
               SUM(responses) AS resp, SUM(tool_calls) AS tools
        FROM account_usage_daily
        WHERE date >= ? AND date <= ? AND device_id IN ({dev_ph}){source_clause}{acc_clause}
        GROUP BY device_id, account_id, date
        """,
        [start_str, end_str, *allowed_devices, *source_params, *acc_params],
    ).fetchall()
    prompt_rows = conn.execute(
        f"""
        SELECT date, SUM(user_prompts) AS prompts
        FROM account_prompts_daily
        WHERE date >= ? AND date <= ? AND device_id IN ({dev_ph}){source_clause}{acc_clause}
        GROUP BY date
        """,
        [start_str, end_str, *allowed_devices, *source_params, *acc_params],
    ).fetchall()

    bucket_totals = defaultdict(_AggTotals)
    bucket_users = defaultdict(lambda: defaultdict(int))
    bucket_pools = defaultdict(lambda: defaultdict(int))
    bucket_accounts = defaultdict(lambda: defaultdict(int))

    for r in rows:
        raw_day = date.fromisoformat(str(r["date"]))
        key = _week_start(raw_day).isoformat() if chart_unit == "week" else raw_day.isoformat()
        did = str(r["device_id"])
        aid = int(r["account_id"])
        tot = int(r["tot"])
        bucket_totals[key].add_usage(
            int(r["inp"]), int(r["outp"]), int(r["cache"]),
            tot, int(r["resp"]), int(r["tools"]),
        )
        bucket_users[key][device_to_user_key.get(did, "unassigned")] += tot
        bucket_pools[key][account_to_pool_key.get(aid, "unassigned")] += tot
        bucket_accounts[key][str(aid)] += tot

    for r in prompt_rows:
        raw_day = date.fromisoformat(str(r["date"]))
        key = _week_start(raw_day).isoformat() if chart_unit == "week" else raw_day.isoformat()
        bucket_totals[key].user_prompts += int(r["prompts"])

    today_date = now.date()
    buckets = []
    if chart_unit == "week":
        cursor = _week_start(start_date)
        current_wk = _week_start(today_date)
        end_wk = _week_start(end_date)
        total_weeks = ((end_wk - cursor).days // 7) + 1
        if total_weeks > MAX_SERIES_BUCKETS:
            cursor = end_wk - timedelta(weeks=MAX_SERIES_BUCKETS - 1)
        max_safe_wk_end_cursor = date.max - timedelta(days=6)
        max_safe_next_week = date.max - timedelta(days=7)
        while cursor <= end_date:
            key = cursor.isoformat()
            wk_end = cursor + timedelta(days=6) if cursor <= max_safe_wk_end_cursor else date.max
            agg = bucket_totals.get(key, _AggTotals())
            u_map = {k: v for k, v in sorted(bucket_users.get(key, {}).items()) if v > 0}
            p_map = {k: v for k, v in sorted(bucket_pools.get(key, {}).items()) if v > 0}
            a_map = {k: v for k, v in sorted(bucket_accounts.get(key, {}).items()) if v > 0}
            buckets.append(
                {
                    "key": key,
                    "label": cursor.strftime("%m/%d"),
                    "detail_label": f"{cursor.strftime('%Y-%m-%d')} ~ {wk_end.strftime('%m-%d')} 当周",
                    "is_current": cursor == current_wk,
                    "is_future": cursor > current_wk,
                    **agg.to_dict(),
                    "by_user": u_map,
                    "by_member": u_map,
                    "by_pool": p_map,
                    "by_account": a_map,
                }
            )
            if cursor > max_safe_next_week:
                break
            cursor += timedelta(days=7)
    else:
        cursor = start_date
        total_days = (end_date - cursor).days + 1
        if total_days > MAX_SERIES_BUCKETS:
            cursor = end_date - timedelta(days=MAX_SERIES_BUCKETS - 1)
        while cursor <= end_date:
            key = cursor.isoformat()
            agg = bucket_totals.get(key, _AggTotals())
            u_map = {k: v for k, v in sorted(bucket_users.get(key, {}).items()) if v > 0}
            p_map = {k: v for k, v in sorted(bucket_pools.get(key, {}).items()) if v > 0}
            a_map = {k: v for k, v in sorted(bucket_accounts.get(key, {}).items()) if v > 0}
            buckets.append(
                {
                    "key": key,
                    "label": cursor.strftime("%m/%d"),
                    "detail_label": cursor.isoformat(),
                    "is_current": cursor == today_date,
                    "is_future": cursor > today_date,
                    **agg.to_dict(),
                    "by_user": u_map,
                    "by_member": u_map,
                    "by_pool": p_map,
                    "by_account": a_map,
                }
            )
            if cursor == date.max:
                break
            cursor += timedelta(days=1)

    return {"unit": chart_unit, "buckets": buckets}


def _format_device_item(
    device: sqlite3.Row,
    *,
    usage: _AggTotals,
    user_row: sqlite3.Row | None,
    account_by_id: dict[int, sqlite3.Row],
    pool_by_id: dict[int, sqlite3.Row],
    online_cutoff: datetime,
    is_admin: bool,
    tz: ZoneInfo,
    stored_all_total: int | None = None,
) -> dict[str, Any]:
    last_received = _parse_iso(device["last_received_at"], tz)
    is_online = last_received is not None and last_received >= online_cutoff

    obs_id = int(device["observed_account_id"]) if device["observed_account_id"] is not None else None
    man_id = int(device["manual_account_id"]) if device["manual_account_id"] is not None else None
    eff_id = man_id if man_id is not None else obs_id

    eff_acc = account_by_id.get(eff_id) if eff_id is not None else None
    obs_acc = account_by_id.get(obs_id) if obs_id is not None else None
    raw_pool_id = int(eff_acc["pool_id"]) if (eff_acc is not None and eff_acc["pool_id"] is not None) else None
    raw_pool_row = pool_by_id.get(raw_pool_id) if raw_pool_id is not None else None
    if raw_pool_row is not None and bool(raw_pool_row["is_hidden"]) and not is_admin:
        pool_id = None
        pool_row = None
    else:
        pool_id = raw_pool_id if raw_pool_row is not None else None
        pool_row = raw_pool_row

    eff_email_raw = str(eff_acc["email"]) if eff_acc is not None else None
    obs_email_raw = str(obs_acc["email"]) if obs_acc is not None else None

    has_pre_window_history = False
    local_all_total = None
    if stored_all_total is not None:
        try:
            summary_obj = json.loads(device["last_summary_json"])
            local_all_total = int(summary_obj.get("all", {}).get("overall", {}).get("total_tokens", 0))
            has_pre_window_history = local_all_total > stored_all_total
        except (ValueError, TypeError, KeyError):
            local_all_total = None

    user_id = int(user_row["id"]) if user_row is not None else None
    user_name = str(user_row["name"]) if user_row is not None else "待分配设备"
    user_color = str(user_row["color"]) if user_row is not None else "amber"

    return {
        "device_id": device["device_id"],
        "user_id": user_id,
        "user_name": user_name,
        "user_color": user_color,
        # Compatibility aliases for components referencing member_*
        "member_id": user_id,
        "member_name": user_name,
        "member_color": user_color,
        "custom_label": device["custom_label"],
        "label": device["label"],
        "display_name": _device_display_name(device),
        "hostname": device["hostname"],
        "platform": device["platform"],
        "os_version": device["os_version"],
        "arch": device["arch"],
        "client_kind": device["client_kind"],
        "client_version": device["client_version"],
        "member_display_name": device["member_display_name"],
        "observed_account_id": obs_id,
        "observed_account_email": obs_email_raw if is_admin else mask_email(obs_email_raw),
        "manual_account_id": man_id,
        "is_manual_account": man_id is not None,
        "effective_account_id": eff_id,
        "account_email": eff_email_raw if is_admin else mask_email(eff_email_raw),
        "account_name": (eff_acc["label"] or eff_acc["account_name"]) if eff_acc is not None else None,
        "account_role": str(eff_acc["role"]) if eff_acc is not None else "unknown",
        "account_source": device["account_source"],
        "account_observed_at": device["account_observed_at"],
        "pool_id": pool_id,
        "pool_name": str(pool_row["name"]) if pool_row is not None else None,
        "pool_color": str(pool_row["color"]) if pool_row is not None else None,
        "pool_plan_type": str(pool_row["plan_type"]) if pool_row is not None else None,
        "last_sent_at": device["last_sent_at"],
        "last_received_at": device["last_received_at"],
        "last_trigger": device["last_trigger"],
        "file_count": int(device["file_count"]),
        "read_failures": int(device["read_failures"]),
        "is_online": is_online,
        "has_pre_window_history": has_pre_window_history,
        "local_all_tokens": local_all_total,
        "usage": usage.to_dict(),
    }


def _fetch_ledger_rows(
    conn: sqlite3.Connection,
    *,
    range_spec: dict[str, Any],
    allowed_devices: list[str],
    source_filter: str,
    filter_account_ids: list[int] | None = None,
) -> tuple[list[sqlite3.Row], list[sqlite3.Row]]:
    if not allowed_devices:
        return [], []
    if filter_account_ids is not None and not filter_account_ids:
        return [], []

    dev_ph = ",".join("?" for _ in allowed_devices)
    source_clause = "" if source_filter == "all" else " AND source = ?"
    source_params: list[Any] = [] if source_filter == "all" else [source_filter]
    acc_clause = ""
    acc_params: list[Any] = []
    if filter_account_ids is not None:
        acc_ph = ",".join("?" for _ in filter_account_ids)
        acc_clause = f" AND account_id IN ({acc_ph})"
        acc_params = list(filter_account_ids)

    if range_spec["mode"] in ("5h", "24h"):
        slot_keys: list[str] = range_spec["slot_keys"]
        slot_ph = ",".join("?" for _ in slot_keys)
        usage_rows = conn.execute(
            f"""
            SELECT device_id, account_id, source, model_key, model, display_name,
                   SUM(input_tokens) AS inp, SUM(output_tokens) AS outp,
                   SUM(cache_read_tokens) AS cache, SUM(total_tokens) AS tot,
                   SUM(responses) AS resp, SUM(tool_calls) AS tools
            FROM account_usage_hourly
            WHERE bucket_start IN ({slot_ph}) AND device_id IN ({dev_ph}){source_clause}{acc_clause}
            GROUP BY device_id, account_id, source, model_key
            """,
            [*slot_keys, *allowed_devices, *source_params, *acc_params],
        ).fetchall()
        prompt_rows = conn.execute(
            f"""
            SELECT device_id, account_id, source, SUM(user_prompts) AS prompts
            FROM account_prompts_hourly
            WHERE bucket_start IN ({slot_ph}) AND device_id IN ({dev_ph}){source_clause}{acc_clause}
            GROUP BY device_id, account_id, source
            """,
            [*slot_keys, *allowed_devices, *source_params, *acc_params],
        ).fetchall()
        return usage_rows, prompt_rows

    if range_spec["mode"] == "cycle":
        return _fetch_cycle_ledger_rows(
            conn,
            range_spec=range_spec,
            allowed_devices=allowed_devices,
            source_filter=source_filter,
            filter_account_ids=filter_account_ids,
        )

    start_str = range_spec["start_date"].isoformat()
    end_str = range_spec["end_date"].isoformat()
    usage_rows = conn.execute(
        f"""
        SELECT device_id, account_id, source, model_key, model, display_name,
               SUM(input_tokens) AS inp, SUM(output_tokens) AS outp,
               SUM(cache_read_tokens) AS cache, SUM(total_tokens) AS tot,
               SUM(responses) AS resp, SUM(tool_calls) AS tools
        FROM account_usage_daily
        WHERE date >= ? AND date <= ? AND device_id IN ({dev_ph}){source_clause}{acc_clause}
        GROUP BY device_id, account_id, source, model_key
        """,
        [start_str, end_str, *allowed_devices, *source_params, *acc_params],
    ).fetchall()
    prompt_rows = conn.execute(
        f"""
        SELECT device_id, account_id, source, SUM(user_prompts) AS prompts
        FROM account_prompts_daily
        WHERE date >= ? AND date <= ? AND device_id IN ({dev_ph}){source_clause}{acc_clause}
        GROUP BY device_id, account_id, source
        """,
        [start_str, end_str, *allowed_devices, *source_params, *acc_params],
    ).fetchall()
    return usage_rows, prompt_rows


def build_overview(
    conn: sqlite3.Connection,
    *,
    range_key: str,
    source_filter: str,
    from_date: str | None,
    to_date: str | None,
    is_admin: bool,
    tz: ZoneInfo,
    now: datetime | None = None,
) -> dict[str, Any]:
    if range_key not in VALID_RANGES:
        raise ValueError(f"unsupported range: {range_key}")
    if source_filter not in VALID_SOURCES:
        raise ValueError(f"unsupported source: {source_filter}")

    current = (now or datetime.now(tz)).astimezone(tz)
    today = current.date()
    today_str = today.isoformat()
    week_start_str = _week_start(today).isoformat()
    month_start_str = today.replace(day=1).isoformat()
    five_h_slot_keys = [dt.isoformat(timespec="seconds") for dt in _five_hour_slot_keys(current)]

    settings_row = get_app_settings(conn)
    online_minutes = int(settings_row["online_threshold_minutes"] or 15)
    online_cutoff = current - timedelta(minutes=online_minutes)

    all_user_rows = conn.execute("SELECT * FROM users ORDER BY id ASC").fetchall()
    visible_user_rows = [u for u in all_user_rows if not bool(u["is_hidden"])]
    visible_user_ids = {int(u["id"]) for u in visible_user_rows}
    user_by_id = {int(u["id"]): u for u in all_user_rows}

    pool_rows = conn.execute("SELECT * FROM subscription_pools ORDER BY id ASC").fetchall()
    visible_pool_rows = [p for p in pool_rows if not bool(p["is_hidden"])]
    pool_by_id = {int(p["id"]): p for p in pool_rows}

    account_rows = conn.execute(f"SELECT {_ACCOUNT_QUOTA_COLS} FROM accounts ORDER BY id ASC").fetchall()
    account_by_id = {int(a["id"]): a for a in account_rows}
    accounts_by_pool: dict[int | None, list[sqlite3.Row]] = defaultdict(list)
    account_to_pool_key: dict[int, str] = {0: "unassigned"}
    for a in account_rows:
        aid = int(a["id"])
        pid = int(a["pool_id"]) if a["pool_id"] is not None else None
        accounts_by_pool[pid].append(a)
        if pid is not None and pid in pool_by_id and not bool(pool_by_id[pid]["is_hidden"]):
            account_to_pool_key[aid] = str(pid)
        else:
            account_to_pool_key[aid] = "unassigned"

    all_device_rows = conn.execute(
        f"SELECT {_DEVICE_DISPLAY_COLS} FROM devices ORDER BY last_received_at DESC"
    ).fetchall()
    # Include devices belonging to visible users AND unassigned devices (user_id IS NULL).
    visible_devices = [
        d for d in all_device_rows
        if d["user_id"] is None or int(d["user_id"]) in visible_user_ids
    ]

    devices_by_user: dict[int | None, list[sqlite3.Row]] = defaultdict(list)
    device_to_user_id: dict[str, int | None] = {}
    device_to_user_key: dict[str, str] = {}
    devices_by_effective_account: dict[int, list[sqlite3.Row]] = defaultdict(list)

    for d in visible_devices:
        did = str(d["device_id"])
        uid = int(d["user_id"]) if d["user_id"] is not None else None
        devices_by_user[uid].append(d)
        device_to_user_id[did] = uid
        device_to_user_key[did] = str(uid) if uid is not None else "unassigned"
        eff_aid = _effective_account_id(d) or 0
        devices_by_effective_account[eff_aid].append(d)

    allowed_devices = list(device_to_user_id.keys())
    range_spec = _resolve_range_spec(
        conn,
        range_key=range_key,
        from_date=from_date,
        to_date=to_date,
        current=current,
        tz=tz,
        allowed_devices=allowed_devices,
    )

    # Fetch range-filtered ledger rows.
    usage_rows, prompt_rows = _fetch_ledger_rows(
        conn,
        range_spec=range_spec,
        allowed_devices=allowed_devices,
        source_filter=source_filter,
    )

    overall = _AggTotals()
    user_totals: dict[int | None, _AggTotals] = {uid: _AggTotals() for uid in visible_user_ids}
    user_totals[None] = _AggTotals()
    device_totals: dict[str, _AggTotals] = {did: _AggTotals() for did in allowed_devices}
    account_totals: dict[int, _AggTotals] = defaultdict(_AggTotals)
    pool_totals: dict[int | None, _AggTotals] = {int(p["id"]): _AggTotals() for p in visible_pool_rows}
    pool_totals[None] = _AggTotals()
    pool_user_totals: dict[int | None, dict[int | None, _AggTotals]] = defaultdict(lambda: defaultdict(_AggTotals))
    user_pool_totals: dict[int | None, dict[int | None, _AggTotals]] = defaultdict(lambda: defaultdict(_AggTotals))
    user_account_ids_seen: dict[int | None, set[int]] = defaultdict(set)
    model_totals: dict[str, dict[str, Any]] = {}
    user_model_totals: dict[int | None, dict[str, dict[str, Any]]] = defaultdict(dict)
    source_totals: dict[str, _AggTotals] = {}

    for r in usage_rows:
        did = str(r["device_id"])
        aid = int(r["account_id"])
        uid = device_to_user_id[did]
        src = str(r["source"])
        mkey = str(r["model_key"])
        inp, outp, cache, tot, resp, tools = (
            int(r["inp"]), int(r["outp"]), int(r["cache"]),
            int(r["tot"]), int(r["resp"]), int(r["tools"]),
        )
        acc_row = account_by_id.get(aid) if aid > 0 else None
        raw_pid = int(acc_row["pool_id"]) if (acc_row is not None and acc_row["pool_id"] is not None) else None
        pid = raw_pid if (raw_pid is not None and raw_pid in pool_totals) else None

        overall.add_usage(inp, outp, cache, tot, resp, tools)
        user_totals[uid].add_usage(inp, outp, cache, tot, resp, tools)
        device_totals[did].add_usage(inp, outp, cache, tot, resp, tools)
        account_totals[aid].add_usage(inp, outp, cache, tot, resp, tools)
        pool_totals[pid].add_usage(inp, outp, cache, tot, resp, tools)
        pool_user_totals[pid][uid].add_usage(inp, outp, cache, tot, resp, tools)
        user_pool_totals[uid][pid].add_usage(inp, outp, cache, tot, resp, tools)
        if aid > 0:
            user_account_ids_seen[uid].add(aid)
        source_totals.setdefault(src, _AggTotals()).add_usage(inp, outp, cache, tot, resp, tools)

        if mkey not in model_totals:
            model_totals[mkey] = {"model": r["model"], "display_name": str(r["display_name"]), "agg": _AggTotals()}
        model_totals[mkey]["agg"].add_usage(inp, outp, cache, tot, resp, tools)

        um = user_model_totals[uid]
        if mkey not in um:
            um[mkey] = {"model": r["model"], "display_name": str(r["display_name"]), "total_tokens": 0}
        um[mkey]["total_tokens"] += tot

    for r in prompt_rows:
        did = str(r["device_id"])
        aid = int(r["account_id"])
        uid = device_to_user_id[did]
        src = str(r["source"])
        prompts = int(r["prompts"])
        acc_row = account_by_id.get(aid) if aid > 0 else None
        raw_pid = int(acc_row["pool_id"]) if (acc_row is not None and acc_row["pool_id"] is not None) else None
        pid = raw_pid if (raw_pid is not None and raw_pid in pool_totals) else None

        overall.user_prompts += prompts
        user_totals[uid].user_prompts += prompts
        device_totals[did].user_prompts += prompts
        account_totals[aid].user_prompts += prompts
        pool_totals[pid].user_prompts += prompts
        pool_user_totals[pid][uid].user_prompts += prompts
        user_pool_totals[uid][pid].user_prompts += prompts
        source_totals.setdefault(src, _AggTotals()).user_prompts += prompts

    # Fixed quota window counters (unfiltered by source):
    # - User today & current month tokens
    # - Pool 5h rolling, current week, current month tokens
    user_today_tokens: dict[int | None, int] = defaultdict(int)
    user_month_tokens: dict[int | None, int] = defaultdict(int)
    pool_5h_tokens: dict[int | None, int] = defaultdict(int)
    pool_week_tokens: dict[int | None, int] = defaultdict(int)
    pool_month_tokens: dict[int | None, int] = defaultdict(int)
    account_5h_tokens: dict[int, int] = defaultdict(int)
    account_week_tokens: dict[int, int] = defaultdict(int)
    group_month_tokens = 0

    if allowed_devices:
        dev_ph = ",".join("?" for _ in allowed_devices)
        slot_ph = ",".join("?" for _ in five_h_slot_keys)

        # 5h rolling from account_usage_hourly
        rows_5h = conn.execute(
            f"""
            SELECT account_id, SUM(total_tokens) AS tot
            FROM account_usage_hourly
            WHERE bucket_start IN ({slot_ph}) AND device_id IN ({dev_ph})
            GROUP BY account_id
            """,
            [*five_h_slot_keys, *allowed_devices],
        ).fetchall()
        for r in rows_5h:
            aid = int(r["account_id"])
            tot = int(r["tot"] or 0)
            account_5h_tokens[aid] += tot
            acc_row = account_by_id.get(aid) if aid > 0 else None
            raw_pid = int(acc_row["pool_id"]) if (acc_row is not None and acc_row["pool_id"] is not None) else None
            pid = raw_pid if (raw_pid is not None and raw_pid in pool_totals) else None
            pool_5h_tokens[pid] += tot

        # Today, this week, and this month from account_usage_daily
        min_quota_start = min(week_start_str, month_start_str)
        rows_period = conn.execute(
            f"""
            SELECT device_id, account_id,
                   SUM(CASE WHEN date = ? THEN total_tokens ELSE 0 END) AS today_tot,
                   SUM(CASE WHEN date >= ? THEN total_tokens ELSE 0 END) AS week_tot,
                   SUM(CASE WHEN date >= ? THEN total_tokens ELSE 0 END) AS month_tot
            FROM account_usage_daily
            WHERE date >= ? AND date <= ? AND device_id IN ({dev_ph})
            GROUP BY device_id, account_id
            """,
            [today_str, week_start_str, month_start_str, min_quota_start, today_str, *allowed_devices],
        ).fetchall()
        for r in rows_period:
            did = str(r["device_id"])
            aid = int(r["account_id"])
            uid = device_to_user_id[did]
            t_tot = int(r["today_tot"] or 0)
            w_tot = int(r["week_tot"] or 0)
            m_tot = int(r["month_tot"] or 0)
            user_today_tokens[uid] += t_tot
            user_month_tokens[uid] += m_tot
            group_month_tokens += m_tot

            account_week_tokens[aid] += w_tot
            acc_row = account_by_id.get(aid) if aid > 0 else None
            raw_pid = int(acc_row["pool_id"]) if (acc_row is not None and acc_row["pool_id"] is not None) else None
            pid = raw_pid if (raw_pid is not None and raw_pid in pool_totals) else None
            pool_week_tokens[pid] += w_tot
            pool_month_tokens[pid] += m_tot

    # Link visible users <-> visible pools via devices, default_user_id accounts, and active range usage
    # so users always see every subscription pool they belong to (even at 0% in short windows like 'today').
    user_linked_pools: dict[int, set[int]] = defaultdict(set)
    pool_linked_users: dict[int, set[int]] = defaultdict(set)
    for d in visible_devices:
        uid = int(d["user_id"]) if d["user_id"] is not None else None
        if uid is None or uid not in visible_user_ids:
            continue
        eff_aid = _effective_account_id(d)
        acc_row = account_by_id.get(eff_aid) if eff_aid else None
        raw_pid = int(acc_row["pool_id"]) if (acc_row is not None and acc_row["pool_id"] is not None) else None
        if raw_pid is not None and raw_pid in pool_totals:
            user_linked_pools[uid].add(raw_pid)
            pool_linked_users[raw_pid].add(uid)
    for a in account_rows:
        duid = int(a["default_user_id"]) if a["default_user_id"] is not None else None
        raw_pid = int(a["pool_id"]) if a["pool_id"] is not None else None
        if duid is not None and duid in visible_user_ids and raw_pid is not None and raw_pid in pool_totals:
            user_linked_pools[duid].add(raw_pid)
            pool_linked_users[raw_pid].add(duid)
    for uid, pm in user_pool_totals.items():
        if uid is None or uid not in visible_user_ids:
            continue
        for pid, p_agg in pm.items():
            if pid is not None and pid in pool_totals and p_agg.total_tokens > 0:
                user_linked_pools[uid].add(pid)
                pool_linked_users[pid].add(uid)

    # Compute per-pool weights & AA cost splits first.
    pool_cost_maps: dict[int, dict[int | None, float]] = {}
    pool_total_weights: dict[int, float] = {}
    priced_pools: list[sqlite3.Row] = []
    for p in visible_pool_rows:
        pid = int(p["id"])
        split_mode = str(p["cost_split_mode"] or "total_tokens")
        weights = {
            uid: agg.weight(split_mode)
            for uid, agg in pool_user_totals[pid].items()
            if agg.total_tokens > 0
        }
        pool_total_weights[pid] = sum(weights.values())
        m_cost = p["monthly_cost"]
        if m_cost is not None and float(m_cost) > 0:
            priced_pools.append(p)
            pool_cost_maps[pid] = _distribute_cost(float(m_cost), weights)

    # Determine top-level user estimated_cost + per-currency breakdowns (works even with mixed USD/CNY pools).
    global_monthly_cost = settings_row["monthly_plan_cost"]
    global_currency = str(settings_row["cost_currency"])
    global_split_mode = str(settings_row["cost_split_mode"] or "total_tokens")

    effective_cost_currency = global_currency
    effective_total_plan_cost: float | None = None
    allocated_pool_cost = 0.0
    user_estimated_costs: dict[int | None, float] = {}
    user_costs_by_currency: dict[int | None, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    group_costs_by_currency: dict[str, dict[str, Any]] = {}
    cost_source = "none"

    if priced_pools:
        currencies = {str(p["cost_currency"] or "USD") for p in priced_pools}
        for p in priced_pools:
            pid = int(p["id"])
            curr = str(p["cost_currency"] or "USD")
            m_cost = float(p["monthly_cost"])
            cmap = pool_cost_maps.get(pid, {})
            pool_alloc = round(sum(cmap.values()), 2)
            is_idle = pool_totals[pid].total_tokens <= 0
            entry = group_costs_by_currency.setdefault(
                curr,
                {"total": 0.0, "allocated": 0.0, "unallocated": 0.0, "pool_count": 0, "idle_pool_count": 0},
            )
            entry["total"] = round(entry["total"] + m_cost, 2)
            entry["allocated"] = round(entry["allocated"] + pool_alloc, 2)
            entry["unallocated"] = round(max(0.0, entry["total"] - entry["allocated"]), 2)
            entry["pool_count"] += 1
            if is_idle:
                entry["idle_pool_count"] += 1
            for uid, amt in cmap.items():
                if amt > 0:
                    user_costs_by_currency[uid][curr] = round(user_costs_by_currency[uid][curr] + amt, 2)

        if len(currencies) == 1:
            effective_cost_currency = next(iter(currencies))
            effective_total_plan_cost = group_costs_by_currency[effective_cost_currency]["total"]
            allocated_pool_cost = group_costs_by_currency[effective_cost_currency]["allocated"]
            cost_source = "pools"
            user_estimated_costs = {
                uid: round(curr_map.get(effective_cost_currency, 0.0), 2)
                for uid, curr_map in user_costs_by_currency.items()
            }
        else:
            cost_source = "mixed_currency"
    elif global_monthly_cost is not None and float(global_monthly_cost) > 0:
        effective_total_plan_cost = float(global_monthly_cost)
        cost_source = "global"
        weights = {uid: agg.weight(global_split_mode) for uid, agg in user_totals.items() if uid is not None or agg.total_tokens > 0}
        user_estimated_costs = _distribute_cost(float(global_monthly_cost), weights)
        allocated_pool_cost = round(sum(user_estimated_costs.values()), 2)
        group_costs_by_currency[global_currency] = {
            "total": round(effective_total_plan_cost, 2),
            "allocated": allocated_pool_cost,
            "unallocated": round(max(0.0, effective_total_plan_cost - allocated_pool_cost), 2),
            "pool_count": 0,
            "idle_pool_count": 0,
        }
        for uid, amt in user_estimated_costs.items():
            if amt > 0:
                user_costs_by_currency[uid][global_currency] = amt

    # Format Subscription Pools list.
    pool_items: list[dict[str, Any]] = []
    pool_weekly_by_id: dict[int, dict[str, Any]] = {}
    for p in visible_pool_rows:
        pid = int(p["id"])
        plan_type = str(p["plan_type"])
        split_mode = str(p["cost_split_mode"] or "total_tokens")
        p_accounts = accounts_by_pool.get(pid, [])
        p_agg = pool_totals[pid]

        primary_acc_id = int(p["primary_account_id"]) if p["primary_account_id"] is not None else None
        primary_acc = account_by_id.get(primary_acc_id) if primary_acc_id is not None else None
        if primary_acc is not None and primary_acc["pool_id"] != pid:
            primary_acc = None
            primary_acc_id = None

        pool_device_ids: set[str] = set()
        pool_online_ids: set[str] = set()
        account_items = []
        tier_mismatch_count = 0
        for a in p_accounts:
            aid = int(a["id"])
            a_agg = account_totals.get(aid, _AggTotals())
            a_devs = devices_by_effective_account.get(aid, [])
            a_online = 0
            for d in a_devs:
                did = str(d["device_id"])
                pool_device_ids.add(did)
                dt = _parse_iso(d["last_received_at"], tz)
                if dt is not None and dt >= online_cutoff:
                    a_online += 1
                    pool_online_ids.add(did)
            raw_email = str(a["email"])
            inferred_plan = infer_account_plan_type(a["detected_tier_id"], a["detected_tier_name"])
            tier_mismatch = check_tier_mismatch(plan_type, a["detected_tier_id"], a["detected_tier_name"])
            if tier_mismatch:
                tier_mismatch_count += 1
            account_items.append(
                {
                    "id": aid,
                    "email": raw_email if is_admin else mask_email(raw_email),
                    "label": a["label"],
                    "account_name": a["account_name"],
                    "display_name": _account_display_name(a, is_admin=is_admin),
                    "role": str(a["role"]),
                    "detected_tier_id": a["detected_tier_id"],
                    "detected_tier_name": a["detected_tier_name"],
                    "inferred_plan_type": inferred_plan,
                    "tier_mismatch": tier_mismatch,
                    "device_count": len(a_devs),
                    "online_device_count": a_online,
                    "tokens_5h": account_5h_tokens[aid],
                    "tokens_week": account_week_tokens[aid],
                    "share": round(a_agg.total_tokens / p_agg.total_tokens, 6) if p_agg.total_tokens > 0 else 0.0,
                    "live_quota": _parse_account_live_quota(a, current=current, tz=tz, is_admin=is_admin),
                    "usage": a_agg.to_dict(),
                }
            )
        role_order = {"primary": 0, "family_member": 1, "standalone": 2, "unknown": 3}
        account_items.sort(key=lambda x: (role_order.get(x["role"], 9), -x["usage"]["total_tokens"], x["display_name"]))

        # Per-user breakdown inside this pool (includes bound zero-usage participants so carpool seats stay visible)
        p_cost_map = pool_cost_maps.get(pid, {})
        p_tot_weight = pool_total_weights.get(pid, 0.0)
        participant_uids: list[int | None] = sorted(pool_linked_users.get(pid, set()))
        if pool_user_totals[pid][None].total_tokens > 0:
            participant_uids.append(None)

        p_user_rows = []
        for uid in participant_uids:
            u_agg = pool_user_totals[pid].get(uid, _AggTotals())
            urow = user_by_id.get(uid) if uid is not None else None
            u_cost_share = (
                round(u_agg.weight(split_mode) / p_tot_weight, 6)
                if (p_tot_weight > 0 and u_agg.total_tokens > 0)
                else 0.0
            )
            p_user_rows.append(
                {
                    "user_id": uid,
                    "user_name": str(urow["name"]) if urow is not None else "待分配设备",
                    "user_color": str(urow["color"]) if urow is not None else "amber",
                    "share": round(u_agg.total_tokens / p_agg.total_tokens, 6) if p_agg.total_tokens > 0 else 0.0,
                    "cost_share": u_cost_share,
                    "estimated_cost": p_cost_map.get(uid)
                    if p_agg.total_tokens > 0
                    else None,
                    "usage": u_agg.to_dict(),
                }
            )
        p_user_rows.sort(key=lambda x: (-x["usage"]["total_tokens"], x["user_name"]))

        prim_email_raw = str(primary_acc["email"]) if primary_acc is not None else None
        p_live_quota = _select_pool_live_quota(p_accounts, current=current, tz=tz, is_admin=is_admin)
        p_weekly_quota = _build_pool_weekly_breakdown(
            conn,
            pool_row=p,
            pool_account_ids=[int(a["id"]) for a in p_accounts],
            live_quota=p_live_quota,
            allowed_devices=allowed_devices,
            device_to_user_id=device_to_user_id,
            user_by_id=user_by_id,
            participant_user_ids=pool_linked_users.get(pid, set()),
            viewer_user_id=None,
            source_filter="all",
            current=current,
            tz=tz,
        )
        pool_weekly_by_id[pid] = p_weekly_quota
        pool_items.append(
            {
                "id": pid,
                "name": str(p["name"]),
                "plan_type": plan_type,
                "color": str(p["color"]),
                "note": p["note"],
                "primary_account_id": primary_acc_id,
                "primary_account_email": prim_email_raw if is_admin else mask_email(prim_email_raw),
                "account_count": len(p_accounts),
                "active_account_count": sum(1 for a in account_items if a["usage"]["total_tokens"] > 0),
                "participant_count": len(p_user_rows),
                "active_participant_count": sum(1 for u in p_user_rows if u["usage"]["total_tokens"] > 0),
                "tier_mismatch_count": tier_mismatch_count,
                "device_count": len(pool_device_ids),
                "online_device_count": len(pool_online_ids),
                "share": round(p_agg.total_tokens / overall.total_tokens, 6) if overall.total_tokens > 0 else 0.0,
                "monthly_cost": float(p["monthly_cost"]) if p["monthly_cost"] is not None else None,
                "cost_currency": str(p["cost_currency"]),
                "cost_split_mode": split_mode,
                "tokens_5h": pool_5h_tokens[pid],
                "tokens_week": pool_week_tokens[pid],
                "tokens_month": pool_month_tokens[pid],
                "quota_5h": _quota_status(pool_5h_tokens[pid], p["window_5h_token_limit"]),
                "quota_weekly": _quota_status(pool_week_tokens[pid], p["weekly_token_limit"]),
                "quota_monthly": _quota_status(pool_month_tokens[pid], p["monthly_token_limit"]),
                "live_quota": p_live_quota,
                "weekly_quota": p_weekly_quota,
                "accounts": account_items,
                "user_breakdown": p_user_rows,
                "usage": p_agg.to_dict(),
            }
        )
    pool_items.sort(key=lambda item: (-item["usage"]["total_tokens"], -item["tokens_5h"], item["name"]))

    # Unassigned accounts (pool_id IS NULL) + unrecognized account_id=0 (+ opaque hidden-pool usage if non-zero)
    # for strict pool-view conservation without leaking hidden pool accounts into unassigned queues.
    unassigned_accounts_rows = [a for a in account_rows if a["pool_id"] is None]
    hidden_pool_accounts_rows = [
        a for a in account_rows
        if a["pool_id"] is not None and int(a["pool_id"]) not in pool_totals
    ]
    unassigned_pool_agg = pool_totals[None]
    unassigned_acc_items = []
    for a in unassigned_accounts_rows:
        aid = int(a["id"])
        a_agg = account_totals.get(aid, _AggTotals())
        a_devs = devices_by_effective_account.get(aid, [])
        raw_email = str(a["email"])
        unassigned_acc_items.append(
            {
                "id": aid,
                "email": raw_email if is_admin else mask_email(raw_email),
                "label": a["label"],
                "account_name": a["account_name"],
                "display_name": _account_display_name(a, is_admin=is_admin),
                "role": str(a["role"]),
                "detected_tier_id": a["detected_tier_id"],
                "detected_tier_name": a["detected_tier_name"],
                "inferred_plan_type": infer_account_plan_type(a["detected_tier_id"], a["detected_tier_name"]),
                "tier_mismatch": False,
                "device_count": len(a_devs),
                "online_device_count": sum(
                    1 for d in a_devs
                    if (dt := _parse_iso(d["last_received_at"], tz)) is not None and dt >= online_cutoff
                ),
                "tokens_5h": account_5h_tokens[aid],
                "tokens_week": account_week_tokens[aid],
                "share": round(a_agg.total_tokens / unassigned_pool_agg.total_tokens, 6)
                if unassigned_pool_agg.total_tokens > 0 else 0.0,
                "live_quota": _parse_account_live_quota(a, current=current, tz=tz, is_admin=is_admin),
                "usage": a_agg.to_dict(),
            }
        )
    hidden_pool_agg = _AggTotals()
    hidden_pool_5h = 0
    hidden_pool_week = 0
    for a in hidden_pool_accounts_rows:
        aid = int(a["id"])
        hidden_pool_agg.add_other(account_totals.get(aid, _AggTotals()))
        hidden_pool_5h += account_5h_tokens[aid]
        hidden_pool_week += account_week_tokens[aid]
    if hidden_pool_agg.total_tokens > 0:
        unassigned_acc_items.append(
            {
                "id": -1,
                "email": None,
                "label": None,
                "account_name": None,
                "display_name": "已隐藏订阅池",
                "role": "unknown",
                "detected_tier_id": None,
                "detected_tier_name": None,
                "inferred_plan_type": None,
                "tier_mismatch": False,
                "device_count": 0,
                "online_device_count": 0,
                "tokens_5h": hidden_pool_5h,
                "tokens_week": hidden_pool_week,
                "share": round(hidden_pool_agg.total_tokens / unassigned_pool_agg.total_tokens, 6)
                if unassigned_pool_agg.total_tokens > 0 else 0.0,
                "live_quota": None,
                "usage": hidden_pool_agg.to_dict(),
            }
        )
    if account_totals[0].total_tokens > 0 or devices_by_effective_account.get(0):
        zero_agg = account_totals[0]
        zero_devs = devices_by_effective_account.get(0, [])
        unassigned_acc_items.append(
            {
                "id": 0,
                "email": None,
                "label": None,
                "account_name": None,
                "display_name": "未观测账号",
                "role": "unknown",
                "detected_tier_id": None,
                "detected_tier_name": None,
                "inferred_plan_type": None,
                "tier_mismatch": False,
                "device_count": len(zero_devs),
                "online_device_count": sum(
                    1 for d in zero_devs
                    if (dt := _parse_iso(d["last_received_at"], tz)) is not None and dt >= online_cutoff
                ),
                "tokens_5h": account_5h_tokens[0],
                "tokens_week": account_week_tokens[0],
                "share": round(zero_agg.total_tokens / unassigned_pool_agg.total_tokens, 6)
                if unassigned_pool_agg.total_tokens > 0 else 0.0,
                "live_quota": None,
                "usage": zero_agg.to_dict(),
            }
        )
    unassigned_acc_items.sort(key=lambda x: (-x["usage"]["total_tokens"], x["display_name"]))

    unassigned_pool_summary: dict[str, Any] | None = None
    if unassigned_pool_agg.total_tokens > 0 or unassigned_acc_items:
        unassigned_pool_summary = {
            "account_count": len(unassigned_accounts_rows),
            "share": round(unassigned_pool_agg.total_tokens / overall.total_tokens, 6)
            if overall.total_tokens > 0 else 0.0,
            "tokens_5h": pool_5h_tokens[None],
            "tokens_week": pool_week_tokens[None],
            "tokens_month": pool_month_tokens[None],
            "accounts": unassigned_acc_items,
            "usage": unassigned_pool_agg.to_dict(),
        }

    # Format Users list.
    total_user_weight = sum(
        user_totals[uid].weight(global_split_mode)
        for uid in visible_user_ids
    ) + (user_totals[None].weight(global_split_mode) if user_totals[None].total_tokens > 0 else 0.0)

    pool_member_counts = {
        int(p["id"]): (
            len(pool_linked_users.get(int(p["id"]), set()))
            + (1 if pool_user_totals[int(p["id"])][None].total_tokens > 0 else 0)
        )
        for p in visible_pool_rows
    }

    user_items: list[dict[str, Any]] = []
    for u in visible_user_rows:
        uid = int(u["id"])
        u_devs = devices_by_user.get(uid, [])
        u_agg = user_totals[uid]

        online_count = 0
        last_seen_iso: str | None = None
        last_seen_dt: datetime | None = None
        dev_account_ids: set[int] = set(user_account_ids_seen.get(uid, set()))
        for d in u_devs:
            eff_aid = _effective_account_id(d)
            if eff_aid:
                dev_account_ids.add(eff_aid)
            dt = _parse_iso(d["last_received_at"], tz)
            if dt is not None:
                if dt >= online_cutoff:
                    online_count += 1
                if last_seen_dt is None or dt > last_seen_dt:
                    last_seen_dt = dt
                    last_seen_iso = str(d["last_received_at"])

        top_models = sorted(
            user_model_totals.get(uid, {}).values(),
            key=lambda x: (-x["total_tokens"], x["display_name"]),
        )[:3]

        daily_limit = (
            int(u["daily_token_limit"])
            if u["daily_token_limit"] is not None
            else (int(settings_row["daily_member_token_limit"]) if settings_row["daily_member_token_limit"] is not None else None)
        )
        monthly_limit = (
            int(u["monthly_token_limit"])
            if u["monthly_token_limit"] is not None
            else (int(settings_row["monthly_member_token_limit"]) if settings_row["monthly_member_token_limit"] is not None else None)
        )

        # Subscriptions this user participates in + their exact share INSIDE each subscription pool.
        u_pools: list[dict[str, Any]] = []
        linked_pids = sorted(user_linked_pools.get(uid, set()))
        for pid in linked_pids:
            prow = pool_by_id[pid]
            p_agg = user_pool_totals[uid].get(pid, _AggTotals())
            pool_tot = pool_totals[pid].total_tokens
            split_mode = str(prow["cost_split_mode"] or "total_tokens")
            p_tot_w = pool_total_weights.get(pid, 0.0)
            pool_share = round(p_agg.total_tokens / pool_tot, 6) if pool_tot > 0 else 0.0
            pool_cost_share = (
                round(p_agg.weight(split_mode) / p_tot_w, 6)
                if (p_tot_w > 0 and p_agg.total_tokens > 0)
                else 0.0
            )
            share_of_user = round(p_agg.total_tokens / u_agg.total_tokens, 6) if u_agg.total_tokens > 0 else 0.0
            m_cost = float(prow["monthly_cost"]) if prow["monthly_cost"] is not None else None
            p_est_cost: float | None = None
            if m_cost is not None and m_cost > 0 and pool_tot > 0:
                p_est_cost = pool_cost_maps.get(pid, {}).get(uid, 0.0)
            weekly_fields = _extract_user_weekly_quota_fields(
                pool_weekly_by_id[pid], uid
            )
            u_pools.append(
                {
                    "pool_id": pid,
                    "pool_name": str(prow["name"]),
                    "pool_color": str(prow["color"]),
                    "plan_type": str(prow["plan_type"]),
                    "total_tokens": p_agg.total_tokens,
                    "pool_total_tokens": pool_tot,
                    "share": pool_share,
                    "pool_share": pool_share,
                    "pool_cost_share": pool_cost_share,
                    "share_of_user": share_of_user,
                    **weekly_fields,
                    "estimated_cost": p_est_cost,
                    "cost_currency": str(prow["cost_currency"]),
                    "cost_split_mode": split_mode,
                    "pool_monthly_cost": m_cost,
                    "pool_member_count": pool_member_counts.get(pid, 0),
                    "usage": p_agg.to_dict(),
                }
            )
        unassigned_u_agg = user_pool_totals[uid].get(None, _AggTotals())
        if unassigned_u_agg.total_tokens > 0:
            un_pool_tot = pool_totals[None].total_tokens
            un_pool_share = round(unassigned_u_agg.total_tokens / un_pool_tot, 6) if un_pool_tot > 0 else 0.0
            u_pools.append(
                {
                    "pool_id": None,
                    "pool_name": "待归池账号",
                    "pool_color": "amber",
                    "plan_type": None,
                    "total_tokens": unassigned_u_agg.total_tokens,
                    "pool_total_tokens": un_pool_tot,
                    "share": un_pool_share,
                    "pool_share": un_pool_share,
                    "pool_cost_share": un_pool_share,
                    "share_of_user": round(unassigned_u_agg.total_tokens / u_agg.total_tokens, 6)
                    if u_agg.total_tokens > 0 else 0.0,
                    "weekly_by_family": [],
                    "weekly_quota_share": None,
                    "pool_weekly_used_fraction": None,
                    "pool_weekly_remaining_fraction": None,
                    "estimated_cost": None,
                    "cost_currency": effective_cost_currency,
                    "cost_split_mode": global_split_mode,
                    "pool_monthly_cost": None,
                    "pool_member_count": 0,
                    "usage": unassigned_u_agg.to_dict(),
                }
            )
        u_pools.sort(key=lambda x: (x["pool_id"] is None, -x["pool_share"], -x["total_tokens"], x["pool_name"]))

        share = (u_agg.total_tokens / overall.total_tokens) if overall.total_tokens > 0 else 0.0
        est_cost = user_estimated_costs.get(uid)
        if cost_source == "pools":
            cost_denom = allocated_pool_cost if allocated_pool_cost > 0 else (effective_total_plan_cost or 0.0)
            cost_ratio = (est_cost / cost_denom) if (est_cost is not None and cost_denom > 0) else 0.0
        elif effective_total_plan_cost and effective_total_plan_cost > 0 and est_cost is not None:
            cost_ratio = est_cost / effective_total_plan_cost
        else:
            cost_ratio = (u_agg.weight(global_split_mode) / total_user_weight) if total_user_weight > 0 else 0.0

        costs_by_curr = {k: round(v, 2) for k, v in sorted(user_costs_by_currency.get(uid, {}).items()) if v > 0}

        user_items.append(
            {
                "id": uid,
                "name": str(u["name"]),
                "color": str(u["color"]),
                "note": u["note"],
                "device_count": len(u_devs),
                "online_device_count": online_count,
                "account_count": len(dev_account_ids),
                "subscribed_pool_count": len(linked_pids),
                "is_online": online_count > 0,
                "last_seen_at": last_seen_iso,
                "share": round(share, 6),
                "cost_share": round(cost_ratio, 6),
                "estimated_cost": est_cost,
                "estimated_costs_by_currency": costs_by_curr,
                "pools": u_pools,
                "top_models": top_models,
                "daily_quota": _quota_status(user_today_tokens[uid], daily_limit),
                "monthly_quota": _quota_status(user_month_tokens[uid], monthly_limit),
                "usage": u_agg.to_dict(),
            }
        )
    user_items.sort(key=lambda item: (-item["usage"]["total_tokens"], -item["online_device_count"], item["name"]))

    # Unassigned devices summary (devices with user_id IS NULL)
    unassigned_devs = devices_by_user.get(None, [])
    unassigned_devices_summary: dict[str, Any] | None = None
    if unassigned_devs or user_totals[None].total_tokens > 0:
        un_online = 0
        un_last_seen: str | None = None
        un_last_dt: datetime | None = None
        for d in unassigned_devs:
            dt = _parse_iso(d["last_received_at"], tz)
            if dt is not None:
                if dt >= online_cutoff:
                    un_online += 1
                if un_last_dt is None or dt > un_last_dt:
                    un_last_dt = dt
                    un_last_seen = str(d["last_received_at"])
        un_agg = user_totals[None]
        unassigned_devices_summary = {
            "device_count": len(unassigned_devs),
            "online_device_count": un_online,
            "is_online": un_online > 0,
            "last_seen_at": un_last_seen,
            "share": round(un_agg.total_tokens / overall.total_tokens, 6) if overall.total_tokens > 0 else 0.0,
            "estimated_cost": user_estimated_costs.get(None),
            "estimated_costs_by_currency": {
                k: round(v, 2) for k, v in sorted(user_costs_by_currency.get(None, {}).items()) if v > 0
            },
            "usage": un_agg.to_dict(),
        }

    models_list = [
        {
            "model": entry["model"],
            "display_name": entry["display_name"],
            "share": round(entry["agg"].total_tokens / overall.total_tokens, 6) if overall.total_tokens > 0 else 0.0,
            **entry["agg"].to_dict(),
        }
        for entry in model_totals.values()
    ]
    models_list.sort(key=lambda x: (-x["total_tokens"], x["display_name"]))

    sources_list = [
        {
            "source": src,
            "share": round(agg.total_tokens / overall.total_tokens, 6) if overall.total_tokens > 0 else 0.0,
            **agg.to_dict(),
        }
        for src, agg in source_totals.items()
    ]
    sources_list.sort(key=lambda x: (-x["total_tokens"], x["source"]))

    devices_list = [
        _format_device_item(
            d,
            usage=device_totals[str(d["device_id"])],
            user_row=user_by_id.get(int(d["user_id"])) if d["user_id"] is not None else None,
            account_by_id=account_by_id,
            pool_by_id=pool_by_id,
            online_cutoff=online_cutoff,
            is_admin=is_admin,
            tz=tz,
        )
        for d in visible_devices
    ]
    devices_list.sort(key=lambda x: (not x["is_online"], -x["usage"]["total_tokens"], x["display_name"]))

    series = _build_series(
        conn,
        range_spec=range_spec,
        source_filter=source_filter,
        allowed_devices=allowed_devices,
        device_to_user_key=device_to_user_key,
        account_to_pool_key=account_to_pool_key,
        filter_account_ids=None,
        now=current,
        tz=tz,
    )

    online_devices_count = sum(1 for d in devices_list if d["is_online"])
    unassigned_account_count = sum(
        1 for a in account_rows if a["pool_id"] is None and str(a["role"]) != "standalone"
    )
    tier_mismatch_total = sum(int(p["tier_mismatch_count"]) for p in pool_items)
    group_monthly_limit = (
        int(settings_row["group_monthly_token_limit"])
        if settings_row["group_monthly_token_limit"] is not None
        else None
    )

    return {
        "generated_at": current.isoformat(timespec="seconds"),
        "timezone": str(tz),
        "range": _range_payload(range_key, range_spec),
        "source": source_filter,
        "group": {
            "name": str(settings_row["group_name"]),
            "monthly_plan_cost": effective_total_plan_cost,
            "allocated_plan_cost": allocated_pool_cost if effective_total_plan_cost is not None else None,
            "costs_by_currency": group_costs_by_currency,
            "global_monthly_plan_cost": float(global_monthly_cost) if global_monthly_cost is not None else None,
            "cost_currency": effective_cost_currency,
            "cost_split_mode": global_split_mode,
            "cost_source": cost_source,
            "daily_member_token_limit": settings_row["daily_member_token_limit"],
            "monthly_member_token_limit": settings_row["monthly_member_token_limit"],
            "group_monthly_token_limit": group_monthly_limit,
            "group_monthly_quota": _quota_status(group_month_tokens, group_monthly_limit),
            "online_threshold_minutes": online_minutes,
        },
        "fleet": {
            "user_count": len(user_items),
            "active_user_count": sum(1 for u in user_items if u["usage"]["total_tokens"] > 0),
            # Compatibility aliases
            "member_count": len(user_items),
            "active_member_count": sum(1 for u in user_items if u["usage"]["total_tokens"] > 0),
            "pool_count": len(pool_items),
            "account_count": len(account_rows),
            "device_count": len(devices_list),
            "online_device_count": online_devices_count,
            "unassigned_device_count": len(unassigned_devs),
            "unassigned_account_count": unassigned_account_count,
            "tier_mismatch_count": tier_mismatch_total,
        },
        "overall": overall.to_dict(),
        "series": series,
        "users": user_items,
        "members": user_items,
        "unassigned_devices": unassigned_devices_summary,
        "pools": pool_items,
        "unassigned_pool": unassigned_pool_summary,
        "models": models_list,
        "sources": sources_list,
        "devices": devices_list,
    }


def build_user_detail(
    conn: sqlite3.Connection,
    *,
    user_id: int,
    range_key: str,
    source_filter: str,
    from_date: str | None,
    to_date: str | None,
    is_admin: bool,
    tz: ZoneInfo,
    now: datetime | None = None,
) -> dict[str, Any] | None:
    if range_key not in VALID_RANGES:
        raise ValueError(f"unsupported range: {range_key}")
    if source_filter not in VALID_SOURCES:
        raise ValueError(f"unsupported source: {source_filter}")

    urow = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    if urow is None:
        return None
    if bool(urow["is_hidden"]) and not is_admin:
        return None

    current = (now or datetime.now(tz)).astimezone(tz)
    today = current.date()
    today_str = today.isoformat()
    month_start_str = today.replace(day=1).isoformat()

    settings_row = get_app_settings(conn)
    online_minutes = int(settings_row["online_threshold_minutes"] or 15)
    online_cutoff = current - timedelta(minutes=online_minutes)

    all_pool_rows = conn.execute("SELECT * FROM subscription_pools").fetchall()
    pool_by_id = {int(p["id"]): p for p in all_pool_rows}
    visible_pool_ids = {int(p["id"]) for p in all_pool_rows if not bool(p["is_hidden"]) or is_admin}
    account_by_id = {
        int(a["id"]): a
        for a in conn.execute(f"SELECT {_ACCOUNT_QUOTA_COLS} FROM accounts").fetchall()
    }
    account_to_pool_key = {0: "unassigned"}
    for aid, acc in account_by_id.items():
        pid = int(acc["pool_id"]) if acc["pool_id"] is not None else None
        account_to_pool_key[aid] = str(pid) if (pid is not None and pid in visible_pool_ids) else "unassigned"

    u_devices = conn.execute(
        f"SELECT {_DEVICE_DISPLAY_COLS}, last_summary_json FROM devices WHERE user_id = ? ORDER BY last_received_at DESC",
        (user_id,),
    ).fetchall()
    allowed_devices = [str(d["device_id"]) for d in u_devices]
    device_to_user_key = {did: str(user_id) for did in allowed_devices}
    range_spec = _resolve_range_spec(
        conn,
        range_key=range_key,
        from_date=from_date,
        to_date=to_date,
        current=current,
        tz=tz,
        allowed_devices=allowed_devices,
    )

    usage_rows, prompt_rows = _fetch_ledger_rows(
        conn,
        range_spec=range_spec,
        allowed_devices=allowed_devices,
        source_filter=source_filter,
    )

    overall = _AggTotals()
    device_totals = {did: _AggTotals() for did in allowed_devices}
    pool_totals: dict[int | None, _AggTotals] = defaultdict(_AggTotals)
    account_totals: dict[int, _AggTotals] = defaultdict(_AggTotals)
    model_totals: dict[str, dict[str, Any]] = {}
    source_totals: dict[str, _AggTotals] = {}

    for r in usage_rows:
        did = str(r["device_id"])
        aid = int(r["account_id"])
        src = str(r["source"])
        mkey = str(r["model_key"])
        inp, outp, cache, tot, resp, tools = (
            int(r["inp"]), int(r["outp"]), int(r["cache"]),
            int(r["tot"]), int(r["resp"]), int(r["tools"]),
        )
        acc = account_by_id.get(aid) if aid > 0 else None
        raw_pid = int(acc["pool_id"]) if (acc is not None and acc["pool_id"] is not None) else None
        pid = raw_pid if (raw_pid is not None and raw_pid in visible_pool_ids) else None

        overall.add_usage(inp, outp, cache, tot, resp, tools)
        device_totals[did].add_usage(inp, outp, cache, tot, resp, tools)
        pool_totals[pid].add_usage(inp, outp, cache, tot, resp, tools)
        account_totals[aid].add_usage(inp, outp, cache, tot, resp, tools)
        source_totals.setdefault(src, _AggTotals()).add_usage(inp, outp, cache, tot, resp, tools)

        if mkey not in model_totals:
            model_totals[mkey] = {"model": r["model"], "display_name": str(r["display_name"]), "agg": _AggTotals()}
        model_totals[mkey]["agg"].add_usage(inp, outp, cache, tot, resp, tools)

    for r in prompt_rows:
        did = str(r["device_id"])
        aid = int(r["account_id"])
        src = str(r["source"])
        prompts = int(r["prompts"])
        acc = account_by_id.get(aid) if aid > 0 else None
        raw_pid = int(acc["pool_id"]) if (acc is not None and acc["pool_id"] is not None) else None
        pid = raw_pid if (raw_pid is not None and raw_pid in visible_pool_ids) else None

        overall.user_prompts += prompts
        device_totals[did].user_prompts += prompts
        pool_totals[pid].user_prompts += prompts
        account_totals[aid].user_prompts += prompts
        source_totals.setdefault(src, _AggTotals()).user_prompts += prompts

    device_all_stored: dict[str, int] = defaultdict(int)
    today_tokens = 0
    month_tokens = 0
    if allowed_devices:
        dev_ph = ",".join("?" for _ in allowed_devices)
        for r in conn.execute(
            f"""
            SELECT device_id,
                   SUM(total_tokens) AS all_tot,
                   SUM(CASE WHEN date = ? THEN total_tokens ELSE 0 END) AS today_tot,
                   SUM(CASE WHEN date >= ? AND date <= ? THEN total_tokens ELSE 0 END) AS month_tot
            FROM usage_daily
            WHERE device_id IN ({dev_ph})
            GROUP BY device_id
            """,
            [today_str, month_start_str, today_str, *allowed_devices],
        ).fetchall():
            device_all_stored[str(r["device_id"])] = int(r["all_tot"] or 0)
            today_tokens += int(r["today_tot"] or 0)
            month_tokens += int(r["month_tot"] or 0)

    daily_limit = (
        int(urow["daily_token_limit"])
        if urow["daily_token_limit"] is not None
        else (int(settings_row["daily_member_token_limit"]) if settings_row["daily_member_token_limit"] is not None else None)
    )
    monthly_limit = (
        int(urow["monthly_token_limit"])
        if urow["monthly_token_limit"] is not None
        else (int(settings_row["monthly_member_token_limit"]) if settings_row["monthly_member_token_limit"] is not None else None)
    )

    devices_list = [
        _format_device_item(
            d,
            usage=device_totals[str(d["device_id"])],
            user_row=urow,
            account_by_id=account_by_id,
            pool_by_id=pool_by_id,
            online_cutoff=online_cutoff,
            is_admin=is_admin,
            tz=tz,
            stored_all_total=device_all_stored[str(d["device_id"])],
        )
        for d in u_devices
    ]
    devices_list.sort(key=lambda x: (not x["is_online"], -x["usage"]["total_tokens"], x["display_name"]))

    # Compute per-pool full totals & AA split across all visible users for pools this user belongs to,
    # so the user detail drawer shows exact "my % inside each subscription pool" matching overview.
    linked_pool_ids: set[int] = set()
    for d in u_devices:
        eff_aid = _effective_account_id(d)
        acc = account_by_id.get(eff_aid) if eff_aid else None
        raw_pid = int(acc["pool_id"]) if (acc is not None and acc["pool_id"] is not None) else None
        if raw_pid is not None and raw_pid in visible_pool_ids:
            linked_pool_ids.add(raw_pid)
    for acc in account_by_id.values():
        duid = int(acc["default_user_id"]) if acc["default_user_id"] is not None else None
        raw_pid = int(acc["pool_id"]) if acc["pool_id"] is not None else None
        if duid == user_id and raw_pid is not None and raw_pid in visible_pool_ids:
            linked_pool_ids.add(raw_pid)
    for pid, p_agg in pool_totals.items():
        if pid is not None and pid in visible_pool_ids and p_agg.total_tokens > 0:
            linked_pool_ids.add(pid)

    full_pool_totals: dict[int, _AggTotals] = {pid: _AggTotals() for pid in linked_pool_ids}
    full_pool_user_totals: dict[int, dict[int | None, _AggTotals]] = defaultdict(lambda: defaultdict(_AggTotals))
    full_pool_participants: dict[int, set[int | None]] = {pid: set() for pid in linked_pool_ids}

    if linked_pool_ids:
        all_users_map = {int(u["id"]): u for u in conn.execute("SELECT id, name, color, is_hidden FROM users").fetchall()}
        visible_uids_for_pool = {uid for uid, u in all_users_map.items() if not bool(u["is_hidden"])}
        visible_uids_for_pool.add(user_id)
        all_devs_for_pool = conn.execute(
            "SELECT device_id, user_id, observed_account_id, manual_account_id FROM devices"
        ).fetchall()
        pool_allowed_devs: list[str] = []
        pool_dev_to_uid: dict[str, int | None] = {}
        for d in all_devs_for_pool:
            du = int(d["user_id"]) if d["user_id"] is not None else None
            if du is not None and du not in visible_uids_for_pool:
                continue
            did = str(d["device_id"])
            pool_allowed_devs.append(did)
            pool_dev_to_uid[did] = du
            eff_aid = _effective_account_id(d)
            acc = account_by_id.get(eff_aid) if eff_aid else None
            raw_pid = int(acc["pool_id"]) if (acc is not None and acc["pool_id"] is not None) else None
            if du is not None and raw_pid is not None and raw_pid in linked_pool_ids:
                full_pool_participants[raw_pid].add(du)
        for acc in account_by_id.values():
            duid = int(acc["default_user_id"]) if acc["default_user_id"] is not None else None
            raw_pid = int(acc["pool_id"]) if acc["pool_id"] is not None else None
            if duid is not None and duid in visible_uids_for_pool and raw_pid is not None and raw_pid in linked_pool_ids:
                full_pool_participants[raw_pid].add(duid)

        linked_pool_acc_ids = [
            aid
            for aid, acc in account_by_id.items()
            if acc["pool_id"] is not None and int(acc["pool_id"]) in linked_pool_ids
        ]
        if pool_allowed_devs and linked_pool_acc_ids:
            p_usage_rows, _ = _fetch_ledger_rows(
                conn,
                range_spec=range_spec,
                allowed_devices=pool_allowed_devs,
                source_filter=source_filter,
                filter_account_ids=linked_pool_acc_ids,
            )
            for r in p_usage_rows:
                did = str(r["device_id"])
                aid = int(r["account_id"])
                acc = account_by_id.get(aid)
                if acc is None or acc["pool_id"] is None:
                    continue
                pid = int(acc["pool_id"])
                if pid not in linked_pool_ids:
                    continue
                du = pool_dev_to_uid[did]
                inp, outp, cache, tot, resp, tools = (
                    int(r["inp"]), int(r["outp"]), int(r["cache"]),
                    int(r["tot"]), int(r["resp"]), int(r["tools"]),
                )
                full_pool_totals[pid].add_usage(inp, outp, cache, tot, resp, tools)
                full_pool_user_totals[pid][du].add_usage(inp, outp, cache, tot, resp, tools)
                if tot > 0:
                    full_pool_participants[pid].add(du)

    user_costs_by_currency: dict[str, float] = defaultdict(float)
    pool_breakdown = []
    for pid in sorted(linked_pool_ids):
        prow = pool_by_id[pid]
        p_agg = pool_totals.get(pid, _AggTotals())
        pool_tot = full_pool_totals[pid].total_tokens
        split_mode = str(prow["cost_split_mode"] or "total_tokens")
        weights = {
            uid_k: agg_k.weight(split_mode)
            for uid_k, agg_k in full_pool_user_totals[pid].items()
            if agg_k.total_tokens > 0
        }
        tot_w = sum(weights.values())
        pool_share = round(p_agg.total_tokens / pool_tot, 6) if pool_tot > 0 else 0.0
        pool_cost_share = (
            round(p_agg.weight(split_mode) / tot_w, 6)
            if (tot_w > 0 and p_agg.total_tokens > 0)
            else 0.0
        )
        share_of_user = round(p_agg.total_tokens / overall.total_tokens, 6) if overall.total_tokens > 0 else 0.0
        m_cost = float(prow["monthly_cost"]) if prow["monthly_cost"] is not None else None
        curr = str(prow["cost_currency"])
        est_cost: float | None = None
        if m_cost is not None and m_cost > 0 and pool_tot > 0:
            cmap = _distribute_cost(m_cost, weights)
            est_cost = cmap.get(user_id, 0.0)
            if est_cost > 0:
                user_costs_by_currency[curr] = round(user_costs_by_currency[curr] + est_cost, 2)

        p_accounts = [
            acc for acc in account_by_id.values()
            if acc["pool_id"] is not None and int(acc["pool_id"]) == pid
        ]
        p_live_quota = _select_pool_live_quota(p_accounts, current=current, tz=tz, is_admin=is_admin)
        p_weekly_quota = _build_pool_weekly_breakdown(
            conn,
            pool_row=prow,
            pool_account_ids=[int(a["id"]) for a in p_accounts],
            live_quota=p_live_quota,
            allowed_devices=pool_allowed_devs,
            device_to_user_id=pool_dev_to_uid,
            user_by_id=all_users_map,
            participant_user_ids={uid_k for uid_k in full_pool_participants[pid] if uid_k is not None},
            viewer_user_id=None,
            source_filter="all",
            current=current,
            tz=tz,
        )
        weekly_fields = _extract_user_weekly_quota_fields(p_weekly_quota, user_id)

        pool_breakdown.append(
            {
                "pool_id": pid,
                "pool_name": str(prow["name"]),
                "pool_color": str(prow["color"]),
                "plan_type": str(prow["plan_type"]),
                "total_tokens": p_agg.total_tokens,
                "pool_total_tokens": pool_tot,
                "share": pool_share,
                "pool_share": pool_share,
                "pool_cost_share": pool_cost_share,
                "share_of_user": share_of_user,
                **weekly_fields,
                "estimated_cost": est_cost,
                "cost_currency": curr,
                "cost_split_mode": split_mode,
                "pool_monthly_cost": m_cost,
                "pool_member_count": len(full_pool_participants[pid]),
                "usage": p_agg.to_dict(),
            }
        )

    unassigned_agg = pool_totals.get(None, _AggTotals())
    if unassigned_agg.total_tokens > 0:
        share_of_user = round(unassigned_agg.total_tokens / overall.total_tokens, 6) if overall.total_tokens > 0 else 0.0
        pool_breakdown.append(
            {
                "pool_id": None,
                "pool_name": "待归池 / 未识别账号",
                "pool_color": "amber",
                "plan_type": None,
                "total_tokens": unassigned_agg.total_tokens,
                "pool_total_tokens": unassigned_agg.total_tokens,
                "share": share_of_user,
                "pool_share": share_of_user,
                "pool_cost_share": share_of_user,
                "share_of_user": share_of_user,
                "weekly_by_family": [],
                "weekly_quota_share": None,
                "pool_weekly_used_fraction": None,
                "pool_weekly_remaining_fraction": None,
                "estimated_cost": None,
                "cost_currency": str(settings_row["cost_currency"]),
                "cost_split_mode": str(settings_row["cost_split_mode"] or "total_tokens"),
                "pool_monthly_cost": None,
                "pool_member_count": 0,
                "usage": unassigned_agg.to_dict(),
            }
        )
    pool_breakdown.sort(key=lambda x: (x["pool_id"] is None, -x["pool_share"], -x["usage"]["total_tokens"], x["pool_name"]))

    account_breakdown = []
    for aid, a_agg in account_totals.items():
        if a_agg.total_tokens <= 0:
            continue
        acc = account_by_id.get(aid) if aid > 0 else None
        raw_pid = int(acc["pool_id"]) if (acc is not None and acc["pool_id"] is not None) else None
        pid = raw_pid if (raw_pid is not None and raw_pid in visible_pool_ids) else None
        prow = pool_by_id.get(pid) if pid is not None else None
        raw_email = str(acc["email"]) if acc is not None else None
        account_breakdown.append(
            {
                "account_id": aid,
                "email": raw_email if is_admin else mask_email(raw_email),
                "display_name": _account_display_name(acc, is_admin=is_admin) if acc is not None else "未观测账号",
                "role": str(acc["role"]) if acc is not None else "unknown",
                "detected_tier_name": acc["detected_tier_name"] if acc is not None else None,
                "pool_id": pid,
                "pool_name": str(prow["name"]) if prow is not None else None,
                "share": round(a_agg.total_tokens / overall.total_tokens, 6) if overall.total_tokens > 0 else 0.0,
                "usage": a_agg.to_dict(),
            }
        )
    account_breakdown.sort(key=lambda x: (-x["usage"]["total_tokens"], x["display_name"]))

    models_list = [
        {
            "model": entry["model"],
            "display_name": entry["display_name"],
            "share": round(entry["agg"].total_tokens / overall.total_tokens, 6) if overall.total_tokens > 0 else 0.0,
            **entry["agg"].to_dict(),
        }
        for entry in model_totals.values()
    ]
    models_list.sort(key=lambda x: (-x["total_tokens"], x["display_name"]))

    sources_list = [
        {
            "source": src,
            "share": round(agg.total_tokens / overall.total_tokens, 6) if overall.total_tokens > 0 else 0.0,
            **agg.to_dict(),
        }
        for src, agg in source_totals.items()
    ]
    sources_list.sort(key=lambda x: (-x["total_tokens"], x["source"]))

    series = _build_series(
        conn,
        range_spec=range_spec,
        source_filter=source_filter,
        allowed_devices=allowed_devices,
        device_to_user_key=device_to_user_key,
        account_to_pool_key=account_to_pool_key,
        filter_account_ids=None,
        now=current,
        tz=tz,
    )

    # Keep account_count consistent with overview (union of accounts used in range and current device accounts).
    known_user_account_ids: set[int] = {aid for aid, a_agg in account_totals.items() if aid > 0 and a_agg.total_tokens > 0}
    for d in u_devices:
        eff_aid = _effective_account_id(d)
        if eff_aid:
            known_user_account_ids.add(eff_aid)

    user_info = {
        "id": int(urow["id"]),
        "name": str(urow["name"]),
        "color": str(urow["color"]),
        "note": urow["note"],
        "is_hidden": bool(urow["is_hidden"]),
        "account_count": len(known_user_account_ids),
        "subscribed_pool_count": len(linked_pool_ids),
        "estimated_costs_by_currency": {k: round(v, 2) for k, v in sorted(user_costs_by_currency.items()) if v > 0},
        "daily_token_limit": urow["daily_token_limit"],
        "monthly_token_limit": urow["monthly_token_limit"],
        "daily_quota": _quota_status(today_tokens, daily_limit),
        "monthly_quota": _quota_status(month_tokens, monthly_limit),
    }

    return {
        "user": user_info,
        "member": user_info,
        "range": _range_payload(range_key, range_spec),
        "source": source_filter,
        "overall": overall.to_dict(),
        "series": series,
        "pools": pool_breakdown,
        "accounts": account_breakdown,
        "devices": devices_list,
        "models": models_list,
        "sources": sources_list,
    }


def build_pool_detail(
    conn: sqlite3.Connection,
    *,
    pool_id: int,
    range_key: str,
    source_filter: str,
    from_date: str | None,
    to_date: str | None,
    is_admin: bool,
    tz: ZoneInfo,
    now: datetime | None = None,
    viewer_user_id: int | None = None,
) -> dict[str, Any] | None:
    if range_key not in VALID_RANGES:
        raise ValueError(f"unsupported range: {range_key}")
    if source_filter not in VALID_SOURCES:
        raise ValueError(f"unsupported source: {source_filter}")

    prow = conn.execute("SELECT * FROM subscription_pools WHERE id = ?", (pool_id,)).fetchone()
    if prow is None:
        return None
    if bool(prow["is_hidden"]) and not is_admin:
        return None

    current = (now or datetime.now(tz)).astimezone(tz)
    today = current.date()
    today_str = today.isoformat()
    week_start_str = _week_start(today).isoformat()
    month_start_str = today.replace(day=1).isoformat()
    five_h_slot_keys = [dt.isoformat(timespec="seconds") for dt in _five_hour_slot_keys(current)]

    settings_row = get_app_settings(conn)
    online_minutes = int(settings_row["online_threshold_minutes"] or 15)
    online_cutoff = current - timedelta(minutes=online_minutes)

    user_by_id = {int(u["id"]): u for u in conn.execute("SELECT * FROM users").fetchall()}
    # Match build_overview: hidden users are always excluded from pool totals so overview & drawer stay identical.
    visible_user_ids = {uid for uid, u in user_by_id.items() if not bool(u["is_hidden"])}
    pool_by_id = {int(p["id"]): p for p in conn.execute("SELECT * FROM subscription_pools").fetchall()}

    all_accounts_rows = conn.execute(
        f"""
        SELECT {_ACCOUNT_BASE_COLS},
               CASE WHEN pool_id = ? THEN last_quota_json ELSE NULL END AS last_quota_json
        FROM accounts
        ORDER BY id ASC
        """,
        (pool_id,),
    ).fetchall()
    all_accounts_map = {int(a["id"]): a for a in all_accounts_rows}
    pool_accounts = [a for a in all_accounts_rows if a["pool_id"] is not None and int(a["pool_id"]) == pool_id]
    account_by_id = {int(a["id"]): a for a in pool_accounts}
    pool_account_ids = list(account_by_id.keys())
    account_to_pool_key = {aid: str(pool_id) for aid in pool_account_ids}

    all_devices = conn.execute(
        f"SELECT {_DEVICE_DISPLAY_COLS} FROM devices ORDER BY last_received_at DESC"
    ).fetchall()
    visible_devices = [
        d for d in all_devices
        if d["user_id"] is None or int(d["user_id"]) in visible_user_ids
    ]
    device_by_id = {str(d["device_id"]): d for d in visible_devices}
    allowed_devices = list(device_by_id.keys())
    device_to_user_id = {
        str(d["device_id"]): (int(d["user_id"]) if d["user_id"] is not None else None)
        for d in visible_devices
    }
    device_to_user_key = {
        did: (str(uid) if uid is not None else "unassigned")
        for did, uid in device_to_user_id.items()
    }
    range_spec = _resolve_range_spec(
        conn,
        range_key=range_key,
        from_date=from_date,
        to_date=to_date,
        current=current,
        tz=tz,
        allowed_devices=allowed_devices,
        filter_account_ids=pool_account_ids,
    )

    usage_rows, prompt_rows = _fetch_ledger_rows(
        conn,
        range_spec=range_spec,
        allowed_devices=allowed_devices,
        source_filter=source_filter,
        filter_account_ids=pool_account_ids,
    )

    overall = _AggTotals()
    account_totals: dict[int, _AggTotals] = {aid: _AggTotals() for aid in pool_account_ids}
    user_totals: dict[int | None, _AggTotals] = defaultdict(_AggTotals)
    device_totals: dict[str, _AggTotals] = defaultdict(_AggTotals)
    model_totals: dict[str, dict[str, Any]] = {}
    source_totals: dict[str, _AggTotals] = {}

    for r in usage_rows:
        did = str(r["device_id"])
        aid = int(r["account_id"])
        uid = device_to_user_id[did]
        src = str(r["source"])
        mkey = str(r["model_key"])
        inp, outp, cache, tot, resp, tools = (
            int(r["inp"]), int(r["outp"]), int(r["cache"]),
            int(r["tot"]), int(r["resp"]), int(r["tools"]),
        )
        overall.add_usage(inp, outp, cache, tot, resp, tools)
        account_totals[aid].add_usage(inp, outp, cache, tot, resp, tools)
        user_totals[uid].add_usage(inp, outp, cache, tot, resp, tools)
        device_totals[did].add_usage(inp, outp, cache, tot, resp, tools)
        source_totals.setdefault(src, _AggTotals()).add_usage(inp, outp, cache, tot, resp, tools)
        if mkey not in model_totals:
            model_totals[mkey] = {"model": r["model"], "display_name": str(r["display_name"]), "agg": _AggTotals()}
        model_totals[mkey]["agg"].add_usage(inp, outp, cache, tot, resp, tools)

    for r in prompt_rows:
        did = str(r["device_id"])
        aid = int(r["account_id"])
        uid = device_to_user_id[did]
        src = str(r["source"])
        prompts = int(r["prompts"])
        overall.user_prompts += prompts
        account_totals[aid].user_prompts += prompts
        user_totals[uid].user_prompts += prompts
        device_totals[did].user_prompts += prompts
        source_totals.setdefault(src, _AggTotals()).user_prompts += prompts

    # Fixed 5h / week / month counters for this pool
    tokens_5h = 0
    tokens_week = 0
    tokens_month = 0
    acc_5h: dict[int, int] = defaultdict(int)
    acc_week: dict[int, int] = defaultdict(int)
    if allowed_devices and pool_account_ids:
        dev_ph = ",".join("?" for _ in allowed_devices)
        acc_ph = ",".join("?" for _ in pool_account_ids)
        slot_ph = ",".join("?" for _ in five_h_slot_keys)

        for r in conn.execute(
            f"""
            SELECT account_id, SUM(total_tokens) AS tot
            FROM account_usage_hourly
            WHERE bucket_start IN ({slot_ph}) AND device_id IN ({dev_ph}) AND account_id IN ({acc_ph})
            GROUP BY account_id
            """,
            [*five_h_slot_keys, *allowed_devices, *pool_account_ids],
        ).fetchall():
            val = int(r["tot"] or 0)
            acc_5h[int(r["account_id"])] += val
            tokens_5h += val

        min_start = min(week_start_str, month_start_str)
        for r in conn.execute(
            f"""
            SELECT account_id,
                   SUM(CASE WHEN date >= ? THEN total_tokens ELSE 0 END) AS week_tot,
                   SUM(CASE WHEN date >= ? THEN total_tokens ELSE 0 END) AS month_tot
            FROM account_usage_daily
            WHERE date >= ? AND date <= ? AND device_id IN ({dev_ph}) AND account_id IN ({acc_ph})
            GROUP BY account_id
            """,
            [week_start_str, month_start_str, min_start, today_str, *allowed_devices, *pool_account_ids],
        ).fetchall():
            w = int(r["week_tot"] or 0)
            m = int(r["month_tot"] or 0)
            acc_week[int(r["account_id"])] += w
            tokens_week += w
            tokens_month += m

    # Per-user AA cost distribution for this pool
    plan_type = str(prow["plan_type"])
    monthly_cost = float(prow["monthly_cost"]) if prow["monthly_cost"] is not None else None
    cost_split_mode = str(prow["cost_split_mode"] or "total_tokens")
    weights = {uid: agg.weight(cost_split_mode) for uid, agg in user_totals.items() if agg.total_tokens > 0}
    total_pool_weight = sum(weights.values())
    cost_map: dict[int | None, float] = {}
    if monthly_cost is not None and monthly_cost > 0:
        cost_map = _distribute_cost(monthly_cost, weights)

    # Devices & bound visible participants associated with this pool
    related_device_ids: set[str] = {did for did, agg in device_totals.items() if agg.total_tokens > 0}
    devs_by_acc: dict[int, list[sqlite3.Row]] = defaultdict(list)
    bound_participant_uids: set[int] = set()
    for d in visible_devices:
        eff_aid = _effective_account_id(d)
        if eff_aid in account_by_id:
            related_device_ids.add(str(d["device_id"]))
            devs_by_acc[eff_aid].append(d)
            if d["user_id"] is not None and int(d["user_id"]) in visible_user_ids:
                bound_participant_uids.add(int(d["user_id"]))
    for a in pool_accounts:
        duid = int(a["default_user_id"]) if a["default_user_id"] is not None else None
        if duid is not None and duid in visible_user_ids:
            bound_participant_uids.add(duid)
    for uid, agg in user_totals.items():
        if uid is not None and uid in visible_user_ids and agg.total_tokens > 0:
            bound_participant_uids.add(uid)

    participant_uids: list[int | None] = sorted(bound_participant_uids)
    if user_totals[None].total_tokens > 0:
        participant_uids.append(None)

    user_breakdown = []
    for uid in participant_uids:
        agg = user_totals.get(uid, _AggTotals())
        urow = user_by_id.get(uid) if uid is not None else None
        u_cost_share = (
            round(agg.weight(cost_split_mode) / total_pool_weight, 6)
            if (total_pool_weight > 0 and agg.total_tokens > 0)
            else 0.0
        )
        user_breakdown.append(
            {
                "user_id": uid,
                "user_name": str(urow["name"]) if urow is not None else "待分配设备",
                "user_color": str(urow["color"]) if urow is not None else "amber",
                "share": round(agg.total_tokens / overall.total_tokens, 6) if overall.total_tokens > 0 else 0.0,
                "cost_share": u_cost_share,
                "estimated_cost": cost_map.get(uid) if overall.total_tokens > 0 else None,
                "usage": agg.to_dict(),
            }
        )
    user_breakdown.sort(key=lambda x: (-x["usage"]["total_tokens"], x["user_name"]))

    devices_list = [
        _format_device_item(
            device_by_id[did],
            usage=device_totals.get(did, _AggTotals()),
            user_row=user_by_id.get(device_to_user_id[did]) if device_to_user_id[did] is not None else None,
            account_by_id=all_accounts_map,
            pool_by_id=pool_by_id,
            online_cutoff=online_cutoff,
            is_admin=is_admin,
            tz=tz,
        )
        for did in related_device_ids
        if did in device_by_id
    ]
    devices_list.sort(key=lambda x: (not x["is_online"], -x["usage"]["total_tokens"], x["display_name"]))

    account_items = []
    tier_mismatch_count = 0
    for a in pool_accounts:
        aid = int(a["id"])
        a_agg = account_totals[aid]
        a_devs = devs_by_acc.get(aid, [])
        raw_email = str(a["email"])
        inferred_plan = infer_account_plan_type(a["detected_tier_id"], a["detected_tier_name"])
        tier_mismatch = check_tier_mismatch(plan_type, a["detected_tier_id"], a["detected_tier_name"])
        if tier_mismatch:
            tier_mismatch_count += 1
        account_items.append(
            {
                "id": aid,
                "email": raw_email if is_admin else mask_email(raw_email),
                "label": a["label"],
                "account_name": a["account_name"],
                "display_name": _account_display_name(a, is_admin=is_admin),
                "role": str(a["role"]),
                "detected_tier_id": a["detected_tier_id"],
                "detected_tier_name": a["detected_tier_name"],
                "inferred_plan_type": inferred_plan,
                "tier_mismatch": tier_mismatch,
                "device_count": len(a_devs),
                "online_device_count": sum(
                    1 for d in a_devs
                    if (dt := _parse_iso(d["last_received_at"], tz)) is not None and dt >= online_cutoff
                ),
                "tokens_5h": acc_5h[aid],
                "tokens_week": acc_week[aid],
                "share": round(a_agg.total_tokens / overall.total_tokens, 6) if overall.total_tokens > 0 else 0.0,
                "live_quota": _parse_account_live_quota(a, current=current, tz=tz, is_admin=is_admin),
                "usage": a_agg.to_dict(),
            }
        )
    role_order = {"primary": 0, "family_member": 1, "standalone": 2, "unknown": 3}
    account_items.sort(key=lambda x: (role_order.get(x["role"], 9), -x["usage"]["total_tokens"], x["display_name"]))

    models_list = [
        {
            "model": entry["model"],
            "display_name": entry["display_name"],
            "share": round(entry["agg"].total_tokens / overall.total_tokens, 6) if overall.total_tokens > 0 else 0.0,
            **entry["agg"].to_dict(),
        }
        for entry in model_totals.values()
    ]
    models_list.sort(key=lambda x: (-x["total_tokens"], x["display_name"]))

    sources_list = [
        {
            "source": src,
            "share": round(agg.total_tokens / overall.total_tokens, 6) if overall.total_tokens > 0 else 0.0,
            **agg.to_dict(),
        }
        for src, agg in source_totals.items()
    ]
    sources_list.sort(key=lambda x: (-x["total_tokens"], x["source"]))

    series = _build_series(
        conn,
        range_spec=range_spec,
        source_filter=source_filter,
        allowed_devices=allowed_devices,
        device_to_user_key=device_to_user_key,
        account_to_pool_key=account_to_pool_key,
        filter_account_ids=pool_account_ids,
        now=current,
        tz=tz,
    )

    primary_acc_id = int(prow["primary_account_id"]) if prow["primary_account_id"] is not None else None
    primary_acc = account_by_id.get(primary_acc_id) if primary_acc_id is not None else None
    if primary_acc is not None and primary_acc["pool_id"] != pool_id:
        primary_acc = None
        primary_acc_id = None
    prim_email_raw = str(primary_acc["email"]) if primary_acc is not None else None

    detail_live_quota = _select_pool_live_quota(pool_accounts, current=current, tz=tz, is_admin=is_admin)
    detail_weekly_quota = _build_pool_weekly_breakdown(
        conn,
        pool_row=prow,
        pool_account_ids=pool_account_ids,
        live_quota=detail_live_quota,
        allowed_devices=allowed_devices,
        device_to_user_id=device_to_user_id,
        user_by_id=user_by_id,
        participant_user_ids=bound_participant_uids,
        viewer_user_id=viewer_user_id,
        source_filter="all",
        current=current,
        tz=tz,
    )

    return {
        "pool": {
            "id": pool_id,
            "name": str(prow["name"]),
            "plan_type": plan_type,
            "color": str(prow["color"]),
            "note": prow["note"],
            "is_hidden": bool(prow["is_hidden"]),
            "primary_account_id": primary_acc_id,
            "primary_account_email": prim_email_raw if is_admin else mask_email(prim_email_raw),
            "participant_count": len(user_breakdown),
            "active_participant_count": sum(1 for u in user_breakdown if u["usage"]["total_tokens"] > 0),
            "tier_mismatch_count": tier_mismatch_count,
            "monthly_cost": monthly_cost,
            "cost_currency": str(prow["cost_currency"]),
            "cost_split_mode": cost_split_mode,
            "window_5h_token_limit": prow["window_5h_token_limit"],
            "weekly_token_limit": prow["weekly_token_limit"],
            "monthly_token_limit": prow["monthly_token_limit"],
            "tokens_5h": tokens_5h,
            "tokens_week": tokens_week,
            "tokens_month": tokens_month,
            "quota_5h": _quota_status(tokens_5h, prow["window_5h_token_limit"]),
            "quota_weekly": _quota_status(tokens_week, prow["weekly_token_limit"]),
            "quota_monthly": _quota_status(tokens_month, prow["monthly_token_limit"]),
            "live_quota": detail_live_quota,
            "weekly_quota": detail_weekly_quota,
        },
        "range": {
            **_range_payload(range_key, range_spec),
        },
        "source": source_filter,
        "overall": overall.to_dict(),
        "series": series,
        "accounts": account_items,
        "user_breakdown": user_breakdown,
        "devices": devices_list,
        "models": models_list,
        "sources": sources_list,
    }


def _collect_user_linked_pool_ids(
    conn: sqlite3.Connection,
    *,
    user_id: int,
    visible_pool_ids: set[int],
    account_by_id: dict[int, sqlite3.Row],
    user_devices: list[sqlite3.Row],
) -> set[int]:
    """
    Collect all visible subscription pools a user participates in:
      1) Pools of accounts currently active on the user's devices
      2) Pools of accounts whose default_user_id == user_id
      3) Pools of accounts where the user's devices have any recorded ledger usage
    """
    linked: set[int] = set()
    for d in user_devices:
        eff_aid = _effective_account_id(d)
        acc = account_by_id.get(eff_aid) if eff_aid else None
        raw_pid = int(acc["pool_id"]) if (acc is not None and acc["pool_id"] is not None) else None
        if raw_pid is not None and raw_pid in visible_pool_ids:
            linked.add(raw_pid)
    for acc in account_by_id.values():
        duid = int(acc["default_user_id"]) if acc["default_user_id"] is not None else None
        raw_pid = int(acc["pool_id"]) if acc["pool_id"] is not None else None
        if duid == user_id and raw_pid is not None and raw_pid in visible_pool_ids:
            linked.add(raw_pid)

    dev_ids = [str(d["device_id"]) for d in user_devices]
    if dev_ids:
        dev_ph = ",".join("?" for _ in dev_ids)
        for table in ("account_usage_daily", "account_usage_hourly"):
            for r in conn.execute(
                f"SELECT DISTINCT account_id FROM {table} WHERE device_id IN ({dev_ph}) AND account_id > 0 AND total_tokens > 0",
                dev_ids,
            ).fetchall():
                acc = account_by_id.get(int(r["account_id"]))
                raw_pid = int(acc["pool_id"]) if (acc is not None and acc["pool_id"] is not None) else None
                if raw_pid is not None and raw_pid in visible_pool_ids:
                    linked.add(raw_pid)
    return linked


def user_participates_in_pool(conn: sqlite3.Connection, *, user_id: int, pool_id: int) -> bool:
    urow = conn.execute("SELECT id, is_hidden FROM users WHERE id = ?", (user_id,)).fetchone()
    if urow is None or bool(urow["is_hidden"]):
        return False
    prow = conn.execute("SELECT id, is_hidden FROM subscription_pools WHERE id = ?", (pool_id,)).fetchone()
    if prow is None or bool(prow["is_hidden"]):
        return False
    account_by_id = {
        int(a["id"]): a
        for a in conn.execute("SELECT id, pool_id, default_user_id FROM accounts").fetchall()
    }
    user_devices = conn.execute(
        "SELECT device_id, observed_account_id, manual_account_id FROM devices WHERE user_id = ?",
        (user_id,),
    ).fetchall()
    linked = _collect_user_linked_pool_ids(
        conn,
        user_id=user_id,
        visible_pool_ids={pool_id},
        account_by_id=account_by_id,
        user_devices=user_devices,
    )
    return pool_id in linked


def build_viewer_personal_dashboard(
    conn: sqlite3.Connection,
    *,
    user_id: int,
    range_key: str,
    source_filter: str,
    from_date: str | None,
    to_date: str | None,
    tz: ZoneInfo,
    now: datetime | None = None,
) -> dict[str, Any] | None:
    """
    Privacy-scoped personal dashboard for a regular viewer user:
      - Shows ONLY this user's own usage, own devices, own models
      - Shows ONLY subscription pools this user participates in
      - Inside each participated pool, shows who else shares the subscription and each participant's share %
      - Never exposes unrelated pools, other users' overall totals/devices, or unmasked emails
    """
    if range_key not in VALID_RANGES:
        raise ValueError(f"unsupported range: {range_key}")
    if source_filter not in VALID_SOURCES:
        raise ValueError(f"unsupported source: {source_filter}")

    urow = conn.execute("SELECT * FROM users WHERE id = ? AND is_hidden = 0", (user_id,)).fetchone()
    if urow is None:
        return None

    current = (now or datetime.now(tz)).astimezone(tz)
    today = current.date()
    today_str = today.isoformat()
    week_start_str = _week_start(today).isoformat()
    month_start_str = today.replace(day=1).isoformat()
    five_h_slot_keys = [dt.isoformat(timespec="seconds") for dt in _five_hour_slot_keys(current)]

    settings_row = get_app_settings(conn)
    online_minutes = int(settings_row["online_threshold_minutes"] or 15)
    online_cutoff = current - timedelta(minutes=online_minutes)

    all_users = conn.execute("SELECT * FROM users ORDER BY id ASC").fetchall()
    user_by_id = {int(u["id"]): u for u in all_users}
    visible_user_ids = {int(u["id"]) for u in all_users if not bool(u["is_hidden"])}

    all_pools = conn.execute("SELECT * FROM subscription_pools ORDER BY id ASC").fetchall()
    pool_by_id = {int(p["id"]): p for p in all_pools}
    visible_pool_ids = {int(p["id"]) for p in all_pools if not bool(p["is_hidden"])}

    all_accounts = conn.execute(f"SELECT {_ACCOUNT_QUOTA_COLS} FROM accounts ORDER BY id ASC").fetchall()
    account_by_id = {int(a["id"]): a for a in all_accounts}
    accounts_by_pool: dict[int, list[sqlite3.Row]] = defaultdict(list)
    account_to_pool_key: dict[int, str] = {0: "unassigned"}
    for acc in all_accounts:
        aid = int(acc["id"])
        pid = int(acc["pool_id"]) if acc["pool_id"] is not None else None
        if pid is not None and pid in visible_pool_ids:
            accounts_by_pool[pid].append(acc)
            account_to_pool_key[aid] = str(pid)
        else:
            account_to_pool_key[aid] = "unassigned"

    u_devices = conn.execute(
        f"SELECT {_DEVICE_DISPLAY_COLS} FROM devices WHERE user_id = ? ORDER BY last_received_at DESC",
        (user_id,),
    ).fetchall()
    my_device_ids = [str(d["device_id"]) for d in u_devices]
    my_dev_to_user_key = {did: str(user_id) for did in my_device_ids}
    range_spec = _resolve_range_spec(
        conn,
        range_key=range_key,
        from_date=from_date,
        to_date=to_date,
        current=current,
        tz=tz,
        allowed_devices=my_device_ids,
    )

    linked_pool_ids = _collect_user_linked_pool_ids(
        conn,
        user_id=user_id,
        visible_pool_ids=visible_pool_ids,
        account_by_id=account_by_id,
        user_devices=u_devices,
    )

    # 1. Compute this user's own usage, devices, models, sources, and personal series.
    my_usage_rows, my_prompt_rows = _fetch_ledger_rows(
        conn,
        range_spec=range_spec,
        allowed_devices=my_device_ids,
        source_filter=source_filter,
    )

    my_overall = _AggTotals()
    my_device_totals = {did: _AggTotals() for did in my_device_ids}
    my_pool_totals: dict[int | None, _AggTotals] = defaultdict(_AggTotals)
    my_model_totals: dict[str, dict[str, Any]] = {}
    my_source_totals: dict[str, _AggTotals] = {}

    for r in my_usage_rows:
        did = str(r["device_id"])
        aid = int(r["account_id"])
        src = str(r["source"])
        mkey = str(r["model_key"])
        inp, outp, cache, tot, resp, tools = (
            int(r["inp"]), int(r["outp"]), int(r["cache"]),
            int(r["tot"]), int(r["resp"]), int(r["tools"]),
        )
        acc = account_by_id.get(aid) if aid > 0 else None
        raw_pid = int(acc["pool_id"]) if (acc is not None and acc["pool_id"] is not None) else None
        pid = raw_pid if (raw_pid is not None and raw_pid in linked_pool_ids) else None

        my_overall.add_usage(inp, outp, cache, tot, resp, tools)
        my_device_totals[did].add_usage(inp, outp, cache, tot, resp, tools)
        my_pool_totals[pid].add_usage(inp, outp, cache, tot, resp, tools)
        my_source_totals.setdefault(src, _AggTotals()).add_usage(inp, outp, cache, tot, resp, tools)
        if mkey not in my_model_totals:
            my_model_totals[mkey] = {"model": r["model"], "display_name": str(r["display_name"]), "agg": _AggTotals()}
        my_model_totals[mkey]["agg"].add_usage(inp, outp, cache, tot, resp, tools)

    for r in my_prompt_rows:
        did = str(r["device_id"])
        aid = int(r["account_id"])
        src = str(r["source"])
        prompts = int(r["prompts"])
        acc = account_by_id.get(aid) if aid > 0 else None
        raw_pid = int(acc["pool_id"]) if (acc is not None and acc["pool_id"] is not None) else None
        pid = raw_pid if (raw_pid is not None and raw_pid in linked_pool_ids) else None

        my_overall.user_prompts += prompts
        my_device_totals[did].user_prompts += prompts
        my_pool_totals[pid].user_prompts += prompts
        my_source_totals.setdefault(src, _AggTotals()).user_prompts += prompts

    today_tokens = 0
    month_tokens = 0
    if my_device_ids:
        dev_ph = ",".join("?" for _ in my_device_ids)
        qrow = conn.execute(
            f"""
            SELECT SUM(CASE WHEN date = ? THEN total_tokens ELSE 0 END) AS today_tot,
                   SUM(total_tokens) AS month_tot
            FROM usage_daily
            WHERE date >= ? AND date <= ? AND device_id IN ({dev_ph})
            """,
            [today_str, month_start_str, today_str, *my_device_ids],
        ).fetchone()
        if qrow:
            today_tokens = int(qrow["today_tot"] or 0)
            month_tokens = int(qrow["month_tot"] or 0)

    daily_limit = (
        int(urow["daily_token_limit"])
        if urow["daily_token_limit"] is not None
        else (int(settings_row["daily_member_token_limit"]) if settings_row["daily_member_token_limit"] is not None else None)
    )
    monthly_limit = (
        int(urow["monthly_token_limit"])
        if urow["monthly_token_limit"] is not None
        else (int(settings_row["monthly_member_token_limit"]) if settings_row["monthly_member_token_limit"] is not None else None)
    )

    # 2. For each subscription pool this user participates in, compute full pool totals,
    #    co-sharers ("who else is sharing this subscription"), and exact % shares.
    pool_full_totals: dict[int, _AggTotals] = {pid: _AggTotals() for pid in linked_pool_ids}
    pool_user_totals: dict[int, dict[int | None, _AggTotals]] = defaultdict(lambda: defaultdict(_AggTotals))
    pool_participants: dict[int, set[int]] = {pid: {user_id} for pid in linked_pool_ids}
    pool_5h_tokens: dict[int, int] = defaultdict(int)
    pool_week_tokens: dict[int, int] = defaultdict(int)
    pool_month_tokens: dict[int, int] = defaultdict(int)
    pool_allowed_devs: list[str] = []
    pool_dev_to_uid: dict[str, int | None] = {}

    if linked_pool_ids:
        all_devs = conn.execute(
            "SELECT device_id, user_id, observed_account_id, manual_account_id FROM devices"
        ).fetchall()
        for d in all_devs:
            du = int(d["user_id"]) if d["user_id"] is not None else None
            if du is not None and du not in visible_user_ids:
                continue
            did = str(d["device_id"])
            pool_allowed_devs.append(did)
            pool_dev_to_uid[did] = du
            eff_aid = _effective_account_id(d)
            acc = account_by_id.get(eff_aid) if eff_aid else None
            raw_pid = int(acc["pool_id"]) if (acc is not None and acc["pool_id"] is not None) else None
            if du is not None and raw_pid is not None and raw_pid in linked_pool_ids:
                pool_participants[raw_pid].add(du)

        for acc in all_accounts:
            duid = int(acc["default_user_id"]) if acc["default_user_id"] is not None else None
            raw_pid = int(acc["pool_id"]) if acc["pool_id"] is not None else None
            if duid is not None and duid in visible_user_ids and raw_pid is not None and raw_pid in linked_pool_ids:
                pool_participants[raw_pid].add(duid)

        linked_pool_acc_ids = [
            int(a["id"])
            for pid in linked_pool_ids
            for a in accounts_by_pool.get(pid, [])
        ]

        if pool_allowed_devs and linked_pool_acc_ids:
            dev_ph = ",".join("?" for _ in pool_allowed_devs)
            acc_ph = ",".join("?" for _ in linked_pool_acc_ids)

            # Historical co-sharers who have ever used these pools (so co-sharers stay visible on quiet days).
            for r in conn.execute(
                f"""
                SELECT DISTINCT device_id, account_id
                FROM account_usage_daily
                WHERE device_id IN ({dev_ph}) AND account_id IN ({acc_ph}) AND total_tokens > 0
                """,
                [*pool_allowed_devs, *linked_pool_acc_ids],
            ).fetchall():
                du = pool_dev_to_uid.get(str(r["device_id"]))
                acc = account_by_id.get(int(r["account_id"]))
                raw_pid = int(acc["pool_id"]) if (acc is not None and acc["pool_id"] is not None) else None
                if du is not None and du in visible_user_ids and raw_pid is not None and raw_pid in linked_pool_ids:
                    pool_participants[raw_pid].add(du)

            p_usage_rows, p_prompt_rows = _fetch_ledger_rows(
                conn,
                range_spec=range_spec,
                allowed_devices=pool_allowed_devs,
                source_filter=source_filter,
                filter_account_ids=linked_pool_acc_ids,
            )
            for r in p_usage_rows:
                did = str(r["device_id"])
                aid = int(r["account_id"])
                acc = account_by_id.get(aid)
                if acc is None or acc["pool_id"] is None:
                    continue
                pid = int(acc["pool_id"])
                if pid not in linked_pool_ids:
                    continue
                du = pool_dev_to_uid[did]
                inp, outp, cache, tot, resp, tools = (
                    int(r["inp"]), int(r["outp"]), int(r["cache"]),
                    int(r["tot"]), int(r["resp"]), int(r["tools"]),
                )
                pool_full_totals[pid].add_usage(inp, outp, cache, tot, resp, tools)
                pool_user_totals[pid][du].add_usage(inp, outp, cache, tot, resp, tools)
                if du is not None and tot > 0:
                    pool_participants[pid].add(du)

            for r in p_prompt_rows:
                did = str(r["device_id"])
                aid = int(r["account_id"])
                acc = account_by_id.get(aid)
                if acc is None or acc["pool_id"] is None:
                    continue
                pid = int(acc["pool_id"])
                if pid not in linked_pool_ids:
                    continue
                du = pool_dev_to_uid[did]
                prompts = int(r["prompts"])
                pool_full_totals[pid].user_prompts += prompts
                pool_user_totals[pid][du].user_prompts += prompts

            # Fixed 5h / week / month totals for each participated pool.
            slot_ph = ",".join("?" for _ in five_h_slot_keys)
            for r in conn.execute(
                f"""
                SELECT account_id, SUM(total_tokens) AS tot
                FROM account_usage_hourly
                WHERE bucket_start IN ({slot_ph}) AND device_id IN ({dev_ph}) AND account_id IN ({acc_ph})
                GROUP BY account_id
                """,
                [*five_h_slot_keys, *pool_allowed_devs, *linked_pool_acc_ids],
            ).fetchall():
                acc = account_by_id.get(int(r["account_id"]))
                if acc is not None and acc["pool_id"] is not None:
                    pool_5h_tokens[int(acc["pool_id"])] += int(r["tot"] or 0)

            min_start = min(week_start_str, month_start_str)
            for r in conn.execute(
                f"""
                SELECT account_id,
                       SUM(CASE WHEN date >= ? THEN total_tokens ELSE 0 END) AS week_tot,
                       SUM(CASE WHEN date >= ? THEN total_tokens ELSE 0 END) AS month_tot
                FROM account_usage_daily
                WHERE date >= ? AND date <= ? AND device_id IN ({dev_ph}) AND account_id IN ({acc_ph})
                GROUP BY account_id
                """,
                [week_start_str, month_start_str, min_start, today_str, *pool_allowed_devs, *linked_pool_acc_ids],
            ).fetchall():
                acc = account_by_id.get(int(r["account_id"]))
                if acc is not None and acc["pool_id"] is not None:
                    pid = int(acc["pool_id"])
                    pool_week_tokens[pid] += int(r["week_tot"] or 0)
                    pool_month_tokens[pid] += int(r["month_tot"] or 0)

    my_costs_by_currency: dict[str, float] = defaultdict(float)
    subscriptions: list[dict[str, Any]] = []
    for pid in sorted(linked_pool_ids):
        prow = pool_by_id[pid]
        p_agg = pool_full_totals[pid]
        my_p_agg = pool_user_totals[pid].get(user_id, _AggTotals())
        split_mode = str(prow["cost_split_mode"] or "total_tokens")
        m_cost = float(prow["monthly_cost"]) if prow["monthly_cost"] is not None else None
        curr = str(prow["cost_currency"])

        weights = {
            uid_k: agg_k.weight(split_mode)
            for uid_k, agg_k in pool_user_totals[pid].items()
            if agg_k.total_tokens > 0
        }
        tot_w = sum(weights.values())
        cost_map = _distribute_cost(m_cost, weights) if (m_cost is not None and m_cost > 0 and p_agg.total_tokens > 0) else {}

        participant_uids: list[int | None] = sorted(pool_participants[pid])
        if pool_user_totals[pid][None].total_tokens > 0:
            participant_uids.append(None)

        participant_items = []
        for uid_k in participant_uids:
            agg_k = pool_user_totals[pid].get(uid_k, _AggTotals())
            row_k = user_by_id.get(uid_k) if uid_k is not None else None
            share_k = round(agg_k.total_tokens / p_agg.total_tokens, 6) if p_agg.total_tokens > 0 else 0.0
            cost_share_k = (
                round(agg_k.weight(split_mode) / tot_w, 6)
                if (tot_w > 0 and agg_k.total_tokens > 0)
                else 0.0
            )
            est_k = cost_map.get(uid_k) if (m_cost is not None and m_cost > 0 and p_agg.total_tokens > 0) else None
            participant_items.append(
                {
                    "user_id": uid_k,
                    "user_name": str(row_k["name"]) if row_k is not None else "待分配设备",
                    "user_color": str(row_k["color"]) if row_k is not None else "amber",
                    "is_self": uid_k == user_id,
                    "share": share_k,
                    "cost_share": cost_share_k,
                    "estimated_cost": est_k,
                    "usage": agg_k.to_dict(),
                }
            )
        participant_items.sort(key=lambda x: (-x["usage"]["total_tokens"], not x["is_self"], x["user_name"]))

        my_share = round(my_p_agg.total_tokens / p_agg.total_tokens, 6) if p_agg.total_tokens > 0 else 0.0
        my_cost_share = (
            round(my_p_agg.weight(split_mode) / tot_w, 6)
            if (tot_w > 0 and my_p_agg.total_tokens > 0)
            else 0.0
        )
        my_est_cost = cost_map.get(user_id, 0.0) if (m_cost is not None and m_cost > 0 and p_agg.total_tokens > 0) else None
        if my_est_cost is not None and my_est_cost > 0:
            my_costs_by_currency[curr] = round(my_costs_by_currency[curr] + my_est_cost, 2)

        sub_accounts = accounts_by_pool.get(pid, [])
        sub_live_quota = _select_pool_live_quota(
            sub_accounts,
            current=current,
            tz=tz,
            is_admin=False,
        )
        sub_weekly_quota = _build_pool_weekly_breakdown(
            conn,
            pool_row=prow,
            pool_account_ids=[int(a["id"]) for a in sub_accounts],
            live_quota=sub_live_quota,
            allowed_devices=pool_allowed_devs,
            device_to_user_id=pool_dev_to_uid,
            user_by_id=user_by_id,
            participant_user_ids=pool_participants[pid],
            viewer_user_id=user_id,
            source_filter="all",
            current=current,
            tz=tz,
        )

        subscriptions.append(
            {
                "pool_id": pid,
                "pool_name": str(prow["name"]),
                "pool_color": str(prow["color"]),
                "plan_type": str(prow["plan_type"]),
                "note": prow["note"],
                "participant_count": len(participant_items),
                "active_participant_count": sum(1 for item in participant_items if item["usage"]["total_tokens"] > 0),
                "monthly_cost": m_cost,
                "cost_currency": curr,
                "cost_split_mode": split_mode,
                "pool_total_tokens": p_agg.total_tokens,
                "pool_usage": p_agg.to_dict(),
                "tokens_5h": pool_5h_tokens[pid],
                "tokens_week": pool_week_tokens[pid],
                "tokens_month": pool_month_tokens[pid],
                "quota_5h": _quota_status(pool_5h_tokens[pid], prow["window_5h_token_limit"]),
                "quota_weekly": _quota_status(pool_week_tokens[pid], prow["weekly_token_limit"]),
                "quota_monthly": _quota_status(pool_month_tokens[pid], prow["monthly_token_limit"]),
                "live_quota": sub_live_quota,
                "weekly_quota": sub_weekly_quota,
                "my_usage": my_p_agg.to_dict(),
                "my_share": my_share,
                "my_cost_share": my_cost_share,
                "my_estimated_cost": my_est_cost,
                "participants": participant_items,
            }
        )
    subscriptions.sort(key=lambda s: (-s["my_usage"]["total_tokens"], -s["pool_total_tokens"], s["pool_name"]))

    my_devices = [
        _format_device_item(
            d,
            usage=my_device_totals[str(d["device_id"])],
            user_row=urow,
            account_by_id=account_by_id,
            pool_by_id=pool_by_id,
            online_cutoff=online_cutoff,
            is_admin=False,
            tz=tz,
        )
        for d in u_devices
    ]
    my_devices.sort(key=lambda x: (not x["is_online"], -x["usage"]["total_tokens"], x["display_name"]))

    my_models = [
        {
            "model": entry["model"],
            "display_name": entry["display_name"],
            "share": round(entry["agg"].total_tokens / my_overall.total_tokens, 6) if my_overall.total_tokens > 0 else 0.0,
            **entry["agg"].to_dict(),
        }
        for entry in my_model_totals.values()
    ]
    my_models.sort(key=lambda x: (-x["total_tokens"], x["display_name"]))

    my_sources = [
        {
            "source": src,
            "share": round(agg.total_tokens / my_overall.total_tokens, 6) if my_overall.total_tokens > 0 else 0.0,
            **agg.to_dict(),
        }
        for src, agg in my_source_totals.items()
    ]
    my_sources.sort(key=lambda x: (-x["total_tokens"], x["source"]))

    series = _build_series(
        conn,
        range_spec=range_spec,
        source_filter=source_filter,
        allowed_devices=my_device_ids,
        device_to_user_key=my_dev_to_user_key,
        account_to_pool_key=account_to_pool_key,
        filter_account_ids=None,
        now=current,
        tz=tz,
    )

    unassigned_agg = my_pool_totals.get(None, _AggTotals())
    unassigned_usage = unassigned_agg.to_dict() if unassigned_agg.total_tokens > 0 else None

    return {
        "generated_at": current.isoformat(timespec="seconds"),
        "timezone": str(tz),
        "group_name": str(settings_row["group_name"]),
        "range": {
            **_range_payload(range_key, range_spec),
        },
        "source": source_filter,
        "user": {
            "id": int(urow["id"]),
            "name": str(urow["name"]),
            "color": str(urow["color"]),
            "subscribed_pool_count": len(subscriptions),
            "device_count": len(my_devices),
            "online_device_count": sum(1 for d in my_devices if d["is_online"]),
            "estimated_costs_by_currency": {
                k: round(v, 2) for k, v in sorted(my_costs_by_currency.items()) if v > 0
            },
            "daily_quota": _quota_status(today_tokens, daily_limit),
            "monthly_quota": _quota_status(month_tokens, monthly_limit),
        },
        "overall": my_overall.to_dict(),
        "series": series,
        "subscriptions": subscriptions,
        "unassigned_usage": unassigned_usage,
        "devices": my_devices,
        "models": my_models,
        "sources": my_sources,
        "guard_summary": get_user_guard_summary(conn, user_id=user_id, tz=tz, now=current),
    }


def build_device_cycle_summary(
    conn: sqlite3.Connection,
    *,
    device_id: str,
    bound_user_id: int | None,
    tz: ZoneInfo,
    now: datetime | None = None,
) -> dict[str, Any] | None:
    """Build the privacy-scoped device payload consumed by the native client."""
    current = (now or datetime.now(tz)).astimezone(tz)
    device = conn.execute(
        f"SELECT {_DEVICE_DISPLAY_COLS} FROM devices WHERE device_id = ?",
        (device_id,),
    ).fetchone()
    if device is None:
        return None

    settings_row = get_app_settings(conn)
    all_users = conn.execute("SELECT * FROM users ORDER BY id ASC").fetchall()
    user_by_id = {int(row["id"]): row for row in all_users}
    visible_user_ids = {int(row["id"]) for row in all_users if not bool(row["is_hidden"])}
    all_pools = conn.execute("SELECT * FROM subscription_pools ORDER BY id ASC").fetchall()
    pool_by_id = {int(row["id"]): row for row in all_pools}
    visible_pool_ids = {int(row["id"]) for row in all_pools if not bool(row["is_hidden"])}
    account_rows = conn.execute(f"SELECT {_ACCOUNT_QUOTA_COLS} FROM accounts ORDER BY id ASC").fetchall()
    account_by_id = {int(row["id"]): row for row in account_rows}

    effective_account_id = _effective_account_id(device)
    effective_account = account_by_id.get(effective_account_id) if effective_account_id else None
    raw_default_pool_id = (
        int(effective_account["pool_id"])
        if effective_account is not None and effective_account["pool_id"] is not None
        else None
    )
    default_pool_id = raw_default_pool_id if raw_default_pool_id in visible_pool_ids else None

    current_user_id = int(device["user_id"]) if device["user_id"] is not None else None
    if current_user_id is None and effective_account is not None and effective_account["default_user_id"] is not None:
        current_user_id = int(effective_account["default_user_id"])
    current_user_row = user_by_id.get(current_user_id) if current_user_id in visible_user_ids else None

    visible_devices = [
        row for row in conn.execute(
            f"SELECT {_DEVICE_DISPLAY_COLS} FROM devices ORDER BY last_received_at DESC"
        ).fetchall()
        if row["user_id"] is None or int(row["user_id"]) in visible_user_ids
    ]
    allowed_devices = [str(row["device_id"]) for row in visible_devices]
    device_to_user_id = {
        str(row["device_id"]): (int(row["user_id"]) if row["user_id"] is not None else None)
        for row in visible_devices
    }

    if bound_user_id is not None:
        user_devices = [row for row in visible_devices if row["user_id"] is not None and int(row["user_id"]) == bound_user_id]
        account_map = {int(row["id"]): row for row in account_rows}
        pool_ids = _collect_user_linked_pool_ids(
            conn,
            user_id=bound_user_id,
            visible_pool_ids=visible_pool_ids,
            account_by_id=account_map,
            user_devices=user_devices,
        )
    else:
        # A group token can switch among every visible pool. The current device
        # pool remains marked by default_pool_id when one exists.
        pool_ids = set(visible_pool_ids)

    pool_items: list[dict[str, Any]] = []
    for pool_id in sorted(pool_ids):
        pool_row = pool_by_id.get(pool_id)
        if pool_row is None or bool(pool_row["is_hidden"]):
            continue
        pool_accounts = [row for row in account_rows if row["pool_id"] is not None and int(row["pool_id"]) == pool_id]
        pool_account_ids = [int(row["id"]) for row in pool_accounts]
        pool_participant_ids: set[int] = set()
        for row in visible_devices:
            effective_id = _effective_account_id(row)
            account = account_by_id.get(effective_id) if effective_id else None
            if account is not None and account["pool_id"] is not None and int(account["pool_id"]) == pool_id:
                if row["user_id"] is not None and int(row["user_id"]) in visible_user_ids:
                    pool_participant_ids.add(int(row["user_id"]))
        for account in pool_accounts:
            if account["default_user_id"] is not None and int(account["default_user_id"]) in visible_user_ids:
                pool_participant_ids.add(int(account["default_user_id"]))

        live_quota = _select_pool_live_quota(pool_accounts, current=current, tz=tz, is_admin=False)
        weekly = _build_pool_weekly_breakdown(
            conn,
            pool_row=pool_row,
            pool_account_ids=pool_account_ids,
            live_quota=live_quota,
            allowed_devices=allowed_devices,
            device_to_user_id=device_to_user_id,
            user_by_id=user_by_id,
            participant_user_ids=pool_participant_ids,
            viewer_user_id=current_user_id,
            source_filter="all",
            current=current,
            tz=tz,
        )
        reset_candidates = [
            int(bucket["reset_in_seconds"])
            for bucket in weekly.get("buckets") or []
            if not bucket.get("is_expired") and bucket.get("reset_in_seconds") is not None
        ]
        if not reset_candidates and weekly.get("cycle_reset_at"):
            reset_dt = _parse_iso(str(weekly["cycle_reset_at"]), tz)
            if reset_dt is not None:
                reset_candidates = [max(0, int((reset_dt - current).total_seconds()))]

        participants = [
            {
                "user_id": item["user_id"],
                "user_name": item["user_name"],
                "user_color": item["user_color"],
                "is_self": item["is_self"],
                "cycle_tokens": item["cycle_tokens"],
                "cycle_api_cost_usd": item["cycle_api_cost_usd"],
                "by_family": item["by_family"],
                "share_of_used": item["share_of_used"],
                "share_of_weekly_quota": item["share_of_weekly_quota"],
            }
            for item in weekly.get("participants") or []
        ]
        pool_items.append(
            {
                "pool_id": pool_id,
                "pool_name": str(pool_row["name"]),
                "pool_color": str(pool_row["color"]),
                "plan_type": str(pool_row["plan_type"]),
                "is_current_device_pool": pool_id == default_pool_id,
                "has_weekly_quota": bool(weekly.get("has_weekly_quota")),
                "cycle_source": weekly.get("cycle_source"),
                "cycle_start": weekly.get("cycle_start"),
                "cycle_end": weekly.get("cycle_end"),
                "cycle_reset_at": weekly.get("cycle_reset_at"),
                "reset_in_seconds": min(reset_candidates) if reset_candidates else None,
                "cycle_total_tokens": int(weekly.get("cycle_total_tokens") or 0),
                "cycle_api_cost_usd": weekly["cycle_api_cost_usd"],
                "estimated_full_week_tokens": weekly["estimated_full_week_tokens"],
                "estimated_full_week_api_cost_usd": weekly["estimated_full_week_api_cost_usd"],
                "is_partial_estimate": weekly["is_partial_estimate"],
                "low_confidence": weekly["low_confidence"],
                "overall_used_fraction": weekly.get("overall_used_fraction"),
                "overall_remaining_fraction": weekly.get("overall_remaining_fraction"),
                "observed_at": weekly.get("observed_at"),
                "participant_count": len(participants),
                "buckets": weekly.get("buckets") or [],
                "participants": participants,
            }
        )

    fallback_group: dict[str, Any] | None = None
    if bound_user_id is None and not visible_pool_ids:
        overview = build_overview(
            conn,
            range_key="cycle",
            source_filter="all",
            from_date=None,
            to_date=None,
            is_admin=True,
            tz=tz,
            now=current,
        )
        fallback_participants = [
            {
                "user_id": item["id"],
                "user_name": item["name"],
                "user_color": item["color"],
                "is_self": current_user_id is not None and item["id"] == current_user_id,
                "cycle_tokens": int(item["usage"]["total_tokens"]),
                "share_of_weekly_quota": None,
            }
            for item in overview.get("users") or []
        ]
        unassigned = overview.get("unassigned_devices") or {}
        unassigned_usage = (unassigned.get("usage") or {}).get("total_tokens", 0)
        if int(unassigned_usage or 0) > 0:
            fallback_participants.append(
                {
                    "user_id": None,
                    "user_name": "待分配设备",
                    "user_color": "slate",
                    "is_self": False,
                    "cycle_tokens": int(unassigned_usage),
                    "share_of_weekly_quota": None,
                }
            )
        fallback_total = int(overview["overall"]["total_tokens"] or 0)
        for item in fallback_participants:
            item["share_of_used"] = (
                round(item["cycle_tokens"] / fallback_total, 6)
                if fallback_total > 0 else 0.0
            )
        positive_indexes = [
            index for index, item in enumerate(fallback_participants)
            if item["cycle_tokens"] > 0
        ]
        if fallback_total > 0 and positive_indexes:
            residual = round(
                1.0 - sum(item["share_of_used"] for item in fallback_participants),
                6,
            )
            fallback_participants[positive_indexes[-1]]["share_of_used"] = round(
                fallback_participants[positive_indexes[-1]]["share_of_used"] + residual,
                6,
            )
        fallback_group = {
            "cycle_start": overview["range"].get("cycle_start"),
            "cycle_end": overview["range"].get("to"),
            "cycle_reset_at": overview["range"].get("cycle_reset_at"),
            "cycle_source": overview["range"].get("cycle_source"),
            "cycle_total_tokens": overview["overall"]["total_tokens"],
            "participant_count": len(fallback_participants),
            "participants": fallback_participants,
        }

    return {
        "ok": True,
        "schema_version": 1,
        "generated_at": current.isoformat(timespec="seconds"),
        "timezone": str(tz),
        "group_name": str(settings_row["group_name"]),
        "device_id": device_id,
        "current_user_id": current_user_id,
        "current_user_name": str(current_user_row["name"]) if current_user_row is not None else None,
        "default_pool_id": default_pool_id,
        "can_switch_pools": len(pool_items) > 1,
        "pools": pool_items,
        "fallback_group": fallback_group,
    }


# Compatibility alias for callers still importing build_member_detail
def build_member_detail(
    conn: sqlite3.Connection,
    *,
    member_id: int,
    range_key: str,
    source_filter: str,
    from_date: str | None,
    to_date: str | None,
    is_admin: bool,
    tz: ZoneInfo,
    now: datetime | None = None,
) -> dict[str, Any] | None:
    return build_user_detail(
        conn,
        user_id=member_id,
        range_key=range_key,
        source_filter=source_filter,
        from_date=from_date,
        to_date=to_date,
        is_admin=is_admin,
        tz=tz,
        now=now,
    )
