"""Tests & token-economy / concurrency / fault-injection verification for AgentMailroom v2.5."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT_PKG = Path(__file__).resolve().parents[1]
SCRIPT = ROOT_PKG / "scripts" / "mailroom.py"
EXTRAS = ROOT_PKG / "extras"
if str(EXTRAS) not in sys.path:
    sys.path.insert(0, str(EXTRAS))
import tower  # noqa: E402


class TestV25Economy(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.proj = Path(self.tmp.name)
        self.box = self.proj / "box"
        self.run_cli("init", "hub", "worker", "designer", "owner")

    def tearDown(self):
        self.tmp.cleanup()

    def run_raw(self, *args, expect_err=None):
        cmd = [sys.executable, str(SCRIPT), "--root", str(self.box), *args]
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8")
        if expect_err:
            self.assertNotEqual(proc.returncode, 0, f"Expected error '{expect_err}', got stdout={proc.stdout}")
            self.assertIn(expect_err, proc.stderr + proc.stdout)
            return proc.stdout, proc.stderr
        self.assertEqual(proc.returncode, 0, f"Failed: {args}\nOUT:{proc.stdout}\nERR:{proc.stderr}")
        return proc.stdout, proc.stderr

    def run_cli(self, *args, expect_err=None):
        out, _ = self.run_raw(*args, expect_err=expect_err)
        return None if expect_err else json.loads(out)

    def test_version_25_verbatim_text_and_one_shot_idempotent_retry(self):
        proc = subprocess.run([sys.executable, str(SCRIPT), "--version"], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(proc.stdout.strip(), "agent-mailroom 3.1.0 (mailbox format 1)")
        self.run_cli("roadmap", "--me", "hub", "--track", "t1", "--track-title", "主线",
                     "--key", "m1", "--title", "步骤一", "--status", "active")
        # Both --body and --text rejected; neither rejected
        self.run_raw("send", "--me", "worker", "--to", "hub", "--subject", "坏", expect_err="exactly one")
        b = self.proj / "b.md"
        b.write_text("file", encoding="utf-8")
        self.run_raw("send", "--me", "worker", "--to", "hub", "--subject", "坏", "--body", str(b), "--text", "hi", expect_err="exactly one")
        # Bad --step rejected BEFORE posting
        self.run_raw("send", "--me", "worker", "--to", "hub", "--subject", "坏step", "--text", "hi",
                     "--step", "nope=done", expect_err="Unknown milestone")
        self.assertEqual(self.run_cli("sent", "--me", "worker"), [])

        # --text is verbatim by default (does NOT corrupt Windows paths like C:\new\notes.txt)
        out, _ = self.run_raw(
            "send", "--me", "worker", "--id", "worker-001", "--to", "hub", "--subject", "一步交卷",
            "--text", r"路径 C:\new\notes.txt 已核", "--focus", "已交卷休眠", "--on", "idle",
            "--step", "m1=done", "--pause", "--compact", "--done", "完成步骤一"
        )
        self.assertIn("OK worker-001 -> hub", out)
        self.assertIn("steps:m1=done", out)
        self.assertIn("paused", out)

        got = self.run_cli("read", "--me", "hub", "--id", "worker-001")
        self.assertEqual(got["body"], r"路径 C:\new\notes.txt 已核")

        # Now advance state: m1 -> blocked, worker -> focus main (clears pause)
        self.run_cli("roadmap", "--me", "hub", "--key", "m1", "--status", "blocked")
        self.run_cli("focus", "--me", "worker", "--on", "main", "--note", "新任务开工")

        # Replay exact same send command -> MUST NOT roll back m1, focus, or heartbeat!
        out_retry, _ = self.run_raw(
            "send", "--me", "worker", "--id", "worker-001", "--to", "hub", "--subject", "一步交卷",
            "--text", r"路径 C:\new\notes.txt 已核", "--focus", "已交卷休眠", "--on", "idle",
            "--step", "m1=done", "--pause", "--compact", "--done", "完成步骤一"
        )
        self.assertIn("OK worker-001 -> hub", out_retry)
        board = {r["member"]: r for r in self.run_cli("board", "--me", "hub")}
        self.assertEqual(board["worker"]["focus"]["on"], "main")
        self.assertEqual(board["worker"]["focus"]["note"], "新任务开工")
        self.assertNotIn("paused", board["worker"]["checkin"])
        rm = self.run_cli("roadmap", "--me", "hub")
        self.assertEqual(rm["roadmap"]["milestones"][0]["status"], "blocked")

        # Even if sent_fx crashed right after roadmap write (simulate partial sent_fx), retry MUST NOT roll back!
        fx_p = self.box / "participants/worker/sent_fx/worker-001/info.json"
        fx_p.write_text(json.dumps({"focus": True}), encoding="utf-8")
        self.run_raw(
            "send", "--me", "worker", "--id", "worker-001", "--to", "hub", "--subject", "一步交卷",
            "--text", r"路径 C:\new\notes.txt 已核", "--focus", "已交卷休眠", "--on", "idle",
            "--step", "m1=done", "--pause", "--compact", "--done", "完成步骤一"
        )
        board2 = {r["member"]: r for r in self.run_cli("board", "--me", "hub")}
        self.assertEqual(board2["worker"]["focus"]["on"], "main")
        self.assertNotIn("paused", board2["worker"]["checkin"])
        rm2 = self.run_cli("roadmap", "--me", "hub")
        self.assertEqual(rm2["roadmap"]["milestones"][0]["status"], "blocked")

        # Same-second create todo -> pre-write I/O failure (milestone untouched, rev == base_rev) -> retry MUST apply done!
        self.run_cli("roadmap", "--me", "hub", "--track", "t1", "--key", "m2", "--title", "同秒节点", "--status", "todo")
        # Simulate send posted + sent_fx_base recorded at rev=1 + focus written, then roadmap write failed before updating m2
        self.run_raw("send", "--me", "worker", "--id", "worker-002", "--to", "hub", "--subject", "同秒补写",
                     "--text", "同秒测试", "--step", "m2=done", "--pause")
        # Roll disk back to exact pre-roadmap-write crash state (m2 still todo @ rev=1, sent_fx missing steps/pause)
        rm_p = self.box / "roadmap/info.json"
        rm_d = json.loads(rm_p.read_text(encoding="utf-8"))
        for m in rm_d["milestones"]:
            if m["key"] == "m2":
                m["status"] = "todo"
                m["rev"] = 1
        rm_p.write_text(json.dumps(rm_d, ensure_ascii=False), encoding="utf-8")
        (self.box / "participants/worker/sent_fx/worker-002/info.json").write_text(json.dumps({"focus": True}), encoding="utf-8")
        # Retry same command -> CAS sees m2.rev == base_rev(1) -> MUST apply m2=done!
        self.run_raw("send", "--me", "worker", "--id", "worker-002", "--to", "hub", "--subject", "同秒补写",
                     "--text", "同秒测试", "--step", "m2=done", "--pause")
        rm3 = self.run_cli("roadmap", "--me", "hub")
        m2_row = next(m for m in rm3["roadmap"]["milestones"] if m["key"] == "m2")
        self.assertEqual(m2_row["status"], "done")
        self.assertEqual(m2_row["rev"], 2)

        # Explicit --escape-newlines decodes \n
        r2 = self.run_cli("send", "--me", "worker", "--to", "hub", "--subject", "多行",
                          "--text", "第一行\\n第二行", "--escape-newlines")
        self.assertEqual(self.run_cli("read", "--me", "hub", "--id", r2["posted"])["body"], "第一行\n第二行")

    def test_inbox_mid_batch_failure_leaves_zero_receipts(self):
        r1 = self.run_cli("send", "--me", "hub", "--to", "worker", "--subject", "第一封", "--text", "正文一")
        r2 = self.run_cli("send", "--me", "hub", "--to", "worker", "--subject", "第二封", "--text", "正文二")
        # Simulate second letter body temporarily missing (VBoxSF sync race)
        l2_body = self.box / "participants/hub/sent" / r2["posted"] / "letter.md"
        saved = l2_body.read_bytes()
        l2_body.unlink()

        out_err, _ = self.run_raw("inbox", "--me", "worker", "--ack", "--text", "--no-pulse", expect_err="letter.md")
        self.assertEqual(out_err, "")
        # CRITICAL: first letter MUST NOT have a receipt!
        self.assertFalse((self.box / "participants/worker/receipts" / r1["posted"]).exists())

        # Restore second letter -> retry delivers BOTH letters and acks both!
        l2_body.write_bytes(saved)
        out_ok, _ = self.run_raw("inbox", "--me", "worker", "--ack", "--text", "--no-pulse")
        self.assertIn("正文一", out_ok)
        self.assertIn("正文二", out_ok)
        self.assertEqual(self.run_cli("check", "--me", "worker", "--no-pulse"), [])

    def test_inbox_batch_guards_superseded_and_deferred_no_false_ack(self):
        self.run_raw("inbox", "--me", "worker", "--limit", "0", expect_err=">= 1")
        self.run_raw("inbox", "--me", "worker", "--max-chars", "0", expect_err=">= 1")

        out, _ = self.run_raw("inbox", "--me", "worker", "--text", "--no-pulse")
        self.assertEqual(out.strip(), "NO_MAIL")

        self.run_cli("send", "--me", "hub", "--to", "worker", "--subject", "旧包", "--text", "X" * 400)
        self.run_cli("send", "--me", "hub", "--to", "worker", "--subject", "新包", "--text", "新正文短", "--supersede", "hub-001")
        self.run_cli("send", "--me", "hub", "--to", "worker", "--subject", "二号任务", "--text", "A" * 100)
        self.run_cli("send", "--me", "hub", "--to", "worker", "--subject", "超预算长信", "--text", "B" * 500)

        out, _ = self.run_raw("inbox", "--me", "worker", "--ack", "--text", "--max-chars", "200")
        self.assertIn("[SKIP] hub-001 已由 hub-002 取代", out)
        self.assertNotIn("XXXXX", out)
        self.assertIn("新正文短", out)
        self.assertIn("A" * 100, out)
        self.assertIn("未展开剩余 1 封", out)
        self.assertNotIn("B" * 500, out)

        rem = self.run_cli("check", "--me", "worker", "--no-pulse")
        self.assertEqual([r["id"] for r in rem], ["hub-004"])

        out2, _ = self.run_raw("inbox", "--me", "worker", "--ack", "--text", "--max-chars", "200")
        self.assertIn("B" * 500, out2)
        out3, _ = self.run_raw("inbox", "--me", "worker", "--text", "--no-pulse")
        self.assertEqual(out3.strip(), "NO_MAIL")

    def test_concurrent_roadmap_step_no_lost_update(self):
        self.run_cli("roadmap", "--me", "hub", "--track", "t1", "--track-title", "并发线")
        for i in range(1, 7):
            self.run_cli("roadmap", "--me", "hub", "--track", "t1", "--key", f"m{i}", "--title", f"节点{i}", "--status", "todo")

        # 6 concurrent subprocesses updating m1..m6 simultaneously (mix of send --step & roadmap)
        procs = []
        for i in range(1, 7):
            if i % 2 == 1:
                who = "worker" if i == 1 else ("designer" if i == 3 else "hub")
                args = [sys.executable, str(SCRIPT), "--root", str(self.box),
                        "send", "--me", who, "--id", f"{who}-{i:03d}", "--to", "owner",
                        "--subject", f"并发{i}", "--text", f"完成{i}", "--step", f"m{i}=done"]
            else:
                args = [sys.executable, str(SCRIPT), "--root", str(self.box),
                        "roadmap", "--me", "hub", "--key", f"m{i}", "--status", "done"]
            procs.append(subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8"))
        results = [p.communicate(timeout=30) + (p.returncode,) for p in procs]
        for out, err, rc in results:
            self.assertEqual(rc, 0, f"Concurrent proc failed: OUT={out} ERR={err}")

        rm = self.run_cli("roadmap", "--me", "hub")
        statuses = {m["key"]: m["status"] for m in rm["roadmap"]["milestones"]}
        for i in range(1, 7):
            self.assertEqual(statuses[f"m{i}"], "done", f"Lost update on m{i}: {statuses}")

    def test_important_catchup_dedup_and_compact_sync_completeness(self):
        att = self.proj / "spec.md"
        att.write_text("附件正文", encoding="utf-8")
        r_pin = self.run_cli("send", "--me", "hub", "--to", "worker", "--subject", "总规矩",
                             "--text", "铁律一条唯一正文", "--important",
                             "--attach", "spec.md", "--need-human", "窗口拍板",
                             "--priority", "timed", "--via", "window", "--due", "2026-12-10")
        self.run_cli("pin", "--me", "hub", "--id", r_pin["posted"])
        self.run_cli("roadmap", "--me", "hub", "--summary", "推进阶段", "--track", "a", "--track-title", "线A")
        for i in range(1, 13):
            self.run_cli("roadmap", "--me", "hub", "--track", "a", "--key", f"m{i}", "--title", f"活{i}", "--status", "active", "--owner", "worker")
        self.run_cli("focus", "--me", "worker", "--on", "backup", "--main", "主线A", "--backup", "备胎B", "--note", "切备胎")

        # Verify tower.scan_mailbox exposes important boolean
        snap = tower.scan_mailbox("d", "test", str(self.box), "owner")
        self.assertTrue(snap["timeline"][0]["important"])

        # Catchup: unread pin body appears ONLY ONCE AND preserves ALL metadata (important, attach, need_human, via, due)!
        cu, _ = self.run_raw("catchup", "--me", "worker", "--ack")
        self.assertEqual(cu.count("铁律一条唯一正文"), 1)
        self.assertIn("[重要]", cu)
        self.assertIn("[附件] spec.md", cu)
        self.assertIn("窗口拍板", cu)
        self.assertIn("需去窗口", cu)
        self.assertIn("截止:2026-12-10", cu)
        self.assertIn("backup=备胎B", cu)
        self.assertIn("另余 2 个在办/卡住节点", cu)
        self.assertEqual(self.run_cli("check", "--me", "worker", "--no-pulse"), [])

        # Catchup on ALREADY-READ pin also preserves all metadata in [PIN] block
        cu2, _ = self.run_raw("catchup", "--me", "worker", "--no-pulse")
        self.assertEqual(cu2.count("铁律一条唯一正文"), 1)
        self.assertIn("[重要]", cu2)
        self.assertIn("[附件] spec.md", cu2)
        self.assertIn("需去窗口", cu2)

        # sync --compact MUST NOT return NO_CHANGE when for_human or soft wait exists!
        self.run_cli("send", "--me", "hub", "--to", "owner", "--subject", "请拍板", "--text", "选甲乙",
                     "--need-human", "用户选甲乙")
        syn_h, _ = self.run_raw("sync", "--me", "worker", "--human", "owner", "--compact")
        self.assertNotEqual(syn_h.strip(), "NO_CHANGE")
        self.assertIn("用户选甲乙", syn_h)

        self.run_cli("resolve-human", "--me", "owner", "--id", "hub-002")
        self.run_cli("wait", "--me", "hub", "--key", "soft-1", "--on", "worker", "--need", "顺便看一眼", "--default", "照旧")
        syn_w, _ = self.run_raw("sync", "--me", "worker", "--human", "owner", "--compact")
        self.assertNotEqual(syn_w.strip(), "")
        self.assertNotEqual(syn_w.strip(), "NO_CHANGE")
        self.assertIn("软等待", syn_w)

    def test_via_reply_mode_and_tower_scan(self):
        self.run_raw("send", "--me", "hub", "--to", "owner", "--subject", "非法降级", "--text", "hi",
                     "--gate-owner", "安装启动", "--via", "tower", expect_err="Cannot combine --gate-owner")
        r1 = self.run_cli("send", "--me", "hub", "--to", "owner", "--subject", "授权", "--text", "请当面授权",
                          "--need-human", "当面说启动", "--gate-owner", "安装启动")
        r2 = self.run_cli("send", "--me", "hub", "--to", "owner", "--subject", "窗口选择题", "--text", "我在窗口等你选",
                          "--need-human", "在主设计窗口选A/B", "--via", "window")
        r3 = self.run_cli("send", "--me", "hub", "--to", "owner", "--subject", "普通拍板", "--text", "方案甲行不行",
                          "--need-human", "确认方案甲")
        self.run_cli("wait", "--me", "worker", "--key", "quiz-1", "--on", "owner", "--need", "窗口填空", "--via", "window")

        snap = tower.scan_mailbox("d", "test", str(self.box), "owner")
        by_key = {t["key"]: t for t in snap["human_tasks"]}
        self.assertEqual(by_key[r1["posted"]]["via"], "window")
        self.assertEqual(by_key[r2["posted"]]["via"], "window")
        self.assertEqual(by_key[r3["posted"]]["via"], "tower")
        self.assertEqual(by_key["quiz-1"]["via"], "window")


if __name__ == "__main__":
    unittest.main()
