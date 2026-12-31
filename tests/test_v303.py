"""Tests for AgentMailroom v3.0.3 features.

Covers:
1. Desktop capsule hide/show state persistence & tray menu wiring (tower_shell.py).
2. Kernel v3.0.3: 2000-char discuss verdict limit & send --options structured choices.
3. Scanner & Tower backend: items/options/arts propagation, unlocked --via window reply,
   local-desktop 2-step --gate-owner approve/reject with audit note & idempotency,
   cross-project answer_batch with online/sleeping wake grouping, and LAN read-only 403 guard.
4. Frontend HTML/JS contract + Node execution of parseTaskQuestions, composeTaskAnswer,
   and buildNewProjPrompt.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "extras"))

import mailroom  # noqa: E402
import tower  # noqa: E402
import tower_shell  # noqa: E402
import tower_ui_v24  # noqa: E402


def _cli(*args: str):
    proc = subprocess.run(
        [sys.executable, "-B", str(ROOT / "scripts" / "mailroom.py"), *args],
        capture_output=True, text=True, encoding="utf-8",
    )
    if proc.returncode != 0:
        raise AssertionError(f"mailroom {args} failed rc={proc.returncode}\nSTDOUT:{proc.stdout}\nSTDERR:{proc.stderr}")
    return proc.stdout


class TestV303ShellCapsuleHide(unittest.TestCase):
    def test_shell_ui_state_roundtrip_and_fallback(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "tower-ui-state.json"
            # Missing file -> safe defaults
            st0 = tower_shell.load_shell_ui_state(p)
            self.assertEqual(st0, {"dock": "top", "xfrac": 0.5, "pill_hidden": False, "screen": "", "auto_hide": True, "look": "auto"})   # 3.2.0 多记了屏幕、「全屏时自动藏」和页面的深浅

            # Save hidden=True
            tower_shell.save_shell_ui_state(p, "top", 0.35, True)
            st1 = tower_shell.load_shell_ui_state(p)
            self.assertEqual(st1["dock"], "top")
            self.assertAlmostEqual(st1["xfrac"], 0.35, places=2)
            self.assertTrue(st1["pill_hidden"])

            # Save hidden=False
            tower_shell.save_shell_ui_state(p, "bottom", 0.80, False)
            st2 = tower_shell.load_shell_ui_state(p)
            self.assertFalse(st2["pill_hidden"])

            # Corrupt file -> safe fallback
            p.write_text("{not valid json", encoding="utf-8")
            st3 = tower_shell.load_shell_ui_state(p)
            self.assertEqual(st3["pill_hidden"], False)

    def test_tray_toggle_pill_signature_and_labels(self):
        src = (ROOT / "extras" / "tower_shell.py").read_text(encoding="utf-8")
        for token in ("is_pill_hidden", "藏起胶囊", "显示胶囊", '"toggle_pill"', "pill_hidden"):
            self.assertIn(token, src)


class TestV303KernelAndBackend(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.base = Path(self.td.name)
        self.box1 = self.base / "box1"
        self.box2 = self.base / "box2"
        self._init_box(self.box1, "ProjA")
        self._init_box(self.box2, "ProjB")

    def tearDown(self):
        self.td.cleanup()

    def _make_backend(self, projects):
        st_tmp = tempfile.TemporaryDirectory()
        self.addCleanup(st_tmp.cleanup)
        orig = tower_ui_v24.base.state_dir
        tower_ui_v24.base.state_dir = lambda: Path(st_tmp.name)
        self.addCleanup(setattr, tower_ui_v24.base, "state_dir", orig)
        return tower_ui_v24.Backend24(projects, human="owner", read_only=False)

    def _init_box(self, root: Path, title: str):
        _cli("--root", str(root), "init", "hub", "owner", "alpha", "beta", "--mode", "duo", "--goal", f"Ship {title}")

    def test_kernel_version_and_send_options(self):
        self.assertIn("3.2.0", mailroom.VERSION)
        self.assertEqual(mailroom.DISCUSS_VERDICT_MAX, 2000)

        att = self.box1.parent / "spec.md"
        att.write_text("# Spec\nDetails here.\n", encoding="utf-8")
        _cli(
            "--root", str(self.box1), "send",
            "--me", "alpha", "--to", "owner",
            "--subject", "Two decisions",
            "--text", "Please choose options.",
            "--need-human", "是否保留旧接口",
            "--need-human", "超时后如何处理",
            "--options", "保留兼容|直接下线",
            "--options", "自动销毁|整笔留下等我答",
            "--attach", "spec.md",
        )
        # Verify letter JSON persisted human_options
        meta_path = self.box1 / "participants" / "alpha" / "sent" / "alpha-001" / "info.json"
        self.assertTrue(meta_path.exists())
        data = json.loads(meta_path.read_text(encoding="utf-8"))
        self.assertEqual(data["human_options"], [["保留兼容", "直接下线"], ["自动销毁", "整笔留下等我答"]])

        # Verify tower.scan_mailbox and Backend24 propagate items, options, arts
        b = self._make_backend([{"label": "ProjA", "root": str(self.box1), "hub": "hub", "desktop": ""}])
        snap = b._scan(0)
        self.assertEqual(len(snap["human_tasks"]), 1)
        ht = snap["human_tasks"][0]
        self.assertEqual(ht["items"], ["是否保留旧接口", "超时后如何处理"])
        self.assertEqual(ht["options"], [["保留兼容", "直接下线"], ["自动销毁", "整笔留下等我答"]])
        self.assertEqual(ht["arts"], ["spec.md"])

        vm_t = b.vm(full=True)["projects"][0]["tasks"][0]
        self.assertEqual(vm_t["items"], ["是否保留旧接口", "超时后如何处理"])
        self.assertEqual(vm_t["options"], [["保留兼容", "直接下线"], ["自动销毁", "整笔留下等我答"]])
        self.assertEqual(vm_t["arts"], ["spec.md"])

    def test_unlocked_window_and_local_gate_and_batch(self):
        # 1) Create a --via window non-gate task in box1 (alpha online/working)
        _cli("--root", str(self.box1), "focus", "--me", "alpha", "--on", "main", "--note", "Working on feature")
        _cli(
            "--root", str(self.box1), "send",
            "--me", "alpha", "--to", "owner",
            "--subject", "Window suggestion",
            "--text", "Need quick choice",
            "--need-human", "选 A 还是 B",
            "--via", "window",
        )
        # 2) Create a --gate-owner task in box1 (beta sends then pauses/sleeps)
        _cli(
            "--root", str(self.box1), "send",
            "--me", "beta", "--to", "owner",
            "--subject", "Deploy approval",
            "--text", "Ready to deploy",
            "--need-human", "是否允许执行生产部署",
            "--gate-owner", "生产环境部署",
            "--pause",
        )
        # 3) Create a normal task in box2 (beta sends then pauses/sleeps)
        _cli(
            "--root", str(self.box2), "send",
            "--me", "beta", "--to", "owner",
            "--subject", "Box2 question",
            "--text", "Need your call on box2",
            "--need-human", "一、清理缓存，认不认；二、保留日志几天",
            "--priority", "normal",
            "--pause",
        )

        b = self._make_backend([
            {"label": "ProjA", "root": str(self.box1), "hub": "hub", "desktop": ""},
            {"label": "ProjB", "root": str(self.box2), "hub": "hub", "desktop": ""},
        ])
        b._scan(0)
        b._scan(1)
        st = b.vm(full=True)
        t_win = next(t for t in st["projects"][0]["tasks"] if t["from"] == "alpha")
        t_gate = next(t for t in st["projects"][0]["tasks"] if t["from"] == "beta")
        t_b2 = st["projects"][1]["tasks"][0]

        # Backward compatibility: default allow_window=False & gate_confirm=False STILL reject
        self.assertFalse(b.answer(0, t_win["kind"], t_win["key"], t_win["from"], "选 A", "n-compat-win")["ok"])
        self.assertFalse(b.answer(0, t_gate["kind"], t_gate["key"], t_gate["from"], "批准", "n-compat-gate")["ok"])
        # Gate confirm with invalid action rejected
        self.assertFalse(b.answer(0, t_gate["kind"], t_gate["key"], t_gate["from"], "批准", "n-bad-act", gate_confirm=True, gate_action="maybe")["ok"])

        # Gate confirm approve succeeds with explicit audit note & sleeping wake status
        rg = b.answer(0, t_gate["kind"], t_gate["key"], t_gate["from"], "允许在测试环境先部署", "n-gate-ok", gate_confirm=True, gate_action="approve")
        self.assertTrue(rg["ok"], rg)
        self.assertIn("wake", rg)
        self.assertTrue(rg["wake"]["need_wake"])
        self.assertIn("查一下信箱（ProjA）", rg["wake"]["wake_cmd"])
        self.assertIn("beta", rg["wake"]["wake_cmd"])
        # Retry with same nonce is idempotent
        rg2 = b.answer(0, t_gate["kind"], t_gate["key"], t_gate["from"], "允许在测试环境先部署", "n-gate-ok", gate_confirm=True, gate_action="approve")
        self.assertTrue(rg2["ok"], rg2)

        # Verify audit note recorded in sent letter
        owner_sent = sorted((self.box1 / "participants" / "owner" / "sent").iterdir())
        self.assertEqual(len(owner_sent), 1)
        body_path = owner_sent[0] / "letter.md"
        self.assertIn(tower_ui_v24.GATE_APPROVED_NOTE, body_path.read_text(encoding="utf-8"))

        # Batch submit across box1 (window unlocked, alpha online) and box2 (normal, beta sleeping)
        rb = b.answer_batch([
            {"p": 0, "kind": t_win["kind"], "key": t_win["key"], "from": t_win["from"], "text": "选 A", "nonce": "nb-1", "allow_window": True},
            {"p": 1, "kind": t_b2["kind"], "key": t_b2["key"], "from": t_b2["from"], "text": "1. 认\n2. 保留 7 天", "nonce": "nb-2", "allow_window": True},
        ])
        self.assertTrue(rb["ok"], rb)
        self.assertEqual(rb["ok_count"], 2)
        self.assertEqual(rb["fail_count"], 0)
        groups = {(g["p"], g["who"]): g for g in rb["wake_groups"]}
        self.assertFalse(groups[(0, "alpha")]["need_wake"])
        self.assertTrue(groups[(1, "beta")]["need_wake"])
        self.assertIn("查一下信箱（ProjB）", groups[(1, "beta")]["wake_cmd"])
        self.assertIn("beta", groups[(1, "beta")]["wake_cmd"])

        # All tasks resolved!
        b._scan(0)
        b._scan(1)
        st2 = b.vm(full=True)
        self.assertEqual(len(st2["projects"][0]["tasks"]), 0)
        self.assertEqual(len(st2["projects"][1]["tasks"]), 0)

    def test_lan_readonly_server_hard_rejects_gate_and_batch_posts(self):
        b = self._make_backend([{"label": "ProjA", "root": str(self.box1), "hub": "hub", "desktop": ""}])
        b._scan(0)
        info = b.lan_companion("start")
        try:
            self.assertTrue(info["ok"], info)
            self.assertTrue(info["on"], info)
            base_url = info["url"].rstrip("/")
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            for ep in ("answer", "answer_batch"):
                req = urllib.request.Request(
                    f"{base_url}/{ep}",
                    data=json.dumps({"p": 0, "gate_confirm": True, "gate_action": "approve"}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    opener.open(req, timeout=3)
                self.assertEqual(ctx.exception.code, 403)
        finally:
            b.lan_companion("stop")


class TestV303FrontendAndJsLogic(unittest.TestCase):
    def test_html_markers_and_node_unit_checks(self):
        html = (ROOT / "extras" / "tower_ui_v24.html").read_text(encoding="utf-8")
        for token in (
            # 3.2.0 换了界面，字样跟着换；每一项对应的功能都还在
            "tally($('vs'),2000)",
            'data-do="hallBrain"',
            "开局提示词",
            "让 AI 替你建",
            'data-do="sendAll">全部发出',
            "function sendAll(",
            "gate_confirm:true",
            "function parseTaskQuestions(",
            "function composeTaskAnswer(",
            "function buildNewProjPrompt(",
        ):
            self.assertIn(token, html)

        node = shutil.which("node") or (r"C:\Program Files\nodejs\node.exe" if Path(r"C:\Program Files\nodejs\node.exe").exists() else None)
        if not node:
            self.skipTest("node not available")

        m = re.search(r"<script>(.*)</script>", html, re.S)
        self.assertIsNotNone(m)
        js = m.group(1)

        # Extract pure helper functions via balanced-brace slice and run unit tests in Node
        def grab(fn_name: str) -> str:
            idx = js.index(f"function {fn_name}(")
            depth = 0
            started = False
            for pos in range(idx, len(js)):
                ch = js[pos]
                if ch == "{":
                    depth += 1
                    started = True
                elif ch == "}":
                    depth -= 1
                    if started and depth == 0:
                        return js[idx:pos + 1]
            raise AssertionError(f"Could not extract {fn_name}")

        bundle = "\n".join([
            grab("extractAutoOpts"),
            grab("parseTaskQuestions"),
            grab("composeTaskAnswer"),
            grab("buildNewProjPrompt"),
            r"""
