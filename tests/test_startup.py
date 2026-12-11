"""Exercise the public CLI from independent working directories. Run with Python 3.8+."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


CLI = Path(__file__).resolve().parents[1] / "scripts" / "mailroom.py"


class StartupTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.box = self.base / "共享项目" / "信箱"
        self.body = self.base / "brief.md"
        self.body.write_text("请核对虚构展览的导览页。", encoding="utf-8")

    def run_cli(self, *args, client="codex", box=None, error=None):
        cwd = self.base / "clients" / client
        cwd.mkdir(parents=True, exist_ok=True)
        cmd = [sys.executable, str(CLI), "--root", os.path.relpath(box or self.box, cwd), *map(str, args)]
        p = subprocess.run(cmd, cwd=cwd, capture_output=True, encoding="utf-8",
                           env=dict(os.environ, PYTHONIOENCODING="utf-8"))
        if error:
            self.assertNotEqual(p.returncode, 0)
            self.assertIn(error, p.stderr)
        else:
            self.assertEqual(p.returncode, 0, p.stderr)
            return json.loads(p.stdout)

    def start(self, **kwargs):
        return self.run_cli("start", "--to", "claude-code", "antigravity", "--subject", "第一轮",
                            "--body", self.body, **kwargs)

    def status(self):
        return {r["recipient"]: r for r in self.run_cli("status", "--me", "codex")["recipients"]}

    def reply(self, who, key, to="codex", **kwargs):
        return self.run_cli("send", "--me", who, "--id", key, "--to", to, "--subject", "核对结果",
                            "--reply", "codex-001", "--body", self.body, client=who, **kwargs)

    def test_same_named_projects_and_retry(self):
        first = self.start()
        other = self.base / "另一项目" / "信箱"
        self.assertEqual(first, self.start())
        self.assertNotEqual(first["mailbox_id"], self.start(box=other)["mailbox_id"])
        args = ("read", "--me", "claude-code", "--id", "codex-001", "--expect-box", first["mailbox_id"])
        digest = hashlib.sha256(self.body.read_bytes()).hexdigest()
        self.run_cli(*args, "--expect-digest", digest, box=other, error="Mailbox ID")
        self.run_cli(*args, "--expect-digest", "0" * 64, error="Letter digest")
        self.assertEqual(self.run_cli(*args, "--expect-digest", digest)["sha256"], digest)
        self.assertEqual(self.status()["claude-code"]["state"], "posted")

    def test_roles_progress_independently(self):
        self.start()
        who = "claude-code"
        letter = self.run_cli("read", "--me", who, "--id", "codex-001", client=who)
        self.run_cli("ack", "--me", who, "--id", "codex-001", "--digest", letter["sha256"], client=who)
        self.reply(who, "claude-code-001", to="antigravity")
        self.assertEqual(self.status()[who]["state"], "read")
        self.assertEqual(self.status()["antigravity"]["state"], "posted")
        self.reply("antigravity", "antigravity-001")
        self.reply(who, "claude-code-002")
        self.reply(who, "claude-code-002")
        rows = self.status()
        self.assertEqual(rows[who]["replies"], ["claude-code-002"])
        self.assertEqual(rows["antigravity"]["state"], "replied")
        self.assertIsNone(rows["antigravity"]["read_at"])
        self.assertEqual(len(self.run_cli("check", "--me", "codex")), 2)
        reply_body = self.box / "participants" / who / "sent/claude-code-002/letter.md"
        reply_body.write_text("改变过的回信", encoding="utf-8")
        rows = self.status()
        self.assertEqual(rows[who]["state"], "unverified")
        self.assertIn("differs from its posted content", rows[who]["reason"])
        self.assertEqual(rows["antigravity"]["state"], "replied")

    def test_detached_copy(self):
        room = self.start()
        copy = self.base / "local copy" / "信箱"
        shutil.copytree(self.box, copy)
        self.run_cli("read", "--me", "claude-code", "--id", "codex-001", "--expect-box", room["mailbox_id"], box=copy)
        self.reply("claude-code", "claude-code-001", box=copy)
        self.assertEqual(self.status()["claude-code"]["state"], "posted")

    def test_legacy_box_without_identity(self):
        self.run_cli("init", "codex", "claude-code")
        self.run_cli("send", "--me", "codex", "--id", "codex-007", "--to", "claude-code",
                     "--subject", "原工作", "--body", self.body)
        rows = self.run_cli("status", "--me", "codex", "--id", "codex-007")["recipients"]
        self.assertEqual(rows[0]["state"], "posted")
        self.run_cli("read", "--me", "claude-code", "--id", "codex-007")
        self.assertFalse((self.box / "launch").exists())

    def test_initiator_roles(self):
        args = ("--to", "codex", "--subject", "第一封", "--body", self.body)
        self.run_cli("start", "--by", "BAD_ID", *args, error="participant ID")
        self.assertFalse(self.box.exists())
        invite = self.run_cli("start", "--by", "antigravity", *args, client="antigravity")
        self.assertEqual(invite["posted"], "antigravity-001")
        self.run_cli("read", "--me", "codex", "--id", invite["posted"], "--expect-box", invite["mailbox_id"])
        self.run_cli("send", "--me", "codex", "--id", "codex-001", "--to", "antigravity", "--reply", invite["posted"],
                     "--subject", "回件", "--body", self.body)
        self.assertEqual(self.run_cli("status", "--me", "antigravity")["recipients"][0]["state"], "replied")
        cc_box = self.base / "调度项目" / "信箱"
        cc_invite = self.run_cli("start", "--by", "claude-code", "--to", "codex", "antigravity",
                                 "--subject", "调度首封", "--body", self.body, client="claude-code", box=cc_box)
        self.assertEqual(cc_invite["posted"], "claude-code-001")


if __name__ == "__main__":
    unittest.main()
