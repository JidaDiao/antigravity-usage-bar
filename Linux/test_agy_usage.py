from datetime import datetime, timedelta
from decimal import Decimal
import fcntl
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
        os.write(master, b"4")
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
        release = usage.CliReleaseInfo(
            version="1.2.0",
            tag_name="v1.2.0",
            title="Antigravity Usage Bar v1.2.0",
            html_url="https://github.com/JidaDiao/antigravity-usage-bar/releases/tag/v1.2.0",
            asset_name="agy-usage",
            download_url="https://github.com/JidaDiao/antigravity-usage-bar/releases/download/v1.2.0/agy-usage",
            asset_size=102400,
            inline_sha256="e" * 64,
        )

        with patch.object(usage.curses, "has_colors", lambda: False), \
                patch.object(usage.curses, "doupdate", lambda: None), \
                patch.object(usage.curses, "set_escdelay", lambda _value: None, create=True):
            win = FakeWindow(26, 108)
            board = usage.Dashboard(win, self.gemini, tz, "today", "all")
            board.screen.ascii = False
            board.auto_update_started = True
            board.snapshot = snapshot
            board.accounts = [{"name": "Alice", "email": "alice@example.com"}]
            board.update_state = "available"
            board.update_release = release
            board.retarget(0, "intro")
            board.render(5.0)
            lines = win.lines()
            self.assertIn("v1.2.0 · 按 V 更新", lines[1])
            self.assertIn("V 更新", lines[-1])

            # Pressing V triggers install and sets relaunch_target once background install finishes.
            with patch.object(usage, "install_cli_update", return_value={
                "status": "updated",
                "version": "1.2.0",
                "target": "/tmp/fake-agy-usage",
                "service_status": "not_applicable",
            }):
                board.handle_key(ord("v"), 6.0)
                deadline = time.monotonic() + 3.0
                while board.pending_update and time.monotonic() < deadline:
                    board.update(time.monotonic())
                    time.sleep(0.02)
            self.assertEqual(board.update_state, "updated")
            self.assertEqual(board.relaunch_target, "/tmp/fake-agy-usage")

            # Narrow terminal keeps account names intact without overflowing into badge.
            narrow = FakeWindow(18, 40)
            board2 = usage.Dashboard(narrow, self.gemini, tz, "today", "all")
            board2.screen.ascii = False
            board2.auto_update_started = True
            board2.snapshot = snapshot
            board2.accounts = [
                {"name": "Alice", "email": "alice@example.com"},
                {"name": "Bob", "email": "bob@example.com"},
            ]
            board2.update_state = "available"
            board2.update_release = release
            board2.retarget(0, "intro")
            board2.render(5.0)
            self.assertIn("Alice   ● Bob", narrow.lines()[1])
