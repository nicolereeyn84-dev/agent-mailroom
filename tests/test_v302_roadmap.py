"""Tests for AgentMailroom v3.0.2 Wave 2: Roadmap overhaul, Own Your Step, Briefing, Scorecard, Multiline & LAN Read-Only Companion."""
import http.client
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from urllib.parse import urlparse

ROOT_DIR = Path(__file__).resolve().parent.parent
SCRIPT = ROOT_DIR / "scripts" / "mailroom.py"
EXTRAS = ROOT_DIR / "extras"
if str(EXTRAS) not in sys.path:
    sys.path.insert(0, str(EXTRAS))

import tower  # noqa: E402
import tower_ui as base_ui  # noqa: E402
import tower_ui_v24 as ui24  # noqa: E402


class TestV302RoadmapAndExtras(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.box = self.base / "mailbox"
        self.state = self.base / "state"
        self.state.mkdir()
        self._orig_state_dir = base_ui.state_dir
        base_ui.state_dir = lambda: self.state

    def tearDown(self):
        base_ui.state_dir = self._orig_state_dir
        self.tmp.cleanup()

    def cli(self, *args, root=None, expect_ok=True):
        cmd = [sys.executable, str(SCRIPT), "--root", str(root or self.box)] + list(args)
        env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", env=env, stdin=subprocess.DEVNULL, timeout=30)
        if expect_ok and r.returncode != 0:
            self.fail(f"CLI failed ({r.returncode}): {args}\nSTDOUT: {r.stdout}\nSTDERR: {r.stderr}")
        return r

    def test_kernel_roadmap_cleanup_reorder_caps_and_complete_step(self):
        self.cli("init", "owner", "hub", "dev", "--mode", "duo", "--goal=v302")
        self.cli("roadmap", "--me", "hub", "--track", "t1", "--track-title", "主线一")
        self.cli("roadmap", "--me", "hub", "--track", "t2", "--track-title", "主线二")
        long_owner = "dev_team_lead_0123456789_long_owner_ok"  # 38 chars <= 40
        long_note = "这是一段超过八十字但小于两百字的详细里程碑说明，" * 5  # 115 chars <= 200
        self.cli("roadmap", "--me", "hub", "--track", "t1", "--key", "s1", "--title", "第一步",
                 "--owner", long_owner, "--note", long_note)
        self.cli("roadmap", "--me", "hub", "--track", "t1", "--key", "s2", "--title", "第二步", "--after", "s1")
        self.cli("roadmap", "--me", "hub", "--track", "t2", "--key", "s3", "--title", "第三步", "--after", "s1,s2")

        rm = json.loads(self.cli("roadmap", "--me", "hub").stdout)["roadmap"]
        s1 = next(m for m in rm["milestones"] if m["key"] == "s1")
        self.assertEqual(s1["owner"], long_owner)
        self.assertEqual(s1["note"], long_note)

        # Clear track moves milestone back to ungrouped
        rm = json.loads(self.cli("roadmap", "--me", "hub", "--key", "s3", "--clear-track").stdout)["roadmap"]
        s3 = next(m for m in rm["milestones"] if m["key"] == "s3")
        self.assertIsNone(s3["track"])

        # Reorder milestones and tracks
        rm = json.loads(self.cli("roadmap", "--me", "hub", "--order", "s3,s2,s1", "--track-order", "t2,t1").stdout)["roadmap"]
        self.assertEqual([m["key"] for m in rm["milestones"]], ["s3", "s2", "s1"])
        self.assertEqual([t["key"] for t in rm["tracks"]], ["t2", "t1"])

        # Removing s1 cleans dangling 's1' inside s2.after and s3.after (Audit Bug #1)
        rm = json.loads(self.cli("roadmap", "--me", "hub", "--remove", "s1").stdout)["roadmap"]
        s2 = next(m for m in rm["milestones"] if m["key"] == "s2")
        s3 = next(m for m in rm["milestones"] if m["key"] == "s3")
        self.assertEqual(s2["after"], [])
        self.assertEqual(s3["after"], ["s2"])

        # Removing track t1 clears orphaned track on s2 (Audit Bug #1b)
        rm = json.loads(self.cli("roadmap", "--me", "hub", "--remove-track", "t1").stdout)["roadmap"]
        s2 = next(m for m in rm["milestones"] if m["key"] == "s2")
        self.assertIsNone(s2["track"])

        # Discuss verdict --step s2 --complete-step marks s2 done atomically
        self.cli("discuss", "open", "--me", "owner", "--title", "定案联动测试",
                 "--members", "hub", "dev", "--mode", "roundtable", "--max-rounds", "0")
        self.cli("discuss", "post", "--me", "hub", "--topic", "d-001", "--stance", "A", "--text", "方案A")
        self.cli("discuss", "post", "--me", "dev", "--topic", "d-001", "--stance", "B", "--text", "方案B")
        self.cli("discuss", "verdict", "--me", "owner", "--topic", "d-001",
                 "--summary", "采用方案A", "--step", "s2", "--complete-step")
        rm = json.loads(self.cli("roadmap", "--me", "hub").stdout)["roadmap"]
        s2 = next(m for m in rm["milestones"] if m["key"] == "s2")
        self.assertEqual(s2["status"], "done")

    def test_own_your_step_nudges_and_empty_inbox_invariant(self):
        self.cli("init", "owner", "hub", "dev", "--mode", "duo")
        self.cli("alias", "--me", "dev", "--name", "小研")
        self.cli("roadmap", "--me", "hub", "--key", "m1", "--title", "核心实现", "--status", "active", "--owner", "dev")
        self.cli("roadmap", "--me", "hub", "--key", "m2", "--title", "昵称归属", "--status", "todo", "--owner", "小研")

        # Empty inbox MUST still strictly output exact "NO_MAIL"
        empty = self.cli("inbox", "--me", "dev", "--text").stdout.strip()
        self.assertEqual(empty, "NO_MAIL")

        # When there is mail, inbox --text appends [我的路线]
        self.cli("send", "--me", "hub", "--to", "dev", "--subject", "开工通知", "--text", "请开始 m1")
        got = self.cli("inbox", "--me", "dev", "--text").stdout
        self.assertIn("[我的路线]", got)
        self.assertIn("m1", got)
        self.assertIn("m2", got)

        # Catchup includes [我的路线]
        cu = self.cli("catchup", "--me", "dev").stdout
        self.assertIn("[我的路线]", cu)

        # Sync includes my_steps
        sy = json.loads(self.cli("sync", "--me", "dev").stdout)
        self.assertEqual([x["key"] for x in sy["my_steps"]], ["m1", "m2"])

        # Sending --done without --step while active step exists triggers gentle hint
        sent1 = json.loads(self.cli("send", "--me", "dev", "--to", "hub", "--subject", "阶段交付",
                                    "--text", "完成了第一批", "--done", "交付模块一").stdout)
        self.assertTrue(any("--step m1=done" in h for h in sent1.get("hints", [])))

        # Sending with --step m1=done marks m1 done and increments scorecard metrics
        self.cli("send", "--me", "dev", "--to", "hub", "--subject", "完成收尾",
                 "--text", "m1 全部完成", "--done", "交付模块二", "--step", "m1=done")
        sc = json.loads(self.cli("scorecard").stdout)
        self.assertEqual(sc["members"]["dev"]["done_outcomes"], 2)
        self.assertEqual(sc["members"]["dev"]["steps_completed"], 1)

    def test_tower_backend_roadmap_crud_join_multiline_briefing_scorecard_and_lan_ro(self):
        # 1. Start with a mailbox WITHOUT 'owner' to test 1-click project('join')
        self.cli("init", "hub", "dev", "--mode", "duo", "--goal=测试项目")
        self.cli("roadmap", "--me", "hub", "--track", "t1", "--track-title", "主线A")
        self.cli("roadmap", "--me", "hub", "--track", "t1", "--key", "s1", "--title", "步骤一", "--owner", "用户")
        self.cli("roadmap", "--me", "hub", "--track", "t1", "--key", "s2", "--title", "步骤二", "--owner", "dev")

        b = ui24.Backend24([{"label": "测试项目", "root": str(self.box), "hub": "hub", "desktop": ""}], human="owner")
        try:
            vm0 = b.vm(full=True)
            self.assertFalse(vm0["projects"][0]["meta"]["joined"])
            self.assertFalse(vm0["lan"]["on"])
            # User-owned milestone surfaced for Global Waiting Bar
            self.assertEqual([x["key"] for x in vm0["projects"][0]["mine_steps"]], ["s1"])

            # 1-click join unlocks editing
            jr = b.project(0, "join", {})
            self.assertTrue(jr["ok"], jr)
            self.assertTrue(b.vm(full=True)["projects"][0]["meta"]["joined"])

            # Roadmap full CRUD via backend
            r_sub = b.roadmap(0, "track", {"key": "sub1", "title": "子线A1", "parent": "t1", "from": "s1", "note": "分支"})
            self.assertTrue(r_sub["ok"], r_sub)
            r_edit = b.roadmap(0, "node", {"key": "s2", "track": "", "after": ["s1"], "note": "已移至未归线"})
            self.assertTrue(r_edit["ok"], r_edit)
            route1 = b.team(0)["route"]
            s2_row = next(m for m in route1["milestones"] if m["key"] == "s2")
            self.assertEqual(s2_row["track"], "")
            self.assertEqual(s2_row["after"], ["s1"])

            # Reorder + remove node + remove sub-track
            r_ord = b.roadmap(0, "reorder", {"order": ["s2", "s1"]})
            self.assertTrue(r_ord["ok"], r_ord)
            self.assertEqual([m["key"] for m in b.team(0)["route"]["milestones"]], ["s2", "s1"])
            r_del = b.roadmap(0, "remove", {"key": "s2"})
            self.assertTrue(r_del["ok"], r_del)
            r_del_tr = b.roadmap(0, "remove_track", {"key": "sub1"})
            self.assertTrue(r_del_tr["ok"], r_del_tr)
            self.assertNotIn("sub1", [t["key"] for t in b.team(0)["route"]["tracks"]])

            # Multiline send preserves intentional newlines + important flag + invalidates _team cache
            pre_total = b.team(0)["total"]
            sr = b.send(0, "all", "第一行说明\n第二行要点\n\n第三行补充", "nonce-ml-1", urgent=False, important=True)
            self.assertTrue(sr["ok"], sr)
            # Immediately visible without waiting 45s cache TTL!
            self.assertEqual(b.team(0)["total"], pre_total + 1)
            body_text = b.letter(0, sr["posted"])["text"]
            self.assertIn("第一行说明\n第二行要点\n\n第三行补充", body_text)
            self.assertTrue(any(l["id"] == sr["posted"] and l["imp"] for l in b.team(0)["letters"]))

            # Answer preserves multiline too
            self.cli("send", "--me", "dev", "--to", "owner", "--subject", "请确认", "--text", "确认下方案",
                     "--need-human", "需要确认", "--via", "tower")
            b._scan(0)
            t_item = next(t for t in b.vm(full=True)["projects"][0]["tasks"] if t["from"] == "dev")
            ar = b.answer(0, t_item["kind"], t_item["key"], t_item["from"], "1. 同意A\n2. 补充B", "nonce-ans-1")
            self.assertTrue(ar["ok"], ar)
            ans_text = b.letter(0, ar["posted"])["text"]
            self.assertIn("1. 同意A\n2. 补充B", ans_text)

            # Staleness telemetry triggers after 6+ letters since roadmap update
            for idx in range(6):
                self.cli("send", "--me", "dev", "--to", "hub", "--subject", f"进展{idx}", "--text", f"完成步骤 {idx}")
            scan = tower.scan_mailbox("", "测试项目", str(self.box), human="owner")
            self.assertTrue(scan["roadmap_stale"]["stale"])
            self.assertGreaterEqual(scan["roadmap_stale"]["letters_since"], 6)

            # Briefing & Scorecard read-only endpoints
            br = b.briefing(0, hours=24)
            self.assertTrue(br["ok"], br)
            self.assertGreaterEqual(br["counts"]["letters"], 7)
            self.assertIn("【近期战报", br["markdown"])
            sc = b.scorecard(0)
            self.assertTrue(sc["ok"], sc)
            self.assertTrue(any(m["who"] == "dev" and m["sent"] >= 7 for m in sc["members"]))

            # LAN Read-Only Companion: opt-in start -> GET works w/ forced read_only=True -> POST/DELETE hard 403 -> stop
            lan_on = b.lan_companion("start")
            self.assertTrue(lan_on["ok"] and lan_on["on"], lan_on)
            parsed = urlparse(lan_on["url"])
            conn = http.client.HTTPConnection("127.0.0.1", parsed.port, timeout=5)
            try:
                host_hdr = f"127.0.0.1:{parsed.port}"
                conn.request("GET", parsed.path, headers={"Host": host_hdr})
                resp1 = conn.getresponse()
                resp1.read()
                self.assertEqual(resp1.status, 302)
                cookie = resp1.getheader("Set-Cookie").split(";", 1)[0]

                conn.request("GET", "/app/state", headers={"Host": host_hdr, "Cookie": cookie})
                resp2 = conn.getresponse()
                st_data = json.loads(resp2.read().decode("utf-8"))
                self.assertEqual(resp2.status, 200)
                self.assertTrue(st_data["read_only"])
                self.assertTrue(st_data["lan_view"])
                self.assertFalse(st_data["lan"]["on"])

                conn.request("GET", "/app/briefing?p=0&hours=24", headers={"Host": host_hdr, "Cookie": cookie})
                resp_b = conn.getresponse()
                self.assertEqual(resp_b.status, 200)
                self.assertTrue(json.loads(resp_b.read().decode("utf-8"))["ok"])

                conn.request("GET", "/app/scorecard?p=0", headers={"Host": host_hdr, "Cookie": cookie})
                resp_s = conn.getresponse()
                self.assertEqual(resp_s.status, 200)
                self.assertTrue(json.loads(resp_s.read().decode("utf-8"))["ok"])

                # Hard reject every mutating HTTP verb with 403
                for method in ("POST", "PUT", "DELETE", "PATCH"):
                    c2 = http.client.HTTPConnection("127.0.0.1", parsed.port, timeout=5)
                    try:
                        c2.request(method, "/app/send", body=b'{"p":0,"text":"hack"}',
                                   headers={"Host": host_hdr, "Cookie": cookie, "Content-Type": "application/json"})
                        r_bad = c2.getresponse()
                        r_bad.read()
                        self.assertEqual(r_bad.status, 403, f"LAN companion must reject {method} with 403")
                    finally:
                        c2.close()
            finally:
                conn.close()
            lan_off = b.lan_companion("stop")
            self.assertTrue(lan_off["ok"] and not lan_off["on"])
        finally:
            b.lan_companion("stop")

        # Read-only desktop backend refuses starting LAN companion
        b_ro = ui24.Backend24([{"label": "只读", "root": str(self.box), "hub": "hub", "desktop": ""}], human="owner", read_only=True)
        self.assertFalse(b_ro.lan_companion("start")["ok"])

    def test_full_text_search_blind_seal_protection_and_send_step(self):
        self.cli("init", "owner", "hub", "dev", "--mode", "duo", "--goal=全文检索验证")
        self.cli("roadmap", "--me", "hub", "--key", "st1", "--title", "量子引擎优化", "--status", "active", "--owner", "dev")
        self.cli("send", "--me", "dev", "--to", "hub", "--subject", "普通标题", "--text", "正文里有隐藏关键词：火星轨道计算细节")

        # Blind-sealed council topic: ONLY 1 of 2 submits -> MUST stay sealed and NEVER leak draft body in search!
        self.cli("discuss", "open", "--me", "owner", "--title", "盲写保密测试",
                 "--members", "hub", "dev", "--mode", "council", "--max-rounds", "1", "--blind")
        self.cli("discuss", "post", "--me", "hub", "--topic", "d-001",
                 "--stance", "机密立场", "--text", "绝对不可泄露的盲写密语XYZ987")

        # Second topic: unsealed roundtable -> body SHOULD be searchable!
        self.cli("discuss", "open", "--me", "owner", "--title", "公开圆桌测试",
                 "--members", "hub", "dev", "--mode", "roundtable", "--max-rounds", "1")
        self.cli("discuss", "post", "--me", "dev", "--topic", "d-002",
                 "--stance", "公开结论", "--text", "公开方案里提到月球基地规划")

        b = ui24.Backend24([{"label": "检索项目", "root": str(self.box), "hub": "hub", "desktop": ""}], human="owner")
        try:
            # 1. Finds letter body match
            r_mail = b.search(0, "火星轨道")
            self.assertTrue(r_mail["ok"])
            self.assertTrue(any(h["kind"] == "mail" and "火星轨道" in h["snippet"] for h in r_mail["hits"]))

            # 2. Finds roadmap milestone match
            r_rt = b.search(0, "量子引擎")
            self.assertTrue(any(h["kind"] == "route" and h["ref"] == "st1" for h in r_rt["hits"]))

            # 3. Finds unsealed discussion body match
            r_open = b.search(0, "月球基地")
            self.assertTrue(any(h["kind"] == "hall" and h["ref"] == "d-002" for h in r_open["hits"]))

            # 4. MUST NOT leak sealed blind draft!
            r_secret = b.search(0, "XYZ987")
            self.assertEqual(r_secret["hits"], [], "Sealed blind draft must NEVER leak in full-text search!")

            # 5. Send with --step advances milestone atomically
            rs = b.send(0, "all", "顺手把 st1 标完", "nonce-step-1", urgent=False, step="st1=done")
            self.assertTrue(rs["ok"], rs)
            st1_after = next(m for m in b.team(0)["route"]["milestones"] if m["key"] == "st1")
            self.assertEqual(st1_after["status"], "done")

            # 6. LAN companion exposes read-only /app/search
            lan = b.lan_companion("start")
            self.assertTrue(lan["ok"])
            parsed = urlparse(lan["url"])
            c = http.client.HTTPConnection("127.0.0.1", parsed.port, timeout=5)
            try:
                hh = f"127.0.0.1:{parsed.port}"
                c.request("GET", parsed.path, headers={"Host": hh})
                resp = c.getresponse()
                resp.read()
                ck = resp.getheader("Set-Cookie").split(";", 1)[0]
                c.request("GET", "/app/search?p=0&q=%E7%81%AB%E6%98%9F%E8%BD%A8%E9%81%93", headers={"Host": hh, "Cookie": ck})
                rs2 = c.getresponse()
                data = json.loads(rs2.read().decode("utf-8"))
                self.assertEqual(rs2.status, 200)
                self.assertTrue(data["ok"] and any(h["kind"] == "mail" for h in data["hits"]))
            finally:
                c.close()
        finally:
            b.lan_companion("stop")


if __name__ == "__main__":
    unittest.main()
