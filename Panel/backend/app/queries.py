from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta
import json
import sqlite3
from typing import Any
from zoneinfo import ZoneInfo

from app.db import get_app_settings
from app.security import mask_email


VALID_RANGES = ("5h", "today", "week", "7d", "30d", "month", "all", "custom")
VALID_SOURCES = ("all", "App", "CLI")
MAX_CUSTOM_RANGE_DAYS = 366


def _cache_share(input_tokens: int, cache_read_tokens: int) -> float | None:
    denom = input_tokens + cache_read_tokens
    if denom <= 0:
        return None
    return cache_read_tokens / denom


def _weighted_usage(input_tokens: int, output_tokens: int, cache_read_tokens: int) -> float:
    # Reflects typical LLM billing ratios: input=1x, output=4x, cache_read=0.1x.
    return float(input_tokens) + 4.0 * float(output_tokens) + 0.1 * float(cache_read_tokens)


def _distribute_cost(total_cost: float, weights: dict[Any, float]) -> dict[Any, float]:
    """Largest-remainder cent distribution so shares sum exactly to total_cost."""
    positive_sum = sum(w for w in weights.values() if w > 0)
    if total_cost <= 0 or positive_sum <= 0:
        return {key: 0.0 for key in weights}

    total_cents = round(total_cost * 100)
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

    return {key: round(cents / 100.0, 2) for key, cents in floored.items()}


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
    if not ts:
        return None
    try:
        dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=tz)
    return dt.astimezone(tz)


def _week_start(d: date) -> date:
    return d - timedelta(days=d.weekday())


def _five_hour_slot_keys(current: datetime) -> list[datetime]:
    current_hour = current.replace(minute=0, second=0, microsecond=0)
    return [current_hour - timedelta(hours=offset) for offset in range(4, -1, -1)]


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
        if not isinstance(frac, (int, float)) or isinstance(frac, bool):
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
    raw_email = str(acc["email"])
    return {
        "observed_at": observed_at or None,
        "age_seconds": age_seconds,
        "observed_from_account_id": int(acc["id"]),
        "observed_from_email": raw_email if is_admin else mask_email(raw_email),
        "observed_from_device_id": acc["quota_observed_device_id"],
        "buckets": buckets,
        "mismatch_warning": False,
    }


