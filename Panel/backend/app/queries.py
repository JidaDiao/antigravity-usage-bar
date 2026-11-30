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


VALID_RANGES = ("today", "7d", "30d", "month", "all", "custom")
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


def _distribute_cost(total_cost: float, weights: dict[int, float]) -> dict[int, float]:
    """Largest-remainder cent distribution so member shares sum exactly to total_cost."""
    positive_sum = sum(w for w in weights.values() if w > 0)
    if total_cost <= 0 or positive_sum <= 0:
        return {member_id: 0.0 for member_id in weights}

    total_cents = round(total_cost * 100)
    raw_cents = {
        member_id: (total_cents * (w / positive_sum) if w > 0 else 0.0)
        for member_id, w in weights.items()
    }
    floored = {member_id: int(val) for member_id, val in raw_cents.items()}
    remainder = total_cents - sum(floored.values())

    order = sorted(
        (m for m, w in weights.items() if w > 0),
        key=lambda m: (raw_cents[m] - floored[m], weights[m], -m),
        reverse=True,
    )
    for idx in range(min(remainder, len(order))):
        floored[order[idx]] += 1

    return {member_id: round(cents / 100.0, 2) for member_id, cents in floored.items()}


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


def _member_display_label(row: sqlite3.Row, devices_for_member: list[sqlite3.Row]) -> str:
    if row["custom_name"]:
        return str(row["custom_name"])
    if row["display_name"]:
        return str(row["display_name"])
    if row["account_name"]:
        return str(row["account_name"])
    if row["canonical_email"]:
        return str(row["canonical_email"]).split("@", 1)[0]
    if devices_for_member:
        first = devices_for_member[0]
        return str(first["label"] or first["hostname"] or first["device_id"][:8])
    return f"成员 #{row['id']}"


def _resolve_date_bounds(
    conn: sqlite3.Connection,
    *,
    range_key: str,
    from_date: str | None,
    to_date: str | None,
    today: date,
) -> tuple[date, date, str]:
    """Return (start_date, end_date, chart_unit) where chart_unit in ('hour', 'day', 'week')."""
    if range_key == "today":
        return today, today, "hour"
    if range_key == "7d":
        return today - timedelta(days=6), today, "day"
    if range_key == "30d":
        return today - timedelta(days=29), today, "day"
    if range_key == "month":
        return today.replace(day=1), today, "day"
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
        if start == end == today:
            return start, end, "hour"
        span = (end - start).days + 1
        return start, end, ("week" if span > 90 else "day")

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
    return start, end, ("week" if span > 90 else "day")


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


def _week_start(d: date) -> date:
    return d - timedelta(days=d.weekday())


