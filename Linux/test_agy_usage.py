from datetime import datetime, timedelta
from decimal import Decimal
import fcntl
import io
import json
import os
from pathlib import Path
import pty
import select
import signal
import sqlite3
import struct
import subprocess
import sys
import tempfile
import termios
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from zoneinfo import ZoneInfo

import agy_usage as usage


class CycleResponse(io.BytesIO):
    status = 200

    def __init__(self, data=None):
        super().__init__(json.dumps(data if data is not None else {"pools": []}).encode())


class FakeWindow:
    def __init__(self, rows, cols):
        self.rows, self.cols = rows, cols
        self.erase()

    def getmaxyx(self):
        return self.rows, self.cols

    def erase(self):
        self.grid = [[" "] * self.cols for _ in range(self.rows)]

    def addstr(self, row, col, text, attr=0):
        for ch in text:
            if col >= self.cols:
                break
            self.grid[row][col] = ch
            if usage.east_asian_width(ch) in ("W", "F") and col + 1 < self.cols:
                self.grid[row][col + 1] = ""
                col += 2
            else:
                col += 1

    def noutrefresh(self):
        pass

    def lines(self):
        return ["".join(row).rstrip() for row in self.grid]


class UsageTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.gemini = self.root / ".gemini"
        self.app_path = self.gemini / "antigravity/brain/same/.system_generated/logs/transcript_full.jsonl"
        self.cli_path = self.gemini / "antigravity-cli/brain/same/.system_generated/logs/transcript_full.jsonl"
        self.now = datetime(2026, 1, 2, 8, tzinfo=ZoneInfo("Asia/Shanghai"))
        cache_patch = patch.dict(os.environ, {"XDG_CACHE_HOME": str(self.root / "xdg-cache"),
                                              "XDG_CONFIG_HOME": str(self.root / "xdg-config"),
                                              "AGY_SYNC_ENABLED": "0"})
        cache_patch.start()
        self.addCleanup(cache_patch.stop)

    @staticmethod
    def response(timestamp="2026-01-01T16:30:00Z", model="MODEL", **fields):
        return json.dumps({"type": "PLANNER_RESPONSE", "created_at": timestamp, "model": model, **fields})

    @staticmethod
    def write(path, contents):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(contents, encoding="utf-8")

    def test_sources_ranges_and_complete_lines(self):
        self.write(self.app_path, "\n".join([
            self.response("2025-12-03T15:59:59Z", input_tokens=30),
            self.response("2025-12-03T16:00:00Z", input_tokens=20),
            self.response("2025-12-26T16:00:00Z", input_tokens=10),
            self.response("2026-01-01T15:59:59Z", input_tokens=5),
            self.response("2026-01-01T16:00:00.123456789Z", input_tokens=3, output_tokens=2),
            self.response("2026-01-02T16:00:00Z", input_tokens=40),
            self.response(input_tokens=1000),
        ]))
        self.write(self.cli_path, "\r\n".join([
            '{"type":"USER_INPUT","input_tokens":1000}',
            'malformed',
            self.response(input_tokens=None),
            self.response(input_tokens=True),
            self.response(input_tokens=-1),
            self.response(input_tokens=2**63),
            self.response(model=None, cache_read_tokens=4),
            self.response(input_tokens=0, output_tokens=0),
            "",
        ]))
        (self.cli_path.parent / "linked").symlink_to(self.app_path.parent, target_is_directory=True)
        (self.cli_path.parent.parent / usage.TRANSCRIPT).symlink_to(self.app_path)
        self.write(self.app_path.parents[2] / usage.TRANSCRIPT, self.response(input_tokens=1000) + "\n")

        reports = usage.Scanner(self.gemini).scan(self.now)["reports"]
        overall = reports["all"]["today"]["overall"]
        self.assertEqual(overall, {
            "input_tokens": 3, "output_tokens": 2, "cache_read_tokens": 4,
            "total_tokens": 9, "responses": 3, "tool_calls": 0, "user_prompts": 0,
            "cache_share": 4 / 7,
        })
        self.assertEqual(reports["all"]["today"]["file_count"], 2)
        self.assertEqual([group["name"] for group in reports["all"]["today"]["sources"]], ["App", "CLI"])
        self.assertEqual([group["name"] for group in reports["all"]["today"]["models"]], ["MODEL", None])
        self.assertEqual(reports["app"]["7d"]["overall"]["total_tokens"], 20)
        self.assertEqual(reports["app"]["30d"]["overall"]["total_tokens"], 40)
        self.assertEqual(reports["app"]["all"]["overall"]["total_tokens"], 110)
        self.assertEqual(reports["cli"]["all"]["overall"]["responses"], 2)
        self.assertEqual(reports["all"]["today"]["trend"]["values"], [9] + [0] * 23)
        self.assertEqual(reports["all"]["today"]["trend"]["responses"], [3] + [0] * 23)
        models_today = reports["all"]["today"]["models"]
        self.assertEqual(models_today[0]["trend"], {"values": [5] + [0] * 23, "responses": [2] + [0] * 23})
        self.assertEqual(models_today[1]["trend"]["values"], [4] + [0] * 23)
        self.assertEqual([group["trend"]["responses"][0] for group in reports["all"]["today"]["sources"]], [1, 2])
        self.assertEqual(sum(reports["app"]["7d"]["trend"]["values"]), 20)
        all_time_trend = reports["app"]["all"]["trend"]
        self.assertEqual(len(all_time_trend["values"]), 30)
        self.assertEqual(sum(all_time_trend["values"]), 40)
        self.assertEqual(all_time_trend["start"], "2025-12-04T00:00:00+08:00")

    def test_scanner_reloads_replacements_tracks_rollover_and_retries_failures(self):
        self.write(self.cli_path, self.response(input_tokens=1))
        scanner = usage.Scanner(self.gemini)

        def report(now=self.now):
            return scanner.scan(now)["reports"]["all"]["today"]

        self.assertEqual(report()["overall"]["responses"], 0)
        with self.cli_path.open("a", encoding="utf-8") as stream:
            stream.write("\n")
        self.assertEqual(report()["overall"]["total_tokens"], 1)
        with patch.object(usage, "read_transcript") as read:
            self.assertEqual(report()["overall"]["total_tokens"], 1)
            read.assert_not_called()
        replacement = self.cli_path.with_suffix(".new")
        self.write(replacement, self.response(input_tokens=2) + "\n")
        replacement.replace(self.cli_path)
        with patch.object(usage, "read_transcript", side_effect=PermissionError):
            failed = report()
            self.assertEqual(failed["read_failures"], 1)
            self.assertEqual(failed["overall"]["total_tokens"], 1)
        self.assertEqual(report()["overall"]["total_tokens"], 2)
        self.assertEqual(report(self.now + timedelta(days=1))["overall"]["responses"], 0)
        self.cli_path.unlink()
        self.assertEqual(report()["file_count"], 0)

    def test_snapshot_expires_at_midnight_and_rejects_other_roots(self):
        runtime = self.root / "run"
        runtime.mkdir(mode=0o700)
        with patch.dict(os.environ, {"XDG_RUNTIME_DIR": str(runtime)}):
            directory = usage.runtime_directory(create=True)
            scanner = usage.Scanner(self.gemini)
            before_midnight = self.now.replace(hour=23, minute=59, second=58)
            usage.write_snapshot(directory, scanner.scan(before_midnight))
            self.assertIsNotNone(usage.cached_report(self.gemini, before_midnight, "all", "today"))
            self.assertIsNone(usage.cached_report(self.gemini, before_midnight + timedelta(seconds=2), "all", "today"))
            self.assertIsNone(usage.cached_report(self.root, before_midnight, "all", "today"))
            legacy = scanner.scan(self.now)
            legacy["version"] = 1
            legacy["reports"] = {"all": {"today": {
                key: legacy["reports"]["all"]["today"][key] for key in usage.REPORT_FIELDS
            }}}
            usage.write_snapshot(directory, legacy)
            self.assertEqual(set(usage.cached_report(self.gemini, self.now, "all", "today")), set(usage.REPORT_FIELDS))
            usage.write_snapshot(directory, scanner.scan(self.now))
            expired = self.now + timedelta(seconds=usage.MAX_SNAPSHOT_AGE + 1)
            self.assertIsNone(usage.cached_report(self.gemini, expired, "all", "today"))

    def test_service_refreshes_and_cli_falls_back_after_stop(self):
        runtime = self.root / "run"
        runtime.mkdir(mode=0o700)
        snapshot = runtime / "agy-usage/usage.json"
        cli = [sys.executable, "-B", usage.__file__, "--gemini-root", str(self.gemini)]
        env = {**os.environ, "XDG_RUNTIME_DIR": str(runtime)}
        self.write(self.cli_path, self.response(input_tokens=1) + "\n")
        with subprocess.Popen([*cli, "serve"], env=env, stderr=subprocess.PIPE) as service:
            try:
                deadline = time.monotonic() + 12
                wrote_update = False
                published = None
                while time.monotonic() < deadline and service.poll() is None:
                    if snapshot.exists():
                        published = json.loads(snapshot.read_text())["reports"]["all"]["all"]["overall"]["total_tokens"]
                        if published == 2:
                            break
                        if published == 1 and not wrote_update:
                            self.write(self.cli_path, self.response(input_tokens=2) + "\n")
                            wrote_update = True
                    time.sleep(0.05)
                self.assertEqual(published, 2)
                cached = json.loads(subprocess.check_output([*cli, "--range", "all", "--json"], env=env))
                self.assertEqual(cached["overall"]["total_tokens"], 2)
                self.assertEqual(set(cached), set(usage.REPORT_FIELDS))
                self.assertTrue(all("trend" not in item for item in cached["models"] + cached["sources"] + cached["tasks"]))
            finally:
                service.terminate()
                service.communicate(timeout=8)
        self.assertFalse(snapshot.exists())
        self.write(self.cli_path, self.response(input_tokens=3) + "\n")
        fresh = json.loads(subprocess.check_output([*cli, "--range", "all", "--json"], env=env))
        self.assertEqual(fresh["overall"]["total_tokens"], 3)

    def test_account_output_is_unavailable_without_app_status(self):
        result = subprocess.check_output([
            sys.executable, "-B", usage.__file__, "account", "--json", "--gemini-root", str(self.gemini),
        ])
        self.assertEqual(json.loads(result), {"status": "unavailable", "accounts": []})
        plain = subprocess.check_output([
            sys.executable, "-B", usage.__file__, "account", "--gemini-root", str(self.gemini),
        ], text=True)
        self.assertEqual(plain.strip(), "账号  当前账号不可用")
        self.assertNotIn("CLI", plain)

    def open_terminal(self, *arguments):
        master, slave = pty.openpty()
        self.addCleanup(os.close, master)
        self.addCleanup(os.close, slave)

        def resize(rows, cols):
            fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))

        resize(26, 100)
        attributes = termios.tcgetattr(master)

        def attach():
            os.setsid()
            fcntl.ioctl(0, termios.TIOCSCTTY, 0)

        command = [sys.executable, "-B", usage.__file__, "--gemini-root", str(self.gemini), *arguments]
        environment = {**os.environ, "TERM": "xterm-256color", "LC_ALL": "C.UTF-8", "AGY_NO_UPDATE_CHECK": "1"}
        process = subprocess.Popen(command, env=environment, stdin=slave, stdout=slave, stderr=slave,
                                   preexec_fn=attach)

        def close_process():
            if process.poll() is None:
                process.kill()
            process.wait(timeout=3)

        self.addCleanup(close_process)

        def read_until(expected, timeout=5):
            output = bytearray()
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                if select.select([master], [], [], 0.1)[0]:
                    output.extend(os.read(master, 65536))
                    if expected in output:
                        return bytes(output)
            self.fail(f"Expected terminal bytes {expected!r}, received {bytes(output)[-800:]!r}")

        def assert_restored():
            self.assertEqual(process.wait(timeout=4), 0)
            self.assertEqual(termios.tcgetattr(master), attributes)

        return process, master, resize, read_until, assert_restored

    @unittest.skipIf(usage.curses is None, "curses unavailable")
    def test_dashboard_keys_resize_refresh_colors_and_exit(self):
        today = datetime.now(ZoneInfo("Asia/Shanghai")).isoformat()
        self.write(self.cli_path, self.response(today, "LIVE-CLI", input_tokens=87) + "\n")
        self.write(self.app_path, self.response("2025-01-01T00:00:00Z", "OLD-BUCKET", input_tokens=21) + "\n")
        process, master, resize, read_until, assert_restored = self.open_terminal()
        initial = read_until(b"LIVE-CLI")
        self.assertIn(b"\x1b[?1049h", initial)
        self.assertRegex(initial, rb"\x1b\[(?:38;5;[0-9]+|3[0-7])m")
        self.assertNotIn("▛".encode(), initial)
        if "当前账号不可用".encode() not in initial:
            read_until("当前账号不可用".encode())
        os.write(master, b"6")
        read_until(b"OLD-BUCKET")
        os.write(master, b"s\t\r")
        read_until("Esc 返回".encode())
        os.write(master, b"\x1b?")
        read_until("快捷键".encode())
        os.write(master, b"\x1b")
        self.write(self.app_path, self.response(today, "REFRESHED-MODEL", input_tokens=1234) + "\n")
        os.write(master, b"r")
        read_until(b"REFRESHED-MODEL")
        self.write(self.app_path, self.response(today, "AUTO-REFRESH", input_tokens=3456) + "\n")
        read_until(b"AUTO-REFRESH", timeout=8)
        resize(12, 38)
        os.kill(process.pid, signal.SIGWINCH)
        read_until("扩大终端显示仪表盘".encode())
        resize(25, 144)
        os.kill(process.pid, signal.SIGWINCH)
        read_until("用量走势".encode())
        os.write(master, b"Q")
        read_until(b"\x1b[?1049l")
        assert_restored()

    @unittest.skipIf(usage.curses is None, "curses unavailable")
    def test_dashboard_ctrl_c_restores_terminal_and_plain_bypasses_it(self):
        _, master, _, read_until, assert_restored = self.open_terminal()
        read_until("Antigravity 用量".encode())
        os.write(master, b"\x03")
        read_until(b"\x1b[?1049l")
        assert_restored()

        _, _, _, read_plain, assert_plain = self.open_terminal("--plain")
        plain = read_plain("未找到 Antigravity 用量日志。".encode())
        self.assertNotIn(b"\x1b[?1049h", plain)
        assert_plain()

    @unittest.skipIf(usage.curses is None, "curses unavailable")
    def test_dashboard_responsive_layouts_and_compact_focus(self):
        self.write(self.app_path, self.response(self.now.isoformat(), "gemini-3-pro", input_tokens=123456) + "\n")
        snapshot = usage.Scanner(self.gemini).scan(self.now)
        tz = ZoneInfo("Asia/Shanghai")
        with patch.object(usage.curses, "has_colors", lambda: False), \
                patch.object(usage.curses, "doupdate", lambda: None), \
                patch.object(usage.curses, "set_escdelay", lambda _value: None, create=True):
            # 24x100 standard terminal keeps large digits, trend chart, ranking and footer.
            wide_win = FakeWindow(24, 100)
            board = usage.Dashboard(wide_win, self.gemini, tz, "today", "all")
            board.screen.ascii = False
            board.snapshot = snapshot
            board.accounts = [
                {"name": "Alice", "email": "alice@example.com"},
                {"name": "Bob", "email": "bob@example.com"},
            ]
            board.retarget(0, "intro")
            board.render(5)
            rendered = "\n".join(wide_win.lines())
            self.assertIn("用量走势", rendered)
            self.assertIn("Token 排行", rendered)
            self.assertIn("┏", rendered)
            self.assertIn("[K/M]", rendered)
            self.assertNotIn("万", rendered)
            self.assertIn("Q 退出", wide_win.lines()[-1])

            # Compact terminal drops trend chart, focuses ranking directly, and keeps multi-account spacing.
            compact_win = FakeWindow(18, 40)
            board = usage.Dashboard(compact_win, self.gemini, tz, "today", "all")
            board.screen.ascii = False
            board.snapshot = snapshot
            board.accounts = [
                {"name": "Alice", "email": "alice@example.com"},
                {"name": "Bob", "email": "bob@example.com"},
            ]
            board.retarget(0, "intro")
            board.render(5)
            lines = compact_win.lines()
            self.assertFalse(board.chart_visible)
            self.assertEqual(board.effective_focus(), "rank")
            self.assertIn("Alice   ● Bob", lines[1])
            self.assertNotIn("alice@example.com", lines[1])
            self.assertNotIn("CLI", lines[1])
            self.assertIn("Token 排行", "\n".join(lines))
            self.assertIn("Q 退出", lines[-1])
            board.handle_key(usage.curses.KEY_RIGHT, 6)
            self.assertEqual(board.breakdown, "tasks")
            board.handle_key(usage.curses.KEY_RIGHT, 7)
            self.assertEqual(board.breakdown, "sources")

    def test_token_formatting_compact_axis_and_boundary_promotion(self):
        self.assertEqual(usage.compact_tokens(0), "0")
        self.assertEqual(usage.compact_tokens(999), "999")
        self.assertEqual(usage.compact_tokens(1_000), "1K")
        self.assertEqual(usage.compact_tokens(1_500), "1.5K")
        self.assertEqual(usage.compact_tokens(23_207), "23.21K")
        self.assertEqual(usage.compact_tokens(294_757), "294.8K")
        self.assertEqual(usage.compact_tokens(999_960), "1M")
        self.assertEqual(usage.compact_tokens(5_000_000), "5M")
        self.assertEqual(usage.compact_tokens(14_509_447), "14.51M")
        self.assertEqual(usage.compact_tokens(999_960_000), "1B")
        self.assertEqual(usage.compact_tokens(1_234_567_890), "1.23B")
        self.assertEqual(usage.compact_tokens(1_500_000_000_000), "1.5T")
        self.assertEqual(usage.exact_tokens(14_509_447), "14,509,447")

        self.assertEqual(usage.compact_axis(0), "0")
        self.assertEqual(usage.compact_axis(500), "500")
        self.assertEqual(usage.compact_axis(5_000_000), "5M")
        self.assertEqual(usage.compact_axis(15_000_000), "15M")
        self.assertEqual(usage.compact_axis(999_960), "1M")
        self.assertEqual(usage.compact_axis(999.6), "1K")
        self.assertEqual(usage.compact_tokens(Decimal("999.6")), "1K")
        self.assertEqual(usage.compact_axis(float("nan")), "0")

    def _write_summaries_db(self, db_path, rows):
        db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(db_path)
        try:
            conn.execute("PRAGMA journal_mode = WAL;")
            conn.execute(
                "CREATE TABLE IF NOT EXISTS conversation_summaries ("
                "conversation_id TEXT PRIMARY KEY, "
                "title TEXT NOT NULL DEFAULT '', "
                "parent_conversation_id TEXT NOT NULL DEFAULT '', "
                "agent_name TEXT NOT NULL DEFAULT '')"
            )
            conn.executemany(
                "INSERT OR REPLACE INTO conversation_summaries "
                "(conversation_id, title, parent_conversation_id, agent_name) VALUES (?, ?, ?, ?)",
                rows,
            )
            conn.commit()
        finally:
            conn.close()

    def test_tool_calls_user_inputs_sqlite_metadata_and_subagent_grouping(self):
        parent_path = self.gemini / "antigravity/brain/parent-1/.system_generated/logs/transcript_full.jsonl"
        child_path = self.gemini / "antigravity/brain/child-1/.system_generated/logs/transcript_full.jsonl"
        orphan_path = self.gemini / "antigravity/brain/orphan-1/.system_generated/logs/transcript_full.jsonl"
        cycle_path = self.gemini / "antigravity/brain/cycle-a/.system_generated/logs/transcript_full.jsonl"

        self.write(parent_path, "\n".join([
            json.dumps({"type": "USER_INPUT", "step_index": 0, "created_at": "2026-01-01T16:20:00Z", "input_tokens": 999}),
            self.response(
                "2026-01-01T16:20:01Z",
                model="gemini-4-neon",
                step_index=1,
                input_tokens=1000,
                output_tokens=200,
                cache_read_tokens=8000,
                tool_calls=[{"name": "edit_file"}, {"name": "read_file"}, {"name": "edit_file"}, {"name": "  "}, {}],
            ),
            self.response(
                "2026-01-01T16:20:03Z",
                model="gemini-4-neon",
                step_index=4,
                input_tokens=300,
                tool_calls=17,
            ),
            "",
        ]))
        self.write(child_path, self.response(
            "2026-01-01T16:20:05Z",
            model="gemini-4-flash",
            step_index=1,
            input_tokens=500,
            output_tokens=50,
            cache_read_tokens=150,
            tool_calls=[{"name": "read_file"}],
        ) + "\n")
        self.write(orphan_path, self.response(
            "2026-01-01T16:21:00Z",
            model="claude-opus",
            step_index=1,
            input_tokens=400,
        ) + "\n")
        self.write(cycle_path, self.response(
            "2026-01-01T16:22:00Z",
            model="gemini-4-neon",
            step_index=1,
            input_tokens=100,
        ) + "\n")

        db_path = self.gemini / "antigravity/conversation_summaries.db"
        self._write_summaries_db(db_path, [
            ("parent-1", "优化 Linux 统计面板", "", ""),
            ("child-1", "", "parent-1", "research"),
            ("inactive-parent", "昨天的任务", "", ""),
            ("orphan-1", "", "inactive-parent", "browser"),
            ("cycle-a", "循环测试", "cycle-b", ""),
            ("cycle-b", "循环B", "cycle-a", ""),
        ])

        scanner = usage.Scanner(self.gemini)
        report = scanner.scan(self.now)["reports"]["all"]["today"]
        self.assertEqual(report["overall"]["user_prompts"], 1)
        self.assertEqual(report["overall"]["responses"], 5)
        self.assertEqual(report["overall"]["tool_calls"], 4)
        self.assertEqual(len(report["tasks"]), 3)
        self.assertEqual(sum(t["total_tokens"] for t in report["tasks"]), report["overall"]["total_tokens"])
        self.assertEqual(sum(t["responses"] for t in report["tasks"]), report["overall"]["responses"])
        self.assertEqual(sum(t["tool_calls"] for t in report["tasks"]), report["overall"]["tool_calls"])

        root_task = next(t for t in report["tasks"] if t["session_id"] == "parent-1")
        self.assertEqual(root_task["name"], "优化 Linux 统计面板")
        self.assertEqual(root_task["responses"], 3)
        self.assertEqual(root_task["tool_calls"], 4)
        self.assertEqual(root_task["user_prompts"], 1)
        self.assertEqual(root_task["total_tokens"], 10200)
        self.assertEqual(len(root_task["subagents"]), 1)
        self.assertEqual(root_task["subagents"][0]["display_name"], "research")
        self.assertEqual(root_task["steps"][0]["step_index"], 4)
        self.assertEqual(
            root_task["steps"][1]["tool_summaries"],
            [{"name": "edit_file", "count": 2}, {"name": "read_file", "count": 1}],
        )

        orphan_task = next(t for t in report["tasks"] if t["session_id"] == "orphan-1")
        self.assertEqual(orphan_task["name"], "子任务 · browser")
        self.assertEqual(orphan_task["parent_title"], "昨天的任务")

        # Update title via WAL without changing transcript files; scanner should detect and refresh.
        self._write_summaries_db(db_path, [("parent-1", "已更新 Linux 标题", "", "")])
        refreshed = scanner.scan(self.now)["reports"]["all"]["today"]
        updated_task = next(t for t in refreshed["tasks"] if t["session_id"] == "parent-1")
        self.assertEqual(updated_task["name"], "已更新 Linux 标题")

        # Verify plain output shows K/M by default and full integers with --exact.
        cli = [sys.executable, "-B", usage.__file__, "--gemini-root", str(self.gemini), "--range", "all", "--plain"]
        compact_out = subprocess.check_output(cli, text=True)
        self.assertIn("10.7K (10,700)", compact_out)
        self.assertIn("工具调用  4", compact_out)
        self.assertIn("按任务", compact_out)
        self.assertIn("已更新 Linux 标题", compact_out)
        exact_out = subprocess.check_output([*cli, "--exact"], text=True)
        self.assertIn("总 Token  10,700", exact_out)

    @unittest.skipIf(usage.curses is None, "curses unavailable")
    def test_dashboard_units_toggle_and_task_trace_drilldown(self):
        parent_path = self.gemini / "antigravity/brain/p1/.system_generated/logs/transcript_full.jsonl"
        child_path = self.gemini / "antigravity/brain/c1/.system_generated/logs/transcript_full.jsonl"
        self.write(parent_path, "\n".join([
            json.dumps({"type": "USER_INPUT", "step_index": 0, "created_at": self.now.isoformat()}),
            self.response(
                self.now.isoformat(),
                model="gemini-4-neon-xhigh",
                step_index=1,
                input_tokens=294_757,
                output_tokens=48_078,
                cache_read_tokens=14_166_612,
                tool_calls=[{"name": "edit_file"}, {"name": "edit_file"}, {"name": "run_command"}],
            ),
            "",
        ]))
        self.write(child_path, self.response(
            (self.now + timedelta(seconds=5)).isoformat(),
            model="gemini-4-hydrogen-tiered-high",
            step_index=1,
            input_tokens=17_070,
            output_tokens=311,
            cache_read_tokens=5_826,
            tool_calls=[{"name": "read_file"}],
        ) + "\n")
        self._write_summaries_db(
            self.gemini / "antigravity/conversation_summaries.db",
            [("p1", "适配 Linux 外观", "", ""), ("c1", "", "p1", "research")],
        )

        snapshot = usage.Scanner(self.gemini).scan(self.now)
        tz = ZoneInfo("Asia/Shanghai")
        with patch.object(usage.curses, "has_colors", lambda: False), \
                patch.object(usage.curses, "doupdate", lambda: None), \
                patch.object(usage.curses, "set_escdelay", lambda _value: None, create=True):
            win = FakeWindow(26, 108)
            board = usage.Dashboard(win, self.gemini, tz, "today", "all")
            board.screen.ascii = False
            board.snapshot = snapshot
            board.retarget(0, "intro")
            board.render(5)
            rendered = "\n".join(win.lines())
            self.assertIn("[K/M]", rendered)
            self.assertIn("┏┳┓", rendered)
            self.assertIn("14.51M", rendered)
            self.assertIn("14.17M", rendered)
            self.assertIn("311.8K", rendered)
            self.assertIn("15M", rendered)
            self.assertIn("模型调用", rendered)
            self.assertIn("工具 4", rendered)
            self.assertNotIn("万", rendered)

            # Press U to switch to exact numbers.
            board.handle_key(ord("u"), 6)
            board.render(6.5)
            exact_rendered = "\n".join(win.lines())
            self.assertIn("[精确]", exact_rendered)
            self.assertIn("14,509,447", exact_rendered)
            self.assertIn("14,172,438", exact_rendered)
            self.assertIn("311,827", exact_rendered)

            # Toggle back to K/M, focus ranking, switch to tasks tab, enter task trace.
            board.handle_key(ord("u"), 7)
            board.handle_key(9, 7.1)
            board.handle_key(usage.curses.KEY_RIGHT, 7.2)
            self.assertEqual(board.breakdown, "tasks")
            board.render(7.3)
            self.assertIn("适配 Linux 外观", "\n".join(win.lines()))

            board.handle_key(10, 7.5)
            self.assertTrue(board.showing_trace())
            self.assertEqual(board.effective_focus(), "chart")
            board.render(8.0)
            trace_rendered = "\n".join(win.lines())
            self.assertIn("调用过程", trace_rendered)
            self.assertIn("子任务 · research", trace_rendered)
            self.assertIn("read_file", trace_rendered)
            self.assertIn("edit_file ×2", trace_rendered)

            # Esc exits task trace and returns to trend chart.
            board.handle_key(27, 8.5)
            self.assertFalse(board.showing_trace())
            board.render(9.0)
            self.assertIn("用量走势", "\n".join(win.lines()))

    def test_metadata_reader_retries_after_transient_database_error(self):
        session_path = self.gemini / "antigravity/brain/p1/.system_generated/logs/transcript_full.jsonl"
        self.write(session_path, self.response("2026-01-01T16:20:01Z", input_tokens=100) + "\n")
        db_path = self.gemini / "antigravity/conversation_summaries.db"
        self._write_summaries_db(db_path, [("p1", "初始标题", "", "")])

        scanner = usage.Scanner(self.gemini)
        first = scanner.scan(self.now)["reports"]["all"]["today"]
        self.assertEqual(first["tasks"][0]["name"], "初始标题")

        self._write_summaries_db(db_path, [("p1", "恢复后标题", "", "")])
        with patch.object(usage.SessionMetadataReader, "_read_database", return_value=None):
            failed = scanner.scan(self.now)["reports"]["all"]["today"]
            self.assertEqual(failed["tasks"][0]["name"], "初始标题")

        # Without any further DB writes, the next poll must retry and load the new title.
        recovered = scanner.scan(self.now)["reports"]["all"]["today"]
        self.assertEqual(recovered["tasks"][0]["name"], "恢复后标题")

    def test_cross_timezone_sorting_and_user_input_session_id(self):
        t_earlier_plus8 = usage._parse_timestamp("2026-01-02T08:05:00+08:00")
        t_later_utc = usage._parse_timestamp("2026-01-02T00:10:00Z")
        t_other_plus8 = usage._parse_timestamp("2026-01-02T08:08:00+08:00")
        today = self.now.replace(hour=0, minute=0, second=0, microsecond=0)

        entries = [
            (
                "app",
                "",
                [
                    usage.Response(t_earlier_plus8, "m1", (10, 0, 0), "s1", 1),
                    usage.Response(t_later_utc, "m1", (20, 0, 0), "s1", 2),
                    usage.Response(t_other_plus8, "m1", (50, 0, 0), "s2", 1),
                ],
                [usage.UserInput(t_earlier_plus8, "s1")],
            )
        ]
        report = usage.make_report(entries, 0, today, 1, 0)
        self.assertEqual([task["session_id"] for task in report["tasks"]], ["s1", "s2"])
        self.assertEqual([step["step_index"] for step in report["tasks"][0]["steps"]], [2, 1])
        self.assertEqual(report["tasks"][0]["user_prompts"], 1)
        self.assertEqual(report["tasks"][1]["user_prompts"], 0)

    def test_heartbeat_keeps_snapshot_fresh_and_still_expires_at_midnight(self):
        runtime = self.root / "run"
        runtime.mkdir(mode=0o700)
        with patch.dict(os.environ, {"XDG_RUNTIME_DIR": str(runtime)}):
            directory = usage.runtime_directory(create=True)
            scanner = usage.Scanner(self.gemini)
            t0 = self.now
            usage.write_snapshot(directory, scanner.scan(t0))
            hb_time = t0 + timedelta(seconds=12)
            usage.write_heartbeat(directory, self.gemini, hb_time)

            # Even past usage.json's own 15s window, the recent heartbeat keeps it fresh.
            loaded = usage.load_snapshot(self.gemini, t0 + timedelta(seconds=20))
            self.assertIsNotNone(loaded)
            self.assertEqual(loaded["generated_at"], hb_time.isoformat())

            # Past heartbeat age it expires.
            self.assertIsNone(usage.load_snapshot(self.gemini, t0 + timedelta(seconds=30)))

            # Across midnight it still expires even if a heartbeat is written right before midnight.
            before_midnight = self.now.replace(hour=23, minute=59, second=50)
            usage.write_snapshot(directory, scanner.scan(before_midnight))
            usage.write_heartbeat(directory, self.gemini, before_midnight + timedelta(seconds=8))
            self.assertIsNone(usage.load_snapshot(self.gemini, before_midnight + timedelta(seconds=12)))

    def test_current_accounts_reads_mock_daemon_and_rejects_unsafe_files(self):
        class FakeResponse:
            def __init__(self, status, body):
                self.status = status
                self._body = body

            def read(self, limit=-1):
                return self._body[:limit] if limit >= 0 else self._body

        class FakeConnection:
            def __init__(self, host, port, timeout=None):
                self.host = host
                self.port = port
                self._response = FakeResponse(404, b"")

            def request(self, method, path, body=None, headers=None):
                token = (headers or {}).get("x-codeium-csrf-token")
                if self.host != "127.0.0.1" or path != usage.ACCOUNT_PATH or method != "POST":
                    self._response = FakeResponse(404, b"")
                elif token == "good-token-1":
                    self._response = FakeResponse(200, json.dumps({"userStatus": {"name": "Alice", "email": "alice@example.test"}}).encode())
                elif token == "good-token-dup":
                    self._response = FakeResponse(200, json.dumps({"userStatus": {"name": "Alice", "email": "ALICE@example.test"}}).encode())
                elif token == "good-token-2":
                    self._response = FakeResponse(200, json.dumps({"userStatus": {"name": "Bob", "email": "bob@example.test"}}).encode())
                elif token == "oversize-token":
                    self._response = FakeResponse(200, b"{" + b" " * (usage.ACCOUNT_LIMIT + 10) + b"}")
                else:
                    self._response = FakeResponse(403, b"")

            def getresponse(self):
                return self._response

            def close(self):
                pass

        daemon_dir = self.gemini / "antigravity" / "daemon"
        daemon_dir.mkdir(parents=True, exist_ok=True)
        pid = os.getpid()

        def write_endpoint(name, token, mode=0o600):
            path = daemon_dir / name
            path.write_text(json.dumps({"pid": pid, "httpPort": 45123, "csrfToken": token}), encoding="utf-8")
            path.chmod(mode)
            return path

        valid = write_endpoint("ls_1111.json", "good-token-1", 0o600)
        write_endpoint("hub_2222.json", "good-token-dup", 0o600)
        write_endpoint("ls_3333.json", "good-token-2", 0o600)
        write_endpoint("ls_4444.json", "oversize-token", 0o600)
        # Group-writable endpoint must be rejected.
        write_endpoint("ls_5555.json", "good-token-2", 0o660)
        (daemon_dir / "ls_6666.json").symlink_to(valid)

        original_stat = Path.stat

        def fake_stat(path_self, *args, **kwargs):
            if str(path_self) == f"/proc/{pid}":
                return SimpleNamespace(st_uid=os.geteuid())
            return original_stat(path_self, *args, **kwargs)

        with patch.object(Path, "stat", fake_stat), \
                patch.object(usage.http.client, "HTTPConnection", FakeConnection):
            accounts = usage.current_accounts(self.gemini)

        self.assertEqual(accounts, [
            {"name": "Alice", "email": "ALICE@example.test"},
            {"name": "Bob", "email": "bob@example.test"},
        ])

    def test_daemon_endpoint_pid_check_on_darwin_and_linux(self):
        daemon_dir = self.gemini / "antigravity" / "daemon"
        daemon_dir.mkdir(parents=True, exist_ok=True)
        path = daemon_dir / "ls_aaaa.json"
        pid = os.getpid()
        path.write_text(json.dumps({"pid": pid, "httpPort": 45123, "csrfToken": "tok-1"}), encoding="utf-8")
        path.chmod(0o600)

        with patch.object(usage.sys, "platform", "darwin"):
            with patch.object(usage.os, "kill", return_value=None) as kill_mock:
                self.assertEqual(usage.daemon_endpoint(path), (45123, "tok-1"))
                kill_mock.assert_called_once_with(pid, 0)
            with patch.object(usage.os, "kill", side_effect=ProcessLookupError):
                self.assertIsNone(usage.daemon_endpoint(path))
            with patch.object(usage.os, "kill", side_effect=PermissionError):
                self.assertIsNone(usage.daemon_endpoint(path))

        original_stat = Path.stat

        def fake_stat_factory(uid):
            def fake_stat(path_self, *args, **kwargs):
                if str(path_self) == f"/proc/{pid}":
                    return SimpleNamespace(st_uid=uid)
                return original_stat(path_self, *args, **kwargs)
            return fake_stat

        with patch.object(usage.sys, "platform", "linux"):
            with patch.object(Path, "stat", fake_stat_factory(os.geteuid())):
                self.assertEqual(usage.daemon_endpoint(path), (45123, "tok-1"))
            with patch.object(Path, "stat", fake_stat_factory(os.geteuid() + 1)):
                self.assertIsNone(usage.daemon_endpoint(path))

    @unittest.skipIf(usage.curses is None, "curses unavailable")
    def test_dashboard_error_recovery_and_tui_edge_cases(self):
        # Create a main task with 0 user prompts in today's window plus 105 models for 3-digit rank width.
        lines = []
        for idx in range(105):
            lines.append(self.response("2026-01-01T23:30:00+08:00", f"model-{idx:03d}", input_tokens=105 - idx))
        self.write(self.app_path, "\n".join(lines) + "\n")
        self._write_summaries_db(
            self.gemini / "antigravity/conversation_summaries.db",
            [("same", "昨日提问今日续跑主任务", "", "")],
        )

        # Snapshot generated at 23:59 on Jan 1 Shanghai time.
        snap_time = datetime(2026, 1, 1, 23, 59, 0, tzinfo=ZoneInfo("Asia/Shanghai"))
        snapshot = usage.Scanner(self.gemini).scan(snap_time)
        tz = ZoneInfo("Asia/Shanghai")

        with patch.object(usage.curses, "has_colors", lambda: False), \
                patch.object(usage.curses, "doupdate", lambda: None), \
                patch.object(usage.curses, "set_escdelay", lambda _value: None, create=True):
            win = FakeWindow(26, 108)
            board = usage.Dashboard(win, self.gemini, tz, "today", "all")
            board.screen.ascii = False
            board.snapshot = snapshot
            board.retarget(0, "intro")

            # 1. Even if wall-clock just crossed midnight (00:01 Jan 2), trend bars at 23h must remain visible.
            after_midnight = datetime(2026, 1, 2, 0, 1, 0, tzinfo=tz)
            with patch.object(usage, "datetime") as mock_dt:
                mock_dt.now.return_value = after_midnight
                mock_dt.fromisoformat.side_effect = datetime.fromisoformat
                board.render(5.0)
            rendered = "\n".join(win.lines())
            self.assertIn("23时", rendered)
            self.assertNotIn("尚未到达", rendered)

            # 2. Shortening hero_text must not trigger wrap-around flash indices beyond len(hero_text).
            board.hero_text = "12.34M"
            board.flash.clear()
            board.total = usage.Tween(1500, 1500, 5.0, 0.1)
            board.hero(6, 2, 100, board.view(), 6.0, big=False)
            self.assertEqual(board.hero_text, "1.5K")
            self.assertEqual(set(board.flash.keys()), {0, 1, 2, 3, 4, 5})

            # 3. Drilled main task with 0 prompts in range must show "0 次", not "子任务".
            board.breakdown = "tasks"
            board.drill = ("tasks", "App:same")
            board.retarget(6.5, "switch")
            board.render(7.5)
            task_rendered = "\n".join(win.lines())
            self.assertIn("0 次", task_rendered)
            self.assertNotIn("用户提问          子任务", task_rendered)

            # 4. 3-digit rank indices (100+) must not collide with model names.
            board.drill = None
            board.breakdown = "models"
            board.selection = 104
            board.render(8.0)
            rank_rendered = "\n".join(win.lines())
            self.assertIn("105  model-104", rank_rendered)

            # 5. Unexpected background thread exceptions must never deadlock pending flags.
            board.pending_usage = False
            board.pending_accounts = False
            with patch.object(board.scanner, "scan", side_effect=RuntimeError("boom")), \
                    patch.object(usage, "current_accounts", side_effect=RuntimeError("boom")):
                board.request_usage(force=True)
                board.request_accounts()
                deadline = time.monotonic() + 3.0
                while (board.pending_usage or board.pending_accounts) and time.monotonic() < deadline:
                    board.update(time.monotonic())
                    time.sleep(0.02)
            self.assertFalse(board.pending_usage)
            self.assertFalse(board.pending_accounts)
            self.assertTrue(board.refresh_error)
            self.assertEqual(board.accounts, [])

    def test_cli_version_parsing_and_semver_comparison(self):
        self.assertEqual(usage.compare_versions("v1.0.0", "1.0.0"), 0)
        self.assertEqual(usage.compare_versions("1.0", "1.0.0"), 0)
        self.assertEqual(usage.compare_versions("1.0.0+build.1", "1.0.0+build.2"), 0)
        self.assertEqual(usage.compare_versions("1.0.1", "1.0.0"), 1)
        self.assertEqual(usage.compare_versions("1.10.0", "1.2.0"), 1)
        self.assertEqual(usage.compare_versions("1.2.0-beta.2", "1.2.0-beta.10"), -1)
        self.assertEqual(usage.compare_versions("1.2.0-rc.1", "1.2.0"), -1)
        self.assertEqual(usage.compare_versions("V2.0.0", "1.9.9"), 1)

        for invalid in ("", " ", "v", "1..0", "1.a.0", "1.0.0-", "1.0.0+", "abc"):
            self.assertIsNone(usage.parse_version(invalid), f"Expected None for {invalid!r}")

    def test_cli_update_trust_policy_and_release_parsing(self):
        self.assertTrue(usage.is_trusted_github_url("https://api.github.com/repos/JidaDiao/antigravity-usage-bar/releases/latest"))
        self.assertTrue(usage.is_trusted_github_url("https://github.com/JidaDiao/antigravity-usage-bar/releases/download/v1.1.0/agy-usage"))
        self.assertTrue(usage.is_trusted_github_url("https://objects.githubusercontent.com/release-asset/123"))
        self.assertFalse(usage.is_trusted_github_url("http://github.com/JidaDiao/antigravity-usage-bar"))
        self.assertFalse(usage.is_trusted_github_url("https://github.com.evil.test/agy-usage"))
        self.assertFalse(usage.is_trusted_github_url("https://notgithubusercontent.com/agy-usage"))

        # Redirect handler must refuse untrusted targets.
        handler = usage._TrustedRedirectHandler(usage.is_trusted_github_url)
        req = usage.urllib_request.Request("https://github.com/a/b")
        with self.assertRaises(usage.UpdateError) as ctx:
            handler.redirect_request(req, None, 302, "Found", {}, "https://evil.example.test/payload")
        self.assertEqual(ctx.exception.code, "untrusted_url")

        payload = {
            "tag_name": "v1.2.0",
            "name": "Antigravity Usage Bar v1.2.0",
            "html_url": "https://github.com/JidaDiao/antigravity-usage-bar/releases/tag/v1.2.0",
            "draft": False,
            "prerelease": False,
            "assets": [
                {
                    "name": "agy_usage.py",
                    "browser_download_url": "https://github.com/JidaDiao/antigravity-usage-bar/releases/download/v1.2.0/agy_usage.py",
                    "size": 1000,
                    "digest": "sha256:" + "a" * 64,
                },
                {
                    "name": "agy-usage",
                    "browser_download_url": "https://github.com/JidaDiao/antigravity-usage-bar/releases/download/v1.2.0/agy-usage",
                    "size": 2048,
                },
                {
                    "name": "agy-usage.sha256",
                    "browser_download_url": "https://github.com/JidaDiao/antigravity-usage-bar/releases/download/v1.2.0/agy-usage.sha256",
                    "size": 76,
                },
            ],
        }
        release = usage.parse_github_release(json.dumps(payload).encode())
        self.assertIsNotNone(release)
        self.assertEqual(release.version, "1.2.0")
        self.assertEqual(release.asset_name, "agy-usage")
        self.assertTrue(release.checksum_url.endswith("agy-usage.sha256"))

        # Drafts and prereleases return None.
        self.assertIsNone(usage.parse_github_release(json.dumps({**payload, "draft": True}).encode()))
        self.assertIsNone(usage.parse_github_release(json.dumps({**payload, "prerelease": True}).encode()))

        # Missing checksum must raise.
        no_sha = {
            **payload,
            "assets": [{
                "name": "agy-usage",
                "browser_download_url": "https://github.com/JidaDiao/antigravity-usage-bar/releases/download/v1.2.0/agy-usage",
                "size": 2048,
            }],
        }
        with self.assertRaises(usage.UpdateError) as ctx:
            usage.parse_github_release(json.dumps(no_sha).encode())
        self.assertEqual(ctx.exception.code, "missing_checksum")

        # SHA-256 text parsing checks filename match.
        sample_hex = "0123456789abcdef" * 4
        self.assertEqual(usage.parse_sha256_text(f"{sample_hex.upper()}  agy-usage\n", "agy-usage"), sample_hex)
        self.assertEqual(usage.parse_sha256_text(f"{sample_hex} *dist/agy-usage\n", "agy-usage"), sample_hex)
        self.assertEqual(usage.parse_sha256_text(f"  {sample_hex}  \n", "agy-usage"), sample_hex)
        with self.assertRaises(usage.UpdateError):
            usage.parse_sha256_text(f"{sample_hex}  other-file\n", "agy-usage")

    def test_cli_fetch_release_etag_ttl_and_rate_limit(self):
        cache_path = self.root / "cache" / "update_check.json"
        release_bytes = json.dumps({
            "tag_name": "v1.3.0",
            "html_url": "https://github.com/JidaDiao/antigravity-usage-bar/releases/tag/v1.3.0",
            "assets": [{
                "name": "agy-usage",
                "browser_download_url": "https://github.com/JidaDiao/antigravity-usage-bar/releases/download/v1.3.0/agy-usage",
                "size": 100,
                "digest": "sha256:" + "b" * 64,
            }],
        }).encode()
        calls = []

        def fake_http_get(url, headers=None, timeout=15, max_bytes=0, trust_check=None):
            calls.append((url, dict(headers or {})))
            if len(calls) == 1:
                return 200, {"etag": '"etag-130"'}, release_bytes
            if len(calls) == 2:
                self.assertEqual((headers or {}).get("If-None-Match"), '"etag-130"')
                return 304, {"etag": '"etag-130"'}, b""
            if len(calls) == 3:
                return 403, {"x-ratelimit-remaining": "0"}, b""
            return 404, {}, b""

        first = usage.fetch_latest_cli_release(cache_path=cache_path, http_get=fake_http_get, now_ts=1000.0)
        self.assertEqual(first.version, "1.3.0")
        self.assertEqual(len(calls), 1)

        # Within TTL window, use_ttl=True returns cached release without hitting network.
        ttl_hit = usage.fetch_latest_cli_release(cache_path=cache_path, use_ttl=True, http_get=fake_http_get, now_ts=1060.0)
        self.assertEqual(ttl_hit.version, "1.3.0")
        self.assertEqual(len(calls), 1)

        # Manual check sends If-None-Match and reuses cached payload on 304.
        not_modified = usage.fetch_latest_cli_release(cache_path=cache_path, use_ttl=False, http_get=fake_http_get, now_ts=2000.0)
        self.assertEqual(not_modified.version, "1.3.0")
        self.assertEqual(len(calls), 2)

        # Rate limit 403 raises dedicated error code.
        with self.assertRaises(usage.UpdateError) as ctx:
            usage.fetch_latest_cli_release(cache_path=cache_path, http_get=fake_http_get, now_ts=3000.0)
        self.assertEqual(ctx.exception.code, "rate_limited")

        # 404 returns None cleanly.
        self.assertIsNone(usage.fetch_latest_cli_release(cache_path=cache_path, http_get=fake_http_get, now_ts=4000.0))

    def test_cli_install_update_verifies_replaces_guards_and_restarts_service(self):
        import hashlib

        bin_dir = self.root / "bin"
        bin_dir.mkdir(mode=0o755)
        target = bin_dir / "agy-usage"
        original_script = '#!/usr/bin/env python3\nAPP_VERSION = "1.0.0"\nprint("old")\n'
        target.write_text(original_script, encoding="utf-8")
        target.chmod(0o755)

        new_script_bytes = b'#!/usr/bin/env python3\nAPP_VERSION = "1.1.0"\nprint("new")\n'
        good_sha = hashlib.sha256(new_script_bytes).hexdigest()
        release_json = json.dumps({
            "tag_name": "v1.1.0",
            "html_url": "https://github.com/JidaDiao/antigravity-usage-bar/releases/tag/v1.1.0",
            "assets": [
                {
                    "name": "agy-usage",
                    "browser_download_url": "https://github.com/JidaDiao/antigravity-usage-bar/releases/download/v1.1.0/agy-usage",
                    "size": len(new_script_bytes),
                },
                {
                    "name": "agy-usage.sha256",
                    "browser_download_url": "https://github.com/JidaDiao/antigravity-usage-bar/releases/download/v1.1.0/agy-usage.sha256",
                    "size": 80,
                },
            ],
        }).encode()

        cache_path = self.root / "cache" / "update.json"
        served = {"script": new_script_bytes, "sha": f"{good_sha}  agy-usage\n".encode()}

        def fake_http_get(url, headers=None, timeout=15, max_bytes=0, trust_check=None):
            if url.endswith("/releases/latest"):
                return 200, {}, release_json
            if url.endswith(".sha256"):
                return 200, {}, served["sha"]
            if url.endswith("/agy-usage"):
                return 200, {}, served["script"]
            return 404, {}, b""

        # 1. Tampered script (checksum mismatch) must fail without modifying target.
        served["script"] = new_script_bytes + b"# tampered\n"
        with self.assertRaises(usage.UpdateError) as ctx:
            usage.install_cli_update(
                target_path=target,
                current_version="1.0.0",
                cache_path=cache_path,
                http_get=fake_http_get,
                restart_fn=lambda: "restarted",
            )
        self.assertEqual(ctx.exception.code, "checksum_mismatch")
        self.assertEqual(target.read_text(encoding="utf-8"), original_script)

        # 2. Syntax error with matching SHA must still be rejected before writing.
        bad_syntax = b'#!/usr/bin/env python3\nAPP_VERSION = "1.1.0"\ndef broken(:\n'
        served["script"] = bad_syntax
        served["sha"] = f"{hashlib.sha256(bad_syntax).hexdigest()}  agy-usage\n".encode()
        with self.assertRaises(usage.UpdateError) as ctx:
            usage.install_cli_update(
                target_path=target,
                current_version="1.0.0",
                cache_path=cache_path,
                http_get=fake_http_get,
                restart_fn=lambda: "restarted",
            )
        self.assertEqual(ctx.exception.code, "invalid_script")
        self.assertEqual(target.read_text(encoding="utf-8"), original_script)

        # 3. Version mismatch between APP_VERSION and release tag must be rejected.
        wrong_ver = b'#!/usr/bin/env python3\nAPP_VERSION = "1.0.9"\nprint("wrong")\n'
        served["script"] = wrong_ver
        served["sha"] = f"{hashlib.sha256(wrong_ver).hexdigest()}  agy-usage\n".encode()
        with self.assertRaises(usage.UpdateError) as ctx:
            usage.install_cli_update(
                target_path=target,
                current_version="1.0.0",
                cache_path=cache_path,
                http_get=fake_http_get,
                restart_fn=lambda: "restarted",
            )
        self.assertEqual(ctx.exception.code, "version_mismatch")
        self.assertEqual(target.read_text(encoding="utf-8"), original_script)

        # 4. Valid update atomically replaces target, preserves +x permission, and restarts service.
        served["script"] = new_script_bytes
        served["sha"] = f"{good_sha}  agy-usage\n".encode()
        restarted = []
        result = usage.install_cli_update(
            target_path=target,
            current_version="1.0.0",
            cache_path=cache_path,
            http_get=fake_http_get,
            restart_fn=lambda: (restarted.append(True) or "restarted"),
        )
        self.assertEqual(result["status"], "updated")
        self.assertEqual(result["version"], "1.1.0")
        self.assertEqual(result["service_status"], "restarted")
        self.assertEqual(restarted, [True])
        self.assertEqual(target.read_bytes(), new_script_bytes)
        self.assertTrue(os.access(target, os.X_OK))

        # 5. Git checkout guard prevents overwriting Linux/agy_usage.py unless force=True.
        repo_dir = self.root / "repo"
        (repo_dir / ".git").mkdir(parents=True)
        git_script = repo_dir / "Linux" / "agy_usage.py"
        git_script.parent.mkdir(parents=True)
        git_script.write_text(original_script, encoding="utf-8")
        with self.assertRaises(usage.UpdateError) as ctx:
            usage.install_cli_update(
                target_path=git_script,
                current_version="1.0.0",
                cache_path=cache_path,
                http_get=fake_http_get,
            )
        self.assertEqual(ctx.exception.code, "git_checkout")
        self.assertEqual(git_script.read_text(encoding="utf-8"), original_script)

        # 6. CLI --version prints APP_VERSION cleanly.
        version_out = subprocess.check_output(
            [sys.executable, "-B", usage.__file__, "--version"], text=True
        ).strip()
        self.assertEqual(version_out, f"agy-usage {usage.APP_VERSION}")

    @unittest.skipIf(usage.curses is None, "curses unavailable")
    def test_dashboard_tui_update_badge_and_key_v(self):
        self.write(self.app_path, self.response(self.now.isoformat(), "gemini-4-neon", input_tokens=5000) + "\n")
        snapshot = usage.Scanner(self.gemini).scan(self.now)
        tz = ZoneInfo("Asia/Shanghai")
        release_payload = {
            "tag_name": "v9.9.0",
            "name": "Antigravity Usage Bar v9.9.0",
            "html_url": "https://github.com/JidaDiao/antigravity-usage-bar/releases/tag/v9.9.0",
            "assets": [{
                "name": "agy-usage",
                "browser_download_url": "https://github.com/JidaDiao/antigravity-usage-bar/releases/download/v9.9.0/agy-usage",
                "size": 102400,
                "digest": "sha256:" + "e" * 64,
            }],
        }
        usage._save_update_cache({
            "checked_at": time.time(),
            "etag": '"etag-990"',
            "payload": json.dumps(release_payload),
        })

        with patch.object(usage.curses, "has_colors", lambda: False), \
                patch.object(usage.curses, "doupdate", lambda: None), \
                patch.object(usage.curses, "set_escdelay", lambda _value: None, create=True):
            # 1. Dashboard synchronously warms up cached update on frame 0 without network calls.
            win = FakeWindow(26, 108)
            board = usage.Dashboard(win, self.gemini, tz, "today", "all")
            board.screen.ascii = False
            board.auto_update_started = True
            board.snapshot = snapshot
            board.accounts = [{"name": "Alice", "email": "alice@example.com"}]
            self.assertEqual(board.update_state, "available")
            self.assertEqual(board.update_release.version, "9.9.0")
            board.retarget(0, "intro")
            board.render(5.0)
            lines = win.lines()
            self.assertIn("发现新版本 v9.9.0", lines[2])
            self.assertIn("按 V 立即更新", lines[2])
            self.assertTrue(lines[-1].lstrip().startswith("V 立即更新"))

            # 2. Pressing Esc dismisses dedicated banner and preserves fallback badge on account line.
            board.handle_key(27, 5.5)
            self.assertTrue(board.update_banner_dismissed)
            board.render(5.6)
            lines_dismissed = win.lines()
            self.assertIn("v9.9.0 · 按 V 更新", lines_dismissed[1])
            self.assertNotIn("发现新版本 v9.9.0", "\n".join(lines_dismissed))

            # 3. Install failure shows sticky error banner; pressing V retries and completes update.
            with patch.object(usage, "install_cli_update", side_effect=usage.UpdateError("网络超时", code="network")):
                board.handle_key(ord("v"), 6.0)
                deadline = time.monotonic() + 3.0
                while board.pending_update and time.monotonic() < deadline:
                    board.update(time.monotonic())
                    time.sleep(0.02)
            self.assertEqual(board.update_state, "error")
            board.render(100.0)
            self.assertIn("更新失败：网络超时", "\n".join(win.lines()))

            with patch.object(usage, "install_cli_update", return_value={
                "status": "updated",
                "version": "9.9.0",
                "target": "/tmp/fake-agy-usage",
                "service_status": "not_applicable",
            }):
                board.handle_key(ord("v"), 101.0)
                deadline = time.monotonic() + 3.0
                while board.pending_update and time.monotonic() < deadline:
                    board.update(time.monotonic())
                    time.sleep(0.02)
            self.assertEqual(board.update_state, "updated")
            self.assertEqual(board.relaunch_target, "/tmp/fake-agy-usage")

            # 4. Narrow 40-col terminal preserves account names AND renders dedicated compact update banner.
            narrow = FakeWindow(18, 40)
            board2 = usage.Dashboard(narrow, self.gemini, tz, "today", "all")
            board2.screen.ascii = False
            board2.auto_update_started = True
            board2.snapshot = snapshot
            board2.accounts = [
                {"name": "Alice", "email": "alice@example.com"},
                {"name": "Bob", "email": "bob@example.com"},
            ]
            board2.retarget(0, "intro")
            board2.render(5.0)
            narrow_lines = narrow.lines()
            self.assertIn("Alice   ● Bob", narrow_lines[1])
            self.assertIn("v9.9.0", narrow_lines[2])
            self.assertIn("[V 更新]", narrow_lines[2])

            # 5. Tiny terminal (<40 cols) still surfaces update shortcut.
            tiny = FakeWindow(10, 36)
            board3 = usage.Dashboard(tiny, self.gemini, tz, "today", "all")
            board3.screen.ascii = False
            board3.auto_update_started = True
            board3.snapshot = snapshot
            board3.render(5.0)
            self.assertIn("v9.9.0 · 按 V 更新", tiny.lines()[2])

    def test_rolling_24h_range_scanner_cache_invalidation_and_tui_switch(self):
        tz = ZoneInfo("Asia/Shanghai")
        now = datetime(2026, 4, 10, 8, 25, 0, tzinfo=tz)
        log = self.gemini / "antigravity" / "brain" / "sess-24h" / ".system_generated" / "logs" / "transcript_full.jsonl"
        self.write(log, "\n".join([
            json.dumps({
                "type": "PLANNER_RESPONSE",
                "created_at": "2026-04-09T08:59:59+08:00",  # excluded (24h+ ago)
                "model": "gemini-2.5-pro",
                "input_tokens": 500, "output_tokens": 0, "cache_read_tokens": 0,
            }),
            json.dumps({
                "type": "PLANNER_RESPONSE",
                "created_at": "2026-04-09T09:10:00+08:00",  # oldest included slot (index 0)
                "model": "gemini-2.5-pro",
                "input_tokens": 100, "output_tokens": 0, "cache_read_tokens": 0,
            }),
            json.dumps({
                "type": "PLANNER_RESPONSE",
                "created_at": "2026-04-10T08:10:00+08:00",  # current hour (index 23)
                "model": "gemini-2.5-pro",
                "input_tokens": 250, "output_tokens": 0, "cache_read_tokens": 0,
            }),
        ]) + "\n")

        scanner = usage.Scanner(self.gemini)
        snap = scanner.scan(now)
        report_24h = snap["reports"]["all"]["24h"]
        self.assertEqual(report_24h["overall"]["total_tokens"], 350)
        self.assertEqual(len(report_24h["trend"]["values"]), 24)
        self.assertEqual(report_24h["trend"]["values"][0], 100)
        self.assertEqual(report_24h["trend"]["values"][-1], 250)

        # Crossing an hour boundary without file changes must rebuild scanner reports.
        snap_same_hour = scanner.scan(now + timedelta(minutes=10))
        self.assertFalse(scanner.last_changed)
        self.assertEqual(snap_same_hour["reports"]["all"]["24h"]["overall"]["total_tokens"], 350)

        snap_next_hour = scanner.scan(now + timedelta(hours=1))
        self.assertTrue(scanner.last_changed)
        self.assertEqual(snap_next_hour["reports"]["all"]["24h"]["overall"]["total_tokens"], 250)

        # Snapshot cache expires on hour boundary.
        runtime = self.root / "run-24h"
        runtime.mkdir(mode=0o700)
        with patch.dict(os.environ, {"XDG_RUNTIME_DIR": str(runtime)}):
            directory = usage.runtime_directory(create=True)
            t0 = now.replace(minute=59, second=55)
            usage.write_snapshot(directory, scanner.scan(t0))
            self.assertIsNotNone(usage.load_snapshot(self.gemini, t0 + timedelta(seconds=3)))
            self.assertIsNone(usage.load_snapshot(self.gemini, t0 + timedelta(seconds=10)))

        # TUI switches to 24h via '3' key and renders cleanly on wide and narrow windows.
        with patch.object(usage.curses, "has_colors", lambda: False), \
                patch.object(usage.curses, "doupdate", lambda: None), \
                patch.object(usage.curses, "set_escdelay", lambda _value: None, create=True):
            win = FakeWindow(26, 108)
            board = usage.Dashboard(win, self.gemini, tz, "today", "all")
            board.screen.ascii = False
            board.auto_update_started = True
            board.snapshot = snap
            board.accounts = [{"name": "Alice", "email": "alice@example.com"}]
            board.retarget(0, "intro")
            board.handle_key(ord("3"), 1.0)
            self.assertEqual(board.range, "24h")
            board.render(5.0)
            rendered = "\n".join(win.lines())
            self.assertIn("近 24h", rendered)
            self.assertIn("每小时", rendered)

            narrow = FakeWindow(20, 40)
            board_narrow = usage.Dashboard(narrow, self.gemini, tz, "24h", "all")
            board_narrow.screen.ascii = False
            board_narrow.auto_update_started = True
            board_narrow.snapshot = snap
            board_narrow.retarget(0, "intro")
            board_narrow.render(5.0)
            self.assertIn("近 24h", narrow.lines()[4])
            self.assertIn("CLI", narrow.lines()[4])


