"""Format-1 seat, discussion and decision tests using only synthetic mailboxes."""
import json
import subprocess
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

if __package__:
    from .test_v30 import Box, SCRIPT, cases, kernel, parameterized, tower
else:
    from test_v30 import Box, SCRIPT, cases, kernel, parameterized, tower


class Meeting(Box):
    def setUp(self):
        super().setUp()
        self.cli("init", "owner", "alpha", "beta", "gamma", "guest")
        self.parent = self.box / "discussions"
        self.topic = self.parent / "d-001"
        self.create = ("discuss", "open", "--me", "owner", "--title", "Review", "--members", "alpha", "beta")
        self.vote = self.args("verdict") + ("--summary", "Accepted", "--minority", "Risk", "--to-showcase")

    def args(self, op, who="owner", topic="d-001"):
        return ("discuss", op, "--me", who, "--topic", topic)

    def meta_of(self):
        return kernel.load(self.topic / "meta.json")

    def read(self, who="owner"):
        return self.cli(*self.args("read", who))

    def post(self, who, stance="A position", *args):
        return self.cli(*self.args("post", who), "--stance", stance, *args)

    def advance(self, *args):
        return self.cli(*self.args("advance"), *args)


@parameterized
class TestSeats(Meeting):
    def test_missing_and_implicit_hub(self):
        self.assertEqual(self.cli("project")["leads"], [])
        self.cli("join", "hub")
        before = self.tree()
        self.assertEqual(self.cli("project")["leads"], ["hub"])
        self.assertEqual(self.scan()["project_meta"]["leads"], ["hub"])
        self.assertEqual(before, self.tree())
        self.cli("project", "--leads=")
        self.assertEqual(self.scan()["project_meta"]["leads"], [])

    def test_legacy_named_hub(self):
        kernel.write(self.meta, {"hub": "alpha", "label": "old"})
        self.assertEqual(self.cli("project")["leads"], ["alpha"])
        self.cli(*self.create, "--me", "alpha")
        self.cli("pause", "--me", "alpha", "--of", "beta")
        self.cli("project", "--leads=beta,gamma")
        self.assertEqual(kernel.load(self.meta)["label"], "old")
        self.assertEqual(self.scan()["project_meta"]["leads"], ["beta", "gamma"])

    def test_dual_leads_and_badges(self):
        self.cli("project", "--me", "owner", "--leads=beta, alpha,beta", "--set-role", "alpha",
                 "--role=体验 · 评审", "--squad=带队×3")
        self.cli("project", "--me", "beta", "--set-role", "guest", "--role=独立视角")
        self.cli("project", "--goal", "keep")
        s = self.scan()
        self.assertEqual(s["project_meta"]["leads"], ["beta", "alpha"])
        self.assertEqual(s["members"], s["member_rows"])
        rows = {r["who"]: r for r in s["member_rows"]}
        self.assertEqual({w for w, r in rows.items() if r["is_lead"]}, {"alpha", "beta"})
        self.assertEqual(rows["alpha"]["role"], "体验 · 评审")
        self.assertEqual(rows["alpha"]["squad"], "带队×3")
        self.assertEqual(rows["guest"]["role"], "独立视角")
        self.assertEqual(rows["guest"]["squad"], "")
        self.assertEqual(rows["gamma"]["role"], "")

    def test_partial_update_and_clear(self):
        cmd = ("project", "--set-role", "beta")
        self.cli(*cmd, "--role", "甲" * 32, "--squad", "乙" * 24)
        self.cli(*cmd, "--role=主评")
        self.assertEqual(self.cli("project")["roles"]["beta"], {"role": "主评", "squad": "乙" * 24})
        self.cli(*cmd, "--role=", "--squad=")
        self.assertEqual(self.scan()["project_meta"]["roles"], {})

    @cases({"unknown_lead": ("--leads", "alpha,missing"), "unknown_role": ("--set-role", "missing", "--role=x"),
            "role_limit": ("--set-role", "beta", "--role", "甲" * 33),
            "squad_limit": ("--set-role", "beta", "--role", "x", "--squad", "乙" * 25),
            "no_member": ("--role", "x"), "no_role": ("--set-role", "beta"),
            "squad_alone": ("--squad", "x"), "escalation": ("--me", "guest", "--leads=guest")})
    def test_invalid_seat_patch_is_atomic(self, *args):
        self.cli("project", "--goal=old")
        self.rejected("project", "--goal=new", *args)

    def test_leads_authorized_and_revoked(self):
        self.cli("project", "--leads=alpha,beta")
        self.cli("pause", "--me", "alpha", "--of", "guest")
        self.cli(*self.create, "--me", "beta")
        self.cli(*self.args("advance", "alpha"))
        self.cli("project", "--me", "owner", "--leads=beta")
        self.rejected("pause", "--me", "alpha", "--of", "gamma")
        self.rejected(*self.args("advance", "alpha"))
        self.rejected(*self.vote, "--me", "alpha")
        self.cli(*self.vote, "--me", "beta")
        self.assertEqual(self.meta_of()["verdict"]["by"], "beta")

    def test_initiator_without_owner(self):
        self.box = self.work / "legacy"
        body = self.work / "note.md"
        body.write_text("Opening", encoding="utf-8")
        self.cli("start", "--by", "starter", "--to", "alpha", "beta", "--subject", "Start", "--body", str(body))
        self.cli(*self.create, "--me", "starter")
        self.assertEqual(self.read("starter")["meta"]["chair"], "starter")
        self.cli(*self.args("advance", "starter"))
        self.cli(*self.vote, "--me", "starter")

    def test_concurrent_role_merge(self):
        self.parallel([("project", "--me", "owner", "--set-role", who, "--role", who)
                       for who in ("alpha", "beta", "gamma", "guest")] +
                      [("project", "--me", "owner", "--archive", "--leads=alpha,beta")])
        pm = self.cli("project")
        self.assertEqual(len(pm["roles"]), 4)
        self.assertEqual(pm["leads"], ["alpha", "beta"])
        self.assertTrue(pm["archived"])