def _build_series(
    conn: sqlite3.Connection,
    *,
    start_date: date,
    end_date: date,
    chart_unit: str,
    source_filter: str,
    device_to_member: dict[str, int],
    allowed_devices: list[str],
    now: datetime,
    tz: ZoneInfo,
) -> dict[str, Any]:
    if not allowed_devices:
        return {"unit": chart_unit, "buckets": []}

    placeholders = ",".join("?" for _ in allowed_devices)
    source_clause = "" if source_filter == "all" else " AND source = ?"
    source_params: list[Any] = [] if source_filter == "all" else [source_filter]

    if chart_unit == "hour":
        day_str = start_date.isoformat()
        rows = conn.execute(
            f"""
            SELECT device_id, bucket_start,
                   SUM(input_tokens) AS inp, SUM(output_tokens) AS outp,
                   SUM(cache_read_tokens) AS cache, SUM(total_tokens) AS tot,
                   SUM(responses) AS resp, SUM(tool_calls) AS tools
            FROM usage_hourly
            WHERE date_key = ? AND device_id IN ({placeholders}){source_clause}
            GROUP BY device_id, bucket_start
            """,
            [day_str, *allowed_devices, *source_params],
        ).fetchall()
        prompt_rows = conn.execute(
            f"""
            SELECT bucket_start, SUM(user_prompts) AS prompts
            FROM prompts_hourly
            WHERE date_key = ? AND device_id IN ({placeholders}){source_clause}
            GROUP BY bucket_start
            """,
            [day_str, *allowed_devices, *source_params],
        ).fetchall()

        bucket_totals: dict[str, _AggTotals] = defaultdict(_AggTotals)
        bucket_members: dict[str, dict[int, int]] = defaultdict(lambda: defaultdict(int))
        for r in rows:
            key = str(r["bucket_start"])
            member_id = device_to_member[str(r["device_id"])]
            bucket_totals[key].add_usage(
                int(r["inp"]), int(r["outp"]), int(r["cache"]),
                int(r["tot"]), int(r["resp"]), int(r["tools"]),
            )
            bucket_members[key][member_id] += int(r["tot"])
        for r in prompt_rows:
            bucket_totals[str(r["bucket_start"])].user_prompts += int(r["prompts"])

        current_hour = now.replace(minute=0, second=0, microsecond=0)
        buckets = []
        day_start_dt = datetime(start_date.year, start_date.month, start_date.day, 0, 0, 0, tzinfo=tz)
        for hour in range(24):
            slot_dt = day_start_dt + timedelta(hours=hour)
            key = slot_dt.isoformat(timespec="seconds")
            agg = bucket_totals.get(key, _AggTotals())
            member_map = {str(mid): val for mid, val in sorted(bucket_members.get(key, {}).items()) if val > 0}
            buckets.append(
                {
                    "key": key,
                    "label": f"{hour:02d}:00",
                    "detail_label": f"{day_str} {hour:02d}:00–{(hour + 1) % 24:02d}:00",
                    "is_current": slot_dt == current_hour,
                    "is_future": slot_dt > current_hour,
                    **agg.to_dict(),
                    "by_member": member_map,
                }
            )
        return {"unit": "hour", "buckets": buckets}

    # Daily or weekly series from usage_daily
    start_str = start_date.isoformat()
    end_str = end_date.isoformat()
    rows = conn.execute(
        f"""
        SELECT device_id, date,
               SUM(input_tokens) AS inp, SUM(output_tokens) AS outp,
               SUM(cache_read_tokens) AS cache, SUM(total_tokens) AS tot,
               SUM(responses) AS resp, SUM(tool_calls) AS tools
        FROM usage_daily
        WHERE date >= ? AND date <= ? AND device_id IN ({placeholders}){source_clause}
        GROUP BY device_id, date
        """,
        [start_str, end_str, *allowed_devices, *source_params],
    ).fetchall()
    prompt_rows = conn.execute(
        f"""
        SELECT date, SUM(user_prompts) AS prompts
        FROM prompts_daily
        WHERE date >= ? AND date <= ? AND device_id IN ({placeholders}){source_clause}
        GROUP BY date
        """,
        [start_str, end_str, *allowed_devices, *source_params],
    ).fetchall()

    bucket_totals = defaultdict(_AggTotals)
    bucket_members = defaultdict(lambda: defaultdict(int))
    for r in rows:
        raw_day = date.fromisoformat(str(r["date"]))
        key = _week_start(raw_day).isoformat() if chart_unit == "week" else raw_day.isoformat()
        member_id = device_to_member[str(r["device_id"])]
        bucket_totals[key].add_usage(
            int(r["inp"]), int(r["outp"]), int(r["cache"]),
            int(r["tot"]), int(r["resp"]), int(r["tools"]),
        )
        bucket_members[key][member_id] += int(r["tot"])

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
            member_map = {str(mid): val for mid, val in sorted(bucket_members.get(key, {}).items()) if val > 0}
            buckets.append(
                {
                    "key": key,
                    "label": cursor.strftime("%m/%d"),
                    "detail_label": f"{cursor.strftime('%Y-%m-%d')} ~ {wk_end.strftime('%m-%d')} 当周",
                    "is_current": cursor == current_wk,
                    "is_future": cursor > current_wk,
                    **agg.to_dict(),
                    "by_member": member_map,
                }
            )
            cursor += timedelta(days=7)
    else:
        cursor = start_date
        while cursor <= end_date:
            key = cursor.isoformat()
            agg = bucket_totals.get(key, _AggTotals())
            member_map = {str(mid): val for mid, val in sorted(bucket_members.get(key, {}).items()) if val > 0}
            buckets.append(
                {
                    "key": key,
                    "label": cursor.strftime("%m/%d"),
                    "detail_label": cursor.isoformat(),
                    "is_current": cursor == today_date,
                    "is_future": cursor > today_date,
                    **agg.to_dict(),
                    "by_member": member_map,
                }
            )
            cursor += timedelta(days=1)

    return {"unit": chart_unit, "buckets": buckets}


