"""Tests for what script version 2 adds. Run with Python 3.8+:  python tests/test_v2.py

Covers the new commands, and that version 1 and version 2 scripts can share one mailbox in both
directions. tests/compat/mailroom_v1.py is an unchanged copy of the 1.2 script kept for that purpose.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SKILL = Path(__file__).resolve().parents[1]
V2 = SKILL / "scripts" / "mailroom.py"
V1 = SKILL / "tests" / "compat" / "mailroom_v1.py"
CMD = SKILL / "scripts" / "mailroom.cmd"


class V2Tests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.box = self.base / "共享项目" / "信箱"
        self.body = self.base / "brief.md"
        self.body.write_text("请核对虚构展览的导览页。", encoding="utf-8")

    def env(self, extra=None):
        full = dict(os.environ, PYTHONIOENCODING="utf-8")
        for key in ("MAILROOM_ROOT", "MAILROOM_ME", "MAILROOM_PYTHON"):
            full.pop(key, None)
        full.update(extra or {})
        return full

    def run_cli(self, *args, cli=V2, error=None, env=None, stdin=None, root=True, raw=False):
        cmd = [sys.executable, str(cli)] + (["--root", str(self.box)] if root else []) + [str(x) for x in args]
        p = subprocess.run(cmd, capture_output=True, input=stdin, env=self.env(env))
        out, err = p.stdout.decode("utf-8"), p.stderr.decode("utf-8", "replace")
        if error:
            self.assertNotEqual(p.returncode, 0, out)
            self.assertIn(error, err)
            return None
        self.assertEqual(p.returncode, 0, err)
        return out if raw else json.loads(out)

    def start(self, cli=V2):
        return self.run_cli("start", "--by", "antigravity", "--to", "claude-code", "--subject", "第一轮",
                            "--body", self.body, cli=cli)

    # ---- less friction ----

    def test_read_ack_in_one_step_and_plain_text(self):
        room = self.start()
        self.assertIn("--ack --text", room["invitations"]["claude-code"])
        text = self.run_cli("read", "--me", "claude-code", "--id", "antigravity-001", "--expect-box",
                            room["mailbox_id"], "--ack", "--text", raw=True)
        self.assertIn("请核对虚构展览的导览页。", text)
        self.assertIn("已登记已读", text)
        self.assertEqual(self.run_cli("check", "--me", "claude-code"), [])
        self.assertEqual(self.run_cli("status", "--me", "antigravity")["recipients"][0]["state"], "read")

    def test_auto_number_and_safe_retry(self):
        self.start()
        send = ("send", "--me", "claude-code", "--to", "antigravity", "--reply", "antigravity-001", "--body", self.body)
        self.assertEqual(self.run_cli(*send, "--subject", "报平安")["posted"], "claude-code-001")
        self.assertEqual(self.run_cli(*send, "--subject", "报平安")["posted"], "claude-code-001")  # retry
        self.assertEqual(self.run_cli(*send, "--subject", "C1 完成")["posted"], "claude-code-002")
        self.assertEqual(len(self.run_cli("sent", "--me", "claude-code")), 2)
        # an explicit number still works and still refuses different content
        self.run_cli(*send, "--id", "claude-code-002", "--subject", "别的内容", error="different content")

    def test_body_from_stdin_and_env_defaults(self):
        self.start()
        env = {"MAILROOM_ROOT": str(self.box), "MAILROOM_ME": "claude-code"}
        sent = self.run_cli("send", "--to", "antigravity", "--subject", "标准输入", "--body", "-",
                            stdin="正文来自标准输入。".encode("utf-8"), env=env, root=False)
        self.assertEqual(sent["posted"], "claude-code-001")
        letter = self.run_cli("read", "--me", "antigravity", "--id", "claude-code-001")
        self.assertEqual(letter["body"], "正文来自标准输入。")
        self.run_cli("check", root=False, error="MAILROOM_ROOT")
        self.run_cli("check", error="MAILROOM_ME")

    def test_output_survives_a_non_utf8_console(self):
        self.start()
        out = self.run_cli("read", "--me", "claude-code", "--id", "antigravity-001", env={"PYTHONIOENCODING": "cp1252"})
        self.assertEqual(out["subject"], "第一轮")
        self.run_cli("read", "--me", "claude-code", "--id", "antigravity-001", cli=V1,
                     env={"PYTHONIOENCODING": "cp1252"}, error="codec can't encode")  # the version 1 behaviour

    def test_doctor_reports_instead_of_failing(self):
        room = self.start()
        good = self.run_cli("doctor", "--me", "claude-code")
        self.assertEqual(good["problems"], [])
        self.assertTrue(good["can_write"])
        self.assertEqual(good["mailbox_id"], room["mailbox_id"])
        self.assertEqual(good["participants"], ["antigravity", "claude-code"])
        self.assertEqual([p.name for p in self.box.iterdir() if p.name.startswith(".")], [])  # probe removed
        self.assertIn("没有登记代号 nobody", self.run_cli("doctor", "--me", "nobody")["problems"][0])
        self.assertIn("没有给出你的代号", self.run_cli("doctor")["problems"][0])
        wrong = subprocess.run([sys.executable, str(V2), "--root", str(self.box.parent), "doctor", "--me", "claude-code"],
                               capture_output=True, env=self.env())
        self.assertEqual(wrong.returncode, 0)
        self.assertIn("不是信箱", json.loads(wrong.stdout.decode("utf-8"))["problems"][0])
        missing = subprocess.run([sys.executable, str(V2), "--root", str(self.base / "没有"), "doctor"],
                                 capture_output=True, env=self.env())
        self.assertIn("不存在", json.loads(missing.stdout.decode("utf-8"))["problems"][0])

    @unittest.skipUnless(os.name == "nt", "mailroom.cmd is the Windows launcher")
    def test_windows_launcher_finds_python(self):
        self.start()
        for extra in ({"MAILROOM_PYTHON": sys.executable}, {}):
            p = subprocess.run(["cmd", "/c", str(CMD), "--root", str(self.box), "check", "--me", "claude-code"],
                               capture_output=True, env=self.env(extra))
            if not extra and p.returncode == 9:
                continue  # no Python on PATH on this machine: the launcher said so, which is its job
            self.assertEqual(p.returncode, 0, p.stderr.decode("utf-8", "replace"))
            self.assertEqual(json.loads(p.stdout.decode("utf-8"))[0]["id"], "antigravity-001")
        p = subprocess.run(["cmd", "/c", str(CMD), "--root", str(self.box), "check", "--me", "nobody"],
                           capture_output=True, env=self.env({"MAILROOM_PYTHON": sys.executable}))
        self.assertEqual(p.returncode, 1)  # the script's own exit code comes through

    # ---- never idle, never silent ----

    def test_focus_pool_wait_and_sync(self):
        self.start()
        me, peer = ("--me", "claude-code"), ("--me", "antigravity")
        self.run_cli("focus", *me, "--main", "C1 脚本改进", "--backup", "C2 防失联方案", "--on", "main")
        self.run_cli("pool-add", *peer, "--key", "p1", "--title", "大白话重构清单", "--detail", "docs/plain-language-rewrite.md")
        self.run_cli("pool-add", *peer, "--key", "p1", "--title", "大白话重构清单", "--detail", "docs/plain-language-rewrite.md")
        self.run_cli("pool-add", *peer, "--key", "p1", "--title", "另一件事", error="different pool task")
        self.run_cli("pool-add", *peer, "--key", "p2", "--title", "向后兼容校验")

        waited = self.run_cli("wait", *me, "--key", "c1-direction", "--on", "antigravity", "--need", "确认 A 还是 B")
        self.assertEqual(waited["next"], {"backup": "C2 防失联方案", "pool_open": ["p1", "p2"]})

        sync = self.run_cli("sync", *me, "--nudge-minutes", "30")
        self.assertEqual([m["id"] for m in sync["unread"]], ["antigravity-001"])
        self.assertEqual(sync["me"]["focus"]["main"], "C1 脚本改进")
        self.assertEqual([p["key"] for p in sync["pool_open"]], ["p1", "p2"])
        joined = "\n".join(sync["todo"])
        for expected in ("读信并登记：antigravity-001", "没发进展信", "切到备胎任务"):
            self.assertIn(expected, joined)
        self.assertEqual(sync["warnings"], [])
        self.assertTrue((self.box / "participants/claude-code/heartbeat.json").is_file())
        peer_sync = self.run_cli("sync", *peer)
        self.assertEqual(peer_sync["waits_on_me"][0]["key"], "c1-direction")
        self.assertIn("claude-code 在等你", peer_sync["todo"][0])

        self.assertEqual(self.run_cli("pool-claim", *me, "--key", "p1")["claimed"], "p1")
        self.run_cli("pool-claim", *me, "--key", "p1")  # same claimer again: fine
        self.run_cli("pool-claim", *peer, "--key", "p1", error="Already claimed by claude-code")
        self.run_cli("pool-done", *peer, "--key", "p2", error="Claim this task")
        self.run_cli("pool-claim", *me, "--key", "nope", error="Unknown pool task")
        self.run_cli("focus", *me, "--on", "pool:p1")
        self.run_cli("pool-done", *me, "--key", "p1", "--result", "docs/plain-language-rewrite.md")
        states = {r["key"]: (r["state"], r["claimed_by"]) for r in self.run_cli("pool", *me)}
        self.assertEqual(states, {"p1": ("done", "claude-code"), "p2": ("open", None)})
        board = {r["member"]: r for r in self.run_cli("board", *me)}
        self.assertEqual(board["claude-code"]["focus"]["on"], "pool:p1")
        self.assertEqual(board["claude-code"]["focus"]["backup"], "C2 防失联方案")  # kept across updates
        self.assertIsNone(board["antigravity"]["focus"])

    def test_a_human_can_be_waited_on(self):
        self.start()
        self.run_cli("join", "owner")
        self.run_cli("wait", "--me", "claude-code", "--key", "pool-place", "--on", "owner",
                     "--need", "公共池放哪：A 信箱根目录 / B 各人目录")
        mine = self.run_cli("sync", "--me", "claude-code", "--human", "owner")
        self.assertEqual(mine["my_open_waits"][0]["on"], "owner")
        self.assertEqual(mine["for_human"][0]["key"], "pool-place")
        other = self.run_cli("sync", "--me", "antigravity", "--human", "owner")
        self.assertEqual(other["for_human"][0]["owner"], "claude-code")
        self.run_cli("close", "--me", "claude-code", "--key", "pool-place")
        self.assertEqual(self.run_cli("sync", "--me", "antigravity", "--human", "owner")["for_human"], [])

    # ---- old and new scripts on one mailbox ----

    def test_v1_script_on_a_mailbox_that_v2_has_used(self):
        room = self.start()
        self.run_cli("focus", "--me", "claude-code", "--main", "主线", "--backup", "备胎")
        self.run_cli("pool-add", "--me", "antigravity", "--key", "p1", "--title", "公共任务")
        self.run_cli("pool-claim", "--me", "claude-code", "--key", "p1")
        self.run_cli("sync", "--me", "claude-code")
        self.run_cli("send", "--me", "claude-code", "--to", "antigravity", "--subject", "v2 发的信", "--body", self.body)
        fmt = json.loads((self.box / "format/info.json").read_text(encoding="utf-8"))
        self.assertEqual(fmt, {"format": "agent-mailroom", "version": 1})
        old = dict(cli=V1)
        self.assertEqual(self.start(cli=V1)["mailbox_id"], room["mailbox_id"])
        self.assertEqual(len(self.run_cli("check", "--me", "antigravity", "--pulse", **old)), 1)
        letter = self.run_cli("read", "--me", "antigravity", "--id", "claude-code-001", **old)
        self.run_cli("ack", "--me", "antigravity", "--id", "claude-code-001", "--digest", letter["sha256"], **old)
        self.run_cli("send", "--me", "antigravity", "--id", "antigravity-002", "--to", "claude-code",
                     "--subject", "v1 发的信", "--body", self.body, **old)
        self.assertEqual(len(self.run_cli("board", "--me", "antigravity", **old)), 2)
        self.run_cli("triage", "--me", "antigravity", "--stale-minutes", "30", **old)
        self.run_cli("join", "codex", **old)
        self.assertEqual([m["id"] for m in self.run_cli("sync", "--me", "claude-code")["unread"]],
                         ["antigravity-001", "antigravity-002"])

    def test_v2_script_on_a_plain_v1_mailbox(self):
        self.run_cli("init", "codex", "claude-code", cli=V1)
        self.run_cli("send", "--me", "codex", "--id", "codex-007", "--to", "claude-code", "--subject", "原工作",
                     "--body", self.body, cli=V1)
        self.run_cli("wait", "--me", "codex", "--key", "old-wait", "--on", "claude-code", "--need", "旧等待", cli=V1)
        sync = self.run_cli("sync", "--me", "claude-code")
        self.assertEqual(sync["unread"][0]["id"], "codex-007")
        self.assertEqual(sync["waits_on_me"][0]["key"], "old-wait")
        self.assertEqual(sync["pool_open"], [])
        self.assertIsNone(sync["me"]["focus"])
        self.assertEqual(self.run_cli("pool", "--me", "claude-code"), [])
        self.assertFalse((self.box / "pool").exists())
        self.assertFalse((self.box / "launch").exists())
        self.assertEqual(self.run_cli("send", "--me", "codex", "--to", "claude-code", "--subject", "续",
                                      "--body", self.body)["posted"], "codex-008")


if __name__ == "__main__":
    unittest.main()