def _select_pool_live_quota(
    pool_accounts: list[sqlite3.Row],
    *,
    current: datetime,
    tz: ZoneInfo,
    is_admin: bool,
) -> dict[str, Any] | None:
    parsed_list: list[tuple[datetime, dict[str, Any]]] = []
    for acc in pool_accounts:
        snap = _parse_account_live_quota(acc, current=current, tz=tz, is_admin=is_admin)
        if snap is None:
            continue
        obs_dt = _parse_iso(snap["observed_at"], tz) or datetime.min.replace(tzinfo=tz)
        parsed_list.append((obs_dt, snap))

    if not parsed_list:
        return None

    parsed_list.sort(key=lambda pair: pair[0], reverse=True)
    latest_dt, latest_snap = parsed_list[0]

    # Flag potential misconfiguration if two accounts in the same pool reported
    # divergent non-expired remaining fractions within 30 minutes of each other.
    latest_by_key = {
        (b["label"], b["window"]): b
        for b in latest_snap["buckets"]
        if not b["is_expired"]
    }
    mismatch = False
    for other_dt, other_snap in parsed_list[1:]:
        if abs((latest_dt - other_dt).total_seconds()) > 1800:
            continue
        for b in other_snap["buckets"]:
            if b["is_expired"]:
                continue
            ref = latest_by_key.get((b["label"], b["window"]))
            if ref is not None and abs(ref["remaining_fraction"] - b["remaining_fraction"]) > 0.25:
                mismatch = True
                break
        if mismatch:
            break

    latest_snap["mismatch_warning"] = mismatch
    return latest_snap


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
) -> dict[str, Any]:
    today = current.date()
    if range_key == "5h":
        slots = _five_hour_slot_keys(current)
        return {
            "mode": "5h",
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

    if range_spec["mode"] == "5h":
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
        while cursor <= end_date:
            key = cursor.isoformat()
            wk_end = cursor + timedelta(days=6)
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
            cursor += timedelta(days=7)
    else:
        cursor = start_date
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

    if range_spec["mode"] == "5h":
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

    range_spec = _resolve_range_spec(
        conn,
        range_key=range_key,
        from_date=from_date,
        to_date=to_date,
        current=current,
    )

    all_user_rows = conn.execute("SELECT * FROM users ORDER BY id ASC").fetchall()
    visible_user_rows = [u for u in all_user_rows if not bool(u["is_hidden"])]
    visible_user_ids = {int(u["id"]) for u in visible_user_rows}
    user_by_id = {int(u["id"]): u for u in all_user_rows}

    pool_rows = conn.execute("SELECT * FROM subscription_pools ORDER BY id ASC").fetchall()
    visible_pool_rows = [p for p in pool_rows if not bool(p["is_hidden"])]
    pool_by_id = {int(p["id"]): p for p in pool_rows}

    account_rows = conn.execute("SELECT * FROM accounts ORDER BY id ASC").fetchall()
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

    all_device_rows = conn.execute("SELECT * FROM devices ORDER BY last_received_at DESC").fetchall()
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

    # Compute per-pool AA cost splits first.
    pool_cost_maps: dict[int, dict[int | None, float]] = {}
    priced_pools: list[sqlite3.Row] = []
    for p in visible_pool_rows:
        pid = int(p["id"])
        m_cost = p["monthly_cost"]
        if m_cost is not None and float(m_cost) > 0:
            priced_pools.append(p)
            split_mode = str(p["cost_split_mode"] or "total_tokens")
            weights = {
                uid: agg.weight(split_mode)
                for uid, agg in pool_user_totals[pid].items()
                if agg.total_tokens > 0
            }
            pool_cost_maps[pid] = _distribute_cost(float(m_cost), weights)

    # Determine top-level user estimated_cost:
    # If any subscription pools have monthly_cost configured with a single currency, sum per-pool AA costs.
    # Otherwise fall back to global app_settings.monthly_plan_cost.
    global_monthly_cost = settings_row["monthly_plan_cost"]
    global_currency = str(settings_row["cost_currency"])
    global_split_mode = str(settings_row["cost_split_mode"] or "total_tokens")

    effective_cost_currency = global_currency
    effective_total_plan_cost: float | None = None
    allocated_pool_cost = 0.0
    user_estimated_costs: dict[int | None, float] = {}
    cost_source = "none"

    if priced_pools:
        currencies = {str(p["cost_currency"] or "USD") for p in priced_pools}
        if len(currencies) == 1:
            effective_cost_currency = next(iter(currencies))
            effective_total_plan_cost = round(sum(float(p["monthly_cost"]) for p in priced_pools), 2)
            cost_source = "pools"
            agg_costs: dict[int | None, float] = defaultdict(float)
            for pid, cmap in pool_cost_maps.items():
                for uid, amt in cmap.items():
                    agg_costs[uid] = round(agg_costs[uid] + amt, 2)
            user_estimated_costs = dict(agg_costs)
            allocated_pool_cost = round(sum(user_estimated_costs.values()), 2)
        else:
            cost_source = "mixed_currency"
    elif global_monthly_cost is not None and float(global_monthly_cost) > 0:
        effective_total_plan_cost = float(global_monthly_cost)
        cost_source = "global"
        weights = {uid: agg.weight(global_split_mode) for uid, agg in user_totals.items() if uid is not None or agg.total_tokens > 0}
        user_estimated_costs = _distribute_cost(float(global_monthly_cost), weights)

    # Format Subscription Pools list.
    pool_items: list[dict[str, Any]] = []
    for p in visible_pool_rows:
        pid = int(p["id"])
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
            account_items.append(
                {
                    "id": aid,
                    "email": raw_email if is_admin else mask_email(raw_email),
                    "label": a["label"],
                    "account_name": a["account_name"],
                    "display_name": _account_display_name(a, is_admin=is_admin),
                    "role": str(a["role"]),
                    "detected_tier_name": a["detected_tier_name"],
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

        # Per-user breakdown inside this pool
        p_cost_map = pool_cost_maps.get(pid, {})
        p_user_rows = []
        for uid, u_agg in pool_user_totals[pid].items():
            if u_agg.total_tokens <= 0:
                continue
            urow = user_by_id.get(uid) if uid is not None else None
            p_user_rows.append(
                {
                    "user_id": uid,
                    "user_name": str(urow["name"]) if urow is not None else "待分配设备",
                    "user_color": str(urow["color"]) if urow is not None else "amber",
                    "share": round(u_agg.total_tokens / p_agg.total_tokens, 6) if p_agg.total_tokens > 0 else 0.0,
                    "estimated_cost": p_cost_map.get(uid),
                    "usage": u_agg.to_dict(),
                }
            )
        p_user_rows.sort(key=lambda x: (-x["usage"]["total_tokens"], x["user_name"]))

        prim_email_raw = str(primary_acc["email"]) if primary_acc is not None else None
        pool_items.append(
            {
                "id": pid,
                "name": str(p["name"]),
                "plan_type": str(p["plan_type"]),
                "color": str(p["color"]),
                "note": p["note"],
                "primary_account_id": primary_acc_id,
                "primary_account_email": prim_email_raw if is_admin else mask_email(prim_email_raw),
                "account_count": len(p_accounts),
                "active_account_count": sum(1 for a in account_items if a["usage"]["total_tokens"] > 0),
                "device_count": len(pool_device_ids),
                "online_device_count": len(pool_online_ids),
                "share": round(p_agg.total_tokens / overall.total_tokens, 6) if overall.total_tokens > 0 else 0.0,
                "monthly_cost": float(p["monthly_cost"]) if p["monthly_cost"] is not None else None,
                "cost_currency": str(p["cost_currency"]),
                "cost_split_mode": str(p["cost_split_mode"]),
                "tokens_5h": pool_5h_tokens[pid],
                "tokens_week": pool_week_tokens[pid],
                "tokens_month": pool_month_tokens[pid],
                "quota_5h": _quota_status(pool_5h_tokens[pid], p["window_5h_token_limit"]),
                "quota_weekly": _quota_status(pool_week_tokens[pid], p["weekly_token_limit"]),
                "quota_monthly": _quota_status(pool_month_tokens[pid], p["monthly_token_limit"]),
                "live_quota": _select_pool_live_quota(p_accounts, current=current, tz=tz, is_admin=is_admin),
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
                "detected_tier_name": a["detected_tier_name"],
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
                "detected_tier_name": None,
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
                "detected_tier_name": None,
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

        # Summary of pools consumed by this user
        u_pools = []
        for pid, p_agg in user_pool_totals.get(uid, {}).items():
            if p_agg.total_tokens <= 0:
                continue
            prow = pool_by_id.get(pid) if pid is not None else None
            u_pools.append(
                {
                    "pool_id": pid,
                    "pool_name": str(prow["name"]) if prow is not None else "待归池账号",
                    "pool_color": str(prow["color"]) if prow is not None else "amber",
                    "total_tokens": p_agg.total_tokens,
                    "share": round(p_agg.total_tokens / u_agg.total_tokens, 6) if u_agg.total_tokens > 0 else 0.0,
                }
            )
        u_pools.sort(key=lambda x: (-x["total_tokens"], x["pool_name"]))

        share = (u_agg.total_tokens / overall.total_tokens) if overall.total_tokens > 0 else 0.0
        est_cost = user_estimated_costs.get(uid)
        if cost_source == "pools":
            cost_denom = allocated_pool_cost if allocated_pool_cost > 0 else (effective_total_plan_cost or 0.0)
            cost_ratio = (est_cost / cost_denom) if (est_cost is not None and cost_denom > 0) else 0.0
        elif effective_total_plan_cost and effective_total_plan_cost > 0 and est_cost is not None:
            cost_ratio = est_cost / effective_total_plan_cost
        else:
            cost_ratio = (u_agg.weight(global_split_mode) / total_user_weight) if total_user_weight > 0 else 0.0

        user_items.append(
            {
                "id": uid,
                "name": str(u["name"]),
                "color": str(u["color"]),
                "note": u["note"],
                "device_count": len(u_devs),
                "online_device_count": online_count,
                "account_count": len(dev_account_ids),
                "is_online": online_count > 0,
                "last_seen_at": last_seen_iso,
                "share": round(share, 6),
                "cost_share": round(cost_ratio, 6),
                "estimated_cost": est_cost,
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
    group_monthly_limit = (
        int(settings_row["group_monthly_token_limit"])
        if settings_row["group_monthly_token_limit"] is not None
        else None
    )

    return {
        "generated_at": current.isoformat(timespec="seconds"),
        "timezone": str(tz),
        "range": {
            "key": range_key,
            "from": range_spec["from_label"],
            "to": range_spec["to_label"],
            "chart_unit": range_spec["chart_unit"],
        },
        "source": source_filter,
        "group": {
            "name": str(settings_row["group_name"]),
            "monthly_plan_cost": effective_total_plan_cost,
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
    range_spec = _resolve_range_spec(
        conn, range_key=range_key, from_date=from_date, to_date=to_date, current=current
    )

    all_pool_rows = conn.execute("SELECT * FROM subscription_pools").fetchall()
    pool_by_id = {int(p["id"]): p for p in all_pool_rows}
    visible_pool_ids = {int(p["id"]) for p in all_pool_rows if not bool(p["is_hidden"]) or is_admin}
    account_by_id = {int(a["id"]): a for a in conn.execute("SELECT * FROM accounts").fetchall()}
    account_to_pool_key = {0: "unassigned"}
    for aid, acc in account_by_id.items():
        pid = int(acc["pool_id"]) if acc["pool_id"] is not None else None
        account_to_pool_key[aid] = str(pid) if (pid is not None and pid in visible_pool_ids) else "unassigned"

    u_devices = conn.execute(
        "SELECT * FROM devices WHERE user_id = ? ORDER BY last_received_at DESC",
        (user_id,),
    ).fetchall()
    allowed_devices = [str(d["device_id"]) for d in u_devices]
    device_to_user_key = {did: str(user_id) for did in allowed_devices}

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
            f"SELECT device_id, SUM(total_tokens) AS tot FROM usage_daily WHERE device_id IN ({dev_ph}) GROUP BY device_id",
            allowed_devices,
        ).fetchall():
            device_all_stored[str(r["device_id"])] = int(r["tot"] or 0)

        qrow = conn.execute(
            f"""
            SELECT SUM(CASE WHEN date = ? THEN total_tokens ELSE 0 END) AS today_tot,
                   SUM(total_tokens) AS month_tot
            FROM usage_daily
            WHERE date >= ? AND date <= ? AND device_id IN ({dev_ph})
            """,
            [today_str, month_start_str, today_str, *allowed_devices],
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

    pool_breakdown = []
    for pid, p_agg in pool_totals.items():
        if p_agg.total_tokens <= 0:
            continue
        prow = pool_by_id.get(pid) if pid is not None else None
        pool_breakdown.append(
            {
                "pool_id": pid,
                "pool_name": str(prow["name"]) if prow is not None else "待归池 / 未识别账号",
                "pool_color": str(prow["color"]) if prow is not None else "amber",
                "plan_type": str(prow["plan_type"]) if prow is not None else None,
                "share": round(p_agg.total_tokens / overall.total_tokens, 6) if overall.total_tokens > 0 else 0.0,
                "usage": p_agg.to_dict(),
            }
        )
    pool_breakdown.sort(key=lambda x: (-x["usage"]["total_tokens"], x["pool_name"]))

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
        "daily_token_limit": urow["daily_token_limit"],
        "monthly_token_limit": urow["monthly_token_limit"],
        "daily_quota": _quota_status(today_tokens, daily_limit),
        "monthly_quota": _quota_status(month_tokens, monthly_limit),
    }

    return {
        "user": user_info,
        "member": user_info,
        "range": {
            "key": range_key,
            "from": range_spec["from_label"],
            "to": range_spec["to_label"],
            "chart_unit": range_spec["chart_unit"],
        },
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
    range_spec = _resolve_range_spec(
        conn, range_key=range_key, from_date=from_date, to_date=to_date, current=current
    )

    user_by_id = {int(u["id"]): u for u in conn.execute("SELECT * FROM users").fetchall()}
    # Match build_overview: hidden users are always excluded from pool totals so overview & drawer stay identical.
    visible_user_ids = {uid for uid, u in user_by_id.items() if not bool(u["is_hidden"])}
    pool_by_id = {int(p["id"]): p for p in conn.execute("SELECT * FROM subscription_pools").fetchall()}

    pool_accounts = conn.execute(
        "SELECT * FROM accounts WHERE pool_id = ? ORDER BY id ASC",
        (pool_id,),
    ).fetchall()
    account_by_id = {int(a["id"]): a for a in pool_accounts}
    pool_account_ids = list(account_by_id.keys())
    account_to_pool_key = {aid: str(pool_id) for aid in pool_account_ids}

    all_devices = conn.execute("SELECT * FROM devices ORDER BY last_received_at DESC").fetchall()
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
    monthly_cost = float(prow["monthly_cost"]) if prow["monthly_cost"] is not None else None
    cost_split_mode = str(prow["cost_split_mode"] or "total_tokens")
    cost_map: dict[int | None, float] = {}
    if monthly_cost is not None and monthly_cost > 0:
        weights = {uid: agg.weight(cost_split_mode) for uid, agg in user_totals.items() if agg.total_tokens > 0}
        cost_map = _distribute_cost(monthly_cost, weights)

    user_breakdown = []
    for uid, agg in user_totals.items():
        if agg.total_tokens <= 0:
            continue
        urow = user_by_id.get(uid) if uid is not None else None
        user_breakdown.append(
            {
                "user_id": uid,
                "user_name": str(urow["name"]) if urow is not None else "待分配设备",
                "user_color": str(urow["color"]) if urow is not None else "amber",
                "share": round(agg.total_tokens / overall.total_tokens, 6) if overall.total_tokens > 0 else 0.0,
                "estimated_cost": cost_map.get(uid),
                "usage": agg.to_dict(),
            }
        )
    user_breakdown.sort(key=lambda x: (-x["usage"]["total_tokens"], x["user_name"]))

    # Devices associated with this pool (either currently logged into a pool account OR contributed tokens in range)
    related_device_ids: set[str] = {did for did, agg in device_totals.items() if agg.total_tokens > 0}
    devs_by_acc: dict[int, list[sqlite3.Row]] = defaultdict(list)
    for d in visible_devices:
        eff_aid = _effective_account_id(d)
        if eff_aid in account_by_id:
            related_device_ids.add(str(d["device_id"]))
            devs_by_acc[eff_aid].append(d)

    all_accounts_map = {int(a["id"]): a for a in conn.execute("SELECT * FROM accounts").fetchall()}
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
    for a in pool_accounts:
        aid = int(a["id"])
        a_agg = account_totals[aid]
        a_devs = devs_by_acc.get(aid, [])
        raw_email = str(a["email"])
        account_items.append(
            {
                "id": aid,
                "email": raw_email if is_admin else mask_email(raw_email),
                "label": a["label"],
                "account_name": a["account_name"],
                "display_name": _account_display_name(a, is_admin=is_admin),
                "role": str(a["role"]),
                "detected_tier_name": a["detected_tier_name"],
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

    return {
        "pool": {
            "id": pool_id,
            "name": str(prow["name"]),
            "plan_type": str(prow["plan_type"]),
            "color": str(prow["color"]),
            "note": prow["note"],
            "is_hidden": bool(prow["is_hidden"]),
            "primary_account_id": primary_acc_id,
            "primary_account_email": prim_email_raw if is_admin else mask_email(prim_email_raw),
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
            "live_quota": _select_pool_live_quota(pool_accounts, current=current, tz=tz, is_admin=is_admin),
        },
        "range": {
            "key": range_key,
            "from": range_spec["from_label"],
            "to": range_spec["to_label"],
            "chart_unit": range_spec["chart_unit"],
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
