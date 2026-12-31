"""v3.0.2 Batch A + Batch B feature & regression tests (synthetic mailboxes only)."""
import json
import os
import subprocess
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

import tower_shell as shell
import tower_ui_v24 as ui


class TestV302Features(Meeting):
    def _backend(self, human="owner", read_only=False):
        self._state_tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._state_tmp.cleanup)
        orig = ui.base.state_dir
        ui.base.state_dir = lambda: Path(self._state_tmp.name)
        self.addCleanup(setattr, ui.base, "state_dir", orig)
        return ui.Backend24(
            [dict(label="Synthetic", root=str(self.box), hub="alpha", desktop="")],
            human=human,
            read_only=read_only,
        )

    def test_version_is_302(self):
        self.assertEqual(kernel.VERSION, "agent-mailroom 3.2.0 (mailbox format 1)")

    def test_discuss_chime_and_hall_prefs_templates(self):
        b = self._backend()
        # Default discuss_chime is True, templates empty
        v0 = b.vm(full=True)
        self.assertTrue(v0["discuss_chime"])
        self.assertEqual(v0["discuss_tpls"], [])

        # Save, overwrite, and delete open-topic template
        r1 = b.hall_prefs("tpl_save", {"name": "双核盲审", "mode": "council", "style": "story",
                                       "max_rounds": 2, "members": ["alpha", "beta"], "blind": True})
        self.assertTrue(r1["ok"])
        self.assertEqual(len(r1["discuss_tpls"]), 1)
        tid = r1["discuss_tpls"][0]["id"]
        self.assertEqual(b.vm(full=True)["discuss_tpls"][0]["style"], "story")

        r2 = b.hall_prefs("chime", {"on": False})
        self.assertTrue(r2["ok"] and not r2["discuss_chime"])
        self.assertFalse(b.vm(full=True)["discuss_chime"])

        r3 = b.hall_prefs("tpl_del", {"id": tid})
        self.assertTrue(r3["ok"] and r3["discuss_tpls"] == [])

        # Read-only backend refuses hall_prefs writes
        ro = self._backend(read_only=True)
        self.assertFalse(ro.hall_prefs("chime", {"on": True})["ok"])

        # Chime fires once when a topic becomes ready (all submitted / verdict), muted when discuss_chime=False
        rings = []
        clk = {"t": 100.0}
        ch = shell.Chime(lambda tone, lvl: rings.append((tone, lvl)), clock=lambda: clk["t"])
        self.cli(*self.create)
        self.post("alpha", "A0")
        b._scan(0)
        # Baseline scan (1/2 submitted, pending=['beta']) -> no ring
        self.assertFalse(ch.feed(b.vm(full=True)))
        # Turn discuss_chime back on
        b.hall_prefs("chime", {"on": True})
        # Beta submits -> 2/2 ready!
        self.post("beta", "B0")
        b._scan(0)
        vm_ready = b.vm(full=True)
        self.assertEqual(vm_ready["projects"][0]["discuss_ready"], ["d-001"])
        self.assertIn("交齐", vm_ready["projects"][0]["fig"])
        self.assertTrue(ch.feed(vm_ready))
        self.assertEqual(len(rings), 1)
        # Same ready state does not double-chime
        clk["t"] += 120
        self.assertFalse(ch.feed(vm_ready))

        # With discuss_chime=False, advancing to verdict does not chime
        b.hall_prefs("chime", {"on": False})
        self.advance("--to-verdict")
        b._scan(0)
        clk["t"] += 120
        self.assertFalse(ch.feed(b.vm(full=True)))

    def test_preview_artifact_safe_text_and_binary_guard(self):
        md_file = self.work / "notes.md"
        md_file.write_text("# Spec\n\n- item 1\n", encoding="utf-8")
        bin_file = self.work / "pic.png"
        bin_file.write_bytes(b"\x89PNG\r\n\x1a\n")
        self.cli("send", "--me", "alpha", "--to", "owner", "--subject", "Files",
                 "--text", "Attached", "--attach", "notes.md", "--attach", "pic.png")
        b = self._backend()
        b._scan(0)
        p_md = b.preview_artifact(0, "alpha-001", "notes.md")
        self.assertTrue(p_md["ok"] and p_md["is_md"])
        self.assertIn("# Spec", p_md["text"])
        p_bin = b.preview_artifact(0, "alpha-001", "pic.png")
        self.assertFalse(p_bin["ok"])
        self.assertTrue(p_bin.get("binary"))
        # Path traversal rejected
        p_bad = b.preview_artifact(0, "alpha-001", "../secret.md")
        self.assertFalse(p_bad["ok"])

    def test_handoff_packet_zero_token_readonly(self):
        self.cli("project", "--me", "owner", "--mode", "team", "--goal", "Build v302", "--leads", "alpha")
        self.cli("roadmap", "--me", "owner", "--summary", "Phase 1")
        self.cli("roadmap", "--me", "owner", "--track", "t1", "--key", "m1", "--title", "Core", "--status", "active", "--owner", "alpha")
        self.cli("send", "--me", "alpha", "--to", "owner", "--subject", "Rules", "--text", "Pin rule text")
        self.cli("pin", "--me", "owner", "--id", "alpha-001")
        self.cli("showcase", "add", "--me", "owner", "--title", "Report", "--kind", "doc", "--note", "Done")
        self.cli(*self.create)
        self.cli(*self.vote)

        b = self._backend()
        b._scan(0)
        before = self.tree()
        res = b.handoff_packet(0)
        self.assertTrue(res["ok"] and res["is_md"])
        txt = res["text"]
        for needle in ("Build v302", "alpha-001", "Pin rule text", "Core", "Report", "d-001", "Accepted", "mailroom inbox"):
            self.assertIn(needle, txt)
        self.assertEqual(self.tree(), before)

    def test_watchdog_include_existing_superseded_and_watch_expired(self):
        wd = ROOT / "extras" / "claude_code_watchdog.py"
        env = dict(os.environ, PYTHONIOENCODING="utf-8", TEMP=str(self.work), TMP=str(self.work))
        # Send first letter, then supersede it with second letter
        self.cli("send", "--me", "alpha", "--to", "beta", "--subject", "OldMail", "--text", "Old")
        self.cli("send", "--me", "alpha", "--to", "beta", "--subject", "NewMail", "--text", "New", "--supersede", "alpha-001")

        # --include-existing wakes on NewMail and skips superseded OldMail
        p = subprocess.run(
            [sys.executable, "-B", str(wd), "--root", str(self.box), "--me", "beta",
             "--poll", "--poll-seconds", "1", "--poll-minutes", "0.05", "--include-existing"],
            stdin=subprocess.DEVNULL, capture_output=True, env=env, text=True, encoding="utf-8", timeout=20,
        )
        self.assertEqual(p.returncode, 2)
        self.assertIn("NewMail", p.stderr)
        self.assertNotIn("OldMail", p.stderr)

        # Read both so inbox is empty, then let poll time out -> writes watch_expired.json (no heartbeat.json!)
        self.cli("read", "--me", "beta", "--id", "alpha-001", "--ack")
        self.cli("read", "--me", "beta", "--id", "alpha-002", "--ack")
        hb_path = self.box / "participants" / "beta" / "heartbeat.json"
        if hb_path.exists():
            hb_path.unlink()
        p2 = subprocess.run(
            [sys.executable, "-B", str(wd), "--root", str(self.box), "--me", "beta",
             "--poll", "--poll-seconds", "1", "--poll-minutes", "0.02", "--include-existing"],
            stdin=subprocess.DEVNULL, capture_output=True, env=env, text=True, encoding="utf-8", timeout=20,
        )
        self.assertEqual(p2.returncode, 0)
        we_path = self.box / "participants" / "beta" / "watch_expired.json"
        self.assertTrue(we_path.is_file())
        self.assertFalse(hb_path.exists())

        # Scanner and Tower UI backend surface watch_expired
        s = tower.scan_mailbox("1", "", str(self.box), human="owner")
        beta_row = next(r for r in s["member_rows"] if r["who"] == "beta")
        self.assertTrue(bool(beta_row.get("watch_expired")))
        b = self._backend()
        b._scan(0)
        beta_card = next(m for m in b.vm(full=True)["projects"][0]["members"] if m["who"] == "beta")
        self.assertTrue(bool(beta_card.get("watch_expired")))

    def test_shell_and_html_v302_contracts(self):
        sh_src = (ROOT / "extras" / "tower_shell.py").read_text(encoding="utf-8")
        for tok in ("重启塔台", "def restart_all()", '"restart": restart_all', "CloseHandle(already_running.handle)"):
            self.assertIn(tok, sh_src)
        html = (ROOT / "extras" / "tower_ui_v24.html").read_text(encoding="utf-8")
        for tok in (
            # 3.2.0 换了界面，字样跟着换；每一项对应的功能都还在
            "收进决议草稿", "parseAdvisorVerdict", "vdKeep", "续开下一场",
            "把现在这套存成模板", "Ctrl+K", "看原文", "并排看", "function mdToc(",
            "暖纸", "<i>原来</i>", "buildWebAdvisorPacket(t.raw", "转成路线上的一步", "全员执行通知",
            "api('handoff?p='", "等信已到期",
        ):
            self.assertIn(tok, html)


if __name__ == "__main__":
    unittest.main()
