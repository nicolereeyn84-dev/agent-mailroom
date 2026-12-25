"""AgentMailroom v2.3 塔台界面 · 对比版（fable，2026-12-05）。

一粒 28px 的 Tk 胶囊（只停屏幕上边或下边）+ 两种指挥屏，供用户实机对比：
  --panel web   版本 A：指挥屏是 Edge 应用窗口，页面由本机回环小服务提供（tower_ui_v24.html）
  --panel tk    版本 B：指挥屏是纯 Tk 窗口

只用 Python 3.8+ 标准库。读信箱走 tower.scan_mailbox（只读）；两项人类轻写入
（消待办、发突发指令）一律调 scripts/mailroom.py，绝不手改信箱文件。

  --read-only        关掉两项写入
  --serve-only       不起胶囊，只起回环服务并打印网址（没有 tkinter 的机器、或调试页面用）
  --projects-file    JSON 列表：{"label","root","hub"(可选)}；root 可相对该文件所在目录
"""
import argparse
import hashlib
import json
import os
import queue
import re
import secrets
import subprocess
import sys
import threading
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import tower  # noqa: E402  只读扫描复用现有塔台

MAILROOM = HERE.parent / "scripts" / "mailroom.py"
LEVEL = {"red": "need", "yellow": "stuck", "green": "run", "grey": "quiet"}
MEMBER_STATE = {"active": "run", "paused": "paused", "idle": "quiet"}
MAX_TEXT = 2000


def python_for_cli():
    """pythonw 没有控制台，子进程统一用同目录的 python.exe（找不到就用自己）。"""
    exe = Path(sys.executable)
    if exe.name.lower() == "pythonw.exe" and (exe.parent / "python.exe").is_file():
        return str(exe.parent / "python.exe")
    return str(exe)


def plain(text, limit=20):
    """把成员自己写的焦点 / 信件标题压成一句短话：去掉信号前缀和括号说明，只留第一个分句。
    不花 token，所以只能删，不能改写；要真正通俗，得各端把 focus 写成大白话。"""
    import re
    t = " ".join(str(text or "").split())
    t = re.sub(r"（焦点已过时[^）]*）", "", t)
    t = re.sub(r"^[A-Za-z][\w]*-\d+\s*", "", t)
    t = re.sub(r"[（(][^）)]*[）)]", "", t).strip()
    head = re.split(r"[，,；;。：:]", t, 1)[0].strip()
    if len(head) >= 5:
        t = head
    return t if len(t) <= limit else t[: limit - 1] + "…"


def read_quota(root, who):
    """只读 participants/<成员>/quota.json（口径见 antigravity-006）。没有文件就不显示。"""
    path = Path(root) / "participants" / who / "quota.json"
    if not path.is_file():
        return None
    try:
        d = tower.load_json(path)
    except (OSError, ValueError):
        return None
    pct = d.get("pct")
    pct = max(0, min(100, int(pct))) if isinstance(pct, (int, float)) else None
    label = " ".join(str(d.get("label") or "").split())[:24] or ("余 %d%%" % pct if pct is not None else "")
    if not label:
        return None
    upd = tower.parse_iso(d.get("updated"))
    age_h = (datetime.now().astimezone() - upd).total_seconds() / 3600.0 if upd else None
    return {"label": label, "pct": pct, "resets": str(d.get("resets") or "")[:16],
            "note": " ".join(str(d.get("note") or "").split())[:40], "by": str(d.get("by") or "")[:20],
            "stale": age_h is None or age_h > 4}


def clean_multiline(text):
    """v3.0.2：保留用户刻意敲的换行（Shift+Enter），同时对单行文本保持与旧版完全一致的空白规整。"""
    raw = str(text or "").replace("\r\n", "\n").replace("\r", "\n")
    if "\n" not in raw:
        return " ".join(raw.split())
    lines = [ln.rstrip() for ln in raw.split("\n")]
    out, blanks = [], 0
    for ln in lines:
        if not ln.strip():
            blanks += 1
            if out and blanks <= 1:
                out.append("")
        else:
            blanks = 0
            out.append(ln)
    while out and not out[-1]:
        out.pop()
    return "\n".join(out)