@parameterized
class TestOpenAndRead(Meeting):
    @cases({"council": ("council", True), "debate": ("debate", True), "table": ("roundtable", False),
            "force_blind": ("roundtable", True, "--blind"), "force_public": ("council", False, "--no-blind")})
    def test_modes(self, mode, blind, *flags):
        opened = self.cli(*self.create, "--mode", mode, *flags)
        self.assertEqual(opened["id"], "d-001")
        m = self.meta_of()
        self.assertEqual((m["mode"], m["blind"], m["revealed"]), (mode, blind, not blind))
        self.assertEqual((m["current_round"], m["max_rounds"], m["phase"]), (0, 2, "round_0"))
        self.assertEqual(set(m["anon_map"].values()), {"方案 A", "方案 B"})
        self.post("alpha")
        self.assertEqual(len(self.read("beta")["entries"]), 0 if blind else 1)

    @cases({"no_rights": ("--me", "guest"), "no_member": ("--members", "missing"),
            "no_chair": ("--chair", "missing"), "bad_mode": ("--mode", "meeting"),
            "empty_title": ("--title", "  "), "long_title": ("--title", "甲" * 81),
            "long_prompt": ("--text", "乙" * 2001), "both_blind": ("--blind", "--no-blind"),
            "negative": ("--max-rounds", "-1"), "too_many": ("--max-rounds", "6"),
            "both_sources": ("--text", "body", "--body", "file")})
    def test_invalid_open(self, *args):
        self.rejected(*self.create, *args)

    def test_prompt_and_body_files(self):
        path = self.work / "input.md"
        path.write_bytes(("甲" * 2000 + "\r\n").encode("utf-8-sig"))
        self.cli(*self.create, "--title", "字" * 80, "--body", str(path))
        path.write_bytes("第一行\n第二行".encode("utf-8-sig"))
        self.post("alpha", "字" * 120, "--body", str(path), "--changed")
        m = self.read("alpha")
        self.assertEqual(len(m["meta"]["prompt"]), 2000)
        self.assertEqual(m["entries"][0]["body"], "第一行\n第二行")
        self.assertTrue(m["entries"][0]["changed"])

    def test_bad_topic_never_creates_directory(self):
        self.cli(*self.create)
        for key in ("../d-001", "d-000", "d-999", "d-1", "d-001/.."):
            self.rejected(*self.args("advance", topic=key))

    def test_listing_only_summary(self):
        before = self.tree()
        self.assertEqual(self.cli("discuss", "list"), {"discussions": []})
        self.assertEqual(self.tree(), before)
        self.cli(*self.create, "--text", "private prompt")
        self.post("alpha", "private draft")
        self.cli(*self.create)
        before = self.tree()
        compact = self.raw(("discuss", "list", "--compact"))
        rows = json.loads(compact)["discussions"]
        self.assertEqual([r["id"] for r in rows], ["d-002", "d-001"])
        self.assertEqual((rows[1]["submitted"], rows[1]["total"]), (1, 2))
        for key in ("private", "anon_map", "alpha"):
            self.assertNotIn(key, compact)
        self.assertEqual(self.tree(), before)

    def test_unsealed_owner_and_sealed_others(self):
        self.cli(*self.create, "--text", "Question", "--chair", "gamma")
        self.post("alpha", "hidden-stance", "--critique", "hidden-critique",
                  "--evidence", "hidden-evidence", "--text", "hidden-body")
        before = self.tree()
        for who in ("gamma", "beta"):
            for extra in ([], ["--compact"]):
                out = self.raw([*self.args("read", who), *extra])
                self.assertNotIn("hidden-", out)
                self.assertNotIn("anon_map", out)
                data = json.loads(out)
                self.assertEqual(data["meta"]["prompt"], "Question")
                self.assertEqual(data["entries"], [])
                self.assertEqual((data["submitted"], data["pending"]), (["alpha"], ["beta"]))
            scoped = tower.scan_mailbox("1", "", str(self.box), human=who)
            self.assertNotIn("hidden-", json.dumps(scoped["discussions"]))
        for who in ("owner", "alpha"):
            self.assertEqual(self.read(who)["entries"][0]["evidence"], "hidden-evidence")
        self.assertEqual(self.scan()["discussions"][0]["entries"][0]["body"], "hidden-body")
        self.assertEqual(self.tree(), before)

    def test_no_mapping_or_peer_metadata_on_reveal(self):
        self.cli("project", "--leads=alpha")
        self.cli(*self.create, "--members", "alpha", "beta", "gamma", "--me", "alpha", "--chair", "gamma")
        self.post("alpha", "One")
        self.post("beta", "Two")
        self.assertEqual([e["stance"] for e in self.read("beta")["entries"]], ["Two"])
        self.cli(*self.args("advance", "gamma"), "--note-only", "--note", "Constraint")
        last = self.post("gamma", "Three")
        self.assertTrue(last["revealed"])
        self.assertEqual(self.meta_of()["phase"], "round_0")
        aliases = self.meta_of()["anon_map"]
        for rnd in range(2):
            result = self.raw((*self.args("read", "beta"), "--compact"))
            for key in ("alpha", "gamma", "anon_map"):
                self.assertNotIn(key, result)
            view = json.loads(result)
            first = next(e for e in view["entries"] if e["stance"] == "One")
            self.assertEqual(first["member"], aliases["alpha"])
            self.assertNotIn("ts", first)
            self.assertEqual(self.read()["meta"]["anon_map"], aliases)
            self.assertEqual(self.read()["entries"][0]["member"], "alpha")
            if not rnd:
                self.advance()
                self.post("alpha", "Revised", "--changed")
        self.advance("--to-verdict")
        self.assertNotIn("alpha", json.dumps(self.read("beta")))
        self.cli(*self.vote)
        self.assertEqual(self.read("beta")["entries"][0]["member"], "alpha")

    def test_more_than_alphabet(self):
        people = ["p%d" % n for n in range(28)]
        self.cli("join", *people)
        self.cli(*self.create, "--members", *people)
        labels = set(self.meta_of()["anon_map"].values())
        self.assertEqual(len(labels), 28)
        self.assertIn("方案 AB", labels)

    def test_corrupt_topic_fails_closed(self):
        self.cli(*self.create)
        self.post("alpha", "sealed")
        kernel.write(self.topic / "meta.json", dict(self.meta_of(), revealed="false"))
        self.rejected(*self.args("read", "beta"))
        self.assertEqual(self.scan()["discussions"], [])

    def test_interrupted_auto_reveal(self):
        self.cli(*self.create)
        self.post("alpha")
        marker = kernel.marker

        def fail_header(path, data):
            if path.name == "meta.json":
                raise OSError("synthetic interruption")
            marker(path, data)

        with patch.object(kernel, "marker", side_effect=fail_header), self.assertRaises(OSError):
            self.post("beta")
        before = self.tree()
        self.assertTrue(self.read("beta")["meta"]["revealed"])
        self.assertEqual(self.tree(), before)
        self.post("beta")
        self.assertTrue(self.meta_of()["revealed"])
        self.assertEqual(len(self.read()["entries"]), 2)