const assert = require('assert');

// 1. Two-choice natural language ("A，还是 B")
const q1 = parseTaskQuestions({need: '问了一句而你两分钟内没答：到点销毁，还是整笔留下等你答'});
assert.strictEqual(q1.length, 1);
assert.deepStrictEqual(q1[0].opts, ['到点销毁', '整笔留下等你答']);

// 2. Chinese numbered multi-question ("一、...；二、...")
const q2 = parseTaskQuestions({need: '一、拆不开的混合件跟原件一起清掉，认不认；二、证明不了的扣留几天后丢弃'});
assert.strictEqual(q2.length, 2);
assert.deepStrictEqual(q2[0].opts, ['认，按这个办', '不认，需要调整']);
assert.strictEqual(q2[1].q, '证明不了的扣留几天后丢弃');

// 3. Structured items + options from kernel --options
const q3 = parseTaskQuestions({
  need: 'unused',
  items: ['接口策略', '保留时长'],
  options: [['保留兼容', '直接移除'], ['3天', '7天']]
});
assert.strictEqual(q3.length, 2);
assert.deepStrictEqual(q3[0].opts, ['保留兼容', '直接移除']);
assert.deepStrictEqual(q3[1].opts, ['3天', '7天']);

// 4. composeTaskAnswer single / multi / gate
const c1 = composeTaskAnswer(q1[0] && {need: '问了一句而你两分钟内没答：到点销毁，还是整笔留下等你答'}, {ans: {0: '到点销毁'}, note: '简洁优先'});
assert.strictEqual(c1.ready, true);
assert.strictEqual(c1.text, '到点销毁\n补充：简洁优先');

