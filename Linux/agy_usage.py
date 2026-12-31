#!/usr/bin/env python3
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeoutError, as_completed
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone as dt_timezone
from decimal import Decimal, ROUND_HALF_UP
import fcntl
import hashlib
import http.client
import ipaddress
import json
import locale
import math
import os
from pathlib import Path
import platform
from queue import Empty, SimpleQueue
import re
import shlex
import shutil
import signal
import socket
import sqlite3
import ssl
import stat
import subprocess
import sys
import tempfile
from threading import Event, Lock, Thread
import time
from time import monotonic, time as wall_time
from unicodedata import category as unicode_category, combining, east_asian_width
from urllib import error as urllib_error, request as urllib_request
from urllib.parse import parse_qs, quote, urlencode, urlparse, urlsplit, urlunsplit
import uuid
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

try:
    import curses
except ImportError:
    curses = None


APP_VERSION = "1.8.1"
UPDATE_REPO = "JidaDiao/antigravity-usage-bar"
UPDATE_CHECK_INTERVAL = 30 * 60
UPDATE_RELEASE_LIMIT = 2 * 1024 * 1024
UPDATE_CHECKSUM_LIMIT = 8 * 1024
UPDATE_SCRIPT_LIMIT = 5 * 1024 * 1024
UPDATE_TRUSTED_HOSTS = frozenset({
    "api.github.com",
    "github.com",
    "codeload.github.com",
    "objects.githubusercontent.com",
    "release-assets.githubusercontent.com",
    "github-releases.githubusercontent.com",
})
APP_VERSION_LINE = re.compile(r'^APP_VERSION\s*=\s*["\']([^"\']+)["\']', re.MULTILINE)
SHA256_HEX = re.compile(r"^[0-9a-fA-F]{64}$")
REPO_SLUG_RE = re.compile(r"^[0-9A-Za-z._-]+/[0-9A-Za-z._-]+$")

TRANSCRIPT = "transcript_full.jsonl"
RANGES = {"cycle": "cycle", "today": 0, "24h": "24h", "7d": 6, "30d": 29, "all": None}
RANGE_LABELS = {"cycle": "本期", "today": "今天", "24h": "近 24h", "7d": "7 天", "30d": "30 天", "all": "全部"}
REMOTE_SUMMARY_RANGES = (("today", 0), ("7d", 6), ("30d", 29), ("all", None))
SOURCES = {"app": "App", "cli": "CLI"}
BREAKDOWNS = ("models", "tasks", "sources")
TOKEN_FIELDS = ("input_tokens", "output_tokens", "cache_read_tokens")
TOKEN_TIERS = (
    (Decimal(10**3), "K"),
    (Decimal(10**6), "M"),
    (Decimal(10**9), "B"),
    (Decimal(10**12), "T"),
)
TIMESTAMP = re.compile(r"([0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2})(?:\.([0-9]+))?(Z|[+-][0-9]{2}:?[0-9]{2})")
DAEMON_FILE = re.compile(r"(?:hub|ls)_[a-f0-9-]+\.json")
ACCOUNT_PATH = "/exa.language_server_pb.LanguageServerService/GetUserStatus"
QUOTA_SUMMARY_PATH = "/exa.language_server_pb.LanguageServerService/RetrieveUserQuotaSummary"
QUOTA_SUMMARY_BODY = b'{"metadata":{"ideName":"antigravity","extensionName":"antigravity","locale":"en"}}'
ACCOUNT_LIMIT = 1024 * 1024
INTERVAL = 5
MAX_SNAPSHOT_AGE = 3 * INTERVAL
SNAPSHOT_VERSION = 5
ACCOUNT_INTERVAL = 30
MAX_STORED_STEPS = 200
HEARTBEAT_FILE = "heartbeat.json"
SKIPPED_CLI_DIRS = frozenset({".git", "node_modules"})
EPOCH = datetime(1970, 1, 1, tzinfo=dt_timezone.utc)
CORE_REPORT_FIELDS = ("overall", "models", "sources", "file_count", "read_failures")
REPORT_FIELDS = ("overall", "models", "sources", "tasks", "file_count", "read_failures")

REMOTE_SYNC_SCHEMA_VERSION = 1
REMOTE_SYNC_TIMEZONE = "Asia/Shanghai"
REMOTE_SYNC_HOURLY_WINDOW_HOURS = 192
CYCLE_REFRESH_INTERVAL = 30
CYCLE_FAMILIES = {"gemini": "Gemini", "claude_gpt": "Claude/GPT", "other": "其他"}
REMOTE_SYNC_DAILY_WINDOW_DAYS = 90
REMOTE_SYNC_TIMEOUT = 10
REMOTE_SYNC_MAX_ERROR_BYTES = 16 * 1024
REMOTE_SYNC_MAX_ERROR_LEN = 200
REMOTE_SYNC_MAX_BACKOFF_MINUTES = 60
REMOTE_SYNC_TRANSIENT_RETRY_DELAYS = (15, 30, 60, 120, 300, 600, 900)
REMOTE_SYNC_RECOVERY_DEBOUNCE = 2.0
REMOTE_SYNC_WAKE_RECOVERY_DELAY = 3.0
REMOTE_SYNC_DEFAULT_INTERVAL = 5
REMOTE_SYNC_CONFIG_FILENAME = "remote-sync.json"
REMOTE_SYNC_STATE_FILENAME = "remote-sync-state.json"

_MODEL_VARIANTS = frozenset({
    "minimal", "low", "medium", "high", "xhigh", "max", "thinking", "byom", "preview", "latest",
})
_MODEL_ACRONYMS = {
    "gpt": "GPT", "byom": "BYOM", "glm": "GLM", "api": "API", "cli": "CLI",
}
_MODEL_PREFIXES = frozenset({"model", "models", "google", "anthropic", "openai"})


@dataclass(frozen=True)
class Response:
    time: datetime
    model: str | None
    tokens: tuple[int, int, int]
    session_id: str = ""
    step_index: int | None = None
    tool_calls: tuple[str, ...] = ()


@dataclass(frozen=True)
class UserInput:
    time: datetime
    session_id: str = ""


@dataclass(frozen=True)
class SessionMetadata:
    title: str | None
    parent_session_id: str | None
    agent_name: str | None


def exact_tokens(value):
    if isinstance(value, float) and not math.isfinite(value):
        return "0"
    if isinstance(value, Decimal):
        return f"{int(value.quantize(Decimal(1), rounding=ROUND_HALF_UP)):,}"
    return f"{int(round(value)):,}"


def _format_decimal_compact(magnitude, fixed_scale=None):
    tier_index = 0
    while tier_index + 1 < len(TOKEN_TIERS) and magnitude >= TOKEN_TIERS[tier_index + 1][0]:
        tier_index += 1

    while True:
        divisor, suffix = TOKEN_TIERS[tier_index]
        scaled = magnitude / divisor
        scale = fixed_scale if fixed_scale is not None else (2 if scaled < Decimal(100) else 1)
        quant = Decimal("1") if scale == 0 else Decimal("1." + "0" * scale)
        rounded = scaled.quantize(quant, rounding=ROUND_HALF_UP)

        if rounded >= Decimal(1000) and tier_index + 1 < len(TOKEN_TIERS):
            tier_index += 1
            continue

        if rounded >= Decimal(1000):
            text = f"{rounded:,.{scale}f}"
        else:
            text = f"{rounded:.{scale}f}"
        if "." in text:
            text = text.rstrip("0").rstrip(".")
        return f"{text}{suffix}"


def _format_compact_number(value, fixed_scale=None):
    if isinstance(value, float) and not math.isfinite(value):
        return "0"
    decimal_value = value if isinstance(value, Decimal) else Decimal(str(value))
    if not decimal_value.is_finite():
        return "0"
    negative = decimal_value < 0
    magnitude = -decimal_value if negative else decimal_value
    sign = "-" if negative else ""
    if magnitude < Decimal(1000):
        rounded_int = int(magnitude.quantize(Decimal(1), rounding=ROUND_HALF_UP))
        if rounded_int < 1000:
            return sign + str(rounded_int)
        # Values like 999.6 round up to 1,000 and should promote cleanly to 1K.
        return sign + _format_decimal_compact(Decimal(rounded_int), fixed_scale=fixed_scale)
    return sign + _format_decimal_compact(magnitude, fixed_scale=fixed_scale)


def compact_tokens(value):
    return _format_compact_number(value, fixed_scale=None)


def compact_axis(value):
    return _format_compact_number(value, fixed_scale=1)


def format_tokens(value, compact=True):
    return compact_tokens(value) if compact else exact_tokens(value)


def _parse_timestamp(raw_time):
    timestamp = TIMESTAMP.fullmatch(raw_time) if isinstance(raw_time, str) else None
    if timestamp is None:
        return None
    base, fraction, offset = timestamp.groups()
    fraction = (fraction or "").ljust(6, "0")[:6]
    offset = "+00:00" if offset == "Z" else offset[:3] + ":" + offset[-2:]
    return datetime.fromisoformat(f"{base}.{fraction}{offset}")


def parse_line(line, session_id=""):
    # Skip full JSON decoding for large non-usage entries such as TOOL_RESULT or THOUGHT.
    if isinstance(line, (bytes, bytearray)):
        if b"PLANNER_RESPONSE" not in line and b"USER_INPUT" not in line:
            return None
    elif isinstance(line, str):
        if "PLANNER_RESPONSE" not in line and "USER_INPUT" not in line:
            return None
    try:
        record = json.loads(line, parse_float=Decimal)
        if not isinstance(record, dict):
            return None
        record_type = record.get("type")
        if record_type == "USER_INPUT":
            time = _parse_timestamp(record.get("created_at"))
            return UserInput(time, session_id) if time is not None else None
        if record_type != "PLANNER_RESPONSE":
            return None
        counts = tuple(record.get(key) for key in TOKEN_FIELDS)
        if all(value is None for value in counts):
            return None
        tokens = []
        for value in counts:
            if value is None:
                tokens.append(0)
            elif (type(value) in (int, Decimal) and 0 <= value <= 2**63 - 1
                  and value == int(value)):
                tokens.append(int(value))
            else:
                return None
        time = _parse_timestamp(record.get("created_at"))
        model = record.get("model")
        if time is None or (model is not None and not isinstance(model, str)):
            return None
        raw_step = record.get("step_index")
        step_index = raw_step if type(raw_step) is int else None
        raw_tools = record.get("tool_calls")
        tool_calls = []
        if isinstance(raw_tools, list):
            for item in raw_tools:
                if isinstance(item, dict) and isinstance(item.get("name"), str):
                    name = item["name"].strip()
                    if name:
                        tool_calls.append(name)
        return Response(time, model, tuple(tokens), session_id, step_index, tuple(tool_calls))
    except (ValueError, ArithmeticError, RecursionError):
        return None


def parse_response(line, session_id=""):
    parsed = parse_line(line, session_id)
    return parsed if isinstance(parsed, Response) else None