@parameterized
class TestRoundControl(Meeting):
    @cases({"outsider": ("guest",), "owner_not_a_member": ("owner",), "unknown": ("missing",),
            "empty": ("alpha", "--stance", " "), "long": ("alpha", "--stance", "X" * 121),
            "conflict": ("alpha", "--changed", "--held")})
    def test_invalid_submission(self, who, *extra):
        self.cli(*self.create)
        self.rejected(*self.args("post", who), "--stance", "Proposal", *extra)

    def test_current_round_only_overwrite(self):
        self.cli(*self.create)
        self.post("alpha", "Old", "--changed", "--critique", "Text")
        before = self.read()["entries"][0]
        new = self.post("alpha", "New", "--held", "--evidence", "Proof")
        entries = self.read()["entries"]
        self.assertEqual(len(entries), 1)
        self.assertEqual(new["id"], before["id"])
        self.assertEqual(entries[0], dict(before, updated=entries[0]["updated"], stance="New",
                                          critique="", evidence="Proof", changed=False))
        self.assertGreater(entries[0]["updated"], before["updated"])
        self.advance()
        self.post("alpha", "Next")
        self.assertEqual([r["stance"] for r in self.read()["entries"]], ["New", "Next"])
        self.assertEqual(self.read()["pending"], ["beta"])

    def test_outsider_no_access(self):
        self.cli(*self.create)
        self.rejected(*self.args("read", "guest"))
        self.assertEqual(tower.scan_mailbox("", "", str(self.box), "guest")["discussions"], [])
        for who in ("guest", "alpha"):
            self.rejected(*self.args("advance", who))
            self.rejected(*self.vote, "--me", who)

    def test_chair_reveal_does_not_advance(self):
        self.cli(*self.create, "--chair", "gamma")
        self.post("alpha")
        cmd = self.args("advance", "gamma")
        self.cli(*cmd, "--note-only", "--note", "Clarify")
        self.assertFalse(self.meta_of()["revealed"])
        self.cli(*cmd, "--reveal", "--note", "Show")
        self.assertTrue(self.meta_of()["revealed"])
        self.assertEqual(self.meta_of()["phase"], "round_0")
        self.assertEqual(self.read("beta")["entries"][0]["member"], self.meta_of()["anon_map"]["alpha"])
        self.cli(*cmd)
        self.assertEqual(self.meta_of()["phase"], "round_1")
        self.rejected(*cmd, "--reveal")
        self.cli(*self.vote, "--me", "gamma")
        self.assertEqual([x["note"] for x in self.meta_of()["interjections"]], ["Clarify", "Show"])

    def test_manual_interjections_and_shortcut(self):
        self.cli(*self.create)
        self.advance("--note", "First")
        self.assertEqual(self.meta_of()["phase"], "round_1")
        self.assertTrue(self.meta_of()["revealed"])
        self.advance("--to-verdict", "--note", "Last")
        self.advance("--note-only", "--note", "Amend")
        m = self.meta_of()
        self.assertEqual(m["phase"], "verdict")
        self.assertEqual([x["round"] for x in m["interjections"]], [0, 1, 1])
        self.assertTrue(all(x["by"] == "owner" and x["ts"] for x in m["interjections"]))
        self.rejected(*self.args("advance"))
        self.rejected(*self.args("post", "beta"), "--stance", "late")

    @cases({"blank": ("--note-only",), "space": ("--note", "  "),
            "conflict": ("--note-only", "--reveal", "--note", "Conflict")})
    def test_invalid_advance(self, *args):
        self.cli(*self.create)
        self.rejected(*self.args("advance"), *args)

    @cases({"max_%d" % n: (n,) for n in range(6)})
    def test_round_cutoff(self, maximum):
        self.cli(*self.create, "--max-rounds", str(maximum))
        for rnd in range(maximum + 1):
            self.post("alpha")
            self.post("beta")
            self.assertEqual(self.meta_of()["phase"], "round_%d" % rnd)
            self.assertEqual(self.meta_of()["current_round"], rnd)
            self.advance()
        self.assertEqual(self.meta_of()["phase"], "verdict")
        self.assertEqual(len(self.read()["entries"]), 2 * (maximum + 1))
        self.rejected(*self.args("post", "alpha"), "--stance", "Overflow")
        self.rejected(*self.args("advance"))
        self.cli(*self.vote)
        self.rejected(*self.args("advance"), "--note-only", "--note", "Closed")
        self.rejected(*self.args("post", "alpha"), "--stance", "Closed")
        self.assertEqual(self.meta_of()["current_round"], maximum)