const c2 = composeTaskAnswer({need: '一、A，认不认；二、B'}, {ans: {0: '认', 1: '3天'}, note: ''});
assert.strictEqual(c2.ready, true);
assert.strictEqual(c2.text, '1. 认\n2. 3天');

const cg0 = composeTaskAnswer({need: '高危部署', gate: '生产部署'}, {ans: {}, note: '同意', gateOk: false});
assert.strictEqual(cg0.ready, false);
const cg1 = composeTaskAnswer({need: '高危部署', gate: '生产部署'}, {ans: {}, note: '同意', gateOk: true});
assert.strictEqual(cg1.ready, true);

// 5. buildNewProjPrompt across all 4 modes
for (const mode of ['solo', 'duo', 'team', 'dual']) {
  const pr = buildNewProjPrompt({mode, name: 'DemoProj', goal: 'Build fast', root: '', me: 'lead'});
  assert(pr.includes('agent-mailroom'), mode);
  assert(pr.includes('DemoProj'), mode);
  assert(pr.includes('--need-human'), mode);
  assert(pr.includes('--options'), mode);
  assert(pr.includes('你的代号：lead'), mode);
}
console.log('NODE_V303_TESTS_OK');
""",
        ])
        r = subprocess.run([node, "-e", bundle], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(r.returncode, 0, r.stderr + "\n" + r.stdout)
        self.assertIn("NODE_V303_TESTS_OK", r.stdout)


if __name__ == "__main__":
    unittest.main()
