"""v3.0.1 experience & bugfix regression tests (A + B + C groups, synthetic mailboxes only)."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "extras") not in sys.path:
    sys.path.insert(0, str(ROOT / "extras"))

if __package__:
    from .test_v30_discuss import Meeting
    from .test_v30 import kernel, tower
else:
    from test_v30_discuss import Meeting
    from test_v30 import kernel, tower

import tower_ui_v24 as ui


class TestV301Kernel(Meeting):
    def test_version_is_301(self):
        self.assertTrue(kernel.VERSION.startswith(("agent-mailroom 3.0.", "agent-mailroom 3.1.", "agent-mailroom 3.2.")))

    def test_note_and_verdict_limits_hard_reject(self):
        self.cli(*self.create)
        # 2000 chars note accepted intact (no silent truncation)
        ok_note = "插" * 2000
        self.advance("--note-only", "--note", ok_note)
        self.assertEqual(self.meta_of()["interjections"][0]["note"], ok_note)
        # 2001 chars hard rejected
        self.rejected(*self.args("advance"), "--note-only", "--note", "插" * 2001)

        # 2001 chars verdict summary or minority hard rejected (raised to 2000 in v3.0.3)
        self.rejected(*self.args("verdict"), "--summary", "决" * 2001)
        self.rejected(*self.args("verdict"), "--summary", "OK", "--minority", "异" * 2001)

        # 2000 chars accepted intact; showcase note safely trimmed to 160
        ok_sum = "决" * 2000
        ok_min = "异" * 2000
        self.cli(*self.args("verdict"), "--summary", ok_sum, "--minority", ok_min, "--to-showcase")
        m = self.meta_of()
        self.assertEqual(m["verdict"]["summary"], ok_sum)
        self.assertEqual(m["verdict"]["minority"], ok_min)
        item, = self.items()
        self.assertEqual(len(item["note"]), 160)

    def test_extend_rounds_from_round_and_verdict_up_to_cap(self):
        self.cli(*self.create, "--max-rounds", "1")
        self.post("alpha", "R0-A")
        self.post("beta", "R0-B")
        # Advance to round 1, then to verdict
        self.advance()
        self.assertEqual(self.meta_of()["phase"], "round_1")
        self.advance("--to-verdict")
        self.assertEqual(self.meta_of()["phase"], "verdict")

        # Extend from verdict -> opens round_2 with max_rounds=2
        res = self.advance("--extend", "--note", "加一轮追问")
        self.assertEqual((res["phase"], res["current_round"], res["max_rounds"]), ("round_2", 2, 2))
        self.assertEqual(self.meta_of()["interjections"][-1]["note"], "加一轮追问")

        # Non-manager/non-chair cannot extend
        self.rejected(*self.args("advance", "alpha"), "--extend")

        # Extend repeatedly up to cap 10
        for expected in range(3, 11):
            r = self.advance("--extend")
            self.assertEqual((r["current_round"], r["max_rounds"], r["phase"]),
                             (expected, expected, "round_%d" % expected))
        # Exceeding cap 10 hard rejected
        self.rejected(*self.args("advance"), "--extend")

        # Closed discussion cannot be extended
        self.cli(*self.vote)
        self.rejected(*self.args("advance"), "--extend")

    def test_followup_append_semantics_and_isolation(self):
        self.cli(*self.create)
        # During blind seal, --append is strictly forbidden
        self.rejected(*self.args("post", "alpha"), "--stance", "Late", "--append")
        # --reply-to without --append is rejected
        self.rejected(*self.args("post", "alpha"), "--stance", "Main", "--reply-to", "x")

        # Complete round 0 to unseal
        self.post("alpha", "Main-0A")
        self.post("beta", "Main-0B")
        self.assertTrue(self.meta_of()["revealed"])

        # Append followups after reveal (same round, preserves main entry)
        f1 = self.post("alpha", "补充一", "--append", "--reply-to", "关于方案 B 的延迟", "--text", "详细补充一")
        f2 = self.post("alpha", "补充二", "--append", "--text", "详细补充二")
        self.assertNotEqual(f1["id"], f2["id"])

        # Default post without --append still idempotently overwrites main entry without touching followups
        self.post("alpha", "Main-0A-Updated")
        entries = self.read()["entries"]
        alpha_r0 = [e for e in entries if e["member"] == "alpha" and e["round"] == 0]
        self.assertEqual(len(alpha_r0), 3)
        self.assertEqual(alpha_r0[0]["stance"], "Main-0A-Updated")
        self.assertNotIn("kind", alpha_r0[0])
        self.assertEqual([e["kind"] for e in alpha_r0[1:]], ["followup", "followup"])
        self.assertEqual(alpha_r0[1]["reply_to"], "关于方案 B 的延迟")

        # Anonymous peer view preserves kind/reply_to and unique IDs without leaking alpha or ts
        beta_raw = self.raw((*self.args("read", "beta"), "--compact"))
        self.assertNotIn("alpha", beta_raw)
        beta_view = json.loads(beta_raw)
        peer_fus = [e for e in beta_view["entries"] if e.get("kind") == "followup"]
        self.assertEqual(len(peer_fus), 2)
        self.assertEqual(len({e["id"] for e in beta_view["entries"]}), len(beta_view["entries"]))
        self.assertTrue(all("ts" not in e for e in peer_fus))
        self.assertEqual(peer_fus[0]["reply_to"], "关于方案 B 的延迟")

        # Verdict & closed forbid --append
        self.advance("--to-verdict")
        self.rejected(*self.args("post", "alpha"), "--stance", "Too late", "--append")
        self.cli(*self.vote)
        self.rejected(*self.args("post", "alpha"), "--stance", "Closed", "--append")

    def test_refs_and_style_and_legacy_compat(self):
        # First topic with story style
        self.cli(*self.create, "--style", "story")
        self.assertEqual(self.meta_of()["style"], "story")
        self.assertEqual(self.meta_of()["refs"], [])
        self.cli(*self.vote)

        # Second topic referencing d-001 with plain style
        t2 = self.cli("discuss", "open", "--me", "owner", "--title", "Followup Topic",
                      "--members", "alpha", "beta", "--refs", "d-001", "--style", "plain")
        self.assertEqual(t2["id"], "d-002")
        m2 = kernel.load(self.parent / "d-002" / "meta.json")
        self.assertEqual(m2["refs"], ["d-001"])
        self.assertEqual(m2["style"], "plain")

        # Unknown ref or invalid style rejected
        self.rejected(*self.create, "--refs", "d-999")
        self.rejected(*self.create, "--style", "poetry")

        # Legacy v3.0.0 meta.json lacking refs/style still loads cleanly
        m_legacy = dict(m2)
        m_legacy.pop("refs", None)
        m_legacy.pop("style", None)
        kernel.write(self.parent / "d-002" / "meta.json", m_legacy)
        snap_meta, _ = kernel.discussion_snapshot(self.parent / "d-002")
        self.assertEqual(snap_meta["id"], "d-002")


class TestV301TowerUI(Meeting):
    def _backend(self, human="owner"):
        self._state_tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._state_tmp.cleanup)
        orig = ui.base.state_dir
        ui.base.state_dir = lambda: Path(self._state_tmp.name)
        self.addCleanup(setattr, ui.base, "state_dir", orig)
        return ui.Backend24([dict(label="Synthetic", root=str(self.box), hub="alpha", desktop="")], human=human)

    def test_custom_chair_and_member_and_owner_views(self):
        self.cli("project", "--me", "owner", "--leads", "gamma")
        self.cli("discuss", "open", "--me", "gamma", "--title", "ChairCheck",
                 "--members", "alpha", "beta", "--chair", "gamma", "--style", "story")

        b_chair = self._backend(human="gamma")
        b_member = self._backend(human="beta")
        b_owner = self._backend(human="owner")

        # After alpha posts (still blind sealed):
        self.post("alpha", "SecretMarker1", "--text", "SecretBody1")
        for b in (b_chair, b_member, b_owner):
            b._scan(0)

        t_chair = b_chair.discussion(0, "d-001")["topic"]
        raw_chair = json.dumps(t_chair, ensure_ascii=False)
        self.assertEqual(t_chair["submitted"], ["alpha"])
        self.assertEqual(t_chair["pending"], ["beta"])
        self.assertTrue(t_chair["sealed"])
        self.assertNotIn("SecretMarker1", raw_chair)
        self.assertNotIn("SecretBody1", raw_chair)
        self.assertNotIn("--me 方案", raw_chair)
        # Anti-self-identification line & style hint present in round 0 blind cmd
        self.assertIn("请勿在标题或正文中自报自己的代号或职称", t_chair["cmds"]["alpha"])
        self.assertIn("五句大白话", t_chair["cmds"]["alpha"])

        # After beta posts (auto-revealed, anonymous phase):
        self.post("beta", "SecretMarker2", "--text", "SecretBody2")
        for b in (b_chair, b_member, b_owner):
            b._scan(0)

        # Custom chair: anonymous, NO --me 方案 A, cmd_disabled populated
        t_chair2 = b_chair.discussion(0, "d-001")["topic"]
        raw_chair2 = json.dumps(t_chair2, ensure_ascii=False)
        self.assertFalse(t_chair2["sealed"])
        self.assertEqual(len(t_chair2["submitted"]), 2)
        self.assertNotIn("--me 方案", raw_chair2)
        self.assertEqual(len(t_chair2["cmd_disabled"]), 2)
        self.assertTrue(all(v == "" for v in t_chair2["cmds"].values()))

        # Participating member beta: gets own real --me beta cmd, anonymous peer disabled
        t_mem2 = b_member.discussion(0, "d-001")["topic"]
        raw_mem2 = json.dumps(t_mem2, ensure_ascii=False)
        self.assertNotIn("--me 方案", raw_mem2)
        self.assertIn("--me beta", t_mem2["cmds"]["beta"])
        peer_keys = [k for k in t_mem2["members"] if k != "beta"]
        self.assertEqual(len(peer_keys), 1)
        self.assertEqual(t_mem2["cmds"][peer_keys[0]], "")
        self.assertIn(peer_keys[0], t_mem2["cmd_disabled"])

        # Default owner: full real executable cmds + advisor prompt
        t_own2 = b_owner.discussion(0, "d-001")["topic"]
        self.assertIn("--me alpha", t_own2["cmds"]["alpha"])
        self.assertIn("--me beta", t_own2["cmds"]["beta"])
        self.assertEqual(t_own2["cmd_disabled"], {})
        self.assertIn("d-001", t_own2["advisor_prompt"])
        self.assertIn("只读外部顾问", t_own2["advisor_prompt"])

    def test_backend_discuss_ops_v301(self):
        b = self._backend(human="owner")
        b._scan(0)
        r1 = b.discuss(0, "open", {"title": "First", "prompt": "P1", "mode": "council",
                                   "members": ["alpha", "beta"], "max_rounds": 1, "blind": True,
                                   "style": "plain", "nonce": "n1"})
        self.assertTrue(r1["ok"])
        self.assertEqual(r1["id"], "d-001")

        # 2000 char note ok, 2001 rejected
        rn_bad = b.discuss(0, "note", {"id": "d-001", "note": "字" * 2001, "nonce": "n2"})
        self.assertFalse(rn_bad["ok"])
        rn_ok = b.discuss(0, "note", {"id": "d-001", "note": "字" * 2000, "nonce": "n3"})
        self.assertTrue(rn_ok["ok"])

        # Reveal -> to_verdict -> extend -> verdict 2000 ok / 2001 rejected
        self.assertTrue(b.discuss(0, "reveal", {"id": "d-001"})["ok"])
        self.assertTrue(b.discuss(0, "to_verdict", {"id": "d-001"})["ok"])
        self.assertTrue(b.discuss(0, "extend", {"id": "d-001"})["ok"])
        b._scan(0)
        t_ext = b.discussion(0, "d-001")["topic"]
        self.assertEqual((t_ext["state"], t_ext["round"], t_ext["max"]), ("open", 1, 2))

        rv_bad = b.discuss(0, "verdict", {"id": "d-001", "summary": "定" * 2001})
        self.assertFalse(rv_bad["ok"])
        rv_ok = b.discuss(0, "verdict", {"id": "d-001", "summary": "定" * 2000, "minority": "留" * 2000, "showcase": True})
        self.assertTrue(rv_ok["ok"])

        # Open second topic referencing d-001
        r2 = b.discuss(0, "open", {"title": "Second", "prompt": "P2", "mode": "council",
                                   "members": ["alpha", "beta"], "max_rounds": 1, "blind": True,
                                   "style": "story", "refs": ["d-001"], "nonce": "n4"})
        self.assertTrue(r2["ok"])
        b._scan(0)
        t2 = b.discussion(0, "d-002")["topic"]
        self.assertEqual(t2["refs"], ["d-001"])
        self.assertEqual(t2["style"], "story")
        self.assertIn("前置决议参考：d-001", t2["cmds"]["alpha"])

    def test_frontend_assets_v301_contracts(self):
        dbg = (ROOT / "extras" / "tower_debug.js").read_text(encoding="utf-8")
        self.assertNotIn("right:668px", dbg)
        self.assertIn("bottom:18px!important;right:18px!important", dbg)

        html = (ROOT / "extras" / "tower_ui_v24.html").read_text(encoding="utf-8")
        for token in (
            # 3.2.0 换了界面，字样跟着换；每一项对应的功能都还在
            "function mdRender(", "function mdInline(", "请外脑看看", "决议宪章",
            "导出成 .md", "导出全系列", "点名补充", "追加一轮", "function reader(",
            "tally($('cTx'),()=>", "return 2000-(", "tally($('vs'),2000)", "tally($('vm'),2000)",
            "立即重连", "重连中…",
        ):
            self.assertIn(token, html)


if __name__ == "__main__":
    unittest.main()
