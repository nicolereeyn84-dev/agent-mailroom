"""Tests for extras/claude_code_watchdog.py, run outside Claude Code by feeding it hook events on stdin.

python tests/test_watchdog.py     (Python 3.8+)
These prove the script's own behaviour. They do not prove how Claude Code reacts to its output.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

SKILL = Path(__file__).resolve().parents[1]
MAILROOM = SKILL / "scripts" / "mailroom.py"
WATCHDOG = SKILL / "extras" / "claude_code_watchdog.py"


class WatchdogTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.box = self.base / "信箱"
        self.body = self.base / "brief.md"
        self.body.write_text("第一封任务信。", encoding="utf-8")
        self.env = dict(os.environ, PYTHONIOENCODING="utf-8", TEMP=str(self.base), TMP=str(self.base))
        self.mail("start", "--by", "antigravity", "--to", "claude-code", "--subject", "第一轮", "--body", self.body)

    def mail(self, *args):
        p = subprocess.run([sys.executable, str(MAILROOM), "--root", str(self.box)] + [str(x) for x in args],
                           capture_output=True, env=self.env)
        self.assertEqual(p.returncode, 0, p.stderr.decode("utf-8", "replace"))
        return json.loads(p.stdout.decode("utf-8"))

    def dog(self, event=None, *extra, root=None):
        cmd = [sys.executable, str(WATCHDOG), "--root", str(root or self.box), "--me", "claude-code", *extra]
        p = subprocess.run(cmd, capture_output=True, env=self.env,
                           input=json.dumps(event).encode("utf-8") if event is not None else b"")
        return p.returncode, p.stdout.decode("utf-8").strip(), p.stderr.decode("utf-8").strip()

    def read_all(self):
        self.mail("read", "--me", "claude-code", "--id", "antigravity-001", "--ack")
        self.mail("send", "--me", "claude-code", "--to", "antigravity", "--subject", "进展", "--body", self.body)

    def test_reminds_when_there_is_mail_and_is_silent_when_there_is_none(self):
        code, out, _ = self.dog({"hook_event_name": "SessionStart", "source": "startup"})
        self.assertEqual(code, 0)
        said = json.loads(out)["hookSpecificOutput"]
        self.assertEqual(said["hookEventName"], "SessionStart")
        self.assertIn("读信并登记：antigravity-001", said["additionalContext"])
        self.read_all()
        self.assertEqual(self.dog({"hook_event_name": "SessionStart"}), (0, "", ""))
        self.assertEqual(self.dog({"hook_event_name": "Stop", "stop_hook_active": False}), (0, "", ""))

    def test_while_working_it_looks_rarely_and_does_not_nag(self):
        batch = {"hook_event_name": "PostToolBatch"}
        self.assertIn("antigravity-001", self.dog(batch)[1])           # first look: reminder
        self.assertEqual(self.dog(batch), (0, "", ""))                 # looked a moment ago: skipped
        self.assertEqual(self.dog(batch, "--every-seconds", "0"), (0, "", ""))   # same reminder: not repeated
        self.assertIn("antigravity-001", self.dog(batch, "--every-seconds", "0", "--repeat-seconds", "0")[1])
        heartbeat = self.box / "participants/claude-code/heartbeat.json"
        self.assertIn("last_check", json.loads(heartbeat.read_text(encoding="utf-8")))

    def test_stop_gets_one_reminder_then_lets_claude_stop(self):
        code, out, _ = self.dog({"hook_event_name": "Stop", "stop_hook_active": False})
        self.assertEqual(json.loads(out)["hookSpecificOutput"]["hookEventName"], "Stop")
        self.assertEqual(self.dog({"hook_event_name": "Stop", "stop_hook_active": True}), (0, "", ""))

    def test_never_gets_in_the_way_when_the_mailbox_is_unreachable(self):
        for event in ({"hook_event_name": "PostToolBatch"}, {"hook_event_name": "Stop"}, None):
            self.assertEqual(self.dog(event, root=self.base / "没有这个目录"), (0, "", ""))
        cmd = [sys.executable, str(WATCHDOG), "--root", str(self.box), "--me", "claude-code"]
        p = subprocess.run(cmd, capture_output=True, env=self.env, input=b"this is not json")
        self.assertEqual(p.returncode, 0)

    def test_scope_switch_keeps_other_conversations_undisturbed(self):
        mine = self.base / "我的项目"
        (mine / "子目录").mkdir(parents=True)
        scope = ("--only-cwd", str(mine))
        for cwd in (str(self.base / "别的项目"), str(self.base / "我的项目2"), None):
            event = {"hook_event_name": "SessionStart"}
            if cwd:
                event["cwd"] = cwd
            self.assertEqual(self.dog(event, *scope), (0, "", ""))
        self.assertFalse((self.box / "participants/claude-code/heartbeat.json").exists())  # did not even look
        for cwd in (str(mine), str(mine / "子目录"), str(mine).upper() if os.name == "nt" else str(mine)):
            out = self.dog({"hook_event_name": "SessionStart", "cwd": cwd}, *scope)[1]
            self.assertIn("antigravity-001", out)
        other = {"cwd": str(self.base / "别的项目")}
        self.assertEqual(self.dog(other, *scope, "--poll", "--poll-seconds", "1", "--poll-minutes", "0.5"), (0, "", ""))

    def test_poll_mode_wakes_on_new_mail_only(self):
        quick = ("--poll", "--poll-seconds", "1", "--poll-minutes", "0.05")
        # Mail that was already there when polling started does not wake (the Stop reminder covered it)...
        self.assertEqual(self.dog(None, *quick), (0, "", ""))
        # ...unless asked for.
        code, _, err = self.dog(None, *quick, "--wake-on-existing")
        self.assertEqual(code, 2)
        self.assertIn("antigravity-001《第一轮》", err)
        self.read_all()
        self.assertEqual(self.dog(None, *quick, "--wake-on-existing"), (0, "", ""))
        self.assertFalse((self.box / "participants/claude-code/heartbeat.json").exists())

    def poller(self, *extra):
        cmd = [sys.executable, str(WATCHDOG), "--root", str(self.box), "--me", "claude-code", "--poll",
               "--poll-seconds", "1", "--poll-minutes", "1", *extra]
        return subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=self.env)

    def test_poll_mode_wakes_when_a_letter_arrives_later(self):
        self.read_all()
        waiting = self.poller()
        time.sleep(3)
        self.assertIsNone(waiting.poll())  # still waiting quietly
        self.mail("send", "--me", "antigravity", "--to", "claude-code", "--subject", "新来的信", "--body", self.body)
        _, err = waiting.communicate(timeout=30)
        self.assertEqual(waiting.returncode, 2)
        self.assertIn("antigravity-002《新来的信》", err.decode("utf-8"))

    def test_a_newer_poller_replaces_the_older_one(self):
        self.read_all()
        first = self.poller()
        time.sleep(2)
        second = self.poller()
        self.assertEqual(first.wait(timeout=30), 0)  # the older one leaves without waking anybody
        self.assertEqual(first.stderr.read(), b"")
        self.assertIsNone(second.poll())
        second.kill()
        second.communicate()
        first.stdout.close()
        first.stderr.close()

    def test_root_path_variants_share_lock_for_status_and_stop(self):
        self.read_all()
        live = subprocess.Popen(
            [sys.executable, str(WATCHDOG), "--root", str(self.box), "--me", "claude-code", "--bg",
             "--poll-seconds", "1", "--poll-minutes", "5"],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", env=self.env,
        )
        try:
            time.sleep(1.8)
            trailing = str(self.box) + os.sep
            fwd_slash = str(self.box).replace("\\", "/") + "/"
            for variant in (trailing, fwd_slash):
                st = json.loads(subprocess.run(
                    [sys.executable, str(WATCHDOG), "--root", variant, "--me", "claude-code", "--status"],
                    capture_output=True, text=True, encoding="utf-8", timeout=10, env=self.env,
                ).stdout)
                self.assertTrue(st["running"], (variant, st))
                self.assertEqual(st["pid"], live.pid)

            stop_r = json.loads(subprocess.run(
                [sys.executable, str(WATCHDOG), "--root", fwd_slash, "--me", "claude-code", "--stop"],
                capture_output=True, text=True, encoding="utf-8", timeout=10, env=self.env,
            ).stdout)
            self.assertTrue(stop_r["stopped"], stop_r)
            self.assertTrue(stop_r["had_active_poller"], stop_r)
            out_s, _ = live.communicate(timeout=20)
            self.assertEqual(live.returncode, 0)
            self.assertIn("[WATCHDOG:STOPPED]", out_s)
        finally:
            if live.poll() is None:
                live.kill()
                live.communicate()


if __name__ == "__main__":
    unittest.main()
