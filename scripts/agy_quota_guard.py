#!/usr/bin/env python3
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
