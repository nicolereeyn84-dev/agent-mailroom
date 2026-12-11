import hashlib
import json
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone, timedelta
BASE = Path(__file__).resolve().parents[1]
PROTO = BASE / "scripts" / "mailroom.py"
V20 = BASE / "tests" / "compat" / "mailroom_v20.py"
V12 = BASE / "tests" / "compat" / "mailroom_v1.py"


def get(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


class Protocol(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.box = self.base / "project" / "信箱"
        self.body = self.base / "brief.md"
        self.body.write_text("接入与资料",encoding="utf8")

    def cli(self, *args, script=PROTO, fail=False, plain=False):
        p = subprocess.run([sys.executable, "-B",str(script),"--root",str(self.box), *map(str,args)],
                           capture_output=True, encoding="utf-8",env=dict(os.environ,PYTHONIOENCODING="utf-8"))
        self.assertEqual(p.returncode==0, not fail,(args,p.stdout,p.stderr))
        return p.stderr if fail else (p.stdout if plain else json.loads(p.stdout))

    def start(self,*extra):
        return self.cli("start","--by","hub","--to","source","speaker","owner","--subject","brief","--body",self.body,*extra)

    def send(self,*extra,script=PROTO,fail=False):
        return self.cli("send","--me","source","--to","hub","--subject","inputs","--body",self.body,*extra,script=script,fail=fail)

    def sync(self,who="source"):
        return self.cli("sync","--me",who,"--human","owner")

    def wait(self,key,*opts):
        return self.cli("wait","--me","source","--on","owner","--need","请选择","--key",key,*opts)

    def test_focus_soft(self):
        self.start()
        for v in ("无","核对题名","main","backup","idle","pool:docs"):
            out=self.cli("focus","--me","source","--on",v)
            self.assertEqual(out["on"],v)
            self.assertEqual("warnings" in out, v in ("无","核对题名"))
            self.assertNotIn("warnings",get(self.box/"participants/source/focus.json"))

    def test_soft_hard_expired(self):
        self.start()
        self.cli("focus","--me","source","--on","main")
        self.wait("choice","--default","按 A 继续","--ttl","5")
        self.assertNotIn("主线在等人",str(self.sync()["todo"]))
        self.assertEqual(self.sync()["for_human"][0]["default"],"按 A 继续")
        self.assertNotIn("在等你",str(self.sync("owner")["todo"]))
        self.wait("hard")
        self.assertIn("主线在等人",str(self.sync()["todo"]))
        self.cli("wait","--me","source","--on","owner","--need","请选择","--key","choice",fail=True)
        self.wait("timeout","--ttl","1")
        for k in ("choice","timeout"):
            p=self.box/"participants/source/waiting"/k/"info.json"
            v=get(p)
            v["expires"]=(datetime.now(timezone.utc)-timedelta(seconds=1)).isoformat()
            p.write_text(json.dumps(v),encoding="utf8")
        s=self.sync()
        self.assertEqual({w["key"] for w in s["expired"]},{"choice","timeout"})
        self.assertEqual([w["key"] for w in s["for_human"]],["hard"])
        self.assertNotIn("expired",self.sync())
        self.assertEqual(get(self.box/"participants/source/closed/choice/info.json")["reason"],"ttl")
        self.assertNotIn("timeout",str(self.cli("board","--me","hub",script=V20)))
        self.cli("wait","--me","source","--on","owner","--key","zero","--need","?","--ttl","0",fail=True)

    def test_artifacts_roundtrip_and_overwrite(self):
        self.start()
        p=self.box.parent/"一.pdf"
        p.write_bytes(b"A"*4096)
        q=p.with_name("two.txt")
        q.write_bytes(b"B")
        flags=("--attach",p.name,"--attach",q.name)
        k=self.send(*flags)["posted"]
        self.assertEqual(k,self.send(*flags)["posted"])
        rd=("read","--me","hub","--id",k)
        v=self.cli(*rd,"--verify")
        self.assertTrue(all(x["state"]=="match" for x in v["artifact_checks"]))
        h=hashlib.sha256(p.read_bytes()).hexdigest()
        t=self.cli(*rd,"--text",plain=True)
        self.assertIn(h[:8],t)
        self.assertIn(h,[a["sha256"] for a in v["artifacts"]])
        p.write_bytes(b"B"*4096)
        q.unlink()
        t=self.cli(*rd,"--text","--verify",plain=True)
        self.assertIn("changed",t)
        self.assertIn("unavailable",t)
        self.send("--id",k,"--attach",p.name,fail=True)
        self.assertNotEqual(k,self.send("--attach",p.name)["posted"])
        self.assertNotEqual("source-002",self.send()["posted"])
        self.assertIn("接入与资料",self.cli(*rd,script=V20)["body"])

    def test_bad_attachment_atomic(self):
        self.start()
        for arg in ("../brief.md",str(self.body),"absent","C:relative","/outside"):
            self.send("--attach",arg,fail=True)
        self.assertEqual(self.cli("sent","--me","source"),[])

    def test_gated_start_and_explicit_input(self):
        inv=self.start("--hold-until","source")
        self.assertEqual(inv,self.start("--hold-until","source"))
        self.assertIn("接入核对期",inv["invitations"]["speaker"])
        self.assertIn("接入核对期",self.cli("read","--id","hub-001","--me","speaker","--text",plain=True))
        self.send("--reply","hub-001")
        self.assertEqual(self.sync("speaker")["hold_until"],"source")
        self.cli("send","--me","speaker","--to","hub","--subject","yes","--body",self.body,"--input-ready",fail=True)
        self.send("--input-ready")
        self.assertNotIn("hold_until",self.sync("speaker"))
        self.assertEqual(self.send("--input-ready")["posted"],"source-002")

    def test_release_and_default(self):
        self.start()
        self.assertNotIn("hold_until",self.sync("speaker"))
        self.box=self.base/"alternate"/"box"
        self.start("--hold-until","source")
        self.cli("release","--me","speaker",fail=True)
        self.cli("release","--me","hub")
        self.cli("release","--me","source")
        self.assertNotIn("hold_until",self.sync("speaker"))

    def test_legacy_both_directions(self):
        for idx, old in enumerate((V12,V20)):
            self.box=self.base/str(idx)/"信箱"
            self.cli("init","hub","source",script=old)
            k=self.send("--id","source-001",script=old)["posted"]
            self.cli("read","--me","hub","--id",k,"--ack")
            obj=self.box.parent/"data"
            obj.write_text("data")
            self.cli("send","--me","hub","--to","source","--attach","data","--subject","回件","--body",self.body,"--reply",k)
            oldread=self.cli("read","--me","source","--id","hub-001",script=old)
            self.cli("ack","--me","source","--id","hub-001","--digest",oldread["sha256"],script=old)
            self.assertEqual(self.cli("check","--me","source"),[])
            self.assertEqual(get(self.box/"format/info.json")["version"],1)

    def test_concurrent_identical_attach(self):
        self.start()
        obj=self.box.parent/"item"
        obj.write_text("same")
        def submit(_):
            return self.send("--id","source-001","--attach","item")["posted"]
        with ThreadPoolExecutor(max_workers=8) as pool:
            self.assertEqual(set(pool.map(submit,range(32))),{"source-001"})
        self.assertEqual(len(self.cli("sent","--me","source")),1)

    def test_conflicting_attachment_race(self):
        self.start()
        for name in ("left","right"):
            (self.box.parent/name).write_text(name)
        names=["left","right"]*16
        def post(name):
            args=[sys.executable,str(PROTO),"--root",str(self.box),"send","--me","source","--to","hub",
                  "--id","source-001","--subject","same","--body",str(self.body),"--attach",name]
            res=subprocess.run(args,capture_output=True,encoding="utf8")
            return name,res.returncode,res.stderr
        with ThreadPoolExecutor(max_workers=8) as pool:
            results=list(pool.map(post,names))
        won=self.cli("read","--me","hub","--id","source-001","--verify")
        self.assertEqual(won["artifact_checks"][0]["state"],"match")
        winner=won["artifacts"][0]["path"]
        self.assertEqual(sum(rc==0 for _,rc,_ in results),16)
        for name,rc,err in results:
            self.assertEqual(rc==0,name==winner)
            if rc:
                self.assertIn("different content",err)

    def test_legacy_on_new_gated_box(self):
        self.start("--hold-until","source")
        for old,who in ((V12,"source"),(V20,"speaker")):
            v=self.cli("read","--me",who,"--id","hub-001",script=old)
            self.cli("ack","--me",who,"--id","hub-001","--digest",v["sha256"],script=old)
            self.cli("send","--me",who,"--id",who+"-001","--to","hub","--reply","hub-001","--subject","接入","--body",self.body,script=old)
        self.assertEqual(self.sync("hub")["hold_until"],"source")
        self.assertEqual(len(self.cli("check","--me","hub")),2)

    def test_artifact_hash_ignores_synthetic_inode(self):
        """Regression for VirtualBox shared folders where os.fstat and Path.stat report different st_ino."""
        import importlib.util
        from unittest.mock import patch
        spec = importlib.util.spec_from_file_location("mailroom_under_test", PROTO)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        self.start()
        target = self.box.parent / "vbox_share.txt"
        target.write_bytes(b"hello-vbox-sf")
        real_fstat = os.fstat
        def fake_fstat(fd):
            st = real_fstat(fd)
            return os.stat_result((st.st_mode, st.st_ino ^ 0xABCDEF, st.st_dev ^ 7, st.st_nlink,
                                   st.st_uid, st.st_gid, st.st_size, st.st_atime, st.st_mtime, st.st_ctime))
        with patch.object(mod.os, "fstat", side_effect=fake_fstat):
            info = mod.artifact_hash(self.box, "vbox_share.txt")
        self.assertEqual(info["sha256"], hashlib.sha256(b"hello-vbox-sf").hexdigest())


if __name__ == "__main__":
    unittest.main()
