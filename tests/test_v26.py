"""Public synthetic fixtures for the v2.6 collaboration commands."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

PACKAGE = Path(__file__).resolve().parents[1]
KERNEL = PACKAGE / "scripts" / "mailroom.py"
WATCH = PACKAGE / "extras" / "agy_watch_once.py"


class TestV26(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.work = Path(work.name)
        self.box = self.work / "box"

    def cli(self, *args, script=KERNEL, error=None, plain=False):
        result = subprocess.run([sys.executable, "-B", str(script), "--root", str(self.box), *args],
                                capture_output=True, encoding="utf-8", timeout=15)
        if error:
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(error, result.stderr + result.stdout)
            return
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.strip() if plain else json.loads(result.stdout)

    def send(self, sender, recipient, subject="Sample"):
        return self.cli("send", "--me", sender, "--to", recipient, "--subject", subject,
                        "--text", "Synthetic body")["posted"]

    def test_delegated_pause_idempotence_and_legacy_wake(self):
        self.cli("init", "hub", "worker", "other", "owner")
        self.cli("check", "--me", "worker")
        heartbeat = self.box / "participants/worker/heartbeat.json"
        active = heartbeat.read_bytes()
        self.cli("pause", "--me", "other", "--of", "worker", error="may pause another")
        self.assertEqual(heartbeat.read_bytes(), active)
        self.cli("pause", "--me", "owner", "--of", "missing", error="Unknown participant")
        args = ("pause", "--me", "owner", "--of", "worker", "--reason", "Synthetic rest")
        self.assertEqual(self.cli(*args), {"monitoring_marker": "paused"})
        first = heartbeat.read_bytes()
        rec = json.loads(first)
        self.assertEqual((rec["by"], rec["reason"], rec["rev"]), ("owner", "Synthetic rest", 2))
        self.cli(*args)
        self.assertEqual(heartbeat.read_bytes(), first)
        self.assertFalse((self.box / "participants/owner/heartbeat.json").exists())
        self.cli("check", "--me", "worker")
        self.assertIn("last_check", json.loads(heartbeat.read_bytes()))
        self.cli("pause", "--me", "worker")
        self.assertEqual(set(json.loads(heartbeat.read_bytes())), {"paused", "rev"})
        self.cli("pause", "--me", "hub", "--of", "worker")
        self.assertEqual(json.loads(heartbeat.read_bytes())["by"], "hub")

    def test_pause_by_named_initiator(self):
        body = self.work / "launch.md"
        body.write_text("Synthetic launch", encoding="utf-8")
        self.cli("start", "--by", "lead", "--to", "worker", "--subject", "Start", "--body", str(body))
        self.cli("pause", "--me", "lead", "--of", "worker", "--reason", "Start complete")
        hb = self.box / "participants/worker/heartbeat.json"
        self.assertEqual(json.loads(hb.read_bytes())["by"], "lead")

    def test_rollcall_requires_current_verified_pin_and_is_read_only(self):
        self.cli("init", "hub", "worker", "other")
        self.assertIsNone(self.cli("rollcall")["pin"])
        first = self.send("hub", "worker")
        self.cli("pin", "--me", "hub", "--id", first)
        self.cli("alias", "--me", "worker", "--name", "测试成员")
        self.send("worker", "hub")
        rows = {row["member"]: row for row in self.cli("rollcall")["members"]}
        self.assertEqual(rows["worker"]["missing"], ["置顶回执"])
        self.assertEqual(len(rows["other"]["missing"]), 3)
        self.cli("inbox", "--me", "worker", "--ack", "--text", plain=True)
        before = {p: p.read_bytes() for p in self.box.rglob("*.json")}
        result = self.cli("rollcall")
        self.assertEqual(result["pin"], first)
        self.assertIn("报到 1/3", self.cli("rollcall", "--compact", plain=True))
        self.assertEqual({p: p.read_bytes() for p in self.box.rglob("*.json")}, before)
        second = self.send("hub", "worker", "Replacement pin")
        self.cli("pin", "--me", "hub", "--id", second)
        worker = next(row for row in self.cli("rollcall")["members"] if row["member"] == "worker")
        self.assertEqual(worker["missing"], ["置顶回执"])

    def test_scoped_watcher_ignores_other_mail_and_accepts_add_cc(self):
        self.cli("init", "hub", "worker", "other")
        cursor = self.work / "worker.json"
        args = ("--me", "worker", "--cursor", str(cursor),
                "--interval-seconds", "0.05", "--max-minutes", "0")
        private_to_other = self.send("hub", "other", "Other recipient")
        blocked = self.cli(*args, script=WATCH, plain=True)
        self.assertIn("EVENT:TIMEOUT", blocked)
        self.assertNotIn(private_to_other, blocked)
        direct = self.send("hub", "worker", "Direct recipient")
        self.assertIn(direct, self.cli(*args, script=WATCH, plain=True))
        self.assertIn("EVENT:TIMEOUT", self.cli(*args, script=WATCH, plain=True))
        self.cli("add-cc", "--me", "hub", "--id", private_to_other, "--to", "worker")
        self.assertIn(private_to_other, self.cli(*args, script=WATCH, plain=True))
        self.assertFalse((self.box / "participants/worker/heartbeat.json").exists())
        self.cli("digest", "--me", "other", "--cursor", str(cursor), error="different consumer")
        self.cli("digest", "--me", "missing", error="Unknown participant")


if __name__ == "__main__":
    unittest.main()