@parameterized
class TestDecision(Meeting):
    def test_decide_directly_and_keep_full_text(self):
        self.cli(*self.road)
        self.cli(*self.create, "--title", "题" * 80)
        args = self.vote + ("--summary", "决" * 600, "--minority", "异" * 600, "--step", "stage")
        result = self.cli(*args)
        m = self.meta_of()
        self.assertTrue(m["revealed"])
        self.assertEqual(m["phase"], "closed")
        self.assertEqual(m["verdict"]["summary"], "决" * 600)
        self.assertEqual(m["verdict"]["minority"], "异" * 600)
        before = self.tree()
        self.assertEqual(self.cli(*args), result)
        self.assertEqual(before, self.tree())
        item, = self.items()
        self.assertEqual((item["kind"], item["step"], item["by"]), ("decision", "stage", "owner"))
        self.assertEqual((len(item["title"]), len(item["note"])), (60, 160))
        self.assertEqual(m["verdict"]["showcase_id"], item["id"])
        s = self.scan()
        self.assertEqual(s["discussions"][0]["meta"], m)
        event, = [e for e in s["chronicle"] if e["kind"] == "verdict"]
        self.assertEqual((event["ref"], event["actor"], event["step"]), ("d-001", "owner", "stage"))
        self.assertEqual(event["detail"], "决" * 600)

    def test_no_showcase(self):
        self.cli(*self.create)
        self.cli(*self.args("verdict"), "--summary", "Final")
        self.assertFalse(self.store.exists())
        self.assertEqual([e["kind"] for e in self.scan()["chronicle"]], ["verdict"])
        self.rejected(*self.vote)

    def test_invalid_decision(self):
        self.cli(*self.create)
        self.rejected(*self.vote, "--summary", "  ")
        self.rejected(*self.vote, "--step", "missing")
        self.assertFalse(self.store.exists())

    def test_corrupt_store_does_not_close(self):
        self.cli(*self.create)
        kernel.marker(self.store, {"items": 1})
        self.rejected(*self.vote)
        self.assertEqual(self.meta_of()["phase"], "round_0")

    def test_retry_preserves_card_edit_and_removal(self):
        self.cli(*self.create)
        first = self.cli(*self.vote)
        self.cli(*self.update, "--me", "owner", "--note", "Revised")
        self.cli(*self.vote)
        self.assertEqual(self.items()[0]["note"], "Revised")
        self.cli(*self.remove)
        self.assertEqual(self.cli(*self.vote), first)
        self.assertEqual(self.items(), [])
        self.rejected(*self.vote, "--summary", "Other verdict")

    @cases({"before_close": (1,), "before_card": (2,), "before_receipt": (3,)})
    def test_interrupted_decision(self, fail_at):
        self.cli(*self.create)
        calls = []
        marker = kernel.marker

        def fault(path, data):
            calls.append(path)
            if len(calls) == fail_at:
                raise OSError("synthetic write failure")
            return marker(path, data)

        with patch.object(kernel, "marker", side_effect=fault), self.assertRaises(OSError):
            self.cli(*self.vote)
        self.assertEqual(self.meta_of()["phase"], "round_0" if fail_at == 1 else "closed")
        self.assertEqual(len(self.items()), int(fail_at == 3))
        if fail_at > 1:
            self.rejected(*self.vote, "--summary", "conflicting")
        self.cli(*self.vote)
        self.cli(*self.vote)
        self.assertEqual(len(self.items()), 1)
        self.assertEqual(self.meta_of()["verdict"]["showcase_id"], "sc-001")
        self.assertEqual(len([e for e in self.scan()["chronicle"] if e["kind"] == "verdict"]), 1)