class Backend:
    """两种指挥屏共用的数据和动作。所有写入都经过这里。"""

    def __init__(self, projects, human="owner", read_only=False):
        self.projects = projects
        self.human = human
        self.read_only = read_only
        self._lock = threading.Lock()
        self._scans = {}
        self._cards = {}   # 项目号 -> (时间, scorecard 的 members)
        # 去重号 -> 结果；同一个去重号永远只执行一次。落盘在本机（不在信箱里），塔台重启后仍然认。
        self._ledger = state_dir() / "tower-ui-requests.json"
        try:
            self._done = json.loads(self._ledger.read_text(encoding="utf-8"))
            assert isinstance(self._done, dict)
        except Exception:
            self._done = {}

    def _save_ledger(self):
        if len(self._done) > 500:
            for k in list(self._done)[:250]:
                del self._done[k]
        try:
            tmp = self._ledger.with_suffix(".tmp")
            tmp.write_text(json.dumps(self._done, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, self._ledger)
            return ""
        except OSError as exc:
            return str(exc)   # 写不上必须让调用方知道，不能当没事

    # ---------- 读 ----------
    def _scan(self, i):
        p = self.projects[i]
        s = tower.scan_mailbox(p.get("desktop", ""), p["label"], p["root"], human=self.human)
        self._scans[i] = s
        return s

    def _vm(self, i):
        p = self.projects[i]
        try:
            s = self._scan(i)
        except Exception as exc:  # 共享盘偶发读失败不该让界面崩
            return {"label": p["label"], "level": "quiet", "fig": "", "act": "0/0", "count": 0, "queue": [],
                    "members": [], "timeline": [], "pin": None, "hint": "读信箱失败：%s" % exc,
                    "hub": p.get("hub") or "", "peers": [], "human_known": False, "error": str(exc)}

        def q(h, soft=False):
            return {"kind": h["kind"], "key": h["key"], "from": h["from"], "need": h["need"],
                    "gate": h.get("gate_owner") or "", "age": tower.fmt_age(h["age_min"]),
                    "soft": soft, "default": h.get("default") or ""}

        hard = [q(h) for h in s["human_queue"]]
        soft = [q(h, True) for h in s["soft_waits"]]
        alerts = {a["who"]: a for a in s["unread_alerts"]}
        waiting_you = {h["from"] for h in s["human_queue"]}
        peer_wait = {}
        for w in s["peer_waits"]:
            peer_wait.setdefault(w["from"], w.get("on") or "")
        members = []
        for m in s["member_rows"]:
            a = alerts.get(m["who"])
            # 一个明确的状态词，按「最需要用户知道」的顺序取第一个
            if a:
                word, kind = "卡住", "stuck"
            elif m["state"] == "paused":
                word, kind = "暂停", "paused"
            elif m["who"] in waiting_you:
                word, kind = "在等你", "need"
            elif peer_wait.get(m["who"]):
                word, kind = "在等 " + peer_wait[m["who"]], "wait"
            elif m["state"] == "active":
                word, kind = "在干活", "run"
            else:
                word, kind = "空闲", "quiet"
            members.append({
                "who": m["who"],
                "quota": read_quota(p["root"], m["who"]),
                "word": word, "kind": kind,
                "doing": ("%d 封信没读，最早一封 %s" % (a["count"], tower.fmt_age(a["oldest_min"]))) if a
                         else plain(m["focus_text"]),
                "state": "stuck" if a else MEMBER_STATE.get(m["state"], "quiet"),
                "age": tower.fmt_age(m["last_active_min"]),
                "focus": m["focus_text"],
                "stale": bool(m["focus_stale"]),
                "warn": ("未读 %d 封，最早 %s" % (a["count"], tower.fmt_age(a["oldest_min"]))) if a else "",
            })
        timeline = []
        for m in s["timeline"]:
            tags = []
            if m.get("superseded_by"):
                tags.append(["old", "已被 %s 取代" % m["superseded_by"]])
            if "待你处理" in m.get("badges", []):
                tags.append(["need", "等你"])
            if m.get("gate_owner"):
                tags.append(["need", "需当面"])
            if m.get("artifacts"):
                tags.append(["", "附件 %d" % len(m["artifacts"])])
            nh = m.get("need_human")
            timeline.append({
                "id": m["id"], "t": m.get("sent_local", ""), "from": m["from"], "to": "、".join(m["to"]),
                "sub": m["subject"], "tags": tags, "gate": m.get("gate_owner") or "",
                "old": m.get("superseded_by") or "",
                "need": "；".join(nh if isinstance(nh, list) else [nh]) if nh else "",
                "mine": m["from"] == self.human,
            })
        pin = s.get("pin") or None
        peers = [x for x in s["participants"] if x != self.human]
        hub = p.get("hub") or (pin or {}).get("pinned_by") or (peers[0] if peers else "")
        level = LEVEL.get(s["level"], "quiet")
        act = "%d/%d" % (len(s["active_members"]), len(s["member_rows"]))
        fig = {"need": "等你", "run": act, "stuck": s["status_text"], "quiet": ""}[level]
        return {"label": p["label"], "level": level, "fig": fig, "act": act, "count": len(hard),
                "queue": hard + soft, "members": members, "timeline": timeline,
                "pin": {"id": pin.get("id", ""), "subject": pin.get("subject", "")} if pin else None,
                "hint": s["hint"], "status": s["status_text"], "total": s["total_letters"],
                "hub": hub, "peers": peers, "human_known": self.human in s["participants"], "error": ""}

    def vm(self):
        now = datetime.now().astimezone()
        return {"human": self.human, "read_only": self.read_only,
                "now": now.strftime("%H:%M:%S"), "tz": now.strftime("UTC%z"),
                "projects": [self._vm(i) for i in range(len(self.projects))]}

    def letter(self, i, letter_id):
        s = self._scans.get(i) or self._scan(i)
        hit = next((m for m in s["timeline"] if m["id"] == letter_id), None)
        if not hit:
            s = self._scan(i)
            hit = next((m for m in s["timeline"] if m["id"] == letter_id), None)
        path = Path(hit["letter_path"]) if hit else None
        if not hit:
            # 不在最近 20 封里（比如从「最近交付」点进来的旧信）：按信件号去发信人的 sent 里找。
            # 信件号只认「成员名-数字」，发信人必须是信箱里真实的成员，路径不由页面决定。
            import re
            sender = letter_id.rpartition("-")[0]
            if re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_-]{0,60}-\d{1,9}", letter_id) and sender in s["participants"]:
                path = Path(self.projects[i]["root"]) / "participants" / sender / "sent" / letter_id / "letter.md"
            if not path or not path.is_file():
                return {"ok": False, "text": "找不到这封信。"}
        try:
            text = path.read_text(encoding="utf-8-sig", errors="replace")
        except OSError as exc:
            return {"ok": False, "text": "读不到这封信：%s" % exc}
        return {"ok": True, "text": text[:200000]}

    def member(self, i, who):
        """成员卡用的只读详情：业绩（mailroom scorecard，只读，缓存 60 秒）和与 TA 有关的等待。"""
        s = self._scans.get(i) or self._scan(i)
        if who not in s["participants"] or who == self.human:
            return {"ok": False, "msg": "没有这个成员"}
        now = time.time()
        hit = self._cards.get(i)
        if not hit or now - hit[0] > 60:
            ok, out = self._mailroom(i, ["scorecard", "--human", self.human], tail=400000)
            try:
                data = (json.loads(out).get("members") or {}) if ok else None
            except ValueError:
                data = None
            hit = (now, data)
            self._cards[i] = hit
        sc = (hit[1] or {}).get(who) if isinstance(hit[1], dict) else None
        score = None
        if isinstance(sc, dict):
            lat = sc.get("read_latency_med_s")
            score = {"sent": sc.get("sent", 0), "received": sc.get("received", 0),
                     "unread": sc.get("unacked_active", 0), "short_pct": sc.get("telegraph_le450_pct"),
                     "asked_you": sc.get("need_human_tagged", 0), "files": sc.get("attached_files", 0),
                     "read_lag": tower.fmt_age(lat / 60.0) if isinstance(lat, (int, float)) else ""}
        waits = []
        for h in (s.get("human_tasks") or s["human_queue"] + s["soft_waits"]):
            if h["from"] == who:
                waits.append({"on": self.human, "need": h["need"], "age": tower.fmt_age(h["age_min"]), "you": True})
        for w in s["peer_waits"]:
            if w["from"] == who or w.get("on") == who:
                waits.append({"from": w["from"], "on": w.get("on") or "", "need": w.get("need") or "",
                              "age": tower.fmt_age(w.get("age_min")), "you": False})
        return {"ok": True, "who": who, "score": score, "waits": waits,
                "deliverables": self.deliverables(i, who)}

    def deliverables(self, i, who, limit=8):
        """只读「最近交付」（antigravity-011）：TA 发出的带附件的信 + 任务池里由 TA 结项的任务，
        混在一起按时间倒序取最近几条。附件只给文件名，不给路径。只读文件，不写任何东西。"""
        import re
        root = Path(self.projects[i]["root"])
        from datetime import timezone
        far = datetime.min.replace(tzinfo=timezone.utc)
        local = lambda dt: dt.astimezone().strftime("%m-%d %H:%M") if dt else ""

        def when(ts):   # 没带时区的时间按 UTC 算，免得新旧时间没法比
            dt = tower.parse_iso(ts)
            return dt.replace(tzinfo=far.tzinfo) if dt and dt.tzinfo is None else dt
        rows = []
        try:
            for key, d in tower.records(root / "participants" / who / "sent"):
                arts = d.get("artifacts") if isinstance(d, dict) else None
                if not isinstance(arts, list) or not arts:
                    continue
                names = [re.split(r"[\\/]", str(a.get("path") or ""))[-1][:80] for a in arts if isinstance(a, dict)]
                names = [n for n in names if n]
                if not names:
                    continue
                dt = when(d.get("sent"))
                to = d.get("to") if isinstance(d.get("to"), list) else []
                rows.append((dt or far, {"kind": "letter", "id": key, "t": local(dt), "from": who,
                                         "to": "、".join(str(x) for x in to), "sub": str(d.get("subject") or "")[:200],
                                         "gate": str(d.get("gate_owner") or ""),
                                         "names": names[:6], "more": max(0, len(names) - 6)}))
            for key, task in tower.records(root / "pool"):
                done_path = root / "pool" / key / "done" / "info.json"
                if not done_path.is_file():
                    continue
                done = tower.load_json(done_path)
                if not isinstance(done, dict) or done.get("by") != who:
                    continue
                dt = when(done.get("at"))
                rows.append((dt or far, {"kind": "pool", "key": key, "t": local(dt),
                                         "sub": str((task or {}).get("title") or "")[:200],
                                         "result": " ".join(str(done.get("result") or "").split())[:200]}))
        except (OSError, ValueError):
            pass   # 共享盘偶发读失败：有多少给多少
        def order(r):   # 时间只到秒：同一秒发的几封信按信件号排，新的在前
            tail = str(r[1].get("id") or "").rpartition("-")[2]
            return (r[0], int(tail) if tail.isdigit() else 0)
        rows.sort(key=order, reverse=True)
        return [r[1] for r in rows[:limit]]

    # ---------- 写（三种：消待办、突发指令、只给一个成员留言） ----------
    def _mailroom(self, i, args, stdin=None, tail=600):
        cmd = [python_for_cli(), str(MAILROOM), "--root", self.projects[i]["root"]] + args
        flags = 0x08000000 if os.name == "nt" else 0  # CREATE_NO_WINDOW
        env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
        try:
            r = subprocess.run(cmd, input=stdin, capture_output=True, timeout=90, creationflags=flags, env=env)
        except Exception as exc:
            return False, str(exc)
        out = (r.stdout or b"").decode("utf-8", "replace").strip()
        err = (r.stderr or b"").decode("utf-8", "replace").strip()
        return r.returncode == 0, (out if r.returncode == 0 else (err or out))[-tail:]

    def _once(self, nonce, what, prepare, execute, needs_plan=False):
        """同一个去重号只执行一次；连点、重试都拿到第一次的结果。同号却换了内容，按冲突拒绝。

        prepare(rec) 只做校验和冻结（把要做的事写进 rec["_plan"]），不碰信箱；返回结果表示不做。
        冻结好的 pending 先落盘，落盘失败就拒绝执行。execute(rec) 必须能对同一份冻结内容安全重做。
        """
        if not nonce or len(nonce) > 80:
            return {"ok": False, "msg": "缺少去重号"}
        digest = hashlib.sha256(json.dumps(what, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()
        with self._lock:
            rec = self._done.get(nonce)
            if rec is not None:
                if rec.get("_digest") != digest:
                    return {"ok": False, "msg": "同一个请求号却换了内容，没有执行"}
                if rec.get("_state") != "pending":
                    return dict({k: v for k, v in rec.items() if not k.startswith("_")}, repeat=True)
                # pending：上次做到一半塔台就断了。用当时冻结的那一份接着做，不重新生成。
                if needs_plan and not isinstance(rec.get("_plan"), dict):
                    # 旧版塔台留下的未完成记录没有冻结内容：不猜、不重发，原记录原样留着（codex-012）
                    return {"ok": False, "msg": "这是旧版塔台留下的一次未完成发送，没有当时的内容可核对。"
                                                "没有重发，请人工看脉络里那封信在不在；需要的话重新写一条再发。"}
            if self.read_only:
                return {"ok": False, "msg": "只读模式，没有写入"}
            if rec is None:
                rec = {"_digest": digest, "_state": "pending"}
                early = prepare(rec)
                if early is not None:
                    return early
                self._done[nonce] = rec
                err = self._save_ledger()
                if err:
                    del self._done[nonce]
                    return {"ok": False, "msg": "本机去重记录写不上，为防重复没有执行：" + err}
            res = execute(rec)
            plan = {k: v for k, v in (rec.get("_plan") or {}).items() if k != "body"}
            self._done[nonce] = dict(res, _digest=digest, _state="done", _plan=plan)
            err = self._save_ledger()
            if err:
                res = dict(res, msg=res.get("msg", "") + "（注意：结果没能记进本机去重记录：%s）" % err)
            return res

    def resolve(self, i, kind, key, frm, nonce):
        def execute(rec):  # 消项天然可重做：先看它还在不在待办里
            s = self._scan(i)
            # v2.4：限时 / 小事这几层的 need-human 不在 human_queue 里，要看全部四层
            live = [h for h in (s.get("human_tasks") or s["human_queue"] + s["soft_waits"])
                    if h["kind"] == kind and h["key"] == key and h["from"] == frm]
            if not live:
                return {"ok": True, "msg": "这件已经不在待办里了"}
            if kind == "need_human":
                ok, out = self._mailroom(i, ["resolve-human", "--me", self.human, "--id", key])
            else:
                ok, out = self._mailroom(i, ["close", "--me", self.human, "--of", frm, "--key", key])
            return {"ok": ok, "msg": "已处理" if ok else "没消掉：" + out}
        return self._once(nonce, ["resolve", self.projects[i]["root"], kind, key, frm], lambda rec: None, execute)

    def _next_letter_id(self, root):
        """participants/<human>/sent 里下一个 <human>-NNN，并避开本机还没做完的 pending 占着的号。"""
        import re
        pat = re.compile(r"^%s-(\d{3,9})$" % re.escape(self.human))
        used = [0]
        sent = Path(root) / "participants" / self.human / "sent"
        if sent.is_dir():
            for item in sent.iterdir():
                m = pat.match(item.name)
                if m:
                    used.append(int(m.group(1)))
        for rec in self._done.values():
            plan = (rec.get("_plan") or {}) if rec.get("_state") == "pending" else {}
            m = pat.match(str(plan.get("id", "")))
            if m and plan.get("root") == root:
                used.append(int(m.group(1)))
        return "%s-%03d" % (self.human, max(used) + 1)

    def send(self, i, to, text, nonce, who="", cc_hub=True, urgent=True, important=False, step=""):
        """to：hub 只给中枢 / all 全员 / one 给 who 这一个成员（成员卡里的留言）。
        v2.4：to=all 且 urgent=False 是给全员的普通消息（不是突发指令，不打断在途任务）。
        one 默认抄送中枢（antigravity-009）；cc_hub=False 才是纯一对一；who 就是中枢时只发中枢。
        v3.0.2：保留用户多行换行；可选 important=True（--important）与 step="节点=状态"（--step）。"""
        cc_hub = bool(cc_hub) if to == "one" else False
        important = bool(important)
        step = str(step or "").strip()
        if step and not re.fullmatch(r"[^\s\-=][^\s=]{0,39}=(todo|active|blocked|done)", step):
            return {"ok": False, "msg": "路线推进格式不对（应为 节点代号=状态）"}
        text = clean_multiline(text)
        if not text:
            return {"ok": False, "msg": "没有内容"}
        if len(text) > MAX_TEXT:
            return {"ok": False, "msg": "太长了（上限 %d 字），长内容请写成文件再让中枢转" % MAX_TEXT}
        root = self.projects[i]["root"]

        def prepare(rec):
            """冻结这一次要发的全部内容：信件号、收件人、正文（含时间戳）和正文摘要。"""
            s = self._scan(i)
            peers = [x for x in s["participants"] if x != self.human]
            if self.human not in s["participants"]:
                return {"ok": False, "msg": "%s 还没加入这个信箱，发不出去。请先让中枢发邀请。" % self.human}
            vm_hub = self.projects[i].get("hub") or (s.get("pin") or {}).get("pinned_by") or (peers[0] if peers else "")
            if to == "one":   # 收件人只认信箱里真实存在的成员，名字由服务端核对
                rcpt = [who] if who in peers else []
                if rcpt and cc_hub and who != vm_hub:
                    if vm_hub not in peers:
                        return {"ok": False, "msg": "找不到中枢，没法抄送，没有发出。可以去掉「抄送中枢」再发。"}
                    rcpt = [who, vm_hub]
            else:
                rcpt = sorted(peers) if to == "all" else ([vm_hub] if vm_hub in peers else [])
            if not rcpt:
                return {"ok": False, "msg": "找不到收件人"}
            stamp = datetime.now().astimezone().strftime("%Y-%m-%d %H:%M UTC%z")
            flat = text.replace("\n", " ")
            if to == "one":
                # 首行按实际收件人写（codex-014）：抄送了就说抄送了，给中枢本人就不说「中枢没收到」
                if who == vm_hub:
                    head = "【用户给中枢 %s 的单点留言（只投递给你）】" % who
                    tail = ""
                elif len(rcpt) == 2:
                    head = "【用户给 %s 的单点留言（抄送中枢 %s 知悉，无冲突不必抢答）】" % (who, vm_hub)
                    tail = ""
                else:
                    head = "【只发给你一人，中枢未抄送】"
                    tail = "影响别人的事请你自己同步给中枢。"
                subject = "用户给 %s 的留言：%s" % (who, tower.concise(flat, 30))
                body = "%s\n%s · %s\n\n%s高危动作仍需到执行端窗口当面授权。\n" % (head, stamp, text, tail)
            elif to == "all" and not urgent:
                subject = "用户给全员的消息：" + tower.concise(flat, 30)
                body = ("【用户给全员的消息 · %s】%s\n\n这不是突发指令：手上的事不用停，看到后按需跟进。"
                        "高危动作仍需到执行端窗口当面授权。\n" % (stamp, text))
            else:
                subject = "突发指令：" + tower.concise(flat, 36)
                body = ("【用户突发指令 · %s】%s\n\n在途且不冲突的任务不撤回，下一拍对齐并广播口径。"
                        "高危动作仍需到执行端窗口当面授权。\n" % (stamp, text))
            rec["_plan"] = {"root": root, "id": self._next_letter_id(root), "rcpt": rcpt,
                            "subject": subject, "body": body, "important": important, "step": step,
                            "sha256": hashlib.sha256(body.encode("utf-8")).hexdigest()}
            return None

        def execute(rec):
            plan = rec["_plan"]
            info = Path(root) / "participants" / self.human / "sent" / plan["id"] / "info.json"
            if info.is_file():
                # 这个号上已经有信：只有正文摘要和收件人都对得上，才认作上次已发出
                try:
                    d = tower.load_json(info)
                except (OSError, ValueError) as exc:
                    return {"ok": False, "msg": "核对不了 %s：%s。没有重发，请人工看一下。" % (plan["id"], exc)}
                if d.get("sha256") == plan["sha256"] and sorted(d.get("to") or []) == sorted(plan["rcpt"]):
                    return {"ok": True, "posted": plan["id"],
                            "msg": "已进信箱：%s → %s（核对到已发出）" % (plan["id"], "、".join(plan["rcpt"]))}
                return {"ok": False, "msg": "信件号 %s 已被另一封内容不同的信占用，这一封没有发出，请再发一次。" % plan["id"]}
            cmd = ["send", "--me", self.human, "--id", plan["id"], "--to"] + plan["rcpt"] + [
                "--subject", plan["subject"], "--body", "-"]
            if plan.get("important"):
                cmd.append("--important")
            if plan.get("step"):
                cmd += ["--step", plan["step"]]
            ok, out = self._mailroom(i, cmd, stdin=plan["body"].encode("utf-8"))
            if not ok:
                return {"ok": False, "msg": "没发出去：" + out}
            return {"ok": True, "posted": plan["id"],
                    "msg": "已进信箱：%s → %s" % (plan["id"], "、".join(plan["rcpt"]))}
        what = (["send", root, to, text] + ([who, {"cc_hub": cc_hub}] if to == "one" else [])
                + ([{"urgent": False}] if to == "all" and not urgent else [])
                + ([{"important": True}] if important else [])
                + ([{"step": step}] if step else []))
        return self._once(nonce, what, prepare, execute, needs_plan=True)


# ====================================================================
# 回环小服务（版本 A 的指挥屏用）
# ====================================================================
def make_server(backend, port=0, token=None):
    # 口令只用来换会话：打开时带一次性口令，服务换成 HttpOnly 的会话 Cookie 并跳到 /app/，
    # 之后地址里不再有口令。会话只在本次运行有效。--token 指定的固定口令仅供调试，可重复用。
    fixed = token
    boots = set()
    session = secrets.token_urlsafe(24)
    html_path = HERE / "tower_ui_v24.html"

    class H(BaseHTTPRequestHandler):
        server_version = "TowerUI"
        protocol_version = "HTTP/1.1"

        def log_message(self, *a):
            pass

        def _send(self, code, body, ctype="application/json; charset=utf-8", extra=()):
            data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy",
                             "default-src 'none'; img-src data:; style-src 'unsafe-inline'; script-src 'unsafe-inline'; "
                             "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
            for k, v in extra:
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(data)

        def _guard(self):
            """只认回环地址上的本服务：Host 必须是 127.0.0.1:端口，路径必须带口令。"""
            port_now = self.server.server_address[1]
            if self.headers.get("Host", "") != "127.0.0.1:%d" % port_now:
                self._send(403, {"ok": False, "msg": "bad host"})
                return None
            parts = urlparse(self.path)
            seg = parts.path.split("/")
            if len(seg) == 3 and seg[1] == "app":
                got = ""
                for piece in self.headers.get("Cookie", "").split(";"):
                    k, _, v = piece.strip().partition("=")
                    if k == "tower_session":
                        got = v
                if secrets.compare_digest(got, session):
                    return seg[2], parse_qs(parts.query)
                self._send(403, {"ok": False, "msg": "no session"})
                return None
            if self.command == "GET" and len(seg) == 3 and seg[2] == "" and seg[1] in boots:
                if seg[1] != fixed:
                    boots.discard(seg[1])
                self._send(302, b"", "text/plain", extra=(
                    ("Location", "/app/"),
                    ("Set-Cookie", "tower_session=%s; HttpOnly; SameSite=Strict; Path=/app/" % session)))
                return None
            self._send(404, {"ok": False, "msg": "not found"})
            return None

        def do_GET(self):
            g = self._guard()
            if not g:
                return
            name, qs = g
            if name == "":
                self._send(200, html_path.read_bytes(), "text/html; charset=utf-8")
            elif name == "state":
                self._send(200, backend.vm())
            elif name == "member":
                try:
                    i = int(qs.get("p", ["0"])[0])
                    assert 0 <= i < len(backend.projects)
                except Exception:
                    return self._send(400, {"ok": False, "msg": "bad project"})
                self._send(200, backend.member(i, qs.get("who", [""])[0][:60]))
            elif name == "letter":
                try:
                    i = int(qs.get("p", ["0"])[0])
                    assert 0 <= i < len(backend.projects)
                except Exception:
                    return self._send(400, {"ok": False, "text": "bad project"})
                self._send(200, backend.letter(i, qs.get("id", [""])[0][:120]))
            else:
                self._send(404, {"ok": False})

        def do_POST(self):
            g = self._guard()
            if not g:
                return
            name, _ = g
            port_now = self.server.server_address[1]
            if (self.headers.get("Origin", "") != "http://127.0.0.1:%d" % port_now
                    or not self.headers.get("Content-Type", "").startswith("application/json")):
                return self._send(403, {"ok": False, "msg": "bad origin"})
            try:
                n = int(self.headers.get("Content-Length", "0"))
                assert 0 < n <= 20000
                d = json.loads(self.rfile.read(n).decode("utf-8"))
                i = int(d.get("p", 0))
                assert 0 <= i < len(backend.projects)
            except Exception:
                return self._send(400, {"ok": False, "msg": "bad request"})
            if name == "resolve":
                kind = d.get("kind")
                if kind not in ("need_human", "wait"):
                    return self._send(400, {"ok": False, "msg": "bad kind"})
                self._send(200, backend.resolve(i, kind, str(d.get("key", ""))[:120], str(d.get("from", ""))[:60],
                                                str(d.get("nonce", ""))))
            elif name == "send":
                to = d.get("to") if d.get("to") in ("all", "one") else "hub"
                self._send(200, backend.send(i, to, str(d.get("text", "")), str(d.get("nonce", "")),
                                             who=str(d.get("who", ""))[:60] if to == "one" else "",
                                             cc_hub=d.get("cc_hub") is not False))
            else:
                self._send(404, {"ok": False})

    srv = ThreadingHTTPServer(("127.0.0.1", port), H)
    srv.daemon_threads = True
    def new_url():
        boot = fixed or secrets.token_urlsafe(18)
        boots.add(boot)
        return "http://127.0.0.1:%d/%s/" % (srv.server_address[1], boot)

    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, new_url


def find_edge():
    for base in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles"), os.environ.get("LOCALAPPDATA")):
        if base:
            p = Path(base) / "Microsoft" / "Edge" / "Application" / "msedge.exe"
            if p.is_file():
                return str(p)
    return None


def state_dir():
    base = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "AgentMailroomTower"
    base.mkdir(parents=True, exist_ok=True)
    return base


# ====================================================================
# Tk：胶囊（两版共用）+ 版本 B 的指挥屏
# ====================================================================
C = dict(smoke="#202227", hi="#282a30", well="#17181b", ink="#F2EAE4", ink2="#B4ABA6", ink3="#857f7c",
         run="#DB9B9E", need="#E9B266", stuck="#EA8570", quiet="#7b7d85", paused="#7b7d85", ok="#A9C4A4",
         gold_t="#3a3833", gold_b="#5c5446", cmd="#302724", cmd_on="#3c2e29", lamp="#DB9B9E", dark="#1b1410",
         sel="#33292c", btn="#33353b", btn_on="#3e4047")
PANEL_W, PANEL_H = 980, 640


def blend(a, b, t):
    a, b = a.lstrip("#"), b.lstrip("#")
    return "#" + "".join("%02x" % int(int(a[k:k + 2], 16) * (1 - t) + int(b[k:k + 2], 16) * t) for k in (0, 2, 4))


def run_tk(backend, panel_mode, refresh_sec, start_open=False):
    import tkinter as tk
    from tkinter import font as tkfont

    if os.name == "nt":
        import ctypes
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass

    root = tk.Tk()
    root.title("塔台")
    root.overrideredirect(True)
    root.attributes("-topmost", True)
    root.configure(bg=C["smoke"])
    scale = max(1.0, root.winfo_fpixels("1i") / 96.0)

    def S(n):
        return int(round(n * scale))

    F = lambda size=9, bold=False, mono=False: tkfont.Font(  # noqa: E731
        family="Consolas" if mono else "Microsoft YaHei UI", size=size, weight="bold" if bold else "normal")
    f_txt, f_bold, f_num = F(9), F(9, True), F(8, True)

    def hwnd_of(win):
        return ctypes.windll.user32.GetParent(win.winfo_id())

    def toolwindow(win):
        """不进任务栏；Win11 上跨虚拟桌面可见。"""
        if os.name != "nt":
            return
        try:
            h = hwnd_of(win)
            st = ctypes.windll.user32.GetWindowLongW(h, -20)
            ctypes.windll.user32.SetWindowLongW(h, -20, (st | 0x80) & ~0x40000)
        except Exception:
            pass

    def dwm_round(win, pref=2):
        """Win11：让无边框窗口拿到系统圆角和阴影。Win10 上无效果，不报错。"""
        if os.name != "nt":
            return
        try:
            v = ctypes.c_int(pref)
            ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd_of(win), 33, ctypes.byref(v), 4)
        except Exception:
            pass

    st_file = state_dir() / "tower-ui-state.json"
    try:
        saved = json.loads(st_file.read_text(encoding="utf-8"))
    except Exception:
        saved = {}
    app = {"vm": None, "sig": "", "dock": saved.get("dock", "top") if saved.get("dock") in ("top", "bottom") else "top",
           "xfrac": float(saved.get("xfrac", 0.5)), "drag": None, "peek": None, "peek_job": None,
           "panel": None, "edge": None, "rings": [], "w": S(60), "url": None}
    results = queue.Queue()
    wake = threading.Event()

    def call_async(fn, cb):
        def work():
            try:
                r = fn()
            except Exception as exc:
                r = {"ok": False, "msg": str(exc), "text": str(exc)}
            results.put((cb, r))
        threading.Thread(target=work, daemon=True).start()

    def scanner():
        while True:
            try:
                results.put((on_vm, backend.vm()))
            except Exception:
                pass
            wake.wait(refresh_sec)
            wake.clear()

    def refresh_now():
        wake.set()

    # ---------- 胶囊 ----------
    cv = tk.Canvas(root, height=S(28), width=S(60), bg=C["smoke"], highlightthickness=0, cursor="hand2")
    cv.pack(fill="both", expand=True)

    def place_pill():
        sw, sh, h, w = root.winfo_screenwidth(), root.winfo_screenheight(), S(28), app["w"]
        x = int(max(S(8), min(sw - w - S(8), sw * app["xfrac"] - w / 2)))
        y = S(4) if app["dock"] == "top" else sh - h - S(10)
        root.geometry("%dx%d+%d+%d" % (w, h, x, y))
        root.update_idletasks()  # 必须先让 Tk 落实位置，再改窗口形状，否则位置会丢
        if os.name == "nt":
            try:
                rgn = ctypes.windll.gdi32.CreateRoundRectRgn(0, 0, w + 1, h + 1, h, h)
                ctypes.windll.user32.SetWindowRgn(hwnd_of(root), rgn, True)
            except Exception:
                pass

    def draw_mark(c, x, cy, level, count=0, bg=None, rings=None):
        """四种记号：颜色之外各有形状。返回记号宽度。"""
        bg = bg or C["smoke"]
        if level == "need" and count:
            n = str(count)
            bw, bh = max(S(16), f_num.measure(n) + S(10)), S(16)
            y0, y1 = cy - bh // 2, cy + bh // 2
            c.create_oval(x, y0, x + bh, y1, fill=C["need"], outline=C["need"])
            c.create_oval(x + bw - bh, y0, x + bw, y1, fill=C["need"], outline=C["need"])
            c.create_rectangle(x + bh // 2, y0, x + bw - bh // 2, y1, fill=C["need"], outline=C["need"])
            c.create_text(x + bw / 2, cy, text=n, font=f_num, fill=C["dark"])
            return bw
        w = S(12)
        cx = x + w / 2
        if level in ("run", "need"):
            r = S(3.5)
            if rings is not None:
                rings.append((c.create_oval(cx - r, cy - r, cx + r, cy + r, outline=bg), cx, cy))
            c.create_oval(cx - r, cy - r, cx + r, cy + r, fill=C["run"], outline=C["run"])
        elif level == "stuck":
            r = S(6)
            c.create_rectangle(cx - r, cy - r, cx + r, cy + r, outline=C["stuck"], width=max(1, S(1.4)))
            c.create_text(cx, cy, text="!", font=f_num, fill=C["stuck"])
        else:
            r = S(3.5)
            c.create_oval(cx - r, cy - r, cx + r, cy + r, outline=C["quiet"], width=max(1, S(1.4)))
        return w

    def draw_pill():
        vm = app["vm"]
        cv.delete("all")
        app["rings"] = []
        h, cy, x = S(28), S(28) // 2, S(11)
        ps = vm["projects"] if vm else []
        if not ps:
            cv.create_text(x, cy, text="塔台 · 未配置信箱" if vm else "塔台 · 读取中", font=f_txt, fill=C["ink2"], anchor="w")
            x += f_txt.measure("塔台 · 未配置信箱") + S(11)
        allq = all(p["level"] == "quiet" for p in ps)
        for k, p in enumerate(ps):
            if k:
                x += S(6) if allq else S(14)
            lvl = p["level"]
            x += draw_mark(cv, x, cy, lvl, p["count"], rings=app["rings"])
            if allq:
                continue
            x += S(6)
            cv.create_text(x, cy, text=p["label"], font=f_bold, anchor="w", fill=C["need"] if lvl == "need" else C["ink"])
            x += f_bold.measure(p["label"])
            if p["fig"]:
                x += S(6)
                col = {"need": C["need"], "stuck": C["stuck"]}.get(lvl, C["ink3"])
                cv.create_text(x, cy, text=p["fig"], font=f_txt, anchor="w", fill=col)
                x += f_txt.measure(p["fig"])
        w = x + S(11)
        # 一道金边：上淡下浓
        cv.create_line(h // 2, 0, w - h // 2, 0, fill=C["gold_t"])
        cv.create_line(h // 2, h - 1, w - h // 2, h - 1, fill=C["gold_b"])
        cv.create_arc(0, 0, h - 1, h - 1, start=90, extent=180, style="arc", outline=C["gold_t"])
        cv.create_arc(w - h, 0, w - 1, h - 1, start=270, extent=180, style="arc", outline=C["gold_t"])
        app["w"] = w
        cv.config(width=w)
        place_pill()

    def animate():
        """运行中的那一圈光：3 秒一次，界面里唯一常动的东西。"""
        t = (time.time() % 3.0) / 3.0
        for item, cx, cy in app["rings"]:
            try:
                if t < 0.7:
                    k = t / 0.7
                    r = S(3.5) + S(4) * k
                    cv.coords(item, cx - r, cy - r, cx + r, cy + r)
                    cv.itemconfig(item, outline=blend(C["run"], C["smoke"], 0.3 + 0.7 * k))
                else:
                    cv.itemconfig(item, outline=C["smoke"])
            except tk.TclError:
                pass
        root.after(60, animate)

    # ---------- 悬停一瞥 ----------
    def hide_peek(_=None):
        if app["peek_job"]:
            root.after_cancel(app["peek_job"])
            app["peek_job"] = None
        if app["peek"] is not None:
            try:
                app["peek"].destroy()
            except tk.TclError:
                pass
            app["peek"] = None

    def show_peek():
        app["peek_job"] = None
        if app["peek"] is not None or panel_is_open() or app["drag"] or not app["vm"]:
            return
        tip = tk.Toplevel(root)
        tip.overrideredirect(True)
        tip.attributes("-topmost", True)
        tip.configure(bg=C["smoke"])
        box = tk.Frame(tip, bg=C["smoke"], padx=S(12), pady=S(10))
        box.pack()
        for p in app["vm"]["projects"]:
            row = tk.Frame(box, bg=C["smoke"])
            row.pack(fill="x", anchor="w")
            mc = tk.Canvas(row, width=S(26), height=S(18), bg=C["smoke"], highlightthickness=0)
            mc.pack(side="left")
            draw_mark(mc, 0, S(9), p["level"], p["count"])
            st = {"need": "%d 件等你" % p["count"], "run": "运行中 " + p["act"], "stuck": p.get("status", "有人卡住"),
                  "quiet": "静默"}[p["level"]]
            tk.Label(row, text=p["label"], bg=C["smoke"], fg=C["ink"], font=f_bold).pack(side="left", padx=(S(4), S(8)))
            tk.Label(row, text=st, bg=C["smoke"], fg=C["ink2"], font=f_txt).pack(side="left")
            hard = [q for q in p["queue"] if not q["soft"]]
            hint = (hard[0]["from"] + "：" + hard[0]["need"]) if hard else p["hint"]
            if hint:
                tk.Label(box, text=tower.concise(hint, 60), bg=C["smoke"], fg=C["ink3"], font=f_txt, anchor="w",
                         justify="left", wraplength=S(380)).pack(fill="x", padx=(S(30), 0), pady=(0, S(4)))
        tk.Label(box, text="单击展开 · 右键菜单", bg=C["smoke"], fg=C["ink3"], font=F(8)).pack(anchor="w", pady=(S(2), 0))
        tip.update_idletasks()
        x = max(S(8), min(root.winfo_screenwidth() - tip.winfo_reqwidth() - S(8), root.winfo_x()))
        y = root.winfo_y() + S(28) + S(6) if app["dock"] == "top" else root.winfo_y() - tip.winfo_reqheight() - S(6)
        tip.geometry("+%d+%d" % (x, y))
        toolwindow(tip)
        dwm_round(tip)
        app["peek"] = tip

    # ---------- 指挥屏：开和关 ----------
    def panel_xy():
        sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
        w, h = min(S(PANEL_W), sw - S(24)), min(S(PANEL_H), sh - S(110))
        x = int(max(S(12), min(sw - w - S(12), root.winfo_x() + app["w"] / 2 - w / 2)))
        y = root.winfo_y() + S(28) + S(8) if app["dock"] == "top" else root.winfo_y() - h - S(8)
        return w, h, x, max(0, y)

    def panel_is_open():
        if app["panel"] is not None:
            return True
        return bool(app["edge"] and app["edge"].poll() is None)

    def close_panel():
        if app["panel"] is not None:
            app["panel"]["close"]()
        if app["edge"] and app["edge"].poll() is None:
            try:
                app["edge"].terminate()
            except Exception:
                pass
        app["edge"] = None

    def open_panel():
        hide_peek()
        if panel_mode == "web":
            edge = find_edge()
            if edge:
                if not app["url"]:
                    app["url"] = make_server(backend)[1]
                w, h, x, y = panel_xy()
                # Edge 的窗口尺寸和位置都按未缩放像素算
                args = [edge, "--app=" + app["url"](), "--window-size=%d,%d" % (int(w / scale), int(h / scale)),
                        "--window-position=%d,%d" % (int(x / scale), int(y / scale)),
                        "--user-data-dir=" + str(state_dir() / "edge-profile"), "--disable-features=Translate,msEdgeTranslate",
                        "--no-first-run", "--no-default-browser-check", "--disable-sync", "--disable-extensions"]
                try:
                    app["edge"] = subprocess.Popen(args)
                    return
                except Exception:
                    pass
        app["panel"] = tk_panel()  # 版本 B，或者找不到 Edge 时的退路

    def toggle_panel():
        if panel_is_open():
            close_panel()
        else:
            open_panel()

    # ---------- 版本 B：纯 Tk 指挥屏 ----------
    def tk_panel():
        P = {"proj": 0, "msg": None, "to": "hub", "sig": None, "busy": set(), "sending": False, "letter": {}}
        w, h, x, y = panel_xy()
        win = tk.Toplevel(root)
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        win.configure(bg=C["smoke"])
        win.geometry("%dx%d+%d+%d" % (w, h, x, y))
        try:
            win.attributes("-alpha", 0.0)
        except tk.TclError:
            pass
        f_cap, f_body, f_title, f_mono = F(8), F(10), F(12, True), F(8, mono=True)

        outer = tk.Frame(win, bg=C["smoke"], padx=S(14), pady=S(14))
        outer.pack(fill="both", expand=True)
        tk.Frame(win, bg=C["gold_b"], height=1).place(relx=0, rely=1.0, anchor="sw", relwidth=1)
        tk.Frame(win, bg=C["gold_t"], height=1).place(relx=0, rely=0, anchor="nw", relwidth=1)
        head = tk.Frame(outer, bg=C["smoke"])
        head.pack(fill="x")
        cmd = tk.Frame(outer, bg=C["cmd"], padx=S(14), pady=S(10))
        cmd.pack(fill="x", side="bottom")
        body = tk.Frame(outer, bg=C["smoke"])
        body.pack(fill="both", expand=True, pady=S(12))
        body.grid_columnconfigure(0, minsize=S(300))
        body.grid_columnconfigure(1, weight=10, uniform="c")
        body.grid_columnconfigure(2, weight=12, uniform="c")
        body.grid_rowconfigure(0, weight=1)
        left = tk.Frame(body, bg=C["smoke"], width=S(300))
        left.grid(row=0, column=0, sticky="nsew")
        left.pack_propagate(False)
        mid = tk.Frame(body, bg=C["smoke"])
        mid.grid(row=0, column=1, sticky="nsew", padx=S(12))
        right = tk.Frame(body, bg=C["smoke"])
        right.grid(row=0, column=2, sticky="nsew")

        def cap(parent, text, extra="", extra_fg=None, top=0):
            row = tk.Frame(parent, bg=C["smoke"])
            row.pack(fill="x", pady=(top, S(6)))
            tk.Label(row, text=text, bg=C["smoke"], fg=C["ink3"], font=f_cap).pack(side="left")
            if extra:
                tk.Label(row, text=extra, bg=C["smoke"], fg=extra_fg or C["ink2"], font=f_cap).pack(side="left", padx=S(8))
            return row

        def button(parent, text, command, primary=False, bg=None):
            base = bg or (C["need"] if primary else C["btn"])
            over = blend(base, "#ffffff", 0.08) if primary or bg else C["btn_on"]
            b = tk.Label(parent, text=text, bg=base, fg=C["dark"] if primary or bg else C["ink"],
                         font=F(9, primary or bool(bg)), padx=S(12), pady=S(4), cursor="hand2")
            b.enabled = True
            b.bind("<Enter>", lambda e: b.enabled and b.config(bg=over))
            b.bind("<Leave>", lambda e: b.config(bg=base))
            b.bind("<Button-1>", lambda e: b.enabled and command())
            return b

        # 中栏
        cap(mid, "此刻")
        now_lbl = tk.Label(mid, text="", bg=C["well"], fg=C["ink"], font=f_body, anchor="w", justify="left",
                           padx=S(12), pady=S(10), wraplength=S(250))
        now_lbl.pack(fill="x")
        tl_cap = tk.Label(mid, text="脉络", bg=C["smoke"], fg=C["ink3"], font=f_cap, anchor="w")
        tl_cap.pack(fill="x", pady=(S(12), S(6)))
        tl = tk.Text(mid, bg=C["smoke"], fg=C["ink"], font=F(9), relief="flat", wrap="none", width=1, height=1,
                     cursor="arrow", highlightthickness=0, padx=S(4), pady=0, spacing1=S(2), spacing3=S(2))
        tl.pack(fill="both", expand=True)
        tl.tag_config("time", foreground=C["ink3"], font=f_mono)
        tl.tag_config("meta", foreground=C["ink3"], font=F(8), spacing3=S(8))
        tl.tag_config("need", foreground=C["need"])
        tl.tag_config("mine", foreground=C["lamp"])
        tl.tag_config("old", overstrike=True)
        tl.tag_config("cur", background=C["sel"])
        # 右栏
        cap(right, "信")
        reader = tk.Text(right, bg=C["well"], fg=C["ink"], font=f_body, relief="flat", wrap="word", width=1, height=1,
                         highlightthickness=0, padx=S(16), pady=S(14), spacing1=S(2), spacing3=S(6), cursor="arrow")
        reader.pack(fill="both", expand=True)
        reader.tag_config("title", font=f_title, spacing3=S(4))
        reader.tag_config("by", foreground=C["ink3"], font=F(8), spacing3=S(10))
        reader.tag_config("gate", foreground=C["need"], font=F(9), spacing3=S(8))
        reader.tag_config("dim", foreground=C["ink3"])
        # 指令栏
        foot = tk.Frame(cmd, bg=C["cmd"])
        foot.pack(fill="x", side="bottom", pady=(S(6), 0))
        stamp_lbl = tk.Label(foot, text="", bg=C["cmd"], fg="#a2958f", font=F(8))
        stamp_lbl.pack(side="left")
        msg_lbl = tk.Label(foot, text="", bg=C["cmd"], fg=C["ok"], font=F(8))
        msg_lbl.pack(side="right")
        side = tk.Frame(cmd, bg=C["cmd"])
        side.pack(side="right", anchor="s")
        entry = tk.Text(cmd, height=2, bg=C["cmd"], fg=C["ink"], insertbackground=C["ink"], relief="flat",
                        font=f_body, wrap="word", highlightthickness=0, width=1)
        entry.pack(side="left", fill="x", expand=True)
        HOLD = "突发指令：打一句话，直接进信箱"

        def hold_on():
            if not entry.get("1.0", "end").strip() and win.focus_get() is not entry:
                entry.insert("1.0", HOLD)
                entry.config(fg="#9b8f89")
                entry.hold = True

        def hold_off():
            if getattr(entry, "hold", False):
                entry.delete("1.0", "end")
                entry.config(fg=C["ink"])
                entry.hold = False

        def lamp(on):
            col = C["cmd_on"] if on else C["cmd"]
            for wdg in (cmd, foot, side, entry, stamp_lbl, msg_lbl):
                wdg.config(bg=col)

        entry.bind("<FocusIn>", lambda e: (hold_off(), lamp(True)))
        entry.bind("<FocusOut>", lambda e: (lamp(False), hold_on()))
        seg = {}

        def set_to(v):
            P["to"] = v
            for k, b in seg.items():
                b.config(bg=C["btn_on"] if k == v else "#221b19", fg=C["ink"] if k == v else C["ink2"])
            stamp()

        for k, label in (("hub", "只给中枢"), ("all", "全员")):
            b = tk.Label(side, text=label, bg="#221b19", fg=C["ink2"], font=F(9), padx=S(10), pady=S(4), cursor="hand2")
            b.pack(side="left")
            b.bind("<Button-1>", lambda e, v=k: set_to(v))
            seg[k] = b

        def say(text, ok=True):
            msg_lbl.config(text=text, fg=C["ok"] if ok else C["stuck"])
            win.after(6000, lambda: msg_lbl.winfo_exists() and msg_lbl.cget("text") == text and msg_lbl.config(text=""))

        def do_send():
            if P["sending"] or getattr(entry, "hold", False) or backend.read_only:
                return
            text = entry.get("1.0", "end").strip()
            if not text:
                return
            P["sending"] = True  # 冻结：按钮和输入都锁住，等 mailroom 返回
            send_btn.enabled = False
            send_btn.config(text="发出中…")
            entry.config(state="disabled")
            i, to, nonce = P["proj"], P["to"], secrets.token_hex(12)

            def done(r):
                if not win.winfo_exists():
                    return
                P["sending"] = False
                send_btn.enabled = True
                send_btn.config(text="发出")
                entry.config(state="normal")
                if r.get("ok"):
                    entry.delete("1.0", "end")
                    P["msg"] = r.get("posted") or P["msg"]
                say(r.get("msg", ""), r.get("ok", False))
                refresh_now()
            call_async(lambda: backend.send(i, to, text, nonce), done)

        send_btn = button(side, "发出", do_send, bg=C["lamp"])
        send_btn.pack(side="left", padx=(S(8), 0))
        entry.bind("<Control-Return>", lambda e: (do_send(), "break")[1])

        def stamp():
            vm = app["vm"]
            if not vm or not vm["projects"]:
                return
            p = vm["projects"][min(P["proj"], len(vm["projects"]) - 1)]
            who = p["hub"] if P["to"] == "hub" else "全员"
            txt = "以 %s 身份发出 · 本机时间 %s · → %s · 高危动作仍要去执行端窗口当面授权" % (
                vm["human"], datetime.now().strftime("%m-%d %H:%M"), who)
            if backend.read_only:
                txt = "只读模式：这里不能发指令"
            elif not p["human_known"]:
                txt = "%s 还没加入这个信箱，发不出去" % vm["human"]
            stamp_lbl.config(text=txt)

        def show_letter(p, m):
            reader.config(state="normal")
            reader.delete("1.0", "end")
            if m.get("gate"):
                reader.insert("end", "‖ 这封信里有高危动作：这里只能看，授权要去「%s」当面说\n" % m["gate"], "gate")
            if m.get("old"):
                reader.insert("end", "这封信已被 %s 取代，可以跳过\n" % m["old"], "gate")
            if m.get("need"):
                reader.insert("end", "需要你：%s\n" % m["need"], "gate")
            reader.insert("end", m["sub"] + "\n", "title")
            reader.insert("end", "%s · %s → %s · %s 本机时间\n" % (m["id"], m["from"], m["to"], m["t"]), "by")
            key = (P["proj"], m["id"])
            if key in P["letter"]:
                reader.insert("end", P["letter"][key])
            else:
                reader.insert("end", "读取中…", "dim")
                i = P["proj"]

                def got(r):
                    P["letter"][key] = r.get("text", "")
                    if win.winfo_exists() and P["msg"] == m["id"] and P["proj"] == i:
                        show_letter(p, m)
                call_async(lambda: backend.letter(i, m["id"]), got)
            reader.config(state="disabled")

        def resolve(i, it, btn):
            if backend.read_only:
                return
            btn.enabled = False
            btn.config(text="处理中…")
            nonce = secrets.token_hex(12)

            def done(r):
                if win.winfo_exists():
                    say(r.get("msg", ""), r.get("ok", False))
                refresh_now()
            call_async(lambda: backend.resolve(i, it["kind"], it["key"], it["from"], nonce), done)

        def select_msg(mid_):
            P["msg"] = mid_
            P["sig"] = None
            render()

        def render():
            vm = app["vm"]
            if not vm or not vm["projects"] or not win.winfo_exists():
                return
            P["proj"] = min(P["proj"], len(vm["projects"]) - 1)
            p = vm["projects"][P["proj"]]
            if p["timeline"] and not any(m["id"] == P["msg"] for m in p["timeline"]):
                P["msg"] = p["timeline"][0]["id"]
            sig = json.dumps([vm["projects"], P["proj"], P["msg"]], sort_keys=True, ensure_ascii=False)
            stamp()
            if sig == P["sig"]:
                return
            P["sig"] = sig
            # 顶
            for wdg in head.winfo_children():
                wdg.destroy()
            for k, q in enumerate(vm["projects"]):
                on = k == P["proj"]
                bgc = C["btn"] if on else C["smoke"]
                tab = tk.Frame(head, bg=bgc, padx=S(10), pady=S(5), cursor="hand2")
                tab.pack(side="left", padx=(0, S(6)))
                mc = tk.Canvas(tab, width=S(26) if q["count"] else S(12), height=S(18), bg=bgc, highlightthickness=0)
                mc.pack(side="left")
                draw_mark(mc, 0, S(9), q["level"], q["count"], bg=bgc)
                lb = tk.Label(tab, text=q["label"], bg=bgc, fg=C["ink"] if on else C["ink2"], font=F(10, on))
                lb.pack(side="left", padx=(S(6), 0))
                for wdg in (tab, mc, lb):
                    wdg.bind("<Button-1>", lambda e, k=k: (P.update(proj=k, sig=None), render()))
            tk.Label(head, text="项目路线 · 预留", bg=C["smoke"], fg=C["ink3"], font=F(9), padx=S(10)).pack(side="left")
            x_btn = tk.Label(head, text="✕", bg=C["smoke"], fg=C["ink3"], font=F(10), padx=S(8), cursor="hand2")
            x_btn.pack(side="right")
            x_btn.bind("<Button-1>", lambda e: close())
            tk.Label(head, text="活跃端 %s · 每 %d 秒刷新 · %s" % (p["act"], int(refresh_sec), vm["now"]),
                     bg=C["smoke"], fg=C["ink3"], font=F(8)).pack(side="right", padx=S(8))
            # 左：等你 + 成员
            for wdg in left.winfo_children():
                wdg.destroy()
            cap(left, "等你", str(p["count"]) if p["count"] else "", C["need"])
            if not p["queue"]:
                tk.Label(left, text="●  现在没有人在等你。", bg=C["well"], fg=C["ink2"], font=F(9), anchor="w",
                         padx=S(12), pady=S(12)).pack(fill="x")
            for it in p["queue"][:4]:
                card = tk.Frame(left, bg=C["hi"])
                card.pack(fill="x", pady=(0, S(8)))
                tk.Frame(card, bg=C["ink3"] if it["soft"] else C["need"], width=S(3)).pack(side="left", fill="y")
                inner = tk.Frame(card, bg=C["hi"], padx=S(11), pady=S(9))
                inner.pack(side="left", fill="both", expand=True)
                who = tk.Frame(inner, bg=C["hi"])
                who.pack(fill="x")
                tk.Label(who, text=it["from"], bg=C["hi"], fg=C["ink2"], font=F(9, True)).pack(side="left")
                tk.Label(who, text=it["key"], bg=C["hi"], fg=C["ink3"], font=f_mono).pack(side="left", padx=S(6))
                tk.Label(who, text=it["age"], bg=C["hi"], fg=C["ink3"], font=F(8)).pack(side="right")
                tk.Label(inner, text=it["need"], bg=C["hi"], fg=C["ink"], font=f_body, anchor="w", justify="left",
                         wraplength=S(258)).pack(fill="x", pady=(S(4), S(6)))
                if it["gate"]:
                    tk.Label(inner, text="授权仍要去窗口当面给：" + it["gate"], bg=C["hi"], fg=C["need"], font=F(8), anchor="w",
                             justify="left", wraplength=S(258)).pack(fill="x", pady=(0, S(6)))
                if it["soft"]:
                    tk.Label(inner, text="不回也行，默认：" + it["default"], bg=C["hi"], fg=C["ink3"], font=F(8),
                             anchor="w", justify="left", wraplength=S(258)).pack(fill="x", pady=(0, S(6)))
                acts = tk.Frame(inner, bg=C["hi"])
                acts.pack(fill="x")
                if not backend.read_only:
                    b = button(acts, "标记已处理" if it["gate"] else "已处理", lambda: None, primary=not it["soft"])
                    b.bind("<Button-1>", lambda e, it=it, b=b, i=P["proj"]: b.enabled and resolve(i, it, b))
                    b.pack(side="left", padx=(0, S(8)))
                if it["kind"] == "need_human":
                    button(acts, "看信", lambda k=it["key"]: select_msg(k)).pack(side="left")
            if len(p["queue"]) > 4:
                tk.Label(left, text="还有 %d 件，消掉上面的会顶上来" % (len(p["queue"]) - 4), bg=C["smoke"], fg=C["ink3"],
                         font=F(8), anchor="w").pack(fill="x")
            cap(left, "成员", p["act"] + " 活跃", top=S(6))
            for m in p["members"]:
                row = tk.Frame(left, bg=C["smoke"])
                row.pack(fill="x", pady=(0, S(1)))
                mc = tk.Canvas(row, width=S(14), height=S(18), bg=C["smoke"], highlightthickness=0)
                mc.pack(side="left")
                draw_mark(mc, 0, S(9), "quiet" if m["state"] == "paused" else m["state"])
                tk.Label(row, text=m["who"], bg=C["smoke"], fg=C["ink"] if m["state"] != "quiet" else C["ink2"],
                         font=F(9, True)).pack(side="left", padx=(S(6), 0))
                tk.Label(row, text=("暂停 · " if m["state"] == "paused" else "") + m["age"], bg=C["smoke"],
                         fg=C["stuck"] if m["warn"] else C["ink3"], font=F(8)).pack(side="right")
                sub = m["warn"] or (m["focus"] + ("" if not m["stale"] else ""))
                if sub:
                    tk.Label(left, text=tower.concise(sub, 44), bg=C["smoke"], fg=C["stuck"] if m["warn"] else C["ink2"],
                             font=F(8), anchor="w").pack(fill="x", padx=(S(20), 0), pady=(0, S(4)))
            # 中
            now_lbl.config(text=(p["pin"]["subject"] + "\n置顶 · " + p["pin"]["id"]) if p["pin"] else (p["hint"] or "还没有置顶摘要"))
            tl_cap.config(text="脉络   最近 %d 封 / 共 %d 封" % (len(p["timeline"]), p.get("total", 0)))
            tl.config(state="normal")
            tl.delete("1.0", "end")
            for k, m in enumerate(p["timeline"]):
                tag = "m%d" % k
                extra = ("cur",) if m["id"] == P["msg"] else ()
                tl.insert("end", (m["t"][-5:] or "     ") + "  ", ("time", tag) + extra)
                tl.insert("end", m["sub"] + "\n", (tag, "mine" if m["mine"] else "", "old" if m["old"] else "") + extra)
                tl.insert("end", "       %s · %s → %s" % (m["id"], m["from"], m["to"]), ("meta", tag) + extra)
                for cls, text in m["tags"]:
                    tl.insert("end", "  " + text, ("meta", tag, "need" if cls == "need" else "") + extra)
                tl.insert("end", "\n", ("meta", tag) + extra)
                tl.tag_bind(tag, "<Button-1>", lambda e, i=m["id"]: select_msg(i))
            tl.config(state="disabled")
            # 右
            m = next((x for x in p["timeline"] if x["id"] == P["msg"]), None)
            if m:
                show_letter(p, m)
            else:
                reader.config(state="normal")
                reader.delete("1.0", "end")
                reader.insert("end", "这个信箱里还没有信。", "dim")
                reader.config(state="disabled")

        def close():
            app["panel"] = None
            try:
                win.destroy()
            except tk.TclError:
                pass

        def fade(a=0.0):
            if not win.winfo_exists():
                return
            a = min(1.0, a + 0.2)
            try:
                win.attributes("-alpha", a)
            except tk.TclError:
                return
            if a < 1.0:
                win.after(16, lambda: fade(a))

        win.bind("<Escape>", lambda e: close())
        win.update_idletasks()
        toolwindow(win)
        dwm_round(win)
        set_to("hub")
        hold_on()
        render()
        fade()
        return {"render": render, "close": close}

    # ---------- 数据到了 ----------
    def on_vm(vm):
        app["vm"] = vm
        sig = json.dumps([[p["label"], p["level"], p["fig"], p["count"]] for p in vm["projects"]], ensure_ascii=False)
        if sig != app["sig"]:
            app["sig"] = sig
            draw_pill()
        if app["panel"] is not None:
            app["panel"]["render"]()

    def pump():
        try:
            while True:
                cb, r = results.get_nowait()
                try:
                    cb(r)
                except tk.TclError:
                    pass
        except queue.Empty:
            pass
        root.after(120, pump)

    def keep_on_top():
        try:
            root.attributes("-topmost", True)
            root.lift()
        except tk.TclError:
            pass
        root.after(3000, keep_on_top)

    # ---------- 胶囊的鼠标 ----------
    def on_press(e):
        app["drag"] = [e.x_root, e.y_root, root.winfo_x(), root.winfo_y(), False]
        hide_peek()

    def on_motion(e):
        d = app["drag"]
        if not d:
            return
        dx, dy = e.x_root - d[0], e.y_root - d[1]
        if abs(dx) > 4 or abs(dy) > 4:
            d[4] = True
        if d[4]:
            root.geometry("+%d+%d" % (d[2] + dx, d[3] + dy))

    def on_release(e):
        d, app["drag"] = app["drag"], None
        if not d:
            return
        if not d[4]:
            return toggle_panel()
        # 只吸到上边或下边
        app["dock"] = "top" if e.y_root < root.winfo_screenheight() / 2 else "bottom"
        app["xfrac"] = (root.winfo_x() + app["w"] / 2) / max(1, root.winfo_screenwidth())
        place_pill()
        try:
            st_file.write_text(json.dumps({"dock": app["dock"], "xfrac": app["xfrac"]}), encoding="utf-8")
        except OSError:
            pass

    def quit_all():
        close_panel()
        root.destroy()

    def on_menu(e):
        menu = tk.Menu(root, tearoff=0)
        menu.add_command(label="展开 / 收起指挥屏", command=toggle_panel)
        menu.add_command(label="立即刷新", command=refresh_now)
        menu.add_separator()
        menu.add_command(label="退出塔台", command=quit_all)
        menu.tk_popup(e.x_root, e.y_root)

    cv.bind("<ButtonPress-1>", on_press)
    cv.bind("<B1-Motion>", on_motion)
    cv.bind("<ButtonRelease-1>", on_release)
    cv.bind("<Button-3>", on_menu)
    cv.bind("<Enter>", lambda e: app.__setitem__("peek_job", root.after(140, show_peek)))
    cv.bind("<Leave>", hide_peek)

    root.update_idletasks()
    toolwindow(root)
    draw_pill()
    threading.Thread(target=scanner, daemon=True).start()
    pump()
    animate()
    keep_on_top()
    if start_open:
        root.after(600, open_panel)
    root.mainloop()


# ====================================================================
def load_projects(args):
    out = []
    path = Path(args.projects_file) if args.projects_file else HERE / "tower-ui-projects.json"
    if path.is_file():
        for item in json.loads(path.read_text(encoding="utf-8-sig")):
            root = Path(item["root"])
            if not root.is_absolute():
                root = (path.parent / root).resolve()
            out.append({"label": item["label"], "root": str(root), "hub": item.get("hub", ""),
                        "desktop": item.get("desktop", "")})
    for raw in args.project or []:
        parts = raw.split("|")
        out.append({"label": parts[0], "root": parts[1], "hub": parts[2] if len(parts) > 2 else "", "desktop": ""})
    return out


def main():
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--panel", choices=("web", "tk"), default="web")
    ap.add_argument("--project", action="append", help="'名字|信箱路径|中枢代号(可选)'，可重复")
    ap.add_argument("--projects-file")
    ap.add_argument("--human", default="owner")
    ap.add_argument("--read-only", action="store_true")
    ap.add_argument("--refresh-seconds", type=float, default=10.0)
    ap.add_argument("--open", action="store_true", help="启动后直接展开指挥屏")
    ap.add_argument("--serve-only", action="store_true")
    ap.add_argument("--port", type=int, default=0)
    ap.add_argument("--token")
    args = ap.parse_args()
    backend = Backend(load_projects(args), human=args.human, read_only=args.read_only)
    if args.serve_only:
        _, new_url = make_server(backend, args.port, args.token)
        print(new_url(), flush=True)
        while True:
            time.sleep(3600)
    try:
        import tkinter  # noqa: F401
    except ImportError:
        print("这个 Python 没带 tkinter，起不了胶囊。请换一个带 tkinter 的 Python（python.org 安装包默认带），"
              "或加 --serve-only 只用浏览器看指挥屏。", file=sys.stderr)
        sys.exit(2)
    run_tk(backend, args.panel, args.refresh_seconds, start_open=args.open)


if __name__ == "__main__":
    main()
