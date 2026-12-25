"""Batch 1 public, synthetic mailbox tests. No UI or user state required."""
import contextlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

PACKAGE = Path(__file__).resolve().parents[1]
SCRIPT = PACKAGE / "scripts" / "mailroom.py"
with patch.object(sys, "path", [str(SCRIPT.parent), str(PACKAGE / "extras")] + sys.path):
    import mailroom as kernel
    import tower


def cases(table):
    """Give each input a named, isolated unittest (including separate mailbox cleanup)."""
    def decorate(fn):
        def test_for(args):
            def test(self):
                fn(self, *args)
            return test
        fn.cases = {label: test_for(args) for label, args in table.items()}
        return fn
    return decorate


def parameterized(cls):
    for name, fn in list(vars(cls).items()):
        if hasattr(fn, "cases"):
            delattr(cls, name)
            for label, test in fn.cases.items():
                setattr(cls, name + "_" + label, test)
    return cls


class Box(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.work = Path(work.name)
        self.box = self.work / "box"
        self.meta = self.box / "project.json"
        self.store = self.box / "showcase" / "items.json"
        self.sent = self.box / "participants/worker/sent"
        self.send = ("send", "--me", "worker", "--to", "owner", "--subject", "Report", "--text", "Body")
        self.link = self.send + ("--showcase-title", "Report")
        self.add = ("showcase", "add", "--me", "owner", "--title", "First")
        self.update = ("showcase", "update", "--me", "worker", "--id", "sc-001")
        self.remove = ("showcase", "remove", "--me", "owner", "--id", "sc-001")
        self.road = ("roadmap", "--me", "owner", "--key", "stage", "--title", "Stage")

    def cli(self, *args):
        with patch.object(sys, "argv", [str(SCRIPT), "--root", str(self.box), *args]):
            return kernel.main(kernel.cli())

    def raw(self, args):
        p = subprocess.run([sys.executable, "-B", str(SCRIPT), "--root", str(self.box), *args],
                           capture_output=True, encoding="utf-8", timeout=30)
        self.assertEqual(p.returncode, 0, p.stderr)
        return p.stdout.strip()

    def scan(self):
        return tower.scan_mailbox("1", "Demo", str(self.box))

    def tree(self):
        return {p: (p.read_bytes(), p.stat().st_mtime_ns) if p.is_file() else None
                for p in self.box.rglob("*")}

    def rejected(self, *args):
        before = self.tree()
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises((ValueError, SystemExit)):
            self.cli(*args)
        self.assertEqual(self.tree(), before)

    def items(self):
        return self.cli("showcase", "list")["items"]

    def parallel(self, commands):
        with ThreadPoolExecutor(max_workers=8) as pool:
            return [json.loads(out) for out in pool.map(self.raw, commands)]


@parameterized
class TestProject(Box):
    @cases({"owner": (["owner"], "solo"), "single_member": (["worker"], "solo"),
            "pair": (["worker", "owner"], "solo"), "three": (["owner", "a", "b"], "duo"),
            "four": (["owner", "a", "b", "c"], "team"), "many": (["a", "b", "c", "d", "e"], "team")})
    def test_infer(self, members, expected):
        res = self.cli("init", *members)
        self.assertEqual(res["participants"], sorted(members))
        self.assertEqual(kernel.load(self.box / "format/info.json"), {"format": "agent-mailroom", "version": 1})
        before = self.tree()
        meta = dict(leads=[], roles={}, mode=expected, goal="", archived=False)
        self.assertEqual(self.cli("project"), meta)
        self.assertEqual(self.scan()["project_meta"], meta)
        self.assertEqual(self.tree(), before)

    @cases({mode: (mode,) for mode in ("solo", "duo", "team")})
    def test_explicit_mode_survives_join(self, mode):
        self.cli("init", "owner", "--mode", mode, "--goal", "目标")
        self.cli("join", "a", "b", "c")
        self.assertEqual(self.scan()["project_meta"], dict(leads=[], roles={}, mode=mode, goal="目标", archived=False))
        self.assertEqual(self.cli("project")["mode"], mode)
        datetime.fromisoformat(kernel.load(self.meta)["meta_updated"])

    def test_inferred_mode_follows_join(self):
        self.cli("init", "owner", "--goal", "Goal")
        self.cli("project", "--archive")
        self.cli("join", "a", "b")
        self.assertEqual(self.cli("project")["mode"], "duo")
        self.cli("join", "c")
        self.assertEqual(self.scan()["project_meta"], dict(leads=[], roles={}, mode="team", goal="Goal", archived=True))

    @cases({"bad_mode": ("owner", "--mode", "private"), "empty": (),
            "goal_limit": ("owner", "--goal", "甲" * 161)})
    def test_invalid_init(self, *args):
        self.rejected("init", *args)
        self.assertFalse(self.box.exists())

    @cases({"conflict": ("--archive", "--unarchive"), "bad_mode": ("--mode", "group"),
            "bad_actor": ("--me", "missing", "--archive"), "long": ("--goal", "甲" * 161)})
    def test_invalid_project(self, *args):
        self.cli("init", "owner", "--goal", "keep")
        self.rejected("project", *args)

    def test_archive_patch_preserves_unknown_fields(self):
        self.cli("init", "owner")
        kernel.write(self.meta, {"label": "Old", "custom": {"x": 1}, "goal": "keep"})
        res = self.cli("project", "--me", "owner", "--archive")
        self.assertTrue(res["archived"])
        self.assertEqual(res["goal"], "keep")
        self.assertTrue(self.cli("project", "--mode", "team")["archived"])
        self.assertFalse(self.cli("project", "--unarchive")["archived"])
        self.assertEqual(kernel.load(self.meta)["custom"], {"x": 1})
        self.assertEqual(self.cli("project")["label"], "Old")

    def test_clear_goal_and_boundary(self):
        self.cli("init", "owner", "--goal", "字" * 160)
        self.assertEqual(self.cli("project")["goal"], "字" * 160)
        self.assertEqual(self.cli("project", "--goal", "")["goal"], "")

    def test_reinit_keeps_identity_and_archive(self):
        mid = self.cli("init", "owner", "--goal", "keep")["mailbox_id"]
        self.cli("project", "--archive")
        self.assertEqual(self.cli("init", "owner")["mailbox_id"], mid)
        self.assertEqual(self.scan()["project_meta"], dict(leads=[], roles={}, archived=True, mode="solo", goal="keep"))

    def test_concurrent_project_merge(self):
        self.cli("init", "owner")
        self.parallel([("project", "--archive"), ("project", "--goal", "merged"), ("project", "--mode", "duo")])
        self.assertEqual(self.scan()["project_meta"], dict(leads=[], roles={}, mode="duo", goal="merged", archived=True))

    @cases({"truncated": ("{",), "wrong_shape": ("[]",)})
    def test_corrupt_meta(self, text):
        self.cli("init", "owner", "a", "b")
        self.meta.write_text(text, encoding="utf-8")
        self.rejected("project", "--goal", "new")
        self.assertEqual(self.scan()["project_meta"], dict(leads=[], roles={}, mode="duo", goal="", archived=False))


class ReadyBox(Box):
    def setUp(self):
        super().setUp()
        self.cli("init", "owner", "worker")


@parameterized
class TestShowcase(ReadyBox):
    def test_empty_list_is_read_only(self):
        before = self.tree()
        self.assertEqual(self.items(), [])
        self.assertEqual(self.raw(["showcase", "list", "--compact"]), "NO_ITEMS")
        self.assertEqual(self.tree(), before)

    def test_defaults(self):
        item = self.cli(*self.add)["item"]
        self.assertEqual(item["created"], item["updated"])
        datetime.fromisoformat(item["created"])
        self.assertEqual(item, dict(id="sc-001", title="First", target="", note="", step="", pinned=False,
                                    by="owner", kind="note", created=item["created"], updated=item["created"]))
        self.assertEqual(self.items(), [item])

    @cases({kind: (kind,) for kind in ("doc", "web", "release", "decision", "note")})
    def test_kind(self, kind):
        self.cli(*self.add, "--kind", kind)
        self.assertEqual(self.items()[0]["kind"], kind)
        self.assertEqual(self.items(), self.scan()["showcase"])

    @cases({"relative": ("docs/file name.md",), "url": ("https://example.invalid/a?q=1",),
            "absolute": (None,), "empty": ("",)})
    def test_target_is_data(self, target):
        if target is None:
            target = str(self.work / "not-created.md")
        self.cli(*self.add, "--target", target)
        self.assertEqual(self.items()[0]["target"], target)
        self.assertFalse((self.work / "not-created.md").exists())

    @cases({"title": ("--title", "字" * 61), "blank": ("--title", "  "), "note": ("--note", "字" * 161),
            "kind": ("--kind", "unknown"), "bad_step": ("--step", "missing"),
            "bad_target": ("--target", "a\nb"), "unknown_actor": ("--me", "missing")})
    def test_invalid_add(self, *args):
        self.rejected(*self.add, *args)

    @cases({"missing_id": ("--id", "sc-099", "--pin"), "unknown_actor": ("--me", "other", "--pin"),
            "conflict": ("--pin", "--unpin"), "empty_patch": (), "kind": ("--kind", "bad"),
            "blank": ("--title", "\n"), "note": ("--note", "a" * 161), "missing_step": ("--step", "other")})
    def test_invalid_update(self, *args):
        self.cli(*self.add)
        self.rejected(*self.update, *args)

    def test_patch_and_clear(self):
        self.cli(*self.road)
        initial = self.cli(*self.add, "--pin", "--step", "stage", "--target", "a", "--note", "n")["item"]
        edited = self.cli(*self.update, "--title", "字" * 60, "--kind", "doc", "--note", "字" * 160)["item"]
        self.assertEqual(edited, dict(initial, title="字" * 60, note="字" * 160, updated=edited["updated"], kind="doc"))
        cleared = self.cli(*self.update, "--target", "", "--step", "", "--note", "", "--unpin")["item"]
        self.assertEqual(cleared, dict(edited, target="", step="", note="", pinned=False, updated=cleared["updated"]))

    def test_pin_order_and_compact(self):
        self.cli(*self.add, "--pin")
        for title in ("Second", "Third"):
            self.cli(*self.add, "--title", title)
        self.assertEqual([i["title"] for i in self.items()], ["First", "Third", "Second"])
        self.assertEqual(self.scan()["showcase"], self.items())
        self.assertEqual(self.raw(["showcase", "list", "--compact"]).splitlines()[0], "* sc-001 [note] First")
        self.cli(*self.update, "--id", "sc-002", "--pin")
        self.assertEqual([i["title"] for i in self.items()], ["Second", "First", "Third"])

    def test_remove_never_reuses_id(self):
        self.cli(*self.add)
        self.assertEqual(self.cli(*self.remove), {"removed": "sc-001"})
        self.assertEqual(self.items(), [])
        self.assertEqual(self.cli(*self.add)["item"]["id"], "sc-002")
        self.rejected(*self.remove)

    def test_remove_requires_member(self):
        self.cli(*self.add)
        self.rejected(*self.remove, "--me", "missing")

    def test_process_race_on_add(self):
        commands = [self.add + ("--title", str(i)) for i in range(16)]
        self.parallel(commands)
        self.assertEqual({i["title"] for i in self.items()}, set(map(str, range(16))))
        self.assertEqual(sorted(i["id"] for i in self.items()), ["sc-%03d" % n for n in range(1, 17)])
        self.assertFalse((self.store.parent / ".lock").exists())

    @unittest.skipUnless(sys.platform == "win32", "Windows delete-pending directories")
    def test_transient_lock_access_denied(self):
        folder = self.work / "lock-test"
        folder.mkdir()
        mkdir = kernel.os.mkdir
        attempts = []

        def busy(path, *args, **kwargs):
            if Path(path) == folder / ".lock":
                attempts.append(path)
                if len(attempts) == 1:
                    raise PermissionError("delete pending")
            return mkdir(path, *args, **kwargs)

        with patch.object(kernel.os, "mkdir", side_effect=busy), kernel.DirLock(folder):
            self.assertTrue((folder / ".lock").is_dir())
        self.assertEqual(len(attempts), 2)
        self.assertFalse((folder / ".lock").exists())

    def test_process_race_on_patch(self):
        self.cli(*self.add)
        self.parallel([self.update + (flag, value) for flag, value in
                       (("--title", "Changed"), ("--note", "New"), ("--kind", "web"))] + [self.update + ("--pin",)])
        row = self.items()[0]
        self.assertEqual((row["title"], row["note"], row["kind"], row["pinned"]), ("Changed", "New", "web", True))

    @cases({"broken": ("{",), "missing_items": ("{}",), "not_list": ('{"items":1}',),
            "bad_entry": ("[null]",), "bad_ledger": ('{"items":[],"sent":4}',)})
    def test_bad_store(self, text):
        self.store.parent.mkdir()
        self.store.write_text(text, encoding="utf-8")
        self.rejected(*self.add)
        self.rejected(*self.link)
        self.assertFalse(self.sent.exists())
        self.assertEqual(self.scan()["showcase"], [])


@parameterized
class TestLinkedSend(ReadyBox):
    @cases({"missing_title": ("--showcase-kind", "doc"), "empty_title": ("--showcase-title", "  "),
            "only_note": ("--showcase-note", "n"), "only_target": ("--showcase-target", "doc"),
            "only_step": ("--showcase-step", "stage"), "title_limit": ("--showcase-title", "字" * 61),
            "bad_kind": ("--showcase-title", "Report", "--showcase-kind", "file"),
            "bad_step": ("--showcase-title", "Report", "--showcase-step", "missing"),
            "bad_note": ("--showcase-title", "Report", "--showcase-note", "n" * 161),
            "bad_attach": ("--showcase-title", "Report", "--attach", "missing"),
            "bad_recipient": ("--showcase-title", "Report", "--to", "other")})
    def test_no_partial_send(self, *args):
        self.rejected(*self.send, *args)

    @cases({"first_not_sorted": ([], "z.md"), "explicit": (["--showcase-target", "other"], "other"),
            "explicit_empty": (["--showcase-target", ""], "")})
    def test_attachment_selection(self, args, expected):
        for f in ("z.md", "a.md"):
            (self.work / f).write_text(f, encoding="utf-8")
        self.cli(*self.link, "--attach", "z.md", "--attach", "a.md", *args)
        self.assertEqual(self.items()[0]["target"], expected)
        msg = self.cli("read", "--me", "owner", "--id", "worker-001", "--verify")
        self.assertEqual([a["state"] for a in msg["artifact_checks"]], ["match", "match"])

    def test_compact_and_other_effects(self):
        self.cli(*self.road)
        args = self.link + ("--showcase-kind", "release", "--showcase-note", "Ready", "--showcase-step", "stage",
                            "--step", "stage=done", "--pause", "--compact")
        first = self.raw(args)
        self.assertIn("showcase:sc-001", first)
        self.assertIn("steps:stage=done", first)
        self.assertIn("paused", first)
        before = self.tree()
        self.assertEqual(first, self.raw(args))
        self.assertEqual(self.tree(), before)
        row = self.items()[0]
        self.assertEqual((row["kind"], row["step"], row["note"], row["by"]), ("release", "stage", "Ready", "worker"))
        self.assertIn("paused", kernel.load(self.sent.parent / "heartbeat.json"))
        self.assertEqual(self.scan()["roadmap_progress"]["done"], 1)

    def test_ordinary_send_unchanged(self):
        self.assertNotIn("showcase_id", self.cli(*self.send))
        self.assertNotIn("showcase_sha256", kernel.load(self.sent / "worker-001/info.json"))
        self.assertFalse(self.store.parent.exists())

    def test_same_id_different_payload_rejected(self):
        self.cli(*self.link)
        self.rejected(*self.link, "--id", "worker-001", "--showcase-note", "different")
        self.rejected(*self.send, "--id", "worker-001")
        self.assertEqual(self.cli(*self.link, "--showcase-note", "different")["posted"], "worker-002")
        self.assertEqual(len(self.items()), 2)

    def test_retry_respects_manual_edits(self):
        result = self.cli(*self.link)
        self.cli(*self.update, "--title", "Revised")
        self.assertEqual(self.cli(*self.link), result)
        self.assertEqual(self.items()[0]["title"], "Revised")
        self.cli(*self.remove)
        self.assertEqual(self.cli(*self.link), result)
        self.assertEqual(self.items(), [])

    def test_write_fault_then_repair(self):
        self.cli(*self.road)
        args = self.link + ("--step", "stage=done", "--pause")
        with patch.object(kernel, "marker", side_effect=OSError("write failure")):
            with self.assertRaisesRegex(OSError, "showcase pending.*--id worker-001"):
                self.cli(*args)
        self.assertTrue((self.sent / "worker-001/info.json").is_file())
        self.assertEqual(self.items(), [])
        self.assertEqual(self.scan()["roadmap_progress"]["done"], 0)
        self.cli(*args, "--id", "worker-001")
        self.assertEqual(len(self.items()), 1)
        self.assertEqual(self.scan()["total_letters"], 1)
        self.assertEqual(self.scan()["roadmap_progress"]["done"], 1)
        self.assertIn("paused", kernel.load(self.sent.parent / "heartbeat.json"))

    def test_concurrent_identical_send(self):
        results = self.parallel([self.link + ("--id", "worker-001")] * 8)
        self.assertEqual({r["showcase_id"] for r in results}, {"sc-001"})
        self.assertEqual(len(self.items()), 1)
        self.assertEqual(self.scan()["total_letters"], 1)

    def test_mixed_writers(self):
        commands = [self.link + ("--id", "worker-%03d" % i) for i in range(1, 6)]
        self.parallel(commands + [self.add] * 5)
        self.assertEqual(len({x["id"] for x in self.items()}), 10)
        self.assertEqual(self.scan()["total_letters"], 5)


@parameterized
class TestScan(ReadyBox):
    @cases({"empty": ("", 0), "todo": ("t", 0), "done": ("d", 100), "active": ("a", 0),
            "blocked": ("b", 0), "mixed": ("tdab", 25), "third": ("dat", 33),
            "round_up": ("ddb", 67), "tie_matches_ui": ("dttttttt", 12), "unknown": ("dx", 50)})
    def test_progress(self, statuses, pct):
        mapping = dict(d="done", a="active", b="blocked", t="todo", x="unknown")
        steps = [dict(key="m%d" % i, status=mapping[c]) for i, c in enumerate(statuses)]
        kernel.marker(self.box / "roadmap/info.json", {"milestones": steps})
        self.assertEqual(self.scan()["roadmap_progress"],
                         dict(done=statuses.count("d"), active=statuses.count("a"), blocked=statuses.count("b"),
                              todo=statuses.count("t") + statuses.count("x"), total=len(steps), pct=pct))

    def test_all_sources_and_read_only(self):
        self.cli(*self.road, "--owner", "owner")
        self.cli(*self.link, "--important", "--done", "One", "--done", "Two",
                 "--showcase-step", "stage", "--step", "stage=done")
        self.cli("pool-add", "--me", "owner", "--key", "task", "--title", "Task")
        self.cli("pool-claim", "--me", "worker", "--key", "task")
        self.cli("pool-done", "--me", "worker", "--key", "task", "--result", "output.md")
        before = self.tree()
        scan = self.scan()
        rows = scan["chronicle"]
        self.assertEqual(len(rows), 6)
        self.assertEqual(len({r["id"] for r in rows}), 6)
        self.assertEqual({r["kind"] for r in rows}, {"outcome", "important_letter", "milestone_done", "showcase"})
        self.assertEqual({r["actor"] for r in rows}, {"worker"})
        self.assertEqual({r["title"] for r in rows if r["kind"] == "outcome"}, {"One", "Two", "Task"})
        self.assertEqual({r["ref"] for r in rows if r["step"]}, {"stage", "sc-001"})
        for row in rows:
            self.assertEqual(set(row), {"id", "ts", "kind", "title", "detail", "actor", "ref", "step"})
        self.assertEqual(self.scan()["chronicle"], rows)
        self.assertEqual(self.tree(), before)

    def test_edit_does_not_move_completion(self):
        with patch.object(kernel, "utc", return_value="2025-01-01T00:00:00+00:00"):
            self.cli(*self.road, "--status", "done")
        self.cli(*self.road, "--me", "worker", "--note", "Later edit")
        row = self.scan()["chronicle"][0]
        self.assertEqual((row["ts"], row["actor"], row["detail"]), ("2025-01-01T00:00:00+00:00", "owner", "Later edit"))
        self.cli(*self.road, "--status", "active")
        self.assertEqual(self.scan()["chronicle"], [])
        self.cli(*self.send, "--step", "stage=done")
        self.assertEqual(self.scan()["chronicle"][0]["actor"], "worker")

    def test_legacy_done(self):
        m = dict(key="m", title="Past", status="done", owner="owner", updated="2025-01-01T00:00:00Z")
        kernel.marker(self.box / "roadmap/info.json", {"milestones": [m]})
        row = self.scan()["chronicle"][0]
        self.assertEqual((row["ts"], row["actor"], row["step"]), (m["updated"], "owner", "m"))

    def test_important_outside_legacy_timeline(self):
        for i in range(1, 26):
            key = "worker-%03d" % i
            kernel.publish(self.sent, key, {"id": key, "sent": "2025-01-01T00:00:%02dZ" % i,
                                            "important": i == 1, "to": ["owner"]})
        scan = self.scan()
        self.assertEqual(len(scan["timeline"]), 20)
        self.assertEqual(scan["timeline"][-1]["id"], "worker-006")
        self.assertEqual(len(scan["chronicle"]), 1)
        self.assertEqual(scan["chronicle"][0]["ref"], "worker-001")

    def test_chronicle_cap_independent_of_outcome_limit(self):
        for i in range(1, 66):
            key = "worker-%03d" % i
            kernel.publish(self.sent, key, {"id": key, "sent": "2025-01-01T00:%02d:%02dZ" % divmod(i, 60),
                                            "done": [str(i)], "to": ["owner"]})
        scan = self.scan()
        self.assertEqual(len(scan["outcomes"]), 50)
        self.assertEqual([r["title"] for r in scan["chronicle"]], list(map(str, range(65, 5, -1))))

    def test_pinning_does_not_rewrite_history(self):
        self.cli(*self.add)
        before = self.scan()["chronicle"]
        self.cli(*self.update, "--pin")
        self.assertTrue(self.scan()["showcase"][0]["pinned"])
        self.assertEqual(self.scan()["chronicle"], before)

    def test_timezone_sort_and_pin_independent(self):
        stamps = ["2025-01-01T12:00:00+03:00", "2025-01-01T10:00:00Z", "2025-01-01T08:00:00+00:00"]
        kernel.marker(self.store, [dict(id="sc-%03d" % i, title=str(i), updated=t, pinned=i == 3)
                                   for i, t in enumerate(stamps, 1)])
        scan = self.scan()
        self.assertEqual([r["title"] for r in scan["chronicle"]], ["2", "1", "3"])
        self.assertEqual([r["title"] for r in scan["showcase"]], ["3", "2", "1"])
        self.assertEqual(self.items(), scan["showcase"])

    def test_uninitialized(self):
        scan = tower.scan_mailbox("1", "Demo", str(self.work / "missing"))
        self.assertEqual(scan["project_meta"]["mode"], "solo")
        self.assertEqual(scan["roadmap_progress"]["total"], 0)
        self.assertEqual(scan["showcase"], [])
        self.assertEqual(scan["chronicle"], [])
        self.assertFalse((self.work / "missing").exists())


if __name__ == "__main__":
    unittest.main()