class TestParallel(Meeting):
    def test_open_allocates_unique_directories(self):
        results = self.parallel([self.create] * 12)
        self.assertEqual(sorted(x["id"] for x in results), ["d-%03d" % i for i in range(1, 13)])
        self.assertEqual(len(self.scan()["discussions"]), 12)
        self.assertEqual(len(list(self.parent.iterdir())), 12)

    def test_peers_submit_and_retry(self):
        people = ["p%d" % n for n in range(8)]
        self.cli("join", *people)
        self.cli(*self.create, "--members", *people)
        commands = [self.args("post", who) + ("--stance", str(n), "--compact")
                    for n in range(3) for who in people]
        results = self.parallel(commands)
        self.assertEqual(len({r["id"] for r in results}), len(people))
        view = self.read()
        self.assertTrue(view["meta"]["revealed"])
        self.assertEqual(view["meta"]["phase"], "round_0")
        self.assertEqual(len(view["entries"]), len(people))
        self.assertEqual(set(view["submitted"]), set(people))

    def test_concurrent_interjections(self):
        self.cli(*self.create)
        self.parallel([self.args("advance") + ("--note-only", "--note", str(n)) for n in range(10)])
        m = self.meta_of()
        self.assertEqual({x["note"] for x in m["interjections"]}, set(map(str, range(10))))
        self.assertEqual(m["phase"], "round_0")
        self.assertFalse(m["revealed"])

    def test_concurrent_closure_and_manual_cards(self):
        self.cli(*self.create)
        self.parallel([self.vote, self.add] * 6)
        cards = self.items()
        self.assertEqual(len(cards), 7)
        self.assertEqual(len({x["id"] for x in cards}), 7)
        decision, = [x for x in cards if x["kind"] == "decision"]
        self.assertEqual(decision["id"], self.meta_of()["verdict"]["showcase_id"])

    def test_competing_decisions(self):
        self.cli(*self.create)

        def decide(i):
            return subprocess.run([sys.executable, "-B", str(SCRIPT), "--root", str(self.box),
                                   *self.vote, "--summary", str(i)], capture_output=True, timeout=30)

        with ThreadPoolExecutor(max_workers=6) as workers:
            results = list(workers.map(decide, range(6)))
        winner, = [i for i, r in enumerate(results) if r.returncode == 0]
        self.assertEqual(self.meta_of()["verdict"]["summary"], str(winner))
        item, = self.items()
        self.assertEqual(item["note"], str(winner))
        self.assertTrue(all(not r.returncode or b"closed" in r.stderr for r in results))


if __name__ == "__main__":
    unittest.main()