def _format_device_item(
    device: sqlite3.Row,
    *,
    usage: _AggTotals,
    member_name: str,
    member_color: str,
    online_cutoff: datetime,
    is_admin: bool,
    tz: ZoneInfo,
    stored_all_total: int | None = None,
) -> dict[str, Any]:
    last_received = _parse_iso(device["last_received_at"], tz)
    is_online = last_received is not None and last_received >= online_cutoff
    raw_email = device["account_email"]

    has_pre_window_history = False
    local_all_total = None
    if stored_all_total is not None:
        try:
            summary_obj = json.loads(device["last_summary_json"])
            local_all_total = int(summary_obj.get("all", {}).get("overall", {}).get("total_tokens", 0))
            has_pre_window_history = local_all_total > stored_all_total
        except (ValueError, TypeError, KeyError):
            local_all_total = None

    return {
        "device_id": device["device_id"],
        "member_id": int(device["member_id"]),
        "member_name": member_name,
        "member_color": member_color,
        "manual_member_override": bool(device["manual_member_override"]),
        "label": device["label"],
        "display_name": device["label"] or device["hostname"],
        "hostname": device["hostname"],
        "platform": device["platform"],
        "os_version": device["os_version"],
        "arch": device["arch"],
        "client_kind": device["client_kind"],
        "client_version": device["client_version"],
        "account_email": raw_email if is_admin else mask_email(raw_email),
        "account_name": device["account_name"],
        "account_source": device["account_source"],
        "account_observed_at": device["account_observed_at"],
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
    month_start_str = today.replace(day=1).isoformat()

    settings_row = get_app_settings(conn)
    online_minutes = int(settings_row["online_threshold_minutes"] or 15)
    online_cutoff = current - timedelta(minutes=online_minutes)

    start_date, end_date, chart_unit = _resolve_date_bounds(
        conn,
        range_key=range_key,
        from_date=from_date,
        to_date=to_date,
        today=today,
    )
    start_str = start_date.isoformat()
    end_str = end_date.isoformat()

    member_rows = conn.execute("SELECT * FROM members WHERE is_hidden = 0 ORDER BY id ASC").fetchall()
    visible_member_ids = {int(m["id"]) for m in member_rows}
    member_by_id = {int(m["id"]): m for m in member_rows}

    device_rows = conn.execute("SELECT * FROM devices ORDER BY last_received_at DESC").fetchall()
    visible_devices = [d for d in device_rows if int(d["member_id"]) in visible_member_ids]
    devices_by_member: dict[int, list[sqlite3.Row]] = defaultdict(list)
    device_to_member: dict[str, int] = {}
    for d in visible_devices:
        mid = int(d["member_id"])
        devices_by_member[mid].append(d)
        device_to_member[str(d["device_id"])] = mid

    allowed_devices = list(device_to_member.keys())
    source_clause = "" if source_filter == "all" else " AND source = ?"
    source_params: list[Any] = [] if source_filter == "all" else [source_filter]

    overall = _AggTotals()
    member_totals: dict[int, _AggTotals] = {mid: _AggTotals() for mid in visible_member_ids}
    device_totals: dict[str, _AggTotals] = {did: _AggTotals() for did in allowed_devices}
    model_totals: dict[str, dict[str, Any]] = {}
    member_model_totals: dict[int, dict[str, dict[str, Any]]] = defaultdict(dict)
    source_totals: dict[str, _AggTotals] = {}
    member_today_tokens: dict[int, int] = defaultdict(int)
    member_month_tokens: dict[int, int] = defaultdict(int)
    group_month_tokens = 0

    if allowed_devices:
        placeholders = ",".join("?" for _ in allowed_devices)
        usage_rows = conn.execute(
            f"""
            SELECT device_id, source, model_key, model, display_name,
                   SUM(input_tokens) AS inp, SUM(output_tokens) AS outp,
                   SUM(cache_read_tokens) AS cache, SUM(total_tokens) AS tot,
                   SUM(responses) AS resp, SUM(tool_calls) AS tools
            FROM usage_daily
            WHERE date >= ? AND date <= ? AND device_id IN ({placeholders}){source_clause}
            GROUP BY device_id, source, model_key
            """,
            [start_str, end_str, *allowed_devices, *source_params],
        ).fetchall()

        for r in usage_rows:
            did = str(r["device_id"])
            mid = device_to_member[did]
            src = str(r["source"])
            mkey = str(r["model_key"])
            inp = int(r["inp"])
            outp = int(r["outp"])
            cache = int(r["cache"])
            tot = int(r["tot"])
            resp = int(r["resp"])
            tools = int(r["tools"])

            overall.add_usage(inp, outp, cache, tot, resp, tools)
            member_totals[mid].add_usage(inp, outp, cache, tot, resp, tools)
            device_totals[did].add_usage(inp, outp, cache, tot, resp, tools)
            source_totals.setdefault(src, _AggTotals()).add_usage(inp, outp, cache, tot, resp, tools)

            if mkey not in model_totals:
                model_totals[mkey] = {
                    "model": r["model"],
                    "display_name": str(r["display_name"]),
                    "agg": _AggTotals(),
                }
            model_totals[mkey]["agg"].add_usage(inp, outp, cache, tot, resp, tools)

            mm = member_model_totals[mid]
            if mkey not in mm:
                mm[mkey] = {
                    "model": r["model"],
                    "display_name": str(r["display_name"]),
                    "total_tokens": 0,
                }
            mm[mkey]["total_tokens"] += tot

        prompt_rows = conn.execute(
            f"""
            SELECT device_id, source, SUM(user_prompts) AS prompts
            FROM prompts_daily
            WHERE date >= ? AND date <= ? AND device_id IN ({placeholders}){source_clause}
            GROUP BY device_id, source
            """,
            [start_str, end_str, *allowed_devices, *source_params],
        ).fetchall()

        for r in prompt_rows:
            did = str(r["device_id"])
            mid = device_to_member[did]
            src = str(r["source"])
            prompts = int(r["prompts"])
            overall.user_prompts += prompts
            member_totals[mid].user_prompts += prompts
            device_totals[did].user_prompts += prompts
            source_totals.setdefault(src, _AggTotals()).user_prompts += prompts

        # Always compute today & current month tokens (unfiltered by source) for quota warnings.
        quota_rows = conn.execute(
            f"""
            SELECT device_id,
                   SUM(CASE WHEN date = ? THEN total_tokens ELSE 0 END) AS today_tot,
                   SUM(total_tokens) AS month_tot
            FROM usage_daily
            WHERE date >= ? AND date <= ? AND device_id IN ({placeholders})
            GROUP BY device_id
            """,
            [today_str, month_start_str, today_str, *allowed_devices],
        ).fetchall()
        for r in quota_rows:
            mid = device_to_member[str(r["device_id"])]
            t_tot = int(r["today_tot"] or 0)
            m_tot = int(r["month_tot"] or 0)
            member_today_tokens[mid] += t_tot
            member_month_tokens[mid] += m_tot
            group_month_tokens += m_tot

    # Compute AA estimated cost split if monthly plan cost is configured.
    monthly_plan_cost = settings_row["monthly_plan_cost"]
    cost_split_mode = str(settings_row["cost_split_mode"] or "total_tokens")
    member_weights: dict[int, float] = {}
    for mid, agg in member_totals.items():
        if cost_split_mode == "weighted_usage":
            member_weights[mid] = _weighted_usage(agg.input_tokens, agg.output_tokens, agg.cache_read_tokens)
        else:
            member_weights[mid] = float(agg.total_tokens)

    estimated_costs = (
        _distribute_cost(float(monthly_plan_cost), member_weights)
        if monthly_plan_cost is not None and float(monthly_plan_cost) > 0
        else {}
    )
    total_weight = sum(member_weights.values())

    member_names: dict[int, str] = {}
    member_items = []
    for mid, mrow in member_by_id.items():
        m_devices = devices_by_member.get(mid, [])
        label = _member_display_label(mrow, m_devices)
        member_names[mid] = label
        agg = member_totals[mid]

        online_count = 0
        last_seen_iso: str | None = None
        last_seen_dt: datetime | None = None
        for d in m_devices:
            dt = _parse_iso(d["last_received_at"], tz)
            if dt is not None:
                if dt >= online_cutoff:
                    online_count += 1
                if last_seen_dt is None or dt > last_seen_dt:
                    last_seen_dt = dt
                    last_seen_iso = str(d["last_received_at"])

        top_models = sorted(
            member_model_totals.get(mid, {}).values(),
            key=lambda x: (-x["total_tokens"], x["display_name"]),
        )[:3]

        daily_limit = (
            int(mrow["daily_token_limit"])
            if mrow["daily_token_limit"] is not None
            else (int(settings_row["daily_member_token_limit"]) if settings_row["daily_member_token_limit"] is not None else None)
        )
        monthly_limit = (
            int(mrow["monthly_token_limit"])
            if mrow["monthly_token_limit"] is not None
            else (int(settings_row["monthly_member_token_limit"]) if settings_row["monthly_member_token_limit"] is not None else None)
        )

        raw_email = mrow["canonical_email"]
        share = (agg.total_tokens / overall.total_tokens) if overall.total_tokens > 0 else 0.0
        cost_ratio = (member_weights[mid] / total_weight) if total_weight > 0 else 0.0

        member_items.append(
            {
                "id": mid,
                "name": label,
                "custom_name": mrow["custom_name"],
                "email": raw_email if is_admin else mask_email(raw_email),
                "has_email": raw_email is not None,
                "color": str(mrow["color"]),
                "device_count": len(m_devices),
                "online_device_count": online_count,
                "is_online": online_count > 0,
                "last_seen_at": last_seen_iso,
                "share": round(share, 6),
                "cost_share": round(cost_ratio, 6),
                "estimated_cost": estimated_costs.get(mid),
                "top_models": top_models,
                "daily_quota": _quota_status(member_today_tokens[mid], daily_limit),
                "monthly_quota": _quota_status(member_month_tokens[mid], monthly_limit),
                "usage": agg.to_dict(),
            }
        )

    member_items.sort(key=lambda item: (-item["usage"]["total_tokens"], -item["online_device_count"], item["name"]))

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
            member_name=member_names[int(d["member_id"])],
            member_color=str(member_by_id[int(d["member_id"])]["color"]),
            online_cutoff=online_cutoff,
            is_admin=is_admin,
            tz=tz,
        )
        for d in visible_devices
    ]
    devices_list.sort(key=lambda x: (not x["is_online"], -x["usage"]["total_tokens"], x["display_name"]))

    series = _build_series(
        conn,
        start_date=start_date,
        end_date=end_date,
        chart_unit=chart_unit,
        source_filter=source_filter,
        device_to_member=device_to_member,
        allowed_devices=allowed_devices,
        now=current,
        tz=tz,
    )

    online_devices_count = sum(1 for d in devices_list if d["is_online"])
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
            "from": start_str,
            "to": end_str,
            "chart_unit": chart_unit,
        },
        "source": source_filter,
        "group": {
            "name": str(settings_row["group_name"]),
            "monthly_plan_cost": float(monthly_plan_cost) if monthly_plan_cost is not None else None,
            "cost_currency": str(settings_row["cost_currency"]),
            "cost_split_mode": cost_split_mode,
            "daily_member_token_limit": settings_row["daily_member_token_limit"],
            "monthly_member_token_limit": settings_row["monthly_member_token_limit"],
            "group_monthly_token_limit": group_monthly_limit,
            "group_monthly_quota": _quota_status(group_month_tokens, group_monthly_limit),
            "online_threshold_minutes": online_minutes,
        },
        "fleet": {
            "member_count": len(member_items),
            "active_member_count": sum(1 for m in member_items if m["usage"]["total_tokens"] > 0),
            "device_count": len(devices_list),
            "online_device_count": online_devices_count,
        },
        "overall": overall.to_dict(),
        "series": series,
        "members": member_items,
        "models": models_list,
        "sources": sources_list,
        "devices": devices_list,
    }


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
    if range_key not in VALID_RANGES:
        raise ValueError(f"unsupported range: {range_key}")
    if source_filter not in VALID_SOURCES:
        raise ValueError(f"unsupported source: {source_filter}")

    mrow = conn.execute("SELECT * FROM members WHERE id = ?", (member_id,)).fetchone()
    if mrow is None:
        return None
    if bool(mrow["is_hidden"]) and not is_admin:
        return None

    current = (now or datetime.now(tz)).astimezone(tz)
    today = current.date()
    today_str = today.isoformat()
    month_start_str = today.replace(day=1).isoformat()

    settings_row = get_app_settings(conn)
    online_minutes = int(settings_row["online_threshold_minutes"] or 15)
    online_cutoff = current - timedelta(minutes=online_minutes)

    start_date, end_date, chart_unit = _resolve_date_bounds(
        conn,
        range_key=range_key,
        from_date=from_date,
        to_date=to_date,
        today=today,
    )
    start_str = start_date.isoformat()
    end_str = end_date.isoformat()

    m_devices = conn.execute(
        "SELECT * FROM devices WHERE member_id = ? ORDER BY last_received_at DESC",
        (member_id,),
    ).fetchall()
    allowed_devices = [str(d["device_id"]) for d in m_devices]
    device_to_member = {did: member_id for did in allowed_devices}
    member_label = _member_display_label(mrow, m_devices)

    overall = _AggTotals()
    device_totals = {did: _AggTotals() for did in allowed_devices}
    device_all_stored: dict[str, int] = defaultdict(int)
    model_totals: dict[str, dict[str, Any]] = {}
    source_totals: dict[str, _AggTotals] = {}
    today_tokens = 0
    month_tokens = 0

    if allowed_devices:
        placeholders = ",".join("?" for _ in allowed_devices)
        source_clause = "" if source_filter == "all" else " AND source = ?"
        source_params: list[Any] = [] if source_filter == "all" else [source_filter]

        usage_rows = conn.execute(
            f"""
            SELECT device_id, source, model_key, model, display_name,
                   SUM(input_tokens) AS inp, SUM(output_tokens) AS outp,
                   SUM(cache_read_tokens) AS cache, SUM(total_tokens) AS tot,
                   SUM(responses) AS resp, SUM(tool_calls) AS tools
            FROM usage_daily
            WHERE date >= ? AND date <= ? AND device_id IN ({placeholders}){source_clause}
            GROUP BY device_id, source, model_key
            """,
            [start_str, end_str, *allowed_devices, *source_params],
        ).fetchall()

        for r in usage_rows:
            did = str(r["device_id"])
            src = str(r["source"])
            mkey = str(r["model_key"])
            inp, outp, cache, tot, resp, tools = (
                int(r["inp"]), int(r["outp"]), int(r["cache"]),
                int(r["tot"]), int(r["resp"]), int(r["tools"]),
            )
            overall.add_usage(inp, outp, cache, tot, resp, tools)
            device_totals[did].add_usage(inp, outp, cache, tot, resp, tools)
            source_totals.setdefault(src, _AggTotals()).add_usage(inp, outp, cache, tot, resp, tools)
            if mkey not in model_totals:
                model_totals[mkey] = {
                    "model": r["model"],
                    "display_name": str(r["display_name"]),
                    "agg": _AggTotals(),
                }
            model_totals[mkey]["agg"].add_usage(inp, outp, cache, tot, resp, tools)

        prompt_rows = conn.execute(
            f"""
            SELECT device_id, source, SUM(user_prompts) AS prompts
            FROM prompts_daily
            WHERE date >= ? AND date <= ? AND device_id IN ({placeholders}){source_clause}
            GROUP BY device_id, source
            """,
            [start_str, end_str, *allowed_devices, *source_params],
        ).fetchall()
        for r in prompt_rows:
            did = str(r["device_id"])
            src = str(r["source"])
            prompts = int(r["prompts"])
            overall.user_prompts += prompts
            device_totals[did].user_prompts += prompts
            source_totals.setdefault(src, _AggTotals()).user_prompts += prompts

        all_rows = conn.execute(
            f"SELECT device_id, SUM(total_tokens) AS tot FROM usage_daily WHERE device_id IN ({placeholders}) GROUP BY device_id",
            allowed_devices,
        ).fetchall()
        for r in all_rows:
            device_all_stored[str(r["device_id"])] = int(r["tot"] or 0)

        quota_row = conn.execute(
            f"""
            SELECT SUM(CASE WHEN date = ? THEN total_tokens ELSE 0 END) AS today_tot,
                   SUM(total_tokens) AS month_tot
            FROM usage_daily
            WHERE date >= ? AND date <= ? AND device_id IN ({placeholders})
            """,
            [today_str, month_start_str, today_str, *allowed_devices],
        ).fetchone()
        if quota_row:
            today_tokens = int(quota_row["today_tot"] or 0)
            month_tokens = int(quota_row["month_tot"] or 0)

    daily_limit = (
        int(mrow["daily_token_limit"])
        if mrow["daily_token_limit"] is not None
        else (int(settings_row["daily_member_token_limit"]) if settings_row["daily_member_token_limit"] is not None else None)
    )
    monthly_limit = (
        int(mrow["monthly_token_limit"])
        if mrow["monthly_token_limit"] is not None
        else (int(settings_row["monthly_member_token_limit"]) if settings_row["monthly_member_token_limit"] is not None else None)
    )

    devices_list = [
        _format_device_item(
            d,
            usage=device_totals[str(d["device_id"])],
            member_name=member_label,
            member_color=str(mrow["color"]),
            online_cutoff=online_cutoff,
            is_admin=is_admin,
            tz=tz,
            stored_all_total=device_all_stored[str(d["device_id"])],
        )
        for d in m_devices
    ]
    devices_list.sort(key=lambda x: (not x["is_online"], -x["usage"]["total_tokens"], x["display_name"]))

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
        start_date=start_date,
        end_date=end_date,
        chart_unit=chart_unit,
        source_filter=source_filter,
        device_to_member=device_to_member,
        allowed_devices=allowed_devices,
        now=current,
        tz=tz,
    )

    raw_email = mrow["canonical_email"]
    return {
        "member": {
            "id": int(mrow["id"]),
            "name": member_label,
            "custom_name": mrow["custom_name"],
            "display_name": mrow["display_name"],
            "account_name": mrow["account_name"],
            "email": raw_email if is_admin else mask_email(raw_email),
            "has_email": raw_email is not None,
            "color": str(mrow["color"]),
            "is_hidden": bool(mrow["is_hidden"]),
            "daily_token_limit": mrow["daily_token_limit"],
            "monthly_token_limit": mrow["monthly_token_limit"],
            "daily_quota": _quota_status(today_tokens, daily_limit),
            "monthly_quota": _quota_status(month_tokens, monthly_limit),
        },
        "range": {
            "key": range_key,
            "from": start_str,
            "to": end_str,
            "chart_unit": chart_unit,
        },
        "source": source_filter,
        "overall": overall.to_dict(),
        "series": series,
        "devices": devices_list,
        "models": models_list,
        "sources": sources_list,
    }
