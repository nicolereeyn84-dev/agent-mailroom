import hashlib
import json
import unittest
from test_v21 import Protocol

class Digest(Protocol):
    # Use only common fixtures and helpers; tests below run via the explicit suite in the main block.
    def test_cursor_and_no_write(self):
        self.start("--hold-until","source")
        def tree():
            return {p.relative_to(self.box):hashlib.sha256(p.read_bytes()).hexdigest() for p in self.box.rglob("*") if p.is_file()}
        initial=tree()
        cursor=self.base/"owner.state"
        def poll(*extra):
            return self.cli("digest","--human","owner","--format","text",*extra,plain=True)
        self.assertIn("接入核对期",poll("--since-state",cursor))
        self.assertEqual(poll("--cursor",cursor).strip(),"NO_CHANGE")
        self.assertEqual(tree(),initial)
        self.cli("digest","--cursor",self.box/"inside.json",fail=True)
        self.assertFalse((self.box/"inside.json").exists())
        self.cli("digest","--human","speaker","--cursor",cursor,fail=True)
        self.wait("issue","--default","先照原计划")
        self.assertIn("先照原计划",poll("--cursor",cursor))
        self.cli("close","--me","source","--key","issue")
        self.assertIn("已结",poll("--cursor",cursor))
        self.send("--input-ready")
        self.assertIn("已放行",poll("--cursor",cursor))
        self.assertEqual(poll("--cursor",cursor).strip(),"NO_CHANGE")
        stray=self.base/"unrelated.json"
        stray.write_text("{}")
        self.cli("digest","--cursor",stray,fail=True)
        self.assertEqual(stray.read_text(),"{}")
        self.wait("expiry","--ttl","1","--default","照原计划")
        self.assertIn("expiry",poll("--cursor",cursor))
        f=self.box/"participants/source/waiting/expiry/info.json"
        w=json.loads(f.read_text(encoding="utf8"))
        w["expires"]="2000-01-01T00:00:00+00:00"
        f.write_text(json.dumps(w),encoding="utf8")
        self.sync()
        self.assertIn("expiry 过期",poll("--cursor",cursor))

if __name__=="__main__":
    suite=unittest.TestSuite([Digest("test_cursor_and_no_write")])
    result=unittest.TextTestRunner(verbosity=2).run(suite)
    raise SystemExit(not result.wasSuccessful())
