import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from datetime import datetime, timezone, timedelta
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
PROTO = BASE / "scripts" / "mailroom.py"
V21 = BASE / "tests" / "compat" / "mailroom_v21.py"
WATCHDOG = BASE / "extras" / "claude_code_watchdog.py"
AGY_WATCH = BASE / "extras" / "agy_watch_once.py"
TOWER = BASE / "extras" / "tower.py"


def load_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


class TestV23(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.proj = self.base / "project"
        self.proj.mkdir()
        self.box = self.proj / "信箱"
        self.body = self.base / "msg.md"
        self.body.write_text("简短结论：已完成本步验证。", encoding="utf-8")

    def cli(self, *args, script=PROTO, fail=False, plain=False, with_root=True):
        cmd = [sys.executable, "-B", str(script)]
        if with_root:
            cmd += ["--root", str(self.box)]
        cmd += [str(x) for x in args]
        p = subprocess.run(cmd, capture_output=True, encoding="utf-8",
                           env=dict(os.environ, PYTHONIOENCODING="utf-8"))
        self.assertEqual(p.returncode == 0, not fail, (args, p.stdout, p.stderr))
        return p.stderr if fail else (p.stdout if plain else json.loads(p.stdout))

    def test_init_mailbox_id_and_start_custom_id(self):
        res = self.cli("init", "o", "c", "owner")
        self.assertIn("mailbox_id", res)
        self.assertFalse((self.box / "launch").exists())
        self.assertTrue((self.box / "identity" / "info.json").is_file())
        self.cli("send", "--me", "o", "--id", "o-007", "--to", "c", "--subject", "首信", "--body", self.body)
        rd = self.cli("read", "--me", "c", "--id", "o-007", "--expect-box", res["mailbox_id"], "--ack")
        self.assertTrue(rd["acknowledged"])
        self.cli("read", "--me", "c", "--id", "o-007", "--expect-box", "wrong-box-id", fail=True)

        # Fresh box with start --id o-007
        self.box = self.proj / "信箱2"
        st = self.cli("start", "--by", "o", "--id", "o-007", "--to", "c", "f", "--subject", "迁移首信", "--body", self.body)
        self.assertEqual(st["posted"], "o-007")
        self.assertIn("o-007", st["invitations"]["c"])
        self.assertIn(st["mailbox_id"], st["invitations"]["f"])

    def test_invite_command(self):
        res = self.cli("init", "o", "c", "f")
        self.cli("send", "--me", "o", "--id", "o-010", "--to", "c", "f", "--subject", "接续任务", "--body", self.body)
        inv = self.cli("invite", "--me", "o", "--id", "o-010", "--to", "f")
        self.assertEqual(list(inv["invitations"].keys()), ["f"])
        self.assertIn(res["mailbox_id"], inv["invitations"]["f"])
        self.assertIn("o-010", inv["invitations"]["f"])

    def test_pin_and_mid_join_read_and_sync_reminder(self):
        self.cli("start", "--by", "o", "--to", "c", "--subject", "总规矩与基线快照", "--body", self.body)
        pin_res = self.cli("pin", "--me", "o", "--id", "o-001")
        self.assertEqual(pin_res["pinned"]["id"], "o-001")
        # Mid-project joiner not in original 'to'
        self.cli("join", "latecomer")
        s1 = self.cli("sync", "--me", "latecomer")
        self.assertTrue(any("置顶规矩/快照" in t and "o-001" in t for t in s1["todo"]))
        rd = self.cli("read", "--me", "latecomer", "--id", "o-001", "--ack")
        self.assertTrue(rd["acknowledged"])
        s2 = self.cli("sync", "--me", "latecomer")
        self.assertFalse(any("置顶规矩/快照" in t for t in s2["todo"]))

    def test_need_human_gate_owner_and_resolve(self):
        self.cli("start", "--by", "o", "--to", "c", "owner", "--subject", "开局", "--body", self.body)
        cursor = self.base / "d.cursor"
        self.cli("digest", "--human", "owner", "--cursor", cursor, plain=True)
        self.cli("send", "--me", "o", "--to", "c", "--subject", "8d3762f0 核过待启动",
                 "--body", self.body, "--gate-owner", "主机启动修复版",
                 "--need-human", "去 Codex 窗口当面授权启动修复版")
        txt = self.cli("read", "--me", "c", "--id", "o-002", "--text", plain=True)
        self.assertIn("非授权口令", txt)
        self.assertIn("需用户介入", txt)
        syn = self.cli("sync", "--me", "c", "--human", "owner")
        self.assertEqual(len(syn["for_human"]), 1)
        self.assertIn("Codex 窗口", syn["for_human"][0]["need"])
        self.assertTrue(any("非授权口令" in t for t in syn["todo"]))
        d1 = self.cli("digest", "--human", "owner", "--cursor", cursor, plain=True)
        self.assertIn("拍板变动", d1)
        self.assertIn("Codex 窗口", d1)
        # Resolve via resolve-human
        self.cli("resolve-human", "--me", "o", "--id", "o-002", "--note", "样本用户已当面确认")
        d2 = self.cli("digest", "--human", "owner", "--cursor", cursor, plain=True)
        self.assertIn("已结", d2)
        self.assertEqual(self.cli("sync", "--me", "c", "--human", "owner")["for_human"], [])

    def test_supersede_marks_old_and_clears_need_human(self):
        self.cli("start", "--by", "o", "--to", "c", "f", "owner", "--subject", "开局", "--body", self.body)
        self.cli("send", "--me", "c", "--to", "f", "o", "--subject", "旧包 eca0dc81", "--body", self.body,
                 "--need-human", "请点头复跑旧包")
        self.cli("send", "--me", "c", "--to", "f", "o", "--subject", "新包 050f2452", "--body", self.body,
                 "--supersede", "c-001")
        chk = self.cli("check", "--me", "f")
        by_id = {m["id"]: m for m in chk}
        self.assertEqual(by_id["c-001"]["superseded_by"], "c-002")
        syn = self.cli("sync", "--me", "f", "--human", "owner")
        self.assertTrue(any("可跳过（已被 c-002 取代）" in t for t in syn["todo"]))
        self.assertEqual(syn["for_human"], [])
        txt = self.cli("read", "--me", "f", "--id", "c-001", "--text", plain=True)
        self.assertIn("已被 c-002 取代", txt)

    def test_add_cc_immutable_and_visible(self):
        self.cli("start", "--by", "o", "--to", "f", "c", "--subject", "开局", "--body", self.body)
        self.cli("send", "--me", "o", "--to", "f", "--subject", "开机也一直等", "--body", self.body)
        orig_info = (self.box / "participants/o/sent/o-002/info.json").read_bytes()
        cc = self.cli("add-cc", "--me", "o", "--id", "o-002", "--to", "c")
        self.assertEqual(cc["added_cc"], ["c"])
        self.assertEqual((self.box / "participants/o/sent/o-002/info.json").read_bytes(), orig_info)
        chk_c = self.cli("check", "--me", "c")
        self.assertTrue(any(m["id"] == "o-002" for m in chk_c))
        rd = self.cli("read", "--me", "c", "--id", "o-002", "--ack")
        self.assertTrue(rd["acknowledged"])
        st = self.cli("status", "--me", "o", "--id", "o-002")
        states = {r["recipient"]: r["state"] for r in st["recipients"]}
        self.assertEqual(states["c"], "read")

    def test_send_focus_stale_guard_long_hint_and_heartbeat_refresh(self):
        self.cli("start", "--by", "o", "--to", "c", "f", "--subject", "开局", "--body", self.body)
        # Seed an old heartbeat for o (2 hours ago)
        hb_path = self.box / "participants/o/heartbeat.json"
        old_ts = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat(timespec="seconds")
        hb_path.write_text(json.dumps({"last_check": old_ts}), encoding="utf-8")
        # f sends a fresh letter to o (o has not read it yet)
        self.cli("send", "--me", "f", "--to", "o", "--subject", "刚刚交卷 f-001", "--body", self.body)
        # o sends a >800 char letter to f with --focus without reading f-001 first
        long_body = self.base / "long.md"
        long_body.write_text("这是一段详细说明。" * 100, encoding="utf-8")
        res = self.cli("send", "--me", "o", "--to", "f", "--subject", "派新活", "--body", long_body,
                       "--focus", "推进卡25")
        self.assertIn("hints", res)
        self.assertTrue(any("f-001" in h and "错峰撞车" in h for h in res["hints"]))
        self.assertTrue(any("电报体" in h for h in res["hints"]))
        # focus.json updated & heartbeat refreshed -> no false stale_peers
        foc = load_json(self.box / "participants/o/focus.json")
        self.assertEqual(foc["note"], "推进卡25")
        self.assertNotEqual(load_json(hb_path)["last_check"], old_ts)
        syn_c = self.cli("sync", "--me", "c", "--stale-minutes", "30")
        self.assertEqual([p["member"] for p in syn_c["stale_peers"]], [])

    def test_legacy_reply_and_index_legacy(self):
        leg = self.base / "legacy_letters"
        leg.mkdir()
        (leg / "O-004_rules.md").write_text("# O-004 初始规矩\n正文", encoding="utf-8")
        (leg / "C-101_report.md").write_text("# C-101 复验报告\n正文", encoding="utf-8")
        out_md = self.base / "legacy_idx.md"
        out_json = self.base / "legacy_idx.json"
        idx = self.cli("index-legacy", "--dir", leg, "--out", out_md, "--json-out", out_json, with_root=False)
        self.assertEqual(idx["count"], 2)
        self.assertIn("legacy:O-004", out_md.read_text(encoding="utf-8"))
        self.cli("start", "--by", "o", "--to", "c", "--subject", "接续", "--body", self.body)
        res = self.cli("send", "--me", "c", "--to", "o", "--subject", "回应老信", "--body", self.body,
                       "--reply", "legacy:O-004")
        self.assertEqual(res["posted"], "c-001")

    def test_write_scopes_warning(self):
        self.cli("start", "--by", "o", "--to", "c", "--subject", "开局", "--body", self.body)
        self.cli("scope", "--me", "o", "--member", "c", "--prefix", "src")
        (self.proj / "src").mkdir()
        (self.proj / "docs").mkdir()
        (self.proj / "src" / "app.py").write_text("print(1)\n", encoding="utf-8")
        (self.proj / "docs" / "note.md").write_text("hi\n", encoding="utf-8")
        ok = self.cli("send", "--me", "c", "--to", "o", "--subject", "改代码", "--body", self.body, "--attach", "src/app.py")
        self.assertNotIn("warnings", ok)
        warn = self.cli("send", "--me", "c", "--to", "o", "--subject", "误交文档", "--body", self.body, "--attach", "docs/note.md")
        self.assertIn("warnings", warn)
        self.assertTrue(any("超出已登记写入范围" in w for w in warn["warnings"]))

    def test_digest_lists_remaining_ids_and_active_ratio(self):
        self.cli("start", "--by", "o", "--to", "c", "f", "owner", "--subject", "开局", "--body", self.body)
        cursor = self.base / "d2.cursor"
        self.cli("digest", "--human", "owner", "--cursor", cursor, plain=True)
        for i in range(5):
            self.cli("send", "--me", "c", "--to", "o", "--subject", f"常规进度 {i+1}", "--body", self.body)
        out = self.cli("digest", "--human", "owner", "--cursor", cursor, plain=True)
        self.assertIn("新增 5 封", out)
        self.assertIn("c-005", out)
        self.assertIn("其余新信：", out)
        self.assertIn("c-001", out)
        self.assertIn("活跃端：", out)
        self.assertEqual(self.cli("digest", "--human", "owner", "--cursor", cursor, plain=True).strip(), "NO_CHANGE")

    def test_doctor_redact_and_env(self):
        self.cli("start", "--by", "o", "--to", "c", "--subject", "开局", "--body", self.body)
        doc = self.cli("doctor", "--me", "o", "--redact", "--env")
        self.assertEqual(doc["root"], "<MAILBOX>")
        self.assertEqual(doc["python_path"], "<PYTHON>")
        self.assertTrue(doc["can_write"])
        self.assertIn("env", doc)
        self.assertGreaterEqual(doc["env"]["cpu_logical"], 1)
        self.assertIn("io_64kb_ms", doc["env"])
        self.assertIn("synthetic_inode", doc["env"])

    def test_scorecard_metrics(self):
        self.cli("start", "--by", "o", "--to", "c", "owner", "--subject", "开局", "--body", self.body)
        (self.proj / "out.txt").write_text("ok", encoding="utf-8")
        self.cli("read", "--me", "c", "--id", "o-001", "--ack")
        self.cli("send", "--me", "c", "--to", "o", "--subject", "交卷", "--body", self.body, "--reply", "o-001", "--attach", "out.txt")
        sc = self.cli("scorecard", "--human", "owner")
        self.assertEqual(sc["total_letters"], 2)
        self.assertEqual(sc["members"]["c"]["sent"], 1)
        self.assertEqual(sc["members"]["c"]["attached_files"], 1)
        self.assertEqual(sc["members"]["c"]["telegraph_le450_pct"], 100.0)
        self.assertIsNotNone(sc["members"]["c"]["read_latency_med_s"])

    def test_watchdog_also_watch(self):
        self.cli("start", "--by", "o", "--to", "c", "--subject", "开局", "--body", self.body)
        self.cli("read", "--me", "c", "--id", "o-001", "--ack")
        legacy = self.base / "old_box"
        legacy.mkdir()
        def drop_later():
            # Wait until poll lock exists (initial snapshot taken right after) before dropping legacy file
            time.sleep(1.2)
            (legacy / "legacy-099.md").write_text("old mail", encoding="utf-8")
        t = threading.Thread(target=drop_later)
        t.start()
        p = subprocess.run([sys.executable, "-B", str(WATCHDOG), "--mailroom", str(PROTO),
                            "--root", str(self.box), "--me", "c", "--also-watch", str(legacy),
                            "--poll", "--poll-seconds", "1", "--poll-minutes", "0.15"],
                           input="{}", capture_output=True, encoding="utf-8",
                           env=dict(os.environ, PYTHONIOENCODING="utf-8"))
        t.join()
        self.assertEqual(p.returncode, 2, (p.stdout, p.stderr))
        self.assertIn("旧信箱来信", p.stderr)

    def test_agy_watch_once_wakes_on_mail_and_times_out_cleanly(self):
        self.cli("start", "--by", "o", "--to", "c", "owner", "--subject", "开局", "--body", self.body)
        cursor = self.base / "agy.cursor"
        self.cli("digest", "--human", "owner", "--cursor", cursor, plain=True)
        # 1. Timeout when quiet
        p0 = subprocess.run([sys.executable, "-B", str(AGY_WATCH), "--mailroom", str(PROTO),
                             "--root", str(self.box), "--cursor", str(cursor),
                             "--interval-seconds", "0.2", "--max-minutes", "0.01"],
                            capture_output=True, encoding="utf-8")
        self.assertEqual(p0.returncode, 0)
        self.assertIn("[EVENT:TIMEOUT]", p0.stdout)
        # 2. Wake on new letter
        def send_later():
            time.sleep(0.3)
            self.cli("send", "--me", "c", "--to", "o", "--subject", "新进展到达", "--body", self.body)
        t = threading.Thread(target=send_later)
        t.start()
        p1 = subprocess.run([sys.executable, "-B", str(AGY_WATCH), "--mailroom", str(PROTO),
                             "--root", str(self.box), "--cursor", str(cursor),
                             "--interval-seconds", "0.2", "--max-minutes", "0.1"],
                            capture_output=True, encoding="utf-8")
        t.join()
        self.assertEqual(p1.returncode, 0)
        self.assertIn("[EVENT:MAILBOX_UPDATE]", p1.stdout)
        self.assertIn("c-001", p1.stdout)

    def test_tower_scan_v23_features(self):
        spec = importlib.util.spec_from_file_location("tower_v23", TOWER)
        tower = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(tower)
        self.cli("start", "--by", "o", "--to", "c", "f", "owner", "--subject", "开局", "--body", self.body)
        # f sets focus=idle then sends a letter -> tower must still count f as active!
        self.cli("focus", "--me", "f", "--on", "idle", "--note", "旧备注")
        self.cli("send", "--me", "f", "--to", "o", "--subject", "交卷并请用户点头", "--body", self.body,
                 "--need-human", "去 f 窗口点头")
        # o has a 2-hour stale focus.json -> tower must auto-fallback to o's latest sent subject
        old_ts = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat(timespec="seconds")
        (self.box / "participants/o/focus.json").write_text(
            json.dumps({"main": "两小时前旧任务", "on": "main", "note": "两小时前旧焦点", "updated": old_ts}),
            encoding="utf-8",
        )
        snap = tower.scan_mailbox("work1", "测试项目", str(self.box), human="owner")
        self.assertEqual(snap["level"], "red")
        self.assertEqual(len(snap["human_queue"]), 1)
        self.assertIn("去 f 窗口点头", snap["human_queue"][0]["need"])
        self.assertIn("f", snap["active_members"])
        o_row = next(r for r in snap["member_rows"] if r["who"] == "o")
        self.assertTrue(o_row["focus_stale"])
        self.assertIn("o-001", o_row["focus_text"])
        self.assertEqual(len(snap["timeline"]), 2)

    def test_v21_v23_bidirectional_compat(self):
        self.cli("start", "--by", "o", "--to", "c", "owner", "--subject", "v23开局", "--body", self.body)
        self.cli("send", "--me", "o", "--to", "c", "--subject", "带新标签", "--body", self.body,
                 "--gate-owner", "启动", "--need-human", "去 c 窗口授权")
        # v2.1 reads and acks v2.3 letter seamlessly
        rd21 = self.cli("read", "--me", "c", "--id", "o-002", "--ack", script=V21)
        self.assertTrue(rd21["acknowledged"])
        self.cli("send", "--me", "c", "--to", "o", "--subject", "v21回信", "--body", self.body, "--reply", "o-002", script=V21)
        # v2.3 reads v2.1 reply seamlessly
        rd23 = self.cli("read", "--me", "o", "--id", "c-001", "--ack")
        self.assertTrue(rd23["acknowledged"])

    def test_close_of_by_wait_target_and_concurrent_scopes(self):
        from concurrent.futures import ThreadPoolExecutor
        self.cli("start", "--by", "o", "--to", "c", "f", "owner", "--subject", "开局", "--body", self.body)
        self.cli("wait", "--me", "c", "--on", "owner", "--key", "launch-ok", "--need", "请用户确认启动")
        # Unauthorized third party f cannot close c's wait on owner
        self.cli("close", "--me", "f", "--of", "c", "--key", "launch-ok", fail=True)
        # Target owner CAN close c's wait via --of c
        res = self.cli("close", "--me", "owner", "--of", "c", "--key", "launch-ok")
        self.assertEqual(res, {"closed": "launch-ok", "of": "c"})
        self.assertEqual(self.cli("sync", "--me", "c", "--human", "owner")["for_human"], [])

        # Legacy single-file scope + 8-way concurrent per-member scope writes + clear
        peers = [f"p{i}" for i in range(8)]
        self.cli("join", *peers)
        (self.box / "scopes").mkdir(exist_ok=True)
        (self.box / "scopes" / "info.json").write_text(json.dumps({"c": ["legacy_dir"]}), encoding="utf-8")
        def set_scope(who):
            self.cli("scope", "--me", "o", "--member", who, "--prefix", f"dir-{who}")
        with ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(set_scope, peers))
        listed = self.cli("scope", "--me", "o")["scopes"]
        for who in peers:
            self.assertEqual(listed.get(who), [f"dir-{who}"])
        self.assertEqual(listed.get("c"), ["legacy_dir"])
        # Clear legacy member c cleanly
        cleared = self.cli("scope", "--me", "o", "--member", "c")["scopes"]
        self.assertNotIn("c", cleared)

    def test_quota_command(self):
        self.cli("start", "--by", "o", "--to", "c", "owner", "--subject", "开局", "--body", self.body)
        # Owner records quota for c
        r1 = self.cli("quota", "--me", "owner", "--of", "c", "--label", "周余 86%", "--pct", "86", "--window", "周", "--resets", "周日")
        self.assertEqual(r1["quota"]["pct"], 86)
        self.assertEqual(r1["quota"]["by"], "owner")
        # Member records own quota
        self.cli("quota", "--me", "o", "--label", "5h余 72%", "--pct", "72", "--note", "周余 80%")
        listed = self.cli("quota", "--me", "owner")["quotas"]
        self.assertEqual(set(listed.keys()), {"c", "o"})
        # Invalid pct rejected
        self.cli("quota", "--me", "o", "--pct", "150", fail=True)
        # Clear works
        self.cli("quota", "--me", "owner", "--of", "c", "--clear")
        self.assertNotIn("c", self.cli("quota", "--me", "owner")["quotas"])


if __name__ == "__main__":
    unittest.main()