class TtyOutput(io.StringIO):
    def isatty(self):
        return True



class CycleTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.gemini = self.root / ".gemini"
        self.tz = ZoneInfo("Asia/Shanghai")
        self.now = datetime(2026, 12, 25, 17, 0, 20, tzinfo=self.tz)
        self.start = self.now - timedelta(days=3, seconds=3)
        self.reset = self.start + timedelta(days=7)
        env = patch.dict(os.environ, {"HOME": str(self.root), "TERM": "xterm-256color",
                                      "AGY_NO_UPDATE_CHECK": "1", "XDG_RUNTIME_DIR": str(self.root)}, clear=True)
        env.start()
        self.addCleanup(env.stop)
        self.config = dict(usage.default_remote_sync_config("dev-one"), enabled=True, token="secret-token",
                           endpoint_url="https://panel.example/prefix/api/v1/usage/push")
        usage.save_remote_sync_config(self.config)
        self.gem = {"family": "gemini", "cycle_start": self.start.isoformat(), "cycle_state": "active",
                    "reset_time": self.reset.isoformat(), "remaining_fraction": .9475,
                    "cycle_tokens": 105000, "cycle_api_cost_usd": .34,
                    "estimated_full_week_tokens": 2000000, "estimated_full_week_api_cost_usd": 6.41}
        self.claude = {"family": "claude_gpt", "cycle_start": (self.now - timedelta(hours=1)).isoformat(),
                       "cycle_state": "reset_idle", "remaining_fraction": 1, "reset_time": None,
                       "previous_cycle": {"cycle_tokens": 720000, "cycle_api_cost_usd": 3.83}}
        self.pool = {"pool_id": 9, "pool_name": "家庭主池", "cycle_total_tokens": 105000, "cycle_api_cost_usd": .34,
                     "buckets": [self.gem, self.claude], "observed_at": self.now.isoformat(),
                     "participants": [{"user_name": "小明", "user_id": 1, "cycle_tokens": 105000, "share_of_used": 1,
                                       "cycle_api_cost_usd": .34, "by_family": {
                                           "gemini": {"tokens": 105000, "api_cost_usd": .34, "share_of_used": 1,
                                                      "share_of_quota": .0525}}}]}
        self.summary = {"ok": True, "schema_version": 1, "device_id": "dev-one", "generated_at": self.now.isoformat(),
                        "default_pool_id": 9, "pools": [{"pool_id": 2, "pool_name": "副池"}, self.pool]}

    def cli(self, *args, status=0):
        with patch.object(sys, "argv", ["agy-usage", *args]), patch.object(sys, "stdout", io.StringIO()) as out, \
                patch.object(sys, "stderr", io.StringIO()) as err, patch.object(usage, "datetime", wraps=datetime) as dt:
            dt.now.return_value = self.now
            code = usage._main_impl()
            self.assertEqual(code, status, err.getvalue())
            return out.getvalue() or err.getvalue()

    def write_log(self, events, app=True):
        folder = "antigravity" if app else "antigravity-cli"
        path = self.gemini / folder / "brain/s1/.system_generated/logs" / usage.TRANSCRIPT
        UsageTests.write(path, "".join(UsageTests.response(t.isoformat(), model, input_tokens=n) + "\n"
                                        for t, model, n in events))

    def test_remote_cycle_inclusive_boundaries_idle_and_reports(self):
        usage.save_cycle_summary(self.gemini, self.config, self.summary)
        self.write_log([(self.start - timedelta(seconds=1), "Gemini", 999),
                        (self.start, "Gemini", 10), (self.now, "MODEL_ARGON", 20),
                        (self.now + timedelta(seconds=1), "Gemini", 999),
                        (self.now, "claude", 1234), (self.now, "gpt-5", 1234)])
        self.write_log([(self.now, "Gemini", 5)], app=False)
        with patch.object(usage, "current_accounts", side_effect=AssertionError("remote wins")):
            report = json.loads(self.cli("--range", "cycle", "--json"))
            text = self.cli("--range", "cycle", "--plain")
        self.assertEqual(report["overall"]["total_tokens"], 35)
        self.assertEqual(sum(t["total_tokens"] for t in report["tasks"]), 35)
        self.assertEqual(sum(s["total_tokens"] for s in report["sources"]), 35)
        cycle = report["cycle"]
        self.assertEqual(cycle["pool_id"], 9)
        self.assertEqual(cycle["windows"]["gemini"]["start"], self.start.isoformat())
        self.assertEqual(cycle["windows"]["gemini"]["end"], self.now.isoformat())
        self.assertIsNone(cycle["windows"]["claude_gpt"]["end"])
        self.assertIsNone(cycle["overall_used_fraction"])
        self.assertIsNone(cycle["participants"][0]["share_of_weekly_quota"])
        self.assertEqual(cycle["participants"][0]["by_family"]["gemini"]["share_of_quota"], .0525)
        self.assertEqual(cycle["buckets"][1]["cycle_tokens"], 0)
        self.assertEqual(cycle["buckets"][1]["previous_cycle"]["cycle_tokens"], 720000)
        for value in ("家庭主池", "Gemini", "5.25%", "Claude/GPT", "已刷新 · 暂未消耗", "上期实耗",
                      "满周估 ≈", "≈ $6.41", "小明", "占整周 5.25%", "本机 · 本期", "总 Token  35"):
            self.assertIn(value, text)
        self.assertNotIn("2.62%", text)
        self.assertEqual(json.loads(self.cli("--range", "cycle", "--json", "--source", "app"))
                         ["overall"]["total_tokens"], 30)

    def test_exhausted_cutoff_and_missing_family_calendar(self):
        stop = self.now - timedelta(seconds=2)
        self.claude.update(cycle_state="exhausted", remaining_fraction=0, exhausted_at=stop.isoformat(),
                           cycle_tokens=3000, cycle_api_cost_usd=1.23)
        usage.save_cycle_summary(self.gemini, self.config, self.summary)
        monday = datetime(2026, 12, 21, tzinfo=self.tz)
        self.write_log([(stop, "MODEL_3P", 30), (stop + timedelta(seconds=1), "o3", 999),
                        (self.now, "Gemini", 2), (monday, None, 5), (monday - timedelta(seconds=1), None, 999)])
        report = json.loads(self.cli("--range", "cycle", "--json"))
        self.assertEqual(report["overall"]["total_tokens"], 37)
        b = report["cycle"]["buckets"][1]
        self.assertTrue(b["is_exhausted"])
        self.assertEqual(b["estimated_full_week_tokens"], 3000)
        self.assertEqual(b["estimated_full_week_api_cost_usd"], 1.23)
        self.assertEqual(report["cycle"]["windows"]["claude_gpt"]["end"], stop.isoformat())
        self.assertEqual(report["cycle"]["windows"]["other"]["start"], monday.isoformat())
        self.assertIn("已用完 · 实耗 3K · $1.23", self.cli("--range", "cycle", "--plain"))

    def test_explicit_calendar_week_preserves_usage_despite_expired_quota(self):
        self.gem.update(cycle_state="calendar_week", is_expired=True, remaining_fraction=1.0, reset_time=None)
        pool = usage.normalize_cycle_summary(self.summary, self.now)["pools"][1]
        bucket = pool["buckets"][0]
        self.assertEqual(bucket["cycle_state"], "calendar_week")
        self.assertEqual(bucket["cycle_start"], usage._week_start(self.now).isoformat())
        self.assertEqual(bucket["cycle_tokens"], 105000)
        self.assertEqual(pool["cycle_total_tokens"], 105000)
        self.assertEqual(pool["participants"][0]["cycle_tokens"], 105000)

    def test_legacy_segments_no_false_average_and_projection_at_reset(self):
        self.gem.pop("cycle_state")
        self.gem.pop("estimated_full_week_tokens")
        self.gem["segments"] = [{"user_id": 1, **self.pool["participants"][0].pop("by_family")["gemini"]}]
        self.pool.update(overall_used_fraction=.02625, overall_remaining_fraction=.97375)
        self.pool["participants"][0]["share_of_weekly_quota"] = .02625
        self.claude.pop("cycle_state")
        self.claude.update(remaining_fraction=.9999, cycle_source="calendar_week")
        current = usage.normalize_cycle_summary(self.summary, self.now)["pools"][1]
        self.assertIsNone(current["overall_remaining_fraction"])
        self.assertEqual(current["participants"][0]["by_family"]["gemini"]["share_of_quota"], .0525)
        self.assertEqual(current["buckets"][0]["estimated_full_week_tokens"], 2000000)
        self.assertEqual([b["cycle_state"] for b in current["buckets"]], ["active", "reset_idle"])
        self.gem["cycle_state"] = "active"
        projected = usage.normalize_cycle_summary(self.summary, self.reset)["pools"][1]
        self.assertEqual(projected["cycle_total_tokens"], 0)
        self.assertEqual(projected["cycle_api_cost_usd"], 0)
        self.assertEqual(projected["participants"][0]["share_of_used"], 0)
        self.assertEqual(projected["participants"][0]["by_family"]["gemini"]["tokens"], 0)
        bucket = projected["buckets"][0]
        self.assertEqual(bucket["cycle_start"], self.reset.isoformat())
        self.assertEqual(bucket["previous_cycle"]["cycle_tokens"], 105000)
        self.assertIsNone(bucket["estimated_full_week_tokens"])
        self.assertEqual(self.gem["cycle_tokens"], 105000)

    def test_local_quota_exhaustion_survives_restart_and_calendar_fallback(self):
        quota = {"observed_at": self.now.isoformat(), "buckets": [
            {"label": "Gemini", "window": "weekly", "remaining_fraction": .96, "reset_time": self.reset.isoformat()},
            {"label": "3p", "window": "weekly", "remaining_fraction": 0, "reset_time": self.reset.isoformat()},
            {"label": "Gemini", "window": "daily", "remaining_fraction": 0}]}
        accounts = [{"email": "local@example.invalid", "quota": quota}]
        self.write_log([(self.now, "Gemini", 1000000), (self.now, "Claude", 2000000),
                        (self.now + timedelta(seconds=1), "GPT", 9000000)])
        with patch.object(usage, "current_accounts", return_value=accounts):
            report = json.loads(self.cli("--range", "cycle", "--json"))
            self.assertEqual(report["cycle"]["source"], "local")
            gem, claude = report["cycle"]["buckets"]
            self.assertTrue(gem["low_confidence"])
            self.assertEqual(gem["estimated_full_week_api_cost_usd"], 31.25)
            self.assertEqual(claude["cycle_api_cost_usd"], 6)
            self.assertEqual(claude["exhausted_at"], self.now.isoformat())
            self.now += timedelta(minutes=1)
            quota["observed_at"] = self.now.isoformat()
            later = json.loads(self.cli("--range", "cycle", "--json"))
            self.assertEqual(later["overall"]["total_tokens"], 3000000)
            quota["buckets"][1].update(remaining_fraction=.9999, reset_time=None)
            idle = json.loads(self.cli("--range", "cycle", "--json"))
            self.assertEqual(idle["overall"]["total_tokens"], 1000000)
        self.assertNotIn("local@example", (self.gemini / "antigravity-usage/cycle-observations.json").read_text())
        fallback = json.loads(self.cli("--range", "cycle", "--json"))
        self.assertEqual(fallback["cycle"]["source"], "calendar_week")
        self.assertEqual(fallback["overall"]["total_tokens"], 12000000)


    def test_sync_cycle_get_cache_refresh_error_and_credentials(self):
        requests = []

        def get(request, timeout):
            requests.append(request)
            self.assertEqual(timeout, usage.REMOTE_SYNC_TIMEOUT)
            return CycleResponse(self.summary)

        url = usage.cycle_summary_url_from_push(self.config["endpoint_url"] + "/?a=b&device_id=old#x", "dev+1")
        self.assertEqual(url, "https://panel.example/prefix/api/v1/cycle/summary?a=b&device_id=dev%2B1")
        with patch.object(usage.urllib_request, "build_opener", return_value=SimpleNamespace(open=get)):
            self.assertEqual(json.loads(self.cli("sync", "cycle", "--json"))["default_pool_id"], 9)
            self.assertIn("家庭主池", self.cli("sync", "cycle"))
            self.assertEqual(len(requests), 1)
            self.cli("sync", "cycle", "--refresh", "--json")
        self.assertEqual(len(requests), 2)
        request = requests[0]
        self.assertEqual(request.get_method(), "GET")
        self.assertEqual(request.full_url, "https://panel.example/prefix/api/v1/cycle/summary?device_id=dev-one")
        self.assertEqual(request.get_header("X-device-id"), "dev-one")
        self.assertEqual(request.get_header("Authorization"), "Bearer secret-token")
        cache = self.gemini / "antigravity-usage/cycle-summary.json"
        self.assertEqual(cache.stat().st_mode & 0o777, 0o600)
        self.assertNotIn("secret-token", cache.read_text())
        previous = cache.read_bytes()
        with patch.object(usage, "fetch_cycle_summary", side_effect=usage.RemoteSyncError("网络不可用")):
            error = json.loads(self.cli("sync", "cycle", "--refresh", "--json", status=1))
            self.assertFalse(error["ok"])
            self.assertIn("网络不可用", error["error"])
            self.assertEqual(cache.read_bytes(), previous)
            self.assertIn("家庭主池", self.cli("sync", "cycle"))
        for field in ("endpoint_url", "token", "device_id"):
            changed = dict(self.config, **{field: "other"})
            self.assertIsNone(usage.load_cycle_summary(self.gemini, changed))
        with patch.dict(os.environ, {"AGY_SYNC_ENABLED": "0"}):
            self.assertIn("未开启", self.cli("sync", "cycle", status=1))
            self.assertEqual(json.loads(self.cli("--range", "cycle", "--json"))["cycle"]["source"], "calendar_week")
        with patch.object(usage.os, "replace", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                usage.save_cycle_summary(self.gemini, self.config, self.summary)
        self.assertEqual(cache.read_bytes(), previous)
        self.assertFalse(list(cache.parent.glob("*.tmp")))
        cache.write_text("{")
        self.assertIsNone(usage.load_cycle_summary(self.gemini, self.config))

    def test_sync_cycle_rejects_invalid_data_and_late_response(self):
        def fetch(response):
            opener = SimpleNamespace(open=lambda request, timeout: response)
            return usage.fetch_cycle_summary(self.config["endpoint_url"], "dev-one", "secret-token", opener)

        for data in ({"ok": False}, {"pools": [None]}, {"pools": [], "device_id": "dev-other"},
                     {"pools": [{"buckets": "invalid"}]}, {"pools": [], "schema_version": 2}):
            with self.assertRaises(usage.RemoteSyncError):
                fetch(CycleResponse(data))
        for code in (302, 401, 403, 429):
            response = CycleResponse()
            response.status = code
            with self.assertRaises(usage.RemoteSyncError) as error:
                fetch(response)
            self.assertEqual(error.exception.status_code, code)
            self.assertEqual(error.exception.is_auth_error, code in (401, 403))
        with patch.object(usage.urllib_request, "build_opener") as build:
            build.return_value.open.side_effect = TimeoutError("secret-token")
            message = self.cli("sync", "cycle", "--refresh", status=1)
            self.assertIn("网络连接", message)
            self.assertNotIn("secret-token", message)
        usage.save_cycle_summary(self.gemini, self.config, self.summary)
        late = dict(self.summary, generated_at=self.start.isoformat(), pools=[])
        usage.save_cycle_summary(self.gemini, self.config, late)
        self.assertEqual(usage.load_cycle_summary(self.gemini, self.config), self.summary)

    def test_unconfigured_sync_and_symlink_cache_directory(self):
        with patch.dict(os.environ, {"XDG_CONFIG_HOME": str(self.root / "empty")}), \
                patch.object(usage, "fetch_cycle_summary") as fetch:
            result = json.loads(self.cli("sync", "cycle", "--json", status=1))
            self.assertFalse(result["ok"])
            self.assertIn("未配置", result["error"])
            fetch.assert_not_called()
        elsewhere = self.root / "elsewhere"
        elsewhere.mkdir()
        self.gemini.mkdir()
        usage.cycle_summary_path(self.gemini).parent.symlink_to(elsewhere, target_is_directory=True)
        with self.assertRaises(OSError):
            usage.save_cycle_summary(self.gemini, self.config, self.summary)
        self.assertEqual(list(elsewhere.iterdir()), [])
        self.assertIsNone(usage.load_cycle_summary(self.gemini, self.config))

    def test_worker_fetch_after_push_throttle_and_failure_isolation(self):
        requests = []
        stopped = usage.Event()

        def request(req, timeout):
            requests.append(req.get_method())
            if req.get_method() == "POST":
                return CycleResponse({"ok": True})
            return CycleResponse(self.summary)

        worker = usage.RemoteSyncWorker(self.gemini, self.tz, stopped, opener=SimpleNamespace(open=request))
        worker.update_cache({}, 0)
        with patch.object(usage, "current_accounts", return_value=[]):
            worker.start()
            try:
                deadline = time.monotonic() + 3
                while not usage.load_cycle_summary(self.gemini, self.config) and time.monotonic() < deadline:
                    time.sleep(.01)
            finally:
                stopped.set()
                worker.join(timeout=3)
        self.assertFalse(worker.is_alive())
        self.assertEqual(requests, ["POST", "GET"])
        self.assertEqual(usage.load_remote_sync_state()["status"], "ok")
        worker = usage.RemoteSyncWorker(self.gemini, self.tz, usage.Event())
        with patch.object(usage, "fetch_cycle_summary", side_effect=usage.RemoteSyncError("offline")) as get, \
                patch.object(sys, "stderr", io.StringIO()):
            worker._refresh_cycle(self.config, 100)
            worker._refresh_cycle(self.config, 101)
            self.assertEqual(get.call_count, 1)
            worker._refresh_cycle(self.config, 100 + usage.CYCLE_REFRESH_INTERVAL)
            self.assertEqual(get.call_count, 2)
        self.assertEqual(usage.load_cycle_summary(self.gemini, self.config), self.summary)

    def test_192_complete_hours_for_usage_and_prompts(self):
        self.assertEqual(usage.REMOTE_SYNC_HOURLY_WINDOW_HOURS, 192)
        hour = self.now.replace(minute=0, second=0)
        times = [hour - timedelta(hours=h) for h in range(192)]
        times += [times[-1] - timedelta(seconds=1), hour + timedelta(hours=1)]
        responses = [usage.Response(t, "Gemini", (5, 0, 0)) for t in times]
        inputs = [usage.UserInput(t) for t in times]
        data = usage.build_remote_usage({("x", "app", "s"): (1, (responses, inputs))}, 0, self.now, self.tz)
        payload = usage.build_remote_sync_payload(self.config, data, self.tz, live_accounts=[], now=self.now)
        self.assertEqual(payload["schema_version"], 1)
        buckets = payload["usage"]["buckets"]
        self.assertEqual(buckets["hourly_window_hours"], 192)
        expected = [t.isoformat() for t in reversed(times[:192])]
        for name in ("hourly", "hourly_prompts"):
            self.assertEqual([b["bucket_start"] for b in buckets[name]], expected)

    def test_defaults_interactive_plain_json_and_fallback(self):
        self.write_log([(self.now, "Gemini", 10), (self.now - timedelta(days=1), "Gemini", 90)])
        with patch.object(usage, "show_dashboard", return_value=True) as show, \
                patch.object(sys.stdin, "isatty", return_value=True), patch.object(io, "StringIO", TtyOutput):
            for enabled, default in (("0", "today"), ("1", "cycle")):
                with patch.dict(os.environ, {"AGY_SYNC_ENABLED": enabled}):
                    self.cli()
                    self.assertEqual(show.call_args.args[2], default)
                    self.cli("--range", "30d")
                    self.assertEqual(show.call_args.args[2], "30d")
                    show.reset_mock()
                    self.assertIn("· today ·", self.cli("--plain"))
                    result = json.loads(self.cli("--json"))
                    self.assertNotIn("cycle", result)
                    self.assertEqual(result["overall"]["total_tokens"], 10)
                    self.assertEqual(json.loads(self.cli("--range", "all", "--json"))["overall"]["total_tokens"], 100)
                    show.assert_not_called()
            show.return_value = False
            self.assertIn("· today ·", self.cli())

    @unittest.skipIf(usage.curses is None, "curses unavailable")
    def test_tui_range_keys_widths_bars_and_top_three(self):
        self.pool["participants"] = [{"user_name": name, "cycle_tokens": n, "share_of_used": n / 100}
                                     for name, n in (("第四", 10), ("小明", 40), ("Alice", 30), ("Bob", 20))]
        usage.save_cycle_summary(self.gemini, self.config, self.summary)
        self.write_log([(self.now, "Gemini", 35)])
        snapshot = usage.Scanner(self.gemini).scan(self.now, cycle=usage.cycle_for_report(self.gemini, self.now))
        with patch.object(usage.curses, "has_colors", return_value=False), \
                patch.object(usage.curses, "doupdate"), patch.object(usage.curses, "set_escdelay", create=True):
            for rows, columns in ((30, 120), (24, 80), (18, 40)):
                win = FakeWindow(rows, columns)
                board = usage.Dashboard(win, self.gemini, self.tz, "today", "all")
                board.snapshot = snapshot
                board.screen.ascii = False
                board.retarget(0, "intro")
                for i, name in enumerate(("cycle", "today", "24h", "7d", "30d", "all"), 1):
                    board.handle_key(ord(str(i)), i)
                    self.assertEqual(board.range, name)
                board.handle_key(ord("1"), 7)
                board.render(9)
                text = "\n".join(win.lines())
                self.assertTrue(all(usage.cells(line) < columns for line in win.lines()))
                for value in ("Gemini", "Claude/GPT", "5.25%", "已刷新", "Q 退出"):
                    self.assertIn(value, text)
                if columns >= 80:
                    for value in ("1 本期", "6 全部", "1-6", "后刷新", "满周估 ≈", "12-22 17:00", "12-25 16:00",
                                  "成员 Top3", "小明 40.0%", "Alice 30.0%", "Bob 20.0%", "本机 · 本期", "Token 排行"):
                        self.assertIn(value, text)
                    self.assertNotIn("第四", text)
                    self.assertEqual(text.count("] 已用"), 2)

    def test_snapshot_version_and_clock_rollover_without_log_changes(self):
        scanner = usage.Scanner(self.gemini)
        self.gem["reset_time"] = (self.now + timedelta(seconds=2)).isoformat()
        usage.save_cycle_summary(self.gemini, self.config, self.summary)
        self.write_log([(self.now, "Gemini", 10), (self.now + timedelta(seconds=1), "Gemini", 5)])
        for offset, expected in enumerate((10, 15, 0)):
            current = self.now + timedelta(seconds=offset)
            cycle = usage.cycle_for_report(self.gemini, current)
            snapshot = scanner.scan(current, cycle=cycle)
            report = snapshot["reports"]["all"]["cycle"]
            self.assertEqual(report["overall"]["total_tokens"], expected)
            self.assertEqual(sum(report["trend"]["values"]), expected)
        directory = usage.runtime_directory(create=True)
        usage.write_snapshot(directory, dict(snapshot, version=4))
        self.assertIsNotNone(usage.cached_report(self.gemini, current, "all", "today"))
        self.assertIsNone(usage.cached_report(self.gemini, current, "all", "cycle", cycle=cycle))
        self.assertGreater(usage.SNAPSHOT_VERSION, 4)
        usage.write_snapshot(directory, snapshot)
        self.assertIsNotNone(usage.cached_report(self.gemini, current, "all", "cycle", cycle=cycle))
        self.assertIsNone(usage.cached_report(self.gemini, current, "all", "cycle", cycle=None))



    def test_all_models_bucket_filters_prompts_and_both_sources_once(self):
        bucket = dict(self.gem, family="other", label="All Models")
        self.pool["buckets"] = [bucket]
        self.pool["participants"][0]["by_family"] = {"other": {"tokens": 105000, "share_of_quota": .0525}}
        usage.save_cycle_summary(self.gemini, self.config, self.summary)
        cycle = usage.cycle_for_report(self.gemini, self.now)
        responses = [usage.Response(self.start, model, (10, 0, 0)) for model in ("Gemini", "Claude", None)]
        prompts = [usage.UserInput(self.start - timedelta(seconds=1)), usage.UserInput(self.start)]
        entries = [(source, "s", responses, prompts) for source in ("app", "cli")]
        today = self.now.replace(hour=0, second=0)
        report = usage.make_report(entries, "cycle", today, 2, 0, now=self.now, cycle=cycle)
        self.assertEqual(report["overall"]["total_tokens"], 60)
        self.assertEqual(report["overall"]["user_prompts"], 2)
        self.assertEqual(report["cycle"]["overall_used_fraction"], .0525)
        self.assertEqual(report["cycle"]["participants"][0]["share_of_weekly_quota"], .0525)
        after = usage.cycle_for_report(self.gemini, self.reset)
        reset_day = self.reset.replace(hour=0, minute=0, second=0)
        report = usage.make_report(entries, "cycle", reset_day, 2, 0, now=self.reset, cycle=after)
        self.assertEqual(report["overall"], usage.Subtotal().fields())
        self.assertEqual(report["tasks"], [])

    def test_local_idle_to_active_respects_observed_floor(self):
        bucket = {"label": "Gemini Models", "window": "weekly", "remaining_fraction": 1, "reset_time": None}
        accounts = [{"email": "one@example.invalid", "quota": {"buckets": [bucket]}}]
        idle = usage.cycle_for_report(self.gemini, self.now, accounts)
        self.assertEqual(idle["buckets"][0]["cycle_state"], "reset_idle")
        bucket.update(remaining_fraction=.9, reset_time=self.reset.isoformat())
        for offset in (1, 10):
            live = usage.cycle_for_report(self.gemini, self.now + timedelta(seconds=offset), accounts)
            self.assertEqual(live["buckets"][0]["cycle_start"], self.now.isoformat())
        accounts[0]["email"] = "other@example.invalid"
        other = usage.cycle_for_report(self.gemini, self.now + timedelta(seconds=20), accounts)
        self.assertEqual(other["buckets"][0]["cycle_start"], self.start.isoformat())



class RemoteSyncTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.gemini = self.root / ".gemini"
        self.config_path = self.root / "cfg" / "remote-sync.json"
        self.tz = ZoneInfo("Asia/Shanghai")

    @staticmethod
    def write(path, contents):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(contents, encoding="utf-8")

    def test_model_display_name_matches_macos_rules(self):
        self.assertEqual(usage.format_model_display_name(None), "未知模型")
        self.assertEqual(usage.format_model_display_name("MODEL_GOOGLE_GEMINI_2_5_PRO"), "Gemini 2.5 Pro")
        self.assertEqual(usage.format_model_display_name("claude-opus-4-5-thinking"), "Claude Opus 4.5 (thinking)")
        self.assertEqual(usage.format_model_display_name("MODEL_GOOGLE_GEMINI_INTERNAL_BYOM"), "Gemini Internal (BYOM)")
        self.assertEqual(usage.format_model_display_name("openai/gpt-5-20250101-high"), "GPT 5 (high)")

    def test_url_validation_and_backoff(self):
        self.assertEqual(usage.validate_sync_url("https://panel.example.com/api/v1/push")[1], None)
        self.assertEqual(usage.validate_sync_url("http://192.168.1.10:8080/ingest")[1], None)
        for bad in ("", "  ", "ftp://a.com", "a.com/push", "https://", "https://a.com/a b", "http://a.com:99999"):
            self.assertIsNotNone(usage.validate_sync_url(bad)[1], f"expected invalid: {bad!r}")

        self.assertEqual(usage.remote_sync_backoff_seconds(5, 0), 300)
        self.assertEqual(usage.remote_sync_backoff_seconds(5, 1), 600)
        self.assertEqual(usage.remote_sync_backoff_seconds(5, 2), 1200)
        self.assertEqual(usage.remote_sync_backoff_seconds(5, 4), 3600)
        self.assertEqual(usage.remote_sync_backoff_seconds(60, 3), 3600)

    def test_config_persistence_permissions_and_env_overrides(self):
        cfg = usage.load_remote_sync_config(self.config_path)
        self.assertFalse(cfg["enabled"])
        self.assertTrue(cfg["device_id"])
        self.assertEqual(self.config_path.stat().st_mode & 0o777, 0o600)

        cfg["enabled"] = True
        cfg["endpoint_url"] = "https://board.home.arpa/push"
        cfg["token"] = "secret-123456"
        cfg["interval_minutes"] = 15
        cfg["member_display_name"] = "小明"
        cfg["device_label"] = "DevBox"
        usage.save_remote_sync_config(cfg, self.config_path)

        reloaded = usage.load_remote_sync_config(self.config_path)
        self.assertEqual(reloaded["device_id"], cfg["device_id"])
        self.assertEqual(reloaded["token"], "secret-123456")
        self.assertEqual(self.config_path.stat().st_mode & 0o777, 0o600)

        effective = usage.resolve_effective_sync_config(reloaded, env={
            "AGY_SYNC_URL": "http://100.64.0.1:8080/ingest",
            "AGY_SYNC_TOKEN": "env-token",
            "AGY_SYNC_INTERVAL": "30",
            "AGY_SYNC_ENABLED": "false",
            "AGY_SYNC_MEMBER": "妈妈",
            "AGY_SYNC_DEVICE": "LinuxServer",
        })
        self.assertFalse(effective["enabled"])
        self.assertEqual(effective["endpoint_url"], "http://100.64.0.1:8080/ingest")
        self.assertEqual(effective["token"], "env-token")
        self.assertEqual(effective["interval_minutes"], 30)
        self.assertEqual(effective["member_display_name"], "妈妈")
        self.assertEqual(effective["device_label"], "LinuxServer")

    def test_build_remote_usage_windows_and_payload_contract(self):
        app_log = self.gemini / "antigravity/brain/s1/.system_generated/logs/transcript_full.jsonl"
        cli_log = self.gemini / "antigravity-cli/brain/s2/.system_generated/logs/transcript_full.jsonl"
        now = datetime(2026, 4, 10, 15, 30, tzinfo=self.tz)

        self.write(app_log, "\n".join([
            json.dumps({"type": "USER_INPUT", "created_at": "2026-04-10T15:05:00+08:00"}),
            json.dumps({
                "type": "PLANNER_RESPONSE", "created_at": "2026-04-10T15:10:00+08:00",
                "model": "MODEL_GOOGLE_GEMINI_2_5_PRO",
                "input_tokens": 100, "output_tokens": 50, "cache_read_tokens": 300,
                "tool_calls": [{"name": "read_file"}, {"name": "edit_file"}],
            }),
            json.dumps({
                "type": "PLANNER_RESPONSE", "created_at": "2026-04-09T10:20:00+08:00",
                "model": "MODEL_GOOGLE_GEMINI_2_5_PRO",
                "input_tokens": 10, "output_tokens": 5, "cache_read_tokens": 0,
                "tool_calls": [{"name": "bash"}],
            }),
            json.dumps({
                "type": "PLANNER_RESPONSE", "created_at": "2026-01-10T23:59:59+08:00",
                "model": "MODEL_GOOGLE_GEMINI_2_5_PRO",
                "input_tokens": 999, "output_tokens": 1, "cache_read_tokens": 0,
            }),
        ]) + "\n")
        self.write(cli_log, "\n".join([
            json.dumps({"type": "USER_INPUT", "created_at": "2026-04-10T15:12:00+08:00"}),
            json.dumps({
                "type": "PLANNER_RESPONSE", "created_at": "2026-04-10T15:15:00+08:00",
                "model": None,
                "input_tokens": 0, "output_tokens": 20, "cache_read_tokens": 0,
            }),
            json.dumps({
                "type": "PLANNER_RESPONSE", "created_at": "2026-04-08T15:59:59+08:00",
                "model": "claude-opus-4-5-thinking",
                "input_tokens": 200, "output_tokens": 100, "cache_read_tokens": 0,
            }),
        ]) + "\n")

        scanner = usage.Scanner(self.gemini)
        scanner.scan(now)
        usage_data = usage.build_remote_usage(scanner.cache, 0, now, self.tz)

        self.assertEqual(usage_data["summary"]["today"]["overall"]["total_tokens"], 470)
        self.assertEqual(usage_data["summary"]["today"]["overall"]["user_prompts"], 2)
        self.assertEqual(usage_data["summary"]["today"]["overall"]["tool_calls"], 2)
        self.assertEqual(usage_data["summary"]["7d"]["overall"]["total_tokens"], 785)
        self.assertEqual(usage_data["summary"]["all"]["overall"]["total_tokens"], 1785)
        self.assertEqual(set(usage_data["summary"]), {"today", "7d", "30d", "all"})
        self.assertEqual(usage_data["buckets"]["hourly_window_hours"], 192)
        self.assertEqual(len(usage_data["buckets"]["hourly"]), 4)
        self.assertEqual(len(usage_data["buckets"]["hourly_prompts"]), 2)
        self.assertEqual(usage_data["buckets"]["daily_window_days"], 90)
        self.assertEqual(len(usage_data["buckets"]["daily"]), 4)
        self.assertEqual(len(usage_data["buckets"]["daily_prompts"]), 2)

        cfg = usage.default_remote_sync_config(device_id="dev-fixed")
        cfg["cached_accounts"] = [{"name": "Cached", "email": "cached@example.com"}]
        cfg["account_observed_at"] = "2026-04-09T12:00:00+08:00"
        payload = usage.build_remote_sync_payload(
            cfg, usage_data, self.tz, live_accounts=[], trigger="manual", now=now, event_id="evt-1"
        )
        self.assertEqual(payload["schema_version"], 1)
        self.assertEqual(payload["timezone"], "Asia/Shanghai")
        self.assertEqual(payload["member"]["account_source"], "cached")
        self.assertEqual(payload["member"]["primary_account"]["email"], "cached@example.com")
        self.assertIsNone(payload["device"]["label"])
        self.assertIsNone(payload["member"]["display_name"])

    def test_push_client_headers_auth_errors_and_redirect_block(self):
        class FakeResp:
            def __init__(self, status, body=b""):
                self.status = status
                self._body = body
            def getcode(self):
                return self.status
            def read(self, _limit=-1):
                return self._body
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False

        captured = []
        class FakeOpener:
            def __init__(self, handler):
                self.handler = handler
            def open(self, req, timeout=None):
                captured.append((req, timeout))
                return self.handler(req)

        cfg = usage.default_remote_sync_config(device_id="dev-xyz")
        usage_data = usage.build_remote_usage({}, 0, datetime(2026, 4, 10, 15, 30, tzinfo=self.tz), self.tz)
        payload = usage.build_remote_sync_payload(cfg, usage_data, self.tz, trigger="test", event_id="evt-9")

        res = usage.push_remote_sync_payload(
            payload, "https://panel.example.com/ingest", token="tok-abc",
            opener=FakeOpener(lambda _req: FakeResp(204)),
        )
        self.assertEqual(res["status_code"], 204)
        req, timeout = captured[-1]
        self.assertEqual(timeout, 10)
        self.assertEqual(req.get_method(), "POST")
        headers_lower = {k.lower(): v for k, v in req.header_items()}
        self.assertEqual(headers_lower["authorization"], "Bearer tok-abc")
        self.assertEqual(headers_lower["x-usage-schema-version"], "1")
        self.assertEqual(headers_lower["x-device-id"], "dev-xyz")

        # Without token: no Authorization header
        usage.push_remote_sync_payload(
            payload, "http://127.0.0.1:8080/ingest", token="",
            opener=FakeOpener(lambda _req: FakeResp(200)),
        )
        headers_lower = {k.lower(): v for k, v in captured[-1][0].header_items()}
        self.assertNotIn("authorization", headers_lower)

        # 401 extracts server JSON error
        auth_body = io.BytesIO(b'{"error":"bad family token"}')
        def raise_401(_req):
            raise usage.urllib_error.HTTPError(
                "https://panel.example.com/ingest", 401, "Unauthorized", {},
                auth_body,
            )
        with self.assertRaises(usage.RemoteSyncError) as ctx:
            usage.push_remote_sync_payload(
                payload, "https://panel.example.com/ingest", token="wrong",
                opener=FakeOpener(raise_401),
            )
        self.assertTrue(ctx.exception.is_auth_error)
        self.assertIn("bad family token", ctx.exception.message)
        self.assertTrue(auth_body.closed)

        # 302 redirect is rejected
        redirect_body = io.BytesIO(b"")
        def raise_302(_req):
            raise usage.urllib_error.HTTPError(
                "https://panel.example.com/ingest", 302, "Found", {"Location": "https://evil.test"},
                redirect_body,
            )
        with self.assertRaises(usage.RemoteSyncError) as ctx302:
            usage.push_remote_sync_payload(
                payload, "https://panel.example.com/ingest", token="secret",
                opener=FakeOpener(raise_302),
            )
        self.assertEqual(ctx302.exception.status_code, 302)
        self.assertIn("重定向", ctx302.exception.message)
        self.assertTrue(redirect_body.closed)

    def test_cli_sync_config_status_and_dry_run_and_worker(self):
        script = Path(usage.__file__).resolve()
        env = {**os.environ, "HOME": str(self.root)}

        proc = subprocess.run(
            [sys.executable, str(script), "sync", "config",
             "--config", str(self.config_path),
             "--enable", "--url", "https://board.example.com/api/push",
             "--token", "family-key-123456", "--interval", "15",
             "--member", "小明", "--device", "DevBox", "--json"],
            capture_output=True, text=True, env=env, check=True,
        )
        configured = json.loads(proc.stdout)
        self.assertTrue(configured["enabled"])
        self.assertEqual(configured["interval_minutes"], 15)
        self.assertTrue(configured["token_configured"])

        proc_status = subprocess.run(
            [sys.executable, str(script), "sync", "status",
             "--config", str(self.config_path), "--json"],
            capture_output=True, text=True, env=env, check=True,
        )
        status = json.loads(proc_status.stdout)
        self.assertTrue(status["url_valid"])
        self.assertEqual(status["member_display_name"], "小明")

        proc_dry = subprocess.run(
            [sys.executable, str(script), "sync", "push",
             "--gemini-root", str(self.gemini),
             "--config", str(self.config_path), "--dry-run", "--test"],
            capture_output=True, text=True, env=env, check=True,
        )
        dry_payload = json.loads(proc_dry.stdout)
        self.assertEqual(dry_payload["schema_version"], 1)
        self.assertEqual(dry_payload["trigger"], "test")
        self.assertEqual(dry_payload["member"]["display_name"], "小明")
        self.assertEqual(dry_payload["device"]["label"], "DevBox")

        # Test RemoteSyncWorker pushes startup payload and records ok state.
        pushed = []
        class DummyResp:
            status = 200
            def getcode(self): return 200
            def read(self, _limit=-1): return b"{}"
            def __enter__(self): return self
            def __exit__(self, *args): return False

        class DummyOpener:
            def open(self, req, timeout=None):
                if req.get_method() == "GET":
                    return CycleResponse()
                pushed.append(json.loads(req.data.decode("utf-8")))
                return DummyResp()

        stopped = usage.Event()
        with patch.object(usage, "current_accounts", return_value=[{"name": "Xiao Ming", "email": "ming@example.com"}]):
            worker = usage.RemoteSyncWorker(
                self.gemini, self.tz, stopped, config_path=self.config_path, opener=DummyOpener()
            )
            worker.start()
            worker.update_cache({}, 0)
            deadline = time.monotonic() + 3.0
            while not pushed and time.monotonic() < deadline:
                time.sleep(0.05)
            stopped.set()
            worker.join(timeout=3.0)

        self.assertEqual(len(pushed), 1)
        self.assertEqual(pushed[0]["trigger"], "startup")
        self.assertEqual(pushed[0]["member"]["account_source"], "live")
        state = usage.load_remote_sync_state(self.config_path)
        self.assertEqual(state["status"], "ok")
        self.assertEqual(state["last_status_code"], 200)

    def test_token_validation_http_exception_and_dirty_accounts(self):
        self.assertEqual(usage.validate_sync_token("")[1], None)
        self.assertEqual(usage.validate_sync_token("valid-tok_123")[1], None)
        for bad_tok in ("line1\nline2", "tok\r\nInject: 1", "中文token"):
            self.assertIsNotNone(usage.validate_sync_token(bad_tok)[1])

        cfg = usage.default_remote_sync_config(device_id="dev-1")
        cfg["cached_accounts"] = [
            {"name": "Bob", "email": "bob@example.com"},
            {"name": "Alice", "email": "alice@example.com"},
        ]
        cfg["account_observed_at"] = "2026-04-09T12:00:00+08:00"
        now = datetime(2026, 4, 10, 15, 30, tzinfo=self.tz)
        usage_data = usage.build_remote_usage({}, 0, now, self.tz)

        # Dirty live accounts should fall back cleanly to sorted cached accounts.
        payload = usage.build_remote_sync_payload(
            cfg, usage_data, self.tz, live_accounts=[{"name": " ", "email": ""}], now=now
        )
        self.assertEqual(payload["member"]["account_source"], "cached")
        self.assertEqual(
            [a["email"] for a in payload["member"]["accounts"]],
            ["alice@example.com", "bob@example.com"],
        )

        # Invalid token raises RemoteSyncError before opening network.
        with self.assertRaises(usage.RemoteSyncError):
            usage.push_remote_sync_payload(payload, "https://panel.example.com/push", token="a\nb")

        # http.client.BadStatusLine must be caught as RemoteSyncError rather than escaping.
        import http.client
        class BadOpener:
            def open(self, _req, timeout=None):
                raise http.client.BadStatusLine("garbage")
        with self.assertRaises(usage.RemoteSyncError) as ctx:
            usage.push_remote_sync_payload(
                payload, "https://panel.example.com/push", token="ok", opener=BadOpener()
            )
        self.assertIn("HTTP", ctx.exception.message)

    def test_corrupted_config_protection_and_cli_validation_guards(self):
        script = Path(usage.__file__).resolve()
        env = {**os.environ, "HOME": str(self.root)}

        # Misplaced `sync` after options must fail rather than falling through to local usage output.
        bad_order = subprocess.run(
            [sys.executable, str(script), "--json", "sync"],
            capture_output=True, text=True, env=env,
        )
        self.assertNotEqual(bad_order.returncode, 0)

        # `sync push` without URL must fail fast without writing failure state.
        empty_cfg = self.root / "empty-cfg" / "remote-sync.json"
        no_url = subprocess.run(
            [sys.executable, str(script), "sync", "push",
             "--gemini-root", str(self.gemini), "--config", str(empty_cfg), "--json"],
            capture_output=True, text=True, env=env,
        )
        self.assertEqual(no_url.returncode, 1)
        self.assertFalse(usage.remote_sync_state_path(empty_cfg).exists())

        # Corrupted config must not be overwritten by account cache or `sync config`.
        corrupt_cfg = self.root / "corrupt-cfg" / "remote-sync.json"
        corrupt_cfg.parent.mkdir(parents=True, exist_ok=True)
        corrupt_cfg.write_text("{corrupt", encoding="utf-8")

        _, err = usage.load_remote_sync_config_checked(corrupt_cfg, create_if_missing=False)
        self.assertIsNotNone(err)
        written, _ = usage._persist_account_cache_if_needed(
            corrupt_cfg, [{"name": "Alice", "email": "a@example.com"}], "2026-04-10T15:30:00+08:00"
        )
        self.assertFalse(written)
        self.assertEqual(corrupt_cfg.read_text(encoding="utf-8"), "{corrupt")

        bad_cfg_cmd = subprocess.run(
            [sys.executable, str(script), "sync", "config", "--config", str(corrupt_cfg), "--enable"],
            capture_output=True, text=True, env=env,
        )
        self.assertEqual(bad_cfg_cmd.returncode, 1)
        self.assertEqual(corrupt_cfg.read_text(encoding="utf-8"), "{corrupt")

        status_cmd = subprocess.run(
            [sys.executable, str(script), "sync", "status", "--config", str(corrupt_cfg), "--json"],
            capture_output=True, text=True, env=env,
        )
        self.assertEqual(status_cmd.returncode, 1)
        self.assertIsNotNone(json.loads(status_cmd.stdout)["config_error"])

    def test_worker_env_only_persists_stable_device_id_and_survives_errors(self):
        env_cfg_path = self.root / "env-only" / "remote-sync.json"
        pushed = []
        calls = {"count": 0}

        class FlakyOpener:
            def open(self, req, timeout=None):
                calls["count"] += 1
                if calls["count"] == 1:
                    raise RuntimeError("unexpected boom")
                pushed.append(json.loads(req.data.decode("utf-8")))
                class Resp:
                    status = 200
                    def getcode(self): return 200
                    def read(self, _limit=-1): return b""
                    def __enter__(self): return self
                    def __exit__(self, *args): return False
                return Resp()

        stopped = usage.Event()
        with patch.dict(os.environ, {
            "AGY_SYNC_ENABLED": "1",
            "AGY_SYNC_URL": "https://board.example.com/ingest",
            "AGY_SYNC_INTERVAL": "1",
        }, clear=False), \
             patch.object(usage, "current_accounts", return_value=[]), \
             patch.object(usage, "remote_sync_backoff_seconds", return_value=0.05):
            worker = usage.RemoteSyncWorker(
                self.gemini, self.tz, stopped, config_path=env_cfg_path, opener=FlakyOpener()
            )
            worker.start()
            worker.update_cache({}, 0)
            deadline = time.monotonic() + 5.0
            while len(pushed) < 2 and time.monotonic() < deadline:
                time.sleep(0.05)
            alive_before_stop = worker.is_alive()
            stopped.set()
            worker.join(timeout=3.0)

        self.assertTrue(alive_before_stop)
        self.assertGreaterEqual(len(pushed), 2)
        self.assertEqual(pushed[0]["device"]["device_id"], pushed[1]["device"]["device_id"])
        self.assertTrue(env_cfg_path.exists())
        saved = usage.load_remote_sync_config(env_cfg_path, create_if_missing=False)
        self.assertEqual(saved["device_id"], pushed[0]["device"]["device_id"])

    def test_sync_import_and_export_cli_uri_json_file_stdin_preserves_device_id(self):
        script = Path(__file__).resolve().parent / "agy_usage.py"
        cfg_path = self.root / "import-cfg" / "remote-sync.json"
        env = {**os.environ, "HOME": str(self.root)}
        for key in ("AGY_SYNC_ENABLED", "AGY_SYNC_URL", "AGY_SYNC_TOKEN", "AGY_SYNC_INTERVAL"):
            env.pop(key, None)

        # Pre-create config with existing device_id and device_label.
        init_cmd = subprocess.run(
            [sys.executable, str(script), "sync", "config", "--config", str(cfg_path), "--device", "GPU-01"],
            capture_output=True, text=True, env=env,
        )
        self.assertEqual(init_cmd.returncode, 0, init_cmd.stderr)
        initial_device_id = usage.load_remote_sync_config(cfg_path, create_if_missing=False)["device_id"]

        # 1. Import from agy-sync:// URI (even embedded in text)
        uri = "agy-sync://v1?url=https%3A%2F%2Fpanel.example.com%2Fapi%2Fv1%2Fusage%2Fpush&token=agy_tok_1&interval=15&enable=1&name=%E6%8B%BC%E8%BD%A6"
        imp_uri = subprocess.run(
            [sys.executable, str(script), "sync", "import", f"请导入：{uri}", "--config", str(cfg_path), "--json"],
            capture_output=True, text=True, env=env,
        )
        self.assertEqual(imp_uri.returncode, 0, imp_uri.stderr)
        res_uri = json.loads(imp_uri.stdout)
        self.assertTrue(res_uri["ok"])
        self.assertEqual(res_uri["device_id"], initial_device_id)
        self.assertEqual(res_uri["device_label"], "GPU-01")
        self.assertEqual(res_uri["endpoint_url"], "https://panel.example.com/api/v1/usage/push")
        self.assertEqual(res_uri["interval_minutes"], 15)
        self.assertTrue(res_uri["enabled"])

        # 2. Export URI does not leak device_id and round-trips via stdin!
        exp_cmd = subprocess.run(
            [sys.executable, str(script), "sync", "export", "--config", str(cfg_path)],
            capture_output=True, text=True, env=env,
        )
        self.assertEqual(exp_cmd.returncode, 0, exp_cmd.stderr)
        exported = exp_cmd.stdout.strip()
        self.assertTrue(exported.startswith("agy-sync://v1?"))
        self.assertNotIn(initial_device_id, exported)

        cfg_path2 = self.root / "import-cfg2" / "remote-sync.json"
        imp_stdin = subprocess.run(
            [sys.executable, str(script), "sync", "import", "--config", str(cfg_path2), "--device", "DevBox-2", "--json"],
            input=exported,
            capture_output=True, text=True, env=env,
        )
        self.assertEqual(imp_stdin.returncode, 0, imp_stdin.stderr)
        res_stdin = json.loads(imp_stdin.stdout)
        self.assertNotEqual(res_stdin["device_id"], initial_device_id)
        self.assertEqual(res_stdin["endpoint_url"], "https://panel.example.com/api/v1/usage/push")
        self.assertEqual(res_stdin["device_label"], "DevBox-2")

        # 3. Import from JSON file
        json_file = self.root / "import-sample.json"
        json_file.write_text(json.dumps({
            "endpoint_url": "https://panel2.example.com/api/v1/usage/push",
            "token": "tok_from_file",
            "interval_minutes": 30,
            "enabled": False,
            "member_display_name": "小华",
        }), encoding="utf-8")
        imp_file = subprocess.run(
            [sys.executable, str(script), "sync", "import", "--file", str(json_file), "--config", str(cfg_path), "--json"],
            capture_output=True, text=True, env=env,
        )
        self.assertEqual(imp_file.returncode, 0, imp_file.stderr)
        res_file = json.loads(imp_file.stdout)
        self.assertEqual(res_file["device_id"], initial_device_id)
        self.assertEqual(res_file["endpoint_url"], "https://panel2.example.com/api/v1/usage/push")
        self.assertEqual(res_file["interval_minutes"], 30)
        self.assertFalse(res_file["enabled"])
        self.assertEqual(res_file["member_display_name"], "小华")

        # 4. Invalid import fails cleanly without corrupting saved config
        bad_imp = subprocess.run(
            [sys.executable, str(script), "sync", "import", "invalid-garbage", "--config", str(cfg_path)],
            capture_output=True, text=True, env=env,
        )
        self.assertEqual(bad_imp.returncode, 1)
        still_good = usage.load_remote_sync_config(cfg_path, create_if_missing=False)
        self.assertEqual(still_good["endpoint_url"], "https://panel2.example.com/api/v1/usage/push")

    def test_get_user_status_parses_dual_shape_quota_and_strips_quota_from_cache(self):
        fixed_now = datetime(2026, 11, 30, 10, 0, 0, tzinfo=usage.dt_timezone.utc)

        # Shape A: quotaInfo buckets + userTier
        shape_a = json.dumps({
            "userStatus": {
                "name": "Ultra Owner",
                "email": "owner@example.com",
                "userTier": {"id": "g1-ultra-tier", "name": "Google AI Ultra"},
                "quotaInfo": [
                    {
                        "displayName": "Gemini Models",
                        "buckets": [
                            {
                                "bucketId": "gemini-5h",
                                "window": "5h",
                                "remainingFraction": 0.72,
                                "resetTime": "2026-11-30T14:00:00Z",
                            },
                            {
                                "bucketId": "gemini-weekly",
                                "window": "weekly",
                                "resetTime": "2026-12-06T00:00:00Z",
                            },
                        ],
                    }
                ],
            }
        }).encode("utf-8")
        acc_a = usage._parse_user_status_account(shape_a, now=fixed_now)
        self.assertEqual(acc_a["email"], "owner@example.com")
        self.assertEqual(acc_a["tier_id"], "g1-ultra-tier")
        self.assertEqual(acc_a["tier_name"], "Google AI Ultra")
        self.assertEqual(len(acc_a["quota"]["buckets"]), 2)
        self.assertEqual(acc_a["quota"]["buckets"][0]["remaining_fraction"], 0.72)
        # Missing remainingFraction with resetTime is proto3 0.0 (exhausted)
        self.assertEqual(acc_a["quota"]["buckets"][1]["remaining_fraction"], 0.0)

        # Shape B: cascadeModelConfigData + proto3 0.0 omission + family dedup
        shape_b = json.dumps({
            "userStatus": {
                "name": "Sub Member",
                "email": "sub@example.com",
                "planStatus": {"planInfo": {"planName": "Ultra"}},
                "cascadeModelConfigData": {
                    "clientModelConfigs": [
                        {
                            "label": "Gemini 3.1 Pro (High)",
                            "modelOrAlias": {"model": "MODEL_GOOGLE_GEMINI_3_1_PRO_HIGH"},
                            "quotaInfo": {"remainingFraction": 0.45, "resetTime": "2026-11-30T13:00:00Z"},
                        },
                        {
                            "label": "Gemini 3.1 Pro (Low)",
                            "modelOrAlias": {"model": "MODEL_GOOGLE_GEMINI_3_1_PRO_LOW"},
                            "quotaInfo": {"remainingFraction": 0.45, "resetTime": "2026-11-30T13:00:00Z"},
                        },
                        {
                            "label": "Claude Opus 4.5",
                            "modelOrAlias": {"model": "MODEL_ANTHROPIC_CLAUDE_OPUS_4_5"},
                            "quotaInfo": {"resetTime": "2026-12-05T00:00:00Z"},
                        },
                    ]
                },
            }
        }).encode("utf-8")
        acc_b = usage._parse_user_status_account(shape_b, now=fixed_now)
        self.assertEqual(acc_b["tier_name"], "Ultra")
        self.assertEqual(acc_b["quota"]["source"], "model_configs_fallback")
        self.assertEqual(len(acc_b["quota"]["buckets"]), 2)
        by_label = {b["label"]: b for b in acc_b["quota"]["buckets"]}
        self.assertEqual(by_label["Gemini Models"]["window"], "5h")
        self.assertEqual(by_label["Gemini Models"]["remaining_fraction"], 0.45)
        self.assertEqual(by_label["Claude and GPT models"]["window"], "weekly")
        self.assertEqual(by_label["Claude and GPT models"]["remaining_fraction"], 0.0)

        # Malformed quota must never break name/email parsing
        malformed = json.dumps({
            "userStatus": {
                "name": "Safe User",
                "email": "safe@example.com",
                "quotaInfo": "unexpected-string",
                "cascadeModelConfigData": 123,
            }
        }).encode("utf-8")
        acc_m = usage._parse_user_status_account(malformed, now=fixed_now)
        self.assertEqual(acc_m, {"name": "Safe User", "email": "safe@example.com"})

        # Cache strips time-sensitive quota while live payload keeps it
        cached = usage._normalize_cached_accounts([acc_a], keep_quota=False)
        self.assertNotIn("quota", cached[0])
        self.assertEqual(cached[0]["tier_name"], "Google AI Ultra")
        live = usage._normalize_cached_accounts([acc_a], keep_quota=True)
        self.assertIn("quota", live[0])

        # Regression: Shape B models (including Orchestrator Argon/Carbon/Neon) merge into canonical
        # Gemini Models / Claude and GPT models buckets (min fraction + earliest reset),
        # invalid resetTime is stripped, and "24_hour" maps to "daily".
        edge_b = json.dumps({
            "userStatus": {
                "name": "Edge User",
                "email": "edge@example.com",
                "cascadeModelConfigData": {
                    "clientModelConfigs": [
                        {
                            "label": "Gemini 3.1 Pro",
                            "modelOrAlias": {"model": "MODEL_GOOGLE_GEMINI_3_1_PRO"},
                            "quotaInfo": {"remainingFraction": 0.80, "resetTime": "2026-11-30T14:00:00Z"},
                        },
                        {
                            "label": "Orchestrator (Neon)",
                            "modelOrAlias": {"model": "ORCHESTRATOR_NEON"},
                            "quotaInfo": {"remainingFraction": 0.25, "resetTime": "2026-11-30T12:30:00Z"},
                        },
                        {
                            "label": "GPT Bad Reset",
                            "modelOrAlias": {"model": "MODEL_OPENAI_GPT_5"},
                            "quotaInfo": {"remainingFraction": 0.5, "resetTime": "not-an-iso"},
                        },
                    ]
                },
            }
        }).encode("utf-8")
        acc_edge = usage._parse_user_status_account(edge_b, now=fixed_now)
        self.assertEqual(len(acc_edge["quota"]["buckets"]), 2)
        edge_by_label = {b["label"]: b for b in acc_edge["quota"]["buckets"]}
        self.assertEqual(edge_by_label["Gemini Models"]["remaining_fraction"], 0.25)
        self.assertEqual(edge_by_label["Gemini Models"]["reset_time"], "2026-11-30T12:30:00Z")
        self.assertIsNone(edge_by_label["Claude and GPT models"]["reset_time"])

        daily_a = json.dumps({
            "userStatus": {
                "name": "Daily",
                "email": "daily@example.com",
                "quotaInfo": [{
                    "displayName": "Pool",
                    "buckets": [{"bucketId": "b1", "window": "24_hour", "remainingFraction": 0.9, "resetTime": "bad"}],
                }],
            }
        }).encode("utf-8")
        acc_daily = usage._parse_user_status_account(daily_a, now=fixed_now)
        self.assertEqual(acc_daily["quota"]["buckets"][0]["window"], "daily")
        self.assertIsNone(acc_daily["quota"]["buckets"][0]["reset_time"])

        # RetrieveUserQuotaSummary parsing: handles weekly + 5h (including weekly resetting in <6h) & partial merge
        summary_bytes = json.dumps({
            "response": {
                "groups": [
                    {
                        "displayName": "Gemini Models",
                        "buckets": [
                            {
                                "bucketId": "gemini-weekly",
                                "displayName": "Weekly Limit",
                                "remainingFraction": 0.67,
                                "resetTime": "2026-11-30T13:00:00Z",
                            },
                            {
                                "bucketId": "gemini-5h",
                                "window": "5h",
                                "remainingFraction": 0.98,
                                "resetTime": "2026-11-30T14:33:00Z",
                            },
                        ],
                    },
                    {
                        "displayName": "Claude and GPT models",
                        "buckets": [
                            {
                                "bucketId": "3p-weekly",
                                "window": "weekly",
                                "remainingFraction": 0.64,
                                "resetTime": "2026-12-04T20:00:00Z",
                            },
                            {
                                "bucketId": "3p-5h",
                                "window": "5h",
                                "remainingFraction": 1.0,
                            },
                        ],
                    },
                ]
            }
        }).encode("utf-8")
        parsed_summary = usage._parse_quota_summary_snapshot(summary_bytes, now=fixed_now)
        self.assertIsNotNone(parsed_summary)
        self.assertEqual(parsed_summary["source"], "quota_summary")
        self.assertEqual(len(parsed_summary["buckets"]), 4)
        key_map = {(b["label"], b["window"]): b for b in parsed_summary["buckets"]}
        self.assertEqual(key_map[("Gemini Models", "weekly")]["remaining_fraction"], 0.67)
        self.assertEqual(key_map[("Gemini Models", "5h")]["remaining_fraction"], 0.98)
        self.assertEqual(key_map[("Claude and GPT models", "weekly")]["remaining_fraction"], 0.64)
        self.assertEqual(key_map[("Claude and GPT models", "5h")]["remaining_fraction"], 1.0)
        self.assertIsNone(key_map[("Claude and GPT models", "5h")]["reset_time"])

        # Partial summary (only 3p) supplements missing Gemini family from GetUserStatus fallback
        partial_3p = json.dumps({
            "groups": [{
                "displayName": "Claude and GPT models",
                "buckets": [{"bucketId": "3p-weekly", "window": "weekly", "remainingFraction": 0.64}],
            }]
        }).encode("utf-8")
        partial_snap = usage._parse_quota_summary_snapshot(partial_3p, now=fixed_now)
        merged_snap = usage._merge_quota_snapshots(partial_snap, acc_b["quota"])
        merged_keys = {(b["label"], b["window"]) for b in merged_snap["buckets"]}
        self.assertEqual(merged_keys, {("Claude and GPT models", "weekly"), ("Gemini Models", "5h")})

        # Multi-daemon dedup prefers quota_summary over model_configs_fallback
        picked = usage._pick_better_quota(acc_b["quota"], parsed_summary)
        self.assertEqual(picked["source"], "quota_summary")

        # Regression: normalizeWindow word-boundary matching, 168_hours weekly priority, and resetDate before unknown enum
        boundary_bytes = json.dumps({
            "groups": [
                {
                    "displayName": "Gemini Models",
                    "buckets": [
                        {
                            "bucketId": "550e8400-e29b-41d4-a716-446655447d00",
                            "remainingFraction": 0.90,
                            "resetTime": "2026-11-30T14:00:00Z",
                        },
                        {
                            "bucketId": "168_hours",
                            "remainingFraction": 0.65,
                            "resetTime": "2026-11-30T12:00:00Z",
                        },
                    ],
                },
                {
                    "displayName": "Claude and GPT models",
                    "buckets": [
                        {
                            "bucketId": "b-unspecified",
                            "window": "QUOTA_WINDOW_UNSPECIFIED",
                            "remainingFraction": 0.55,
                            "resetTime": "2026-12-04T10:00:00Z",
                        },
                    ],
                },
            ]
        }).encode("utf-8")
        parsed_boundary = usage._parse_quota_summary_snapshot(boundary_bytes, now=fixed_now)
        self.assertIsNotNone(parsed_boundary)
        by_bid = {b["bucket_id"]: b for b in parsed_boundary["buckets"]}
        self.assertEqual(by_bid["550e8400-e29b-41d4-a716-446655447d00"]["window"], "5h")
        self.assertEqual(by_bid["168_hours"]["window"], "weekly")
        self.assertEqual(by_bid["b-unspecified"]["window"], "weekly")

    def test_extract_account_metadata_tier_and_ultra_multiplier_hints(self):
        # 1. preferredName takes priority and appends 20x detected from tier id/description
        p_20x = json.dumps({
            "userStatus": {
                "name": "Ultra20",
                "email": "u20@example.com",
                "userTier": {
                    "id": "g1-ultra-20x-tier",
                    "name": "Google AI Ultra",
                    "preferredName": "Google AI Ultra",
                    "description": "Up to 20x higher usage limits",
                },
            }
        }).encode("utf-8")
        acc_20x = usage._parse_user_status_account(p_20x)
        self.assertEqual(acc_20x["tier_id"], "g1-ultra-20x-tier")
        self.assertEqual(acc_20x["tier_name"], "Google AI Ultra 20x")

        # 2. 5x detected from planInfo description appends 5x cleanly
        p_5x = json.dumps({
            "userStatus": {
                "name": "Ultra5",
                "email": "u5@example.com",
                "userTier": {"id": "g1-ultra-tier", "name": "Google AI Ultra"},
                "planStatus": {"planInfo": {"displayName": "Ultra", "description": "5x rate limit tier"}},
            }
        }).encode("utf-8")
        acc_5x = usage._parse_user_status_account(p_5x)
        self.assertEqual(acc_5x["tier_name"], "Google AI Ultra 5x")

        # 3. Does NOT false-match 15x/120x or append multiplier to Pro plans
        p_pro = json.dumps({
            "userStatus": {
                "name": "ProUser",
                "email": "pro@example.com",
                "userTier": {"id": "g1-pro-tier", "name": "Google AI Pro", "description": "15x or 120x note 5x"},
            }
        }).encode("utf-8")
        acc_pro = usage._parse_user_status_account(p_pro)
        self.assertEqual(acc_pro["tier_name"], "Google AI Pro")

        # 4. Fallback tier name when only tier_id is populated
        p_id_only = json.dumps({
            "userStatus": {
                "name": "IdOnly",
                "email": "idonly@example.com",
                "userTier": {"id": "g1-pro-tier"},
            }
        }).encode("utf-8")
        acc_id_only = usage._parse_user_status_account(p_id_only)
        self.assertEqual(acc_id_only["tier_id"], "g1-pro-tier")
        self.assertEqual(acc_id_only["tier_name"], "Google AI Pro")


class QuotaGuardTests(unittest.TestCase):
    def test_guard_script_byte_for_byte_parity_across_targets(self):
        repo_root = Path(__file__).resolve().parent.parent
        canonical = (repo_root / "scripts" / "agy_quota_guard.py").read_text(encoding="utf-8")
        self.assertEqual(usage.QUOTA_GUARD_SCRIPT_SOURCE, canonical)
        swift_src = (repo_root / "Usage" / "RemoteSyncCore.swift").read_text(encoding="utf-8")
        marker_start = 'static let scriptSource: String = #"""\n'
        marker_end = '\n"""# + "\\n"'
        start_idx = swift_src.index(marker_start) + len(marker_start)
        end_idx = swift_src.index(marker_end, start_idx)
        self.assertEqual(swift_src[start_idx:end_idx] + "\n", canonical)

    def test_guard_script_allow_warn_block_fail_modes_and_subagent_loop_guard(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            guard_dir = root / "guard"
            guard_dir.mkdir()
            script = Path(__file__).resolve().parent.parent / "scripts" / "agy_quota_guard.py"
            env = dict(os.environ, AGY_USAGE_GUARD_DIR=str(guard_dir))

            def invoke(mode="PreInvocation", payload=None):
                proc = subprocess.run(
                    [sys.executable, str(script), mode],
                    input=json.dumps(payload or {}),
                    capture_output=True,
                    text=True,
                    env=env,
                    timeout=5,
                )
                self.assertEqual(proc.returncode, 0, proc.stderr)
                return json.loads(proc.stdout.strip())

            # 1. Missing policy: open allows {}, closed blocks.
            self.assertEqual(invoke("PreInvocation"), {})
            (guard_dir / "guard-config.json").write_text(json.dumps({"enabled": True, "fail_mode": "closed"}))
            closed_reply = invoke("PreInvocation")
            self.assertEqual(closed_reply.get("terminationBehavior"), "terminate")
            self.assertIn("userMessage", closed_reply["injectSteps"][0]["errorMessage"])

            # 2. Corrupt policy with fail_mode=open falls back safely with valid JSON.
            (guard_dir / "guard-config.json").write_text(json.dumps({"enabled": True, "fail_mode": "open"}))
            (guard_dir / "quota-policy.json").write_text("{bad-json")
            self.assertEqual(invoke("PreInvocation"), {})

            # 3. Warn policy MUST allow {} and MUST NOT inject systemMessage.
            future = (datetime.now(usage.dt_timezone.utc) + timedelta(minutes=10)).isoformat()
            (guard_dir / "quota-policy.json").write_text(json.dumps({
                "guard_enabled": True,
                "allowed": True,
                "decision": "warn",
                "highest_ratio": 0.9,
                "expires_at": future,
                "user_message": "warning text",
            }))
            warn_reply = invoke("PreInvocation", {"conversationId": "c-warn"})
            self.assertEqual(warn_reply, {})
            self.assertNotIn("systemMessage", warn_reply)

            # Stop hook at high ratio (>= 0.85) creates sync-now.trigger.
            self.assertEqual(invoke("Stop", {"conversationId": "c-warn"}), {})
            self.assertTrue((guard_dir / "sync-now.trigger").exists())

            # 4. Block policy terminates and triggers loop_warning + event log throttling on >= 5 rapid denials.
            (guard_dir / "quota-policy.json").write_text(json.dumps({
                "guard_enabled": True,
                "allowed": False,
                "decision": "block",
                "highest_ratio": 1.05,
                "expires_at": future,
                "user_message": "额度已用完",
            }))
            for _ in range(12):
                blk = invoke("PreInvocation", {"conversationId": "c-loop"})
                self.assertEqual(blk.get("terminationBehavior"), "terminate")
                self.assertEqual(blk["injectSteps"][0]["errorMessage"]["userMessage"], "额度已用完")

            state = json.loads((guard_dir / "guard-state.json").read_text())
            self.assertEqual(state["last_decision"], "block")
            self.assertIsNotNone(state.get("loop_warning"))
            self.assertEqual(state["loop_warning"]["count_10s"], 12)
            # Only first 5 events logged for c-loop (6..12 throttled since 12 % 20 != 0).
            event_lines = [
                json.loads(line)
                for line in (guard_dir / "guard-events.ndjson").read_text().strip().splitlines()
            ]
            loop_events = [e for e in event_lines if e.get("conversation_id") == "c-loop"]
            self.assertEqual(len(loop_events), 5)

            # 5. Expired policy respects fail_mode=open vs closed.
            past = (datetime.now(usage.dt_timezone.utc) - timedelta(minutes=1)).isoformat()
            (guard_dir / "quota-policy.json").write_text(json.dumps({
                "guard_enabled": True,
                "allowed": False,
                "decision": "block",
                "expires_at": past,
            }))
            self.assertEqual(invoke("PreInvocation"), {})
            (guard_dir / "guard-config.json").write_text(json.dumps({"enabled": True, "fail_mode": "closed"}))
            self.assertEqual(invoke("PreInvocation").get("terminationBehavior"), "terminate")

    def test_guard_install_uninstall_preserves_other_hooks_and_cli_commands(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            guard_dir = root / "guard"
            hooks_path = root / "config" / "hooks.json"
            hooks_path.parent.mkdir(parents=True)
            hooks_path.write_text(json.dumps({"custom-linter": {"PostToolUse": [{"type": "command", "command": "echo ok"}]}}))

            st = usage.install_quota_guard(fail_mode="closed", guard_dir=guard_dir, hooks_path=hooks_path)
            self.assertTrue(st["active"])
            self.assertEqual(st["fail_mode"], "closed")
            self.assertTrue((guard_dir / "agy-quota-guard.py").exists())
            hooks_data = json.loads(hooks_path.read_text())
            self.assertIn("custom-linter", hooks_data)
            self.assertIn("antigravity-usage-guard", hooks_data)
            backups = list(hooks_path.parent.glob("hooks.json.bak.*"))
            self.assertGreaterEqual(len(backups), 1)

            # Uninstall preserves custom-linter and removes only our namespace.
            st_off = usage.uninstall_quota_guard(guard_dir=guard_dir, hooks_path=hooks_path)
            self.assertFalse(st_off["hook_installed"])
            self.assertFalse(st_off["active"])
            hooks_after = json.loads(hooks_path.read_text())
            self.assertIn("custom-linter", hooks_after)
            self.assertNotIn("antigravity-usage-guard", hooks_after)

            # Corrupt hooks.json must be rejected safely without overwriting.
            hooks_path.write_text("{corrupt")
            with self.assertRaises(usage.RemoteSyncError):
                usage.install_quota_guard(guard_dir=guard_dir, hooks_path=hooks_path)
            self.assertEqual(hooks_path.read_text(), "{corrupt")

    def test_push_parses_policy_and_quota_check_url_derivation(self):
        self.assertEqual(
            usage.quota_check_url_from_push("https://panel.example.com/api/v1/usage/push", "dev-1"),
            "https://panel.example.com/api/v1/quota/check?device_id=dev-1",
        )
        # Mock opener returning policy in 200 response
        class _FakeResp:
            status = 200
            def __init__(self, raw):
                self._raw = raw
            def read(self, _n=-1):
                return self._raw
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False

        class _FakeOpener:
            def open(self, req, timeout=10):
                return _FakeResp(json.dumps({
                    "ok": True,
                    "stale": False,
                    "policy": {"policy_id": "p1", "decision": "warn", "allowed": True},
                }).encode("utf-8"))

        payload = {
            "schema_version": 1,
            "event_id": "evt-1",
            "trigger": "manual",
            "sent_at": "2026-12-06T08:00:00+08:00",
            "timezone": "Asia/Shanghai",
            "device": {"device_id": "dev-1", "client_version": "1.3.0", "platform": "linux"},
            "member": {},
            "usage": {},
        }
        res = usage.push_remote_sync_payload(payload, "https://panel.example.com/api/v1/usage/push", "tok", opener=_FakeOpener())
        self.assertEqual(res["status_code"], 200)
        self.assertFalse(res["stale"])
        self.assertEqual(res["policy"]["policy_id"], "p1")

    def test_guard_script_spaces_in_path_cli_guard_dir_and_readonly_telemetry(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "dir with 'quote' and spaces"
            guard_dir = root / "guard sub dir"
            hooks_path = root / "config dir" / "hooks.json"
            hooks_path.parent.mkdir(parents=True, mode=0o755)
            hooks_path.write_text("{}", encoding="utf-8")

            st = usage.install_quota_guard(
                fail_mode="closed",
                guard_dir=guard_dir,
                hooks_path=hooks_path,
                python_path=sys.executable,
            )
            self.assertTrue(st["active"])
            self.assertEqual(stat_mode := (hooks_path.parent.stat().st_mode & 0o777), 0o755, oct(stat_mode))
            self.assertEqual(guard_dir.stat().st_mode & 0o777, 0o700)

            hooks_obj = json.loads(hooks_path.read_text(encoding="utf-8"))
            pre_cmd = hooks_obj["antigravity-usage-guard"]["PreInvocation"][0]["command"]
            self.assertIn("--guard-dir", pre_cmd)

            # Execute hook command through /bin/sh WITHOUT AGY_USAGE_GUARD_DIR in env!
            clean_env = {k: v for k, v in os.environ.items() if k != "AGY_USAGE_GUARD_DIR"}
            proc_block = subprocess.run(
                ["/bin/sh", "-c", pre_cmd],
                input="{}",
                capture_output=True,
                text=True,
                env=clean_env,
                timeout=5,
            )
            self.assertEqual(proc_block.returncode, 0, proc_block.stderr)
            self.assertEqual(json.loads(proc_block.stdout).get("terminationBehavior"), "terminate")

            # Also verify --guard-dir=<path> equals syntax works without env var.
            installed_script = guard_dir / usage.QUOTA_GUARD_SCRIPT_FILENAME
            future = (datetime.now(usage.dt_timezone.utc) + timedelta(minutes=10)).isoformat()
            (guard_dir / "quota-policy.json").write_text(
                json.dumps({"guard_enabled": True, "allowed": True, "decision": "allow", "expires_at": future}),
                encoding="utf-8",
            )
            proc_eq = subprocess.run(
                [sys.executable, str(installed_script), "PreInvocation", f"--guard-dir={guard_dir}"],
                input="{}",
                capture_output=True,
                text=True,
                env=clean_env,
                timeout=5,
            )
            self.assertEqual(proc_eq.returncode, 0, proc_eq.stderr)
            self.assertEqual(json.loads(proc_eq.stdout), {})

            # Read-only guard_dir telemetry write failure must NEVER override decided block reply.
            (guard_dir / "quota-policy.json").write_text(
                json.dumps({
                    "guard_enabled": True,
                    "allowed": False,
                    "decision": "block",
                    "expires_at": future,
                    "user_message": "blocked-ro",
                }),
                encoding="utf-8",
            )
            os.chmod(guard_dir, 0o500)
            try:
                proc_ro = subprocess.run(
                    [sys.executable, str(installed_script), "PreInvocation", "--guard-dir", str(guard_dir)],
                    input=json.dumps({"conversationId": "c-ro"}),
                    capture_output=True,
                    text=True,
                    env=clean_env,
                    timeout=5,
                )
                self.assertEqual(proc_ro.returncode, 0, proc_ro.stderr)
                ro_reply = json.loads(proc_ro.stdout)
                self.assertEqual(ro_reply.get("terminationBehavior"), "terminate")
                self.assertEqual(ro_reply["injectSteps"][0]["errorMessage"]["userMessage"], "blocked-ro")
            finally:
                os.chmod(guard_dir, 0o700)

    def test_stop_hook_respects_local_disabled_and_suggested_interval(self):
        with tempfile.TemporaryDirectory() as tmp:
            guard_dir = Path(tmp) / "guard"
            guard_dir.mkdir(mode=0o700)
            script = Path(__file__).resolve().parent.parent / "scripts" / "agy_quota_guard.py"
            future = (datetime.now(usage.dt_timezone.utc) + timedelta(minutes=10)).isoformat()
            (guard_dir / "quota-policy.json").write_text(
                json.dumps({
                    "guard_enabled": True,
                    "allowed": False,
                    "decision": "block",
                    "highest_ratio": 1.1,
                    "suggested_sync_interval_seconds": 60,
                    "expires_at": future,
                }),
                encoding="utf-8",
            )
            (guard_dir / "guard-config.json").write_text(json.dumps({"enabled": False, "fail_mode": "open"}), encoding="utf-8")
            env = dict(os.environ, AGY_USAGE_GUARD_DIR=str(guard_dir))
            p_disabled = subprocess.run([sys.executable, str(script), "Stop"], input="{}", capture_output=True, text=True, env=env, timeout=5)
            self.assertEqual(p_disabled.returncode, 0)
            self.assertFalse((guard_dir / "sync-now.trigger").exists())

            (guard_dir / "guard-config.json").write_text(json.dumps({"enabled": True, "fail_mode": "open"}), encoding="utf-8")
            (guard_dir / "quota-policy.json").write_text(
                json.dumps({
                    "guard_enabled": True,
                    "allowed": True,
                    "decision": "allow",
                    "highest_ratio": 0.7,
                    "suggested_sync_interval_seconds": 60,
                    "expires_at": future,
                }),
                encoding="utf-8",
            )
            p_trig = subprocess.run([sys.executable, str(script), "Stop"], input="{}", capture_output=True, text=True, env=env, timeout=5)
            self.assertEqual(p_trig.returncode, 0)
            trig = guard_dir / "sync-now.trigger"
            self.assertTrue(trig.exists())
            self.assertEqual(trig.stat().st_mode & 0o777, 0o600)

    def test_quota_check_url_symlink_refusal_backup_cap_and_tui_badge_expiration(self):
        self.assertEqual(
            usage.quota_check_url_from_push("https://panel.example.com/proxy/api/v1/usage/push/", "dev-1"),
            "https://panel.example.com/proxy/api/v1/quota/check?device_id=dev-1",
        )
        with self.assertRaises(usage.RemoteSyncError):
            usage.quota_check_url_from_push("https://panel.example.com/api/v1/usage/push", "  ")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            guard_dir = root / "guard"
            hooks_path = root / "config" / "hooks.json"
            hooks_path.parent.mkdir(parents=True)
            hooks_path.write_text("{}", encoding="utf-8")

            for _ in range(7):
                usage.install_quota_guard(fail_mode="open", guard_dir=guard_dir, hooks_path=hooks_path, python_path=sys.executable)
            backups = list(hooks_path.parent.glob("hooks.json.bak.*"))
            self.assertLessEqual(len(backups), 5)

            # Symlink hooks.json must be rejected.
            target = root / "real.json"
            target.write_text("{}", encoding="utf-8")
            hooks_path.unlink()
            hooks_path.symlink_to(target)
            with self.assertRaises(usage.RemoteSyncError):
                usage.install_quota_guard(fail_mode="open", guard_dir=guard_dir, hooks_path=hooks_path)

            # TUI badge respects guard-config disabled and expires_at expiration.
            with patch.dict(os.environ, {"AGY_USAGE_GUARD_DIR": str(guard_dir)}, clear=False):
                usage._TUI_BADGE_CACHE.update({"dir": None, "mtimes": None, "checked_at": 0.0, "badge": None})
                future = (datetime.now(usage.dt_timezone.utc) + timedelta(minutes=10)).isoformat()
                (guard_dir / "guard-config.json").write_text(json.dumps({"enabled": True, "fail_mode": "open"}), encoding="utf-8")
                (guard_dir / "quota-policy.json").write_text(
                    json.dumps({"guard_enabled": True, "decision": "warn", "highest_ratio": 0.85, "expires_at": future}),
                    encoding="utf-8",
                )
                badge = usage._tui_guard_badge()
                self.assertIsNotNone(badge)
                self.assertIn("预警", badge[0])

                past = (datetime.now(usage.dt_timezone.utc) - timedelta(minutes=1)).isoformat()
                (guard_dir / "quota-policy.json").write_text(
                    json.dumps({"guard_enabled": True, "decision": "block", "highest_ratio": 1.0, "expires_at": past}),
                    encoding="utf-8",
                )
                self.assertIsNone(usage._tui_guard_badge())

                (guard_dir / "quota-policy.json").write_text(
                    json.dumps({"guard_enabled": True, "decision": "block", "highest_ratio": 1.0, "expires_at": future}),
                    encoding="utf-8",
                )
                (guard_dir / "guard-config.json").write_text(json.dumps({"enabled": False, "fail_mode": "open"}), encoding="utf-8")
                self.assertIsNone(usage._tui_guard_badge())

    def test_worker_trigger_ignored_during_backoff_and_resets_fast_sync_without_policy(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            gemini = root / "gemini"
            gemini.mkdir()
            guard_dir = root / "guard"
            guard_dir.mkdir(mode=0o700)
            cfg_path = root / "remote-sync.json"
            cfg_path.write_text(
                json.dumps({
                    "enabled": True,
                    "endpoint_url": "https://panel.example.com/api/v1/usage/push",
                    "token": "tok-test",
                    "interval_minutes": 15,
                    "device_id": "dev-w-1",
                }),
                encoding="utf-8",
            )
            trigger_file = guard_dir / "sync-now.trigger"
            calls = []

            class _Resp:
                def __init__(self, body):
                    self.status = 200
                    self._body = body
                def getcode(self):
                    return 200
                def read(self, _n=-1):
                    return self._body
                def __enter__(self):
                    return self
                def __exit__(self, *args):
                    return False

            class _Opener:
                def __init__(self):
                    self.mode = "ok_policy"
                def open(self, req, timeout=10):
                    if req.get_method() == "GET":
                        return CycleResponse()
                    calls.append(self.mode)
                    if self.mode == "fail":
                        raise usage.urllib_error.URLError("boom")
                    if self.mode == "ok_policy":
                        future = (datetime.now(usage.dt_timezone.utc) + timedelta(minutes=10)).isoformat()
                        return _Resp(json.dumps({
                            "ok": True,
                            "policy": {
                                "policy_schema_version": 1,
                                "policy_id": "p-fast",
                                "device_id": "dev-w-1",
                                "guard_enabled": True,
                                "allowed": True,
                                "decision": "warn",
                                "fail_mode": "open",
                                "highest_ratio": 0.9,
                                "suggested_sync_interval_seconds": 30,
                                "issued_at": "2026-12-06T10:00:00+08:00",
                                "expires_at": future,
                                "ttl_seconds": 600,
                            },
                        }).encode("utf-8"))
                    return _Resp(b'{"ok":true}')

            opener = _Opener()
            stopped = usage.Event()
            with patch.dict(os.environ, {"AGY_USAGE_GUARD_DIR": str(guard_dir)}, clear=False), \
                 patch.object(usage, "current_accounts", return_value=[]), \
                 patch.object(usage, "remote_sync_backoff_seconds", return_value=0.4):
                worker = usage.RemoteSyncWorker(gemini, ZoneInfo("Asia/Shanghai"), stopped, config_path=cfg_path, opener=opener)
                worker.start()
                worker.update_cache({}, 0)
                deadline = time.monotonic() + 3.0
                while len(calls) < 1 and time.monotonic() < deadline:
                    time.sleep(0.02)
                self.assertEqual(len(calls), 1)

                # Trigger fails -> enters backoff; writing trigger while in backoff must NOT cause immediate retry.
                opener.mode = "fail"
                trigger_file.write_text("1", encoding="utf-8")
                os.utime(trigger_file, None)
                deadline = time.monotonic() + 3.0
                while len(calls) < 2 and time.monotonic() < deadline:
                    time.sleep(0.02)
                self.assertEqual(len(calls), 2)
                time.sleep(0.05)
                trigger_file.write_text("2", encoding="utf-8")
                time.sleep(0.15)
                self.assertEqual(len(calls), 2)

                # Once backoff elapses, a 200 response without `policy` succeeds and resets fast-sync interval.
                opener.mode = "ok_no_policy"
                deadline = time.monotonic() + 3.0
                while len(calls) < 3 and time.monotonic() < deadline:
                    time.sleep(0.02)
                self.assertGreaterEqual(len(calls), 3)
                stopped.set()
                worker.join(timeout=2.0)

    def test_loopback_and_transient_backoff_schedule(self):
        self.assertTrue(usage.is_loopback_endpoint("http://localhost:8080/push"))
        self.assertTrue(usage.is_loopback_endpoint("http://127.0.0.1:8080/push"))
        self.assertTrue(usage.is_loopback_endpoint("http://127.2.3.4/push"))
        self.assertTrue(usage.is_loopback_endpoint("http://[::1]:8080/push"))
        self.assertTrue(usage.is_loopback_endpoint("http://panel.localhost/push"))
        self.assertFalse(usage.is_loopback_endpoint("https://panel.example.com/push"))

        self.assertEqual(usage.remote_sync_backoff_seconds(5, 1, is_transient=True), 15)
        self.assertEqual(usage.remote_sync_backoff_seconds(5, 2, is_transient=True), 30)
        self.assertEqual(usage.remote_sync_backoff_seconds(5, 3, is_transient=True), 60)
        self.assertEqual(usage.remote_sync_backoff_seconds(5, 4, is_transient=True), 120)
        self.assertEqual(usage.remote_sync_backoff_seconds(5, 5, is_transient=True), 300)
        self.assertEqual(usage.remote_sync_backoff_seconds(5, 6, is_transient=True), 600)
        self.assertEqual(usage.remote_sync_backoff_seconds(5, 7, is_transient=True), 900)
        self.assertEqual(usage.remote_sync_backoff_seconds(5, 20, is_transient=True), 900)
        self.assertEqual(usage.remote_sync_backoff_seconds(5, 2, is_transient=False), 1200)

    def test_probe_network_state_proc_routes_and_fingerprint(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            route_file = root / "route"
            v6_file = root / "ipv6_route"
            sys_net = root / "sys_net"
            resolv = root / "resolv.conf"

            (sys_net / "wlan0").mkdir(parents=True)
            (sys_net / "wlan0" / "operstate").write_text("up\n", encoding="utf-8")
            (sys_net / "wlan0" / "carrier").write_text("1\n", encoding="utf-8")
            (sys_net / "lo").mkdir(parents=True)
            (sys_net / "lo" / "operstate").write_text("unknown\n", encoding="utf-8")
            resolv.write_text("nameserver 1.1.1.1\n", encoding="utf-8")

            # Active route on wlan0 -> reachable
            route_file.write_text(
                "Iface\tDestination\tGateway\tFlags\tRefCnt\tUse\tMetric\tMask\tMTU\tWindow\tIRTT\n"
                "wlan0\t00000000\t0101A8C0\t0003\t0\t0\t600\t00000000\t0\t0\t0\n",
                encoding="utf-8",
            )
            v6_file.write_text("", encoding="utf-8")
            with patch.object(usage, "_udp_local_source_ip", return_value=(True, "192.168.1.10")):
                st1 = usage.probe_network_state(
                    "https://panel.example.com/api/v1/usage/push",
                    proc_route_path=route_file,
                    proc_ipv6_route_path=v6_file,
                    sys_net_path=sys_net,
                    resolv_paths=(resolv,),
                )
            self.assertTrue(st1.is_reachable)

            # Route / gateway / DNS change changes fingerprint
            route_file.write_text(
                "Iface\tDestination\tGateway\tFlags\tRefCnt\tUse\tMetric\tMask\tMTU\tWindow\tIRTT\n"
                "wlan0\t00000000\t0102A8C0\t0003\t0\t0\t600\t00000000\t0\t0\t0\n",
                encoding="utf-8",
            )
            with patch.object(usage, "_udp_local_source_ip", return_value=(True, "192.168.2.10")):
                st2 = usage.probe_network_state(
                    "https://panel.example.com/api/v1/usage/push",
                    proc_route_path=route_file,
                    proc_ipv6_route_path=v6_file,
                    sys_net_path=sys_net,
                    resolv_paths=(resolv,),
                )
            self.assertTrue(st2.is_reachable)
            self.assertNotEqual(st1.fingerprint, st2.fingerprint)

            # Interface goes down -> offline
            (sys_net / "wlan0" / "operstate").write_text("down\n", encoding="utf-8")
            st3 = usage.probe_network_state(
                "https://panel.example.com/api/v1/usage/push",
                proc_route_path=route_file,
                proc_ipv6_route_path=v6_file,
                sys_net_path=sys_net,
                resolv_paths=(resolv,),
            )
            self.assertFalse(st3.is_reachable)

            # Loopback bypasses offline state
            st_loop = usage.probe_network_state(
                "http://127.0.0.1:8080/api/v1/usage/push",
                proc_route_path=route_file,
                proc_ipv6_route_path=v6_file,
                sys_net_path=sys_net,
                resolv_paths=(resolv,),
            )
            self.assertTrue(st_loop.is_reachable)
            self.assertEqual(st_loop.fingerprint, "loopback")

    def test_worker_offline_pause_route_switch_and_wake_recovery(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            gemini = root / "gemini"
            gemini.mkdir()
            cfg_path = root / "remote-sync.json"
            cfg_path.write_text(
                json.dumps({
                    "enabled": True,
                    "endpoint_url": "https://panel.example.com/api/v1/usage/push",
                    "token": "tok-test",
                    "interval_minutes": 15,
                    "device_id": "dev-net-1",
                }),
                encoding="utf-8",
            )

            class _Resp:
                def __init__(self, status=200, body=b'{"ok":true}'):
                    self.status = status
                    self._body = body
                def getcode(self): return self.status
                def read(self, _n=-1): return self._body
                def __enter__(self): return self
                def __exit__(self, *args): return False

            calls = []
            mode = {"value": "ok"}

            class _Opener:
                def open(self, req, timeout=10):
                    if req.get_method() == "GET":
                        return CycleResponse()
                    calls.append(mode["value"])
                    if mode["value"] == "net_fail":
                        raise usage.urllib_error.URLError("network down")
                    if mode["value"] == "auth_fail":
                        raise usage.urllib_error.HTTPError(
                            req.full_url, 401, "Unauthorized", None, io.BytesIO(b'{"error":"bad token"}')
                        )
                    return _Resp()

            net_state = {"state": usage.NetworkState(is_reachable=False, fingerprint="offline")}
            clock = {"mono": 100.0, "boot": 100.0}
            stopped = usage.Event()

            def clock_fn():
                return time.monotonic(), time.monotonic() + (clock["boot"] - clock["mono"])

            with patch.object(usage, "current_accounts", return_value=[]):
                worker = usage.RemoteSyncWorker(
                    gemini,
                    ZoneInfo("Asia/Shanghai"),
                    stopped,
                    config_path=cfg_path,
                    opener=_Opener(),
                    network_probe=lambda _url: net_state["state"],
                    recovery_debounce=0.05,
                    wake_recovery_delay=0.05,
                    clock_source=clock_fn,
                )
                worker.start()
                worker.update_cache({}, 0)

                # 1. Offline: records status="offline", does not push
                deadline = time.monotonic() + 2.0
                while time.monotonic() < deadline:
                    st = usage.load_remote_sync_state(cfg_path)
                    if st.get("status") == "offline":
                        break
                    time.sleep(0.02)
                self.assertEqual(usage.load_remote_sync_state(cfg_path).get("status"), "offline")
                self.assertEqual(len(calls), 0)

                # 2. Online transition -> debounced automatic push -> status="ok"
                net_state["state"] = usage.NetworkState(is_reachable=True, fingerprint="wifi-1")
                deadline = time.monotonic() + 3.0
                while len(calls) < 1 and time.monotonic() < deadline:
                    time.sleep(0.02)
                self.assertGreaterEqual(len(calls), 1)
                deadline = time.monotonic() + 2.0
                while time.monotonic() < deadline:
                    st = usage.load_remote_sync_state(cfg_path)
                    if st.get("status") == "ok":
                        break
                    time.sleep(0.02)
                self.assertEqual(usage.load_remote_sync_state(cfg_path).get("status"), "ok")

                # 3. Suspend / wake jump (boot advances +1200s while monotonic doesn't) -> recovery push
                before_wake = len(calls)
                clock["boot"] += 1200.0
                deadline = time.monotonic() + 3.0
                while len(calls) <= before_wake and time.monotonic() < deadline:
                    time.sleep(0.02)
                self.assertGreater(len(calls), before_wake)

                # 4. Transient failure enters backoff with next_retry_at; route switch recovers immediately
                import io
                mode["value"] = "net_fail"
                clock["boot"] += 1200.0
                net_state["state"] = usage.NetworkState(is_reachable=True, fingerprint="wifi-2")
                deadline = time.monotonic() + 3.0
                while time.monotonic() < deadline:
                    st = usage.load_remote_sync_state(cfg_path)
                    if st.get("status") == "error" and st.get("next_retry_at"):
                        break
                    time.sleep(0.02)
                err_state = usage.load_remote_sync_state(cfg_path)
                self.assertEqual(err_state.get("status"), "error")
                self.assertTrue(err_state.get("is_transient_error"))
                self.assertIsNotNone(err_state.get("next_retry_at"))

                mode["value"] = "ok"
                net_state["state"] = usage.NetworkState(is_reachable=True, fingerprint="vpn-3")
                deadline = time.monotonic() + 3.0
                while time.monotonic() < deadline:
                    st = usage.load_remote_sync_state(cfg_path)
                    if st.get("status") == "ok":
                        break
                    time.sleep(0.02)
                self.assertEqual(usage.load_remote_sync_state(cfg_path).get("status"), "ok")

                stopped.set()
                worker.join(timeout=2.0)

    def test_sync_status_cli_displays_offline_and_next_retry(self):
        script = Path(__file__).resolve().parent / "agy_usage.py"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg_path = root / "status-cfg" / "remote-sync.json"
            cfg_path.parent.mkdir(parents=True)
            cfg_path.write_text(json.dumps({
                "enabled": True,
                "endpoint_url": "https://panel.example.com/api/v1/usage/push",
                "token": "",
                "interval_minutes": 5,
                "device_id": "dev-status-1",
            }), encoding="utf-8")
            state_path = usage.remote_sync_state_path(cfg_path)

            state_path.write_text(json.dumps({
                "status": "offline",
                "last_attempt_at": "2026-12-08T09:00:00+08:00",
                "last_success_at": "2026-12-08T08:55:00+08:00",
                "last_error": "网络连接不可用",
            }), encoding="utf-8")
            res_offline = subprocess.run(
                [sys.executable, str(script), "sync", "status", "--config", str(cfg_path)],
                capture_output=True, text=True, env={**os.environ, "HOME": str(root)},
            )
            self.assertEqual(res_offline.returncode, 0, res_offline.stderr)
            self.assertIn("等待网络恢复（离线）", res_offline.stdout)
            self.assertIn("上次成功  2026-12-08T08:55:00+08:00", res_offline.stdout)

            state_path.write_text(json.dumps({
                "status": "error",
                "last_attempt_at": "2026-12-08T09:00:00+08:00",
                "last_error": "连接超时",
                "next_retry_at": "2026-12-08T09:00:15+08:00",
            }), encoding="utf-8")
            res_error = subprocess.run(
                [sys.executable, str(script), "sync", "status", "--config", str(cfg_path)],
                capture_output=True, text=True, env={**os.environ, "HOME": str(root)},
            )
            self.assertEqual(res_error.returncode, 0, res_error.stderr)
            self.assertIn("下次重试  2026-12-08T09:00:15+08:00", res_error.stdout)


class LinuxHardeningAndReliabilityTests(unittest.TestCase):
    @staticmethod
    def _response_line(input_tokens, timestamp="2026-01-01T16:30:00Z", model="MODEL"):
        return json.dumps({
            "type": "PLANNER_RESPONSE",
            "created_at": timestamp,
            "model": model,
            "input_tokens": input_tokens,
        })

    def test_remote_sync_worker_offset_clock_source_stays_in_clock_domain(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            gemini = root / "gemini"
            gemini.mkdir()
            cfg_path = root / "remote-sync.json"
            cfg_path.write_text(json.dumps({
                "enabled": True,
                "endpoint_url": "https://panel.example.com/api/v1/usage/push",
                "token": "tok-clock",
                "interval_minutes": 15,
                "device_id": "dev-clock-1",
            }), encoding="utf-8")

            calls = []

            class _Resp:
                status = 200
                def getcode(self): return 200
                def read(self, _n=-1): return b'{"ok":true}'
                def __enter__(self): return self
                def __exit__(self, *args): return False

            class _Opener:
                def open(self, req, timeout=10):
                    if req.get_method() == "GET":
                        return CycleResponse()
                    calls.append(time.monotonic())
                    return _Resp()

            # Offset monotonic clock by +100000s relative to real time.monotonic().
            # Before the fix, `next_push_at = monotonic() + delay` fell far behind `now_mono`
            # and triggered an immediate tight push loop on every tick.
            offset = 100000.0
            stopped = usage.Event()
            with patch.object(usage, "current_accounts", return_value=[]):
                worker = usage.RemoteSyncWorker(
                    gemini,
                    ZoneInfo("Asia/Shanghai"),
                    stopped,
                    config_path=cfg_path,
                    opener=_Opener(),
                    clock_source=lambda: (time.monotonic() + offset, time.monotonic() + offset),
                )
                worker.start()
                worker.update_cache({}, 0)
                deadline = time.monotonic() + 2.0
                while len(calls) < 1 and time.monotonic() < deadline:
                    time.sleep(0.02)
                self.assertEqual(len(calls), 1)
                time.sleep(0.25)
                self.assertEqual(len(calls), 1)
                stopped.set()
                worker.join(timeout=2.0)

    def test_probe_network_state_filters_virtual_interfaces_for_reachability_and_fingerprint(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            route_file = root / "route"
            v6_file = root / "ipv6_route"
            sys_net = root / "sys_net"
            resolv = root / "resolv.conf"
            resolv.write_text("nameserver 1.1.1.1\n", encoding="utf-8")

            for iface in ("docker0", "veth1234", "br-net0", "virbr0", "cni0", "flannel.1", "podman0", "kube-ipvs0"):
                (sys_net / iface).mkdir(parents=True)
                (sys_net / iface / "operstate").write_text("up\n", encoding="utf-8")
                (sys_net / iface / "carrier").write_text("1\n", encoding="utf-8")

            route_file.write_text(
                "Iface\tDestination\tGateway\tFlags\tRefCnt\tUse\tMetric\tMask\tMTU\tWindow\tIRTT\n"
                "docker0\t000011AC\t00000000\t0003\t0\t0\t0\t0000FFFF\t0\t0\t0\n"
                "br-net0\t000012AC\t00000000\t0003\t0\t0\t0\t0000FFFF\t0\t0\t0\n"
                "veth1234\t000013AC\t00000000\t0003\t0\t0\t0\t0000FFFF\t0\t0\t0\n"
                "virbr0\t007AA8C0\t00000000\t0003\t0\t0\t0\t00FFFFFF\t0\t0\t0\n",
                encoding="utf-8",
            )
            v6_file.write_text(
                "fe800000000000000000000000000000 40 00000000000000000000000000000000 00 00000000000000000000000000000000 00000100 0 0 00000001 docker0\n",
                encoding="utf-8",
            )

            st_docker_only = usage.probe_network_state(
                "https://panel.example.com/api/v1/usage/push",
                proc_route_path=route_file,
                proc_ipv6_route_path=v6_file,
                sys_net_path=sys_net,
                resolv_paths=(resolv,),
            )
            self.assertFalse(st_docker_only.is_reachable)

            # Adding an active physical interface makes it reachable; virtual iface churn does not change fingerprint.
            (sys_net / "wlan0").mkdir(parents=True)
            (sys_net / "wlan0" / "operstate").write_text("up\n", encoding="utf-8")
            (sys_net / "wlan0" / "carrier").write_text("1\n", encoding="utf-8")
            route_file.write_text(
                route_file.read_text(encoding="utf-8")
                + "wlan0\t00000000\t0101A8C0\t0003\t0\t0\t600\t00000000\t0\t0\t0\n",
                encoding="utf-8",
            )
            with patch.object(usage, "_udp_local_source_ip", return_value=(True, "192.168.1.10")):
                st_with_docker = usage.probe_network_state(
                    "https://panel.example.com/api/v1/usage/push",
                    proc_route_path=route_file,
                    proc_ipv6_route_path=v6_file,
                    sys_net_path=sys_net,
                    resolv_paths=(resolv,),
                )
                (sys_net / "veth9999").mkdir(parents=True)
                (sys_net / "veth9999" / "operstate").write_text("up\n", encoding="utf-8")
                (sys_net / "veth9999" / "carrier").write_text("1\n", encoding="utf-8")
                st_after_veth_flap = usage.probe_network_state(
                    "https://panel.example.com/api/v1/usage/push",
                    proc_route_path=route_file,
                    proc_ipv6_route_path=v6_file,
                    sys_net_path=sys_net,
                    resolv_paths=(resolv,),
                )
            self.assertTrue(st_with_docker.is_reachable)
            self.assertEqual(st_with_docker.fingerprint, st_after_veth_flap.fingerprint)

    def test_worker_permanent_error_backoff_and_anti_starvation_and_dns_timeout(self):
        import io
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            gemini = root / "gemini"
            gemini.mkdir()
            cfg_path = root / "remote-sync.json"
            cfg_path.write_text(json.dumps({
                "enabled": True,
                "endpoint_url": "https://panel.example.com/api/v1/usage/push",
                "token": "tok-perm",
                "interval_minutes": 15,
                "device_id": "dev-perm-1",
            }), encoding="utf-8")

            calls = []
            mode = {"value": "auth_fail"}

            class _Resp:
                status = 200
                def getcode(self): return 200
                def read(self, _n=-1): return b'{"ok":true}'
                def __enter__(self): return self
                def __exit__(self, *args): return False

            class _Opener:
                def open(self, req, timeout=10):
                    if req.get_method() == "GET":
                        return CycleResponse()
                    calls.append(mode["value"])
                    if mode["value"] == "auth_fail":
                        raise usage.urllib_error.HTTPError(
                            req.full_url, 401, "Unauthorized", None, io.BytesIO(b'{"error":"bad token"}')
                        )
                    if mode["value"] == "dns_hang":
                        time.sleep(0.5)
                    return _Resp()

            net_state = {"state": usage.NetworkState(is_reachable=True, fingerprint="wifi-a")}
            clock = {"mono": 100.0, "boot": 100.0}

            class _VirtualStopped:
                def __init__(self):
                    self._flag = False
                def is_set(self):
                    return self._flag
                def set(self):
                    self._flag = True
                def wait(self, timeout=None):
                    if not self._flag and timeout is not None and timeout > 0:
                        clock["mono"] += timeout
                        clock["boot"] += timeout
                    time.sleep(0.002)
                    return self._flag

            stopped = _VirtualStopped()
            flaps = {"remaining": 0, "idx": 1}

            def probe_fn(_url):
                if flaps["remaining"] > 0:
                    flaps["remaining"] -= 1
                    flaps["idx"] += 1
                    net_state["state"] = usage.NetworkState(is_reachable=True, fingerprint=f"flap-{flaps['idx']}")
                return net_state["state"]

            with patch.object(usage, "current_accounts", return_value=[]):
                worker = usage.RemoteSyncWorker(
                    gemini,
                    ZoneInfo("Asia/Shanghai"),
                    stopped,
                    config_path=cfg_path,
                    opener=_Opener(),
                    network_probe=probe_fn,
                    recovery_debounce=4.0,
                    wake_recovery_delay=4.0,
                    clock_source=lambda: (clock["mono"], clock["boot"]),
                    push_timeout=0.08,
                )
                worker.start()
                worker.update_cache({}, 0)

                deadline = time.monotonic() + 2.0
                while len(calls) < 1 and time.monotonic() < deadline:
                    time.sleep(0.01)
                self.assertEqual(len(calls), 1)
                deadline = time.monotonic() + 2.0
                while time.monotonic() < deadline:
                    st = usage.load_remote_sync_state(cfg_path)
                    if st.get("status") == "error" and st.get("consecutive_failures") == 1:
                        break
                    time.sleep(0.01)
                self.assertFalse(usage.load_remote_sync_state(cfg_path).get("is_transient_error"))

                # Route switch and wake jump MUST NOT bypass permanent (401) backoff.
                net_state["state"] = usage.NetworkState(is_reachable=True, fingerprint="wifi-b")
                clock["boot"] += 1200.0
                time.sleep(0.05)
                self.assertEqual(len(calls), 1)

                # Coming back online from offline DOES trigger recovery, and continuous 2s flaps
                # cannot starve pending recovery past the max(debounce*3, 10s) = 12s cap.
                mode["value"] = "ok"
                net_state["state"] = usage.NetworkState(is_reachable=False, fingerprint="offline")
                deadline = time.monotonic() + 2.0
                while time.monotonic() < deadline:
                    if usage.load_remote_sync_state(cfg_path).get("status") == "offline":
                        break
                    time.sleep(0.01)
                self.assertEqual(usage.load_remote_sync_state(cfg_path).get("status"), "offline")

                flaps["remaining"] = 10
                online_start_mono = clock["mono"]
                net_state["state"] = usage.NetworkState(is_reachable=True, fingerprint="flap-1")
                deadline = time.monotonic() + 3.0
                while len(calls) < 2 and time.monotonic() < deadline:
                    time.sleep(0.01)
                self.assertGreaterEqual(len(calls), 2)
                self.assertLessEqual(clock["mono"] - online_start_mono, 15.0)

                # DNS / connect hang exceeding push_timeout raises transient timeout error promptly.
                mode["value"] = "dns_hang"
                with self.assertRaises(usage.RemoteSyncError) as ctx:
                    worker._push_with_deadline(
                        {"schema_version": 1, "event_id": "e1", "device": {"device_id": "dev-1", "client_version": "1.0", "platform": "linux"}},
                        "https://panel.example.com/api/v1/usage/push",
                        "tok-perm",
                    )
                self.assertTrue(ctx.exception.is_transient)
                self.assertIn("超时", ctx.exception.message)

                stopped.set()
                worker.join(timeout=2.0)

    def test_incremental_transcript_tailing_partial_writes_and_truncation(self):
        with tempfile.TemporaryDirectory() as tmp:
            gemini = Path(tmp) / ".gemini"
            cli_path = gemini / "antigravity-cli/brain/sess-1/.system_generated/logs/transcript_full.jsonl"
            cli_path.parent.mkdir(parents=True, exist_ok=True)
            now = datetime(2026, 1, 2, 8, tzinfo=ZoneInfo("Asia/Shanghai"))
            scanner = usage.Scanner(gemini)

            line1 = self._response_line(10) + "\n"
            cli_path.write_text(line1, encoding="utf-8")
            rep1 = scanner.scan(now)["reports"]["all"]["today"]
            self.assertEqual(rep1["overall"]["total_tokens"], 10)

            # Active partial line write without newline must NOT advance offset past line1.
            line2 = self._response_line(25) + "\n"
            half = len(line2) // 2
            with cli_path.open("a", encoding="utf-8") as fh:
                fh.write(line2[:half])
            rep2 = scanner.scan(now)["reports"]["all"]["today"]
            self.assertEqual(rep2["overall"]["total_tokens"], 10)
            key = (cli_path, "cli", "sess-1")
            self.assertEqual(scanner._tail_cache[key].offset, len(line1.encode("utf-8")))

            # Finishing line2 reads incrementally from line1's end offset via os.lseek.
            with cli_path.open("a", encoding="utf-8") as fh:
                fh.write(line2[half:])
            lseek_offsets = []
            orig_lseek = os.lseek
            def spy_lseek(fd, pos, how):
                lseek_offsets.append(pos)
                return orig_lseek(fd, pos, how)

            with patch.object(usage.os, "lseek", side_effect=spy_lseek):
                rep3 = scanner.scan(now)["reports"]["all"]["today"]
            self.assertEqual(rep3["overall"]["total_tokens"], 35)
            self.assertEqual(lseek_offsets, [len(line1.encode("utf-8"))])

            # Truncation with smaller size resets offset to 0 and reloads new contents.
            line3 = self._response_line(7) + "\n"
            with cli_path.open("w", encoding="utf-8") as fh:
                fh.write(line3)
            rep4 = scanner.scan(now)["reports"]["all"]["today"]
            self.assertEqual(rep4["overall"]["total_tokens"], 7)

    def test_serve_resilient_to_enospc_and_unexpected_errors(self):
        import errno
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            gemini = root / ".gemini"
            gemini.mkdir()
            runtime = root / "run"
            runtime.mkdir(mode=0o700)

            attempts = {"count": 0}
            seen_cache = []

            class _FakeWorker:
                def __init__(self, *args, **kwargs):
                    self.stopped = args[2]
                def start(self):
                    pass
                def update_cache(self, cache, failures):
                    seen_cache.append((cache, failures))
                def join(self, timeout=None):
                    pass

            def fake_write_snapshot(_dir, _snap):
                attempts["count"] += 1
                if attempts["count"] == 1:
                    raise OSError(errno.ENOSPC, "No space left on device")
                if attempts["count"] == 2:
                    raise RuntimeError("transient serializer boom")

            with patch.dict(os.environ, {"XDG_RUNTIME_DIR": str(runtime)}, clear=False), \
                 patch.object(usage, "RemoteSyncWorker", _FakeWorker), \
                 patch.object(usage, "write_snapshot", side_effect=fake_write_snapshot), \
                 patch.object(usage, "INTERVAL", 0.02):
                def _stop_soon():
                    deadline = time.monotonic() + 2.0
                    while attempts["count"] < 3 and time.monotonic() < deadline:
                        time.sleep(0.01)
                    signal.raise_signal(signal.SIGTERM)
                stopper = usage.Thread(target=_stop_soon, daemon=True)
                stopper.start()
                usage.serve(gemini, ZoneInfo("Asia/Shanghai"))
                stopper.join(timeout=1.0)
            self.assertGreaterEqual(attempts["count"], 3)
            self.assertGreaterEqual(len(seen_cache), 3)

    def test_dashboard_idle_redraw_skipped_and_main_broken_pipe_and_account_pool(self):
        # 1. Dashboard.run skips window.erase() during idle ticks.
        with tempfile.TemporaryDirectory() as tmp:
            gemini = Path(tmp) / ".gemini"
            gemini.mkdir()

            class _CountingWindow(FakeWindow):
                def __init__(self, rows, cols):
                    self.erase_calls = 0
                    self.getch_calls = 0
                    super().__init__(rows, cols)
                def erase(self):
                    self.erase_calls += 1
                    super().erase()
                def timeout(self, _ms):
                    pass
                def getch(self):
                    self.getch_calls += 1
                    return ord("q") if self.getch_calls >= 6 else -1

            win = _CountingWindow(26, 100)
            ticks = iter([100.0 + i * 0.001 for i in range(40)])
            with patch.object(usage.curses, "has_colors", lambda: False), \
                 patch.object(usage.curses, "set_escdelay", lambda _value: None, create=True), \
                 patch.object(usage, "monotonic", side_effect=lambda: next(ticks, 100.5)), \
                 patch.object(usage, "_tui_guard_badge", return_value=None), \
                 patch.object(usage.curses, "doupdate", lambda: None):
                board = usage.Dashboard(win, gemini, ZoneInfo("Asia/Shanghai"), "today", "all")
                board.snapshot = usage.Scanner(gemini).scan(datetime(2026, 1, 2, 8, tzinfo=ZoneInfo("Asia/Shanghai")))
                board.accounts = []
                board.pending_accounts = False
                board.pending_usage = False
                board.auto_update_started = True
                board.next_refresh = 1e12
                board.next_accounts = 1e12
                board.retarget(usage.monotonic(), "switch")
                board.meter_at = -1e9
                # Advance past tween durations first so board is completely idle.
                board.total = usage.Tween(0, 0, 90.0, 0.1)
                board.scale = usage.Tween(0, 0, 90.0, 0.1)
                board.bars = [usage.Tween(0, 0, 90.0, 0.1)]
                board.composition = [usage.Tween(0, 0, 90.0, 0.1) for _ in range(3)]
                board.tabs(3, 2, 96, 90.0)  # Settle the active range at its actual tab position.
                board.hero_text = board.fmt(0)
                board.flash.clear()
                win.erase_calls = 0
                board.run()
            self.assertEqual(win.getch_calls, 6)
            self.assertLessEqual(win.erase_calls, 1)

        # 2. main() handles BrokenPipeError cleanly and exits 0.
        with patch.object(usage, "_main_impl", side_effect=BrokenPipeError("broken pipe")):
            self.assertEqual(usage.main(), 0)

        # 3. current_accounts reuses bounded module-level pool.
        with tempfile.TemporaryDirectory() as tmp:
            gemini = Path(tmp) / ".gemini"
            daemon_dir = gemini / "antigravity" / "daemon"
            daemon_dir.mkdir(parents=True)
            (daemon_dir / "ls_aaaaaaaa.json").write_text("{}")
            (daemon_dir / "ls_bbbbbbbb.json").write_text("{}")
            with patch.object(usage, "_query_account_endpoint", return_value=None):
                self.assertEqual(usage.current_accounts(gemini), [])
                pool1 = usage._ACCOUNT_PROBE_POOL
                self.assertEqual(usage.current_accounts(gemini), [])
                pool2 = usage._ACCOUNT_PROBE_POOL
            self.assertIsNotNone(pool1)
            self.assertIs(pool1, pool2)
            self.assertEqual(pool1._max_workers, 4)

    def test_guard_script_disabled_expired_allow_steady_allow_skip_and_reboot_monotonic(self):
        repo_root = Path(__file__).resolve().parent.parent
        canonical = (repo_root / "scripts" / "agy_quota_guard.py").read_text(encoding="utf-8")
        self.assertEqual(usage.QUOTA_GUARD_SCRIPT_SOURCE, canonical)

        import importlib.util
        spec = importlib.util.spec_from_file_location("agy_quota_guard_mod", repo_root / "scripts" / "agy_quota_guard.py")
        guard_mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(guard_mod)

        with tempfile.TemporaryDirectory() as tmp:
            guard_dir = Path(tmp) / "guard"
            guard_dir.mkdir(mode=0o700)
            past = (datetime.now(usage.dt_timezone.utc) - timedelta(hours=1)).isoformat()

            # 1. Expired policy with fail_mode=closed MUST allow when guard_enabled=False or decision=disabled.
            (guard_dir / "guard-config.json").write_text(json.dumps({"enabled": True, "fail_mode": "closed"}))
            for disabled_policy in (
                {"guard_enabled": False, "decision": "allow", "expires_at": past},
                {"guard_enabled": True, "decision": "disabled", "expires_at": past},
            ):
                (guard_dir / "quota-policy.json").write_text(json.dumps(disabled_policy))
                reply, meta = guard_mod._evaluate_pre_invocation(guard_dir, {})
                self.assertEqual(reply, {})
                self.assertEqual(meta["decision"], "allow")
                self.assertEqual(meta["reason"], "panel_guard_disabled")

            # 2. Steady allow skips lock & guard-state.json write within 60s.
            future = (datetime.now(usage.dt_timezone.utc) + timedelta(minutes=10)).isoformat()
            (guard_dir / "quota-policy.json").write_text(json.dumps({
                "guard_enabled": True, "allowed": True, "decision": "allow", "expires_at": future,
            }))
            reply1, meta1 = guard_mod._evaluate_pre_invocation(guard_dir, {})
            self.assertEqual(reply1, {})
            guard_mod._record_pre_invocation_outcome(guard_dir, {"conversationId": "c1"}, meta1)
            state_path = guard_dir / "guard-state.json"
            lock_path = guard_dir / "guard.lock"
            self.assertTrue(state_path.exists())
            first_stat = state_path.stat()
            lock_path.unlink(missing_ok=True)

            reply2, meta2 = guard_mod._evaluate_pre_invocation(guard_dir, {})
            guard_mod._record_pre_invocation_outcome(guard_dir, {"conversationId": "c2"}, meta2)
            second_stat = state_path.stat()
            self.assertEqual((first_stat.st_ino, first_stat.st_mtime_ns), (second_stat.st_ino, second_stat.st_mtime_ns))
            self.assertFalse(lock_path.exists())

            # 3. Monotonic loop window resets stale pre-reboot timestamps (> now_mono).
            (guard_dir / "guard-rate.json").write_text(json.dumps({
                "c-reboot": [time.monotonic() + 50000.0] * 10,
            }))
            guard_mod._record_pre_invocation_outcome(
                guard_dir,
                {"conversationId": "c-reboot"},
                {"decision": "block", "reason": "quota_exceeded", "message": "stop"},
            )
            rates = json.loads((guard_dir / "guard-rate.json").read_text())
            self.assertEqual(len(rates["c-reboot"]), 1)

            # 4. _append_event appends via O_APPEND below 64KB and trims when exceeding 64KB.
            events_path = guard_dir / "guard-events.ndjson"
            events_path.unlink(missing_ok=True)
            guard_mod._append_event(events_path, {"event": "e1"})
            self.assertEqual(len(events_path.read_text().splitlines()), 1)
            # Pre-seed >64KB of lines and append one more -> compacts to MAX_EVENT_LINES.
            big_lines = "\n".join(json.dumps({"i": i, "pad": "x" * 200}) for i in range(350)) + "\n"
            events_path.write_text(big_lines, encoding="utf-8")
            self.assertGreater(events_path.stat().st_size, 64 * 1024)
            guard_mod._append_event(events_path, {"event": "final"})
            final_lines = events_path.read_text().splitlines()
            self.assertEqual(len(final_lines), guard_mod.MAX_EVENT_LINES)
            self.assertEqual(json.loads(final_lines[-1])["event"], "final")





