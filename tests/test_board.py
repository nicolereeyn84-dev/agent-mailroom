"""Tests for extras/make_board.py: the script that writes the one-page overview.

python tests/test_board.py     (Python 3.8+)
These prove what the script writes. How the page looks and counts is checked by opening it in a browser.
"""
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

SKILL = Path(__file__).resolve().parents[1]
MAILROOM = SKILL / "scripts" / "mailroom.py"
MAKE = SKILL / "extras" / "make_board.py"


class BoardTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.box = self.base / "信箱"
        self.env = dict(os.environ, PYTHONIOENCODING="utf-8")
        body = self.base / "brief.md"
        body.write_text("第一封。</script><script>alert(1)</script> <!-- 还有注释", encoding="utf-8")
        self.run_ok(MAILROOM, "--root", self.box, "start", "--by", "antigravity", "--to", "claude-code",
                    "--subject", "第一轮", "--body", body)
        self.run_ok(MAILROOM, "--root", self.box, "focus", "--me", "claude-code", "--main", "做看板", "--on", "main")
        self.run_ok(MAILROOM, "--root", self.box, "pool-add", "--me", "antigravity", "--key", "faq", "--title", "常见问题")

    def run_any(self, script, *args):
        p = subprocess.run([sys.executable, str(script)] + [str(x) for x in args], capture_output=True, env=self.env)
        return p.returncode, p.stdout.decode("utf-8"), p.stderr.decode("utf-8", "replace")

    def run_ok(self, script, *args):
        code, out, err = self.run_any(script, *args)
        self.assertEqual(code, 0, err)
        return json.loads(out)

    def tree(self):
        return sorted(str(p.relative_to(self.box)) for p in self.box.rglob("*"))

    def data_in(self, page):
        blocks = re.findall(r'<script type="application/json" id="snapshot">(.*?)</script>', page, re.S)
        self.assertEqual(len(blocks), 1)  # nothing in a letter was able to end the block early
        return json.loads(blocks[0])

    def test_writes_a_page_that_carries_the_mailbox_and_leaves_the_mailbox_alone(self):
        before = self.tree()
        said = self.run_ok(MAKE, "--root", self.box)
        out = self.base / "mailbox-board.html"
        self.assertEqual(Path(said["written"]), out.resolve())
        self.assertEqual(self.tree(), before)
        data = self.data_in(out.read_text(encoding="utf-8"))
        files = data["files"]
        self.assertEqual(said["files"], len(files))
        for path in ("format/info.json", "launch/info.json", "participants/claude-code/focus.json",
                     "participants/antigravity/sent/antigravity-001/info.json", "pool/faq/info.json"):
            self.assertIn(path, files)
        letter = files["participants/antigravity/sent/antigravity-001/letter.md"]
        self.assertIn("</script><script>alert(1)</script>", letter)  # the text survives, as text
        self.assertEqual(data["refresh"], 0)
        self.assertFalse(list(self.base.glob("*.tmp")))

    def test_running_again_replaces_the_page_and_picks_up_changes(self):
        self.run_ok(MAKE, "--root", self.box, "--out", self.base / "看板.html")
        self.run_ok(MAILROOM, "--root", self.box, "pool-claim", "--me", "claude-code", "--key", "faq")
        self.run_ok(MAKE, "--root", self.box, "--out", self.base / "看板.html")
        data = self.data_in((self.base / "看板.html").read_text(encoding="utf-8"))
        self.assertIn("pool/faq/claim/info.json", data["files"])

    def test_root_can_come_from_the_environment(self):
        self.env["MAILROOM_ROOT"] = str(self.box)
        self.run_ok(MAKE)
        self.assertTrue((self.base / "mailbox-board.html").exists())

    def test_refuses_to_write_inside_the_mailbox_or_for_a_folder_that_is_not_one(self):
        before = self.tree()
        code, _, err = self.run_any(MAKE, "--root", self.box, "--out", self.box / "pool" / "x.html")
        self.assertEqual(code, 1)
        self.assertIn("不能写在信箱里面", err)
        self.assertEqual(self.tree(), before)
        code, _, err = self.run_any(MAKE, "--root", self.base)
        self.assertEqual(code, 1)
        self.assertIn("不是信箱", err)
        self.assertFalse((self.base.parent / "mailbox-board.html").exists())


if __name__ == "__main__":
    unittest.main()