def stamp(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def metadata(path):
    try:
        return path.lstat()
    except (FileNotFoundError, NotADirectoryError):
        return None


def is_directory(path):
    info = metadata(path)
    return info is not None and stat.S_ISDIR(info.st_mode)


def regular_stamp(path):
    info = metadata(path)
    if info is None or not stat.S_ISREG(info.st_mode):
        return None
    return stamp(info)


def _read_boundary_sig(descriptor, offset):
    if offset <= 0:
        return (b"", b"")
    head_len = min(64, offset)
    tail_start = max(0, offset - 64)
    tail_len = offset - tail_start
    return (
        os.pread(descriptor, head_len, 0),
        os.pread(descriptor, tail_len, tail_start),
    )


def read_transcript(path, expected_stamp, session_id="", start_offset=0, return_offset=False, expected_boundary=None):
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        info = os.fstat(descriptor)
        expected_dev, expected_ino, _, _ = expected_stamp
        if not stat.S_ISREG(info.st_mode) or info.st_dev != expected_dev or info.st_ino != expected_ino:
            raise OSError("Transcript changed before reading")
        was_reset = False
        effective_offset = start_offset
        if effective_offset < 0 or info.st_size < effective_offset:
            effective_offset = 0
            was_reset = True
        elif effective_offset > 0 and expected_boundary is not None:
            # Detect in-place truncation+rewrite (e.g. O_TRUNC) on the same inode.
            if _read_boundary_sig(descriptor, effective_offset) != expected_boundary:
                effective_offset = 0
                was_reset = True
        if effective_offset > 0:
            os.lseek(descriptor, effective_offset, os.SEEK_SET)
        responses, user_inputs = [], []
        consumed = 0
        with os.fdopen(descriptor, "rb", closefd=False) as stream:
            for line in stream:
                # The writer commits a JSONL record by appending its newline.
                if line.endswith(b"\n"):
                    consumed += len(line)
                    parsed = parse_line(line, session_id)
                    if isinstance(parsed, Response):
                        responses.append(parsed)
                    elif isinstance(parsed, UserInput):
                        user_inputs.append(parsed)
                else:
                    # Leave any unterminated trailing line unconsumed for the next poll.
                    break
        next_offset = effective_offset + consumed
        if return_offset:
            next_boundary = _read_boundary_sig(descriptor, next_offset)
            return responses, user_inputs, next_offset, next_boundary, was_reset
        return responses, user_inputs
    finally:
        os.close(descriptor)


class SessionMetadataReader:
    def __init__(self, root):
        self.databases = (
            ("app", root / "antigravity" / "conversation_summaries.db"),
            ("cli", root / "antigravity-cli" / "conversation_summaries.db"),
        )
        self.cache = {}

    def refresh(self):
        changed = False
        merged = {}
        for source, path in self.databases:
            wal_path = Path(str(path) + "-wal")
            shm_path = Path(str(path) + "-shm")
            if is_directory(path.parent):
                current_stamp = (regular_stamp(path), regular_stamp(wal_path), regular_stamp(shm_path))
            else:
                current_stamp = (None, None, None)
            previous = self.cache.get(source)
            if previous is not None and previous[0] == current_stamp:
                for session_id, item in previous[1].items():
                    merged[(source, session_id)] = item
                continue

            if current_stamp[0] is not None:
                loaded = self._read_database(path)
                if loaded is None:
                    # Keep the previous stamp so transient locks or checkpoints retry on the next poll.
                    if previous is not None:
                        for session_id, item in previous[1].items():
                            merged[(source, session_id)] = item
                    continue
            else:
                loaded = {}

            previous_data = previous[1] if previous is not None else {}
            if previous_data != loaded:
                changed = True
            self.cache[source] = (current_stamp, loaded)
            for session_id, item in loaded.items():
                merged[(source, session_id)] = item
        return merged, changed

    @staticmethod
    def _read_database(path):
        if regular_stamp(path) is None:
            return None
        uri = f"file:{quote(str(path), safe='/')}?mode=ro"
        connection = None
        try:
            connection = sqlite3.connect(uri, uri=True, timeout=0.15)
            connection.execute("PRAGMA query_only = ON;")
            rows = connection.execute(
                "SELECT conversation_id, title, parent_conversation_id, agent_name "
                "FROM conversation_summaries"
            ).fetchall()
            results = {}
            for conversation_id, title, parent_id, agent_name in rows:
                if not isinstance(conversation_id, str):
                    continue
                session_id = conversation_id.strip()
                if not session_id:
                    continue
                clean_title = title.strip() if isinstance(title, str) and title.strip() else None
                clean_parent = parent_id.strip() if isinstance(parent_id, str) and parent_id.strip() else None
                clean_agent = agent_name.strip() if isinstance(agent_name, str) and agent_name.strip() else None
                results[session_id] = SessionMetadata(clean_title, clean_parent, clean_agent)
            return results
        except (sqlite3.Error, OSError):
            return None
        finally:
            if connection is not None:
                connection.close()


@dataclass
class Subtotal:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    responses: int = 0
    tool_calls: int = 0
    user_prompts: int = 0

    @property
    def total_tokens(self):
        return self.input_tokens + self.output_tokens + self.cache_read_tokens

    def add(self, response):
        input_tokens, output_tokens, cache_read_tokens = response.tokens
        self.input_tokens += input_tokens
        self.output_tokens += output_tokens
        self.cache_read_tokens += cache_read_tokens
        self.responses += 1
        self.tool_calls += len(response.tool_calls)

    def merge(self, other):
        self.input_tokens += other.input_tokens
        self.output_tokens += other.output_tokens
        self.cache_read_tokens += other.cache_read_tokens
        self.responses += other.responses
        self.tool_calls += other.tool_calls
        self.user_prompts += other.user_prompts

    def fields(self):
        input_with_cache = self.input_tokens + self.cache_read_tokens
        return {
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "cache_read_tokens": self.cache_read_tokens,
            "total_tokens": self.total_tokens,
            "responses": self.responses,
            "tool_calls": self.tool_calls,
            "user_prompts": self.user_prompts,
            "cache_share": self.cache_read_tokens / input_with_cache if input_with_cache else None,
        }


def summarize_tools(tool_calls):
    counts = {}
    order = []
    for name in tool_calls:
        if name not in counts:
            order.append(name)
            counts[name] = 1
        else:
            counts[name] += 1
    return [{"name": name, "count": counts[name]} for name in order]


def short_session_label(session_id):
    return f"会话 {session_id[:8]}" if session_id else "未命名会话"


def _highest_active_ancestor(key, active_sessions, session_metadata):
    source, current_id = key
    visited = {current_id}
    found = None
    while True:
        meta = session_metadata.get((source, current_id))
        parent_id = meta.parent_session_id if meta is not None else None
        if not parent_id or parent_id in visited:
            break
        visited.add(parent_id)
        parent_key = (source, parent_id)
        if parent_key in active_sessions:
            found = parent_key
        current_id = parent_id
    return found


def _timestamp_us(dt):
    return int((dt.astimezone(dt_timezone.utc) - EPOCH) // timedelta(microseconds=1))


def _sort_steps(entries):
    ordered = sorted(
        entries,
        key=lambda item: (
            _timestamp_us(item[1]),
            item[2]["step_index"] if item[2]["step_index"] is not None else -1,
            item[0],
        ),
        reverse=True,
    )
    return [step for _, _, step in ordered[:MAX_STORED_STEPS]], len(ordered)


def make_report(entries, days_back, today, file_count, read_failures, session_metadata=None, *,
                now=None, cycle=None):
    session_metadata = session_metadata or {}
    windows = None
    next_event = None
    if days_back == "cycle":
        now = now or today
        cycle = cycle or {"source": "calendar_week", "buckets": [], "participants": []}
        windows = _cycle_windows(cycle, now)
        model_windows = {}
        quota_windows = [windows[b["family"]] for b in cycle["buckets"]]
        earliest = min((start for state, start, _ in windows.values() if state != "reset_idle"), default=today)
        trend_start = max(today - timedelta(days=29), min(today, earliest).replace(hour=0, minute=0, second=0, microsecond=0))
        start, end = None, today + timedelta(days=1)
        hourly = False
        buckets = (today - trend_start).days + 1
    elif days_back == "24h":
        ref = now if now is not None else today
        current_hour = ref.replace(minute=0, second=0, microsecond=0)
        start = current_hour - timedelta(hours=23)
        end = current_hour + timedelta(hours=1)
        hourly = True
        trend_start = start
        buckets = 24
    else:
        start = today - timedelta(days=days_back) if days_back is not None else None
        end = today + timedelta(days=1)
        hourly = days_back == 0
        trend_start = start if start is not None else today - timedelta(days=29)
        buckets = 24 if hourly else (today - trend_start).days + 1

    def empty_trend():
        return {"values": [0] * buckets, "responses": [0] * buckets}

    def merge_trends(left, right):
        return {
            "values": [a + b for a, b in zip(left["values"], right["values"])],
            "responses": [a + b for a, b in zip(left["responses"], right["responses"])],
        }

    overall = Subtotal()
    overall_trend = empty_trend()
    models, sources = defaultdict(Subtotal), defaultdict(Subtotal)
    # Per-group trends let the dashboard drill into a single model, source or task.
    model_trends, source_trends = defaultdict(empty_trend), defaultdict(empty_trend)
    sessions = {}
    session_prompts = Counter()
    sequence = 0

    for entry in entries:
        if len(entry) == 2:
            source, responses = entry
            session_id, user_inputs = "", ()
        else:
            source, session_id, responses, user_inputs = entry

        session_windows = set()
        for response in responses:
            if windows:
                if response.model not in model_windows:
                    family = _cycle_family(response.model, format_model_display_name(response.model))
                    model_windows[response.model] = windows[family]
                state, lower, upper = model_windows[response.model]
                session_windows.add((state, lower, upper))
                if response.time > now and (next_event is None or response.time < next_event):
                    next_event = response.time
                if state == "reset_idle" or not lower <= response.time <= upper:
                    continue
            elif start is not None and not start <= response.time < end:
                continue
            sequence += 1
            label = SOURCES[source]
            overall.add(response)
            models[response.model].add(response)
            sources[label].add(response)

            key = (source, response.session_id or session_id)
            acc = sessions.get(key)
            if acc is None:
                acc = {
                    "subtotal": Subtotal(),
                    "trend": empty_trend(),
                    "steps": [],
                    "last_activity_at": response.time,
                }
                sessions[key] = acc
            acc["subtotal"].add(response)
            if response.time > acc["last_activity_at"]:
                acc["last_activity_at"] = response.time
            input_tokens, output_tokens, cache_read_tokens = response.tokens
            acc["steps"].append((sequence, response.time, {
                "time": response.time.isoformat(),
                "step_index": response.step_index,
                "model": response.model,
                "input_tokens": input_tokens,
                "output_tokens": output_tokens,
                "cache_read_tokens": cache_read_tokens,
                "total_tokens": input_tokens + output_tokens + cache_read_tokens,
                "tool_calls": len(response.tool_calls),
                "tool_summaries": summarize_tools(response.tool_calls),
            }))

            if trend_start <= response.time < end:
                local_time = response.time.astimezone(today.tzinfo)
                if hourly:
                    index = int((local_time.replace(minute=0, second=0, microsecond=0) - trend_start).total_seconds() // 3600)
                else:
                    index = (local_time.date() - trend_start.date()).days
                step_total = sum(response.tokens)
                for trend in (overall_trend, model_trends[response.model], source_trends[label], acc["trend"]):
                    trend["values"][index] += step_total
                    trend["responses"][index] += 1

        # USER_INPUT has no model. Count each prompt at most once in the union of
        # its session's windows, even when that session switched model families.
        for user_input in user_inputs:
            if windows:
                if user_input.time > now and (next_event is None or user_input.time < next_event):
                    next_event = user_input.time
                if not any(state != "reset_idle" and lower <= user_input.time <= upper
                           for state, lower, upper in session_windows or quota_windows or windows.values()):
                    continue
            elif start is not None and not start <= user_input.time < end:
                continue
            overall.user_prompts += 1
            session_prompts[(source, user_input.session_id or session_id)] += 1

    for key, count in session_prompts.items():
        if key in sessions:
            sessions[key]["subtotal"].user_prompts = count

    def groups(subtotals, trends):
        sorted_groups = sorted(
            subtotals.items(),
            key=lambda item: (-item[1].total_tokens, item[0] if item[0] is not None else "未知模型", item[0] is not None),
        )
        return [{"name": name, **subtotal.fields(), "trend": trends.get(name) or empty_trend()}
                for name, subtotal in sorted_groups]

    children_by_root = defaultdict(list)
    root_keys = []
    for key in sessions:
        ancestor = _highest_active_ancestor(key, sessions, session_metadata)
        if ancestor is not None:
            children_by_root[ancestor].append(key)
        else:
            root_keys.append(key)

    tasks = []
    for root_key in root_keys:
        source, session_id = root_key
        root = sessions[root_key]
        meta = session_metadata.get(root_key)
        total_subtotal = Subtotal()
        total_subtotal.merge(root["subtotal"])
        combined_trend = {
            "values": list(root["trend"]["values"]),
            "responses": list(root["trend"]["responses"]),
        }
        last_activity_at = root["last_activity_at"]
        root_steps, root_step_count = _sort_steps(root["steps"])

        subagent_entries = []
        for child_key in children_by_root.get(root_key, ()):
            child_source, child_id = child_key
            child = sessions[child_key]
            child_meta = session_metadata.get(child_key)
            total_subtotal.merge(child["subtotal"])
            combined_trend = merge_trends(combined_trend, child["trend"])
            if child["last_activity_at"] > last_activity_at:
                last_activity_at = child["last_activity_at"]
            child_steps, child_step_count = _sort_steps(child["steps"])
            display_name = (
                (child_meta.agent_name if child_meta else None)
                or (child_meta.title if child_meta else None)
                or short_session_label(child_id)
            )
            subagent_id = f"{SOURCES[child_source]}:{child_id}"
            subagent_entries.append((
                -_timestamp_us(child["last_activity_at"]),
                -child["subtotal"].total_tokens,
                subagent_id,
                {
                    "id": subagent_id,
                    "source": SOURCES[child_source],
                    "session_id": child_id,
                    "display_name": display_name,
                    "title": child_meta.title if child_meta else None,
                    "agent_name": child_meta.agent_name if child_meta else None,
                    **child["subtotal"].fields(),
                    "last_activity_at": child["last_activity_at"].isoformat(),
                    "step_count": child_step_count,
                    "steps": child_steps,
                },
            ))

        subagent_entries.sort(key=lambda item: item[:3])
        subagents = [item[3] for item in subagent_entries]

        parent_title = None
        if meta is not None and meta.parent_session_id:
            parent_meta = session_metadata.get((source, meta.parent_session_id))
            parent_title = parent_meta.title if parent_meta is not None else None
        standalone_agent = meta.agent_name if (meta is not None and meta.parent_session_id) else None
        if meta is not None and meta.title:
            display_title = meta.title
        elif meta is not None and meta.agent_name:
            display_title = f"子任务 · {meta.agent_name}"
        else:
            display_title = short_session_label(session_id)

        task_id = f"{SOURCES[source]}:{session_id}"
        tasks.append((
            -_timestamp_us(last_activity_at),
            -total_subtotal.total_tokens,
            task_id,
            {
                "id": task_id,
                "name": display_title,
                "source": SOURCES[source],
                "session_id": session_id,
                "agent_name": standalone_agent,
                "parent_title": parent_title,
                **total_subtotal.fields(),
                "direct_responses": root["subtotal"].responses,
                "last_activity_at": last_activity_at.isoformat(),
                "step_count": root_step_count,
                "steps": root_steps,
                "subagents": subagents,
                "trend": combined_trend,
            },
        ))

    tasks.sort(key=lambda item: item[:3])
    ordered_tasks = [item[3] for item in tasks]

    report = {
        "overall": overall.fields(),
        "models": groups(models, model_trends),
        "sources": groups(sources, source_trends),
        "tasks": ordered_tasks,
        "file_count": file_count,
        "read_failures": read_failures,
        "trend": {"start": trend_start.isoformat(), **overall_trend},
    }
    if windows:
        report["cycle"] = _report_cycle(cycle, windows, models)
        if next_event:
            report["_next_event"] = next_event.isoformat()
    return report


@dataclass(frozen=True)
class TranscriptEntry:
    dev: int
    ino: int
    offset: int
    responses: list
    user_inputs: list
    stamp: tuple
    boundary: tuple | None = None


class Scanner:
    def __init__(self, root):
        self.root = root
        self.cache = {}
        self._tail_cache = {}
        self.metadata_reader = SessionMetadataReader(root)
        self.previous_day = None
        self.previous_hour = None
        self.previous_cycle_key = None
        self.next_event = None
        self.previous_failures = None
        self.reports = None
        self.last_changed = True
        self.last_failures = Counter()

    def _cli_session_id(self, cli_root, path):
        try:
            relative = path.relative_to(cli_root).parts
        except ValueError:
            return path.parent.name
        if "brain" in relative:
            index = relative.index("brain")
            if index + 1 < len(relative) and relative[index + 1] != TRANSCRIPT:
                return relative[index + 1]
        directory_parts = relative[:-1]
        return "/".join(directory_parts) if directory_parts else path.parent.name

    def discover(self, failures):
        app_root = self.root / "antigravity" / "brain"
        try:
            if is_directory(app_root.parent) and is_directory(app_root):
                for session in app_root.iterdir():
                    try:
                        generated = session / ".system_generated"
                        logs = generated / "logs"
                        if is_directory(session) and is_directory(generated) and is_directory(logs):
                            yield logs / TRANSCRIPT, "app", session.name
                    except OSError:
                        failures["app"] += 1
        except OSError:
            failures["app"] += 1

        cli_root = self.root / "antigravity-cli"

        def cli_error(_error):
            failures["cli"] += 1

        try:
            if is_directory(cli_root):
                for directory, dirnames, filenames in os.walk(cli_root, onerror=cli_error):
                    dirnames[:] = [name for name in dirnames if name not in SKIPPED_CLI_DIRS]
                    if TRANSCRIPT in filenames:
                        path = Path(directory) / TRANSCRIPT
                        yield path, "cli", self._cli_session_id(cli_root, path)
        except OSError:
            failures["cli"] += 1

    def scan(self, now, *, cycle=None):
        failures, next_cache, next_tail = Counter(), {}, {}
        session_metadata, metadata_changed = self.metadata_reader.refresh()
        changed = metadata_changed
        for path, source, session_id in self.discover(failures):
            key = (path, source, session_id)
            previous_tail = self._tail_cache.get(key)
            previous = self.cache.get(key)
            try:
                info = metadata(path)
                if info is None or not stat.S_ISREG(info.st_mode):
                    continue
                current_stamp = stamp(info)
                if previous_tail is not None and previous_tail.stamp == current_stamp:
                    next_tail[key] = previous_tail
                    next_cache[key] = (previous_tail.stamp, (previous_tail.responses, previous_tail.user_inputs))
                    continue
                if (
                    previous_tail is not None
                    and previous_tail.dev == info.st_dev
                    and previous_tail.ino == info.st_ino
                    and info.st_size >= previous_tail.offset
                ):
                    result = read_transcript(
                        path,
                        current_stamp,
                        session_id,
                        start_offset=previous_tail.offset,
                        return_offset=True,
                        expected_boundary=previous_tail.boundary,
                    )
                    if len(result) == 5:
                        delta_responses, delta_inputs, next_offset, next_boundary, was_reset = result
                    elif len(result) == 3:
                        delta_responses, delta_inputs, next_offset = result
                        next_boundary = None
                        was_reset = False
                    else:
                        delta_responses, delta_inputs = result
                        next_offset = info.st_size
                        next_boundary = None
                        was_reset = False
                    if was_reset:
                        responses = delta_responses
                        user_inputs = delta_inputs
                        changed = True
                    else:
                        # Build fresh lists so shallow-copied cache snapshots remain immutable for RemoteSyncWorker.
                        responses = previous_tail.responses + delta_responses
                        user_inputs = previous_tail.user_inputs + delta_inputs
                        if delta_responses or delta_inputs:
                            changed = True
                else:
                    result = read_transcript(
                        path,
                        current_stamp,
                        session_id,
                        start_offset=0,
                        return_offset=True,
                    )
                    if len(result) == 5:
                        responses, user_inputs, next_offset, next_boundary, _ = result
                    elif len(result) == 3:
                        responses, user_inputs, next_offset = result
                        next_boundary = None
                    else:
                        responses, user_inputs = result
                        next_offset = info.st_size
                        next_boundary = None
                    changed = True
                entry = TranscriptEntry(
                    info.st_dev, info.st_ino, next_offset, responses, user_inputs, current_stamp, next_boundary
                )
                next_tail[key] = entry
                next_cache[key] = (current_stamp, (responses, user_inputs))
            except OSError:
                failures[source] += 1
                if previous_tail is not None:
                    next_tail[key] = previous_tail
                    next_cache[key] = (previous_tail.stamp, (previous_tail.responses, previous_tail.user_inputs))
                elif previous is not None:
                    next_cache[key] = previous
        changed = changed or self.cache.keys() != next_cache.keys()
        self._tail_cache = next_tail
        self.cache = next_cache
        self.last_failures = Counter(failures)
        today = now.replace(hour=0, minute=0, second=0, microsecond=0)
        current_hour = now.replace(minute=0, second=0, microsecond=0)
        rebuilt = (
            changed
            or today != self.previous_day
            or current_hour != self.previous_hour
            or failures != self.previous_failures
            or self.reports is None
        )
        cycle_key = _cycle_key(cycle)
        self.last_changed = (rebuilt or cycle_key != self.previous_cycle_key
                             or (self.next_event is not None and now >= self.next_event))
        if self.last_changed:
            self.previous_day = today
            self.previous_hour = current_hour
            self.previous_failures = failures
            by_source = {
                source: [
                    (source, session_id, parsed[0], parsed[1])
                    for (_, item_source, session_id), (_, parsed) in self.cache.items()
                    if item_source == source
                ]
                for source in SOURCES
            }
            by_source["all"] = by_source["app"] + by_source["cli"]
            failure_counts = {**failures, "all": sum(failures.values())}
            self.reports = {
                source: {
                    name: (make_report(entries, days, today, len(entries), failure_counts.get(source, 0),
                                       session_metadata, now=now, cycle=cycle)
                           if rebuilt or name == "cycle" else self.reports[source][name])
                    for name, days in RANGES.items()
                }
                for source, entries in by_source.items()
            }
            self.previous_cycle_key = cycle_key
            self.next_event = _cycle_time(self.reports["all"]["cycle"].get("_next_event"), now)
        return {
            "version": SNAPSHOT_VERSION,
            "cycle_key": cycle_key,
            "gemini_root": str(self.root),
            "generated_at": now.isoformat(),
            "reports": self.reports,
        }


def runtime_directory(create=False):
    location = os.environ.get("XDG_RUNTIME_DIR")
    if not location or not Path(location).is_absolute():
        return None
    path = Path(location) / "agy-usage"
    for directory in (path.parent, path):
        if directory == path and create:
            directory.mkdir(mode=0o700, exist_ok=True)
        info = metadata(directory)
        if (info is None or not stat.S_ISDIR(info.st_mode)
                or info.st_uid != os.geteuid() or info.st_mode & 0o077):
            return None
    return path


def _write_json_atomic(directory, filename, payload):
    with tempfile.NamedTemporaryFile(dir=directory, mode="w", encoding="utf-8", delete=False) as scratch:
        temporary = Path(scratch.name)
        try:
            json.dump(payload, scratch, ensure_ascii=False, separators=(",", ":"))
            scratch.close()
            temporary.replace(directory / filename)
        finally:
            temporary.unlink(missing_ok=True)


def write_snapshot(directory, snapshot):
    _write_json_atomic(directory, "usage.json", snapshot)
    (directory / HEARTBEAT_FILE).unlink(missing_ok=True)


def write_heartbeat(directory, root, now):
    _write_json_atomic(directory, HEARTBEAT_FILE, {
        "version": SNAPSHOT_VERSION,
        "gemini_root": str(root),
        "generated_at": now.isoformat(),
    })


def _read_regular_json(path):
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(descriptor, encoding="utf-8") as stream:
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            return None
        return json.load(stream)


def load_snapshot(root, now):
    try:
        directory = runtime_directory()
        if directory is None:
            return None
        snapshot = _read_regular_json(directory / "usage.json")
        if not isinstance(snapshot, dict):
            return None
        generated = datetime.fromisoformat(snapshot["generated_at"])
        now_hour = now.replace(minute=0, second=0, microsecond=0)
        if (snapshot["version"] not in (1, 2, 3, 4, SNAPSHOT_VERSION) or snapshot["gemini_root"] != str(root)
                or not isinstance(snapshot.get("reports"), dict)
                or generated.replace(minute=0, second=0, microsecond=0) != now_hour):
            return None
        effective_generated = generated
        try:
            heartbeat = _read_regular_json(directory / HEARTBEAT_FILE)
            if (isinstance(heartbeat, dict)
                    and heartbeat.get("version") == snapshot["version"]
                    and heartbeat.get("gemini_root") == str(root)):
                hb_generated = datetime.fromisoformat(heartbeat["generated_at"])
                if hb_generated.replace(minute=0, second=0, microsecond=0) == now_hour and hb_generated > effective_generated:
                    effective_generated = hb_generated
                    snapshot["generated_at"] = heartbeat["generated_at"]
        except (OSError, ValueError, TypeError, KeyError, RecursionError):
            pass
        if not 0 <= (now - effective_generated).total_seconds() <= MAX_SNAPSHOT_AGE:
            return None
        return snapshot
    except (OSError, ValueError, TypeError, KeyError, RecursionError):
        return None


def select_report(snapshot, source, usage_range):
    try:
        report = snapshot["reports"][source][usage_range]
        if isinstance(report, dict) and all(field in report for field in CORE_REPORT_FIELDS):
            return report
    except (TypeError, KeyError):
        pass
    return None


def _matches_cycle(snapshot, cycle, now):
    if not snapshot or snapshot.get("version") != SNAPSHOT_VERSION or snapshot.get("cycle_key") != _cycle_key(cycle):
        return False
    report = select_report(snapshot, "all", "cycle")
    if not report or not isinstance(report.get("cycle"), dict):
        return False
    event = _cycle_time(report.get("_next_event"), now)
    return event is None or now < event


def cached_report(root, now, source, usage_range, *, cycle=None):
    snapshot = load_snapshot(root, now)
    if usage_range == "cycle" and not _matches_cycle(snapshot, cycle, now):
        return None
    return select_report(snapshot, source, usage_range)


def serve(root, timezone, sync_config_path=None):
    directory = runtime_directory(create=True)
    if directory is None:
        raise OSError("找不到可用的 XDG_RUNTIME_DIR，请通过 systemd 用户服务启动")
    descriptor = os.open(directory / "service.lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, "r+b"):
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise OSError("已有 agy-usage 服务在运行") from None
        stopped = Event()
        signal.signal(signal.SIGTERM, lambda *_: stopped.set())
        signal.signal(signal.SIGINT, lambda *_: stopped.set())
        if hasattr(signal, "SIGPIPE"):
            # Daemon HTTP connections must receive BrokenPipeError rather than terminating on SIGPIPE.
            signal.signal(signal.SIGPIPE, signal.SIG_IGN)
        scanner = Scanner(root)
        sync_worker = RemoteSyncWorker(root, timezone, stopped, config_path=sync_config_path)
        sync_worker.start()
        snapshot_written = False
        try:
            while not stopped.is_set():
                try:
                    now = datetime.now(timezone)
                    cycle = cycle_for_report(root, now, accounts=(), config_path=sync_config_path)
                    snapshot = scanner.scan(now, cycle=cycle)
                    sync_worker.update_cache(
                        dict(scanner.cache),
                        sum(scanner.last_failures.values()),
                    )
                    if not snapshot_written or scanner.last_changed or not (directory / "usage.json").exists():
                        write_snapshot(directory, snapshot)
                        snapshot_written = True
                    else:
                        # Avoid re-serializing multi-megabyte snapshots when nothing changed.
                        write_heartbeat(directory, root, now)
                except Exception as error:
                    print(f"agy-usage serve: {error}", file=sys.stderr)
                stopped.wait(INTERVAL)
        finally:
            stopped.set()
            sync_worker.join(timeout=3.0)
            (directory / "usage.json").unlink(missing_ok=True)
            (directory / HEARTBEAT_FILE).unlink(missing_ok=True)


def daemon_endpoint(path):
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(descriptor, "rb") as stream:
        info = os.fstat(descriptor)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                or info.st_mode & 0o022 or info.st_size > 65536):
            return None
        raw = stream.read(65537)
        if len(raw) > 65536:
            return None
        endpoint = json.loads(raw)
    pid, port, csrf = endpoint["pid"], endpoint["httpPort"], endpoint["csrfToken"]
    if (type(pid) is not int or pid <= 1 or type(port) is not int or not 1 <= port <= 65535
            or not isinstance(csrf, str) or not csrf or not csrf.isascii() or not csrf.isprintable()):
        return None
    if sys.platform == "darwin":
        try:
            os.kill(pid, 0)
        except OSError:
            return None
    elif Path(f"/proc/{pid}").stat().st_uid != os.geteuid():
        return None
    return port, csrf


def _clean_optional_text(value, max_length=128):
    if not isinstance(value, str):
        return None
    cleaned = value.strip()
    if not cleaned:
        return None
    if max_length is not None and len(cleaned) > max_length:
        return cleaned[:max_length]
    return cleaned


def _clean_reset_time(value):
    cleaned = _clean_optional_text(value, max_length=64)
    if not cleaned:
        return None, None
    parsed = _parse_timestamp(cleaned)
    if parsed is None:
        return None, None
    return cleaned, parsed


_WEEKLY_WINDOW_RE = re.compile(
    r"(?<![a-z0-9])(?:7d|7[_ ]?days?|168h|168[_ ]?hours?|10080m?)(?![a-z0-9])",
    re.IGNORECASE,
)
_DAILY_WINDOW_RE = re.compile(
    r"(?<![a-z0-9])(?:24h|24[_ ]?hours?|1440m?|1[_ ]?day|day)(?![a-z0-9])",
    re.IGNORECASE,
)
_FIVE_HOUR_WINDOW_RE = re.compile(
    r"(?<![a-z0-9])(?:5h|5[_ ]?hours?|five[_ ]?hours?|300m|hours?)(?![a-z0-9])",
    re.IGNORECASE,
)


def _normalize_quota_window(raw_window, reset_dt, now, extra_hints=()):
    hints = [raw_window, *extra_hints]
    for hint in hints:
        cleaned = _clean_optional_text(hint, max_length=64)
        if not cleaned:
            continue
        low = cleaned.lower()
        if "week" in low or _WEEKLY_WINDOW_RE.search(low):
            return "weekly"
        if "daily" in low or _DAILY_WINDOW_RE.search(low):
            return "daily"
        if "session" in low or "hourly" in low or _FIVE_HOUR_WINDOW_RE.search(low):
            return "5h"
    if reset_dt is not None:
        remaining = (reset_dt - now).total_seconds()
        if remaining > 36 * 3600:
            return "weekly"
        if remaining > 6 * 3600:
            return "daily"
        if remaining > 0:
            return "5h"
    first_raw = _clean_optional_text(raw_window, max_length=64)
    if first_raw:
        return first_raw.lower()[:32]
    return "model"


def _model_quota_group_label(label, model_id):
    combined = f"{label or ''} {model_id or ''}".lower()
    if any(tok in combined for tok in ("gemini", "argon", "carbon", "neon", "hydrogen", "orchestrator")):
        return "Gemini Models"
    if any(tok in combined for tok in ("claude", "gpt", "codex", "openai")):
        return "Claude and GPT models"
    return _clean_optional_text(label, max_length=128) or _clean_optional_text(model_id, max_length=128) or "Models"


def _quota_family_key(label, bucket_id=""):
    combined = f"{label or ''} {bucket_id or ''}".lower()
    if any(tok in combined for tok in ("gemini", "argon", "carbon", "neon", "hydrogen", "orchestrator")):
        return "gemini"
    if any(tok in combined for tok in ("claude", "gpt", "3p", "codex", "openai")):
        return "3p"
    return None


def _quota_snapshot_rank(snapshot):
    if not isinstance(snapshot, dict):
        return (-1, -1, -1)
    buckets = snapshot.get("buckets") if isinstance(snapshot.get("buckets"), list) else []
    is_summary = 1 if snapshot.get("source") == "quota_summary" else 0
    has_weekly = 1 if any(isinstance(b, dict) and b.get("window") == "weekly" for b in buckets) else 0
    return (is_summary, has_weekly, len(buckets))


def _pick_better_quota(existing, incoming):
    if existing is None:
        return incoming
    if incoming is None:
        return existing
    return incoming if _quota_snapshot_rank(incoming) > _quota_snapshot_rank(existing) else existing


def _merge_quota_snapshots(summary_snapshot, fallback_snapshot):
    if not summary_snapshot or not summary_snapshot.get("buckets"):
        return fallback_snapshot
    if not fallback_snapshot or not fallback_snapshot.get("buckets"):
        return summary_snapshot
    covered_families = {
        fam
        for b in summary_snapshot["buckets"]
        if (fam := _quota_family_key(b.get("label"), b.get("bucket_id"))) is not None
    }
    combined = list(summary_snapshot["buckets"])
    seen_pairs = {(b.get("label"), b.get("window")) for b in combined}
    for bucket in fallback_snapshot["buckets"]:
        if len(combined) >= 64:
            break
        fam = _quota_family_key(bucket.get("label"), bucket.get("bucket_id"))
        if fam is not None and fam in covered_families:
            continue
        pair = (bucket.get("label"), bucket.get("window"))
        if pair not in seen_pairs:
            seen_pairs.add(pair)
            combined.append(bucket)
    return {
        "observed_at": summary_snapshot["observed_at"],
        "source": summary_snapshot.get("source", "quota_summary"),
        "buckets": combined,
    }


def _extract_dict_text(mapping, keys, max_length=128):
    if not isinstance(mapping, dict):
        return None
    for key in keys:
        val = _clean_optional_text(mapping.get(key), max_length=max_length)
        if val is not None:
            return val
    return None


def _extract_dict_fraction(mapping, keys):
    if not isinstance(mapping, dict):
        return None
    for key in keys:
        raw = mapping.get(key)
        if isinstance(raw, (int, float)) and not isinstance(raw, bool) and math.isfinite(raw):
            return min(max(float(raw), 0.0), 1.0)
    return None


def _parse_quota_summary_snapshot(payload_bytes, now=None):
    """Best-effort parser for /exa.language_server_pb.LanguageServerService/RetrieveUserQuotaSummary."""
    now = now or datetime.now(dt_timezone.utc)
    try:
        root = json.loads(payload_bytes)
    except (ValueError, TypeError):
        return None
    if not isinstance(root, dict):
        return None

    group_keys = ("groups", "quotaGroups", "quota_groups", "modelQuotaGroups", "model_quota_groups", "quotaInfo", "quota_info")
    envelope_keys = ("response", "quotaSummary", "quota_summary", "userQuotaSummary", "user_quota_summary", "summary", "userStatus", "user_status")

    raw_groups = None
    for key in group_keys:
        val = root.get(key)
        if isinstance(val, list) and val:
            raw_groups = val
            break
    if raw_groups is None:
        for env_key in envelope_keys:
            nested = root.get(env_key)
            if isinstance(nested, dict):
                for key in group_keys:
                    val = nested.get(key)
                    if isinstance(val, list) and val:
                        raw_groups = val
                        break
                if raw_groups is not None:
                    break

    if not raw_groups:
        return None

    merged = []
    index_by_key = {}
    for group in raw_groups:
        if not isinstance(group, dict):
            continue
        group_label = (
            _extract_dict_text(
                group,
                ("displayName", "display_name", "name", "title", "label", "groupName", "group_name", "id", "groupId", "group_id"),
                max_length=128,
            )
            or "Models"
        )
        raw_buckets = None
        for bkey in ("buckets", "windows", "limits", "quotas", "quotaBuckets", "quota_buckets"):
            val = group.get(bkey)
            if isinstance(val, list):
                raw_buckets = val
                break
        if raw_buckets is None:
            if (
                _extract_dict_fraction(group, ("remainingFraction", "remaining_fraction")) is not None
                or _extract_dict_text(group, ("resetTime", "reset_time"), max_length=64) is not None
            ):
                raw_buckets = [group]
            else:
                continue

        for bucket in raw_buckets:
            if not isinstance(bucket, dict):
                continue
            reset_time, reset_dt = _clean_reset_time(_extract_dict_text(bucket, ("resetTime", "reset_time"), max_length=64))
            fraction = _extract_dict_fraction(bucket, ("remainingFraction", "remaining_fraction"))
            if fraction is None:
                if reset_dt is not None:
                    # Proto3 omits default 0.0 float values when a valid resetTime marks an exhausted window.
                    fraction = 0.0
                else:
                    continue
            raw_window = _extract_dict_text(
                bucket,
                ("window", "windowType", "window_type", "windowDuration", "window_duration", "period", "cadence"),
                max_length=64,
            )
            raw_bucket_id = _extract_dict_text(bucket, ("bucketId", "bucket_id", "id"), max_length=128)
            raw_bucket_name = _extract_dict_text(bucket, ("displayName", "display_name", "name", "label"), max_length=128)
            window = _normalize_quota_window(
                raw_window,
                reset_dt,
                now,
                extra_hints=(raw_bucket_id, raw_bucket_name),
            )
            rounded = round(fraction, 4)
            fallback_id = f"{group_label.lower().replace(' ', '-')}-{window}"[:128]
            bucket_id = raw_bucket_id or fallback_id
            _merge_quota_bucket(
                merged,
                index_by_key,
                (group_label, window),
                {
                    "bucket_id": bucket_id,
                    "label": group_label,
                    "window": window,
                    "remaining_fraction": rounded,
                    "reset_time": reset_time,
                },
                reset_dt,
            )

    buckets = [item[0] for item in merged]
    if not buckets:
        return None
    try:
        shanghai_tz = ZoneInfo(REMOTE_SYNC_TIMEZONE)
    except ZoneInfoNotFoundError:
        shanghai_tz = dt_timezone(timedelta(hours=8))
    return {
        "observed_at": format_iso_shanghai(now, shanghai_tz),
        "source": "quota_summary",
        "buckets": buckets,
    }


def _merge_quota_bucket(merged, index_by_key, key, bucket_dict, reset_dt):
    if key in index_by_key:
        idx = index_by_key[key]
        prev_bucket, prev_dt = merged[idx]
        merged_frac = min(prev_bucket["remaining_fraction"], bucket_dict["remaining_fraction"])
        if prev_dt is not None and reset_dt is not None:
            merged_reset, merged_dt = (
                (prev_bucket["reset_time"], prev_dt) if prev_dt <= reset_dt else (bucket_dict["reset_time"], reset_dt)
            )
        elif prev_dt is not None:
            merged_reset, merged_dt = prev_bucket["reset_time"], prev_dt
        elif reset_dt is not None:
            merged_reset, merged_dt = bucket_dict["reset_time"], reset_dt
        else:
            merged_reset, merged_dt = None, None
        merged[idx] = (
            {
                **prev_bucket,
                "remaining_fraction": merged_frac,
                "reset_time": merged_reset,
            },
            merged_dt,
        )
    elif len(merged) < 64:
        index_by_key[key] = len(merged)
        merged.append((bucket_dict, reset_dt))


_ULTRA_20X_RE = re.compile(r"(?<![0-9a-z])20x(?![0-9a-z])", re.IGNORECASE)
_ULTRA_5X_RE = re.compile(r"(?<![0-9a-z])5x(?![0-9a-z])", re.IGNORECASE)


def _extract_ultra_multiplier(hints):
    joined = " ".join(hints)
    if not joined:
        return None
    if _ULTRA_20X_RE.search(joined):
        return "20x"
    if _ULTRA_5X_RE.search(joined):
        return "5x"
    return None


def _fallback_tier_name(tier_id):
    if not tier_id:
        return None
    low = tier_id.lower()
    if "ultra" in low:
        return "Google AI Ultra"
    if "pro" in low:
        return "Google AI Pro"
    if "free" in low or "starter" in low:
        return "Free"
    return None


def _extract_account_metadata(status, now=None):
    """Best-effort extraction of tier and local quota snapshot from GetUserStatus.userStatus."""
    if not isinstance(status, dict):
        return {}
    now = now or datetime.now(dt_timezone.utc)
    meta = {}

    user_tier = status.get("userTier") if isinstance(status.get("userTier"), dict) else {}
    plan_status = status.get("planStatus") if isinstance(status.get("planStatus"), dict) else {}
    plan_info = plan_status.get("planInfo") if isinstance(plan_status.get("planInfo"), dict) else {}
    top_tier = _clean_optional_text(status.get("tier"), max_length=128)

    tier_id = (
        _clean_optional_text(user_tier.get("id"), max_length=128)
        or _clean_optional_text(plan_info.get("tier"), max_length=128)
        or top_tier
    )
    base_tier_name = (
        _clean_optional_text(user_tier.get("preferredName"), max_length=128)
        or _clean_optional_text(user_tier.get("name"), max_length=128)
        or _clean_optional_text(plan_info.get("displayName"), max_length=128)
        or _clean_optional_text(plan_info.get("planName"), max_length=128)
        or _fallback_tier_name(tier_id)
        or top_tier
    )
    hint_candidates = [
        val for val in (
            _clean_optional_text(user_tier.get("id"), max_length=256),
            _clean_optional_text(user_tier.get("preferredName"), max_length=256),
            _clean_optional_text(user_tier.get("name"), max_length=256),
            _clean_optional_text(user_tier.get("description"), max_length=256),
            _clean_optional_text(plan_info.get("tier"), max_length=256),
            _clean_optional_text(plan_info.get("displayName"), max_length=256),
            _clean_optional_text(plan_info.get("planName"), max_length=256),
            _clean_optional_text(plan_info.get("description"), max_length=256),
            top_tier,
        ) if val
    ]
    tier_name = base_tier_name
    multiplier = _extract_ultra_multiplier(hint_candidates)
    if multiplier:
        is_ultra_context = "ultra" in (tier_name or "").lower() or "ultra" in " ".join(hint_candidates).lower()
        if is_ultra_context:
            if tier_name:
                if not _extract_ultra_multiplier([tier_name]):
                    tier_name = _clean_optional_text(f"{tier_name} {multiplier}", max_length=128)
            else:
                tier_name = f"Google AI Ultra {multiplier}"

    if tier_id:
        meta["tier_id"] = tier_id
    if tier_name:
        meta["tier_name"] = tier_name

    merged = []
    index_by_key = {}
    quota_source = "quota_summary"

    # Shape A: userStatus.quotaInfo: [{ displayName, buckets: [...] }]
    raw_groups = status.get("quotaInfo")
    if isinstance(raw_groups, list):
        for group in raw_groups:
            if not isinstance(group, dict):
                continue
            group_label = _clean_optional_text(group.get("displayName"), max_length=128) or "Models"
            raw_buckets = group.get("buckets")
            if not isinstance(raw_buckets, list):
                continue
            for bucket in raw_buckets:
                if not isinstance(bucket, dict):
                    continue
                reset_time, reset_dt = _clean_reset_time(bucket.get("resetTime"))
                raw_frac = bucket.get("remainingFraction")
                if isinstance(raw_frac, (int, float)) and not isinstance(raw_frac, bool) and math.isfinite(raw_frac):
                    fraction = min(max(float(raw_frac), 0.0), 1.0)
                elif reset_dt is not None:
                    # Proto3 omits default 0.0 float values when a valid resetTime marks an exhausted window.
                    fraction = 0.0
                else:
                    continue
                raw_bucket_id = _clean_optional_text(bucket.get("bucketId"), max_length=128)
                raw_bucket_name = _clean_optional_text(bucket.get("displayName"), max_length=128)
                window = _normalize_quota_window(
                    bucket.get("window"),
                    reset_dt,
                    now,
                    extra_hints=(raw_bucket_id, raw_bucket_name),
                )
                rounded = round(fraction, 4)
                fallback_id = f"{group_label.lower().replace(' ', '-')}-{window}"[:128]
                bucket_id = raw_bucket_id or fallback_id
                dedup_key = (bucket_id, window)
                _merge_quota_bucket(
                    merged,
                    index_by_key,
                    dedup_key,
                    {
                        "bucket_id": bucket_id,
                        "label": group_label,
                        "window": window,
                        "remaining_fraction": rounded,
                        "reset_time": reset_time,
                    },
                    reset_dt,
                )

    # Shape B: userStatus.cascadeModelConfigData.clientModelConfigs[].quotaInfo
    if not merged:
        quota_source = "model_configs_fallback"
        cascade = status.get("cascadeModelConfigData")
        configs = cascade.get("clientModelConfigs") if isinstance(cascade, dict) else None
        if isinstance(configs, list):
            for cfg in configs:
                if not isinstance(cfg, dict):
                    continue
                qinfo = cfg.get("quotaInfo")
                if not isinstance(qinfo, dict):
                    continue
                reset_time, reset_dt = _clean_reset_time(qinfo.get("resetTime"))
                raw_frac = qinfo.get("remainingFraction")
                if isinstance(raw_frac, (int, float)) and not isinstance(raw_frac, bool) and math.isfinite(raw_frac):
                    fraction = min(max(float(raw_frac), 0.0), 1.0)
                elif reset_dt is not None:
                    fraction = 0.0
                else:
                    continue
                model_obj = cfg.get("modelOrAlias") if isinstance(cfg.get("modelOrAlias"), dict) else {}
                group_label = _model_quota_group_label(cfg.get("label"), model_obj.get("model"))
                window = _normalize_quota_window(None, reset_dt, now)
                rounded = round(fraction, 4)
                bucket_id = f"{group_label.lower().replace(' ', '-')}-{window}"[:128]
                dedup_key = (group_label, window)
                _merge_quota_bucket(
                    merged,
                    index_by_key,
                    dedup_key,
                    {
                        "bucket_id": bucket_id,
                        "label": group_label,
                        "window": window,
                        "remaining_fraction": rounded,
                        "reset_time": reset_time,
                    },
                    reset_dt,
                )

    buckets = [item[0] for item in merged]
    if buckets:
        try:
            shanghai_tz = ZoneInfo(REMOTE_SYNC_TIMEZONE)
        except ZoneInfoNotFoundError:
            shanghai_tz = dt_timezone(timedelta(hours=8))
        meta["quota"] = {
            "observed_at": format_iso_shanghai(now, shanghai_tz),
            "source": quota_source,
            "buckets": buckets,
        }
    return meta


def _parse_user_status_account(payload_bytes, now=None):
    status = json.loads(payload_bytes)["userStatus"]
    name = status["name"].strip()
    email = status["email"].strip()
    if name and re.fullmatch(r"[^@\s]+@[^@\s]+", email) and email.isprintable():
        account = {"name": name, "email": email}
        try:
            account.update(_extract_account_metadata(status, now=now))
        except Exception:
            # Never fail account identity extraction on unexpected internal quota fields.
            pass
        return account
    return None


def _post_daemon_json(port, csrf, rpc_path, body=b"{}"):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
    try:
        conn.request("POST", rpc_path, body=body, headers={
            "Content-Type": "application/json", "Connect-Protocol-Version": "1",
            "x-codeium-csrf-token": csrf,
        })
        response = conn.getresponse()
        if response.status != 200:
            return None
        payload = response.read(ACCOUNT_LIMIT + 1)
        if len(payload) > ACCOUNT_LIMIT:
            return None
        return payload
    finally:
        conn.close()


def _query_account_endpoint(path):
    try:
        endpoint = daemon_endpoint(path)
        if endpoint is None:
            return None
        port, csrf = endpoint
        # Direct loopback connection. The daemon's request token stays inside this process.
        payload = _post_daemon_json(port, csrf, ACCOUNT_PATH, body=b"{}")
        if payload is None:
            return None
        account = _parse_user_status_account(payload)
        if account is None:
            return None

        # Prefer RetrieveUserQuotaSummary for canonical Gemini & Claude/GPT weekly + 5h buckets;
        # fall back to GetUserStatus model-config buckets when unsupported.
        summary_snapshot = None
        for summary_body in (QUOTA_SUMMARY_BODY, b"{}"):
            try:
                summary_payload = _post_daemon_json(port, csrf, QUOTA_SUMMARY_PATH, body=summary_body)
            except (OSError, http.client.HTTPException):
                summary_payload = None
            if summary_payload is not None:
                summary_snapshot = _parse_quota_summary_snapshot(summary_payload)
                if summary_snapshot is not None:
                    break

        merged_quota = _merge_quota_snapshots(summary_snapshot, account.get("quota"))
        if merged_quota is not None:
            account["quota"] = merged_quota
        return account
    except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError, RecursionError,
            http.client.HTTPException):
        # Stale descriptors, logged-out sessions and incompatible versions produce no identity.
        return None
    return None


_ACCOUNT_PROBE_POOL = None
_ACCOUNT_PROBE_POOL_LOCK = Lock()


def _get_account_probe_pool():
    global _ACCOUNT_PROBE_POOL
    with _ACCOUNT_PROBE_POOL_LOCK:
        if _ACCOUNT_PROBE_POOL is None:
            _ACCOUNT_PROBE_POOL = ThreadPoolExecutor(
                max_workers=4,
                thread_name_prefix="agy-account-probe",
            )
        return _ACCOUNT_PROBE_POOL


def current_accounts(root):
    directory = root / "antigravity" / "daemon"
    try:
        if not is_directory(directory.parent) or not is_directory(directory):
            return []
        candidates = [path for path in sorted(directory.iterdir()) if DAEMON_FILE.fullmatch(path.name) is not None]
    except OSError:
        return []
    if not candidates:
        return []
    if len(candidates) == 1:
        results = [_query_account_endpoint(candidates[0])]
    else:
        results = []
        pool = _get_account_probe_pool()
        futures = [pool.submit(_query_account_endpoint, path) for path in candidates]
        try:
            for future in as_completed(futures, timeout=4.0):
                try:
                    results.append(future.result())
                except Exception:
                    continue
        except (TimeoutError, FuturesTimeoutError):
            for future in futures:
                future.cancel()
    # Sort before case-insensitive deduplication so concurrent probe order stays deterministic.
    deduped = []
    by_email = {}
    for account in sorted(
        (item for item in results if item is not None),
        key=lambda item: (item["name"], item["email"]),
    ):
        key = account["email"].casefold()
        if key not in by_email:
            entry = dict(account)
            by_email[key] = entry
            deduped.append(entry)
        else:
            existing = by_email[key]
            for opt_key in ("tier_id", "tier_name"):
                if opt_key not in existing and opt_key in account:
                    existing[opt_key] = account[opt_key]
            picked_quota = _pick_better_quota(existing.get("quota"), account.get("quota"))
            if picked_quota is not None:
                existing["quota"] = picked_quota
    return deduped


def printable(value):
    return "".join(character if character.isprintable() else " " for character in value)


def display_accounts(accounts):
    if accounts:
        for account in accounts:
            print(f'账号  {printable(account["name"])}  <{printable(account["email"])}>')
    else:
        print("账号  当前账号不可用")


# ---- Remote usage push (Schema v1) ----------------------------------------------------------


class RemoteSyncError(Exception):
    def __init__(self, message, status_code=None, is_auth_error=False, is_transient=False):
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.is_auth_error = is_auth_error
        self.is_transient = bool(is_transient)


def format_model_display_name(model_id):
    if not isinstance(model_id, str) or not model_id.strip():
        return "未知模型"
    raw = model_id.strip()
    lower = raw.lower()
    base = lower.split("/")[-1]
    tokens = [tok for tok in re.split(r"[-_\s]+", base) if tok]
    while len(tokens) > 1 and tokens[0] in _MODEL_PREFIXES:
        tokens.pop(0)
    tokens = [tok for tok in tokens if not (len(tok) >= 6 and tok.isdigit())]

    variant = None
    if len(tokens) > 1 and tokens[-1] in _MODEL_VARIANTS:
        last = tokens.pop()
        variant = _MODEL_ACRONYMS.get(last, last)

    words = []
    previous_was_number = False
    for tok in tokens:
        is_number = tok.isdigit()
        if is_number and previous_was_number and words:
            words[-1] = f"{words[-1]}.{tok}"
        else:
            words.append(_MODEL_ACRONYMS.get(tok, tok[:1].upper() + tok[1:]))
        previous_was_number = is_number

    name = " ".join(words) if words else raw
    if variant:
        return f"{name} ({variant})"
    return name


def format_iso_shanghai(dt, timezone):
    return dt.astimezone(timezone).replace(microsecond=0).isoformat()


def remote_sync_config_dir():
    xdg = os.environ.get("XDG_CONFIG_HOME", "").strip()
    if xdg and Path(xdg).is_absolute():
        return Path(xdg) / "agy-usage"
    return Path.home() / ".config" / "agy-usage"


def remote_sync_config_path(override=None):
    if override is not None:
        return Path(override).expanduser().absolute()
    return remote_sync_config_dir() / REMOTE_SYNC_CONFIG_FILENAME


def remote_sync_state_path(config_path=None):
    return remote_sync_config_path(config_path).parent / REMOTE_SYNC_STATE_FILENAME


@contextmanager
def _remote_sync_lock(config_path, restrict_dir=True):
    path = remote_sync_config_path(config_path)
    directory = path.parent
    directory.mkdir(parents=True, exist_ok=True, mode=0o700 if restrict_dir else 0o755)
    if restrict_dir:
        try:
            os.chmod(directory, 0o700)
        except OSError:
            pass
    lock_path = directory / f".{path.name}.lock"
    fd = os.open(lock_path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        try:
            os.fchmod(fd, 0o600)
        except OSError:
            pass
        fcntl.flock(fd, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


def _write_private_json_atomic(path, payload, restrict_dir=True):
    directory = path.parent
    directory.mkdir(parents=True, exist_ok=True, mode=0o700 if restrict_dir else 0o755)
    if restrict_dir:
        try:
            os.chmod(directory, 0o700)
        except OSError:
            pass
    data = (json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")
    temp_path = directory / f".{path.name}.{uuid.uuid4().hex}.tmp"
    fd = os.open(temp_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    replaced = False
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            try:
                os.fsync(stream.fileno())
            except OSError:
                pass
            try:
                os.fchmod(stream.fileno(), 0o600)
            except OSError:
                pass
        os.replace(temp_path, path)
        replaced = True
    finally:
        if not replaced:
            try:
                temp_path.unlink(missing_ok=True)
            except OSError:
                pass


def _read_private_json(path):
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(descriptor, "rb") as stream:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode) or info.st_size > 1024 * 1024:
            return None
        return json.loads(stream.read().decode("utf-8"))


def default_remote_sync_config(device_id=None):
    return {
        "enabled": False,
        "endpoint_url": "",
        "token": "",
        "interval_minutes": REMOTE_SYNC_DEFAULT_INTERVAL,
        "member_display_name": "",
        "device_label": "",
        "device_id": device_id or str(uuid.uuid4()),
        "cached_accounts": [],
        "account_observed_at": None,
    }


def _is_valid_device_id(value):
    return isinstance(value, str) and bool(value) and all(0x21 <= ord(ch) <= 0x7E for ch in value)


def _normalize_quota_snapshot(raw):
    if not isinstance(raw, dict):
        return None
    observed_at, obs_dt = _clean_reset_time(raw.get("observed_at"))
    source = _clean_optional_text(raw.get("source"), max_length=32) or "live"
    raw_buckets = raw.get("buckets")
    if not observed_at or obs_dt is None or not isinstance(raw_buckets, list):
        return None
    merged = []
    index_by_key = {}
    for item in raw_buckets:
        if not isinstance(item, dict):
            continue
        bucket_id = _clean_optional_text(item.get("bucket_id"), max_length=128)
        label = _clean_optional_text(item.get("label"), max_length=128)
        window = _clean_optional_text(item.get("window"), max_length=32) or "unknown"
        frac = item.get("remaining_fraction")
        if not bucket_id or not label or not isinstance(frac, (int, float)) or isinstance(frac, bool):
            continue
        if not math.isfinite(frac):
            continue
        reset_time, reset_dt = _clean_reset_time(item.get("reset_time"))
        _merge_quota_bucket(
            merged,
            index_by_key,
            (bucket_id, window),
            {
                "bucket_id": bucket_id,
                "label": label,
                "window": window,
                "remaining_fraction": round(min(max(float(frac), 0.0), 1.0), 4),
                "reset_time": reset_time,
            },
            reset_dt,
        )
    buckets = [entry[0] for entry in merged]
    if not buckets:
        return None
    return {"observed_at": observed_at, "source": source, "buckets": buckets}


def _normalize_cached_accounts(raw, keep_quota=False):
    if not isinstance(raw, list):
        return []
    cleaned = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        name = item.get("name")
        email = item.get("email")
        if isinstance(name, str) and isinstance(email, str):
            name, email = name.strip(), email.strip()
            if name and email:
                entry = {"name": name, "email": email}
                tier_id = _clean_optional_text(item.get("tier_id"))
                tier_name = _clean_optional_text(item.get("tier_name"))
                if tier_id:
                    entry["tier_id"] = tier_id
                if tier_name:
                    entry["tier_name"] = tier_name
                if keep_quota:
                    quota = _normalize_quota_snapshot(item.get("quota"))
                    if quota is not None:
                        entry["quota"] = quota
                cleaned.append(entry)
    cleaned.sort(key=lambda item: (item["name"], item["email"]))
    accounts = []
    by_email = {}
    for item in cleaned:
        key = item["email"].casefold()
        if key not in by_email:
            by_email[key] = item
            accounts.append(item)
        else:
            existing = by_email[key]
            for opt_key in ("tier_id", "tier_name"):
                if opt_key not in existing and opt_key in item:
                    existing[opt_key] = item[opt_key]
            picked_quota = _pick_better_quota(existing.get("quota"), item.get("quota"))
            if picked_quota is not None:
                existing["quota"] = picked_quota
    return accounts


def normalize_remote_sync_config(raw):
    base = default_remote_sync_config()
    if not isinstance(raw, dict):
        return base
    enabled = bool(raw.get("enabled", False))
    endpoint_url = raw.get("endpoint_url") if isinstance(raw.get("endpoint_url"), str) else ""
    token = raw.get("token") if isinstance(raw.get("token"), str) else ""
    interval = raw.get("interval_minutes", REMOTE_SYNC_DEFAULT_INTERVAL)
    if type(interval) is not int:
        interval = REMOTE_SYNC_DEFAULT_INTERVAL
    interval = min(max(interval, 1), 1440)
    member_name = raw.get("member_display_name") if isinstance(raw.get("member_display_name"), str) else ""
    device_label = raw.get("device_label") if isinstance(raw.get("device_label"), str) else ""
    raw_device_id = raw.get("device_id") if isinstance(raw.get("device_id"), str) else ""
    device_id = raw_device_id.strip()
    if not _is_valid_device_id(device_id):
        device_id = base["device_id"]
    cached_accounts = _normalize_cached_accounts(raw.get("cached_accounts"))
    observed_at = raw.get("account_observed_at")
    if not isinstance(observed_at, str) or not observed_at.strip():
        observed_at = None
    return {
        "enabled": enabled,
        "endpoint_url": endpoint_url,
        "token": token,
        "interval_minutes": interval,
        "member_display_name": member_name,
        "device_label": device_label,
        "device_id": device_id,
        "cached_accounts": cached_accounts,
        "account_observed_at": observed_at,
    }


def load_remote_sync_config_checked(config_path=None, create_if_missing=True):
    """Returns `(config, load_error)`. Distinguishes missing files from corrupt/unreadable ones."""
    path = remote_sync_config_path(config_path)
    try:
        raw = _read_private_json(path)
        if not isinstance(raw, dict):
            return default_remote_sync_config(), f"配置文件格式无效或非常规文件：{path}"
        return normalize_remote_sync_config(raw), None
    except FileNotFoundError:
        if not create_if_missing:
            return default_remote_sync_config(), None
        try:
            with _remote_sync_lock(path):
                try:
                    raw = _read_private_json(path)
                    if isinstance(raw, dict):
                        return normalize_remote_sync_config(raw), None
                    return default_remote_sync_config(), f"配置文件格式无效或非常规文件：{path}"
                except FileNotFoundError:
                    config = default_remote_sync_config()
                    _write_private_json_atomic(path, config)
                    return config, None
        except (OSError, ValueError, TypeError, RecursionError) as error:
            return default_remote_sync_config(), f"无法初始化配置文件 {path}：{error}"
    except (OSError, ValueError, TypeError, RecursionError) as error:
        return default_remote_sync_config(), f"无法读取或解析配置文件 {path}：{error}"


def load_remote_sync_config(config_path=None, create_if_missing=True):
    config, _ = load_remote_sync_config_checked(config_path, create_if_missing=create_if_missing)
    return config


def save_remote_sync_config(config, config_path=None):
    path = remote_sync_config_path(config_path)
    normalized = normalize_remote_sync_config(config)
    _write_private_json_atomic(path, normalized)
    return normalized


def _parse_bool_env(value):
    lowered = value.strip().lower()
    if lowered in ("1", "true", "yes", "on"):
        return True
    if lowered in ("0", "false", "no", "off"):
        return False
    return None


def resolve_effective_sync_config(config, env=None):
    env = os.environ if env is None else env
    effective = dict(config)
    if "AGY_SYNC_ENABLED" in env:
        parsed = _parse_bool_env(env["AGY_SYNC_ENABLED"])
        if parsed is not None:
            effective["enabled"] = parsed
    if "AGY_SYNC_URL" in env:
        effective["endpoint_url"] = env["AGY_SYNC_URL"]
    if "AGY_SYNC_TOKEN" in env:
        effective["token"] = env["AGY_SYNC_TOKEN"]
    if "AGY_SYNC_INTERVAL" in env:
        try:
            minutes = int(env["AGY_SYNC_INTERVAL"].strip())
            effective["interval_minutes"] = min(max(minutes, 1), 1440)
        except ValueError:
            pass
    if "AGY_SYNC_MEMBER" in env:
        effective["member_display_name"] = env["AGY_SYNC_MEMBER"]
    if "AGY_SYNC_DEVICE" in env:
        effective["device_label"] = env["AGY_SYNC_DEVICE"]
    return normalize_remote_sync_config(effective)


def load_remote_sync_state(config_path=None):
    path = remote_sync_state_path(config_path)
    try:
        data = _read_private_json(path)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError, TypeError, RecursionError):
        return {}


def save_remote_sync_state(state, config_path=None):
    path = remote_sync_state_path(config_path)
    try:
        _write_private_json_atomic(path, state)
    except OSError:
        pass


def validate_sync_url(raw):
    if not isinstance(raw, str):
        return None, "请先填写服务器地址"
    trimmed = raw.strip()
    if not trimmed:
        return None, "请先填写服务器地址"
    if any(ch.isspace() or ord(ch) < 0x20 or ord(ch) == 0x7F for ch in trimmed):
        return None, "地址不能包含空格或控制字符"
    try:
        parsed = urlparse(trimmed)
    except ValueError:
        return None, "服务器地址格式无效"
    scheme = (parsed.scheme or "").lower()
    if scheme not in ("http", "https"):
        return None, "地址需以 http:// 或 https:// 开头"
    if not parsed.hostname:
        return None, "地址缺少有效的主机名或 IP"
    try:
        port = parsed.port
    except ValueError:
        return None, "端口号无效"
    if port is not None and not (1 <= port <= 65535):
        return None, "端口号无效"
    return trimmed, None


def validate_sync_token(raw):
    if raw is None:
        return "", None
    if not isinstance(raw, str):
        return None, "Token 格式无效"
    trimmed = raw.strip()
    if not trimmed:
        return "", None
    if any(ord(ch) < 0x20 or ord(ch) >= 0x7F for ch in trimmed):
        return None, "Token 不能包含换行、控制字符或非 ASCII 字符"
    return trimmed, None


def mask_secret(token):
    trimmed = (token or "").strip()
    if not trimmed:
        return ""
    if len(trimmed) <= 8:
        return "****"
    return f"{trimmed[:4]}…{trimmed[-4:]}"


def _read_linux_os_version():
    os_release = Path("/etc/os-release")
    try:
        text = os_release.read_text(encoding="utf-8", errors="ignore")
        values = {}
        for line in text.splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            val = val.strip().strip('"').strip("'")
            values[key.strip()] = val
        if values.get("PRETTY_NAME"):
            return values["PRETTY_NAME"]
        if values.get("NAME") and values.get("VERSION_ID"):
            return f'{values["NAME"]} {values["VERSION_ID"]}'
    except OSError:
        pass
    return f"{platform.system()} {platform.release()}".strip()


def collect_device_info():
    try:
        hostname = socket.gethostname().strip()
    except OSError:
        hostname = ""
    if sys.platform == "darwin":
        plat = "macos"
        mac_ver = platform.mac_ver()[0]
        os_version = f"macOS {mac_ver}" if mac_ver else f"macOS {platform.release()}"
    else:
        plat = "linux"
        os_version = _read_linux_os_version()
    return {
        "hostname": hostname or plat,
        "platform": plat,
        "os_version": os_version,
        "arch": platform.machine() or "unknown",
        "client_kind": "linux-cli",
        "client_version": APP_VERSION,
    }


def _metrics_dict(subtotal, include_prompts=False):
    raw = subtotal.fields()
    fields = {
        "input_tokens": raw["input_tokens"],
        "output_tokens": raw["output_tokens"],
        "cache_read_tokens": raw["cache_read_tokens"],
        "total_tokens": raw["total_tokens"],
        "cache_share": raw["cache_share"],
        "responses": raw["responses"],
        "tool_calls": raw["tool_calls"],
    }
    if include_prompts:
        fields["user_prompts"] = raw["user_prompts"]
    return fields


def _build_remote_range_summary(cache, days_back, today):
    start = today - timedelta(days=days_back) if days_back is not None else None
    end = today + timedelta(days=1)

    overall = Subtotal()
    by_model = defaultdict(Subtotal)
    by_source = defaultdict(Subtotal)

    for (_, source_key, _), (_, parsed) in cache.items():
        responses, user_inputs = parsed
        source_label = SOURCES[source_key]
        for user_input in user_inputs:
            if start is not None and not start <= user_input.time < end:
                continue
            overall.user_prompts += 1
            by_source[source_label].user_prompts += 1
        for response in responses:
            if start is not None and not start <= response.time < end:
                continue
            overall.add(response)
            by_model[response.model].add(response)
            by_source[source_label].add(response)

    models = []
    for model_id, subtotal in sorted(
        by_model.items(),
        key=lambda item: (-item[1].total_tokens, format_model_display_name(item[0]), item[0] or ""),
    ):
        models.append({
            "model": model_id,
            "display_name": format_model_display_name(model_id),
            **_metrics_dict(subtotal, include_prompts=False),
        })

    sources = []
    for source_label, subtotal in sorted(
        by_source.items(),
        key=lambda item: (-item[1].total_tokens, item[0]),
    ):
        sources.append({
            "source": source_label,
            **_metrics_dict(subtotal, include_prompts=True),
        })

    return {
        "overall": _metrics_dict(overall, include_prompts=True),
        "models": models,
        "sources": sources,
    }


def build_remote_usage(cache, read_failures, now, timezone):
    local_now = now.astimezone(timezone)
    today = local_now.replace(hour=0, minute=0, second=0, microsecond=0)
    current_hour = local_now.replace(minute=0, second=0, microsecond=0)

    hourly_start = current_hour - timedelta(hours=REMOTE_SYNC_HOURLY_WINDOW_HOURS - 1)
    hourly_end = current_hour + timedelta(hours=1)
    daily_start = today - timedelta(days=REMOTE_SYNC_DAILY_WINDOW_DAYS - 1)
    daily_end = today + timedelta(days=1)

    summary = {
        name: _build_remote_range_summary(cache, days, today)
        for name, days in REMOTE_SUMMARY_RANGES
    }

    hourly_map = defaultdict(Subtotal)
    daily_map = defaultdict(Subtotal)
    hourly_prompts_map = Counter()
    daily_prompts_map = Counter()

    for (_, source_key, _), (_, parsed) in cache.items():
        responses, user_inputs = parsed
        source_label = SOURCES[source_key]
        for response in responses:
            local_time = response.time.astimezone(timezone)
            if hourly_start <= local_time < hourly_end:
                bucket_hour = local_time.replace(minute=0, second=0, microsecond=0)
                hourly_map[(bucket_hour, source_label, response.model)].add(response)
            if daily_start <= local_time < daily_end:
                bucket_day = local_time.strftime("%Y-%m-%d")
                daily_map[(bucket_day, source_label, response.model)].add(response)
        for user_input in user_inputs:
            local_time = user_input.time.astimezone(timezone)
            if hourly_start <= local_time < hourly_end:
                bucket_hour = local_time.replace(minute=0, second=0, microsecond=0)
                hourly_prompts_map[(bucket_hour, source_label)] += 1
            if daily_start <= local_time < daily_end:
                bucket_day = local_time.strftime("%Y-%m-%d")
                daily_prompts_map[(bucket_day, source_label)] += 1

    hourly = [
        {
            "bucket_start": format_iso_shanghai(bucket_hour, timezone),
            "model": model_id,
            "display_name": format_model_display_name(model_id),
            "source": source_label,
            **_metrics_dict(subtotal, include_prompts=False),
        }
        for (bucket_hour, source_label, model_id), subtotal in sorted(
            hourly_map.items(),
            key=lambda item: (item[0][0], item[0][1], item[0][2] or ""),
        )
    ]

    daily = [
        {
            "date": date_str,
            "model": model_id,
            "display_name": format_model_display_name(model_id),
            "source": source_label,
            **_metrics_dict(subtotal, include_prompts=False),
        }
        for (date_str, source_label, model_id), subtotal in sorted(
            daily_map.items(),
            key=lambda item: (item[0][0], item[0][1], item[0][2] or ""),
        )
    ]

    hourly_prompts = [
        {
            "bucket_start": format_iso_shanghai(bucket_hour, timezone),
            "source": source_label,
            "user_prompts": count,
        }
        for (bucket_hour, source_label), count in sorted(hourly_prompts_map.items())
    ]

    daily_prompts = [
        {
            "date": date_str,
            "source": source_label,
            "user_prompts": count,
        }
        for (date_str, source_label), count in sorted(daily_prompts_map.items())
    ]

    return {
        "generated_at": format_iso_shanghai(now, timezone),
        "file_count": len(cache),
        "read_failures": read_failures,
        "summary": summary,
        "buckets": {
            "hourly_window_hours": REMOTE_SYNC_HOURLY_WINDOW_HOURS,
            "daily_window_days": REMOTE_SYNC_DAILY_WINDOW_DAYS,
            "hourly": hourly,
            "daily": daily,
            "hourly_prompts": hourly_prompts,
            "daily_prompts": daily_prompts,
        },
    }


def build_remote_sync_payload(
    config,
    usage_data,
    timezone,
    live_accounts=None,
    live_observed_at=None,
    trigger="scheduled",
    now=None,
    event_id=None,
    device_info=None,
):
    now = now or datetime.now(timezone)
    device_info = device_info or collect_device_info()

    normalized_live = _normalize_cached_accounts(live_accounts, keep_quota=True)
    normalized_cached = _normalize_cached_accounts(config.get("cached_accounts"), keep_quota=False)

    if normalized_live:
        resolved_accounts = normalized_live
        account_source = "live"
        observed_at = format_iso_shanghai(live_observed_at or now, timezone)
    elif normalized_cached:
        resolved_accounts = normalized_cached
        account_source = "cached"
        observed_at = config.get("account_observed_at")
    else:
        resolved_accounts = []
        account_source = "none"
        observed_at = None

    member_name = (config.get("member_display_name") or "").strip() or None
    device_label = (config.get("device_label") or "").strip() or None

    return {
        "schema_version": REMOTE_SYNC_SCHEMA_VERSION,
        "event_id": event_id or str(uuid.uuid4()),
        "trigger": trigger,
        "sent_at": format_iso_shanghai(now, timezone),
        "timezone": REMOTE_SYNC_TIMEZONE,
        "device": {
            "device_id": config["device_id"],
            "label": device_label,
            "hostname": device_info["hostname"],
            "platform": device_info["platform"],
            "os_version": device_info["os_version"],
            "arch": device_info["arch"],
            "client_kind": device_info["client_kind"],
            "client_version": device_info["client_version"],
        },
        "member": {
            "display_name": member_name,
            "primary_account": resolved_accounts[0] if resolved_accounts else None,
            "accounts": resolved_accounts,
            "account_source": account_source,
            "account_observed_at": observed_at,
        },
        "usage": usage_data,
    }


def remote_sync_backoff_seconds(interval_minutes, consecutive_failures, is_transient=False):
    base_minutes = min(max(int(interval_minutes), 1), 1440)
    if consecutive_failures <= 0:
        return base_minutes * 60
    if is_transient:
        idx = min(consecutive_failures - 1, len(REMOTE_SYNC_TRANSIENT_RETRY_DELAYS) - 1)
        return REMOTE_SYNC_TRANSIENT_RETRY_DELAYS[idx]
    shift = min(consecutive_failures, 6)
    multiplied = base_minutes * (1 << shift)
    capped = max(base_minutes, min(multiplied, REMOTE_SYNC_MAX_BACKOFF_MINUTES))
    return capped * 60


@dataclass(frozen=True)
class NetworkState:
    is_reachable: bool
    fingerprint: str


def is_loopback_endpoint(endpoint_url):
    if not endpoint_url:
        return False
    try:
        host = (urlsplit(endpoint_url.strip()).hostname or "").strip().lower()
    except ValueError:
        return False
    if not host:
        return False
    if host == "localhost" or host.endswith(".localhost"):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _udp_local_source_ip(ip_text, port=80):
    try:
        addr_obj = ipaddress.ip_address(ip_text)
    except ValueError:
        return False, ""
    family = socket.AF_INET6 if addr_obj.version == 6 else socket.AF_INET
    sock = socket.socket(family, socket.SOCK_DGRAM)
    try:
        sock.connect((ip_text, int(port or 80)))
        sockname = sock.getsockname()
        return True, (sockname[0] if sockname else "")
    except OSError:
        return False, ""
    finally:
        sock.close()


_VIRTUAL_IFACE_PREFIXES = (
    "veth",
    "docker",
    "br-",
    "virbr",
    "cni",
    "flannel",
    "podman",
    "kube-ipvs",
)


def _is_virtual_iface(name):
    if not name:
        return False
    lowered = name.strip().lower()
    return lowered == "lo" or lowered.startswith(_VIRTUAL_IFACE_PREFIXES)


def _read_iface_states(sys_net_path):
    states = {}
    if not sys_net_path or not sys_net_path.exists():
        return states
    try:
        entries = list(sys_net_path.iterdir())
    except OSError:
        return states
    for entry in entries:
        name = entry.name
        if not name or _is_virtual_iface(name):
            continue
        operstate = ""
        carrier = ""
        try:
            operstate = (entry / "operstate").read_text(encoding="utf-8", errors="ignore").strip().lower()
        except OSError:
            pass
        try:
            carrier = (entry / "carrier").read_text(encoding="utf-8", errors="ignore").strip()
        except OSError:
            pass
        states[name] = (operstate, carrier)
    return states


def _iface_is_down(iface_states, iface):
    info = iface_states.get(iface)
    if not info:
        return False
    operstate, carrier = info
    if operstate == "down":
        return True
    if carrier == "0" and operstate not in ("up", "unknown"):
        return True
    return False


def _parse_proc_ipv4_routes(proc_route_path, iface_states):
    routes = []
    try:
        lines = proc_route_path.read_text(encoding="utf-8", errors="ignore").splitlines()
    except OSError:
        return routes
    for line in lines[1:]:
        parts = line.split()
        if len(parts) < 4:
            continue
        iface, dest, gw, flags_hex = parts[0], parts[1], parts[2], parts[3]
        if _is_virtual_iface(iface):
            continue
        try:
            flags = int(flags_hex, 16)
        except ValueError:
            continue
        if not (flags & 0x1):
            continue
        if _iface_is_down(iface_states, iface):
            continue
        routes.append(f"v4:{iface}:{dest}:{gw}:{flags_hex}")
    return routes


def _parse_proc_ipv6_routes(proc_ipv6_route_path, iface_states):
    routes = []
    try:
        lines = proc_ipv6_route_path.read_text(encoding="utf-8", errors="ignore").splitlines()
    except OSError:
        return routes
    for line in lines:
        parts = line.split()
        if len(parts) < 10:
            continue
        dest, prefix_len, next_hop, flags_hex, iface = parts[0], parts[1], parts[4], parts[8], parts[9]
        if _is_virtual_iface(iface):
            continue
        try:
            flags = int(flags_hex, 16)
        except ValueError:
            continue
        if not (flags & 0x1):
            continue
        if _iface_is_down(iface_states, iface):
            continue
        routes.append(f"v6:{iface}:{dest}/{prefix_len}:{next_hop}:{flags_hex}")
    return routes


def probe_network_state(
    endpoint_url="",
    proc_route_path=Path("/proc/net/route"),
    proc_ipv6_route_path=Path("/proc/net/ipv6_route"),
    sys_net_path=Path("/sys/class/net"),
    resolv_paths=(Path("/etc/resolv.conf"), Path("/run/systemd/resolve/resolv.conf")),
):
    if endpoint_url and is_loopback_endpoint(endpoint_url):
        return NetworkState(is_reachable=True, fingerprint="loopback")

    target_ip = None
    target_port = 80
    if endpoint_url:
        try:
            parsed = urlsplit(endpoint_url.strip())
            host = (parsed.hostname or "").strip()
            target_port = parsed.port or (443 if parsed.scheme.lower() == "https" else 80)
            if host:
                try:
                    ipaddress.ip_address(host)
                    target_ip = host
                except ValueError:
                    target_ip = None
        except ValueError:
            target_ip = None

    resolv_meta = []
    for rpath in resolv_paths:
        try:
            st = rpath.stat()
            resolv_meta.append(f"{rpath}:{st.st_mtime_ns}:{st.st_size}")
        except OSError:
            continue

    has_proc_route = proc_route_path is not None and proc_route_path.exists()
    has_proc_v6 = proc_ipv6_route_path is not None and proc_ipv6_route_path.exists()

    if has_proc_route or has_proc_v6:
        iface_states = _read_iface_states(sys_net_path)
        routes = []
        if has_proc_route:
            routes.extend(_parse_proc_ipv4_routes(proc_route_path, iface_states))
        if has_proc_v6:
            routes.extend(_parse_proc_ipv6_routes(proc_ipv6_route_path, iface_states))
        has_route = bool(routes)
        local_src = ""
        if target_ip is not None:
            udp_ok, local_src = _udp_local_source_ip(target_ip, target_port)
            is_reachable = has_route and udp_ok
        else:
            is_reachable = has_route
            if has_route:
                _, local_src = _udp_local_source_ip("1.1.1.1", 80)

        iface_summary = [f"{name}:{st[0]}:{st[1]}" for name, st in sorted(iface_states.items())]
        digest_input = "\n".join([
            f"reachable={int(is_reachable)}",
            "routes=" + ",".join(sorted(routes)),
            "ifaces=" + ",".join(iface_summary),
            "resolv=" + ",".join(resolv_meta),
            f"src={local_src}",
        ])
        fp = hashlib.sha256(digest_input.encode("utf-8")).hexdigest()[:16]
        return NetworkState(is_reachable=is_reachable, fingerprint=fp)

    probe_ip = target_ip or "1.1.1.1"
    probe_port = target_port if target_ip else 80
    _, local_src = _udp_local_source_ip(probe_ip, probe_port)
    digest_input = "\n".join([
        "fallback",
        "resolv=" + ",".join(resolv_meta),
        f"src={local_src}",
    ])
    fp = hashlib.sha256(digest_input.encode("utf-8")).hexdigest()[:16]
    return NetworkState(is_reachable=True, fingerprint=fp)


def _monotonic_boottime_or_wall():
    if hasattr(time, "CLOCK_BOOTTIME"):
        try:
            return time.clock_gettime(time.CLOCK_BOOTTIME)
        except OSError:
            pass
    return wall_time()


class _SyncNoRedirectHandler(urllib_request.HTTPRedirectHandler):
    def http_error_302(self, req, fp, code, msg, headers):
        # Never forward Bearer tokens across redirects and avoid parsing untrusted Location headers.
        return None

    http_error_301 = http_error_303 = http_error_307 = http_error_308 = http_error_302

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _extract_sync_error_detail(body_bytes):
    if not body_bytes:
        return None
    limited = body_bytes[:REMOTE_SYNC_MAX_ERROR_BYTES]
    try:
        parsed = json.loads(limited.decode("utf-8", errors="ignore"))
        if isinstance(parsed, dict):
            for key in ("error", "message", "detail"):
                value = parsed.get(key)
                if isinstance(value, str):
                    cleaned = " ".join(value.split())
                    if cleaned:
                        if len(cleaned) > REMOTE_SYNC_MAX_ERROR_LEN:
                            return cleaned[:REMOTE_SYNC_MAX_ERROR_LEN] + "…"
                        return cleaned
    except ValueError:
        pass
    text = " ".join(limited.decode("utf-8", errors="ignore").split())
    if not text:
        return None
    if len(text) > REMOTE_SYNC_MAX_ERROR_LEN:
        return text[:REMOTE_SYNC_MAX_ERROR_LEN] + "…"
    return text


def push_remote_sync_payload(payload, endpoint_url, token="", opener=None):
    valid_url, error_message = validate_sync_url(endpoint_url)
    if error_message is not None:
        raise RemoteSyncError(error_message)

    trimmed_token, token_error = validate_sync_token(token)
    if token_error is not None:
        raise RemoteSyncError(token_error)

    device_id = payload["device"]["device_id"]
    if not _is_valid_device_id(device_id):
        raise RemoteSyncError("设备 ID 格式无效")

    body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    headers = {
        "Content-Type": "application/json; charset=utf-8",
        "Accept": "application/json",
        "User-Agent": f'AntigravityUsageBar/{payload["device"]["client_version"]} ({payload["device"]["platform"]})',
        "X-Usage-Schema-Version": str(payload["schema_version"]),
        "X-Device-Id": device_id,
    }
    if trimmed_token:
        headers["Authorization"] = f"Bearer {trimmed_token}"

    request = urllib_request.Request(valid_url, data=body, headers=headers, method="POST")
    if opener is None:
        opener = urllib_request.build_opener(
            _SyncNoRedirectHandler(),
            urllib_request.HTTPSHandler(context=ssl.create_default_context()),
        )

    try:
        with opener.open(request, timeout=REMOTE_SYNC_TIMEOUT) as response:
            status = getattr(response, "status", None) or response.getcode()
            if 200 <= status <= 299:
                body_bytes = response.read(524288)
                stale = False
                policy = None
                if body_bytes:
                    try:
                        parsed_body = json.loads(body_bytes.decode("utf-8", errors="replace"))
                        if isinstance(parsed_body, dict):
                            stale = bool(parsed_body.get("stale", False))
                            maybe_policy = parsed_body.get("policy")
                            if isinstance(maybe_policy, dict):
                                policy = maybe_policy
                    except (ValueError, TypeError):
                        pass
                return {
                    "status_code": status,
                    "event_id": payload["event_id"],
                    "stale": stale,
                    "policy": policy,
                }
            detail = _extract_sync_error_detail(response.read(REMOTE_SYNC_MAX_ERROR_BYTES))
            if 300 <= status <= 399:
                raise RemoteSyncError(f"服务器返回重定向（HTTP {status}），请填写最终接收地址", status_code=status)
            if status in (401, 403):
                suffix = f"：{detail}" if detail else "，请检查 Token"
                raise RemoteSyncError(f"鉴权失败（HTTP {status}）{suffix}", status_code=status, is_auth_error=True)
            suffix = f"：{detail}" if detail else ""
            is_transient = status >= 500 or status in (408, 429)
            raise RemoteSyncError(
                f"服务端返回异常（HTTP {status}）{suffix}",
                status_code=status,
                is_transient=is_transient,
            )
    except urllib_error.HTTPError as error:
        status = error.code
        try:
            body_bytes = error.read(REMOTE_SYNC_MAX_ERROR_BYTES)
        except (OSError, http.client.HTTPException):
            body_bytes = b""
        finally:
            error.close()
        detail = _extract_sync_error_detail(body_bytes)
        if 300 <= status <= 399:
            raise RemoteSyncError(f"服务器返回重定向（HTTP {status}），请填写最终接收地址", status_code=status) from None
        if status in (401, 403):
            suffix = f"：{detail}" if detail else "，请检查 Token"
            raise RemoteSyncError(f"鉴权失败（HTTP {status}）{suffix}", status_code=status, is_auth_error=True) from None
        suffix = f"：{detail}" if detail else ""
        is_transient = status >= 500 or status in (408, 429)
        raise RemoteSyncError(
            f"服务端拒绝（HTTP {status}）{suffix}",
            status_code=status,
            is_transient=is_transient,
        ) from None
    except urllib_error.URLError as error:
        reason = error.reason
        if isinstance(reason, TimeoutError) or isinstance(reason, socket.timeout):
            raise RemoteSyncError("连接超时（超过 10 秒）", is_transient=True) from None
        if isinstance(reason, ssl.SSLError):
            raise RemoteSyncError(f"TLS 证书校验失败：{reason}", is_transient=True) from None
        raise RemoteSyncError(f"无法连接到服务器：{reason}", is_transient=True) from None
    except (TimeoutError, socket.timeout):
        raise RemoteSyncError("连接超时（超过 10 秒）", is_transient=True) from None
    except (http.client.HTTPException, ValueError) as error:
        raise RemoteSyncError(f"HTTP 协议或请求异常：{error}", is_transient=True) from None
    except OSError as error:
        raise RemoteSyncError(f"网络错误：{error}", is_transient=True) from None


def _persist_account_cache_if_needed(
    config_path,
    accounts,
    observed_at_iso,
    create_if_missing=True,
    fallback_device_id=None,
):
    """Persists latest observed live accounts under file lock without overwriting corrupt configs.
    Returns `(written: bool, new_mtime_ns: int | None)`.
    """
    normalized = _normalize_cached_accounts(accounts)
    if not normalized:
        return False, None
    path = remote_sync_config_path(config_path)
    try:
        with _remote_sync_lock(path):
            file_exists = path.exists() or path.is_symlink()
            if file_exists:
                stored, load_error = load_remote_sync_config_checked(path, create_if_missing=False)
                if load_error is not None:
                    return False, None
            else:
                if not create_if_missing:
                    return False, None
                stored = default_remote_sync_config(device_id=fallback_device_id)

            if file_exists and stored.get("cached_accounts") == normalized and stored.get("account_observed_at"):
                try:
                    prev_dt = datetime.fromisoformat(stored["account_observed_at"])
                    curr_dt = datetime.fromisoformat(observed_at_iso)
                    if (curr_dt - prev_dt).total_seconds() < 3600:
                        return False, None
                except ValueError:
                    pass
            stored["cached_accounts"] = normalized
            stored["account_observed_at"] = observed_at_iso
            save_remote_sync_config(stored, path)
            try:
                return True, path.stat().st_mtime_ns
            except OSError:
                return True, None
    except OSError:
        return False, None


# ---- Weekly cycle summaries ---------------------------------------------------------------

def _cycle_time(value, now):
    try:
        parsed = _parse_timestamp(value)
        return parsed.astimezone(now.tzinfo) if parsed else None
    except (ValueError, OverflowError):
        return None


def _week_start(now):
    return now.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=now.weekday())


def _cycle_family(model, label=""):
    # Keep the standalone script in sync with Panel/backend/app/pricing.py.
    probe = f"{model or ''} {label or ''}".lower()
    if any(key in probe for key in ("gemini", "argon", "carbon", "neon", "hydrogen", "orchestrator")):
        return "gemini"
    if (any(key in probe for key in ("claude", "gpt", "codex", "openai", "third-party", "third_party"))
            or re.search(r"(?<![a-z0-9])3p(?![a-z0-9])|(?:^|[ -])o[134]", probe)):
        return "claude_gpt"
    return "other"


def _local_rates(model):
    """Schema v1 reference USD per million input, output and cache-read tokens."""
    probe = f"{model or ''} {format_model_display_name(model)}".lower()

    def has(*parts):
        return any(part in probe for part in parts)

    if "claude" in probe:
        if "opus" in probe:
            return (5, 25, .5) if re.search(r"4[.-][567]", probe) else (15, 75, 1.5)
        if "haiku" in probe:
            return (1, 5, .1) if re.search(r"4[.-][56]", probe) else (.8, 4, .08)
        return (3, 15, .3)
    if _cycle_family(probe) == "gemini":
        if "flash" in probe:
            return (.1, .4, .025) if has("flash-lite", "flash lite", "2.0", "2-0") else (.3, 2.5, .075)
        return (2, 12, .2) if re.search(r"3(?:\.[01])?[ -]pro", probe) else (1.25, 10, .3125)
    if has("gpt", "codex", "openai") or re.search(r"(?:^|[ -])o[134]", probe):
        if "nano" in probe:
            return .05, .4, .005
        if "mini" in probe:
            return (1.1, 4.4, .275) if "o4" in probe else (.25, 2, .025)
        if has("gpt-5", "gpt 5", "codex"):
            return 1.25, 10, .125
        if has("gpt-4.1", "gpt 4.1", "o3"):
            return 2, 8, .5
        return (15, 60, 7.5) if "o1" in probe else (2.5, 10, 1.25)
    return 2, 10, .25


def _number(value, default=0):
    return value if type(value) in (int, float) and 0 <= value < 1e30 else default


def _cycle_amounts(bucket, tokens, cost, *, local=False):
    state, used = bucket["cycle_state"], bucket["used_fraction"]
    estimated = estimated_cost = None
    if state == "reset_idle":
        tokens, cost = 0, 0.0
    elif state == "exhausted":
        estimated, estimated_cost = tokens, round(cost, 2)
    elif state == "active" and used and tokens:
        estimated = round(tokens / used)
        estimated_cost = round(cost / used, 2)
        if not local:
            estimated = _number(bucket.get("estimated_full_week_tokens"), estimated)
            estimated_cost = _number(bucket.get("estimated_full_week_api_cost_usd"), estimated_cost)
    bucket.update(cycle_tokens=tokens, cycle_api_cost_usd=round(cost, 2),
                  estimated_full_week_tokens=estimated, estimated_full_week_api_cost_usd=estimated_cost,
                  low_confidence=estimated is not None and used < .05)


def _cycle_bucket(raw, now, observed):
    family = raw.get("family")
    if not isinstance(family, str) or family not in CYCLE_FAMILIES:
        family = _cycle_family(raw.get("bucket_id"), raw.get("label"))
    reset = _cycle_time(raw.get("reset_time"), now) or _cycle_time(raw.get("cycle_reset_at"), now)
    start = _cycle_time(raw.get("cycle_start"), now)
    used = _number(raw.get("used_fraction"), None)
    remaining = _number(raw.get("remaining_fraction"), None)
    if remaining is None and used is not None:
        remaining = max(0, 1 - used)
    if remaining is not None:
        remaining = min(1, remaining)
        used = round(1 - remaining if used is None else min(1, used), 6)
    exhausted = _cycle_time(raw.get("exhausted_at"), now)
    state = raw.get("cycle_state")
    expired = bool(raw.get("is_expired") or (reset and reset <= now))
    previous = raw.get("previous_cycle")
    tokens = int(_number(raw.get("cycle_tokens")))
    cost = _number(raw.get("cycle_api_cost_usd"))
    if state != "calendar_week" and (expired or (remaining is not None and remaining >= 0.9999 and not reset)):
        if expired and reset and state != "reset_idle" and "cycle_tokens" in raw:
            previous = {"cycle_start": raw.get("cycle_start"), "cycle_end": reset.isoformat(),
                        "cycle_tokens": tokens, "cycle_api_cost_usd": cost, "used_fraction": used,
                        "exhausted_at": raw.get("exhausted_at")}
        state = "reset_idle"
    elif state not in ("active", "reset_idle", "exhausted", "calendar_week"):
        if raw.get("is_exhausted") or exhausted or remaining == 0:
            state = "exhausted"
        elif raw.get("cycle_source") == "calendar_week" or not (reset or start):
            state = "calendar_week"
        else:
            state = "active"

    if state == "reset_idle":
        if raw.get("cycle_source") == "calendar_week":
            start = None
        start = reset if reset and reset <= now else start or observed
        remaining, used, reset = 1.0, 0.0, None
    elif state == "calendar_week":
        start, reset = _week_start(now), None
    else:
        if not start and reset:
            start = min(reset - timedelta(days=7), observed)
        start = start or _week_start(now)
        if state == "exhausted":
            remaining, used = 0.0, 1.0
            exhausted = exhausted or observed

    bucket = dict(raw, family=family, cycle_state=state, cycle_start=start.isoformat(),
                  cycle_source="calendar_week" if state == "calendar_week" else "live_quota",
                  remaining_fraction=remaining, used_fraction=used, is_expired=expired,
                  reset_time=reset.isoformat() if reset else None,
                  cycle_reset_at=reset.isoformat() if reset else None,
                  reset_in_seconds=int((reset - now).total_seconds()) if reset else None,
                  is_exhausted=state == "exhausted",
                  exhausted_at=exhausted.isoformat() if state == "exhausted" else None,
                  previous_cycle=previous if isinstance(previous, dict) else None)
    if state == "reset_idle":
        bucket.update(segments=[], unattributed_used_fraction=0.0)
    _cycle_amounts(bucket, tokens, cost)
    return bucket


def _pool_estimates(pool):
    buckets = pool["buckets"]
    estimates = [b for b in buckets if b["estimated_full_week_tokens"] is not None]
    pool.update(
        estimated_full_week_tokens=sum(b["estimated_full_week_tokens"] for b in estimates) if estimates else None,
        estimated_full_week_api_cost_usd=round(sum(b["estimated_full_week_api_cost_usd"] for b in estimates), 2)
        if estimates else None,
        is_partial_estimate=0 < len(estimates) < len(buckets),
        low_confidence=any(b["low_confidence"] for b in estimates),
        overall_used_fraction=buckets[0]["used_fraction"] if len(buckets) == 1 else None,
        overall_remaining_fraction=buckets[0]["remaining_fraction"] if len(buckets) == 1 else None,
    )


def _cycle_participant(item, buckets, segments):
    tokens = int(_number(item.get("cycle_tokens")))
    cost = _number(item.get("cycle_api_cost_usd"))
    by_family = {}
    stats = item.get("by_family")
    uid = item.get("user_id")
    for bucket in buckets:
        family = bucket["family"]
        row = stats.get(family) if isinstance(stats, dict) else None
        if not isinstance(row, dict):
            row = segments[family].get(uid) if uid is None or type(uid) is int else None
        if not row:
            continue
        count = int(_number(row.get("tokens")))
        amount = _number(row.get("api_cost_usd"))
        fraction = count / bucket["cycle_tokens"] if bucket["cycle_tokens"] else 0
        share = min(1, _number(row.get("share_of_used"), fraction))
        quota = min(1, _number(row.get("share_of_quota"), round(share * (bucket["used_fraction"] or 0), 6)))
        if bucket["cycle_state"] == "reset_idle":
            tokens, cost = max(0, tokens - count), max(0, cost - amount)
            count = amount = share = quota = 0
        by_family[family] = dict(tokens=count, api_cost_usd=amount, share_of_used=share, share_of_quota=quota)
    weekly = None
    if len(buckets) == 1:
        single = buckets[0]
        weekly = by_family.get(single["family"], {}).get("share_of_quota", item.get("share_of_weekly_quota"))
        if single["cycle_state"] == "reset_idle":
            weekly = 0
    return dict(item, cycle_tokens=tokens, cycle_api_cost_usd=round(cost, 2),
                by_family=by_family, share_of_weekly_quota=weekly)


def _cycle_pool(raw, now, generated):
    observed = _cycle_time(raw.get("observed_at"), now) or generated
    buckets = []
    segments = {}
    removed_tokens = removed_cost = 0
    for item in raw.get("buckets", []):
        bucket = _cycle_bucket(item, now, observed)
        family = bucket["family"]
        if family in segments:
            continue
        buckets.append(bucket)
        # Older servers supplied member splits only on the bucket.
        segments[family] = {}
        rows = item.get("segments")
        if isinstance(rows, list):
            for row in rows:
                if isinstance(row, dict) and "user_id" in row:
                    uid = row["user_id"]
                    if uid is None or type(uid) is int:
                        segments[family][uid] = row
        if bucket["cycle_state"] == "reset_idle":
            removed_tokens += int(_number(item.get("cycle_tokens")))
            removed_cost += _number(item.get("cycle_api_cost_usd"))

    members = [_cycle_participant(item, buckets, segments) for item in raw.get("participants", [])]
    # Keep usage from families without a weekly bucket. Only remove the just-reset family.
    total = _number(raw.get("cycle_total_tokens"), None)
    cost = _number(raw.get("cycle_api_cost_usd"), None)
    if total is None:
        total = sum(m["cycle_tokens"] for m in members) if members else sum(b["cycle_tokens"] for b in buckets)
    else:
        total = max(0, total - removed_tokens)
    if cost is None:
        cost = sum(b["cycle_api_cost_usd"] for b in buckets)
    else:
        cost = max(0, cost - removed_cost)
    for member in members:
        if not total and removed_tokens:
            member.update(cycle_tokens=0, cycle_api_cost_usd=0)
        share = min(1, round(member["cycle_tokens"] / total, 6)) if total else 0
        member["share_of_used"] = share if removed_tokens else _number(member.get("share_of_used"), share)
    pool = dict(raw, buckets=buckets, participants=members, participant_count=len(members),
                cycle_total_tokens=total, cycle_api_cost_usd=round(cost, 2))
    _pool_estimates(pool)
    if buckets:
        resets = [b["reset_in_seconds"] for b in buckets if b["reset_in_seconds"] is not None]
        times = {b["reset_time"] for b in buckets if b["reset_time"]}
        pool.update(reset_in_seconds=min(resets, default=None),
                    cycle_reset_at=next(iter(times)) if len(times) == 1 else None)
        if removed_tokens or not pool.get("cycle_start"):
            pool["cycle_start"] = min(b["cycle_start"] for b in buckets)
    return pool


def normalize_cycle_summary(summary, now):
    generated = _cycle_time(summary.get("generated_at"), now) or now
    return dict(summary, pools=[_cycle_pool(p, now, generated) for p in summary["pools"]])


def _selected_pool(summary):
    pools = summary["pools"]
    default = summary.get("default_pool_id")
    if default is not None:
        for pool in pools:
            if pool.get("pool_id") == default:
                return pool
    return next((p for p in pools if p.get("is_current_device_pool")), pools[0] if pools else None)


def _apply_local_observation(bucket, prior, now):
    old_reset = _cycle_time(prior.get("reset_time"), now)
    old_start = _cycle_time(prior.get("cycle_start"), now)
    reset = _cycle_time(bucket["reset_time"], now)
    if bucket["cycle_state"] == "reset_idle":
        if old_reset and old_reset <= now:
            bucket["cycle_start"] = old_reset.isoformat()
        elif prior.get("cycle_state") == "reset_idle" and old_start:
            bucket["cycle_start"] = old_start.isoformat()
        return
    if reset and prior.get("cycle_state") == "reset_idle":
        if old_start and old_start <= now:
            bucket["cycle_start"] = max(bucket["cycle_start"], old_start.isoformat())
        return
    same_reset = reset and old_reset and abs(reset - old_reset) <= timedelta(minutes=10)
    if same_reset or (not reset and not old_reset and bucket["cycle_state"] == "exhausted"):
        if old_start:
            bucket["cycle_start"] = old_start.isoformat()
        locked = _cycle_time(prior.get("exhausted_at"), now)
        if locked:
            bucket.update(cycle_state="exhausted", exhausted_at=locked.isoformat(),
                          is_exhausted=True, remaining_fraction=0, used_fraction=1)


@contextmanager
def _cycle_cache_lock(path):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not is_directory(path.parent):
        raise OSError("本期缓存目录不能是符号链接")
    with _remote_sync_lock(path):
        yield


def _local_cycle_buckets(root, accounts, now):
    latest = {}
    for account in accounts:
        quota = account.get("quota")
        if not isinstance(quota, dict):
            continue
        observed = _cycle_time(quota.get("observed_at"), now) or now
        for raw in quota.get("buckets") or []:
            if not isinstance(raw, dict) or raw.get("window") != "weekly":
                continue
            bucket = _cycle_bucket(raw, now, observed)
            family = bucket["family"]
            if family not in latest or observed > latest[family][0]:
                latest[family] = observed, account.get("email", "").casefold(), bucket

    # Without a server, remember the first zero across launches. Never cache accounts or logs.
    buckets = [item[2] for item in latest.values()]
    if not buckets:
        return []
    path = root / "antigravity-usage" / "cycle-observations.json"
    try:
        with _cycle_cache_lock(path):
            try:
                previous = _read_private_json(path)
            except (OSError, ValueError, RecursionError):
                previous = {}
            if not isinstance(previous, dict):
                previous = {}
            records = {key: row for key, row in previous.items() if isinstance(row, dict)
                       and (_cycle_time(row.get("reset_time"), now) or now) > now}
            for family, (_, email, bucket) in latest.items():
                key = hashlib.sha256(f"{email}:{family}".encode()).hexdigest()
                prior = previous.get(key)
                if isinstance(prior, dict):
                    _apply_local_observation(bucket, prior, now)
                records[key] = {k: bucket[k] for k in ("cycle_start", "cycle_state", "reset_time", "exhausted_at")}
            if records != previous:
                _write_private_json_atomic(path, records)
    except OSError:
        pass  # Read-only homes can still use the live observation.
    return buckets


def _cycle_config(config_path=None):
    return resolve_effective_sync_config(load_remote_sync_config(config_path, create_if_missing=False))


def cycle_for_report(root, now, accounts=None, config_path=None):
    config = _cycle_config(config_path)
    if config["enabled"]:
        summary = load_cycle_summary(root, config)
        if summary:
            pool = _selected_pool(summary)
            if pool:
                pool = _cycle_pool(pool, now, _cycle_time(summary.get("generated_at"), now) or now)
                return dict(pool, source="remote", generated_at=summary.get("generated_at"))
    if accounts is None:
        accounts = current_accounts(root)
    buckets = _local_cycle_buckets(root, accounts, now)
    return {"source": "local" if buckets else "calendar_week", "buckets": buckets, "participants": []}


def _cycle_key(cycle):
    # Time remaining changes on every scan. Only invalidate on new data or a window transition.
    if not cycle or cycle["source"] == "calendar_week":
        return None
    payload = dict(cycle, reset_in_seconds=None,
                   buckets=[dict(b, reset_in_seconds=None) for b in cycle["buckets"]])
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


def _cycle_windows(cycle, now):
    by_family = {b["family"]: b for b in cycle["buckets"]}
    all_models = set(by_family) == {"other"}
    windows = {}
    for family in CYCLE_FAMILIES:
        bucket = by_family.get("other" if all_models else family, {})
        state = bucket.get("cycle_state", "calendar_week")
        start = _cycle_time(bucket.get("cycle_start"), now) or _week_start(now)
        end = min(now, _cycle_time(bucket.get("exhausted_at"), now) or now)
        windows[family] = (state, start, end)
    return windows


def _report_cycle(cycle, windows, models=None):
    result = dict(cycle, windows={
        family: {"cycle_state": state, "start": start.isoformat(),
                 "end": end.isoformat() if state != "reset_idle" else None}
        for family, (state, start, end) in windows.items()
    })
    if cycle["source"] == "remote" or models is None:
        return result
    result["buckets"] = [dict(b) for b in cycle["buckets"]]
    totals, costs = Counter(), Counter()
    for model, subtotal in models.items():
        family = _cycle_family(model, format_model_display_name(model))
        totals[family] += subtotal.total_tokens
        costs[family] += sum(getattr(subtotal, field) * rate for field, rate in zip(TOKEN_FIELDS, _local_rates(model))) / 1e6
    for bucket in result["buckets"]:
        family = bucket["family"]
        if len(result["buckets"]) == 1 and family == "other":
            _cycle_amounts(bucket, sum(totals.values()), sum(costs.values()), local=True)
        else:
            _cycle_amounts(bucket, totals[family], costs[family], local=True)
    result.update(cycle_total_tokens=sum(totals.values()), cycle_api_cost_usd=round(sum(costs.values()), 2))
    _pool_estimates(result)
    return result


def _validate_cycle_summary(data, device_id):
    def objects(items):
        return isinstance(items, list) and all(isinstance(item, dict) for item in items)

    if (not isinstance(data, dict) or data.get("ok", True) is not True
            or data.get("schema_version", 1) != 1 or data.get("device_id", device_id) != device_id
            or not objects(data.get("pools"))):
        raise RemoteSyncError("本期汇总无效，或设备 ID 不匹配")
    groups = list(data["pools"])
    if data.get("fallback_group") is not None:
        groups.append(data["fallback_group"])
    for pool in groups:
        if (not isinstance(pool, dict) or not objects(pool.get("buckets", []))
                or not objects(pool.get("participants", []))):
            raise RemoteSyncError("本期汇总的订阅池格式无效")
    return data


def fetch_cycle_summary(endpoint_url, device_id, token="", opener=None):
    url = cycle_summary_url_from_push(endpoint_url, device_id)
    token, error = validate_sync_token(token)
    if error or not token:
        raise RemoteSyncError(error or "本期汇总需要配置远程同步 Token")
    headers = {"Accept": "application/json", "X-Device-Id": device_id, "Authorization": f"Bearer {token}"}
    request = urllib_request.Request(url, headers=headers, method="GET")
    if opener is None:
        opener = urllib_request.build_opener(_SyncNoRedirectHandler(),
                                             urllib_request.HTTPSHandler(context=ssl.create_default_context()))

    def http_error(status):
        auth = status in (401, 403)
        reason = "鉴权失败" if auth else "获取本期汇总失败"
        return RemoteSyncError(f"{reason}（HTTP {status}）", status_code=status,
                               is_auth_error=auth, is_transient=status == 429 or status >= 500)

    try:
        with opener.open(request, timeout=REMOTE_SYNC_TIMEOUT) as response:
            status = getattr(response, "status", None) or response.getcode()
            if status != 200:
                raise http_error(status)
            body = response.read(ACCOUNT_LIMIT + 1)
        if len(body) > ACCOUNT_LIMIT:
            raise RemoteSyncError("本期汇总超过大小限制")
        data = json.loads(body.decode("utf-8"))
        return _validate_cycle_summary(data, device_id)
    except urllib_error.HTTPError as exc:
        exc.close()
        raise http_error(exc.code) from None
    except (OSError, http.client.HTTPException):
        raise RemoteSyncError("获取本期汇总失败，请检查网络连接或服务器地址", is_transient=True) from None
    except (ValueError, RecursionError):
        raise RemoteSyncError("服务端未返回有效的本期汇总 JSON") from None


def _cycle_scope(config):
    # A different token can see a different set of pools even on the same device.
    identity = [config[k].strip() for k in ("endpoint_url", "device_id", "token")]
    return hashlib.sha256(json.dumps(identity).encode()).hexdigest()


def cycle_summary_path(root):
    return root / "antigravity-usage" / "cycle-summary.json"


def load_cycle_summary(root, config):
    try:
        path = cycle_summary_path(root)
        if not is_directory(path.parent):
            return None
        cached = _read_private_json(path)
        if isinstance(cached, dict) and cached.get("scope") == _cycle_scope(config):
            return _validate_cycle_summary(cached.get("summary"), config["device_id"])
    except (OSError, ValueError, RecursionError, RemoteSyncError):
        pass
    return None


def save_cycle_summary(root, config, summary):
    path = cycle_summary_path(root)
    _validate_cycle_summary(summary, config["device_id"])
    with _cycle_cache_lock(path):
        previous = load_cycle_summary(root, config)
        if previous:
            now = datetime.now(dt_timezone.utc)
            old = _cycle_time(previous.get("generated_at"), now)
            new = _cycle_time(summary.get("generated_at"), now)
            if old and new and old > new:
                return previous
        payload = {"scope": _cycle_scope(config), "summary": summary}
        data = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
        if len(data) > ACCOUNT_LIMIT:
            raise RemoteSyncError("本期汇总超过缓存大小限制")
        _write_private_bytes_atomic(path, data)
    return summary


class RemoteSyncWorker(Thread):
    """Background pusher owned by `agy-usage serve`, decoupled from the 5s local scan loop."""

    def __init__(
        self,
        root,
        timezone,
        stopped,
        config_path=None,
        opener=None,
        network_probe=None,
        recovery_debounce=REMOTE_SYNC_RECOVERY_DEBOUNCE,
        wake_recovery_delay=REMOTE_SYNC_WAKE_RECOVERY_DELAY,
        clock_source=None,
        push_timeout=None,
    ):
        super().__init__(name="agy-remote-sync", daemon=True)
        self.root = root
        self.timezone = timezone
        self.stopped = stopped
        self.config_path = remote_sync_config_path(config_path)
        self.opener = opener
        if network_probe is not None:
            self.network_probe = network_probe
        elif opener is not None:
            self.network_probe = lambda _url: NetworkState(is_reachable=True, fingerprint="mock-online")
        else:
            self.network_probe = probe_network_state
        self.recovery_debounce = float(recovery_debounce)
        self.wake_recovery_delay = float(wake_recovery_delay)
        self.clock_source = clock_source or (lambda: (monotonic(), _monotonic_boottime_or_wall()))
        self.push_timeout = push_timeout
        self._lock = Lock()
        self._cache = None
        self._read_failures = 0
        self._has_data = Event()
        self._cycle_attempt = None

    def _push_with_deadline(self, payload, endpoint_url, token):
        return self._with_deadline(push_remote_sync_payload, payload, endpoint_url, token)

    def _refresh_cycle(self, config, now_mono):
        if self.stopped.is_set() or not config["token"].strip():
            return
        scope = _cycle_scope(config)
        if self._cycle_attempt is not None:
            previous, attempted_at = self._cycle_attempt
            if previous == scope and now_mono - attempted_at < CYCLE_REFRESH_INTERVAL:
                return
        self._cycle_attempt = scope, now_mono
        try:
            summary = self._with_deadline(fetch_cycle_summary, config["endpoint_url"],
                                          config["device_id"], config["token"])
            if summary is not None:
                save_cycle_summary(self.root, config, summary)
        except Exception as error:
            # The POST has already succeeded. Never retry it because the optional GET failed.
            detail = error.message if isinstance(error, RemoteSyncError) else type(error).__name__
            print(f"agy-usage serve cycle: {detail}", file=sys.stderr)

    def _with_deadline(self, operation, *args):
        deadline_seconds = float(
            (REMOTE_SYNC_TIMEOUT + 5) if self.push_timeout is None else self.push_timeout
        )
        outcome = {}
        done = Event()

        def _request():
            try:
                outcome["result"] = operation(*args, opener=self.opener)
            except BaseException as exc:
                outcome["error"] = exc
            finally:
                done.set()

        helper = Thread(target=_request, name="agy-remote-sync-request", daemon=True)
        helper.start()
        deadline = monotonic() + max(0.0, deadline_seconds)
        while not done.is_set():
            if self.stopped.is_set():
                return None
            remaining = deadline - monotonic()
            if remaining <= 0:
                break
            done.wait(min(0.25, remaining))
        if not done.is_set():
            if self.stopped.is_set():
                return None
            raise RemoteSyncError("连接超时（网络或 DNS 响应超时）", is_transient=True)
        if "error" in outcome:
            raise outcome["error"]
        return outcome["result"]

    def update_cache(self, cache_copy, read_failures):
        with self._lock:
            self._cache = cache_copy
            self._read_failures = read_failures
        self._has_data.set()

    def _config_mtime(self):
        try:
            return self.config_path.stat().st_mtime_ns
        except OSError:
            return None

    def _snapshot_cache(self):
        with self._lock:
            if self._cache is None:
                return None, 0
            return dict(self._cache), self._read_failures

    def _ensure_persisted_device_id(self, candidate_config):
        """Persists a stable device_id once when sync is enabled via env vars without a config file."""
        try:
            with _remote_sync_lock(self.config_path):
                if self.config_path.exists() or self.config_path.is_symlink():
                    loaded, load_error = load_remote_sync_config_checked(self.config_path, create_if_missing=False)
                    if load_error is None:
                        return loaded, self._config_mtime()
                    return candidate_config, self._config_mtime()
                saved = save_remote_sync_config(candidate_config, self.config_path)
                return saved, self._config_mtime()
        except OSError:
            return candidate_config, self._config_mtime()

    def run(self):
        consecutive_failures = 0
        last_error_is_transient = False
        last_mtime = object()
        cached_base_config = None
        config_load_error = None
        tried_persist_missing = False
        has_sent_startup = False
        next_push_at = 0.0
        pending_recovery_at = None
        pending_recovery_since = None
        suggested_sync_interval = None
        last_push_done_mono = None
        last_success_boot = None
        prev_net_state = None
        recorded_offline = False
        prev_mono, prev_boot = self.clock_source()
        trigger_path = quota_guard_dir() / QUOTA_GUARD_TRIGGER_FILENAME
        try:
            last_trigger_mtime = trigger_path.stat().st_mtime_ns if trigger_path.exists() else None
        except OSError:
            last_trigger_mtime = None

        while not self.stopped.is_set():
            try:
                current_mtime = self._config_mtime()
                if current_mtime != last_mtime or cached_base_config is None:
                    if current_mtime is None:
                        # Keep a stable in-memory device_id when no config file exists yet.
                        if cached_base_config is None or config_load_error is not None:
                            cached_base_config = default_remote_sync_config()
                        config_load_error = None
                        tried_persist_missing = False
                    else:
                        loaded, load_error = load_remote_sync_config_checked(
                            self.config_path, create_if_missing=False
                        )
                        if load_error is not None:
                            config_load_error = load_error
                            if cached_base_config is None:
                                cached_base_config = loaded
                        else:
                            cached_base_config = loaded
                            config_load_error = None
                    if last_mtime is not None or current_mtime is not None:
                        consecutive_failures = 0
                        last_error_is_transient = False
                        next_push_at = 0.0
                        pending_recovery_at = None
                        pending_recovery_since = None
                        recorded_offline = False
                    last_mtime = current_mtime

                effective = resolve_effective_sync_config(cached_base_config)
                valid_url, _ = validate_sync_url(effective["endpoint_url"])
                if not effective["enabled"] or valid_url is None or config_load_error is not None:
                    has_sent_startup = False
                    next_push_at = 0.0
                    pending_recovery_at = None
                    pending_recovery_since = None
                    recorded_offline = False
                    prev_net_state = None
                    self.stopped.wait(2.0)
                    continue

                if current_mtime is None and not tried_persist_missing:
                    # Sync was enabled (e.g. via env vars) before a config file existed; persist device_id once.
                    tried_persist_missing = True
                    cached_base_config, persisted_mtime = self._ensure_persisted_device_id(cached_base_config)
                    last_mtime = persisted_mtime
                    effective = resolve_effective_sync_config(cached_base_config)

                if not self._has_data.is_set():
                    self.stopped.wait(1.0)
                    continue

                now_mono, now_boot = self.clock_source()
                sleep_gap = (now_boot - prev_boot) - (now_mono - prev_mono)
                wake_threshold = 10.0 if hasattr(time, "CLOCK_BOOTTIME") else 30.0
                woke_from_sleep = sleep_gap >= wake_threshold
                prev_mono, prev_boot = now_mono, now_boot

                net_state = self.network_probe(effective["endpoint_url"])
                if not net_state.is_reachable:
                    prev_net_state = net_state
                    pending_recovery_at = None
                    pending_recovery_since = None
                    if not recorded_offline:
                        previous = load_remote_sync_state(self.config_path)
                        save_remote_sync_state({
                            "status": "offline",
                            "last_attempt_at": previous.get("last_attempt_at"),
                            "last_success_at": previous.get("last_success_at"),
                            "last_status_code": previous.get("last_status_code"),
                            "last_error": previous.get("last_error"),
                            "consecutive_failures": consecutive_failures,
                            "network_online": False,
                            "next_retry_at": None,
                            "trigger": previous.get("trigger"),
                        }, self.config_path)
                        recorded_offline = True
                    self.stopped.wait(2.0)
                    continue

                recorded_offline = False
                came_online = prev_net_state is not None and not prev_net_state.is_reachable
                route_changed = (
                    prev_net_state is not None
                    and prev_net_state.is_reachable
                    and prev_net_state.fingerprint != net_state.fingerprint
                )
                prev_net_state = net_state

                normal_interval_seconds = remote_sync_backoff_seconds(effective["interval_minutes"], 0)
                if consecutive_failures == 0 and suggested_sync_interval is not None:
                    normal_interval_seconds = min(normal_interval_seconds, max(15, suggested_sync_interval))
                is_overdue = (last_success_boot is None) or ((now_boot - last_success_boot) >= normal_interval_seconds)

                in_permanent_backoff = consecutive_failures > 0 and not last_error_is_transient
                recovery_event = came_online or (
                    (route_changed or woke_from_sleep) and not in_permanent_backoff
                )
                if recovery_event:
                    needs_recovery = (
                        came_online
                        or consecutive_failures > 0
                        or (not has_sent_startup)
                        or is_overdue
                    )
                    if needs_recovery:
                        if last_error_is_transient:
                            consecutive_failures = 0
                        debounce = self.wake_recovery_delay if woke_from_sleep else self.recovery_debounce
                        if pending_recovery_since is None:
                            pending_recovery_since = now_mono
                        max_wait = max(debounce * 3.0, 10.0)
                        pending_recovery_at = min(now_mono + debounce, pending_recovery_since + max_wait)
                        if pending_recovery_at > now_mono:
                            next_push_at = pending_recovery_at
                        elif next_push_at > 0:
                            next_push_at = min(next_push_at, pending_recovery_at)

                if next_push_at > now_mono:
                    triggered = False
                    if consecutive_failures == 0 and pending_recovery_at is None:
                        try:
                            if trigger_path.exists():
                                trig_mtime = trigger_path.stat().st_mtime_ns
                                if (
                                    (last_trigger_mtime is None or trig_mtime > last_trigger_mtime)
                                    and (last_push_done_mono is None or (now_mono - last_push_done_mono) >= 10.0)
                                ):
                                    last_trigger_mtime = trig_mtime
                                    triggered = True
                        except OSError:
                            pass
                    if not triggered:
                        self.stopped.wait(min(2.0, next_push_at - now_mono))
                        continue

                pending_recovery_at = None
                pending_recovery_since = None
                cache_copy, read_failures = self._snapshot_cache()
                if cache_copy is None:
                    self.stopped.wait(1.0)
                    continue

                trigger = "scheduled" if has_sent_startup else "startup"
                now_dt = datetime.now(self.timezone)
                live_accounts = current_accounts(self.root)
                if live_accounts:
                    observed_iso = format_iso_shanghai(now_dt, self.timezone)
                    written, written_mtime = _persist_account_cache_if_needed(
                        self.config_path,
                        live_accounts,
                        observed_iso,
                        create_if_missing=True,
                        fallback_device_id=cached_base_config["device_id"],
                    )
                    if written and written_mtime is not None and self._config_mtime() == written_mtime:
                        last_mtime = written_mtime
                    cached_base_config["cached_accounts"] = _normalize_cached_accounts(live_accounts)
                    cached_base_config["account_observed_at"] = observed_iso
                    effective["cached_accounts"] = cached_base_config["cached_accounts"]
                    effective["account_observed_at"] = observed_iso

                usage_data = build_remote_usage(cache_copy, read_failures, now_dt, self.timezone)
                payload = build_remote_sync_payload(
                    effective,
                    usage_data,
                    self.timezone,
                    live_accounts=live_accounts,
                    live_observed_at=now_dt if live_accounts else None,
                    trigger=trigger,
                    now=now_dt,
                )

                try:
                    result = self._push_with_deadline(
                        payload,
                        effective["endpoint_url"],
                        effective["token"],
                    )
                    if result is None:
                        break
                    has_sent_startup = True
                    consecutive_failures = 0
                    last_error_is_transient = False
                    last_push_done_mono, last_success_boot = self.clock_source()
                    try:
                        if trigger_path.exists():
                            last_trigger_mtime = trigger_path.stat().st_mtime_ns
                    except OSError:
                        pass
                    policy = result.get("policy")
                    if isinstance(policy, dict):
                        try:
                            save_quota_policy(policy)
                        except OSError:
                            pass
                        raw_suggested = policy.get("suggested_sync_interval_seconds")
                        suggested_sync_interval = (
                            int(raw_suggested)
                            if isinstance(raw_suggested, int) and not isinstance(raw_suggested, bool)
                            else None
                        )
                    else:
                        suggested_sync_interval = None
                    save_remote_sync_state({
                        "status": "ok",
                        "last_attempt_at": payload["sent_at"],
                        "last_success_at": payload["sent_at"],
                        "last_status_code": result["status_code"],
                        "last_error": None,
                        "consecutive_failures": 0,
                        "network_online": True,
                        "next_retry_at": None,
                        "trigger": trigger,
                    }, self.config_path)
                    if suggested_sync_interval is not None:
                        delay = min(
                            remote_sync_backoff_seconds(effective["interval_minutes"], 0),
                            max(15, suggested_sync_interval),
                        )
                    else:
                        delay = remote_sync_backoff_seconds(effective["interval_minutes"], 0)
                    next_push_at = last_push_done_mono + delay
                    self._refresh_cycle(effective, last_push_done_mono)
                except RemoteSyncError as error:
                    has_sent_startup = True
                    last_push_done_mono = self.clock_source()[0]
                    post_net = self.network_probe(effective["endpoint_url"])
                    if not post_net.is_reachable:
                        prev_net_state = post_net
                        recorded_offline = True
                        previous = load_remote_sync_state(self.config_path)
                        save_remote_sync_state({
                            "status": "offline",
                            "last_attempt_at": payload["sent_at"],
                            "last_success_at": previous.get("last_success_at"),
                            "last_status_code": error.status_code,
                            "last_error": error.message,
                            "consecutive_failures": consecutive_failures,
                            "network_online": False,
                            "next_retry_at": None,
                            "trigger": trigger,
                        }, self.config_path)
                        print(f"agy-usage serve sync offline: {error.message}", file=sys.stderr)
                        self.stopped.wait(2.0)
                        continue

                    consecutive_failures += 1
                    last_error_is_transient = error.is_transient
                    delay = remote_sync_backoff_seconds(
                        effective["interval_minutes"],
                        consecutive_failures,
                        is_transient=error.is_transient,
                    )
                    next_retry_dt = datetime.now(self.timezone) + timedelta(seconds=delay)
                    previous = load_remote_sync_state(self.config_path)
                    save_remote_sync_state({
                        "status": "error",
                        "last_attempt_at": payload["sent_at"],
                        "last_success_at": previous.get("last_success_at"),
                        "last_status_code": error.status_code,
                        "last_error": error.message,
                        "consecutive_failures": consecutive_failures,
                        "network_online": True,
                        "is_transient_error": error.is_transient,
                        "next_retry_at": format_iso_shanghai(next_retry_dt, self.timezone),
                        "trigger": trigger,
                    }, self.config_path)
                    print(f"agy-usage serve sync: {error.message}", file=sys.stderr)
                    next_push_at = self.clock_source()[0] + delay
            except Exception as error:
                # Never let an unexpected error terminate the background sync thread.
                consecutive_failures += 1
                last_error_is_transient = True
                interval = (
                    cached_base_config.get("interval_minutes", REMOTE_SYNC_DEFAULT_INTERVAL)
                    if isinstance(cached_base_config, dict)
                    else REMOTE_SYNC_DEFAULT_INTERVAL
                )
                print(f"agy-usage serve sync unexpected error: {error}", file=sys.stderr)
                next_push_at = self.clock_source()[0] + remote_sync_backoff_seconds(
                    interval,
                    consecutive_failures,
                    is_transient=True,
                )
                self.stopped.wait(2.0)


REMOTE_SYNC_IMPORT_SCHEME = "agy-sync"
_EMBEDDED_SYNC_URI_RE = re.compile(r"agy-sync://[^\s'\"`<>)]+", re.IGNORECASE)


def _parse_bool_flag(raw):
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, str):
        lowered = raw.strip().lower()
        if lowered in ("1", "true", "yes", "on"):
            return True
        if lowered in ("0", "false", "no", "off"):
            return False
    return None


def _build_validated_sync_import(
    *,
    raw_url,
    raw_token="",
    raw_interval=None,
    raw_enable=None,
    raw_member=None,
    raw_device=None,
    raw_panel_name=None,
):
    valid_url, url_error = validate_sync_url(raw_url or "")
    if url_error is not None:
        raise RemoteSyncError(url_error if (raw_url or "").strip() else "导入配置缺少服务器地址（url）")

    valid_token, token_error = validate_sync_token(raw_token or "")
    if token_error is not None:
        raise RemoteSyncError(token_error)

    interval = None
    if raw_interval is not None and str(raw_interval).strip() != "":
        if isinstance(raw_interval, bool):
            raise RemoteSyncError("推送周期需在 1 到 1440 分钟之间")
        try:
            parsed_interval = int(str(raw_interval).strip())
        except ValueError as error:
            raise RemoteSyncError("推送周期需在 1 到 1440 分钟之间") from error
        if not (1 <= parsed_interval <= 1440):
            raise RemoteSyncError("推送周期需在 1 到 1440 分钟之间")
        interval = parsed_interval

    parsed_enable = _parse_bool_flag(raw_enable)
    enabled = True if parsed_enable is None else parsed_enable

    def clean_opt(value):
        if not isinstance(value, str):
            return None
        trimmed = value.strip()
        return trimmed or None

    return {
        "endpoint_url": valid_url,
        "token": valid_token,
        "interval_minutes": interval,
        "enabled": enabled,
        "member_display_name": clean_opt(raw_member),
        "device_label": clean_opt(raw_device),
        "panel_name": clean_opt(raw_panel_name),
    }


def parse_remote_sync_import(raw_text):
    if not isinstance(raw_text, str):
        raise RemoteSyncError("导入内容无效")
    trimmed = raw_text.strip()
    if not trimmed:
        raise RemoteSyncError("导入内容为空，请提供 agy-sync:// 链接、JSON 或配置文件")

    match = _EMBEDDED_SYNC_URI_RE.search(trimmed)
    if match:
        uri_text = match.group(0).rstrip(".,;")
        parsed = urlparse(uri_text)
        if parsed.scheme.lower() != REMOTE_SYNC_IMPORT_SCHEME:
            raise RemoteSyncError("无法识别的 agy-sync:// 链接")
        qs = parse_qs(parsed.query, keep_blank_values=True)
        params = {k.lower(): v[0] for k, v in qs.items() if v}
        return _build_validated_sync_import(
            raw_url=params.get("url") or params.get("endpoint_url") or "",
            raw_token=params.get("token", ""),
            raw_interval=params.get("interval") if "interval" in params else params.get("interval_minutes"),
            raw_enable=params.get("enable") if "enable" in params else params.get("enabled"),
            raw_member=params.get("member") if "member" in params else params.get("member_display_name"),
            raw_device=params.get("device") if "device" in params else params.get("device_label"),
            raw_panel_name=params.get("name") if "name" in params else params.get("group_name"),
        )

    if trimmed.startswith("{"):
        try:
            obj = json.loads(trimmed)
        except ValueError as error:
            raise RemoteSyncError("无法解析 JSON 导入配置") from error
        if not isinstance(obj, dict):
            raise RemoteSyncError("JSON 导入配置必须是对象")
        return _build_validated_sync_import(
            raw_url=obj.get("url") if isinstance(obj.get("url"), str) else obj.get("endpoint_url"),
            raw_token=obj.get("token") if isinstance(obj.get("token"), str) else "",
            raw_interval=obj.get("interval") if "interval" in obj else obj.get("interval_minutes"),
            raw_enable=obj.get("enabled") if "enabled" in obj else obj.get("enable"),
            raw_member=obj.get("member") if "member" in obj else obj.get("member_display_name"),
            raw_device=obj.get("device") if "device" in obj else obj.get("device_label"),
            raw_panel_name=obj.get("name") if "name" in obj else obj.get("group_name"),
        )

    if "--url" in trimmed:
        try:
            tokens = shlex.split(trimmed)
        except ValueError as error:
            raise RemoteSyncError(f"无法解析导入命令：{error}") from error
        raw_url = ""
        raw_token = ""
        raw_interval = None
        raw_enable = None
        raw_member = None
        raw_device = None
        idx = 0
        while idx < len(tokens):
            arg = tokens[idx]
            if arg == "--url" and idx + 1 < len(tokens):
                idx += 1
                raw_url = tokens[idx]
            elif arg.startswith("--url="):
                raw_url = arg[len("--url="):]
            elif arg == "--token" and idx + 1 < len(tokens):
                idx += 1
                raw_token = tokens[idx]
            elif arg.startswith("--token="):
                raw_token = arg[len("--token="):]
            elif arg == "--interval" and idx + 1 < len(tokens):
                idx += 1
                raw_interval = tokens[idx]
            elif arg.startswith("--interval="):
                raw_interval = arg[len("--interval="):]
            elif arg == "--member" and idx + 1 < len(tokens):
                idx += 1
                raw_member = tokens[idx]
            elif arg.startswith("--member="):
                raw_member = arg[len("--member="):]
            elif arg == "--device" and idx + 1 < len(tokens):
                idx += 1
                raw_device = tokens[idx]
            elif arg.startswith("--device="):
                raw_device = arg[len("--device="):]
            elif arg == "--enable":
                raw_enable = True
            elif arg == "--disable":
                raw_enable = False
            idx += 1
        return _build_validated_sync_import(
            raw_url=raw_url,
            raw_token=raw_token,
            raw_interval=raw_interval,
            raw_enable=raw_enable,
            raw_member=raw_member,
            raw_device=raw_device,
        )

    direct_url, direct_error = validate_sync_url(trimmed)
    if direct_error is None and direct_url:
        return _build_validated_sync_import(raw_url=direct_url)

    raise RemoteSyncError("无法识别导入格式，支持 agy-sync:// 链接、JSON 配置或 agy-usage sync 命令")


def export_remote_sync_import_uri(config, panel_name=None):
    valid_url, url_error = validate_sync_url(config.get("endpoint_url", ""))
    if url_error is not None or not valid_url:
        raise RemoteSyncError(url_error or "尚未配置有效的服务器地址")
    valid_token, token_error = validate_sync_token(config.get("token", ""))
    if token_error is not None:
        raise RemoteSyncError(token_error)
    params = [("url", valid_url)]
    if valid_token:
        params.append(("token", valid_token))
    interval = config.get("interval_minutes", REMOTE_SYNC_DEFAULT_INTERVAL)
    params.append(("interval", str(interval)))
    params.append(("enable", "1" if config.get("enabled", True) else "0"))
    member = (config.get("member_display_name") or "").strip()
    if member:
        params.append(("member", member))
    if panel_name and panel_name.strip():
        params.append(("name", panel_name.strip()))
    return f"{REMOTE_SYNC_IMPORT_SCHEME}://v1?{urlencode(params, quote_via=quote)}"


def _run_sync_cycle(args, config_path):
    root = args.gemini_root.expanduser().absolute()
    try:
        base, error = load_remote_sync_config_checked(config_path, create_if_missing=False)
        if error:
            raise RemoteSyncError(error)
        config = resolve_effective_sync_config(base)
        if not config["enabled"] or not config["endpoint_url"] or not config["token"].strip():
            raise RemoteSyncError("未配置或未开启远程同步，请先用 agy-usage sync config 设置地址和 Token 并启用")
        summary = None if args.refresh else load_cycle_summary(root, config)
        if summary is None:
            summary = fetch_cycle_summary(config["endpoint_url"], config["device_id"], config["token"])
            summary = save_cycle_summary(root, config, summary)
        now = datetime.now(ZoneInfo(REMOTE_SYNC_TIMEZONE))
        summary = normalize_cycle_summary(summary, now)
    except (RemoteSyncError, OSError, ValueError, ZoneInfoNotFoundError) as exc:
        if args.json:
            print(json.dumps({"ok": False, "error": str(exc), "status_code": getattr(exc, "status_code", None)},
                             ensure_ascii=False))
        else:
            print(f"agy-usage sync cycle: {exc}", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(summary, ensure_ascii=False))
    else:
        pool = _selected_pool(summary) or summary.get("fallback_group")
        if pool:
            cycle = dict(pool, source="remote", generated_at=summary.get("generated_at"))
            print("\n".join(_cycle_lines(cycle, now)))
        else:
            print("当前设备没有可见的订阅池。")
    return 0


def run_sync_command(argv):
    parser = argparse.ArgumentParser(
        prog="agy-usage sync",
        description="配置或执行远程用量推送（Schema v1）",
    )
    subparsers = parser.add_subparsers(dest="action")

    def add_common(sub):
        sub.add_argument("--gemini-root", type=Path, default=Path.home() / ".gemini",
                         help="Antigravity 数据目录，默认 ~/.gemini")
        sub.add_argument("--config", type=Path, default=None,
                         help="指定远程推送配置文件路径，默认 ~/.config/agy-usage/remote-sync.json")
        sub.add_argument("--json", action="store_true", help="输出 JSON")

    status_parser = subparsers.add_parser("status", help="查看当前推送配置与最近同步状态")
    add_common(status_parser)

    cycle_parser = subparsers.add_parser("cycle", help="查看远程本期汇总，缓存缺失时自动拉取")
    add_common(cycle_parser)
    cycle_parser.add_argument("--refresh", action="store_true", help="忽略缓存，立即拉取本期汇总")

    config_parser = subparsers.add_parser("config", help="修改远程推送配置")
    add_common(config_parser)
    toggle = config_parser.add_mutually_exclusive_group()
    toggle.add_argument("--enable", action="store_true", help="开启后台定时推送")
    toggle.add_argument("--disable", action="store_true", help="关闭后台定时推送")
    config_parser.add_argument("--url", type=str, default=None, help="完整接收地址（http:// 或 https://）")
    token_group = config_parser.add_mutually_exclusive_group()
    token_group.add_argument("--token", type=str, default=None, help="可选 Bearer Token")
    token_group.add_argument("--token-stdin", action="store_true", help="从标准输入读取 Bearer Token，避免进入 shell 历史")
    token_group.add_argument("--clear-token", action="store_true", help="清空已保存的 Token")
    config_parser.add_argument("--interval", type=int, default=None, help="推送周期（分钟，推荐 1/5/15/30/60）")
    member_group = config_parser.add_mutually_exclusive_group()
    member_group.add_argument("--member", type=str, default=None, help="可选家庭组成员显示名")
    member_group.add_argument("--clear-member", action="store_true", help="清空成员显示名")
    device_group = config_parser.add_mutually_exclusive_group()
    device_group.add_argument("--device", type=str, default=None, help="可选设备备注名")
    device_group.add_argument("--clear-device", action="store_true", help="清空设备备注名")

    push_parser = subparsers.add_parser("push", help="立即推送一次当前本机用量快照")
    add_common(push_parser)
    push_parser.add_argument("--dry-run", action="store_true", help="仅输出完整 JSON Payload，不发起网络请求")
    push_parser.add_argument("--test", action="store_true", help="将 trigger 标记为 test 进行连接测试")

    import_parser = subparsers.add_parser("import", help="一键导入远程推送配置（支持 agy-sync:// 链接、JSON、文件或标准输入）")
    add_common(import_parser)
    import_parser.add_argument("source", nargs="?", default=None,
                               help="agy-sync:// 链接、JSON 字符串、CLI 命令或 '-'（从标准输入读取）")
    import_parser.add_argument("--file", "-f", type=Path, default=None,
                               help="从指定文件读取 agy-sync:// 链接或 JSON 配置")
    import_toggle = import_parser.add_mutually_exclusive_group()
    import_toggle.add_argument("--enable", action="store_true", help="导入后强制开启定时推送")
    import_toggle.add_argument("--disable", action="store_true", help="导入后暂不开启定时推送")
    import_parser.add_argument("--interval", type=int, default=None, help="覆盖导入配置中的推送周期（分钟）")
    import_parser.add_argument("--member", type=str, default=None, help="导入时顺便设置本机成员备注名")
    import_parser.add_argument("--device", type=str, default=None, help="导入时顺便设置本机设备备注名")
    import_parser.add_argument("--push", action="store_true", help="导入完成后立即推送一次验证连通")
    import_parser.add_argument("--test", action="store_true", help="配合 --push 将 trigger 标记为 test")

    export_parser = subparsers.add_parser("export", help="导出当前推送配置为 agy-sync:// 一键导入链接（不含本机 device_id）")
    add_common(export_parser)

    args = parser.parse_args(argv)
    if not args.action:
        parser.print_help()
        return 1

    config_path = remote_sync_config_path(args.config)

    if args.action == "cycle":
        return _run_sync_cycle(args, config_path)

    if args.action == "config":
        raw_token_update = None
        if args.token is not None:
            raw_token_update = args.token
        elif args.token_stdin:
            raw_token_update = sys.stdin.read()
        if raw_token_update is not None:
            valid_token, token_error = validate_sync_token(raw_token_update)
            if token_error is not None:
                print(f"agy-usage sync: {token_error}", file=sys.stderr)
                return 1
        else:
            valid_token = None

        if args.url is not None:
            url_trimmed = args.url.strip()
            if url_trimmed:
                valid_url, error = validate_sync_url(url_trimmed)
                if error is not None:
                    print(f"agy-usage sync: {error}", file=sys.stderr)
                    return 1
            else:
                valid_url = ""
        else:
            valid_url = None

        if args.interval is not None and not (1 <= args.interval <= 1440):
            print("agy-usage sync: 推送周期需在 1 到 1440 分钟之间", file=sys.stderr)
            return 1

        try:
            with _remote_sync_lock(config_path):
                # Avoid nested lock acquisition when the file does not exist yet; we save below.
                config, load_error = load_remote_sync_config_checked(config_path, create_if_missing=False)
                if load_error is not None:
                    print(f"agy-usage sync: {load_error}", file=sys.stderr)
                    return 1
                if args.enable:
                    config["enabled"] = True
                if args.disable:
                    config["enabled"] = False
                if valid_url is not None:
                    config["endpoint_url"] = valid_url
                if valid_token is not None:
                    config["token"] = valid_token
                elif args.clear_token:
                    config["token"] = ""
                if args.interval is not None:
                    config["interval_minutes"] = args.interval
                if args.member is not None:
                    config["member_display_name"] = args.member.strip()
                elif args.clear_member:
                    config["member_display_name"] = ""
                if args.device is not None:
                    config["device_label"] = args.device.strip()
                elif args.clear_device:
                    config["device_label"] = ""
                saved = save_remote_sync_config(config, config_path)
        except OSError as error:
            print(f"agy-usage sync: 保存配置失败：{error}", file=sys.stderr)
            return 1

        summary = {
            "config_path": str(config_path),
            "enabled": saved["enabled"],
            "endpoint_url": saved["endpoint_url"],
            "token_configured": bool(saved["token"]),
            "token_masked": mask_secret(saved["token"]),
            "interval_minutes": saved["interval_minutes"],
            "member_display_name": saved["member_display_name"] or None,
            "device_label": saved["device_label"] or None,
            "device_id": saved["device_id"],
        }
        if args.json:
            print(json.dumps(summary, ensure_ascii=False, indent=2))
        else:
            print(f'已保存推送配置：{config_path}')
            print(f'状态：{"已开启" if saved["enabled"] else "未开启"} · 周期：{saved["interval_minutes"]} 分钟')
            print(f'地址：{saved["endpoint_url"] or "（未填写）"}')
            if saved["token"]:
                print(f'Token：{mask_secret(saved["token"])}')
                if saved["endpoint_url"].lower().startswith("http://"):
                    print("提示：当前为 HTTP 明文传输，建议仅在内网或 Tailscale 内携带 Token")
            print(f'设备 ID：{saved["device_id"]}')
        return 0

    if args.action == "status":
        stored, load_error = load_remote_sync_config_checked(config_path, create_if_missing=True)
        effective = resolve_effective_sync_config(stored)
        state = load_remote_sync_state(config_path)
        valid_url, url_error = validate_sync_url(effective["endpoint_url"])
        _, token_error = validate_sync_token(effective["token"])
        info = {
            "config_path": str(config_path),
            "config_error": load_error,
            "enabled": effective["enabled"],
            "endpoint_url": effective["endpoint_url"],
            "url_valid": valid_url is not None,
            "url_error": url_error if effective["endpoint_url"].strip() else None,
            "token_configured": bool(effective["token"].strip()),
            "token_masked": mask_secret(effective["token"]),
            "token_error": token_error,
            "interval_minutes": effective["interval_minutes"],
            "member_display_name": effective["member_display_name"] or None,
            "device_label": effective["device_label"] or None,
            "device_id": effective["device_id"],
            "cached_accounts": effective["cached_accounts"],
            "account_observed_at": effective["account_observed_at"],
            "last_sync": state or None,
        }
        if args.json:
            print(json.dumps(info, ensure_ascii=False, indent=2))
        else:
            print(f'配置文件  {config_path}')
            if load_error:
                print(f'配置异常  {load_error}')
            print(f'定时推送  {"已开启" if effective["enabled"] else "未开启"}（周期 {effective["interval_minutes"]} 分钟）')
            print(f'服务地址  {effective["endpoint_url"] or "（未填写）"}')
            print(f'鉴权密钥  {mask_secret(effective["token"]) if effective["token"].strip() else "未设置"}')
            if token_error:
                print(f'密钥异常  {token_error}')
            print(f'设备标识  {effective["device_id"]}' + (f'（{effective["device_label"]}）' if effective["device_label"] else ""))
            if effective["member_display_name"]:
                print(f'成员备注  {effective["member_display_name"]}')
            if state:
                state_status = state.get("status")
                if state_status == "ok":
                    status_label = "成功"
                elif state_status == "offline":
                    status_label = "等待网络恢复（离线）"
                else:
                    status_label = "失败"
                code = state.get("last_status_code")
                code_text = f" · HTTP {code}" if code is not None else ""
                print(f'最近同步  {status_label}{code_text} · {state.get("last_attempt_at") or "—"}')
                if state_status == "offline" and state.get("last_success_at"):
                    print(f'上次成功  {state["last_success_at"]}')
                if state.get("last_error"):
                    print(f'失败原因  {state["last_error"]}')
                if state_status == "error" and state.get("next_retry_at"):
                    print(f'下次重试  {state["next_retry_at"]}')
            else:
                print("最近同步  尚未推送")
        return 1 if load_error else 0

    if args.action == "export":
        stored, load_error = load_remote_sync_config_checked(config_path, create_if_missing=False)
        if load_error is not None:
            print(f"agy-usage sync: {load_error}", file=sys.stderr)
            return 1
        effective = resolve_effective_sync_config(stored)
        try:
            uri = export_remote_sync_import_uri(effective)
        except RemoteSyncError as error:
            print(f"agy-usage sync: {error.message}", file=sys.stderr)
            return 1
        if args.json:
            print(json.dumps({"import_uri": uri, "endpoint_url": effective["endpoint_url"]}, ensure_ascii=False, indent=2))
        else:
            print(uri)
        return 0

    if args.action == "import":
        if args.source is not None and args.file is not None:
            print("agy-usage sync import: 不能同时指定位置参数与 --file", file=sys.stderr)
            return 1
        if args.interval is not None and not (1 <= args.interval <= 1440):
            print("agy-usage sync import: 推送周期需在 1 到 1440 分钟之间", file=sys.stderr)
            return 1

        try:
            if args.file is not None:
                raw_input = args.file.expanduser().read_text(encoding="utf-8")
            elif args.source == "-" or (args.source is None and not sys.stdin.isatty()):
                raw_input = sys.stdin.read()
            elif args.source is not None:
                raw_input = args.source
            else:
                print(
                    "用法：agy-usage sync import '<agy-sync://v1?...>' [--push]\n"
                    "  或：agy-usage sync import --file <path> [--push]\n"
                    "  或：echo '<agy-sync://...>' | agy-usage sync import --push",
                    file=sys.stderr,
                )
                return 1
        except OSError as error:
            print(f"agy-usage sync import: 读取导入内容失败：{error}", file=sys.stderr)
            return 1

        try:
            imported = parse_remote_sync_import(raw_input)
        except RemoteSyncError as error:
            if args.json:
                print(json.dumps({"ok": False, "error": error.message}, ensure_ascii=False, indent=2))
            else:
                print(f"agy-usage sync import: {error.message}", file=sys.stderr)
            return 1

        try:
            with _remote_sync_lock(config_path):
                config, load_error = load_remote_sync_config_checked(config_path, create_if_missing=False)
                if load_error is not None:
                    if args.json:
                        print(json.dumps({"ok": False, "error": load_error}, ensure_ascii=False, indent=2))
                    else:
                        print(f"agy-usage sync import: {load_error}", file=sys.stderr)
                    return 1
                config["endpoint_url"] = imported["endpoint_url"]
                config["token"] = imported["token"]
                if args.enable:
                    config["enabled"] = True
                elif args.disable:
                    config["enabled"] = False
                else:
                    config["enabled"] = imported["enabled"]
                if args.interval is not None:
                    config["interval_minutes"] = args.interval
                elif imported["interval_minutes"] is not None:
                    config["interval_minutes"] = imported["interval_minutes"]
                if args.member is not None:
                    config["member_display_name"] = args.member.strip()
                elif imported["member_display_name"] is not None:
                    config["member_display_name"] = imported["member_display_name"]
                if args.device is not None:
                    config["device_label"] = args.device.strip()
                elif imported["device_label"] is not None:
                    config["device_label"] = imported["device_label"]
                saved = save_remote_sync_config(config, config_path)
        except OSError as error:
            if args.json:
                print(json.dumps({"ok": False, "error": f"保存配置失败：{error}"}, ensure_ascii=False, indent=2))
            else:
                print(f"agy-usage sync import: 保存配置失败：{error}", file=sys.stderr)
            return 1

        push_report = None
        push_failed = False
        if args.push:
            try:
                timezone = ZoneInfo(REMOTE_SYNC_TIMEZONE)
            except ZoneInfoNotFoundError:
                print("无法读取 Asia/Shanghai 时区，请安装系统 tzdata。", file=sys.stderr)
                return 1
            effective = resolve_effective_sync_config(saved)
            root = args.gemini_root.expanduser().absolute()
            now = datetime.now(timezone)
            scanner = Scanner(root)
            scanner.scan(now)
            usage_data = build_remote_usage(scanner.cache, sum(scanner.last_failures.values()), now, timezone)
            live_accounts = current_accounts(root)
            if live_accounts:
                observed_iso = format_iso_shanghai(now, timezone)
                _persist_account_cache_if_needed(
                    config_path,
                    live_accounts,
                    observed_iso,
                    create_if_missing=True,
                    fallback_device_id=effective["device_id"],
                )
                effective["cached_accounts"] = _normalize_cached_accounts(live_accounts)
                effective["account_observed_at"] = observed_iso
            trigger = "test" if args.test else "manual"
            payload = build_remote_sync_payload(
                effective,
                usage_data,
                timezone,
                live_accounts=live_accounts,
                live_observed_at=now if live_accounts else None,
                trigger=trigger,
                now=now,
            )
            try:
                result = push_remote_sync_payload(payload, effective["endpoint_url"], effective["token"])
                if isinstance(result.get("policy"), dict):
                    try:
                        save_quota_policy(result["policy"])
                    except OSError:
                        pass
                save_remote_sync_state({
                    "status": "ok",
                    "last_attempt_at": payload["sent_at"],
                    "last_success_at": payload["sent_at"],
                    "last_status_code": result["status_code"],
                    "last_error": None,
                    "consecutive_failures": 0,
                    "trigger": trigger,
                }, config_path)
                push_report = {
                    "ok": True,
                    "status_code": result["status_code"],
                    "event_id": result["event_id"],
                    "sent_at": payload["sent_at"],
                }
            except RemoteSyncError as error:
                push_failed = True
                previous = load_remote_sync_state(config_path)
                save_remote_sync_state({
                    "status": "error",
                    "last_attempt_at": payload["sent_at"],
                    "last_success_at": previous.get("last_success_at"),
                    "last_status_code": error.status_code,
                    "last_error": error.message,
                    "consecutive_failures": int(previous.get("consecutive_failures") or 0) + 1,
                    "trigger": trigger,
                }, config_path)
                push_report = {
                    "ok": False,
                    "status_code": error.status_code,
                    "error": error.message,
                    "event_id": payload["event_id"],
                    "sent_at": payload["sent_at"],
                }

        summary = {
            "ok": not push_failed,
            "config_path": str(config_path),
            "enabled": saved["enabled"],
            "endpoint_url": saved["endpoint_url"],
            "token_configured": bool(saved["token"]),
            "token_masked": mask_secret(saved["token"]),
            "interval_minutes": saved["interval_minutes"],
            "member_display_name": saved["member_display_name"] or None,
            "device_label": saved["device_label"] or None,
            "device_id": saved["device_id"],
            "panel_name": imported["panel_name"],
        }
        if push_report is not None:
            summary["push"] = push_report

        if args.json:
            print(json.dumps(summary, ensure_ascii=False, indent=2))
        else:
            title_suffix = f'（{imported["panel_name"]}）' if imported["panel_name"] else ""
            print(f"已导入远程推送配置{title_suffix}：{config_path}")
            print(f'状态：{"已开启" if saved["enabled"] else "未开启"} · 周期：{saved["interval_minutes"]} 分钟')
            print(f'地址：{saved["endpoint_url"]}')
            if saved["token"]:
                print(f'Token：{mask_secret(saved["token"])}')
            print(f'设备 ID：{saved["device_id"]}')
            if push_report is not None:
                if push_report["ok"]:
                    print(f'首次推送成功（HTTP {push_report["status_code"]}）· event_id={push_report["event_id"]}')
                else:
                    print(f'首次推送失败：{push_report["error"]}', file=sys.stderr)
        return 1 if push_failed else 0

    if args.action == "push":
        try:
            timezone = ZoneInfo(REMOTE_SYNC_TIMEZONE)
        except ZoneInfoNotFoundError:
            print("无法读取 Asia/Shanghai 时区，请安装系统 tzdata。", file=sys.stderr)
            return 1

        stored, load_error = load_remote_sync_config_checked(config_path, create_if_missing=True)
        if load_error is not None:
            if args.json:
                print(json.dumps({"ok": False, "error": load_error}, ensure_ascii=False, indent=2))
            else:
                print(f"推送失败：{load_error}", file=sys.stderr)
            return 1

        effective = resolve_effective_sync_config(stored)
        if not args.dry_run:
            _, url_error = validate_sync_url(effective["endpoint_url"])
            _, token_error = validate_sync_token(effective["token"])
            precheck_error = url_error or token_error
            if precheck_error is not None:
                if args.json:
                    print(json.dumps({
                        "ok": False,
                        "status_code": None,
                        "error": precheck_error,
                    }, ensure_ascii=False, indent=2))
                else:
                    print(f"推送失败：{precheck_error}", file=sys.stderr)
                return 1

        root = args.gemini_root.expanduser().absolute()
        now = datetime.now(timezone)
        scanner = Scanner(root)
        scanner.scan(now)
        usage_data = build_remote_usage(scanner.cache, sum(scanner.last_failures.values()), now, timezone)
        live_accounts = current_accounts(root)
        if live_accounts:
            observed_iso = format_iso_shanghai(now, timezone)
            _persist_account_cache_if_needed(
                config_path,
                live_accounts,
                observed_iso,
                create_if_missing=True,
                fallback_device_id=effective["device_id"],
            )
            effective["cached_accounts"] = _normalize_cached_accounts(live_accounts)
            effective["account_observed_at"] = observed_iso

        trigger = "test" if args.test else "manual"
        payload = build_remote_sync_payload(
            effective,
            usage_data,
            timezone,
            live_accounts=live_accounts,
            live_observed_at=now if live_accounts else None,
            trigger=trigger,
            now=now,
        )

        if args.dry_run:
            print(json.dumps(payload, ensure_ascii=False, indent=2))
            return 0

        try:
            result = push_remote_sync_payload(payload, effective["endpoint_url"], effective["token"])
            if isinstance(result.get("policy"), dict):
                try:
                    save_quota_policy(result["policy"])
                except OSError:
                    pass
            save_remote_sync_state({
                "status": "ok",
                "last_attempt_at": payload["sent_at"],
                "last_success_at": payload["sent_at"],
                "last_status_code": result["status_code"],
                "last_error": None,
                "consecutive_failures": 0,
                "trigger": trigger,
            }, config_path)
            if args.json:
                print(json.dumps({
                    "ok": True,
                    "status_code": result["status_code"],
                    "event_id": result["event_id"],
                    "sent_at": payload["sent_at"],
                    "device_id": payload["device"]["device_id"],
                }, ensure_ascii=False, indent=2))
            else:
                print(f'推送成功（HTTP {result["status_code"]}）· event_id={result["event_id"]}')
            return 0
        except RemoteSyncError as error:
            previous = load_remote_sync_state(config_path)
            save_remote_sync_state({
                "status": "error",
                "last_attempt_at": payload["sent_at"],
                "last_success_at": previous.get("last_success_at"),
                "last_status_code": error.status_code,
                "last_error": error.message,
                "consecutive_failures": int(previous.get("consecutive_failures") or 0) + 1,
                "trigger": trigger,
            }, config_path)
            if args.json:
                print(json.dumps({
                    "ok": False,
                    "status_code": error.status_code,
                    "error": error.message,
                    "event_id": payload["event_id"],
                    "sent_at": payload["sent_at"],
                }, ensure_ascii=False, indent=2))
            else:
                print(f"推送失败：{error.message}", file=sys.stderr)
            return 1

    return 1


# ---- Quota Guard (Local PreInvocation / Stop Hook) ------------------------------------------

QUOTA_GUARD_NAMESPACE = "antigravity-usage-guard"
QUOTA_GUARD_POLICY_FILENAME = "quota-policy.json"
QUOTA_GUARD_CONFIG_FILENAME = "guard-config.json"
QUOTA_GUARD_STATE_FILENAME = "guard-state.json"
QUOTA_GUARD_SCRIPT_FILENAME = "agy-quota-guard.py"
QUOTA_GUARD_TRIGGER_FILENAME = "sync-now.trigger"

QUOTA_GUARD_SCRIPT_SOURCE = r'''#!/usr/bin/env python3
"""Antigravity Usage Guard - Local PreInvocation/Stop Hook (Python stdlib only)."""

from __future__ import annotations

from datetime import datetime, timezone
import fcntl
import json
import os
from pathlib import Path
import stat
import sys
import time


POLICY_FILENAME = "quota-policy.json"
CONFIG_FILENAME = "guard-config.json"
STATE_FILENAME = "guard-state.json"
RATE_FILENAME = "guard-rate.json"
EVENTS_FILENAME = "guard-events.ndjson"
TRIGGER_FILENAME = "sync-now.trigger"
LOCK_FILENAME = "guard.lock"
MAX_EVENT_LINES = 200
MAX_EVENT_BYTES = 64 * 1024
MAX_JSON_BYTES = 1024 * 1024
MAX_STDIN_BYTES = 262144
LOOP_WINDOW_SECONDS = 10.0
LOOP_THRESHOLD = 5
FAST_TRIGGER_RATIO = 0.85
LOCK_WAIT_BUDGET_SECONDS = 0.1
STEADY_ALLOW_SKIP_SECONDS = 60.0


def _parse_cli_args(args: list[str]) -> tuple[str, str | None]:
    mode: str | None = None
    guard_dir_arg: str | None = None
    idx = 0
    while idx < len(args):
        arg = args[idx]
        if arg == "--guard-dir":
            if idx + 1 < len(args):
                guard_dir_arg = args[idx + 1]
                idx += 2
                continue
            idx += 1
            continue
        if arg.startswith("--guard-dir="):
            guard_dir_arg = arg[len("--guard-dir="):]
            idx += 1
            continue
        if not arg.startswith("-") and mode is None:
            mode = arg
        idx += 1
    return mode or "PreInvocation", guard_dir_arg


def _guard_dir(cli_guard_dir: str | None = None) -> Path:
    if isinstance(cli_guard_dir, str) and cli_guard_dir.strip():
        return Path(cli_guard_dir.strip()).expanduser()
    override = os.environ.get("AGY_USAGE_GUARD_DIR", "").strip()
    if override:
        return Path(override).expanduser()
    try:
        script_dir = Path(__file__).resolve().parent
        if (script_dir / CONFIG_FILENAME).exists() or (script_dir / POLICY_FILENAME).exists():
            return script_dir
    except (NameError, OSError, RuntimeError):
        pass
    return Path.home() / ".gemini" / "antigravity-usage"


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _parse_iso(raw: object) -> datetime | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        dt = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=datetime.now().astimezone().tzinfo)
    return dt.astimezone(timezone.utc)


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        os.chmod(path.parent, 0o700)
    except OSError:
        pass
    tmp = path.with_name(f".{path.name}.tmp.{os.getpid()}.{time.monotonic_ns()}")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    replaced = False
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            try:
                os.fchmod(fh.fileno(), 0o600)
            except OSError:
                pass
        os.replace(tmp, path)
        replaced = True
    finally:
        if not replaced:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass


def _atomic_write_json(path: Path, data: object) -> None:
    _atomic_write_text(path, json.dumps(data, ensure_ascii=False, separators=(",", ":")))


def _read_json_dict(path: Path) -> tuple[dict | None, str | None]:
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    except FileNotFoundError:
        return None, "missing"
    except OSError:
        return None, "corrupt"
    try:
        with os.fdopen(fd, "rb") as fh:
            info = os.fstat(fh.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_JSON_BYTES:
                return None, "corrupt"
            parsed = json.loads(fh.read().decode("utf-8"))
    except (OSError, ValueError, TypeError):
        return None, "corrupt"
    if not isinstance(parsed, dict):
        return None, "invalid_type"
    return parsed, None


def _append_event(events_path: Path, event: dict) -> None:
    try:
        events_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        try:
            os.chmod(events_path.parent, 0o700)
        except OSError:
            pass
        line_bytes = (json.dumps(event, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
        fd = os.open(events_path, os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW, 0o600)
        size = 0
        with os.fdopen(fd, "ab") as fh:
            info = os.fstat(fh.fileno())
            if not stat.S_ISREG(info.st_mode):
                return
            try:
                os.fchmod(fh.fileno(), 0o600)
            except OSError:
                pass
            fh.write(line_bytes)
            fh.flush()
            size = os.fstat(fh.fileno()).st_size
        if size > MAX_EVENT_BYTES:
            rfd = os.open(events_path, os.O_RDONLY | os.O_NOFOLLOW)
            with os.fdopen(rfd, "r", encoding="utf-8", errors="replace") as fh:
                if stat.S_ISREG(os.fstat(fh.fileno()).st_mode):
                    lines = fh.read().splitlines()
                    if len(lines) > MAX_EVENT_LINES:
                        lines = lines[-MAX_EVENT_LINES:]
                    _atomic_write_text(events_path, "\n".join(lines) + "\n")
    except OSError:
        pass


def _make_terminate_reply(message: str) -> dict:
    return {
        "injectSteps": [
            {
                "errorMessage": {
                    "userMessage": message,
                }
            }
        ],
        "terminationBehavior": "terminate",
    }


def _evaluate_pre_invocation(guard_dir: Path, hook_payload: dict, now_utc: datetime | None = None) -> tuple[dict, dict]:
    now_dt = now_utc or _now_utc()
    config, _ = _read_json_dict(guard_dir / CONFIG_FILENAME)
    config = config or {}

    if config.get("enabled") is False:
        return {}, {
            "decision": "allow",
            "reason": "local_disabled",
            "stale_warning": None,
            "loop_warning": None,
        }

    policy, policy_err = _read_json_dict(guard_dir / POLICY_FILENAME)

    if policy_err is None and isinstance(policy, dict) and (
        policy.get("guard_enabled") is False or policy.get("decision") == "disabled"
    ):
        return {}, {
            "decision": "allow",
            "reason": "panel_guard_disabled",
            "stale_warning": None,
        }

    cfg_fail = config.get("fail_mode")
    pol_fail = policy.get("fail_mode") if isinstance(policy, dict) else None
    fail_mode = cfg_fail if cfg_fail in ("open", "closed") else (pol_fail if pol_fail in ("open", "closed") else "open")

    stale_reason: str | None = None
    if policy_err is not None or policy is None:
        stale_reason = f"policy_{policy_err or 'missing'}"
    else:
        exp_dt = _parse_iso(policy.get("expires_at"))
        if exp_dt is None:
            stale_reason = "policy_invalid_expiry"
        elif now_dt > exp_dt:
            stale_reason = "policy_expired"

    if stale_reason is not None:
        if fail_mode == "closed":
            msg = (
                "本地预算策略缺失或已过期，当前为保守拦截模式（Fail-Closed）。"
                "请检查 Antigravity Usage Bar / agy-usage 同步状态并刷新策略。"
            )
            return _make_terminate_reply(msg), {
                "decision": "block",
                "reason": stale_reason,
                "message": msg,
                "stale_warning": stale_reason,
            }
        return {}, {
            "decision": "allow",
            "reason": stale_reason,
            "stale_warning": f"预算策略状态异常（{stale_reason}），已按 Fail-Open 放行",
        }

    assert policy is not None

    if policy.get("allowed") is False or policy.get("decision") == "block":
        msg = str(
            policy.get("user_message")
            or "已达到拼车预算上限，已自动暂停本机普通会话调用。"
        )
        return _make_terminate_reply(msg), {
            "decision": "block",
            "reason": "quota_exceeded",
            "message": msg,
            "policy_id": policy.get("policy_id"),
            "stale_warning": None,
        }

    return {}, {
        "decision": "allow",
        "reason": str(policy.get("decision") or "allow"),
        "policy_id": policy.get("policy_id"),
        "stale_warning": None,
    }


def _should_skip_steady_allow_write(state_path: Path, reason: str, now_mono: float) -> bool:
    try:
        st = os.lstat(state_path)
    except OSError:
        return False
    if not stat.S_ISREG(st.st_mode):
        return False
    prev_state, err = _read_json_dict(state_path)
    if err is not None or prev_state is None:
        return False
    if prev_state.get("last_decision") != "allow":
        return False
    if prev_state.get("last_reason") != reason:
        return False
    if prev_state.get("stale_warning") is not None or prev_state.get("loop_warning") is not None:
        return False
    prev_mono = prev_state.get("updated_at_mono")
    if isinstance(prev_mono, (int, float)) and not isinstance(prev_mono, bool):
        elapsed = now_mono - float(prev_mono)
        return 0.0 <= elapsed < STEADY_ALLOW_SKIP_SECONDS
    elapsed_wall = time.time() - st.st_mtime
    return 0.0 <= elapsed_wall < STEADY_ALLOW_SKIP_SECONDS


def _record_pre_invocation_outcome(guard_dir: Path, hook_payload: dict, meta: dict) -> None:
    conv_id = str(hook_payload.get("conversationId") or "").strip()
    now_mono = time.monotonic()
    decision = meta.get("decision", "allow")
    reason = meta.get("reason", "")

    if (
        decision == "allow"
        and not meta.get("stale_warning")
        and not meta.get("loop_warning")
        and _should_skip_steady_allow_write(guard_dir / STATE_FILENAME, reason, now_mono)
    ):
        return

    now_iso = _now_iso()
    lock_path = guard_dir / LOCK_FILENAME
    try:
        guard_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        try:
            os.chmod(guard_dir, 0o700)
        except OSError:
            pass
        lock_fd = os.open(lock_path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        with os.fdopen(lock_fd, "r+", encoding="utf-8") as lock_fh:
            deadline = time.monotonic() + LOCK_WAIT_BUDGET_SECONDS
            locked = False
            while True:
                try:
                    fcntl.flock(lock_fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    locked = True
                    break
                except BlockingIOError:
                    if time.monotonic() >= deadline:
                        return
                    time.sleep(0.005)
                except OSError:
                    return
            try:
                prev_state, _ = _read_json_dict(guard_dir / STATE_FILENAME)
                loop_warning = prev_state.get("loop_warning") if isinstance(prev_state, dict) else None
                should_log_event = decision == "block" or bool(meta.get("stale_warning"))
                denial_count_10s = 0

                if decision == "block" and conv_id:
                    rate_data, _ = _read_json_dict(guard_dir / RATE_FILENAME)
                    rate_data = rate_data if isinstance(rate_data, dict) else {}
                    cleaned_rates: dict[str, list[float]] = {}
                    for k, ts_list in rate_data.items():
                        if isinstance(ts_list, list):
                            kept = [
                                float(t)
                                for t in ts_list
                                if isinstance(t, (int, float))
                                and not isinstance(t, bool)
                                and 0.0 <= (now_mono - float(t)) <= LOOP_WINDOW_SECONDS
                            ]
                            if kept:
                                cleaned_rates[str(k)] = kept[-200:]
                    conv_list = cleaned_rates.get(conv_id, [])
                    conv_list.append(now_mono)
                    cleaned_rates[conv_id] = conv_list
                    denial_count_10s = len(conv_list)
                    _atomic_write_json(guard_dir / RATE_FILENAME, cleaned_rates)

                    if denial_count_10s >= LOOP_THRESHOLD:
                        loop_warning = {
                            "detected_at": now_iso,
                            "conversation_id": conv_id,
                            "count_10s": denial_count_10s,
                            "message": "检测到疑似子代理在超额后连续重复触发拦截，请在 Antigravity 中手动停止子代理。",
                        }
                        # Throttle NDJSON logging during subagent retry storms.
                        if denial_count_10s > LOOP_THRESHOLD and denial_count_10s % 20 != 0:
                            should_log_event = False
                elif decision == "allow":
                    loop_warning = None

                state_payload = {
                    "updated_at": now_iso,
                    "updated_at_mono": now_mono,
                    "last_decision": decision,
                    "last_reason": reason,
                    "last_conversation_id": conv_id or None,
                    "last_block_at": now_iso if decision == "block" else (prev_state.get("last_block_at") if isinstance(prev_state, dict) else None),
                    "last_block_message": meta.get("message") if decision == "block" else (prev_state.get("last_block_message") if isinstance(prev_state, dict) else None),
                    "stale_warning": meta.get("stale_warning"),
                    "loop_warning": loop_warning,
                }
                _atomic_write_json(guard_dir / STATE_FILENAME, state_payload)

                if should_log_event:
                    event_row = {
                        "at": now_iso,
                        "event": "PreInvocation",
                        "decision": decision,
                        "reason": reason,
                        "conversation_id": conv_id or None,
                    }
                    if denial_count_10s >= LOOP_THRESHOLD:
                        event_row["loop_count_10s"] = denial_count_10s
                    _append_event(guard_dir / EVENTS_FILENAME, event_row)
            finally:
                if locked:
                    try:
                        fcntl.flock(lock_fh.fileno(), fcntl.LOCK_UN)
                    except OSError:
                        pass
    except OSError:
        pass


def _handle_stop(guard_dir: Path) -> dict:
    config, _ = _read_json_dict(guard_dir / CONFIG_FILENAME)
    if isinstance(config, dict) and config.get("enabled") is False:
        return {}

    policy, err = _read_json_dict(guard_dir / POLICY_FILENAME)
    if err is None and policy is not None and policy.get("guard_enabled") is True:
        exp_dt = _parse_iso(policy.get("expires_at"))
        is_expired = exp_dt is None or _now_utc() > exp_dt
        should_trigger = policy.get("decision") == "block" or is_expired
        if not should_trigger:
            if "suggested_sync_interval_seconds" in policy:
                should_trigger = policy.get("suggested_sync_interval_seconds") is not None
            else:
                try:
                    ratio = float(policy.get("highest_ratio") or 0.0)
                except (TypeError, ValueError):
                    ratio = 0.0
                should_trigger = ratio >= FAST_TRIGGER_RATIO
        if should_trigger:
            try:
                guard_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
                try:
                    os.chmod(guard_dir, 0o700)
                except OSError:
                    pass
                trigger_path = guard_dir / TRIGGER_FILENAME
                fd = os.open(
                    trigger_path,
                    os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW,
                    0o600,
                )
                try:
                    os.fchmod(fd, 0o600)
                except OSError:
                    pass
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    fh.write(f"{time.time():.3f}\n")
            except OSError:
                pass
    return {}


def _read_stdin_json() -> dict:
    try:
        if sys.stdin is None or sys.stdin.isatty():
            return {}
        raw = sys.stdin.read(MAX_STDIN_BYTES)
        if not raw.strip():
            return {}
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else {}
    except Exception:
        return {}


def main(argv: list[str] | None = None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    mode, cli_guard_dir = _parse_cli_args(args)

    if mode == "verify":
        try:
            guard_dir = _guard_dir(cli_guard_dir)
            t0 = time.perf_counter()
            reply, meta = _evaluate_pre_invocation(guard_dir, {})
            elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            print(json.dumps({"ok": True, "elapsed_ms": elapsed_ms, "reply": reply, "meta": meta}, ensure_ascii=False))
        except BaseException as exc:
            print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 0

    try:
        guard_dir = _guard_dir(cli_guard_dir)
        payload = _read_stdin_json()
        if mode == "Stop":
            reply = _handle_stop(guard_dir)
            print(json.dumps(reply, ensure_ascii=False))
            return 0

        reply, meta = _evaluate_pre_invocation(guard_dir, payload)
        try:
            _record_pre_invocation_outcome(guard_dir, payload, meta)
        except Exception:
            pass
        print(json.dumps(reply, ensure_ascii=False))
        return 0
    except BaseException:
        # Never fail-open silently with invalid stdout; always emit valid JSON.
        print("{}")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
'''


def quota_guard_dir(override=None):
    if override is not None:
        return Path(override).expanduser().absolute()
    env_dir = os.environ.get("AGY_USAGE_GUARD_DIR", "").strip()
    if env_dir:
        return Path(env_dir).expanduser().absolute()
    return Path.home() / ".gemini" / "antigravity-usage"


def hooks_config_path(override=None):
    if override is not None:
        return Path(override).expanduser().absolute()
    return Path.home() / ".gemini" / "config" / "hooks.json"


def _write_private_bytes_atomic(path, raw_bytes, mode=0o600, restrict_dir=True):
    directory = path.parent
    directory.mkdir(parents=True, exist_ok=True, mode=0o700 if restrict_dir else 0o755)
    if restrict_dir:
        try:
            os.chmod(directory, 0o700)
        except OSError:
            pass
    temp_path = directory / f".{path.name}.{uuid.uuid4().hex}.tmp"
    fd = os.open(temp_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, mode)
    replaced = False
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(raw_bytes)
            stream.flush()
            try:
                os.fsync(stream.fileno())
            except OSError:
                pass
        try:
            os.chmod(temp_path, mode)
        except OSError:
            pass
        os.replace(temp_path, path)
        replaced = True
    finally:
        if not replaced:
            try:
                temp_path.unlink(missing_ok=True)
            except OSError:
                pass


def save_quota_policy(policy, guard_dir=None):
    target = quota_guard_dir(guard_dir) / QUOTA_GUARD_POLICY_FILENAME
    _write_private_json_atomic(target, policy)
    return target


def load_quota_policy(guard_dir=None):
    target = quota_guard_dir(guard_dir) / QUOTA_GUARD_POLICY_FILENAME
    try:
        parsed = _read_private_json(target)
        return parsed if isinstance(parsed, dict) else None
    except (OSError, ValueError, TypeError):
        return None


def _read_hooks_json_dict(hpath):
    if hpath.is_symlink():
        raise RemoteSyncError(f"hooks.json 是符号链接，已拒绝读取或修改：{hpath}")
    fd = os.open(hpath, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > 1024 * 1024:
            raise RemoteSyncError(f"hooks.json 不是有效常规文件：{hpath}")
        raw_bytes = stream.read()
    loaded = json.loads(raw_bytes.decode("utf-8"))
    if not isinstance(loaded, dict):
        raise RemoteSyncError("现有 hooks.json 顶层不是 JSON 对象")
    return loaded, raw_bytes


def _prune_hooks_backups(hooks_path, keep=5):
    backups = []
    for candidate in hooks_path.parent.glob("hooks.json.bak.*"):
        try:
            if candidate.is_symlink() or not candidate.is_file():
                continue
            backups.append((candidate.stat().st_mtime_ns, candidate.name, candidate))
        except OSError:
            continue
    backups.sort(key=lambda item: (item[0], item[1]), reverse=True)
    for _, _, old in backups[keep:]:
        try:
            old.unlink(missing_ok=True)
        except OSError:
            pass


def _backup_hooks_file(hooks_path, raw_bytes=None):
    if hooks_path.is_symlink():
        raise RemoteSyncError(f"hooks.json 是符号链接，已拒绝备份：{hooks_path}")
    if not hooks_path.exists():
        return None
    if raw_bytes is None:
        fd = os.open(hooks_path, os.O_RDONLY | os.O_NOFOLLOW)
        with os.fdopen(fd, "rb") as stream:
            raw_bytes = stream.read()
    now_utc = datetime.now(dt_timezone.utc)
    stamp = f"{now_utc.strftime('%Y%m%dT%H%M%S')}{now_utc.microsecond // 1000:03d}Z-{uuid.uuid4().hex[:4]}"
    backup_path = hooks_path.with_name(f"hooks.json.bak.{stamp}")
    _write_private_bytes_atomic(backup_path, raw_bytes, mode=0o600, restrict_dir=False)
    _prune_hooks_backups(hooks_path, keep=5)
    return backup_path


def _resolve_guard_python(explicit=None):
    if explicit:
        return str(explicit)
    return sys.executable or shutil.which("python3") or "/usr/bin/python3"


def install_quota_guard(fail_mode="open", guard_dir=None, hooks_path=None, python_path=None):
    if fail_mode not in ("open", "closed"):
        raise RemoteSyncError("fail_mode 仅支持 open 或 closed")
    gdir = quota_guard_dir(guard_dir)
    hpath = hooks_config_path(hooks_path)
    if hpath.is_symlink():
        raise RemoteSyncError(f"hooks.json 是符号链接，已拒绝覆写：{hpath}")

    script_path = gdir / QUOTA_GUARD_SCRIPT_FILENAME
    py = _resolve_guard_python(python_path)
    q_py = shlex.quote(py)
    q_script = shlex.quote(str(script_path))
    q_gdir = shlex.quote(str(gdir))

    with _remote_sync_lock(hpath, restrict_dir=False):
        hooks_data = {}
        raw_existing = None
        if hpath.exists() or hpath.is_symlink():
            try:
                hooks_data, raw_existing = _read_hooks_json_dict(hpath)
            except RemoteSyncError:
                raise
            except (OSError, ValueError, TypeError) as error:
                raise RemoteSyncError(f"现有 hooks.json 格式无效，已中止以防覆盖：{error}") from error
            _backup_hooks_file(hpath, raw_bytes=raw_existing)

        _write_private_bytes_atomic(script_path, QUOTA_GUARD_SCRIPT_SOURCE.encode("utf-8"), mode=0o700)
        _write_private_json_atomic(gdir / QUOTA_GUARD_CONFIG_FILENAME, {"enabled": True, "fail_mode": fail_mode})

        hooks_data[QUOTA_GUARD_NAMESPACE] = {
            "PreInvocation": [
                {"type": "command", "command": f"{q_py} {q_script} PreInvocation --guard-dir {q_gdir}", "timeout": 2}
            ],
            "Stop": [
                {"type": "command", "command": f"{q_py} {q_script} Stop --guard-dir {q_gdir}", "timeout": 2}
            ],
        }
        _write_private_json_atomic(hpath, hooks_data, restrict_dir=False)
    return get_quota_guard_status(guard_dir=gdir, hooks_path=hpath)


def uninstall_quota_guard(guard_dir=None, hooks_path=None):
    gdir = quota_guard_dir(guard_dir)
    hpath = hooks_config_path(hooks_path)
    if hpath.is_symlink():
        raise RemoteSyncError(f"hooks.json 是符号链接，已拒绝修改：{hpath}")

    with _remote_sync_lock(hpath, restrict_dir=False):
        if hpath.exists() or hpath.is_symlink():
            try:
                loaded, raw_existing = _read_hooks_json_dict(hpath)
            except RemoteSyncError:
                raise
            except (OSError, ValueError, TypeError) as error:
                raise RemoteSyncError(f"现有 hooks.json 格式无效，已中止卸载：{error}") from error
            if QUOTA_GUARD_NAMESPACE in loaded:
                _backup_hooks_file(hpath, raw_bytes=raw_existing)
                loaded.pop(QUOTA_GUARD_NAMESPACE, None)
                _write_private_json_atomic(hpath, loaded, restrict_dir=False)

    cfg_path = gdir / QUOTA_GUARD_CONFIG_FILENAME
    if cfg_path.exists():
        try:
            cfg = _read_private_json(cfg_path)
            if not isinstance(cfg, dict):
                cfg = {}
        except (OSError, ValueError, TypeError):
            cfg = {}
        cfg["enabled"] = False
        cfg.setdefault("fail_mode", "open")
        _write_private_json_atomic(cfg_path, cfg)

    state_path = gdir / QUOTA_GUARD_STATE_FILENAME
    if state_path.exists():
        try:
            st = _read_private_json(state_path)
            if isinstance(st, dict) and (st.get("loop_warning") is not None or st.get("stale_warning") is not None):
                st["loop_warning"] = None
                st["stale_warning"] = None
                _write_private_json_atomic(state_path, st)
        except (OSError, ValueError, TypeError):
            pass

    try:
        (gdir / QUOTA_GUARD_TRIGGER_FILENAME).unlink(missing_ok=True)
    except OSError:
        pass

    return get_quota_guard_status(guard_dir=gdir, hooks_path=hpath)


def get_quota_guard_status(guard_dir=None, hooks_path=None):
    gdir = quota_guard_dir(guard_dir)
    hpath = hooks_config_path(hooks_path)
    script_path = gdir / QUOTA_GUARD_SCRIPT_FILENAME
    script_installed = script_path.exists() and not script_path.is_symlink()

    hook_installed = False
    hooks_error = None
    if hpath.exists() or hpath.is_symlink():
        try:
            loaded, _ = _read_hooks_json_dict(hpath)
            ns_entry = loaded.get(QUOTA_GUARD_NAMESPACE)
            if isinstance(ns_entry, dict):
                pre = ns_entry.get("PreInvocation")
                stop = ns_entry.get("Stop")
                hook_installed = (isinstance(pre, list) and len(pre) > 0) or (isinstance(stop, list) and len(stop) > 0)
        except RemoteSyncError as error:
            hooks_error = error.message
        except (OSError, ValueError, TypeError):
            hooks_error = "hooks.json 格式无效"

    cfg_path = gdir / QUOTA_GUARD_CONFIG_FILENAME
    local_enabled = True
    fail_mode = "open"
    if cfg_path.exists():
        try:
            cfg = _read_private_json(cfg_path)
            if isinstance(cfg, dict):
                local_enabled = bool(cfg.get("enabled", True))
                if cfg.get("fail_mode") in ("open", "closed"):
                    fail_mode = cfg["fail_mode"]
        except (OSError, ValueError, TypeError):
            pass

    policy = load_quota_policy(gdir)
    runtime_state = None
    state_path = gdir / QUOTA_GUARD_STATE_FILENAME
    if state_path.exists():
        try:
            st = _read_private_json(state_path)
            if isinstance(st, dict):
                runtime_state = st
        except (OSError, ValueError, TypeError):
            pass

    return {
        "guard_dir": str(gdir),
        "hooks_path": str(hpath),
        "hook_installed": hook_installed,
        "script_installed": script_installed,
        "local_enabled": local_enabled,
        "active": bool(hook_installed and script_installed and local_enabled),
        "fail_mode": fail_mode,
        "hooks_error": hooks_error,
        "policy": policy,
        "runtime_state": runtime_state,
    }


def _device_url_from_push(endpoint_url, device_id, resource):
    valid_url, url_error = validate_sync_url(endpoint_url)
    if url_error is not None:
        raise RemoteSyncError(url_error)
    clean_device_id = (device_id or "").strip() if isinstance(device_id, str) else ""
    if not _is_valid_device_id(clean_device_id):
        raise RemoteSyncError("设备 ID 格式无效")
    parts = urlsplit(valid_url)
    path = (parts.path or "").rstrip("/")
    if path.endswith("/api/v1/usage/push"):
        next_path = path[: -len("/api/v1/usage/push")] + "/api/v1/" + resource
    elif path.endswith("/usage/push"):
        next_path = path[: -len("/usage/push")] + "/" + resource
    elif path.endswith("/push"):
        next_path = path[: -len("/push")] + "/" + resource
    elif "/api/v1/" in path:
        next_path = path[: path.index("/api/v1/")] + "/api/v1/" + resource
    elif path.endswith("/api/v1"):
        next_path = path + "/" + resource
    else:
        next_path = "/api/v1/" + resource
    qs = parse_qs(parts.query, keep_blank_values=True)
    qs["device_id"] = [clean_device_id]
    flat_items = [(k, v) for k, vals in qs.items() for v in vals]
    return urlunsplit((parts.scheme, parts.netloc, next_path, urlencode(flat_items), ""))


def quota_check_url_from_push(endpoint_url, device_id):
    return _device_url_from_push(endpoint_url, device_id, "quota/check")


def cycle_summary_url_from_push(endpoint_url, device_id):
    return _device_url_from_push(endpoint_url, device_id, "cycle/summary")


def fetch_quota_policy(endpoint_url, device_id, token="", opener=None):
    check_url = quota_check_url_from_push(endpoint_url, device_id)
    valid_token, token_error = validate_sync_token(token)
    if token_error is not None:
        raise RemoteSyncError(token_error)

    headers = {
        "Accept": "application/json",
        "X-Device-Id": device_id,
    }
    if valid_token:
        headers["Authorization"] = f"Bearer {valid_token}"

    request = urllib_request.Request(check_url, headers=headers, method="GET")
    if opener is None:
        opener = urllib_request.build_opener(
            _SyncNoRedirectHandler(),
            urllib_request.HTTPSHandler(context=ssl.create_default_context()),
        )

    try:
        with opener.open(request, timeout=REMOTE_SYNC_TIMEOUT) as response:
            status = getattr(response, "status", None) or response.getcode()
            body_bytes = response.read(524288)
            if 200 <= status <= 299:
                parsed = json.loads(body_bytes.decode("utf-8", errors="replace"))
                if isinstance(parsed, dict) and isinstance(parsed.get("policy"), dict):
                    return parsed["policy"]
                raise RemoteSyncError("服务端未返回有效策略", status_code=status)
            detail = _extract_sync_error_detail(body_bytes[:REMOTE_SYNC_MAX_ERROR_BYTES])
            if 300 <= status <= 399:
                raise RemoteSyncError(f"服务器返回重定向（HTTP {status}）", status_code=status)
            if status in (401, 403):
                raise RemoteSyncError(f"鉴权失败（HTTP {status}）{('：' + detail) if detail else ''}", status_code=status, is_auth_error=True)
            raise RemoteSyncError(f"服务端返回异常（HTTP {status}）{('：' + detail) if detail else ''}", status_code=status)
    except urllib_error.HTTPError as error:
        status = error.code
        try:
            err_bytes = error.read(REMOTE_SYNC_MAX_ERROR_BYTES)
        except (OSError, http.client.HTTPException):
            err_bytes = b""
        detail = _extract_sync_error_detail(err_bytes)
        if status in (401, 403):
            raise RemoteSyncError(f"鉴权失败（HTTP {status}）{('：' + detail) if detail else ''}", status_code=status, is_auth_error=True) from None
        raise RemoteSyncError(f"服务端拒绝（HTTP {status}）{('：' + detail) if detail else ''}", status_code=status) from None
    except (urllib_error.URLError, TimeoutError, socket.timeout, http.client.HTTPException, ValueError, OSError) as error:
        raise RemoteSyncError(f"获取策略失败：{error}") from None


_TUI_BADGE_CACHE: dict[str, object] = {
    "dir": None,
    "checked_at": -1e9,
    "mtimes": None,
    "badge": None,
}


def _file_mtime_ns(path):
    try:
        return path.stat().st_mtime_ns
    except OSError:
        return None


def _tui_guard_badge():
    gdir = quota_guard_dir()
    cfg_path = gdir / QUOTA_GUARD_CONFIG_FILENAME
    pol_path = gdir / QUOTA_GUARD_POLICY_FILENAME
    state_path = gdir / QUOTA_GUARD_STATE_FILENAME
    now_mono = monotonic()
    mtimes = (_file_mtime_ns(cfg_path), _file_mtime_ns(pol_path), _file_mtime_ns(state_path))
    if (
        _TUI_BADGE_CACHE["dir"] == str(gdir)
        and _TUI_BADGE_CACHE["mtimes"] == mtimes
        and (now_mono - float(_TUI_BADGE_CACHE["checked_at"])) < 2.0
    ):
        return _TUI_BADGE_CACHE["badge"]

    badge = None
    local_disabled = False
    try:
        if cfg_path.exists():
            cfg = _read_private_json(cfg_path)
            if isinstance(cfg, dict) and cfg.get("enabled") is False:
                local_disabled = True
    except (OSError, ValueError, TypeError):
        pass

    if not local_disabled:
        loop_warning = False
        try:
            if state_path.exists():
                st = _read_private_json(state_path)
                if isinstance(st, dict) and st.get("loop_warning"):
                    loop_warning = True
        except (OSError, ValueError, TypeError):
            pass

        if loop_warning:
            badge = ("  ·  子代理循环拦截", "amber")
        else:
            policy = load_quota_policy(gdir)
            if isinstance(policy, dict) and policy.get("guard_enabled"):
                exp_raw = policy.get("expires_at")
                exp_dt = _parse_timestamp(exp_raw) if isinstance(exp_raw, str) else None
                if exp_dt is not None and datetime.now(dt_timezone.utc) <= exp_dt.astimezone(dt_timezone.utc):
                    dec = policy.get("decision")
                    if dec == "block":
                        badge = ("  ·  预算已拦截", "amber")
                    elif dec == "warn":
                        badge = ("  ·  预算预警", "amber")

    _TUI_BADGE_CACHE["dir"] = str(gdir)
    _TUI_BADGE_CACHE["checked_at"] = now_mono
    _TUI_BADGE_CACHE["mtimes"] = mtimes
    _TUI_BADGE_CACHE["badge"] = badge
    return badge


def run_guard_command(argv):
    parser = argparse.ArgumentParser(
        prog="agy-usage guard",
        description="管理 Antigravity 本机预算拦截全局 Hook（仅覆盖普通会话）",
    )
    subparsers = parser.add_subparsers(dest="action")

    def add_guard_common(sub):
        sub.add_argument("--guard-dir", type=Path, default=None, help="覆盖 Guard 状态目录，默认 ~/.gemini/antigravity-usage")
        sub.add_argument("--hooks-path", type=Path, default=None, help="覆盖 hooks.json 路径，默认 ~/.gemini/config/hooks.json")
        sub.add_argument("--json", action="store_true", help="输出 JSON")

    install_p = subparsers.add_parser("install", help="安装并启用全局 Hook 熔断器")
    add_guard_common(install_p)
    install_p.add_argument("--fail-mode", choices=("open", "closed"), default="open", help="策略缺失或过期时的兜底行为，默认 open")

    uninstall_p = subparsers.add_parser("uninstall", help="卸载全局 Hook 熔断器（保留其他 Hook）")
    add_guard_common(uninstall_p)

    status_p = subparsers.add_parser("status", help="查看 Hook 安装状态与当前本地策略")
    add_guard_common(status_p)

    check_p = subparsers.add_parser("check", help="从面板拉取并刷新本地策略缓存")
    add_guard_common(check_p)
    check_p.add_argument("--config", type=Path, default=None, help="远程推送配置文件路径")

    verify_p = subparsers.add_parser("verify", help="干跑本地 Guard 脚本，校验输出合法性与响应耗时")
    add_guard_common(verify_p)

    args = parser.parse_args(argv)
    if not args.action:
        parser.print_help()
        return 1

    try:
        if args.action == "install":
            st = install_quota_guard(fail_mode=args.fail_mode, guard_dir=args.guard_dir, hooks_path=args.hooks_path)
            if args.json:
                print(json.dumps(st, ensure_ascii=False, indent=2))
            else:
                print(f"已安装全局 Hook：{st['hooks_path']}（兜底模式：{st['fail_mode']}，仅覆盖普通会话）")
            return 0

        if args.action == "uninstall":
            st = uninstall_quota_guard(guard_dir=args.guard_dir, hooks_path=args.hooks_path)
            if args.json:
                print(json.dumps(st, ensure_ascii=False, indent=2))
            else:
                print(f"已卸载本工具 Hook：{st['hooks_path']}（其他 Hook 已保留）")
            return 0

        if args.action == "status":
            st = get_quota_guard_status(guard_dir=args.guard_dir, hooks_path=args.hooks_path)
            if args.json:
                print(json.dumps(st, ensure_ascii=False, indent=2))
            else:
                print(f"启用状态：{'已启用' if st['active'] else ('已安装但未启用' if st['hook_installed'] else '未安装')}")
                print(f"兜底模式：{st['fail_mode']} · 目录：{st['guard_dir']}")
                pol = st.get("policy")
                if isinstance(pol, dict):
                    print(f"面板策略：{pol.get('decision')} · 最高水位 {round(float(pol.get('highest_ratio') or 0) * 100, 1)}% · 过期时间 {pol.get('expires_at')}")
                else:
                    print("面板策略：尚未缓存")
                rs = st.get("runtime_state") or {}
                if rs.get("loop_warning"):
                    print(f"⚠ 子代理告警：{rs['loop_warning'].get('message')}")
            return 0

        if args.action == "check":
            config_path = remote_sync_config_path(args.config)
            stored, load_error = load_remote_sync_config_checked(config_path, create_if_missing=True)
            if load_error is not None:
                if args.json:
                    print(json.dumps({"ok": False, "error": load_error}, ensure_ascii=False, indent=2))
                else:
                    print(f"agy-usage guard: {load_error}", file=sys.stderr)
                return 1
            effective = resolve_effective_sync_config(stored)
            policy = fetch_quota_policy(effective["endpoint_url"], effective["device_id"], effective["token"])
            save_quota_policy(policy, guard_dir=args.guard_dir)
            if args.json:
                print(json.dumps({"ok": True, "policy": policy}, ensure_ascii=False, indent=2))
            else:
                print(f"已刷新策略：decision={policy.get('decision')} · highest_ratio={policy.get('highest_ratio')}")
            return 0

        if args.action == "verify":
            gdir = quota_guard_dir(args.guard_dir)
            script_path = gdir / QUOTA_GUARD_SCRIPT_FILENAME
            env = dict(os.environ)
            env["AGY_USAGE_GUARD_DIR"] = str(gdir)
            if script_path.exists():
                proc = subprocess.run(
                    [_resolve_guard_python(), str(script_path), "verify", "--guard-dir", str(gdir)],
                    capture_output=True,
                    text=True,
                    env=env,
                    timeout=5,
                )
                out = proc.stdout.strip() or "{}"
                print(out)
                return proc.returncode
            # Fallback to dry-running in-memory script source via python -c
            proc = subprocess.run(
                [_resolve_guard_python(), "-c", QUOTA_GUARD_SCRIPT_SOURCE, "verify", "--guard-dir", str(gdir)],
                capture_output=True,
                text=True,
                env=env,
                timeout=5,
            )
            print(proc.stdout.strip() or "{}")
            return proc.returncode
    except RemoteSyncError as error:
        if getattr(args, "json", False):
            print(json.dumps({"ok": False, "error": error.message}, ensure_ascii=False, indent=2))
        else:
            print(f"agy-usage guard: {error.message}", file=sys.stderr)
        return 1
    except (OSError, subprocess.TimeoutExpired) as error:
        msg = f"执行失败：{error}"
        if getattr(args, "json", False):
            print(json.dumps({"ok": False, "error": msg}, ensure_ascii=False, indent=2))
        else:
            print(f"agy-usage guard: {msg}", file=sys.stderr)
        return 1
    return 1


# ---- Self-updater ---------------------------------------------------------------------------


class UpdateError(Exception):
    def __init__(self, message, code="error"):
        super().__init__(message)
        self.message = message
        self.code = code


@dataclass(frozen=True)
class CliReleaseInfo:
    version: str
    tag_name: str
    title: str
    html_url: str
    asset_name: str
    download_url: str
    asset_size: int
    checksum_url: str | None = None
    inline_sha256: str | None = None


def parse_version(raw):
    if not isinstance(raw, str):
        return None
    text = raw.strip()
    if not text:
        return None
    if text[0] in ("v", "V"):
        text = text[1:]
    if not text:
        return None
    if "+" in text:
        text, build_meta = text.split("+", 1)
        if not build_meta:
            return None
    if "-" in text:
        core_part, pre_part = text.split("-", 1)
    else:
        core_part, pre_part = text, None
    core_segments = core_part.split(".")
    if not core_segments or any(not seg or not seg.isascii() or not seg.isdigit() for seg in core_segments):
        return None
    core = [int(seg) for seg in core_segments]
    while len(core) > 1 and core[-1] == 0:
        core.pop()

    prerelease = []
    if pre_part is not None:
        pre_segments = pre_part.split(".")
        if not pre_segments:
            return None
        for seg in pre_segments:
            if not seg or not re.fullmatch(r"[0-9A-Za-z-]+", seg):
                return None
            if seg.isdigit():
                # SemVer 2.0.0 §11.4.3: numeric identifiers sort before alphanumeric identifiers.
                prerelease.append((0, int(seg)))
            else:
                prerelease.append((1, seg))
    return tuple(core), tuple(prerelease), text


def compare_versions(left, right):
    parsed_left = parse_version(left)
    parsed_right = parse_version(right)
    if parsed_left is None or parsed_right is None:
        raise UpdateError("无法解析版本号", code="invalid_version")
    left_core, left_pre, _ = parsed_left
    right_core, right_pre, _ = parsed_right
    length = max(len(left_core), len(right_core))
    for index in range(length):
        lv = left_core[index] if index < len(left_core) else 0
        rv = right_core[index] if index < len(right_core) else 0
        if lv != rv:
            return -1 if lv < rv else 1
    if not left_pre and not right_pre:
        return 0
    if not left_pre:
        return 1
    if not right_pre:
        return -1
    for lp, rp in zip(left_pre, right_pre):
        if lp != rp:
            return -1 if lp < rp else 1
    if len(left_pre) != len(right_pre):
        return -1 if len(left_pre) < len(right_pre) else 1
    return 0


def is_trusted_github_url(url):
    try:
        parsed = urlparse(url)
    except ValueError:
        return False
    if parsed.scheme.lower() != "https":
        return False
    host = (parsed.hostname or "").lower()
    if not host:
        return False
    if host in UPDATE_TRUSTED_HOSTS:
        return True
    if host.endswith(".githubusercontent.com") and len(host) > len(".githubusercontent.com") and not host.startswith("."):
        return True
    return False


class _TrustedRedirectHandler(urllib_request.HTTPRedirectHandler):
    def __init__(self, trust_check):
        super().__init__()
        self._trust_check = trust_check

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not self._trust_check(newurl):
            host = urlparse(newurl).hostname or "unknown"
            raise UpdateError(f"更新下载地址不受信任（{host}），已中止更新。", code="untrusted_url")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _http_get(url, headers=None, timeout=15, max_bytes=UPDATE_RELEASE_LIMIT, trust_check=is_trusted_github_url):
    if not trust_check(url):
        host = urlparse(url).hostname or "unknown"
        raise UpdateError(f"更新下载地址不受信任（{host}），已中止更新。", code="untrusted_url")

    req_headers = {"User-Agent": f"AntigravityUsageBar-CLI/{APP_VERSION}"}
    if headers:
        req_headers.update(headers)
    req = urllib_request.Request(url, headers=req_headers, method="GET")
    opener = urllib_request.build_opener(
        urllib_request.HTTPSHandler(context=ssl.create_default_context()),
        _TrustedRedirectHandler(trust_check),
    )
    try:
        with opener.open(req, timeout=timeout) as resp:
            status = getattr(resp, "status", 200)
            resp_headers = {k.lower(): v for k, v in resp.headers.items()}
            body = bytearray()
            while True:
                chunk = resp.read(65536)
                if not chunk:
                    break
                body.extend(chunk)
                if len(body) > max_bytes:
                    raise UpdateError("下载内容超出安全体积限制，已中止更新。", code="file_too_large")
            return status, resp_headers, bytes(body)
    except UpdateError:
        raise
    except urllib_error.HTTPError as exc:
        resp_headers = {k.lower(): v for k, v in (exc.headers.items() if exc.headers else ())}
        return exc.code, resp_headers, b""
    except (urllib_error.URLError, OSError, TimeoutError, http.client.HTTPException) as exc:
        reason = getattr(exc, "reason", exc)
        raise UpdateError(f"网络请求失败：{reason}", code="network") from None


def parse_sha256_text(text, expected_filename):
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if not lines:
        raise UpdateError("SHA-256 校验文件内容为空。", code="checksum_mismatch")
    for line in lines:
        parts = line.split(None, 1)
        digest = parts[0].lower()
        if not SHA256_HEX.fullmatch(digest):
            continue
        if len(parts) == 2:
            filename = parts[1].strip()
            if filename.startswith("*"):
                filename = filename[1:]
            if Path(filename).name == expected_filename:
                return digest
        elif len(lines) == 1:
            return digest
    raise UpdateError("安装包 SHA-256 校验未通过。", code="checksum_mismatch")


def parse_github_release(payload_bytes, trust_check=is_trusted_github_url):
    try:
        payload = json.loads(payload_bytes.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise UpdateError("无法解析最新版本的发布信息。", code="invalid_payload") from None
    if not isinstance(payload, dict):
        raise UpdateError("无法解析最新版本的发布信息。", code="invalid_payload")
    if payload.get("draft") is True or payload.get("prerelease") is True:
        return None

    tag_name = payload.get("tag_name")
    html_url = payload.get("html_url")
    parsed_ver = parse_version(tag_name)
    if parsed_ver is None or not isinstance(html_url, str) or not trust_check(html_url):
        raise UpdateError("无法解析最新版本的发布信息。", code="invalid_payload")

    assets = payload.get("assets")
    if not isinstance(assets, list):
        raise UpdateError("最新版本暂未提供 CLI 安装文件。", code="no_asset")

    # Prefer the stamped standalone `agy-usage` script, falling back to `agy_usage.py`.
    selected = None
    for preferred_name in ("agy-usage", "agy_usage.py"):
        for item in assets:
            if isinstance(item, dict) and item.get("name") == preferred_name:
                selected = item
                break
        if selected is not None:
            break
    if selected is None:
        raise UpdateError("最新版本暂未提供 CLI 更新文件（agy-usage）。", code="no_asset")

    asset_name = selected["name"]
    download_url = selected.get("browser_download_url")
    if not isinstance(download_url, str) or not download_url:
        raise UpdateError("无法解析最新版本的发布信息。", code="invalid_payload")
    if not trust_check(download_url):
        host = urlparse(download_url).hostname or "unknown"
        raise UpdateError(f"更新下载地址不受信任（{host}），已中止更新。", code="untrusted_url")

    checksum_url = None
    inline_sha256 = None
    sidecar_name = f"{asset_name}.sha256"
    for item in assets:
        if isinstance(item, dict) and item.get("name") == sidecar_name:
            candidate = item.get("browser_download_url")
            if isinstance(candidate, str) and candidate:
                if not trust_check(candidate):
                    host = urlparse(candidate).hostname or "unknown"
                    raise UpdateError(f"更新校验地址不受信任（{host}），已中止更新。", code="untrusted_url")
                checksum_url = candidate
            break

    if checksum_url is None:
        raw_digest = selected.get("digest")
        if isinstance(raw_digest, str) and raw_digest.strip().lower().startswith("sha256:"):
            candidate_hex = raw_digest.strip()[7:].lower()
            if SHA256_HEX.fullmatch(candidate_hex):
                inline_sha256 = candidate_hex

    if checksum_url is None and inline_sha256 is None:
        raise UpdateError("该版本缺少 SHA-256 校验信息，已取消自动更新。", code="missing_checksum")

    raw_size = selected.get("size")
    asset_size = raw_size if isinstance(raw_size, int) and raw_size >= 0 else 0
    title = (payload.get("name") or "").strip() if isinstance(payload.get("name"), str) else ""
    return CliReleaseInfo(
        version=parsed_ver[2],
        tag_name=tag_name,
        title=title or f"Antigravity Usage Bar v{parsed_ver[2]}",
        html_url=html_url,
        asset_name=asset_name,
        download_url=download_url,
        asset_size=asset_size,
        checksum_url=checksum_url,
        inline_sha256=inline_sha256,
    )


def update_cache_path():
    xdg = os.environ.get("XDG_CACHE_HOME")
    base = Path(xdg) if xdg and Path(xdg).is_absolute() else Path.home() / ".cache"
    return base / "agy-usage" / "update_check.json"


def _load_update_cache(cache_path=None):
    path = cache_path or update_cache_path()
    try:
        data = _read_regular_json(path)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError, TypeError):
        return {}


def _load_cached_available_update(
    current_version=APP_VERSION,
    cache_path=None,
    trust_check=is_trusted_github_url,
):
    cache = _load_update_cache(cache_path)
    cached_body = cache.get("payload")
    if not isinstance(cached_body, str) or not cached_body:
        return None
    try:
        release = parse_github_release(cached_body.encode("utf-8"), trust_check=trust_check)
    except (UpdateError, UnicodeError, ValueError, TypeError):
        return None
    if release is not None and compare_versions(release.version, current_version) > 0:
        return release
    return None


def _save_update_cache(payload, cache_path=None):
    path = cache_path or update_cache_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            path.parent.chmod(0o700)
        except OSError:
            pass
        _write_json_atomic(path.parent, path.name, payload)
        try:
            path.chmod(0o600)
        except OSError:
            pass
    except OSError:
        pass


def fetch_latest_cli_release(
    repo=UPDATE_REPO,
    *,
    cache_path=None,
    use_ttl=False,
    timeout=15,
    http_get=_http_get,
    trust_check=is_trusted_github_url,
    now_ts=None,
):
    if not REPO_SLUG_RE.fullmatch(repo):
        raise UpdateError(f"无效的更新仓库配置：{repo}", code="invalid_config")

    now = wall_time() if now_ts is None else now_ts
    cache = _load_update_cache(cache_path)
    cached_etag = cache.get("etag") if isinstance(cache.get("etag"), str) else None
    cached_body = cache.get("payload") if isinstance(cache.get("payload"), str) else None
    cached_at = cache.get("checked_at") if isinstance(cache.get("checked_at"), (int, float)) else None

    if use_ttl and cached_at is not None and cached_body is not None and (now - cached_at) < UPDATE_CHECK_INTERVAL:
        return parse_github_release(cached_body.encode("utf-8"), trust_check=trust_check)

    api_url = f"https://api.github.com/repos/{repo}/releases/latest"
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if cached_etag and cached_body is not None:
        headers["If-None-Match"] = cached_etag

    status, resp_headers, body = http_get(
        api_url,
        headers=headers,
        timeout=timeout,
        max_bytes=UPDATE_RELEASE_LIMIT,
        trust_check=trust_check,
    )
    if status == 200:
        release = parse_github_release(body, trust_check=trust_check)
        _save_update_cache({
            "checked_at": now,
            "etag": resp_headers.get("etag"),
            "payload": body.decode("utf-8", errors="replace"),
        }, cache_path)
        return release
    if status == 304 and cached_body is not None:
        _save_update_cache({
            "checked_at": now,
            "etag": cached_etag,
            "payload": cached_body,
        }, cache_path)
        return parse_github_release(cached_body.encode("utf-8"), trust_check=trust_check)
    if status == 404:
        return None
    if status in (403, 429) and (status == 429 or resp_headers.get("x-ratelimit-remaining") == "0"):
        raise UpdateError("GitHub 接口请求受限，请稍后再试。", code="rate_limited")
    raise UpdateError(f"更新服务器返回异常状态（HTTP {status}）。", code="http_status")


def is_git_source_checkout(script_path):
    resolved = Path(script_path).resolve()
    return (
        resolved.name == "agy_usage.py"
        and resolved.parent.name == "Linux"
        and (resolved.parent.parent / ".git").exists()
    )


def validate_downloaded_script(script_bytes, expected_sha256, expected_version):
    actual_sha256 = hashlib.sha256(script_bytes).hexdigest().lower()
    if actual_sha256 != expected_sha256.lower():
        raise UpdateError("安装包 SHA-256 校验未通过，请重试。", code="checksum_mismatch")
    try:
        source = script_bytes.decode("utf-8")
    except UnicodeDecodeError:
        raise UpdateError("下载的更新文件不是有效的 UTF-8 Python 脚本。", code="invalid_script") from None
    first_line = source.splitlines()[0] if source.splitlines() else ""
    if not first_line.startswith("#!") or "python" not in first_line.lower():
        raise UpdateError("下载的更新文件缺少有效的 Python shebang。", code="invalid_script")
    try:
        compile(source, "agy-usage", "exec")
    except SyntaxError as exc:
        raise UpdateError(f"下载的更新文件存在语法错误：{exc}", code="invalid_script") from None

    match = APP_VERSION_LINE.search(source)
    if match is None:
        raise UpdateError("下载的更新文件缺少版本声明。", code="invalid_script")
    downloaded_version = match.group(1)
    if compare_versions(downloaded_version, expected_version) != 0:
        raise UpdateError(
            f"脚本内版本号（v{downloaded_version}）与目标发布版本（v{expected_version}）不一致。",
            code="version_mismatch",
        )
    return source


def restart_systemd_service_if_active():
    if sys.platform != "linux" or shutil.which("systemctl") is None:
        return "not_applicable"
    try:
        check = subprocess.run(
            ["systemctl", "--user", "is-active", "--quiet", "agy-usage.service"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=5,
            check=False,
        )
        if check.returncode != 0:
            return "inactive"
        restart = subprocess.run(
            ["systemctl", "--user", "restart", "agy-usage.service"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
            timeout=10,
            check=False,
        )
        return "restarted" if restart.returncode == 0 else "restart_failed"
    except (OSError, subprocess.SubprocessError):
        return "not_applicable"


def check_cli_update(
    *,
    current_version=APP_VERSION,
    repo=UPDATE_REPO,
    cache_path=None,
    use_ttl=False,
    timeout=15,
    http_get=_http_get,
    trust_check=is_trusted_github_url,
):
    release = fetch_latest_cli_release(
        repo=repo,
        cache_path=cache_path,
        use_ttl=use_ttl,
        timeout=timeout,
        http_get=http_get,
        trust_check=trust_check,
    )
    if release is None:
        return {
            "status": "up_to_date",
            "current_version": current_version,
            "latest_version": current_version,
            "update_available": False,
            "release": None,
            "release_url": f"https://github.com/{repo}/releases/latest",
        }
    newer = compare_versions(release.version, current_version) > 0
    return {
        "status": "update_available" if newer else "up_to_date",
        "current_version": current_version,
        "latest_version": release.version,
        "update_available": newer,
        "release": release,
        "release_url": release.html_url,
        "asset_name": release.asset_name,
        "asset_size": release.asset_size,
    }


def install_cli_update(
    *,
    release=None,
    target_path=None,
    current_version=APP_VERSION,
    repo=UPDATE_REPO,
    force=False,
    restart_service=True,
    cache_path=None,
    timeout=30,
    http_get=_http_get,
    trust_check=is_trusted_github_url,
    restart_fn=restart_systemd_service_if_active,
):
    target = Path(target_path if target_path is not None else __file__).resolve()
    if not force and is_git_source_checkout(target):
        raise UpdateError(
            f"当前正在 Git 源码目录中运行（{target}），建议执行 git pull，或追加 --force 强制覆盖。",
            code="git_checkout",
        )
    if not target.exists() or not target.is_file():
        raise UpdateError(f"未找到可更新的脚本文件：{target}", code="missing_target")
    if not os.access(target.parent, os.W_OK) or not os.access(target, os.W_OK):
        raise UpdateError(
            f"没有权限写入 {target}，请检查文件权限或使用 sudo 执行更新。",
            code="permission_denied",
        )

    if release is None:
        checked = check_cli_update(
            current_version=current_version,
            repo=repo,
            cache_path=cache_path,
            use_ttl=False,
            timeout=min(timeout, 15),
            http_get=http_get,
            trust_check=trust_check,
        )
        release = checked["release"]
        if release is None or (not force and not checked["update_available"]):
            return {
                "status": "up_to_date",
                "current_version": current_version,
                "latest_version": checked["latest_version"],
                "target": str(target),
                "release_url": checked["release_url"],
                "service_status": "skipped",
            }
    elif not force and compare_versions(release.version, current_version) <= 0:
        return {
            "status": "up_to_date",
            "current_version": current_version,
            "latest_version": release.version,
            "target": str(target),
            "release_url": release.html_url,
            "service_status": "skipped",
        }

    # Resolve expected SHA-256 first so missing/invalid checksums fail fast.
    if release.checksum_url is not None:
        status, _, sha_bytes = http_get(
            release.checksum_url,
            timeout=min(timeout, 15),
            max_bytes=UPDATE_CHECKSUM_LIMIT,
            trust_check=trust_check,
        )
        if status != 200:
            raise UpdateError(f"下载校验文件失败（HTTP {status}）。", code="http_status")
        try:
            expected_sha256 = parse_sha256_text(sha_bytes.decode("utf-8"), release.asset_name)
        except UnicodeDecodeError:
            raise UpdateError("无法读取 SHA-256 校验文件。", code="checksum_mismatch") from None
    elif release.inline_sha256 is not None:
        expected_sha256 = release.inline_sha256
    else:
        raise UpdateError("该版本缺少 SHA-256 校验信息，已取消自动更新。", code="missing_checksum")

    status, _, script_bytes = http_get(
        release.download_url,
        timeout=timeout,
        max_bytes=UPDATE_SCRIPT_LIMIT,
        trust_check=trust_check,
    )
    if status != 200:
        raise UpdateError(f"下载更新文件失败（HTTP {status}）。", code="http_status")

    validate_downloaded_script(script_bytes, expected_sha256, release.version)

    existing_mode = stat.S_IMODE(target.stat().st_mode)
    target_mode = (existing_mode | 0o700) if (existing_mode & 0o111) else 0o755
    scratch_path = None
    try:
        with tempfile.NamedTemporaryFile(
            dir=target.parent,
            prefix=".agy-usage.update.",
            mode="wb",
            delete=False,
        ) as scratch:
            scratch_path = Path(scratch.name)
            scratch.write(script_bytes)
            scratch.flush()
            os.fsync(scratch.fileno())
        os.chmod(scratch_path, target_mode)
        os.replace(scratch_path, target)
        scratch_path = None
    except OSError as exc:
        raise UpdateError(f"写入更新文件失败：{exc}", code="write_failed") from None
    finally:
        if scratch_path is not None:
            scratch_path.unlink(missing_ok=True)

    service_status = restart_fn() if restart_service else "skipped"
    return {
        "status": "updated",
        "previous_version": current_version,
        "version": release.version,
        "target": str(target),
        "release_url": release.html_url,
        "service_status": service_status,
    }


def _format_byte_size(size):
    if size <= 0:
        return ""
    if size < 1024:
        return f"{size} B"
    if size < 1024 * 1024:
        return f"{size / 1024:.1f} KB"
    return f"{size / (1024 * 1024):.1f} MB"


def run_update_command(args):
    try:
        if args.check:
            result = check_cli_update()
            public = {k: v for k, v in result.items() if k != "release"}
            if args.json:
                print(json.dumps(public, ensure_ascii=False))
            elif result["update_available"]:
                size_note = _format_byte_size(result.get("asset_size", 0))
                size_suffix = f" ({size_note})" if size_note else ""
                print(f'发现新版本  v{result["latest_version"]}（当前 v{result["current_version"]}）{size_suffix}')
                print("执行更新    agy-usage update")
                print(f'发布说明    {result["release_url"]}')
            else:
                print(f'当前已是最新版本 v{result["current_version"]}。')
            return 0

        result = install_cli_update(
            force=args.force,
            restart_service=not args.no_restart,
        )
        if args.json:
            print(json.dumps(result, ensure_ascii=False))
        elif result["status"] == "up_to_date":
            print(f'当前已是最新版本 v{result["current_version"]}。')
        else:
            print(f'已更新至    v{result["version"]}（原 v{result["previous_version"]}）')
            print(f'安装路径    {result["target"]}')
            service_status = result["service_status"]
            if service_status == "restarted":
                print("后台服务    已自动重启 agy-usage.service")
            elif service_status == "restart_failed":
                print("后台服务    自动重启失败，请手动执行：systemctl --user restart agy-usage.service", file=sys.stderr)
            print(f'发布说明    {result["release_url"]}')
        return 0
    except UpdateError as error:
        if args.json:
            print(json.dumps({
                "status": "error",
                "code": error.code,
                "message": error.message,
                "current_version": APP_VERSION,
                "release_url": f"https://github.com/{UPDATE_REPO}/releases/latest",
            }, ensure_ascii=False))
        else:
            print(f"agy-usage update: {error.message}", file=sys.stderr)
        return 1


def _cycle_lines(cycle, now, width=None, *, exact=False):
    """Share wording between the plain report and the two-row TUI family summaries."""
    remote = cycle["source"] == "remote"
    pool = _clean_optional_text(cycle.get("pool_name")) or "团队"
    title = printable(pool) if remote else "本机"
    total = format_tokens(_number(cycle.get("cycle_total_tokens")), not exact)
    lines = [f"本期周额度 · {title} · {total} Token"]
    generated = _cycle_time(cycle.get("generated_at"), now)
    if remote and generated:
        lines[0] += f" · 汇总于 {generated:%m-%d %H:%M}"
    buckets = cycle.get("buckets") or []
    if not buckets:
        lines.append(f"无周额度 · 自然周一 {_week_start(now):%m-%d %H:%M} 起")
    for b in buckets:
        family = b["family"]
        name = "全部模型" if family == "other" and len(buckets) == 1 else CYCLE_FAMILIES[family]
        state = b["cycle_state"]
        start = _cycle_time(b["cycle_start"], now)
        reset = _cycle_time(b["reset_time"], now)
        timing = f"{start:%m-%d %H:%M} 起"
        short_time = f"{start:%m-%d}"
        if reset:
            minutes = max(0, math.ceil((reset - now).total_seconds() / 60))
            hours, minutes = divmod(minutes, 60)
            days, hours = divmod(hours, 24)
            timing += f" · {days}天{hours:02}时{minutes:02}分后刷新"
            short_time = f"{days}天{hours}时" if days else f"{hours}时{minutes}分"
        used = b["used_fraction"]
        if used is None or state == "calendar_week":
            meter = "自然周"
        else:
            slots = 18 if width is None or width >= 88 else 10 if width >= 68 else 6
            filled = min(slots, max(1, round(slots * used))) if used else 0
            bar = "█" * filled + "─" * (slots - filled)
            meter = f"[{bar}] {used:.2%}" if width and width < 48 else f"[{bar}] 已用 {used:.2%}"
        if state == "reset_idle":
            detail = "已刷新 · 暂未消耗 · 剩 100%"
            previous = b["previous_cycle"]
            if previous and (not width or width >= 60):
                tokens = format_tokens(_number(previous.get("cycle_tokens")), not exact)
                detail += f" · 上期实耗 {tokens} · ${_number(previous.get('cycle_api_cost_usd')):.2f}"
        elif state == "exhausted":
            detail = f"已用完 · 实耗 {format_tokens(b['cycle_tokens'], not exact)} · ${b['cycle_api_cost_usd']:.2f}"
        elif state == "calendar_week":
            detail = "自然周一 00:00 起算"
        elif b["estimated_full_week_tokens"] is not None:
            estimate = format_tokens(b["estimated_full_week_tokens"], not exact)
            detail = f"活跃 · 满周估 ≈ {estimate} · ≈ ${b['estimated_full_week_api_cost_usd']:.2f}"
            if b["low_confidence"]:
                detail += " · 用量不足 5%，仅供参考"
        else:
            detail = "活跃 · 暂无满周估算"
        first = f"{name}{' ' * (11 - cells(name))}{meter}"
        if width and cells(first + "  " + timing) > width:
            first += " " + short_time
        else:
            first += "  " + timing
        lines.extend([first, "  " + detail])

    members = sorted(cycle.get("participants") or [], key=lambda m: -_number(m.get("cycle_tokens")))
    if members and width:
        prefix = "Top3 " if width < 48 else "成员 Top3  "
        room = (width - cells(prefix) - 4) // 3
        parts = []
        for member in members[:3]:
            name = printable(_clean_optional_text(member.get("user_name")) or "未分配")
            fraction = _number(member.get("share_of_used"))
            share = f"{fraction:.0%}" if width < 48 else f"{fraction:.1%}"
            parts.append(f"{ellipsize(name, max(2, room - len(share) - 1))} {share}")
        lines.append(prefix + "  ".join(parts))
    elif members:
        lines.append("本期成员 · 占池内已用")
        for member in members:
            name = printable(_clean_optional_text(member.get("user_name")) or "未分配")
            tokens = format_tokens(_number(member.get("cycle_tokens")), not exact)
            line = f'  {name}  {tokens} Token · {_number(member.get("share_of_used")):.2%}'
            for family, stats in member.get("by_family", {}).items():
                if stats["tokens"]:
                    line += f' · {CYCLE_FAMILIES[family]} 占整周 {stats["share_of_quota"]:.2%}'
            lines.append(line)
    return [ellipsize(line, width) for line in lines] if width else lines


def public_report(report):
    cleaned = {field: report[field] for field in REPORT_FIELDS if field in report}
    if "cycle" in report:
        cleaned["cycle"] = report["cycle"]
    for key in ("models", "sources", "tasks"):
        if key in cleaned:
            cleaned[key] = [{k: v for k, v in item.items() if k != "trend"} for item in cleaned[key]]
    return cleaned


def display_usage(report, usage_range, source, exact=False):
    compact = not exact
    overall = report["overall"]
    total = overall["total_tokens"]
    total_text = (
        f"{compact_tokens(total)} ({exact_tokens(total)})" if compact and total >= 1000
        else format_tokens(total, compact)
    )
    tool_calls = overall.get("tool_calls", 0)
    user_prompts = overall.get("user_prompts", 0)
    print(f"Antigravity 用量 · {usage_range} · {SOURCES.get(source, '全部来源')} · 上海时间")
    if usage_range == "cycle":
        print("\n".join(_cycle_lines(report["cycle"], datetime.now(ZoneInfo(REMOTE_SYNC_TIMEZONE)), exact=exact)))
        print("\n本机 · 本期")
    summary_line = f'总 Token  {total_text}  ·  模型调用  {overall["responses"]:,}'
    if tool_calls:
        summary_line += f"  ·  工具调用  {tool_calls:,}"
    if user_prompts:
        summary_line += f"  ·  用户提问  {user_prompts:,}"
    print(summary_line)
    print(f'输入  {format_tokens(overall["input_tokens"], compact)}'
          f'  ·  输出  {format_tokens(overall["output_tokens"], compact)}'
          f'  ·  缓存读取  {format_tokens(overall["cache_read_tokens"], compact)}')
    cache_share = overall["cache_share"]
    print(f'缓存占输入  {f"{cache_share:.1%}" if cache_share is not None else "—"}')
    for key, label in (("models", "按模型"), ("tasks", "按任务"), ("sources", "按来源")):
        items = report.get(key) or []
        if items:
            print(f"\n{label}")
            for item in items:
                name = item["name"] if item["name"] is not None else "未知模型"
                detail = f'{format_tokens(item["total_tokens"], compact)} Token  ·  {item["responses"]:,} 次'
                if item.get("tool_calls"):
                    detail += f'  ·  {item["tool_calls"]:,} 工具'
                if key == "tasks" and item.get("subagents"):
                    detail += f'  ·  {len(item["subagents"])} 子任务'
                print(f'  {printable(name) or "—"}  {detail}')
    if not report["file_count"] and not report["read_failures"]:
        print("未找到 Antigravity 用量日志。")
    elif not overall["responses"] and report["file_count"]:
        print("此时间范围暂无用量记录。")
    if report["read_failures"]:
        print(f'部分日志读取失败（{report["read_failures"]}），统计可能不完整。', file=sys.stderr)


# Dashboard palette as xterm-256 indexes. Backgrounds always stay on the terminal default.
ROLES = {
    "strong": 255, "text": 252, "label": 245, "dim": 242, "faint": 239,
    "grid": 236, "track": 237, "border": 238,
    "accent": 141, "accent2": 147, "accent_dim": 97, "highlight": 225,
    "input": 111, "output": 218, "cache": 98, "green": 114, "amber": 215,
}
BAR_GRADIENT = (60, 60, 61, 97, 98, 141, 141, 183)
FLASH_STEPS = (141, 147, 183, 189)
LIVE_STEPS = (65, 71, 114)
PULSE_STEPS = (141, 183, 189, 225)
DELTA_STEPS = ((3.5, 114), (4.0, 71), (4.5, 65), (5.0, 239))
SPINNER = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"
BLOCKS = " ▁▂▃▄▅▆▇█"
WEEKDAYS = "一二三四五六日"
BIG_DIGITS = {
    "0": ("┏━┓", "┃ ┃", "┗━┛"), "1": ("╺┓ ", " ┃ ", "╺┻╸"), "2": ("╺━┓", "┏━┛", "┗━╸"),
    "3": ("╺━┓", "╺━┫", "╺━┛"), "4": ("╻ ╻", "┗━┫", "  ╹"), "5": ("┏━╸", "┗━┓", "╺━┛"),
    "6": ("┏━╸", "┣━┓", "┗━┛"), "7": ("╺━┓", "  ┃", "  ╹"), "8": ("┏━┓", "┣━┫", "┗━┛"),
    "9": ("┏━┓", "┗━┫", "╺━┛"), ",": (" ", " ", "╻"), ".": (" ", " ", "▪"),
    "K": ("┃╱ ", "┣╸ ", "┃╲ "), "M": ("┏┳┓", "┃┃┃", "┃ ┃"),
    "B": ("┏━┓ ", "┣━┻┓", "┗━━┛"), "T": ("┏┳┓", " ┃ ", " ┃ "),
}
ASCII_FALLBACK = str.maketrans({
    **dict.fromkeys("─━┄╸╺", "-"), **dict.fromkeys("│┃┊▌", "|"), **dict.fromkeys("╭╮╰╯", "+"),
    **dict.fromkeys(BLOCKS[1:], "#"), **dict.fromkeys(SPINNER, "*"),
    "·": ".", "●": "*", "○": "o", "◆": "*", "▲": "+", "⬆": "^", "…": ".", "›": ">",
    "▪": ".", "╱": "/", "╲": "\\", "↳": ">", "⚙": "*",
})
HELP_LINES = (
    ("1-6", "本期 / 今天 / 24h / 7天 / 30天 / 全部"),
    ("S", "全部来源 / App / CLI"),
    ("U", "切换 K/M/B/T 与精确个位"),
    ("Tab", "切换走势/调用过程 与 排行焦点"),
    ("← →", "走势：逐时段查看"),
    ("", "排行：模型 / 任务 / 来源"),
    ("↑ ↓", "排行选择 / 滚动调用过程"),
    ("Enter", "只看模型来源 / 展开任务过程"),
    ("R", "立即刷新用量和账号"),
    ("V", "检查 / 安装新版本"),
    ("Esc", "关闭帮助 / 返回全部"),
    ("Q", "退出"),
)


def clip_cells(text, width):
    used = 0
    for index, character in enumerate(text):
        if combining(character) or unicode_category(character) == "Cf":
            size = 0
        elif east_asian_width(character) in ("W", "F"):
            size = 2
        else:
            size = 1
        if used + size > width:
            return text[:index], used
        used += size
    return text, used


def cells(text):
    return clip_cells(text, len(text) * 2)[1]


def ellipsize(text, width):
    visible, _ = clip_cells(text, width)
    if visible == text:
        return text
    return clip_cells(text, max(0, width - 1))[0] + "…"


def percent(part, whole):
    return f"{part / whole:.1%}" if whole else "—"


def nice_ceiling(value):
    if value <= 0:
        return 0
    exponent = 10 ** (len(str(int(value))) - 1)
    for step in (1, 1.2, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10):
        if step * exponent >= value:
            return step * exponent
    return 10 * exponent


def stepped(now, steps, period):
    # Slow cosine "breathing" quantised to a few palette steps keeps redraws cheap over SSH.
    phase = (now % period) / period
    level = (1 - math.cos(2 * math.pi * phase)) / 2
    return steps[min(len(steps) - 1, int(level * len(steps)))]


def basic_color(index):
    if index in (65, 71, 114, 157):
        return curses.COLOR_GREEN
    if index == 215:
        return curses.COLOR_YELLOW
    if index == 111:
        return curses.COLOR_BLUE
    if index == 218:
        return curses.COLOR_RED
    if index in (60, 61, 97, 98, 141, 147, 183, 189, 225):
        return curses.COLOR_MAGENTA
    return curses.COLOR_WHITE


class Tween:
    __slots__ = ("origin", "target", "start", "duration")

    def __init__(self, origin, target, start, duration):
        self.origin, self.target, self.start, self.duration = origin, target, start, duration

    def value(self, now):
        if now <= self.start:
            return self.origin
        progress = min(1.0, (now - self.start) / self.duration)
        return self.origin + (self.target - self.origin) * (1 - (1 - progress) ** 3)

    def active(self, now):
        return now < self.start + self.duration


class TerminalScreen:
    def __init__(self, window):
        self.window = window
        self.pairs = {}
        self.colored = curses.has_colors() and "NO_COLOR" not in os.environ
        self.rich = False
        self.dimmed = False
        self.ascii = "UTF-8" not in locale.nl_langinfo(locale.CODESET).upper().replace("UTF8", "UTF-8")
        self.background = curses.COLOR_BLACK
        if self.colored:
            curses.start_color()
            try:
                curses.use_default_colors()
                self.background = -1
            except curses.error:
                pass
            self.rich = curses.COLORS >= 256
        try:
            curses.curs_set(0)
        except curses.error:
            pass

    def style(self, color, bold=False, background=None, reverse=False):
        index = ROLES.get(color, color)
        bg_index = ROLES.get(background, background) if background is not None else None
        style = 0
        if self.colored:
            foreground = index if self.rich else basic_color(index)
            resolved_bg = (
                self.background
                if bg_index is None
                else (bg_index if self.rich else basic_color(bg_index))
            )
            key = (foreground, resolved_bg)
            pair = self.pairs.get(key)
            if pair is None:
                number = len(self.pairs) + 1
                pair = 0
                if number < curses.COLOR_PAIRS:
                    curses.init_pair(number, foreground, resolved_bg)
                    pair = curses.color_pair(number)
                self.pairs[key] = pair
            style |= pair
        if reverse or (background is not None and not self.colored):
            style |= curses.A_REVERSE
        elif not self.rich and 232 <= index < 245:
            style |= curses.A_DIM
        if self.dimmed and background is None and not reverse:
            style |= curses.A_DIM
        return style | (curses.A_BOLD if bold else 0)

    def put(self, row, col, text, color="text", bold=False, width=None, background=None, reverse=False):
        height, columns = self.window.getmaxyx()
        if not (0 <= row < height and 0 <= col < columns - 1):
            return 0
        if self.ascii:
            text = text.translate(ASCII_FALLBACK)
        available = columns - col - 1
        segment, used = clip_cells(text, min(available, width) if width is not None else available)
        if segment:
            try:
                self.window.addstr(row, col, segment, self.style(color, bold, background=background, reverse=reverse))
            except (curses.error, UnicodeError):
                # A resize can invalidate coordinates between getmaxyx() and addstr().
                pass
        return used

    def right(self, row, edge, text, color="text", bold=False, background=None, reverse=False):
        return self.put(row, edge - cells(text), text, color, bold, background=background, reverse=reverse)

    def parts(self, row, col, parts, width=None, background=None, reverse=False):
        limit = col + width if width is not None else None
        for part in parts:
            text = part[0]
            color = part[1] if len(part) > 1 else "text"
            bold = part[2] if len(part) > 2 else False
            part_bg = part[3] if len(part) > 3 else background
            part_rev = part[4] if len(part) > 4 else reverse
            if limit is not None and col >= limit:
                break
            col += self.put(
                row,
                col,
                text,
                color,
                bold,
                None if limit is None else limit - col,
                background=part_bg,
                reverse=part_rev,
            )
        return col

    def right_parts(self, row, edge, parts, background=None, reverse=False):
        return self.parts(
            row,
            edge - sum(cells(part[0]) for part in parts),
            parts,
            background=background,
            reverse=reverse,
        )

    def fill_row(self, row, col, width, color="text", background=None, reverse=False):
        if width > 0:
            self.put(row, col, " " * width, color=color, width=width, background=background, reverse=reverse)

    def hline(self, row, col, width, character, color):
        self.put(row, col, character * max(0, width), color)

    def box(self, row, col, height, width, color):
        self.put(row, col, "╭" + "─" * (width - 2) + "╮", color)
        for offset in range(1, height - 1):
            self.put(row + offset, col, "│", color)
            self.put(row + offset, col + width - 1, "│", color)
        self.put(row + height - 1, col, "╰" + "─" * (width - 2) + "╯", color)


class Dashboard:
    def __init__(self, window, root, timezone, usage_range, source):
        self.screen = TerminalScreen(window)
        self.root = root
        self.timezone = timezone
        self.range = usage_range
        self.source = source
        self.scanner = Scanner(root)
        self.snapshot = None
        self.work = SimpleQueue()
        self.pending_usage = False
        self.force_refresh = False
        self.next_refresh = 0
        self.refresh_error = False
        self.spinning = False
        self.accounts = None
        self.pending_accounts = False
        self.next_accounts = 0
        self.update_state = "idle"
        self.update_release = None
        self.update_notice = ""
        self.update_notice_until = -1e9
        self.update_banner_dismissed = False
        self.pending_update = False
        self.auto_update_started = False
        self.relaunch_target = None
        if os.environ.get("AGY_NO_UPDATE_CHECK") != "1":
            cached_release = _load_cached_available_update()
            if cached_release is not None:
                self.update_release = cached_release
                self.update_state = "available"
        self.help_open = False
        self.compact_units = True
        self.breakdown = "models"
        self.focus = "chart"
        self.chart_visible = True
        self.cursor = {}
        self.selection = 0
        self.offset = 0
        self.visible_rows = 1
        self.trace_offset = 0
        self.trace_visible = 1
        self.drill = None
        self.total = None
        self.bars = []
        self.scale = None
        self.composition = None
        self.underline = None
        self.drawer = Tween(0, 0, 0, 0.001)
        self.meter_at = 0
        self.flash = {}
        self.hero_text = ""
        self.delta = 0
        self.delta_at = -1e9
        self.live_at = -1e9
        self._data_revision = 0
        self._dirty = True
        self._was_animating = False
        self._last_visual_state = None
        if hasattr(curses, "set_escdelay"):
            curses.set_escdelay(25)

    # ---- data -------------------------------------------------------------------------------

    def fmt(self, value):
        return format_tokens(value, self.compact_units)

    def report(self):
        return select_report(self.snapshot, self.source, self.range)

    def drill_key(self, kind, item):
        return item["id"] if kind == "tasks" else item["name"]

    def drilled_task(self, report):
        if report is None or self.drill is None or self.drill[0] != "tasks":
            return None
        return next((item for item in report.get("tasks", ()) if item["id"] == self.drill[1]), None)

    def view(self):
        report = self.report()
        if report is None:
            return None
        overall, trend = report["overall"], report["trend"]
        values = trend["values"]
        responses = trend.get("responses") or [0] * len(values)
        task = None
        if self.drill is not None:
            kind, target = self.drill
            items = report.get(kind, ())
            group = next((item for item in items if self.drill_key(kind, item) == target), None)
            overall = group if group is not None else Subtotal().fields()
            group_trend = (group or {}).get("trend") or {}
            values = group_trend.get("values") or [0] * len(values)
            responses = group_trend.get("responses") or [0] * len(values)
            if kind == "tasks":
                task = group
        return {
            "report": report, "overall": overall, "values": values, "responses": responses,
            "start": datetime.fromisoformat(trend["start"]), "task": task,
        }

    def request_usage(self, force=False):
        self.spinning |= force
        if self.pending_usage:
            self.force_refresh |= force
            return
        self.pending_usage = True
        self.next_refresh = monotonic() + INTERVAL

        def read():
            try:
                now = datetime.now(self.timezone)
                cycle = cycle_for_report(self.root, now, accounts=self.accounts or ())
                snapshot = None if force else load_snapshot(self.root, now)
                if _matches_cycle(snapshot, cycle, now) and all(
                    (select_report(snapshot, source, usage_range) or {}).get("trend")
                    and "tasks" in (select_report(snapshot, source, usage_range) or {})
                    for source in ("all", *SOURCES)
                    for usage_range in RANGES
                ):
                    self.work.put(("usage", (snapshot, True)))
                else:
                    self.work.put(("usage", (self.scanner.scan(now, cycle=cycle), False)))
            except Exception:
                self.work.put(("usage", None))

        Thread(target=read, daemon=True).start()

    def request_accounts(self):
        self.next_accounts = monotonic() + ACCOUNT_INTERVAL
        if not self.pending_accounts:
            self.pending_accounts = True

            def read():
                try:
                    self.work.put(("account", current_accounts(self.root)))
                except Exception:
                    self.work.put(("account", None))

            Thread(target=read, daemon=True).start()

    def request_update_check(self, manual=False):
        if self.pending_update:
            return
        self.pending_update = True
        if manual:
            self.update_state = "checking"
            self.update_notice = ""
            self.update_banner_dismissed = False

        def check():
            try:
                result = check_cli_update(use_ttl=not manual, timeout=6)
                self.work.put(("update_check", (manual, result, None)))
            except UpdateError as exc:
                self.work.put(("update_check", (manual, None, exc.message)))
            except Exception as exc:
                self.work.put(("update_check", (manual, None, str(exc))))

        Thread(target=check, daemon=True).start()

    def request_update_install(self):
        if self.pending_update or self.update_release is None:
            return
        self.pending_update = True
        self.update_state = "updating"
        self.update_notice = ""
        self.update_banner_dismissed = False
        release = self.update_release

        def install():
            try:
                result = install_cli_update(release=release)
                self.work.put(("update_install", (result, None)))
            except UpdateError as exc:
                self.work.put(("update_install", (None, exc.message)))
            except Exception as exc:
                self.work.put(("update_install", (None, str(exc))))

        Thread(target=install, daemon=True).start()

    def update(self, now):
        while True:
            try:
                kind, result = self.work.get_nowait()
            except Empty:
                break
            self._data_revision += 1
            if kind == "account":
                self.pending_accounts = False
                if result is not None:
                    if result != self.accounts and (result or self.accounts):
                        self.next_refresh = 0
                    self.accounts = result
                elif self.accounts is None:
                    self.accounts = []
                continue
            if kind == "update_check":
                self.pending_update = False
                manual, payload, err = result
                if err is not None:
                    if manual:
                        self.update_state = "error"
                        self.update_notice = err
                        self.update_notice_until = now + 8.0
                    elif self.update_state == "checking":
                        self.update_state = "idle"
                elif payload and payload.get("update_available") and payload.get("release") is not None:
                    incoming = payload["release"]
                    if self.update_release is None or self.update_release.version != incoming.version:
                        self.update_banner_dismissed = False
                    self.update_release = incoming
                    self.update_state = "available"
                    self.update_notice = ""
                else:
                    self.update_release = None
                    self.update_banner_dismissed = False
                    if manual:
                        self.update_state = "up_to_date"
                        self.update_notice_until = now + 5.0
                    else:
                        self.update_state = "idle"
                continue
            if kind == "update_install":
                self.pending_update = False
                payload, err = result
                if err is not None:
                    self.update_state = "error"
                    self.update_notice = err
                    self.update_notice_until = float("inf")
                    self.update_banner_dismissed = False
                elif payload and payload.get("status") == "updated":
                    self.update_state = "updated"
                    self.relaunch_target = payload.get("target")
                else:
                    self.update_state = "up_to_date"
                    self.update_notice_until = now + 5.0
                continue
            self.pending_usage = False
            self.spinning = self.force_refresh
            self.refresh_error = result is None
            if result is None:
                continue
            snapshot, via_service = result
            if self.snapshot is not None and via_service:
                try:
                    if datetime.fromisoformat(snapshot["generated_at"]) < datetime.fromisoformat(self.snapshot["generated_at"]):
                        continue
                except (ValueError, KeyError, TypeError):
                    pass
            before = self.view()
            self.snapshot = snapshot
            after = self.view()
            if after is None:
                continue
            if before is None:
                self.retarget(now, "intro")
            elif before["overall"] != after["overall"] or before["values"] != after["values"]:
                gained = after["overall"]["total_tokens"] - before["overall"]["total_tokens"]
                if gained > 0:
                    self.delta, self.delta_at, self.live_at = gained, now, now
                self.retarget(now, "live")
        if self.force_refresh and not self.pending_usage:
            self.force_refresh = False
            self.request_usage(force=True)
        elif now >= self.next_refresh and not self.pending_usage:
            self.request_usage()
        if now >= self.next_accounts:
            self.request_accounts()
        if not self.auto_update_started:
            self.auto_update_started = True
            if os.environ.get("AGY_NO_UPDATE_CHECK") != "1":
                self.request_update_check(manual=False)

    # ---- animation --------------------------------------------------------------------------

    def retarget(self, now, mode):
        view = self.view()
        if view is None:
            return
        intro = mode == "intro"
        overall, values = view["overall"], view["values"]
        origin = 0 if intro or self.total is None else self.total.value(now)
        self.total = Tween(origin, overall["total_tokens"], now, 1.1 if intro else 0.9 if mode == "live" else 0.52)
        current = [bar.value(now) for bar in self.bars]
        same = len(current) == len(values) and not intro
        self.bars = [
            Tween(current[index] if same else 0, value, now + (0 if same else index * (0.022 if intro else 0.012)),
                  0.42 if same else 0.38)
            for index, value in enumerate(values)
        ]
        scale = nice_ceiling(max(values, default=0))
        self.scale = Tween(scale if intro or self.scale is None else self.scale.value(now), scale, now, 0.42)
        total = overall["total_tokens"]
        fractions = [overall[key] / total if total else 0 for key in TOKEN_FIELDS]
        previous = [0, 0, 0] if intro or self.composition is None else [part.value(now) for part in self.composition]
        self.composition = [Tween(start, end, now + (0.2 if intro else 0), 0.7 if intro else 0.42)
                            for start, end in zip(previous, fractions)]
        if mode != "live":
            self.meter_at = now + (0.3 if intro else 0)

    def animating(self, now):
        tweens = [self.total, self.scale, self.drawer, *(self.underline or ()), *(self.composition or ()),
                  *self.bars[-1:]]
        return (any(tween is not None and tween.active(now) for tween in tweens)
                or now - self.meter_at < 0.9
                or now - max(self.flash.values(), default=-1e9) < 0.5
                or self.spinning or self.snapshot is None
                or (self.accounts is None and self.pending_accounts)
                or self.update_state in ("checking", "updating"))

    def showing_trace(self):
        return self.drill is not None and self.drill[0] == "tasks"

    def effective_focus(self):
        if self.showing_trace() and not self.chart_visible:
            return "chart"
        return self.focus if self.chart_visible else "rank"

    def change_view(self, now):
        self.offset = 0
        self.selection = 0
        self.trace_offset = 0
        self.delta = 0
        self.retarget(now, "switch")

    # ---- input ------------------------------------------------------------------------------

    def ranking(self, report):
        return report.get(self.breakdown, []) if report is not None else []

    def trace_entries(self, task):
        if task is None:
            return []
        entries = []
        if task.get("parent_title"):
            entries.append(("note", f'所属主任务：{printable(task["parent_title"])}'))
        for subagent in task.get("subagents", ()):
            entries.append(("subagent", subagent))
            for step in subagent.get("steps", ()):
                entries.append(("sub_step", step))
            if subagent.get("step_count", 0) > len(subagent.get("steps", ())):
                entries.append(("note", f'仅展示最近 {len(subagent["steps"])} / {subagent["step_count"]} 次子任务调用'))
        if task.get("steps"):
            if task.get("subagents"):
                entries.append(("section", f'主会话调用（{task.get("step_count", len(task["steps"]))} 次）'))
            for step in task["steps"]:
                entries.append(("step", step))
            if task.get("step_count", 0) > len(task["steps"]):
                entries.append(("note", f'仅展示最近 {len(task["steps"])} / {task["step_count"]} 次调用'))
        return entries

    def handle_key(self, key, now):
        if key in (ord("q"), ord("Q"), 3):
            return False
        if key == 27:
            if self.help_open:
                self.toggle_help(now)
            elif self.drill is not None:
                was_task = self.drill[0] == "tasks"
                self.drill = None
                self.trace_offset = 0
                if was_task:
                    self.focus = "rank"
                self.change_view(now)
            elif self.update_state == "error":
                self.update_notice = ""
                self.update_notice_until = -1e9
                self.update_state = "available" if self.update_release is not None else "idle"
            elif self.update_state == "available" and not self.update_banner_dismissed:
                self.update_banner_dismissed = True
            elif self.update_state == "up_to_date":
                self.update_state = "idle"
                self.update_notice_until = -1e9
        elif key == ord("?"):
            self.toggle_help(now)
        elif key in (ord("r"), ord("R")):
            self.request_usage(force=True)
            self.request_accounts()
        elif self.help_open:
            pass
        elif key in (ord("v"), ord("V")):
            if self.update_release is not None and self.update_state in ("available", "error"):
                self.request_update_install()
            elif not self.pending_update:
                self.request_update_check(manual=True)
        elif key in (ord("u"), ord("U")):
            self.compact_units = not self.compact_units
            self.hero_text = ""
            self.flash.clear()
        elif ord("1") <= key <= ord("0") + len(RANGES):
            selected = tuple(RANGES)[key - ord("1")]
            if selected != self.range:
                self.range = selected
                self.drill = None
                self.change_view(now)
        elif key in (ord("s"), ord("S")):
            choices = ("all", *SOURCES)
            self.source = choices[(choices.index(self.source) + 1) % len(choices)]
            self.drill = None
            self.change_view(now)
        elif key in (9, curses.KEY_BTAB):
            if self.chart_visible:
                self.focus = "rank" if self.focus == "chart" else "chart"
        elif key in (curses.KEY_LEFT, curses.KEY_RIGHT, ord("h"), ord("l")):
            delta = -1 if key in (curses.KEY_LEFT, ord("h")) else 1
            if self.effective_focus() == "chart":
                if not self.showing_trace():
                    view = self.view()
                    if view is not None:
                        self.cursor[self.range] = max(0, min(len(view["values"]) - 1, self.cursor_index(view) + delta))
            else:
                index = (BREAKDOWNS.index(self.breakdown) + delta) % len(BREAKDOWNS)
                self.breakdown = BREAKDOWNS[index]
                self.selection = self.offset = 0
                self.meter_at = now
        elif key in (curses.KEY_UP, curses.KEY_DOWN, ord("k"), ord("j")):
            delta = -1 if key in (curses.KEY_UP, ord("k")) else 1
            if self.effective_focus() == "chart" and self.showing_trace():
                entries = self.trace_entries(self.drilled_task(self.report()))
                maximum = max(0, len(entries) - self.trace_visible)
                self.trace_offset = max(0, min(maximum, self.trace_offset + delta))
            else:
                if self.effective_focus() == "rank":
                    rows = self.ranking(self.report())
                    if rows:
                        self.selection = max(0, min(len(rows) - 1, self.selection + delta))
                self.focus = "rank"
        elif key in (10, 13, curses.KEY_ENTER) and self.effective_focus() == "rank":
            rows = self.ranking(self.report())
            if rows:
                selected_row = rows[min(self.selection, len(rows) - 1)]
                target = (self.breakdown, self.drill_key(self.breakdown, selected_row))
                if self.drill == target:
                    self.drill = None
                    self.trace_offset = 0
                else:
                    self.drill = target
                    self.trace_offset = 0
                    if self.breakdown == "tasks":
                        self.focus = "chart"
                self.retarget(now, "switch")
        return True

    def toggle_help(self, now):
        self.help_open = not self.help_open
        self.drawer = Tween(self.drawer.value(now), 1 if self.help_open else 0, now, 0.18)

    def snapshot_now(self):
        if self.snapshot is not None:
            try:
                return datetime.fromisoformat(self.snapshot["generated_at"]).astimezone(self.timezone)
            except (ValueError, KeyError, TypeError):
                pass
        return datetime.now(self.timezone)

    def cursor_index(self, view):
        count = len(view["values"])
        if count <= 0:
            return 0
        index = self.cursor.get(self.range)
        if index is None:
            snap_now = self.snapshot_now()
            index = snap_now.hour if (self.range == "today" and snap_now.date() == view["start"].date()) else count - 1
        return max(0, min(count - 1, index))

    # ---- regions ----------------------------------------------------------------------------

    def header(self, row, left, width, now):
        screen = self.screen
        screen.put(row, left, "◆", "accent")
        screen.put(row, left + 2, "Antigravity 用量", "strong", bold=True)
        report = self.report()
        spinner = SPINNER[int(now / 0.08) % len(SPINNER)]
        if self.refresh_error:
            parts = [("刷新失败 · 按 R 重试", "amber")]
        elif self.snapshot is None:
            parts = [(spinner, "accent"), (" 正在读取", "label")]
        elif self.spinning:
            parts = [(spinner, "accent"), (" 刷新中", "label")]
        else:
            dot = 157 if now - self.live_at < 0.6 else stepped(now, LIVE_STEPS, 2.4)
            parts = [("●", dot), (" 实时", "label")]
            if report is not None and report["read_failures"]:
                parts.append((f'  ·  部分日志读取失败 {report["read_failures"]}', "amber"))
            guard_badge = _tui_guard_badge()
            if guard_badge is not None:
                parts.append(guard_badge)
            timestamp = datetime.fromisoformat(self.snapshot["generated_at"]).strftime("%H:%M:%S")
            parts.append((f"  ·  上海 {timestamp}" if width >= 70 else f"  {timestamp}", "dim"))
        # Drop the least important status details first so the title never gets overwritten.
        room = width - cells("◆ Antigravity 用量") - 2
        while len(parts) > 2 and sum(cells(part[0]) for part in parts) > room:
            parts.pop()
        screen.right_parts(row, left + width, parts)

    def _should_show_update_banner(self, now):
        if self.update_state == "available" and self.update_release is not None:
            return not self.update_banner_dismissed
        if self.update_state in ("checking", "updating"):
            return True
        if self.update_state in ("up_to_date", "error") and now < self.update_notice_until:
            return True
        return False

    def update_banner(self, row, left, width, now):
        screen = self.screen
        banner_bg = 236
        spinner = SPINNER[int(now / 0.08) % len(SPINNER)]
        screen.fill_row(row, left, width, color="text", background=banner_bg)
        pill_fg = 16 if screen.rich else "strong"

        if self.update_state == "available" and self.update_release is not None:
            release = self.update_release
            size_note = _format_byte_size(release.asset_size)
            if width >= 74:
                detail = f"（当前 v{APP_VERSION}" + (f" · {size_note}" if size_note else "") + "）"
                left_parts = [
                    (" ⬆ ", "green", True),
                    ("发现新版本 ", "strong", True),
                    (f"v{release.version}", "accent2", True),
                    (detail, "dim"),
                ]
                right_parts = [
                    (" 按 V 立即更新 ", pill_fg, True, "green", not screen.rich),
                    ("  Esc 稍后 ", "dim"),
                ]
            elif width >= 50:
                left_parts = [
                    (" ⬆ ", "green", True),
                    ("新版本 ", "strong", True),
                    (f"v{release.version}", "accent2", True),
                    (f"（当前 v{APP_VERSION}）", "dim"),
                ]
                right_parts = [
                    (" 按 V 更新 ", pill_fg, True, "green", not screen.rich),
                    (" ", "dim"),
                ]
            else:
                left_parts = [
                    (" ⬆ ", "green", True),
                    (f"新版本 v{release.version}" if width >= 36 else f"v{release.version}", "strong", True),
                ]
                right_parts = [(" [V 更新] ", pill_fg, True, "green", not screen.rich)]
            right_width = sum(cells(part[0]) for part in right_parts)
            screen.parts(row, left, left_parts, max(1, width - right_width - 1), background=banner_bg)
            screen.right_parts(row, left + width, right_parts, background=banner_bg)
            return

        if self.update_state == "updating" and self.update_release is not None:
            parts = [
                (f" {spinner} ", "accent", True),
                (f"正在更新至 v{self.update_release.version}…", "strong", True),
            ]
            if width >= 66:
                parts.append(("  校验 SHA-256 并自动重启", "dim"))
            screen.parts(row, left, parts, width, background=banner_bg)
            return

        if self.update_state == "checking":
            screen.parts(
                row,
                left,
                [(f" {spinner} ", "accent", True), ("正在检查最新版本…", "text")],
                width,
                background=banner_bg,
            )
            return

        if self.update_state == "up_to_date":
            screen.parts(
                row,
                left,
                [(" ● ", "green", True), (f"当前已是最新版本 v{APP_VERSION}", "text")],
                width,
                background=banner_bg,
            )
            return

        if self.update_state == "error":
            right_parts = (
                [(" V 重试 ", pill_fg, True, "amber", not screen.rich), (" Esc ", "dim")]
                if self.update_release is not None and width >= 54
                else [(" V 重试 ", pill_fg, True, "amber", not screen.rich)]
                if self.update_release is not None
                else [(" Esc 关闭 ", "dim")]
            )
            right_width = sum(cells(part[0]) for part in right_parts)
            msg_room = max(8, width - right_width - 12)
            screen.parts(
                row,
                left,
                [(" ▲ ", "amber", True), ("更新失败：", "amber", True), (ellipsize(self.update_notice or "未知错误", msg_room), "text")],
                max(1, width - right_width - 1),
                background=banner_bg,
            )
            screen.right_parts(row, left + width, right_parts, background=banner_bg)

    def _update_badge(self, now):
        spinner = SPINNER[int(now / 0.08) % len(SPINNER)]
        if self.update_state == "available" and self.update_release is not None:
            return [("⬆ ", "green"), (f"v{self.update_release.version}", "accent2", True), (" · 按 V 更新", "dim")]
        if self.update_state == "checking":
            return [(spinner, "accent"), (" 检查更新中", "dim")]
        if self.update_state == "updating" and self.update_release is not None:
            return [(spinner, "accent"), (f" 正在更新 v{self.update_release.version}…", "label")]
        if self.update_state == "up_to_date" and now < self.update_notice_until:
            return [("● ", "green"), (f"已是最新 v{APP_VERSION}", "dim")]
        if self.update_state == "error" and now < self.update_notice_until:
            return [("▲ ", "amber"), (ellipsize(self.update_notice or "更新失败", 34), "amber")]
        return ()

    def account_line(self, row, left, width, now):
        def build(show_email):
            parts = [("账号  ", "label")]
            if self.accounts is None:
                parts += [(SPINNER[int(now / 0.08) % len(SPINNER)], "accent"), (" 正在读取账号", "dim")]
            elif not self.accounts:
                parts += [("○ ", "faint"), ("当前账号不可用", "dim")]
            else:
                for index, account in enumerate(self.accounts):
                    if index:
                        parts.append(("   ", "dim"))
                    parts += [("● ", "green"), (printable(account["name"]), "text", True)]
                    if show_email:
                        parts.append((f'  {printable(account["email"])}', "dim"))
            return parts

        badge = () if self._should_show_update_banner(now) else self._update_badge(now)
        badge_width = sum(cells(part[0]) for part in badge) if badge else 0
        parts = build(show_email=True)
        account_width = sum(cells(part[0]) for part in parts)
        if account_width > width or (badge_width and account_width + 2 + badge_width > width):
            # Narrow terminals keep the names; emails go first.
            parts = build(show_email=False)
            account_width = sum(cells(part[0]) for part in parts)
        if badge_width and account_width + 2 + badge_width <= width:
            self.screen.parts(row, left, parts, width - badge_width - 2)
            self.screen.right_parts(row, left + width, badge)
        else:
            self.screen.parts(row, left, parts, width)

    def tabs(self, row, left, width, now):
        screen = self.screen
        gap = 3 if width >= 76 else 2 if width >= 54 else 1
        source_gap = 2 if width >= 48 else 1
        col, active = left, (0, 0)
        for index, (name, label) in enumerate(RANGE_LABELS.items(), 1):
            if width >= 72:
                label = f"{index} {label}"
            elif width < 46:
                label = ("本期", "今", "近 24h", "7d", "30d", "全")[index - 1]
            chosen = name == self.range
            used = screen.put(row, col, label, "strong" if chosen else "label", bold=chosen)
            if chosen:
                active = (col - left, used)
            col += used + gap
        screen.hline(row + 1, left, width, "─", "track")
        if self.underline is None or self.underline[0].target != active[0]:
            x, w = (self.underline[0].value(now), self.underline[1].value(now)) if self.underline else active
            self.underline = (Tween(x, active[0], now, 0.2), Tween(w, active[1], now, 0.2))
        x, w = round(self.underline[0].value(now)), round(self.underline[1].value(now))
        start_x = max(left, left + x - 1)
        end_x = min(left + width, left + x + w + 1)
        screen.hline(row + 1, start_x, end_x - start_x, "━", "accent")

        choices = (("all", "全" if width < 46 else "全部"), *SOURCES.items())
        label = "来源  " if width >= 60 else ""
        needed = cells(label) + sum(cells(text) for _, text in choices) + source_gap * (len(choices) - 1)
        col = left + width - needed
        col += screen.put(row, col, label, "faint")
        for key, text in choices:
            chosen = key == self.source
            used = screen.put(row, col, text, "strong" if chosen else "label", bold=chosen)
            if chosen:
                screen.hline(row + 1, col, used, "━", "accent_dim")
            col += used + source_gap

    def hero(self, row, left, width, view, now, big):
        screen = self.screen
        overall, values, task = view["overall"], view["values"], view["task"]
        col = screen.parts(row, left, [
            ("本机 · 本期 Token" if self.range == "cycle" else "总 Token", "label"),
            ("  [K/M]" if self.compact_units else "  [精确]", "faint"),
        ])
        if self.drill is not None:
            if task is not None:
                name = task["name"]
            else:
                name = self.drill[1] if self.drill[1] is not None else "未知模型"
            col = screen.parts(row, col, [
                ("  ›  ", "faint"),
                (ellipsize(printable(name), max(4, width // 3)), "accent2", True),
                ("  Esc 返回", "faint"),
            ])
        age = now - self.delta_at
        if self.delta > 0 and age < DELTA_STEPS[-1][0]:
            color = next(color for limit, color in DELTA_STEPS if age < limit)
            screen.put(row, col + 2, f"▲ {self.fmt(self.delta)}", color)

        text = self.fmt(max(0, round(self.total.value(now))))
        for index in range(max(len(text), len(self.hero_text))):
            new_char = text[-1 - index] if index < len(text) else ""
            old_char = self.hero_text[-1 - index] if index < len(self.hero_text) else ""
            if new_char != old_char:
                self.flash[index] = now
        self.hero_text = text

        def glyph_color(character, index):
            if character in "KMBT":
                return "accent2"
            age = now - self.flash.get(index, -1e9)
            return FLASH_STEPS[int(age / 0.12)] if age < 0.12 * len(FLASH_STEPS) else "strong"

        tool_calls = overall.get("tool_calls", 0)
        calls_value = f'{overall["responses"]:,} · 工具 {tool_calls:,}' if tool_calls else f'{overall["responses"]:,}'
        cache_value = f'{overall["cache_share"]:.1%}' if overall["cache_share"] is not None else "—"

        if task is not None:
            sub_count = len(task.get("subagents", ()))
            prompts = overall.get("user_prompts", 0)
            if sub_count:
                third_label = "提问 / 子任务"
                third_value = f"{prompts:,} · {sub_count} 子任务"
            else:
                third_label = "用户提问"
                is_subtask = bool(task.get("agent_name") or task.get("parent_title"))
                third_value = f"{prompts:,} 次" if prompts else ("子任务" if is_subtask else "0 次")
        else:
            peak = max(range(len(values)), key=values.__getitem__) if any(values) else None
            if peak is None:
                peak_text = "—"
            elif self.range == "today":
                peak_text = f"{peak}时 · {compact_tokens(values[peak])}"
            elif self.range == "24h":
                peak_dt = view["start"] + timedelta(hours=peak)
                peak_text = f'{peak_dt.strftime("%m-%d %H")}时 · {compact_tokens(values[peak])}'
            else:
                peak_text = f'{(view["start"] + timedelta(days=peak)).strftime("%m-%d")} · {compact_tokens(values[peak])}'
            third_label = "峰值时段" if self.range in ("today", "24h") else "峰值日"
            third_value = peak_text

        stats = (
            ("模型调用", calls_value),
            ("缓存命中", cache_value),
            (third_label, third_value),
        )
        if big:
            col = left
            for position, character in enumerate(text):
                glyph = BIG_DIGITS.get(character, ("   ", "   ", "   "))
                color = glyph_color(character, len(text) - 1 - position)
                for line in range(3):
                    screen.put(row + 1 + line, col, glyph[line], color)
                col += len(glyph[0]) + 1
            stat_width = 28 if width >= 78 else 24
            label_col = left + width - stat_width
            for line, (label, value) in enumerate(stats):
                screen.put(row + 1 + line, label_col, label, "label")
                max_value_width = max(1, stat_width - cells(label) - 1)
                screen.right(row + 1 + line, left + width, ellipsize(value, max_value_width), "text", bold=True)
        else:
            col = left
            for position, character in enumerate(text):
                color = glyph_color(character, len(text) - 1 - position)
                col += screen.put(row + 1, col, character, color, bold=True)
            right_info = (
                f'模型 {overall["responses"]:,} · 工具 {tool_calls:,} · 缓存 {cache_value}'
                if width >= 54 and tool_calls
                else f'{overall["responses"]:,} 次 · 缓存 {cache_value}'
            )
            screen.right(row + 1, left + width, right_info, "dim")

    def composition_bar(self, row, left, width, view, now):
        screen = self.screen
        overall = view["overall"]
        fractions = [max(0.0, part.value(now)) for part in self.composition]
        widths, total, previous = [], 0.0, 0
        for fraction in fractions:
            total += fraction
            edge = round(total * width)
            widths.append(edge - previous)
            previous = edge
        for index, part in enumerate(self.composition):
            # Keep a sliver visible for tiny but non-zero shares such as output tokens.
            if part.target > 0 and fractions[index] > 0 and widths[index] == 0:
                largest = widths.index(max(widths))
                if widths[largest] > 1:
                    widths[largest] -= 1
                    widths[index] = 1
        col = left
        for size, color in zip(widths, ("input", "output", "cache")):
            screen.hline(row, col, size, "▄", color)
            col += size
        screen.hline(row, col, left + width - col, "▄", "grid")

        step = width // 3
        names = (("输入", "input"), ("输出", "output"), ("缓存读取" if step >= 30 else "缓存", "cache"))
        for index, ((label, color), key) in enumerate(zip(names, TOKEN_FIELDS)):
            share = percent(overall[key], overall["total_tokens"])
            if step >= 28:
                parts = [("● ", color), (label, "label"), (f"  {self.fmt(overall[key])}", "text"), (f"  {share}", "dim")]
            elif step >= 18:
                parts = [("● ", color), (label, "label"), (f" {compact_tokens(overall[key])}", "text"), (f" {share}", "dim")]
            else:
                parts = [("● ", color), (label, "label"), (f" {share}", "dim")]
            screen.parts(row + 1, left + index * step, parts, step - 1)

    def panel(self, row, left, height, width, title, focused, right_parts=()):
        screen = self.screen
        screen.box(row, left, height, width, "accent_dim" if focused else "border")
        screen.put(row, left + 2, f" {title} ", "strong" if focused else "label", bold=focused)
        if right_parts:
            used = sum(cells(part[0]) for part in right_parts)
            screen.parts(row, left + width - 4 - used, [(" ", "border"), *right_parts, (" ", "border")])

    def _step_time(self, raw_iso):
        try:
            dt = datetime.fromisoformat(raw_iso).astimezone(self.timezone)
        except ValueError:
            return ""
        return dt.strftime("%H:%M:%S") if self.range == "today" else dt.strftime("%m-%d %H:%M")

    def _format_tools(self, tool_summaries):
        return ", ".join(
            f'{item["name"]} ×{item["count"]}' if item["count"] > 1 else item["name"]
            for item in tool_summaries
        )

    def task_trace(self, row, left, height, width, task):
        screen = self.screen
        focused = self.effective_focus() == "chart"
        sub_count = len(task.get("subagents", ())) if task else 0
        header_info = (
            f'{task["responses"]:,} 次 · {sub_count} 子任务' if task and sub_count
            else f'{task["responses"]:,} 次' if task else ""
        )
        self.panel(row, left, height, width, "调用过程", focused, [(header_info, "dim")] if header_info else ())
        inner, inner_width = left + 2, width - 4
        if task is None:
            screen.put(row + 2, inner, "该任务在当前范围内暂无调用记录", "dim", width=inner_width)
            return

        entries = self.trace_entries(task)
        if not entries:
            screen.put(row + 2, inner, "暂无步骤明细", "dim", width=inner_width)
            return

        available_rows = max(1, height - 2)
        self.trace_visible = max(1, available_rows // 2)
        self.trace_offset = max(0, min(self.trace_offset, max(0, len(entries) - 1)))

        y = row + 1
        end_row = row + height - 1
        rendered = 0
        index = self.trace_offset
        while index < len(entries) and y < end_row:
            kind, payload = entries[index]
            if kind == "note":
                screen.put(y, inner, ellipsize(payload, inner_width), "dim")
                y += 1
            elif kind == "section":
                screen.put(y, inner, ellipsize(f"◆ {payload}", inner_width), "label", bold=True)
                y += 1
            elif kind == "subagent":
                meta = (
                    f'{payload["responses"]:,} 次 · {payload["tool_calls"]:,} 工具  {self.fmt(payload["total_tokens"])}'
                    if payload.get("tool_calls")
                    else f'{payload["responses"]:,} 次  {self.fmt(payload["total_tokens"])}'
                )
                label = f'↳ 子任务 · {printable(payload["display_name"])}'
                screen.put(y, inner, ellipsize(label, max(1, inner_width - cells(meta) - 2)), "accent2", bold=True)
                screen.right(y, inner + inner_width, meta, "text", bold=True)
                y += 1
            else:
                if y + 1 >= end_row and rendered > 0:
                    break
                is_sub = kind == "sub_step"
                col = inner + (2 if is_sub else 0)
                line_width = inner_width - (2 if is_sub else 0)
                if is_sub:
                    screen.put(y, inner, "│", "accent_dim")
                    if y + 1 < end_row:
                        screen.put(y + 1, inner, "│", "accent_dim")
                step_time = self._step_time(payload["time"])
                step_num = f' #{payload["step_index"]}' if payload.get("step_index") is not None else ""
                model = printable(payload["model"] or "未知模型")
                tok_text = self.fmt(payload["total_tokens"])
                prefix = f"{step_time}{step_num}  "
                model_room = max(1, line_width - cells(prefix) - cells(tok_text) - 2)
                screen.parts(y, col, [
                    (step_time, "label"),
                    (step_num, "faint"),
                    ("  ", "dim"),
                    (ellipsize(model, model_room), "text"),
                ], line_width - cells(tok_text) - 1)
                screen.right(y, inner + inner_width, tok_text, "strong", bold=True)
                if y + 1 < end_row:
                    split_parts = [
                        (f'入 {self.fmt(payload["input_tokens"])}', "input"),
                        (" ", "dim"),
                        (f'出 {self.fmt(payload["output_tokens"])}', "output"),
                        (" ", "dim"),
                        (f'缓 {self.fmt(payload["cache_read_tokens"])}', "cache"),
                    ]
                    tools = self._format_tools(payload.get("tool_summaries", ()))
                    if tools:
                        used = sum(cells(part[0]) for part in split_parts)
                        room = line_width - used - 4
                        if room >= 6:
                            split_parts += [("  ⚙ ", "dim"), (ellipsize(tools, room), "label")]
                    screen.parts(y + 1, col, split_parts, line_width)
                y += 2
            rendered += 1
            index += 1

        self.trace_visible = max(1, rendered)
        if len(entries) > rendered:
            end_index = min(len(entries), self.trace_offset + rendered)
            screen.right(row + height - 1, inner + inner_width, f" {self.trace_offset + 1}–{end_index} / {len(entries)} ", "faint")

    def trend(self, row, left, height, width, view, now):
        screen = self.screen
        is_today = self.range == "today"
        is_24h = self.range == "24h"
        is_hourly = is_today or is_24h
        focused = self.effective_focus() == "chart"
        interval = "每小时" if is_hourly else "近 30 天" if self.range == "all" else "按日"
        self.panel(row, left, height, width, "用量走势", focused, [(interval, "dim")])
        inner, inner_width = left + 2, width - 4
        top, plot_rows = row + 2, max(1, height - 5)
        baseline, labels_row = top + plot_rows, top + plot_rows + 1
        values, responses, start = view["values"], view["responses"], view["start"]
        count = len(values)
        if count <= 0:
            screen.put(top, inner, "暂无用量", "dim")
            return
        # Equal integer slots keep bar gaps even. When bars no longer fit with a gap (30 days in a
        # narrow panel), spread single-cell bars over the full width instead of leaving it empty.
        slot_width = (inner_width - 6) // count
        even = slot_width >= 2
        bar_width = min(4, slot_width - 1) if even else 1
        plot, plot_width = inner + 6, slot_width * count if even else max(1, inner_width - 6)
        shown = [max(0.0, bar.value(now)) for bar in self.bars]
        if len(shown) != count:
            shown = values
        scale = self.scale.value(now)
        snap_now = self.snapshot_now()
        # Anchor "future hours" to the snapshot timestamp so a stale pre-midnight snapshot
        # does not hide completed hours right after midnight.
        hour = snap_now.hour if (is_today and snap_now.date() == start.date()) else count
        cursor = self.cursor_index(view)
        middle = top + plot_rows // 2

        screen.hline(top, plot, plot_width, "┄", "grid")
        if plot_rows >= 4:
            screen.hline(middle, plot, plot_width, "┄", "grid")
        screen.hline(baseline, plot, plot_width, "─", "border")
        screen.right(baseline, plot - 1, "0", "dim")
        if scale:
            screen.right(top, plot - 1, compact_axis(scale), "dim")
            if plot_rows >= 4:
                screen.right(middle, plot - 1, compact_axis(scale / 2), "dim")
        else:
            screen.put(middle, plot + max(0, plot_width // 2 - 4), "暂无用量", "dim")

        def slot(index):
            if even:
                begin, end = index * slot_width, (index + 1) * slot_width
            else:
                begin, end = index * plot_width // count, (index + 1) * plot_width // count
            return begin, end, plot + begin + (end - begin - bar_width) // 2, bar_width

        for index in range(count):
            _, _, x, size = slot(index)
            if is_today and index > hour:
                screen.put(baseline - 1, x + size // 2, "·", "faint")
                continue
            units = min(plot_rows * 8, round(shown[index] / scale * plot_rows * 8)) if scale else 0
            if shown[index] > 0 and units == 0:
                units = 1
            selected = focused and index == cursor
            bar_top = baseline
            for level_row in range(plot_rows):
                level = min(8, units - level_row * 8)
                if level <= 0:
                    break
                if selected:
                    color = "highlight"
                elif ((is_today and index == hour) or (is_24h and index == count - 1)) and units - level_row * 8 <= 8:
                    color = stepped(now, PULSE_STEPS, 1.6)
                else:
                    color = BAR_GRADIENT[min(len(BAR_GRADIENT) - 1, level_row * len(BAR_GRADIENT) // plot_rows)]
                screen.put(baseline - 1 - level_row, x, BLOCKS[level] * size, color)
                bar_top = baseline - 1 - level_row
            if selected:
                for guide in range(top, bar_top):
                    screen.put(guide, x + size // 2, "┊", "dim")

        def slot_label(index):
            if is_today:
                return f"{index}时"
            if is_24h:
                return f"{(start + timedelta(hours=index)).hour}时"
            if index == count - 1:
                return "今天"
            day = start + timedelta(days=index)
            return f"周{WEEKDAYS[day.weekday()]}" if count <= 7 else day.strftime("%m-%d")

        def label_col(index, text):
            begin, end, _, _ = slot(index)
            centered = plot + (begin + end) // 2 - cells(text) // 2
            return max(plot, min(plot + plot_width - cells(text), centered))

        marks = (0, 6, 12, 18, 23) if is_hourly else range(count) if count <= 7 else (0, 7, 14, 21, count - 1)
        last_end = -1
        for index in marks:
            if index >= count:
                continue
            text = slot_label(index)
            col = label_col(index, text)
            if col > last_end:
                screen.put(labels_row, col, text, "dim")
                last_end = col + cells(text)

        def slot_title(index):
            if is_today:
                return f"{index:02d}:00–{index + 1:02d}:00"
            if is_24h:
                slot_dt = start + timedelta(hours=index)
                next_dt = slot_dt + timedelta(hours=1)
                return f'{slot_dt.strftime("%m-%d %H:00")}–{next_dt.strftime("%H:00")}'
            day = start + timedelta(days=index)
            return f'{day.strftime("%m-%d")} {"今天" if index == count - 1 else "周" + WEEKDAYS[day.weekday()]}'

        info_row = row + 1
        total = view["overall"]["total_tokens"]
        if focused:
            text = slot_label(cursor)
            col = label_col(cursor, text)
            clear_start = max(inner, col - 1)
            clear_end = min(inner + inner_width, col + cells(text) + 1)
            screen.put(labels_row, clear_start, " " * (clear_end - clear_start), "dim")
            screen.put(labels_row, col, text, "accent2", bold=True)
            parts = [(slot_title(cursor), "strong", True), ("   ", "dim")]
            if is_today and cursor > hour:
                parts.append(("尚未到达", "dim"))
            else:
                parts += [(self.fmt(values[cursor]), "accent2", True), (" tokens", "label"),
                          (f" · {responses[cursor]:,} 次", "dim")]
                if (is_today and cursor == hour) or (is_24h and cursor == count - 1):
                    parts.append(("  进行中", "green"))
                screen.right(info_row, inner + inner_width, f"占 {percent(values[cursor], total)}", "dim")
            screen.parts(info_row, inner, parts, inner_width - 10)
        elif any(values):
            peak = max(range(count), key=values.__getitem__)
            screen.parts(info_row, inner, [("峰值 ", "label"), (slot_title(peak), "text"),
                                           (f"  {self.fmt(values[peak])}", "accent2")], inner_width - 14)
            screen.right(info_row, inner + inner_width, "Tab 查看明细", "faint")

    def details(self, row, left, height, width, view, now):
        screen = self.screen
        report = view["report"]
        rows = self.ranking(report)
        focused = self.effective_focus() == "rank"
        is_tasks = self.breakdown == "tasks"
        self.panel(row, left, height, width, "Token 排行", focused, [
            ("模型", "strong" if self.breakdown == "models" else "dim", self.breakdown == "models"),
            (" ", "dim"),
            ("任务", "strong" if is_tasks else "dim", is_tasks),
            (" ", "dim"),
            ("来源", "strong" if self.breakdown == "sources" else "dim", self.breakdown == "sources"),
        ])
        inner, inner_width = left + 2, width - 4
        self.visible_rows = max(1, (height - 3) // 2)
        self.selection = max(0, min(self.selection, len(rows) - 1))
        self.offset = min(self.offset, self.selection)
        self.offset = max(self.offset, self.selection - self.visible_rows + 1, 0)
        if not rows:
            message = "未找到用量日志" if not report["file_count"] else "此范围暂无记录"
            screen.put(row + 2, inner, message, "dim", width=inner_width)
            return
        top_total = max((item["total_tokens"] for item in rows), default=0) or 1
        whole = report["overall"]["total_tokens"]
        page = rows[self.offset:self.offset + self.visible_rows]
        rank_width = max(1, len(str(self.offset + len(page))))
        name_offset = rank_width + 2
        for position, group in enumerate(page):
            index = self.offset + position
            y = row + 1 + position * 2
            selected = focused and index == self.selection
            drilled = self.drill == (self.breakdown, self.drill_key(self.breakdown, group))
            muted = self.drill is not None and self.drill[0] == self.breakdown and not drilled
            if selected:
                screen.put(y, left + 1, "▌", "accent")
                screen.put(y + 1, left + 1, "▌", "accent")
            rank_label = "◆" if drilled else str(index + 1)
            screen.put(y, inner, rank_label.rjust(rank_width),
                       "accent" if drilled else "accent2" if selected else "faint")
            value = self.fmt(group["total_tokens"])
            raw_name = printable(group["name"]) if group["name"] is not None else "未知模型"
            if is_tasks and group.get("source") == "CLI":
                raw_name = f"[CLI] {raw_name}"
            name_color = "accent2" if drilled else "strong" if selected else "dim" if muted else "text"
            screen.put(y, inner + name_offset, ellipsize(raw_name or "—", max(1, inner_width - name_offset - 2 - cells(value))),
                       name_color, bold=selected or drilled)
            screen.right(y, inner + inner_width, value, "dim" if muted else "strong" if selected else "text", bold=not muted)

            if is_tasks:
                sub_count = len(group.get("subagents", ()))
                meta_parts = [f'{group["responses"]:,} 次']
                if group.get("tool_calls"):
                    meta_parts.append(f'{group["tool_calls"]:,} 工具')
                if sub_count:
                    meta_parts.append(f"{sub_count} 子任务")
                info_text = " · ".join(meta_parts)
                if cells(info_text) > inner_width - 10:
                    info_text = f'{group["responses"]:,} 次'
                info = [(info_text, "dim")]
            else:
                tools = group.get("tool_calls", 0)
                calls_text = (
                    f' · {group["responses"]:,} 次/{tools:,} 工具'
                    if tools and inner_width >= 38
                    else f' · {group["responses"]:,} 次'
                )
                info = [(percent(group["total_tokens"], whole), "label"), (calls_text, "dim")]

            meter_width = max(0, min(22, inner_width - name_offset - 2 - sum(cells(part[0]) for part in info)))
            if meter_width:
                grow = max(0.0, min(1.0, (now - self.meter_at - position * 0.045) / 0.45))
                filled = group["total_tokens"] / top_total * (1 - (1 - grow) ** 3) * meter_width
                full, half = int(filled), filled - int(filled) >= 0.5
                meter_color = "dim" if muted else 183 if selected or drilled else "accent"
                screen.hline(y + 1, inner + name_offset, full, "━", meter_color)
                if half:
                    screen.put(y + 1, inner + name_offset + full, "╸", meter_color)
                screen.hline(y + 1, inner + name_offset + full + half, meter_width - full - half, "─", "track")
            screen.right_parts(y + 1, inner + inner_width, info)
        if len(rows) > self.visible_rows and height - 2 > self.visible_rows * 2:
            end = min(self.offset + self.visible_rows, len(rows))
            screen.right(row + height - 2, inner + inner_width, f"{self.offset + 1}–{end} / {len(rows)}", "faint")

    def footer(self, row, left, width):
        items = []
        if self.update_state == "available" and self.update_release is not None:
            items.append(("V", "立即更新", "green", "strong"))
        elif self.update_state == "error" and self.update_release is not None:
            items.append(("V", "重试更新", "amber", "strong"))
        items += [(f"1-{len(RANGES)}", "范围"), ("S", "来源"), ("U", "精确" if self.compact_units else "K/M")]
        if self.chart_visible:
            items.append(("Tab", "面板"))
        if self.effective_focus() == "chart":
            if self.showing_trace():
                items.append(("↑↓", "滚动过程"))
            else:
                items.append(("←→", "时段"))
        else:
            rows = self.ranking(self.report())
            current = self.drill_key(self.breakdown, rows[min(self.selection, len(rows) - 1)]) if rows else None
            undo = self.drill is not None and self.drill == (self.breakdown, current)
            enter_label = "收起过程" if undo and self.breakdown == "tasks" else "看调用过程" if self.breakdown == "tasks" else "取消只看" if undo else "只看此项"
            items += [("←→", "模型/任务/来源"), ("↑↓", "选择"), ("Enter", enter_label)]
        if self.drill is not None:
            items.append(("Esc", "返回全部"))
        items += [("R", "刷新"), ("?", "帮助")]
        self.screen.right_parts(row, left + width, [("Q", "accent2"), (" 退出", "faint")])
        edge = left + width - 9
        col = left
        for entry in items:
            key, label = entry[0], entry[1]
            key_color = entry[2] if len(entry) > 2 else "accent2"
            label_color = entry[3] if len(entry) > 3 else "faint"
            size = cells(key) + 1 + cells(label)
            if col + size > edge:
                break
            self.screen.parts(row, col, [(key, key_color, len(entry) > 2), (f" {label}", label_color, len(entry) > 3)])
            col += size + 3

    def help_drawer(self, height, columns, now):
        progress = self.drawer.value(now)
        if progress <= 0.01:
            return
        screen = self.screen
        width = min(52, columns - 2)
        left = columns - round(width * progress)
        for row in range(height):
            screen.put(row, left, "│" + " " * width, "accent_dim")
        screen.put(1, left + 3, "快捷键", "strong", bold=True)
        screen.right(1, left + width - 2, "Esc 关闭", "faint")
        for index, (key, label) in enumerate(HELP_LINES):
            screen.parts(3 + index, left + 3, [(key.ljust(9), "accent2"), (label, "text")])

    # ---- frame ------------------------------------------------------------------------------

    def render(self, now):
        window = self.screen.window
        height, columns = window.getmaxyx()
        window.erase()
        screen = self.screen
        screen.dimmed = self.drawer.value(now) > 0.01
        if height < 18 or columns < 40:
            self.chart_visible = False
            screen.put(0, 1, "Antigravity 用量", "accent", bold=True)
            screen.put(1, 1, "扩大终端显示仪表盘", "dim")
            if self.update_state == "available" and self.update_release is not None and height >= 4:
                screen.put(2, 1, f"⬆ v{self.update_release.version} · 按 V 更新", "green", bold=True)
            screen.put(height - 1, 1, "Q 退出", "accent2")
        else:
            wide = columns >= 90 and height >= 22
            stacked = not wide and columns >= 60 and height >= 26
            self.chart_visible = wide or stacked
            width = min(110, columns - 4)
            left = (columns - width) // 2
            show_banner = self._should_show_update_banner(now)
            compact_header = self.range == "cycle" or (wide and height < 26) or (stacked and height < 35) or (not wide and not stacked and height < 20)
            top = 1 if height >= ((28 if show_banner else 27) if wide else (37 if show_banner else 36) if stacked else (21 if show_banner else 20)) else 0
            self.header(top, left, width, now)
            self.account_line(top + 1, left, width, now)
            if show_banner:
                self.update_banner(top + 2, left, width, now)
                tabs_row = top + 3
            else:
                tabs_row = top + (2 if compact_header else 3)
            self.tabs(tabs_row, left, width, now)
            view = self.view()
            body = tabs_row + 3
            if view is None or self.total is None:
                message = "无法读取用量，按 R 重试" if self.refresh_error else "读取用量中…"
                screen.put(body, left, message, "dim")
                footer = min(height - 1, body + 3)
            else:
                target_text = self.fmt(view["overall"]["total_tokens"])
                sample_text = target_text if len(target_text) >= len(self.hero_text) else self.hero_text
                digits = sum(len(BIG_DIGITS.get(character, ("   ",))[0]) + 1 for character in (sample_text or "0"))
                stat_room = 30 if width >= 78 else 26
                big_room = (wide and height >= (25 if show_banner else 24)) or (stacked and height >= (34 if show_banner else 33))
                cycle = view["report"].get("cycle")
                if cycle:
                    body = tabs_row + 2
                    lines = _cycle_lines(cycle, self.snapshot_now(), width, exact=not self.compact_units)
                    # Reserve two rows for the local total, four for the ranking and two for the footer.
                    budget = max(1, height - body - 8)
                    if len(lines) > budget:
                        lines = lines[1:]
                    for line in lines[:budget]:
                        color = "accent" if "[" in line else "label" if line.startswith("  ") else "strong"
                        screen.put(body, left, line, color, width=width)
                        body += 1
                    available = height - body - 5
                    wide = wide and available >= 6
                    stacked = stacked and available >= 12
                    self.chart_visible = wide or stacked
                big = not cycle and not screen.ascii and big_room and digits + stat_room <= width
                self.hero(body, left, width, view, now, big)
                body += 5 if big else 2 if cycle and height - body < 9 else 3
                if not cycle:
                    self.composition_bar(body, left, width, view, now)
                    body += 3
                footer = height - 1
                available = footer - 1 - body
                if wide:
                    chart_width = width * 3 // 5
                    panel_height = max(3, min(14, available))
                    if self.showing_trace():
                        self.task_trace(body, left, panel_height, chart_width, view["task"])
                    else:
                        self.trend(body, left, panel_height, chart_width, view, now)
                    self.details(body, left + chart_width + 2, panel_height, width - chart_width - 2, view, now)
                    footer = body + panel_height + 1
                elif stacked:
                    min_rank = 5 if available < 15 else 7
                    chart_height = max(4, min(13, available - min_rank - 1))
                    if self.showing_trace():
                        self.task_trace(body, left, chart_height, width, view["task"])
                    else:
                        self.trend(body, left, chart_height, width, view, now)
                    rank_height = max(3, min(13, available - chart_height - 1))
                    self.details(body + chart_height + 1, left, rank_height, width, view, now)
                    footer = body + chart_height + rank_height + 2
                else:
                    rank_height = max(3, min(13, available))
                    if self.showing_trace():
                        self.task_trace(body, left, rank_height, width, view["task"])
                    else:
                        self.details(body, left, rank_height, width, view, now)
                    footer = body + rank_height + 1
            self.footer(min(height - 1, footer), left, width)
        screen.dimmed = False
        self.help_drawer(height, columns, now)
        window.noutrefresh()
        curses.doupdate()

    def _idle_visual_state(self, now):
        height, columns = self.screen.window.getmaxyx()
        live_dot = None if (self.refresh_error or self.snapshot is None or self.spinning) else (
            157 if now - self.live_at < 0.6 else stepped(now, LIVE_STEPS, 2.4)
        )
        pulse_step = (
            stepped(now, PULSE_STEPS, 1.6)
            if (self.chart_visible and not self.showing_trace() and self.range in ("today", "24h"))
            else None
        )
        delta_step = (
            next((limit for limit, _ in DELTA_STEPS if (now - self.delta_at) < limit), None)
            if self.delta > 0
            else None
        )
        notice_visible = self.update_state in ("up_to_date", "error") and now < self.update_notice_until
        banner_visible = self._should_show_update_banner(now)
        return (
            height,
            columns,
            self._data_revision,
            live_dot,
            pulse_step,
            delta_step,
            self.update_state,
            self.update_banner_dismissed,
            banner_visible,
            notice_visible,
            _tui_guard_badge(),
        )

    def run(self):
        while True:
            now = monotonic()
            self.update(now)
            if self.relaunch_target is not None:
                return self.relaunch_target
            animating = self.animating(now)
            visual_state = self._idle_visual_state(now)
            if (
                self._dirty
                or animating
                or self._was_animating
                or visual_state != self._last_visual_state
            ):
                self.render(now)
                self._dirty = False
                self._was_animating = animating
                self._last_visual_state = visual_state
            self.screen.window.timeout(33 if self.animating(monotonic()) else 200)
            key = self.screen.window.getch()
            if not self.handle_key(key, monotonic()):
                return None
            if key != -1:
                self._dirty = True


def show_dashboard(root, timezone, usage_range, source):
    try:
        locale.setlocale(locale.LC_CTYPE, "")
    except locale.Error:
        # An SSH client can forward an unavailable locale such as en_US.UTF-8.
        try:
            locale.setlocale(locale.LC_CTYPE, "C.UTF-8")
        except locale.Error:
            pass
    try:
        relaunch_target = curses.wrapper(lambda window: Dashboard(window, root, timezone, usage_range, source).run())
        if relaunch_target:
            os.execv(sys.executable, [sys.executable, str(relaunch_target), *sys.argv[1:]])
        return True
    except KeyboardInterrupt:
        return True
    except curses.error:
        return False


def _main_impl():
    if len(sys.argv) >= 2 and sys.argv[1] == "sync":
        return run_sync_command(sys.argv[2:])
    if len(sys.argv) >= 2 and sys.argv[1] == "guard":
        return run_guard_command(sys.argv[2:])

    parser = argparse.ArgumentParser(prog="agy-usage", description="查看本机 Antigravity 用量")
    parser.add_argument("command", nargs="?", choices=("account", "serve", "sync", "guard", "update"),
                        help="account 查看当前账号，serve 启动后台采集与推送进程，sync 管理远程推送，guard 管理本机预算拦截 Hook，update 检查或安装新版本")
    parser.add_argument("--version", "-V", action="version", version=f"%(prog)s {APP_VERSION}")
    parser.add_argument("--range", choices=RANGES, help="用量时间范围，交互模式开启同步时默认 cycle，否则默认 today")
    parser.add_argument("--source", choices=("all", *SOURCES), default="all", help="用量来源，默认 all")
    output = parser.add_mutually_exclusive_group()
    output.add_argument("--json", action="store_true", help="输出 JSON")
    output.add_argument("--plain", action="store_true", help="输出一次性文本报告")
    parser.add_argument("--exact", action="store_true", help="文本报告使用精确个位 Token 数值")
    parser.add_argument("--check", action="store_true", help="与 update 合用：仅检查新版本，不执行安装")
    parser.add_argument("--force", action="store_true", help="与 update 合用：强制重新安装或覆盖源码目录")
    parser.add_argument("--no-restart", action="store_true", help="与 update 合用：更新后不自动重启 systemd 后台服务")
    parser.add_argument("--gemini-root", type=Path, default=Path.home() / ".gemini",
                        help="Antigravity 数据目录，默认 ~/.gemini")
    args = parser.parse_args()
    if args.command == "sync":
        parser.error("sync 子命令需放在参数首位，例如：agy-usage sync status / config / push")
    if args.command == "guard":
        parser.error("guard 子命令需放在参数首位，例如：agy-usage guard install / status / check")
    if args.command == "update":
        return run_update_command(args)

    root = args.gemini_root.expanduser().absolute()
    if args.command == "account":
        accounts = current_accounts(root)
        if args.json:
            print(json.dumps({
                "status": "signed_in" if accounts else "unavailable",
                "accounts": accounts,
            }, ensure_ascii=False))
        else:
            display_accounts(accounts)
        return 0

    try:
        timezone = ZoneInfo("Asia/Shanghai")
        if args.command == "serve":
            serve(root, timezone)
            return 0
    except ZoneInfoNotFoundError:
        print("无法读取 Asia/Shanghai 时区，请安装系统 tzdata。", file=sys.stderr)
        return 1
    except OSError as error:
        print(f"agy-usage: {error}", file=sys.stderr)
        return 1

    if (not args.plain and not args.json and curses is not None
            and sys.stdin.isatty() and sys.stdout.isatty()
            and os.environ.get("TERM", "dumb") not in ("", "dumb")
            and show_dashboard(root, timezone, args.range or ("cycle" if _cycle_config()["enabled"] else "today"),
                               args.source)):
        return 0

    now = datetime.now(timezone)
    args.range = args.range or "today"
    cycle = cycle_for_report(root, now) if args.range == "cycle" else None
    report = cached_report(root, now, args.source, args.range, cycle=cycle)
    if report is None:
        report = Scanner(root).scan(now, cycle=cycle)["reports"][args.source][args.range]
    elif cycle:
        metadata = cycle if cycle["source"] == "remote" else report["cycle"]
        report = dict(report, cycle=_report_cycle(metadata, _cycle_windows(cycle, now)))
    if args.json:
        print(json.dumps(public_report(report), ensure_ascii=False))
    else:
        display_usage(report, args.range, args.source, exact=args.exact)
        if sys.stderr.isatty() and os.environ.get("AGY_NO_UPDATE_CHECK") != "1":
            cached = _load_cached_available_update()
            if cached is not None:
                print(
                    f"\n发现新版本 v{cached.version}（当前 v{APP_VERSION}），运行 agy-usage update 一键更新",
                    file=sys.stderr,
                )
    return 0


def main():
    if hasattr(signal, "SIGPIPE"):
        signal.signal(signal.SIGPIPE, signal.SIG_DFL)
    try:
        return _main_impl()
    except BrokenPipeError:
        try:
            devnull = os.open(os.devnull, os.O_WRONLY)
            try:
                os.dup2(devnull, sys.stdout.fileno())
            finally:
                os.close(devnull)
        except Exception:
            pass
        return 0


if __name__ == "__main__":
    sys.exit(main())
