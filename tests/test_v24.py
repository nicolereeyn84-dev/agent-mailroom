"""Regression & protocol tests for AgentMailroom v2.4."""
import json
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT_PKG = Path(__file__).resolve().parents[1]
SCRIPT = ROOT_PKG / "scripts" / "mailroom.py"
EXTRAS = ROOT_PKG / "extras"
if str(EXTRAS) not in sys.path:
    sys.path.insert(0, str(EXTRAS))
import tower  # noqa: E402


class TestV24Protocol(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.proj = Path(self.tmp.name)
        self.box = self.proj / "box"
        self.run_cli("init", "hub", "worker", "designer", "owner")

    def tearDown(self):
        self.tmp.cleanup()

    def run_cli(self, *args, script=SCRIPT, expect_err=None):
        cmd = [sys.executable, str(script), "--root", str(self.box), *args]
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8")
        if expect_err:
            self.assertNotEqual(proc.returncode, 0, f"Expected error {expect_err}, got stdout={proc.stdout}")
            self.assertIn(expect_err, proc.stderr + proc.stdout)
            return None
        self.assertEqual(proc.returncode, 0, f"CLI failed: {args}\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")
        return json.loads(proc.stdout)

    def write_body(self, name, text):
        p = self.proj / name
        p.write_text(text, encoding="utf-8")
        return str(p)

    def test_version_is_24_and_format_still_1(self):
        proc = subprocess.run([sys.executable, str(SCRIPT), "--version"], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(proc.stdout.strip(), "agent-mailroom 3.1.0 (mailbox format 1)")
        fmt = json.loads((self.box / "format" / "info.json").read_text(encoding="utf-8"))
        self.assertEqual(fmt, {"format": "agent-mailroom", "version": 1})

    def test_priority_due_done_and_four_tier_scan(self):
        b1 = self.write_body("b1.md", "请选声线")
        b2 = self.write_body("b2.md", "检查测试资源期限")
        b3 = self.write_body("b3.md", "顺手发个usage")
        local_due = (datetime.now().astimezone() + timedelta(days=2)).replace(microsecond=0).isoformat()

        r1 = self.run_cli("send", "--me", "hub", "--to", "owner", "--subject", "卡线挑声线", "--body", b1,
                          "--need-human", "盲听挑定7个候选声线", "--priority", "blocking",
                          "--done", "完成42条样本汇总")
        r2 = self.run_cli("send", "--me", "hub", "--to", "owner", "--subject", "停订阅节点", "--body", b2,
                          "--need-human", "停工作台订阅", "--priority", "timed", "--due", local_due)
        r3 = self.run_cli("send", "--me", "hub", "--to", "owner", "--subject", "顺手记额度", "--body", b3,
                          "--need-human", "路过窗口发 /usage", "--priority", "low")
        # Also wait with normal tier
        self.run_cli("wait", "--me", "worker", "--key", "review-25", "--on", "owner",
                     "--need", "看N组25句", "--priority", "normal")

        # Duplicate send with identical priority/due/done is idempotent
        r3_dup = self.run_cli("send", "--me", "hub", "--to", "owner", "--subject", "顺手记额度", "--body", b3,
                              "--need-human", "路过窗口发 /usage", "--priority", "low")
        self.assertEqual(r3_dup["posted"], r3["posted"])

        # Same wait key with different priority must fail
        self.run_cli("wait", "--me", "worker", "--key", "review-25", "--on", "owner",
                     "--need", "看N组25句", "--priority", "blocking", expect_err="different wait")

        snap = tower.scan_mailbox("d", "test", str(self.box), "owner")
        # Only blocking enters legacy human_queue (triggers red lamp)
        self.assertEqual([h["key"] for h in snap["human_queue"]], [r1["posted"]])
        self.assertEqual(snap["level"], "red")
        # All 4 tiers appear in human_tasks ordered blocking -> timed -> normal -> low
        tiers = [t["tier"] for t in snap["human_tasks"]]
        self.assertEqual(tiers, ["blocking", "timed", "normal", "low"])
        self.assertEqual(snap["human_tasks"][0]["source_letter_id"], r1["posted"])
        self.assertEqual(snap["human_tasks"][1]["due"], local_due)
        # Outcome aggregated
        self.assertEqual(len(snap["outcomes"]), 1)
        self.assertEqual(snap["outcomes"][0]["text"], "完成42条样本汇总")
        self.assertEqual(snap["outcomes"][0]["letter"], r1["posted"])

    def test_alias_and_roadmap_with_outcomes(self):
        # Alias set / list / clear
        self.run_cli("alias", "--me", "designer", "--name", "设计成员")
        self.run_cli("alias", "--me", "hub", "--of", "worker", "--name", "实现成员")
        listed = self.run_cli("alias", "--me", "hub")
        self.assertEqual(listed["aliases"], {"designer": "设计成员", "worker": "实现成员"})
        board = {r["member"]: r for r in self.run_cli("board", "--me", "hub")}
        self.assertEqual(board["designer"]["alias"], "设计成员")
        self.assertEqual(board["worker"]["alias"], "实现成员")
        self.assertIsNone(board["hub"]["alias"])

        # Roadmap CRUD + tracks + blocked + readable due/owner + outcomes aggregation
        self.run_cli("roadmap", "--me", "hub", "--summary", "功能验收与兼容回归并行",
                     "--track", "a", "--track-title", "A 验收线", "--track-note", "0123abcd 在线观察")
        self.run_cli("roadmap", "--me", "hub", "--track", "a",
                     "--key", "m1", "--title", "装包上线", "--status", "done", "--owner", "worker", "--note", "0123abcd")
        local_m2_due = (datetime.now().astimezone() + timedelta(days=1)).replace(microsecond=0).isoformat()
        self.run_cli("roadmap", "--me", "hub", "--track", "a",
                     "--key", "m2", "--title", "48h 灰度观察",
                     "--status", "active", "--owner", "中枢→主设计", "--due", local_m2_due)
        self.run_cli("roadmap", "--me", "hub", "--track", "a",
                     "--key", "m3", "--title", "核对两项测试结果",
                     "--status", "blocked", "--owner", "她当面", "--due", "验收结束以前", "--after", "m1,m2")
        # Self-dependency and 2-node / 3-node cycles must all fail
        self.run_cli("roadmap", "--me", "hub", "--key", "m3", "--after", "m3", expect_err="depend on itself")
        self.run_cli("roadmap", "--me", "hub", "--key", "m2", "--after", "m3", expect_err="Circular dependency")
        self.run_cli("roadmap", "--me", "hub", "--key", "m2", "--after", "m1")
        self.run_cli("roadmap", "--me", "hub", "--key", "m1", "--after", "m3", expect_err="Circular dependency")
        self.run_cli("pool-add", "--me", "hub", "--key", "card-30", "--title", "卡30逐条核验")
        self.run_cli("pool-claim", "--me", "designer", "--key", "card-30")
        self.run_cli("pool-done", "--me", "designer", "--key", "card-30", "--result", "docs/c30.md")
        b = self.write_body("b.md", "交稿")
        self.run_cli("send", "--me", "worker", "--to", "hub", "--subject", "装包完成", "--body", b, "--done", "安装正式版 0123abcd")

        rm = self.run_cli("roadmap", "--me", "designer")
        self.assertEqual(rm["roadmap"]["summary"], "功能验收与兼容回归并行")
        self.assertEqual([t["key"] for t in rm["roadmap"]["tracks"]], ["a"])
        self.assertEqual([m["key"] for m in rm["roadmap"]["milestones"]], ["m1", "m2", "m3"])
        self.assertEqual(rm["roadmap"]["milestones"][2]["status"], "blocked")
        self.assertEqual(rm["roadmap"]["milestones"][2]["due"], "验收结束以前")
        self.assertEqual(rm["roadmap"]["milestones"][2]["after"], ["m1", "m2"])
        self.assertEqual(rm["roadmap"]["milestones"][1]["owner"], "中枢→主设计")
        # Empty --after clears prerequisites
        rm_cleared = self.run_cli("roadmap", "--me", "hub", "--key", "m3", "--after", "")
        self.assertEqual(rm_cleared["roadmap"]["milestones"][2]["after"], [])
        self.assertEqual(len(rm["outcomes"]), 2)
        kinds = {o["kind"] for o in rm["outcomes"]}
        self.assertEqual(kinds, {"letter_done", "pool_done"})

        snap = tower.scan_mailbox("d", "test", str(self.box), "owner")
        self.assertEqual(snap["aliases"]["designer"], "设计成员")
        self.assertEqual(snap["roadmap"]["summary"], "功能验收与兼容回归并行")
        self.assertEqual(len(snap["outcomes"]), 2)

        self.run_cli("alias", "--me", "designer", "--clear")
        self.assertNotIn("designer", self.run_cli("alias", "--me", "hub")["aliases"])

    def test_roadmap_subtracks_parent_from_and_guards(self):
        self.run_cli("roadmap", "--me", "hub", "--track", "a", "--track-title", "主干线")
        self.run_cli("roadmap", "--me", "hub", "--track", "b", "--track-title", "并行线B")
        self.run_cli("roadmap", "--me", "hub", "--track", "a", "--key", "a1", "--title", "分叉起点", "--status", "done")
        self.run_cli("roadmap", "--me", "hub", "--track", "b", "--key", "b1", "--title", "B的节点", "--status", "todo")

        # Valid sub-track branching from a1 on track a
        rm = self.run_cli("roadmap", "--me", "hub", "--track", "a-sub", "--track-title", "A子线",
                          "--parent", "a", "--from", "a1")
        sub = next(t for t in rm["roadmap"]["tracks"] if t["key"] == "a-sub")
        self.assertEqual(sub["parent"], "a")
        self.assertEqual(sub["from"], "a1")

        # Guards: self-parent, unknown parent, 3-level nesting, making parent into child, bad --from, removing parent with child
        self.run_cli("roadmap", "--me", "hub", "--track", "a", "--parent", "a", expect_err="own parent")
        self.run_cli("roadmap", "--me", "hub", "--track", "x", "--track-title", "X", "--parent", "nope", expect_err="Unknown parent")
        self.run_cli("roadmap", "--me", "hub", "--track", "a-grand", "--track-title", "孙线", "--parent", "a-sub", expect_err="one level")
        self.run_cli("roadmap", "--me", "hub", "--track", "a", "--parent", "b", expect_err="already has sub-tracks")
        self.run_cli("roadmap", "--me", "hub", "--track", "a-sub", "--from", "b1", expect_err="must exist on parent track")
        self.run_cli("roadmap", "--me", "hub", "--track", "b", "--from", "a1", expect_err="Set --parent")
        self.run_cli("roadmap", "--me", "hub", "--remove-track", "a", expect_err="still has sub-tracks")

        # Removing milestone a1 clears dangling from on a-sub
        rm2 = self.run_cli("roadmap", "--me", "hub", "--remove", "a1")
        sub2 = next(t for t in rm2["roadmap"]["tracks"] if t["key"] == "a-sub")
        self.assertIsNone(sub2["from"])

        # Re-add a1, set from, then --parent= clears both parent and from; then track a can be removed
        self.run_cli("roadmap", "--me", "hub", "--track", "a", "--key", "a1", "--title", "分叉起点")
        self.run_cli("roadmap", "--me", "hub", "--track", "a-sub", "--from", "a1")
        rm3 = self.run_cli("roadmap", "--me", "hub", "--track", "a-sub", "--parent=")
        sub3 = next(t for t in rm3["roadmap"]["tracks"] if t["key"] == "a-sub")
        self.assertIsNone(sub3["parent"])
        self.assertIsNone(sub3["from"])
        rm4 = self.run_cli("roadmap", "--me", "hub", "--remove-track", "a")
        self.assertNotIn("a", [t["key"] for t in rm4["roadmap"]["tracks"]])

    def test_smart_heartbeat_pause_guard_and_three_ui_bugs(self):
        # 1. check pulses by default; --no-pulse does not create heartbeat.json
        self.run_cli("check", "--me", "worker", "--no-pulse")
        self.assertFalse((self.box / "participants/worker/heartbeat.json").exists())
        self.run_cli("check", "--me", "worker")
        self.assertTrue((self.box / "participants/worker/heartbeat.json").is_file())

        # 2. Idle focus after check -> standby (NOT active!)
        self.run_cli("focus", "--me", "worker", "--on", "idle", "--note", "等派单")
        # 3. Paused member updating idle focus note MUST STAY PAUSED!
        self.run_cli("pause", "--me", "designer")
        self.run_cli("focus", "--me", "designer", "--on", "idle", "--note", "休眠期改备注")

        # Send 3 old letters to paused designer -> must NOT trigger unread_alerts!
        old_iso = (datetime.now(timezone.utc) - timedelta(minutes=25)).isoformat(timespec="seconds")
        for i in range(1, 4):
            bf = self.write_body(f"old{i}.md", f"广播 {i}")
            r = self.run_cli("send", "--me", "hub", "--to", "designer", "--subject", f"广播 {i}", "--body", bf)
            info_p = self.box / "participants/hub/sent" / r["posted"] / "info.json"
            d = json.loads(info_p.read_text(encoding="utf-8"))
            d["sent"] = old_iso
            info_p.write_text(json.dumps(d), encoding="utf-8")

        # Make hub also idle > 30m so only worker is standby and designer is paused
        hub_hb = self.box / "participants/hub/heartbeat.json"
        hub_hb.write_text(json.dumps({"paused": datetime.now(timezone.utc).isoformat(timespec="seconds")}), encoding="utf-8")

        snap = tower.scan_mailbox("d", "test", str(self.box), "owner")
        rows = {m["who"]: m for m in snap["member_rows"]}
        self.assertEqual(rows["worker"]["state"], "standby")
        self.assertEqual(rows["designer"]["state"], "paused")
        self.assertEqual(rows["designer"]["paused_unread_count"], 3)
        self.assertEqual(snap["unread_alerts"], [])
        self.assertEqual(snap["level"], "grey")  # standby, not yellow!

        # 4. Now pause worker too -> all members paused -> project is dormant (NOT yellow!)
        self.run_cli("pause", "--me", "worker")
        snap2 = tower.scan_mailbox("d", "test", str(self.box), "owner")
        self.assertEqual(snap2["level"], "dormant")
        self.assertEqual(snap2["status_text"], "已休眠")

        # 5. Working focus (--on main) DOES wake paused member & updates heartbeat
        self.run_cli("focus", "--me", "designer", "--on", "main", "--note", "重新开工")
        snap3 = tower.scan_mailbox("d", "test", str(self.box), "owner")
        rows3 = {m["who"]: m for m in snap3["member_rows"]}
        self.assertEqual(rows3["designer"]["state"], "active")

    def test_v21_compat_reads_v24_letter(self):
        v21 = ROOT_PKG / "tests" / "compat" / "mailroom_v21.py"
        self.assertTrue(v21.is_file(), "mailroom_v21.py missing")
        b = self.write_body("compat.md", "v2.4 letter body")
        r = self.run_cli("send", "--me", "hub", "--to", "worker", "--subject", "v2.4 新标签", "--body", b,
                         "--need-human", "确认发布", "--priority", "timed", "--due", "2026-12-10",
                         "--done", "完成协议升级")
        got = self.run_cli("read", "--me", "worker", "--id", r["posted"], script=v21)
        self.assertEqual(got["body"], "v2.4 letter body")
        self.run_cli("ack", "--me", "worker", "--id", r["posted"], "--digest", got["sha256"], script=v21)


if __name__ == "__main__":
    unittest.main()
