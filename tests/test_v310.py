"""Tests for AgentMailroom v3.1.0 features (Shared Commons).

Covers:
1. Module A (Kernel mailroom kb): CRUD, SHA-256 attachment verification & tamper detection,
   --supersede archival, verify guard against modified files, deprecate/restore, pin/unpin,
   and token-saving catchup --client compact [共享库索引] filtering.
2. Module D (Closed council verdicts): non-participant isolation kept strict during blind/open
   rounds, full read-only + --verdict-only access once closed, and idempotent --to-kb distillation.
3. Module C (Watchdogs & Playbooks): default --timeout 120, --stop-file smooth exit in
   claude_code_watchdog.py, configurable --timeout 120 in agy_watch_once.py, PLAYBOOKS.md existence.
4. Module B (Scanner, Tower backend, Global Commons, Redaction, Search, Wizard, LAN 403, Frontend JS):
   project KB APIs, local Global Library isolation & builtins protection, sensitive-path redaction
   scanner, Ctrl+K server search across KB .md bodies, new_project seed_gkb + prompts pointer,
   LAN Read-Only GET 200 / POST 403 boundary, and Node JS syntax + buildNewProjPrompt(kbItems) check.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "extras"))

import mailroom  # noqa: E402
import tower  # noqa: E402
import tower_ui_v24  # noqa: E402


def _cli(*args: str, check: bool = True):
    proc = subprocess.run(
        [sys.executable, "-B", str(ROOT / "scripts" / "mailroom.py"), *args],
        capture_output=True, text=True, encoding="utf-8",
    )
    if check and proc.returncode != 0:
        raise AssertionError(f"mailroom {args} failed rc={proc.returncode}\nSTDOUT:{proc.stdout}\nSTDERR:{proc.stderr}")
    return proc


class TestV310KernelKbAndClosedDiscuss(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.base = Path(self.td.name)
        self.box = self.base / "mailbox"
        _cli("--root", str(self.box), "init", "owner", "hub", "coder", "exec", "--mode", "team", "--goal", "Build v3.1")

    def tearDown(self):
        self.td.cleanup()

    def test_kb_crud_sha256_verify_supersede_and_catchup_index(self):
        self.assertEqual(mailroom.VERSION, "agent-mailroom 3.2.0 (mailbox format 1)")

        # Empty KB should not pollute catchup output
        empty_cu = _cli("--root", str(self.box), "catchup", "--me", "coder", "--client", "codex", "--no-pulse").stdout
        self.assertNotIn("[共享库索引]", empty_cu)

        # Create a shared script inside project workspace (parent of mailbox)
        tool_dir = self.base / "tools"
        tool_dir.mkdir()
        script = tool_dir / "watch_helper.py"
        script.write_text("print('watch v1')\n", encoding="utf-8")

        # Reject path traversal outside shared project
        bad_file = _cli(
            "--root", str(self.box), "kb", "add", "--me", "hub",
            "--title", "Escape", "--kind", "tool", "--summary", "bad path",
            "--file", "../outside.py", check=False,
        )
        self.assertNotEqual(bad_file.returncode, 0)

        # Add kb-001 (claude-code watchdog with attached script)
        r1 = json.loads(_cli(
            "--root", str(self.box), "kb", "add", "--me", "hub",
            "--title", "大信箱看门狗配置",
            "--kind", "watchdog",
            "--summary", "超过 1000 封信建议 timeout 120s",
            "--for", "claude-code",
            "--text", "## 用法\n加 --timeout 120 防止共享盘超时。",
            "--file", "tools/watch_helper.py",
            "--pin",
        ).stdout)["item"]
        self.assertEqual(r1["id"], "kb-001")
        self.assertEqual(r1["for_clients"], ["claude-code"])
        self.assertEqual(r1["file_ref"], "tools/watch_helper.py")
        self.assertEqual(len(r1["file_sha256"]), 64)
        self.assertTrue(r1["pinned"])

        # Add kb-002 (codex playbook) & kb-003 (all-client pitfall)
        r2 = json.loads(_cli(
            "--root", str(self.box), "kb", "add", "--me", "coder",
            "--title", "Codex 一步交卷",
            "--kind", "playbook",
            "--summary", "send 同时带 --step --done --pause --compact",
            "--for", "codex",
            "--text", "DETAIL_BODY_NEVER_IN_CATCHUP_CODEX",
        ).stdout)["item"]
        self.assertEqual(r2["id"], "kb-002")

        r3 = json.loads(_cli(
            "--root", str(self.box), "kb", "add", "--me", "hub",
            "--title", "Windows Python 占位坑",
            "--kind", "pitfall",
            "--summary", "避开 WindowsApps 空 python 占位符",
            "--for", "all",
            "--text", "DETAIL_BODY_NEVER_IN_CATCHUP_ALL",
        ).stdout)["item"]
        self.assertEqual(r3["id"], "kb-003")

        # Verify kb-001 while file matches
        v1 = json.loads(_cli(
            "--root", str(self.box), "kb", "verify", "--me", "coder", "--id", "kb-001", "--note", "2000封实测稳定"
        ).stdout)["item"]
        self.assertEqual(len(v1["verified_by"]), 1)
        self.assertEqual(v1["verified_by"][0]["by"], "coder")

        # get --verify reports match
        g1 = json.loads(_cli("--root", str(self.box), "kb", "get", "--id", "kb-001", "--verify").stdout)
        self.assertEqual(g1["file_check"]["state"], "match")
        self.assertIn("--timeout 120", g1["body"])

        # Modify file on disk -> --verify reports changed + text prints red warning + verify rejects!
        script.write_text("print('tampered!')\n", encoding="utf-8")
        g1_bad = json.loads(_cli("--root", str(self.box), "kb", "get", "--id", "kb-001", "--verify").stdout)
        self.assertEqual(g1_bad["file_check"]["state"], "changed")
        g1_txt = _cli("--root", str(self.box), "kb", "get", "--id", "kb-001", "--verify", "--text").stdout
        self.assertIn("【警告：关联文件 SHA-256 校验未通过", g1_txt)
        v_bad = _cli("--root", str(self.box), "kb", "verify", "--me", "exec", "--id", "kb-001", check=False)
        self.assertNotEqual(v_bad.returncode, 0)

        # Supersede kb-001 with kb-004 (new file hash)
        r4 = json.loads(_cli(
            "--root", str(self.box), "kb", "add", "--me", "hub",
            "--title", "大信箱看门狗配置 v2",
            "--kind", "watchdog",
            "--summary", "v2 拉长超时到 240s 并支持 stop-file",
            "--for", "claude-code",
            "--file", "tools/watch_helper.py",
            "--supersede", "kb-001",
            "--pin",
        ).stdout)["item"]
        self.assertEqual(r4["id"], "kb-004")

        # Default list hides superseded kb-001; --all includes it
        ls_active = json.loads(_cli("--root", str(self.box), "kb", "list").stdout)["items"]
        ids_active = [x["id"] for x in ls_active]
        self.assertNotIn("kb-001", ids_active)
        self.assertIn("kb-004", ids_active)
        ls_all = json.loads(_cli("--root", str(self.box), "kb", "list", "--all").stdout)["items"]
        old1 = next(x for x in ls_all if x["id"] == "kb-001")
        self.assertEqual(old1["status"], "superseded")
        self.assertEqual(old1["superseded_by"], "kb-004")

        # Deprecate and restore kb-002
        _cli("--root", str(self.box), "kb", "deprecate", "--me", "coder", "--id", "kb-002", "--reason", "暂缓")
        ls_after_dep = [x["id"] for x in json.loads(_cli("--root", str(self.box), "kb", "list").stdout)["items"]]
        self.assertNotIn("kb-002", ls_after_dep)
        _cli("--root", str(self.box), "kb", "deprecate", "--me", "coder", "--id", "kb-002", "--restore")
        ls_after_res = [x["id"] for x in json.loads(_cli("--root", str(self.box), "kb", "list").stdout)["items"]]
        self.assertIn("kb-002", ls_after_res)

        # catchup --client codex includes kb-002 (codex) + kb-003 (all), EXCLUDES kb-004 (claude-code) & full bodies!
        cu_codex = _cli("--root", str(self.box), "catchup", "--me", "coder", "--client", "codex", "--no-pulse").stdout
        self.assertIn("[共享库索引]", cu_codex)
        self.assertIn("kb-002", cu_codex)
        self.assertIn("kb-003", cu_codex)
        self.assertNotIn("kb-004", cu_codex)
        self.assertNotIn("kb-001", cu_codex)
        self.assertNotIn("DETAIL_BODY_NEVER_IN_CATCHUP", cu_codex)

        # catchup --client claude-code includes kb-004 (claude-code) + kb-003 (all), EXCLUDES kb-002 (codex)
        cu_cc = _cli("--root", str(self.box), "catchup", "--me", "coder", "--client", "claude-code", "--no-pulse").stdout
        self.assertIn("kb-004", cu_cc)
        self.assertIn("kb-003", cu_cc)
        self.assertNotIn("kb-002", cu_cc)

        # v3.2.0: dsh is a first-class KB client for add/list/catchup
        r5 = json.loads(_cli(
            "--root", str(self.box), "kb", "add", "--me", "hub",
            "--title", "DSH 后台看门狗",
            "--kind", "watchdog",
            "--summary", "DSH pwsh run_in_background 挂 --bg",
            "--for", "dsh",
            "--text", "DETAIL_BODY_NEVER_IN_CATCHUP_DSH",
        ).stdout)["item"]
        self.assertEqual(r5["for_clients"], ["dsh"])
        cu_dsh = _cli("--root", str(self.box), "catchup", "--me", "coder", "--client", "dsh", "--no-pulse").stdout
        self.assertIn(r5["id"], cu_dsh)
        self.assertIn("kb-003", cu_dsh)
        self.assertNotIn("kb-002", cu_dsh)
        self.assertNotIn("kb-004", cu_dsh)
        self.assertNotIn("DETAIL_BODY_NEVER_IN_CATCHUP_DSH", cu_dsh)

    def test_closed_discuss_readonly_for_non_voters_and_to_kb(self):
        # Open blind council with hub & coder ONLY (exec is NOT a participant and NOT a manager)
        _cli(
            "--root", str(self.box), "discuss", "open",
            "--me", "owner", "--title", "缓存淘汰策略",
            "--members", "hub", "coder", "--mode", "council", "--max-rounds", "1",
            "--text", "决定大信箱缓存淘汰边界",
        )
        # During blind round 0, non-participant exec is HARD-REJECTED
        r_blind = _cli("--root", str(self.box), "discuss", "read", "--me", "exec", "--topic", "d-001", check=False)
        self.assertNotEqual(r_blind.returncode, 0)
        self.assertIn("Not a participant", r_blind.stderr)

        # Both participants submit -> auto-unsealed round 0, STILL not closed -> exec STILL rejected!
        _cli("--root", str(self.box), "discuss", "post", "--me", "hub", "--topic", "d-001", "--stance", "LRU 方案", "--text", "方案一正文")
        _cli("--root", str(self.box), "discuss", "post", "--me", "coder", "--topic", "d-001", "--stance", "TTL 方案", "--text", "方案二正文")
        r_open = _cli("--root", str(self.box), "discuss", "read", "--me", "exec", "--topic", "d-001", check=False)
        self.assertNotEqual(r_open.returncode, 0)
        # --verdict-only on non-closed topic fails even for participant
        r_vo_open = _cli("--root", str(self.box), "discuss", "read", "--me", "hub", "--topic", "d-001", "--verdict-only", check=False)
        self.assertNotEqual(r_vo_open.returncode, 0)

        # Close with verdict --to-kb
        v_res = json.loads(_cli(
            "--root", str(self.box), "discuss", "verdict",
            "--me", "owner", "--topic", "d-001",
            "--summary", "采用 TTL+LRU 混合策略，上限 500 条。",
            "--minority", "纯 LRU 在冷启动时命中偏低，保留监控。",
            "--to-kb",
        ).stdout)
        self.assertEqual(v_res["phase"], "closed")
        kb_id = v_res["verdict"].get("kb_id")
        self.assertTrue(kb_id and kb_id.startswith("kb-"))

        # Retry identical verdict --to-kb is 100% idempotent (same kb_id, no duplicate)
        v_retry = json.loads(_cli(
            "--root", str(self.box), "discuss", "verdict",
            "--me", "owner", "--topic", "d-001",
            "--summary", "采用 TTL+LRU 混合策略，上限 500 条。",
            "--minority", "纯 LRU 在冷启动时命中偏低，保留监控。",
            "--to-kb",
        ).stdout)
        self.assertEqual(v_retry["verdict"]["kb_id"], kb_id)
        self.assertEqual(len(json.loads(_cli("--root", str(self.box), "kb", "list").stdout)["items"]), 1)

        # NOW non-participant exec CAN read closed verdict (both full & --verdict-only)!
        r_closed = json.loads(_cli("--root", str(self.box), "discuss", "read", "--me", "exec", "--topic", "d-001").stdout)
        self.assertEqual(r_closed["meta"]["phase"], "closed")
        self.assertIn("TTL+LRU", r_closed["meta"]["verdict"]["summary"])

        r_vo = json.loads(_cli("--root", str(self.box), "discuss", "read", "--me", "exec", "--topic", "d-001", "--verdict-only").stdout)
        self.assertEqual(r_vo["id"], "d-001")
        self.assertNotIn("entries", r_vo)
        self.assertIn("TTL+LRU", r_vo["verdict"]["summary"])


class TestV310WatchdogsAndPlaybooks(unittest.TestCase):
    def test_watchdog_adaptive_timeout_and_stop_file(self):
        import claude_code_watchdog as wd
        self.assertEqual(wd.DEFAULT_INITIAL_TIMEOUT, 120)
        # Adaptive timeout: fast disk -> floor 90s; 53.6s slow shared drive -> ~166s; extreme -> cap 600s
        self.assertEqual(wd.compute_adaptive_timeout(2.0, None), 90)
        self.assertEqual(wd.compute_adaptive_timeout(53.6, None), 166)
        self.assertEqual(wd.compute_adaptive_timeout(300.0, None), 600)
        # Explicit --timeout always respected verbatim
        self.assertEqual(wd.compute_adaptive_timeout(53.6, 90), 90)

        agy_src = (ROOT / "extras" / "agy_watch_once.py").read_text(encoding="utf-8")
        self.assertIn('default=120', agy_src)
        self.assertIn('TimeoutExpired', agy_src)

        # Verify --stop-file causes clean exit 0 immediately without writing watch_expired.json
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            box = base / "box"
            _cli("--root", str(box), "init", "owner", "cc")
            stop_flag = base / "stop.flag"
            stop_flag.write_text("stop", encoding="utf-8")
            env = dict(os.environ, TEMP=str(base), TMP=str(base))
            p = subprocess.run(
                [sys.executable, str(ROOT / "extras" / "claude_code_watchdog.py"),
                 "--root", str(box), "--me", "cc", "--bg", "--poll-seconds", "1",
                 "--poll-minutes", "1", "--stop-file", str(stop_flag)],
                capture_output=True, text=True, encoding="utf-8", timeout=15, env=env,
            )
            self.assertEqual(p.returncode, 0)
            self.assertIn("[WATCHDOG:STOPPED]", p.stdout)
            self.assertFalse((box / "participants" / "cc" / "watch_expired.json").exists())

    def test_bg_mode_ignore_settle_stop_status_replaced_and_failure_exit(self):
        import time
        wd_script = str(ROOT / "extras" / "claude_code_watchdog.py")
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            box = base / "box"
            env = dict(os.environ, PYTHONIOENCODING="utf-8", TEMP=str(base), TMP=str(base))
            _cli("--root", str(box), "init", "owner", "cc")
            _cli("--root", str(box), "send", "--me", "owner", "--to", "cc", "--subject", "KeepUnread", "--text", "later")

            # 1. --bg defaults to --wake-on-existing, waking with exit 2 and inbox --ack wording
            p_wake = subprocess.run(
                [sys.executable, wd_script, "--root", str(box), "--me", "cc", "--bg",
                 "--poll-seconds", "1", "--poll-minutes", "0.05"],
                capture_output=True, text=True, encoding="utf-8", timeout=20, env=env,
            )
            self.assertEqual(p_wake.returncode, 2)
            self.assertIn("owner-001《KeepUnread》", p_wake.stderr)
            self.assertIn("inbox --me cc --ack --text", p_wake.stderr)

            # 2. --ignore owner-001 excludes deliberately unread mail -> times out cleanly with [WATCHDOG:TIMEOUT]
            p_ign = subprocess.run(
                [sys.executable, wd_script, "--root", str(box), "--me", "cc", "--bg",
                 "--poll-seconds", "1", "--poll-minutes", "0.03", "--ignore", "owner-001"],
                capture_output=True, text=True, encoding="utf-8", timeout=20, env=env,
            )
            self.assertEqual(p_ign.returncode, 0)
            self.assertIn("[WATCHDOG:TIMEOUT]", p_ign.stdout)

            # 3. --settle-seconds coalesces a rapid 2-letter burst into ONE wakeup containing both letters
            _cli("--root", str(box), "inbox", "--me", "cc", "--ack", "--text")
            burst = subprocess.Popen(
                [sys.executable, wd_script, "--root", str(box), "--me", "cc", "--bg",
                 "--poll-seconds", "1", "--poll-minutes", "1", "--settle-seconds", "2.5"],
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", env=env,
            )
            time.sleep(1.5)
            _cli("--root", str(box), "send", "--me", "owner", "--to", "cc", "--subject", "BurstOne", "--text", "b1")
            time.sleep(0.5)
            _cli("--root", str(box), "send", "--me", "owner", "--to", "cc", "--subject", "BurstTwo", "--text", "b2")
            _, err_b = burst.communicate(timeout=25)
            self.assertEqual(burst.returncode, 2)
            self.assertIn("owner-002《BurstOne》", err_b)
            self.assertIn("owner-003《BurstTwo》", err_b)

            # 4. --status reports live poller, and --stop halts it cleanly without task ID
            _cli("--root", str(box), "inbox", "--me", "cc", "--ack", "--text")
            live = subprocess.Popen(
                [sys.executable, wd_script, "--root", str(box), "--me", "cc", "--bg",
                 "--poll-seconds", "1", "--poll-minutes", "5"],
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", env=env,
            )
            time.sleep(1.8)
            st1 = json.loads(subprocess.run(
                [sys.executable, wd_script, "--root", str(box), "--me", "cc", "--status"],
                capture_output=True, text=True, encoding="utf-8", timeout=10, env=env,
            ).stdout)
            self.assertTrue(st1["running"], st1)
            self.assertEqual(st1["pid"], live.pid)
            self.assertEqual(st1["mode"], "bg")

            stop_r = json.loads(subprocess.run(
                [sys.executable, wd_script, "--root", str(box), "--me", "cc", "--stop"],
                capture_output=True, text=True, encoding="utf-8", timeout=10, env=env,
            ).stdout)
            self.assertTrue(stop_r["stopped"])
            self.assertTrue(stop_r["had_active_poller"])
            out_s, _ = live.communicate(timeout=20)
            self.assertEqual(live.returncode, 0)
            self.assertIn("[WATCHDOG:STOPPED]", out_s)

            # 5. In --bg mode, a newer poller replacing an older one exits old with distinct code 4 + [WATCHDOG:REPLACED]
            old_p = subprocess.Popen(
                [sys.executable, wd_script, "--root", str(box), "--me", "cc", "--bg",
                 "--poll-seconds", "1", "--poll-minutes", "5"],
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", env=env,
            )
            time.sleep(1.5)
            new_p = subprocess.Popen(
                [sys.executable, wd_script, "--root", str(box), "--me", "cc", "--bg",
                 "--poll-seconds", "1", "--poll-minutes", "5"],
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", env=env,
            )
            try:
                out_old, err_old = old_p.communicate(timeout=20)
                self.assertEqual(old_p.returncode, 4)
                self.assertIn("[WATCHDOG:REPLACED]", out_old)
                self.assertEqual(err_old, "")
            finally:
                new_p.kill()
                new_p.communicate()

            # 6. Consecutive check failures exit with code 3 + stderr cause instead of going silently deaf
            p_fail = subprocess.run(
                [sys.executable, wd_script, "--root", str(base / "nonexistent_box"), "--me", "cc", "--bg",
                 "--poll-seconds", "1", "--poll-minutes", "1", "--max-failures", "2", "--backoff-max", "1"],
                capture_output=True, text=True, encoding="utf-8", timeout=20, env=env,
            )
            self.assertEqual(p_fail.returncode, 3)
            self.assertIn("【看门狗异常退出】", p_fail.stderr)

    def test_playbooks_doc_exists_and_clean(self):
        pb = ROOT / "references" / "PLAYBOOKS.md"
        self.assertTrue(pb.is_file())
        txt = pb.read_text(encoding="utf-8")
        self.assertIn("claude_code_watchdog.py", txt)
        self.assertIn("exit $LASTEXITCODE", txt)
        self.assertIn("--bg", txt)
        self.assertIn("--stop", txt)
        self.assertIn("agy_watch_once.py", txt)
        self.assertIn("DeepSeek Harness (DSH)", txt)
        self.assertIn("mailroom kb", txt)


class TestV310TowerBackendGlobalKbAndLan(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.base = Path(self.td.name)
        self.box = self.base / "proj1" / "mailbox"
        self.box.parent.mkdir(parents=True)
        _cli("--root", str(self.box), "init", "owner", "hub", "coder", "--mode", "duo", "--goal", "Test KB Tower")
        self.st_tmp = tempfile.TemporaryDirectory()
        self._orig_state_dir = tower_ui_v24.base.state_dir
        tower_ui_v24.base.state_dir = lambda: Path(self.st_tmp.name)
        self.backend = tower_ui_v24.Backend24(
            [{"label": "ProjOne", "root": str(self.box), "hub": "hub", "desktop": ""}],
            human="owner", read_only=False,
        )

    def tearDown(self):
        try:
            self.backend.lan_companion("stop")
        except Exception:
            pass
        tower_ui_v24.base.state_dir = self._orig_state_dir
        self.st_tmp.cleanup()
        self.td.cleanup()

    def test_sensitive_path_redaction_detector(self):
        res = tower_ui_v24.detect_sensitive_kb(
            title=r"Check C:\Users\alice\work",
            summary="connect 192.168.1.55:8080",
            body="Mailbox at E:\\Work\\Demo\\信箱 and /Users/alice/app plus \\\\nas\\share\\tool.py",
        )
        self.assertTrue(res["has_sensitive"])
        self.assertGreaterEqual(len(res["matches"]), 4)
        self.assertIn("<USER_HOME>", res["redacted"]["title"])
        self.assertIn("<LOCAL_IP>", res["redacted"]["summary"])
        self.assertIn("<MAILBOX_PATH>", res["redacted"]["body"])
        self.assertIn("<WORKSPACE_PATH>", res["redacted"]["body"])

    def test_v320_builtin_playbooks_integrity_and_zero_private_leaks(self):
        self.assertIn("dsh", mailroom.KB_CLIENTS)
        self.assertIn("dsh", tower_ui_v24.KB_CLIENTS)
        self.assertEqual(tower_ui_v24.KB_CLIENT_LABELS.get("dsh"), "DSH")

        expected_ids = [
            "builtin-cc-watchdog",
            "builtin-dsh-watchdog",
            "builtin-agy-watch",
            "builtin-codex-collab",
            "builtin-win-python",
            "builtin-large-box",
            "builtin-cross-machine-paths",
            "builtin-parallel-edit-guard",
            "builtin-handoff-3step",
            "builtin-quota-sleep",
            "builtin-security-redline",
        ]
        got_ids = [x["id"] for x in tower_ui_v24.BUILTIN_PLAYBOOKS]
        self.assertEqual(len(got_ids), len(set(got_ids)))
        for bid in expected_ids:
            self.assertIn(bid, got_ids)

        for item in tower_ui_v24.BUILTIN_PLAYBOOKS:
            self.assertIn(item["kind"], tower_ui_v24.KB_KINDS)
            self.assertLessEqual(len(item["title"]), 60, item["id"])
            self.assertLessEqual(len(item["summary"]), 120, item["id"])
            self.assertTrue(item["for_clients"], item["id"])
            for cl in item["for_clients"]:
                self.assertIn(cl, tower_ui_v24.KB_CLIENTS, (item["id"], cl))
            sens = tower_ui_v24.detect_sensitive_kb(item["title"], item["summary"], item["body"])
            self.assertFalse(sens["has_sensitive"], (item["id"], sens["matches"]))

        # Default 6 seeded playbooks -> catchup --client dsh returns only dsh + all (3 lines), zero bloat
        default_seed = [
            "builtin-cc-watchdog",
            "builtin-dsh-watchdog",
            "builtin-agy-watch",
            "builtin-codex-collab",
            "builtin-win-python",
            "builtin-large-box",
        ]
        box6 = self.base / "proj6" / "mailbox"
        box6.parent.mkdir(parents=True)
        np6 = self.backend.new_project({
            "label": "ProjSix",
            "goal": "Verify default 6 seed",
            "root": str(box6),
            "mode": "team",
            "members": ["hub", "cc", "dsh"],
            "seed_gkb": default_seed,
        })
        self.assertTrue(np6["ok"], np6)
        self.assertEqual(np6["seeded_kb"], 6)
        cu_dsh = _cli("--root", str(box6), "catchup", "--me", "dsh", "--client", "dsh", "--no-pulse").stdout
        self.assertIn("DeepSeek Harness (DSH)", cu_dsh)
        self.assertIn("Windows 终端 python", cu_dsh)
        self.assertIn("大信箱防上下文膨胀", cu_dsh)
        self.assertNotIn("Claude Code 后台看门狗", cu_dsh)
        self.assertNotIn("Antigravity (AGY)", cu_dsh)
        self.assertNotIn("Codex 节点查信", cu_dsh)

        # v3.2.0: even with ALL 11 builtins + 3 new 'all' entries (11 matching dsh > 8 cap),
        # client-specific DSH watchdog still ranks ahead of generic 'all' entries in catchup!
        box11 = self.base / "proj11" / "mailbox"
        box11.parent.mkdir(parents=True)
        np11 = self.backend.new_project({
            "label": "ProjEleven",
            "goal": "Verify client-first catchup sort",
            "root": str(box11),
            "mode": "team",
            "members": ["hub", "cc", "dsh"],
            "seed_gkb": expected_ids,
        })
        self.assertTrue(np11["ok"], np11)
        self.assertEqual(np11["seeded_kb"], 11)
        for k in range(1, 4):
            _cli(
                "--root", str(box11), "kb", "add", "--me", "hub",
                "--title", f"项目通用新规 {k}", "--kind", "convention",
                "--summary", f"额外通用条目 {k}", "--for", "all",
            )
        cu_dsh11 = _cli("--root", str(box11), "catchup", "--me", "dsh", "--client", "dsh", "--no-pulse").stdout
        self.assertIn("DeepSeek Harness (DSH)", cu_dsh11)
        self.assertIn("另余 3 条", cu_dsh11)

    def test_v320_scan_cache_warm_snapshot_and_badge_ico(self):
        import struct
        import tower_shell as shell

        # 1. Incremental disk scan cache lives strictly outside mailbox and detects new/edited letters
        cache_dir = self.base / "scan-cache-test"
        tower.set_cache_dir(cache_dir)
        tower._MEM_CACHE.clear()
        _cli("--root", str(self.box), "send", "--me", "hub", "--to", "coder", "--subject", "缓存第一封", "--text", "hello")
        s1 = tower.scan_mailbox("", "ProjOne", str(self.box), human="owner")
        self.assertEqual(s1["total_letters"], 1)
        self.assertTrue(list(cache_dir.glob("scan-*.json")))
        self.assertFalse((self.box / "scan-cache").exists())

        # Simulate process restart: clear memory cache, reload from disk cache
        tower._MEM_CACHE.clear()
        s2 = tower.scan_mailbox("", "ProjOne", str(self.box), human="owner")
        self.assertEqual(s2["total_letters"], 1)
        self.assertEqual(s2["timeline"][0]["subject"], "缓存第一封")

        # Add a second letter & receipt -> incremental cache immediately picks both up
        _cli("--root", str(self.box), "inbox", "--me", "coder", "--ack", "--text")
        _cli("--root", str(self.box), "send", "--me", "coder", "--to", "hub", "--subject", "缓存第二封", "--text", "reply")
        s3 = tower.scan_mailbox("", "ProjOne", str(self.box), human="owner")
        self.assertEqual(s3["total_letters"], 2)
        self.assertEqual({m["subject"] for m in s3["timeline"]}, {"缓存第一封", "缓存第二封"})
        rows3 = {m["who"]: m for m in s3["member_rows"]}
        self.assertEqual(rows3["coder"]["unread_count"], 0)
        self.assertEqual(rows3["hub"]["unread_count"], 1)

        # 2. Warm VM snapshot serves tray-reopen requests without rescanning, triggers async refresh, and invalidates on write
        self.backend.vm(full=False)
        calls, bg_hits = [], []
        orig_vm = self.backend._vm
        orig_bg = self.backend._trigger_bg_vm_refresh
        try:
            self.backend._vm = lambda idx: (calls.append(idx), orig_vm(idx))[1]
            self.backend._trigger_bg_vm_refresh = lambda: bg_hits.append(1)
            v_fast = self.backend.vm(full=True, max_age=15.0)
            self.assertEqual(calls, [])
            self.assertEqual(bg_hits, [1])
            self.assertEqual(v_fast["projects"][0]["total"], 2)
            self.backend.invalidate_vm_cache()
            v_fresh = self.backend.vm(full=True, max_age=15.0)
            self.assertEqual(calls, [0])
            self.assertEqual(v_fresh["projects"][0]["total"], 2)
        finally:
            self.backend._vm = orig_vm
            self.backend._trigger_bg_vm_refresh = orig_bg

        # 3. Multi-size PNG-in-ICO serif M generator (Windows)
        if shell.NT:
            ico_data = shell.build_badge_ico()
            self.assertEqual(ico_data[:6], struct.pack("<HHH", 0, 1, 5))
            ico_path = self.base / "tower.ico"
            self.assertTrue(shell.ensure_badge_ico(ico_path, notify_shell=False))
            self.assertFalse(shell.ensure_badge_ico(ico_path, notify_shell=False))
            self.assertEqual(ico_path.read_bytes(), ico_data)
            # Verify wear_badge(force=True) nudges icon via distinct twin HICON and leaves canonical badge active
            import ctypes
            from ctypes import wintypes as W
            u = ctypes.WinDLL("user32")
            u.CreateWindowExW.restype = W.HWND
            u.CreateWindowExW.argtypes = [W.DWORD, W.LPCWSTR, W.LPCWSTR, W.DWORD] + [ctypes.c_int] * 4 + [W.HWND, W.HMENU, W.HINSTANCE, W.LPVOID]
            u.DestroyWindow.argtypes = [W.HWND]
            hwnd = u.CreateWindowExW(0, "STATIC", "badge force test", 0, 0, 0, 10, 10, None, None, None, None)
            self.assertTrue(hwnd)
            try:
                self.assertTrue(shell.wear_badge(hwnd))
                self.assertFalse(shell.wear_badge(hwnd))
                self.assertTrue(shell.wear_badge(hwnd, force=True))
                self.assertFalse(shell.wear_badge(hwnd))
            finally:
                u.DestroyWindow(hwnd)

    def test_project_kb_global_kb_search_wizard_and_lan_403(self):
        # 1. Global library starts with builtins
        gl0 = self.backend.kb_global_list()
        self.assertTrue(gl0["ok"])
        self.assertGreaterEqual(len(gl0["builtins"]), 5)
        self.assertEqual(gl0["items"], [])

        # Builtin delete is rejected
        del_bi = self.backend.kb_global_op("delete", {"id": "builtin-cc-watchdog"})
        self.assertFalse(del_bi["ok"])

        # 2. Import builtin into project
        imp = self.backend.kb_op(0, "import_global", {"gid": "builtin-cc-watchdog"})
        self.assertTrue(imp["ok"], imp)
        pl = self.backend.kb_list(0)
        self.assertEqual(pl["active_count"], 1)
        self.assertIn("Claude Code", pl["items"][0]["title"])

        # 3. Add custom project KB with unique body keyword, verify, pin, search via /app/search
        add_r = self.backend.kb_op(0, "add", {
            "title": "自定义测试脚本",
            "kind": "tool",
            "for_clients": ["codex"],
            "summary": "一键校验构建产物",
            "body": "SecretBodyMarkerXYZ987 在 E:\\Work\\Project\\信箱 跑通",
        })
        self.assertTrue(add_r["ok"], add_r)
        pl2 = self.backend.kb_list(0)
        self.assertEqual(pl2["active_count"], 2)
        custom_id = next(x["id"] for x in pl2["items"] if x["title"] == "自定义测试脚本")

        sr = self.backend.search(0, "SecretBodyMarkerXYZ987")
        self.assertTrue(sr["ok"])
        self.assertTrue(any(h["kind"] == "kb" and h["ref"] == custom_id for h in sr["hits"]))

        # 4. Promote to local Global Library (after redaction)
        prom = self.backend.kb_global_op("promote", {
            "title": "自定义测试脚本",
            "kind": "tool",
            "for_clients": ["codex"],
            "summary": "一键校验构建产物",
            "body": "在 <MAILBOX_PATH> 跑通",
            "source_project": "ProjOne",
            "source_kb_id": custom_id,
        })
        self.assertTrue(prom["ok"], prom)
        self.assertEqual(prom["item"]["id"], "gkb-001")
        # Stored in isolated state_dir(), NOT inside mailbox or skill repo
        self.assertTrue((Path(self.st_tmp.name) / "tower-v31-global-kb.json").is_file())

        # 5. ViewModel exposes kb_count, kb_index, gkb_count, gkb_index
        vm = self.backend.vm(full=True)
        self.assertEqual(vm["projects"][0]["kb_count"], 2)
        self.assertEqual(len(vm["projects"][0]["kb_index"]), 2)
        self.assertEqual(vm["gkb_count"], 1 + len(tower_ui_v24.BUILTIN_PLAYBOOKS))

        # 6. new_project with seed_gkb creates mailbox with seeded kb/ and mentions it in prompts!
        new_box = self.base / "proj2" / "mailbox"
        new_box.parent.mkdir(parents=True)
        np = self.backend.new_project({
            "label": "ProjTwo",
            "goal": "Seeded test",
            "root": str(new_box),
            "mode": "duo",
            "members": ["hub", "maker"],
            "seed_gkb": ["gkb-001", "builtin-win-python"],
        })
        self.assertTrue(np["ok"], np)
        self.assertEqual(np["seeded_kb"], 2)
        self.assertIn("共享库（v3.1.0）", np["prompts"][0]["text"])
        self.assertEqual(len(tower.kb_items(new_box)), 2)

        # 7. Closed council verdict -> from_verdict distills into project KB
        _cli("--root", str(self.box), "discuss", "open", "--me", "owner", "--title", "接口规范", "--members", "hub", "coder", "--text", "定接口")
        _cli("--root", str(self.box), "discuss", "verdict", "--me", "owner", "--topic", "d-001", "--summary", "全部返回 JSON UTF-8")
        self.backend._scan(0)
        fv = self.backend.kb_op(0, "from_verdict", {"tid": "d-001"})
        self.assertTrue(fv["ok"], fv)
        self.assertTrue(any(x["title"] == "接口规范" for x in self.backend.kb_list(0)["items"]))

        # 8. LAN Read-Only Companion: GET /app/kb & /app/kb_global -> 200; POST /app/kb* -> 403!
        lan = self.backend.lan_companion("start")
        self.assertTrue(lan["ok"], lan)
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), urllib.request.HTTPCookieProcessor())
        base_host = f"http://127.0.0.1:{lan['port']}"
        tok = lan["url"].rstrip("/").rsplit("/", 1)[-1]
        with opener.open(f"{base_host}/{tok}/", timeout=5) as resp:
            self.assertEqual(resp.status, 200)
        with opener.open(f"{base_host}/app/kb?p=0", timeout=5) as resp:
            self.assertEqual(resp.status, 200)
            data = json.loads(resp.read().decode("utf-8"))
            self.assertTrue(data["ok"])
            self.assertGreaterEqual(len(data["items"]), 3)
        with opener.open(f"{base_host}/app/kb_global", timeout=5) as resp:
            self.assertEqual(resp.status, 200)
            gdata = json.loads(resp.read().decode("utf-8"))
            self.assertTrue(gdata["ok"])
            self.assertEqual(len(gdata["items"]), 1)

        for ep in ("/app/kb", "/app/kb_global"):
            req = urllib.request.Request(
                f"{base_host}{ep}",
                data=json.dumps({"p": 0, "op": "add", "title": "hack"}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                opener.open(req, timeout=5)
            self.assertEqual(ctx.exception.code, 403)


class TestV310FrontendContract(unittest.TestCase):
    def test_html_tokens_and_node_build_prompt_with_kb(self):
        html = (ROOT / "extras" / "tower_ui_v24.html").read_text(encoding="utf-8")
        for token in (
            # 3.2.0 换了界面，字样跟着换；每一项对应的功能都还在
            "function kbOpen(", "tab:'p'", "tab:'g'", "function topicKb(",
            '共享库', '全局武器库', '换成了通用写法', "op:'check_redact'", '放进共享库', 'function kbList(',
        ):
            self.assertIn(token, html)

        node = shutil.which("node") or (r"C:\Program Files\nodejs\node.exe" if Path(r"C:\Program Files\nodejs\node.exe").is_file() else None)
        if not node:
            self.skipTest("node not available")
        m = re.search(r"<script>([\s\S]*?)</script>", html)
        self.assertIsNotNone(m)
        js = m.group(1)
        # Syntax check
        with tempfile.NamedTemporaryFile("w", suffix=".js", encoding="utf-8", delete=False) as tf:
            tf.write(js)
            tmp_js = tf.name
        try:
            chk = subprocess.run([node, "--check", tmp_js], capture_output=True, text=True, encoding="utf-8")
            self.assertEqual(chk.returncode, 0, chk.stderr)
        finally:
            Path(tmp_js).unlink(missing_ok=True)

        # Functional test of buildNewProjPrompt with kbItems
        m_fn = re.search(r"(function buildNewProjPrompt\([\s\S]*?\n\})", js)
        self.assertIsNotNone(m_fn)
        harness = m_fn.group(1) + """
const out = buildNewProjPrompt({
  mode: 'team', name: 'Demo', goal: 'Ship', me: 'hub',
  kbItems: [{kind: 'watchdog', for_clients: ['claude-code'], title: '大箱看门狗', summary: 'timeout 120s'}]
});
if (!out.includes('v3.2.0')) throw new Error('missing v3.2.0');
if (!out.includes('开局参考经验')) throw new Error('missing kb section');
if (!out.includes('大箱看门狗')) throw new Error('missing kb item');
console.log('NODE_V310_OK');
"""
        run_r = subprocess.run([node, "-e", harness], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(run_r.returncode, 0, run_r.stderr)
        self.assertIn("NODE_V310_OK", run_r.stdout)


if __name__ == "__main__":
    unittest.main()
