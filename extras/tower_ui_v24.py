"""AgentMailroom 塔台 v2.4（fable）：顶部胶囊 + 托盘 + 主板。

启动入口。和同目录的三样东西一起用：
  tower.py      只读扫描器（antigravity 的）。任务四层、成员四态、昵称、路线、成果都由它按 v2.4 协议读出来；
  tower_ui.py   塔台底座：读信箱、三种人类轻写入（消待办、发信、单点留言）、本机去重记录。写信箱只走 scripts/mailroom.py；
  tower_shell.py 外壳：胶囊、托盘图标、主板窗口的开和关。
这个文件在它们上面做四件事：
  1. 页面用 tower_ui_v24.html（深色主板：成员卡、等你区、任务表、路线与成果、信件页）；
  2. 把扫描器的结果整理成页面要的样子（成员六态 = 扫描器四态 + 卡住 + 在等你；项目休眠）；
  3. 多几条只读接口：team（战绩、最近交付、发信节奏、全部信件、路线与成果）、probe（接线体检）；
     多一个不写信箱的动作 open（在本机打开信里挂的附件）；
  4. 「我的待办」存在本机 %LOCALAPPDATA%\\AgentMailroomTower\\tower-v24-todos.json，不进信箱。
  5. v2.5：本机偏好存在同一个目录的 tower-v25-local.json，也不进信箱——
     移出 / 接回 / 接入的信箱（磁盘上的信箱文件夹从不删、不改）、人工接力开关、
     成员卡设置（顺序、爱称、头衔小标、皮肤、大字、收窄、手记额度）、重要信的「已阅」。
     多两个写信箱的动作，都只走内核：在待办卡里直接回一句（发信 + 消待办）、高危待办卡住时由用户手动标成处理过（resolve-human 带备注）。

参数：--project '名字|信箱路径|中枢代号'（可重复）/ --projects-file / --human / --read-only / --serve-only …
另有 --debug（调试盘，强制只读）、--check（命令行接线体检）、--console（保留黑窗口看报错）。
没给 --projects-file 时读同目录 tower-ui-projects.json，再加上 --project 给的。
--state-dir 目录：本机记录（待办、偏好、去重记录、主板窗口的浏览器资料）改存到这个目录，测试和审计用，不碰平时那一份。
用 --projects-file 指定了清单又没给 --state-dir 时，本机记的「移出 / 接入」不并进来，这次运行里的移出 / 接入也不落盘：
指定清单就是指定清单，平时接入过的真信箱不会混进测试。
"""
import json
import os
import secrets
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path, PureWindowsPath
from urllib.parse import parse_qs, urlparse

HERE = Path(__file__).resolve().parent


def has_console():
    if os.name != "nt":
        return True
    import ctypes
    return bool(ctypes.windll.kernel32.GetConsoleWindow())


def fatal(msg):
    """起不来的时候必须让人看见原因：没有黑窗口可以打印，就弹一个系统提示框。"""
    if not has_console():
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, str(msg), "塔台没能启动", 0x10)
    sys.exit(str(msg))


def detach_console():
    """双击启动不留黑窗口。如果是带着黑窗口起来的，就用不带窗口的方式把自己重开一遍，然后让这个黑窗口退出。
    想留着黑窗口看报错，加 --console。--serve-only / --check 本来就是给命令行用的，不动。"""
    if "--console" in sys.argv:
        sys.argv.remove("--console")
        return
    if (os.name != "nt" or os.environ.get("TOWER_DETACHED") or "--serve-only" in sys.argv
            or "--check" in sys.argv or not has_console()):
        return
    exe = Path(sys.executable)
    pyw = exe.with_name("pythonw.exe")
    try:
        subprocess.Popen([str(pyw if pyw.is_file() else exe), str(Path(__file__).resolve())] + sys.argv[1:],
                         env=dict(os.environ, TOWER_DETACHED="1"), close_fds=True,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         creationflags=0x08000000 | 0x00000200)   # CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP
    except OSError:
        return      # 重开不了就算了，带着黑窗口照常跑
    sys.exit(0)


if __name__ == "__main__":
    detach_console()
if not (HERE / "tower_ui.py").is_file() or not (HERE / "tower.py").is_file():
    fatal("塔台文件不全：%s 里应该有 tower.py 和 tower_ui.py。" % HERE)
sys.path.insert(0, str(HERE))
import tower_ui as base  # noqa: E402  同目录的塔台底座
import tower  # noqa: E402            同目录的只读扫描器（v2.4 口径）

TIERS = ("blocking", "timed", "normal", "low")
HTML = HERE / "tower_ui_v24.html"
# 附件里这些类型点一下直接用系统默认程序打开；其余类型（脚本、程序、压缩包…）不运行，只在文件夹里选中它
SAFE_OPEN = {".md", ".txt", ".log", ".json", ".csv", ".tsv", ".yaml", ".yml", ".png", ".jpg", ".jpeg", ".gif", ".webp",
             ".bmp", ".pdf", ".html", ".htm", ".docx", ".xlsx", ".pptx"}
TEXT_OPEN = {".md", ".txt", ".log", ".json", ".csv", ".tsv", ".yaml", ".yml"}


def has_default_app(ext):
    """这台电脑有没有给这个扩展名指定打开程序。问不出来就当有（商店应用登记的图片查看器就问不出可执行文件）。"""
    try:
        import ctypes
        buf = ctypes.create_unicode_buffer(1024)
        size = ctypes.c_ulong(1024)
        hr = ctypes.windll.shlwapi.AssocQueryStringW(0, 2, ext, None, buf, ctypes.byref(size))
        if hr != 0:
            return True
        return os.path.basename(buf.value).lower() != "openwith.exe"
    except Exception:
        return True
DEBUG_JS = HERE / "tower_debug.js"
DEBUG = False   # 用 --debug 启动才开：把调试盘塞进页面，同时强制只读


def ago(mins):
    if mins is None:
        return "没有记录"
    if mins < 1:
        return "刚刚"
    if mins < 60:
        return "%d 分钟前" % round(mins)
    if mins < 60 * 24:
        return "%d 小时前" % round(mins / 60.0)
    return "%d 天前" % round(mins / 1440.0)


def waited(mins):
    if mins is None:
        return ""
    if mins < 1:
        return "刚到"
    if mins < 60:
        return "等了 %d 分钟" % round(mins)
    if mins < 60 * 24:
        return "等了 %d 小时" % round(mins / 60.0)
    return "等了 %d 天" % round(mins / 1440.0)


SKINS = ("plain", "dots", "hand", "blue", "topo")   # 成员卡皮肤：只换底纹和大字的画法，颜色仍然跟状态走
PINNED = False   # 指定清单启动（见文件头）：本机记的移出 / 接入不并进来，这次的改动也不落盘
GATE_NOTE = "用户在塔台手动标记：已当面处理"
# v2.6 提示音的设置项。音色和音量档位的名字要和 tower_shell.py 里的对上
SOUND_TONES = ("rise", "drop", "bell", "file")
SOUND_LEVELS = ("soft", "mid", "loud")
SOUND_ON = {"blocking": True, "gate": True, "timed": False, "important": False, "stuck": False}   # 哪些事会响，和默认值
SOUND_FILE = "tower-sound.wav"


def hhmm(v):
    """「8:05」「08:05」都收，统一成 08:05；不是时间就返回空串。"""
    parts = str(v or "").strip().replace("：", ":").split(":")
    if len(parts) != 2 or not all(x.isdigit() and len(x) <= 2 for x in parts):
        return ""
    h, m = int(parts[0]), int(parts[1])
    return "%02d:%02d" % (h, m) if h < 24 and m < 60 else ""


def sound_prefs(d):
    """把本机文件里读到的提示音设置理成固定的样子：缺的补默认，不认识的丢掉。"""
    d = d if isinstance(d, dict) else {}
    on = d.get("on") if isinstance(d.get("on"), dict) else {}
    q = d.get("quiet") if isinstance(d.get("quiet"), dict) else {}
    f, t = hhmm(q.get("from")), hhmm(q.get("to"))
    return {"mute": bool(d.get("mute")),
            "level": d.get("level") if d.get("level") in SOUND_LEVELS else "soft",
            "tone": d.get("tone") if d.get("tone") in SOUND_TONES else "rise",
            "on": {k: bool(on.get(k, dflt)) for k, dflt in SOUND_ON.items()},
            "quiet": {"from": f, "to": t} if f and t and f != t else {"from": "", "to": ""}}
# 移出的信箱在这次运行里留一个空壳占住下标：页面拿着旧下标也不会读写到别的信箱
OFF_VM = dict(off=True, level="quiet", level24="dormant", fig="", act="0/0", count=0, queue=[], members=[], timeline=[],
              tasks=[], todos=[], aliases={}, pin=None, hint="", status="", total=0, hub="", peers=[], human_known=True,
              error="", working=0)


def norm_root(root):
    return os.path.normcase(os.path.normpath(str(root)))


_sealed_read_quota = base.read_quota


def read_quota24(root, who):
    """封版读法之外多给两样：这份额度是什么时候报的（悬停时显示），和能比先后的时间戳（手记额度让位用）。"""
    q = _sealed_read_quota(root, who)
    if not q:
        return q
    try:
        upd = tower.parse_iso(tower.load_json(Path(root) / "participants" / who / "quota.json").get("updated"))
    except (OSError, ValueError, AttributeError):
        upd = None
    if upd and upd.tzinfo is None:
        upd = upd.replace(tzinfo=timezone.utc)
    q["at"] = upd.astimezone().strftime("%m-%d %H:%M") if upd else ""
    q["ts"] = upd.timestamp() if upd else 0
    return q


base.read_quota = read_quota24


class Backend24(base.Backend):
    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self._todo_path = base.state_dir() / "tower-v24-todos.json"
        self._todo_lock = threading.Lock()
        self._seen_path = base.state_dir() / "tower-v24-seen.json"   # 路线页「上次看过」的那一份，只存在本机
        self._team = {}   # 项目号 -> (时间, 结果)，45 秒内不重读
        # v2.5 本机偏好：一份文件，一把锁。每次改之前先重读（两个塔台同时开着也不互相盖掉）
        self._local_path = base.state_dir() / "tower-v25-local.json"
        self._local_lock = threading.RLock()
        self.chime_hook = None   # 测试时换成假的「响一声」；平时空着，直接用 tower_shell.play_chime
        self._local_refresh()
        self._pj = {"removed": [], "added": []} if PINNED else self._local["projects"]
        self._base_roots = {norm_root(p["root"]) for p in self.projects}
        if not PINNED:
            gone = {norm_root(r["root"]) for r in self._pj["removed"]}
            self.projects[:] = [p for p in self.projects if norm_root(p["root"]) not in gone]
            have = {norm_root(p["root"]) for p in self.projects}
            for a_ in self._pj["added"]:
                key = norm_root(a_["root"])
                if key not in have and key not in gone:
                    self.projects.append({"label": a_["label"], "root": a_["root"], "hub": a_.get("hub", ""), "desktop": ""})
                    have.add(key)

    # ---------- v2.5 本机偏好：读、存 ----------
    def _local_load(self):
        try:
            d = json.loads(self._local_path.read_text(encoding="utf-8"))
            assert isinstance(d, dict)
        except Exception:
            d = {}
        pj = d.get("projects") if isinstance(d.get("projects"), dict) else {}

        def rows(key):
            out = []
            for r in pj.get(key) or []:
                if isinstance(r, dict) and r.get("root") and r.get("label"):
                    out.append({"label": str(r["label"])[:40], "root": str(r["root"]), "hub": str(r.get("hub") or "")[:60],
                                "at": str(r.get("at") or "")[:20]})
            return out

        def table(key):
            return d[key] if isinstance(d.get(key), dict) else {}
        return {"projects": {"removed": rows("removed"), "added": rows("added")},
                "relay": {str(k): True for k, v in table("relay").items() if v},
                "cards": table("cards"), "imp": table("imp"),
                "sound": sound_prefs(d.get("sound")),
                "me": {"name": " ".join(str(table("me").get("name") or "").split())[:16]}}

    def _local_refresh(self):
        """重读磁盘上那一份。_local 是锁里改的工作稿；_shown 是发给页面的那一份，只装读到的和存上的。"""
        self._local = self._local_load()
        self._shown = json.loads(json.dumps(self._local))
        if not PINNED:
            self._pj = self._local["projects"]

    def _local_save(self):
        """返回空串表示存上了，否则是给人看的原因。没存上时工作稿退回已落盘的那一份：
        没落盘的改动不留在内存里，下一次轮询不会把它当真发给页面。"""
        if self.read_only:
            return "只读模式，没有写入"
        try:
            text = json.dumps(self._local, ensure_ascii=False)
            tmp = self._local_path.with_suffix(".tmp")
            tmp.write_text(text, encoding="utf-8")
            os.replace(tmp, self._local_path)
        except OSError as exc:
            self._local = json.loads(json.dumps(self._shown))
            if not PINNED:
                self._pj = self._local["projects"]
            return "没存上：%s" % exc
        self._shown = json.loads(text)
        return ""

    def _subject(self, i, s, letter_id):
        """待办来源信的标题。最近 20 封里有就用现成的，没有就去发信人的 sent 里读那一封的记录。"""
        hit = next((m for m in s["timeline"] if m["id"] == letter_id), None)
        if hit:
            return str(hit.get("subject") or "")[:200]
        sender = letter_id.rpartition("-")[0]
        if not sender or sender not in s["participants"] or any(c in letter_id for c in "/\\:*?\"<>|"):
            return ""
        try:
            d = tower.load_json(Path(self.projects[i]["root"]) / "participants" / sender / "sent" / letter_id / "info.json")
            return str(d.get("subject") or "")[:200]
        except (OSError, ValueError, AttributeError):
            return ""

    def _apply_cards(self, vm, key):
        """成员卡的本机设置：顺序、爱称、头衔小标、皮肤、大字、收窄、手记额度。"""
        c = self._shown["cards"].get(key)
        c = c if isinstance(c, dict) else {}
        per = c.get("m") if isinstance(c.get("m"), dict) else {}
        now = time.time()
        for m in vm["members"]:
            x = per.get(m["who"]) if isinstance(per.get(m["who"]), dict) else {}
            nick = str(x.get("nick") or "")[:12]
            m.update(nick=nick, tag=str(x.get("tag") or "")[:6], skin=x.get("skin") if x.get("skin") in SKINS else "plain",
                     glyph=str(x.get("glyph") or "")[:1], narrow=bool(x.get("narrow")))
            if nick:
                vm["aliases"][m["who"]] = nick      # 爱称只在这台电脑上，盖过成员自己在信箱里取的昵称
            h = x.get("q") if isinstance(x.get("q"), dict) else None
            q = m.get("quota")
            try:
                ts = float(h.get("ts") or 0) if h else 0
                h5 = int(h["h5"]) if h else None
                wk = int(h["wk"]) if h and h.get("wk") is not None else None
            except (TypeError, ValueError, KeyError):
                ts, h5, wk = 0, None, None
            # 手记额度：成员自己报了更新的数字，手记自动让位
            if h5 is not None and ts > float((q or {}).get("ts") or 0):
                m["quota"] = {"label": "5h %d%%" % h5 + (" · 周 %d%%" % wk if wk is not None else ""),
                              "pct": h5 if wk is None else min(h5, wk), "resets": "", "note": "", "by": "你", "hand": True,
                              "stale": now - ts > 4 * 3600, "ts": ts,
                              "at": datetime.fromtimestamp(ts).strftime("%m-%d %H:%M")}
        order = [str(w) for w in c["order"]] if isinstance(c.get("order"), list) else []
        if order:
            pos = {w: k for k, w in enumerate(order)}
            vm["members"].sort(key=lambda m: pos.get(m["who"], len(pos)))    # 稳定排序：没排过的保持原来的先后，跟在后面

    # ---------- 读：扫描器已按 v2.4 协议给出任务分层和成员四态，这里只整理成页面要的样子 ----------
    def _vm(self, i):
        vm = super()._vm(i)
        vm.update(tasks=[], level24="quiet", working=0, todos=[], aliases={})
        s = self._scans.get(i)
        if vm.get("error") or not s:
            return vm
        vm["aliases"] = {str(k): str(v)[:40] for k, v in (s.get("aliases") or {}).items() if v}
        if self._shown["me"]["name"]:
            vm["aliases"][self.human] = self._shown["me"]["name"]   # 用户在设置里填的称呼：这台电脑上一律用它
        key = norm_root(self.projects[i]["root"])
        # v2.6 人工接力：这个项目没人自动查信，全靠用户手动传话，信没读是常态。
        # 所以不拿「满 3 封没读」当卡住，也不拉黄灯；未读数照常给，只是安静地写出来。
        relay = bool(self._shown["relay"].get(key))

        # 1. 任务四层：直接用扫描器的 human_tasks。priority / due 的缺省映射在扫描器里，这里不再自己猜。
        tasks = []
        for h in s.get("human_tasks") or []:
            tier = h.get("tier") if h.get("tier") in TIERS else "blocking"
            due = str(h.get("due") or "")
            tasks.append({
                "id": "%s:%s:%s" % (h["kind"], h["from"], h["key"]),
                "kind": h["kind"], "key": h["key"], "from": h["from"], "need": h["need"],
                "tier": tier, "due": due if tower.parse_iso(due) else "",
                "source": str(h.get("source_letter_id") or ""),
                "sub": self._subject(i, s, str(h.get("source_letter_id") or "")) if h.get("source_letter_id") else "",
                # 去哪回：tower 可以在塔台直接回；window 必须到那个成员的窗口当面（高危的一律 window，扫描器已保证）
                "via": "window" if h.get("gate_owner") else h.get("via") if h.get("via") in ("tower", "window") else "tower",
                "gate": h.get("gate_owner") or "", "default": h.get("default") or "",
                "age_min": h.get("age_min"), "waited": waited(h.get("age_min")),
            })
        tasks.sort(key=lambda t: (TIERS.index(t["tier"]), t["due"] or "9", -(t["age_min"] or 0)))
        vm["tasks"] = tasks
        blocking = [t for t in tasks if t["tier"] == "blocking"]

        # 2. 成员六态。暂停 / 在干活 / 待命 / 空闲这四态听扫描器的：哪些算一次动作（查信心跳、发信、读信、登记焦点）、
        #    暂停怎么解除，口径都在扫描器里（见 docs/v2.4-ui-design/v24-protocol-contract.md）。
        #    卡住和在等你是叠在上面的两层。命中顺序：暂停 > 卡住 > 在等你 > 在干活 > 待命 > 空闲
        rows = {m["who"]: m for m in s["member_rows"]}
        alerts = {} if relay else {a["who"]: a for a in s["unread_alerts"]}     # 扫描器保证暂停成员不进这里
        ask = {}
        for t in blocking:
            ask.setdefault(t["from"], t)
        for m in vm["members"]:
            r = rows.get(m["who"]) or {}
            age = r.get("last_active_min")
            on = str(r.get("focus_on") or "").strip().lower()
            state = r.get("state")
            a = alerts.get(m["who"])
            unread = 0
            doing = base.plain(m.get("focus") or "", 26)
            if state == "paused":
                st, word, why = "paused", "暂停", "打了暂停标记，之后没有新动作"
                unread = int(r.get("paused_unread_count") or 0)
                doing = ("休眠期收到 %d 封，唤醒后再读" % unread) if unread else doing
            elif a:
                st, word = "stuck", "卡住"
                doing = "%d 封没读，最早一封 %s" % (a["count"], ago(a["oldest_min"]))
                why = "%d 封信没读，最早一封是 %s的（满 3 封且超过 10 分钟就算卡住）" % (a["count"], ago(a["oldest_min"]))
            elif m["who"] in ask:
                st, word, why = "waiting", "在等你", "有一件卡线的事在等你拍板"
                doing = tower.concise(ask[m["who"]]["need"], 26)
            elif state == "active":
                st, word = "working", "在干活"
                why = "最近一次动作在 %s，%s" % (ago(age), "登记待命之后又发了信" if on in ("idle", "done")
                                           else "登记的是 " + on if on not in ("", "-") else "没登记待命")
            elif state == "standby":
                st, word, why = "standby", "待命 · 查信开着", "最近一次动作在 %s，登记的是待命" % ago(age)
            elif age is None:
                st, word, why = "idle", "空闲", "信箱里没有 TA 的任何动作记录"
            else:
                st, word, why = "idle", "空闲", "最近一次动作是 %s，超过 20 分钟就算空闲" % ago(age)
            n_un = 0 if state == "paused" else int(r.get("unread_count") or 0)
            if relay:
                if n_un and st in ("idle", "standby"):
                    doing = "%d 封未读 · 人工接力" % n_un
                    why += "；有 %d 封信没读，这个项目开着人工接力，不算卡住" % n_un
                if m.get("state") == "stuck":    # 底座按扫描器的积压标的，人工接力下收回
                    m.update(state=base.MEMBER_STATE.get(state, "quiet"), warn="",
                             kind={"working": "run", "waiting": "need", "paused": "paused"}.get(st, "quiet"))
            m.update(st=st, word=word, why=why, doing=doing, age=ago(age), paused_unread=unread, unread_n=n_un,
                     alias=vm["aliases"].get(m["who"], ""))

        # 3. 项目级：只有卡线的事才算「等你」；暂停成员的积压不算卡住；全员暂停或空闲就是休眠
        sts = [m["st"] for m in vm["members"]]
        vm["working"] = sts.count("working")
        if blocking:
            lvl = "need"
        elif alerts:
            lvl = "stuck"
        elif any(x in ("working", "standby") for x in sts):
            lvl = "run"
        else:
            lvl = "dormant"
        vm["level24"] = lvl
        vm["level"] = "quiet" if lvl == "dormant" else lvl   # 胶囊只认封版的四个词
        vm["count"] = len(blocking)
        if lvl == "need":
            vm["fig"] = "等你"
        elif lvl == "stuck":
            a0 = next(iter(alerts.values()))
            vm["fig"] = "%s 积压 %d 封" % (a0["who"], a0["count"])
        elif lvl == "run":
            vm["fig"] = vm.get("act", "")
        else:
            vm["fig"] = ""
        vm["unread"] = sum(int(r.get("unread_count") or 0) for r in s["member_rows"] if r.get("who") != self.human)
        if relay and vm["unread"]:
            if lvl == "dormant":
                vm["fig"] = "未读 %d" % vm["unread"]          # 胶囊上用最淡的字写，不变色
            if s["unread_alerts"]:                             # 扫描器不知道人工接力，给的还是积压的说法：换掉
                vm["status"] = "未读 %d 封" % vm["unread"]
                vm["hint"] = "人工接力 · %d 封未读" % vm["unread"]

        # 4. 脉络补上附件名和「是不是发给我的」
        by_id = {m["id"]: m for m in s["timeline"]}
        for row in vm["timeline"]:
            m = by_id.get(row["id"]) or {}
            names = []
            for art in m.get("artifacts") or []:
                if isinstance(art, dict) and art.get("path"):
                    names.append(str(art["path"]).replace("\\", "/").rsplit("/", 1)[-1][:80])
            row["arts"] = names[:12]
            row["to_me"] = self.human in (m.get("to") or [])
            row["imp"] = bool(m.get("important"))

        # 5. v2.5 本机偏好和两处低调的提示
        vm["root"] = self.projects[i]["root"]
        vm["relay"] = relay      # 人工接力：全员安静时写「安静」，不写「已休眠」；信没读不算卡住
        seen = self._shown["imp"].get(key)
        vm["imp_seen"] = [str(x) for x in seen][-500:] if isinstance(seen, list) else []
        self._apply_cards(vm, key)
        return vm

    def vm(self, full=False):
        """full=True 给主板页面：下标和 self.projects 一一对应，移出的留一个空壳占位。
        默认给胶囊和托盘：只有还在顶栏的那些（它们不按下标调接口）。"""
        now = datetime.now().astimezone()
        todos = self._todos()
        ps = []
        for i, p in enumerate(self.projects):
            if p.get("off"):
                if full:
                    ps.append(dict(OFF_VM, label=p["label"]))
                continue
            v = self._vm(i)
            v["todos"] = todos["projects"].get(p["root"], [])
            ps.append(v)
        return {"human": self.human, "read_only": self.read_only, "now": now.strftime("%H:%M:%S"),
                "tz": now.strftime("UTC%z"), "projects": ps, "todos_global": todos["global"],
                "removed": [dict(r) for r in self._pj["removed"]], "pinned": PINNED,
                "sound": dict(json.loads(json.dumps(self._shown["sound"])), file=self._sound_file()),
                "me": dict(self._shown["me"])}

    @staticmethod
    def _sound_file():
        try:
            return (base.state_dir() / SOUND_FILE).is_file()
        except OSError:
            return False

    def team(self, i):
        """主板成员卡和信件页用的只读数据，45 秒缓存：每个成员的业绩、最近交付、过去 24 小时
        每小时发信数，以及全部信件的清单（最多 400 封，新的在前）。只读文件，不写任何东西。"""
        hit = self._team.get(i)
        if hit and time.time() - hit[0] < 45:
            return hit[1]
        s = self._scans.get(i) or self._scan(i)
        root = Path(self.projects[i]["root"])
        now = datetime.now(timezone.utc)
        far = datetime.min.replace(tzinfo=timezone.utc)
        letters, act = [], {}
        try:
            for who in s["participants"]:
                for key, d in tower.records(root / "participants" / who / "sent"):
                    if not isinstance(d, dict):
                        continue
                    dt = tower.parse_iso(d.get("sent"))
                    if dt and dt.tzinfo is None:
                        dt = dt.replace(tzinfo=timezone.utc)
                    to = [str(x) for x in d.get("to")] if isinstance(d.get("to"), list) else []
                    names = [str(a.get("path") or "").replace("\\", "/").rsplit("/", 1)[-1][:80]
                             for a in (d.get("artifacts") or []) if isinstance(a, dict) and a.get("path")]
                    letters.append((dt or far, key, {
                        "id": key, "t": dt.astimezone().strftime("%m-%d %H:%M") if dt else "",
                        "from": who, "to": "、".join(to), "sub": str(d.get("subject") or "")[:200],
                        "arts": names[:12], "need": bool(d.get("need_human")), "gate": str(d.get("gate_owner") or ""),
                        "done": len([x for x in (d.get("done") or []) if isinstance(x, str) and x.strip()]),
                        "to_me": self.human in to, "mine": who == self.human, "imp": bool(d.get("important"))}))
                    if dt:
                        hours = (now - dt).total_seconds() / 3600.0
                        if 0 <= hours < 24:
                            act.setdefault(who, [0] * 24)[23 - int(hours)] += 1
        except OSError:
            pass   # 共享盘偶发读失败：有多少给多少

        def order(r):
            tail = r[1].rpartition("-")[2]
            return (r[0], int(tail) if tail.isdigit() else 0)
        letters.sort(key=order, reverse=True)
        members = {}
        for who in s["participants"]:
            if who == self.human:
                continue
            m = self.member(i, who)
            members[who] = {"score": m.get("score"), "waits": m.get("waits") or [],
                            "deliverables": m.get("deliverables") or [], "act": act.get(who, [0] * 24)}
        out = {"ok": True, "members": members, "letters": [r[2] for r in letters[:400]], "total": len(letters),
               "route": self._route(s)}
        self._team[i] = (time.time(), out)
        return out

    def _route(self, s):
        """路线与成果页的数据：中枢写的 roadmap（一句话阶段 + 里程碑）和扫描器聚合的成果账本（send --done、pool-done）。"""
        def local(ts):
            dt = tower.parse_iso(ts) if isinstance(ts, str) else None
            if dt and dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.astimezone().strftime("%m-%d %H:%M") if dt else ""
        rm = s.get("roadmap") if isinstance(s.get("roadmap"), dict) else {}
        # 并行线：大项目的路线不是一条，是几条线同时走。每个里程碑用 track 说自己在哪条线上
        # 小线：一条线可以挂在另一条顶层线下面（parent），还可以说是从上一级线的哪个里程碑分出来的（from）。最多两级
        tracks = [{"key": str(t.get("key") or "")[:40], "title": str(t.get("title") or t.get("key") or "")[:80],
                   "note": str(t.get("note") or "")[:200], "parent": str(t.get("parent") or "")[:40],
                   "from": str(t.get("from") or "")[:40]}
                  for t in rm.get("tracks") or [] if isinstance(t, dict) and t.get("key")]
        stones = []
        for x in rm.get("milestones") or []:
            if not isinstance(x, dict):
                continue
            # 到点有两种写法：能算的时间（页面算倒计时、过期标红），或者一句条件（「开群以前」），后者原样给
            raw = str(x.get("due") or "").strip()
            dt = tower.parse_iso(raw)
            if dt and dt.tzinfo is None:
                dt = dt.astimezone()   # 没带时区的按本机时区
            # 先后：这个里程碑要等哪几个做完才轮到（别的线上的也行）。科技树上画成连线。
            # 内核现在还不写这一栏；写成列表或者用逗号、空格隔开的一串 key 都认，没写就是没有连线
            aft = x.get("after") or []
            if isinstance(aft, str):
                aft = aft.replace(",", " ").replace("，", " ").split()
            aft = [str(k)[:40] for k in aft if k][:12] if isinstance(aft, list) else []
            stones.append({"key": str(x.get("key") or "")[:40], "track": str(x.get("track") or "")[:40], "after": aft,
                           "title": str(x.get("title") or x.get("key") or "")[:120],
                           "status": x.get("status") if x.get("status") in ("todo", "active", "blocked", "done") else "todo",
                           "owner": str(x.get("owner") or "")[:60],   # 可能是成员代号，也可能是一句话（「她当面」）
                           "due": dt.isoformat() if dt else "", "when": "" if dt else raw[:40],
                           "note": str(x.get("note") or "")[:300], "updated": local(x.get("updated"))})
        # 内核已经保证这两栏是干净的；这里再兜一道（文件被手改过也不让页面乱）：
        # 上一级必须是另一条顶层线，否则当顶层线；分叉点必须是上一级线上的里程碑，否则当没写
        tops = {t["key"] for t in tracks if not t["parent"]}
        for t in tracks:
            if t["parent"] and (t["parent"] == t["key"] or t["parent"] not in tops):
                t["parent"] = ""
        tops = {t["key"] for t in tracks if not t["parent"]}
        for t in tracks:
            if t["parent"] not in tops:
                t["parent"] = ""
            if not t["parent"] or not any(m["key"] == t["from"] and m["track"] == t["parent"] for m in stones):
                t["from"] = ""
        outs = []
        for o in s.get("outcomes") or []:
            names = [str(a).replace("\\", "/").rsplit("/", 1)[-1][:80] for a in (o.get("artifacts") or []) if a]
            outs.append({"kind": "pool" if o.get("kind") == "pool_done" else "letter", "by": str(o.get("by") or ""),
                         "t": o.get("at_local") or "", "text": str(o.get("text") or "")[:240],
                         "letter": str(o.get("letter") or ""), "sub": str(o.get("subject") or "")[:200],
                         "key": str(o.get("key") or ""), "result": str(o.get("result") or "")[:240], "arts": names[:12]})
        return {"has": bool(rm), "summary": str(rm.get("summary") or "")[:200], "updated": local(rm.get("updated")),
                "by": str(rm.get("updated_by") or ""), "tracks": tracks, "milestones": stones, "outcomes": outs}

    # ---------- 附件：在本机打开信里挂的文件。不写信箱，只读模式下也能用 ----------
    def artifact(self, i, letter_id, name):
        """信件号 + 文件名 → 本机上的真实文件。返回 (路径, 相对路径)，找不到或不合规返回 (None, 原因)。
        路径只认信箱里那封信自己记的那一条（请求里不带路径），规矩和内核一样：项目相对路径，
        不许带盘符、不许 ..，解析之后必须还在项目目录（信箱的上一级）里面。"""
        if not letter_id or letter_id in (".", "..") or any(c in letter_id for c in "/\\:*?\"<>|"):
            return None, "信件号不对"
        root = Path(self.projects[i]["root"])
        s = self._scans.get(i) or self._scan(i)
        info = None
        for who in s["participants"]:
            f = root / "participants" / who / "sent" / letter_id / "info.json"
            if f.is_file():
                try:
                    info = tower.load_json(f)
                except (OSError, ValueError):
                    return None, "读不到这封信的记录"
                break
        if not isinstance(info, dict):
            return None, "找不到这封信"
        rel = ""
        for a in info.get("artifacts") or []:
            cand = str(a.get("path") or "") if isinstance(a, dict) else ""
            if cand and cand.replace("\\", "/").rsplit("/", 1)[-1][:80] == name:
                rel = cand
                break
        if not rel:
            return None, "这封信里没有这个附件"
        project = root.resolve().parent
        parts = PureWindowsPath(rel)
        if parts.anchor or ".." in parts.parts or ":" in rel:
            return None, "附件路径不合规，没有打开"
        path = project.joinpath(*parts.parts).resolve()
        if project not in path.parents:
            return None, "附件不在项目目录里，没有打开"
        if not path.is_file():
            return None, "文件不在了（可能被挪走或改名）：" + rel
        return path, rel

    def open_artifact(self, i, letter_id, name):
        path, rel = self.artifact(i, letter_id, name)
        if path is None:
            return {"ok": False, "msg": rel}
        if os.name != "nt":
            return {"ok": False, "msg": "只在 Windows 上能直接打开：%s" % path}
        ext = path.suffix.lower()
        try:
            if ext not in SAFE_OPEN:
                subprocess.Popen('explorer /select,"%s"' % path)
                return {"ok": True, "msg": "这类文件不直接运行，已在文件夹里选中 " + path.name}
            if has_default_app(ext):
                os.startfile(str(path))
                return {"ok": True, "msg": "已打开 " + path.name}
            # 这台电脑没给这类文件指定程序：直接 startfile 只会弹系统的「选择打开方式」。文本类改用记事本，其余只选中
            if ext in TEXT_OPEN:
                subprocess.Popen(["notepad.exe", str(path)])
                return {"ok": True, "msg": "已用记事本打开 " + path.name}
            subprocess.Popen('explorer /select,"%s"' % path)
            return {"ok": True, "msg": "这台电脑没有能打开 %s 的程序，已在文件夹里选中 %s" % (ext, path.name)}
        except OSError as exc:
            return {"ok": False, "msg": "打不开：%s" % exc}

    # ---------- 接线体检：主板上每个状态读自信箱哪份记录，多久以前的，对不对得上 ----------
    def probe(self, i):
        """现读一遍信箱，把每个成员的状态拆开给人看：读的是哪个文件、里面写的什么、多久以前、命中哪条判定。
        再把「发了几封 / 还有几封没读」用三种读法各算一遍对账：扫描器（判定状态用）、内核 scorecard（战绩用）、
        直接数文件（这里现算，不经过前两者）。全程只读，不写任何东西。"""
        p = self.projects[i]
        root = Path(p["root"])
        out = {"ok": True, "label": p["label"], "root": str(root), "read_only": self.read_only,
               "at": datetime.now().astimezone().strftime("%H:%M:%S"), "checks": [], "members": [], "gaps": []}

        def check(name, ok, detail):
            out["checks"].append({"name": name, "ok": bool(ok), "detail": detail})

        try:
            info = tower.load_json(root / "format" / "info.json")
        except (OSError, ValueError):
            info = None
        if not isinstance(info, dict):
            check("信箱读得到", False, "找不到 format/info.json：路径不对，或者共享盘没连上")
            out["ok"] = False
            return out
        check("信箱读得到", True, "格式版本 %s" % (info.get("version") or info.get("format") or "?"))
        t0 = time.time()
        vm = self._vm(i)                      # 现扫，不用缓存
        ms = int((time.time() - t0) * 1000)
        s = self._scans.get(i) or {}
        if vm.get("error"):
            check("读一遍信箱", False, vm["error"])
            out["ok"] = False
            return out
        check("读一遍信箱", ms < 4000, "%d 毫秒，%d 封信，%d 个成员%s" % (
            ms, s.get("total_letters", 0), len(vm["members"]), "" if ms < 4000 else "（偏慢，共享盘可能在卡）"))
        if self.read_only:
            check("写入通道", True, "只读启动：页面不会往信箱写任何东西")
        else:
            check("写入通道", base.MAILROOM.is_file(), "消待办、发信都经内核 scripts/mailroom.py" if base.MAILROOM.is_file()
                  else "找不到内核 mailroom.py，页面上的写操作会失败")
        check("你的身份", vm.get("human_known"), ("信箱里有成员 %s" % self.human) if vm.get("human_known")
              else "信箱里没有成员 %s：等你的事和发信都认不出你" % self.human)

        now = datetime.now(timezone.utc)

        def when(dt):
            if dt and dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt

        def sig(label, src, dt, text="", missing="没有记录"):
            dt = when(dt)
            mins = (now - dt).total_seconds() / 60.0 if dt else None
            return {"k": label, "src": src, "v": text or (dt.astimezone().strftime("%m-%d %H:%M") if dt else missing),
                    "age": ago(mins) if dt else "", "lv": "none" if not dt else "ok" if mins <= 20 else "old"}

        def recs(folder):   # 直接数文件用的读法，故意不走 tower.records
            try:
                names = sorted(e.name for e in os.scandir(folder) if e.is_dir() and not e.name.startswith("."))
            except OSError:
                return
            for n in names:
                try:
                    with open(os.path.join(folder, n, "info.json"), encoding="utf-8-sig") as fh:
                        d = json.load(fh)
                except (OSError, ValueError):
                    continue
                if isinstance(d, dict):
                    yield n, d

        people = root / "participants"
        names = [n for n, _ in recs(people)]
        sent, dead, got = {}, set(), {}
        for who in names:
            sent[who] = list(recs(people / who / "sent"))
            got[who] = dict(recs(people / who / "receipts"))
            for key, d in sent[who]:
                dead.update(str(x) for x in (d.get("supersedes") or []))
        raw = {}
        for who in names:
            n = 0
            for frm in names:
                for key, d in sent[frm]:
                    to = set(d.get("to") or []) | {x for x, _ in recs(people / frm / "cc" / key)}
                    if who in to and key not in dead and key not in got[who]:
                        n += 1
            raw[who] = (len(sent[who]), n)

        self._cards.pop(i, None)              # 内核 scorecard 也现算
        rows = {m["who"]: m for m in s.get("member_rows", [])}
        tally_bad = []
        for m in vm["members"]:
            who = m["who"]
            base_dir = people / who

            def j(name):
                try:
                    d = tower.load_json(base_dir / name) if (base_dir / name).is_file() else None
                except (OSError, ValueError):
                    return None
                return d if isinstance(d, dict) else None
            hb, fo, qu = j("heartbeat.json"), j("focus.json"), j("quota.json")
            last = max(sent[who], key=lambda r: str(r[1].get("sent") or ""), default=None)
            reads = [tower.parse_iso(r.get("read")) for r in got[who].values() if r.get("read")]
            reads = [when(x) for x in reads if x]
            sigs = [
                sig("查信心跳", "heartbeat.json", tower.parse_iso((hb or {}).get("last_check")), missing="没有：TA 没开着轮询查信"),
                sig("最近发信", "sent/", tower.parse_iso(last[1].get("sent")) if last else None,
                    text=(last[0] if last else ""), missing="一封都没发过"),
                sig("最近读信", "receipts/", max(reads) if reads else None, missing="一封都没读过"),
                sig("登记焦点", "focus.json", tower.parse_iso((fo or {}).get("updated")),
                    text=("%s · %s" % ((fo or {}).get("on") or "-", tower.concise((fo or {}).get("note") or (fo or {}).get("main") or "", 28))
                          ) if fo else "", missing="没登记过"),
            ]
            if (hb or {}).get("paused"):
                sigs.append(sig("暂停标记", "heartbeat.json", tower.parse_iso(hb.get("paused"))))
            r = rows.get(who) or {}
            card = self.member(i, who).get("score") or None
            scan_pair = (r.get("sent_count"), r.get("unread_count"))
            kern_pair = (card.get("sent"), card.get("unread")) if card else None
            same = scan_pair == raw.get(who) and (kern_pair is None or kern_pair == scan_pair)
            if not same:
                tally_bad.append(who)
            q = m.get("quota")
            if not qu:
                out["gaps"].append("%s 没报额度（没有 quota.json），卡上写「没报」" % who)
            elif q and q.get("stale"):
                out["gaps"].append("%s 的额度是 4 小时以前报的" % who)
            if m["st"] == "idle" and not (hb or {}).get("last_check"):
                out["gaps"].append("%s 从没打过查信心跳：TA 就算在闷头干活，这里也只能显示空闲" % who)
            out["members"].append({
                "who": who, "alias": m.get("alias", ""), "st": m["st"], "word": m["word"].split(" ")[0],
                "why": m.get("why", ""), "signals": sigs,
                "unread": r.get("unread_count") or 0,
                "quota": ("%s（%s 报的）" % (q.get("label") or "", q.get("by") or "?")) if q else "",
                "tally": {"scan": scan_pair, "kernel": kern_pair, "raw": raw.get(who), "ok": same}})
        check("三种读法对账", not tally_bad, "每个成员的发信数、未读数，扫描器 / 内核 scorecard / 直接数文件都一致" if not tally_bad
              else "对不上的成员：%s" % "、".join(tally_bad))
        out["ok"] = all(c["ok"] for c in out["checks"])
        return out

    # ---------- 路线页「上次看过以后变了什么」：每个项目记一份里程碑状态，只存在本机，不进信箱 ----------
    def seen(self, i, op, ms=None):
        root = self.projects[i]["root"]
        with self._todo_lock:
            try:
                d = json.loads(self._seen_path.read_text(encoding="utf-8"))
                assert isinstance(d, dict)
            except Exception:
                d = {}
            if op == "get":
                hit = d.get(root)
                ok = isinstance(hit, dict) and isinstance(hit.get("ms"), dict)
                return {"ok": True, "at": str(hit.get("at") or "") if ok else "", "ms": hit["ms"] if ok else None}
            if self.read_only:
                return {"ok": False, "msg": "只读模式，没有写入"}
            if not isinstance(ms, dict) or len(ms) > 2000:
                return {"ok": False, "msg": "bad snapshot"}
            clean = {str(k)[:40]: str(v)[:12] for k, v in ms.items()}
            d[root] = {"at": datetime.now().astimezone().strftime("%m-%d %H:%M"), "ms": clean}
            try:
                tmp = self._seen_path.with_suffix(".tmp")
                tmp.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
                os.replace(tmp, self._seen_path)
            except OSError as exc:
                return {"ok": False, "msg": "没存上：%s" % exc}
        return {"ok": True}

    # ---------- 我的待办：只存在本机，不进信箱 ----------
    def _todos(self):
        try:
            d = json.loads(self._todo_path.read_text(encoding="utf-8"))
            assert isinstance(d.get("global"), list) and isinstance(d.get("projects"), dict)
            return d
        except Exception:
            return {"global": [], "projects": {}}

    def todo(self, i, op, scope, text="", tid=""):
        if self.read_only:
            return {"ok": False, "msg": "只读模式，没有写入"}
        with self._todo_lock:
            d = self._todos()
            lst = d["global"] if scope == "global" else d["projects"].setdefault(self.projects[i]["root"], [])
            now = datetime.now().astimezone().isoformat(timespec="seconds")
            if op == "add":
                text = " ".join((text or "").split())[:200]
                if not text:
                    return {"ok": False, "msg": "没有内容"}
                if len(lst) >= 200:
                    return {"ok": False, "msg": "这一栏已经有 200 条了，先清掉一些"}
                lst.append({"id": secrets.token_hex(4), "text": text, "done": False, "at": now})
            elif op == "toggle":
                hit = next((x for x in lst if x.get("id") == tid), None)
                if not hit:
                    return {"ok": False, "msg": "这条已经不在了"}
                hit["done"] = not hit.get("done")
                hit["done_at"] = now if hit["done"] else ""
            elif op == "clear":
                lst[:] = [x for x in lst if not x.get("done")]
            else:
                return {"ok": False, "msg": "bad op"}
            try:
                tmp = self._todo_path.with_suffix(".tmp")
                tmp.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
                os.replace(tmp, self._todo_path)
            except OSError as exc:
                return {"ok": False, "msg": "待办没存上：%s" % exc}
            return {"ok": True, "global": d["global"], "project": d["projects"].get(self.projects[i]["root"], [])}

    # ---------- v2.5：移出 / 接回 / 接入信箱，人工接力。只动本机记录和这次运行的清单，磁盘上的信箱文件夹不删不改 ----------
    def proj(self, op, d):
        if self.read_only:
            return {"ok": False, "msg": "只读模式，没有写入"}
        tail = "（这次是指定清单启动的，改动只在这次运行里有效）" if PINNED else ""
        with self._local_lock:
            self._local_refresh()
            pj = self._pj
            if op in ("relay", "remove"):
                try:
                    i = int(d.get("p"))
                    p = self.projects[i]
                    assert i >= 0 and not p.get("off")
                except Exception:
                    return {"ok": False, "msg": "这个信箱已经不在顶栏里了"}
                key = norm_root(p["root"])
                if op == "relay":
                    if d.get("on"):
                        self._local["relay"][key] = True
                    else:
                        self._local["relay"].pop(key, None)
                    err = self._local_save()
                    return {"ok": not err, "msg": err or ("「%s」人工接力已%s" % (
                        p["label"], "打开：信没读不算卡住，全员安静时写「安静」" if d.get("on") else "关闭：信积压照常标卡住，全员安静后写「已休眠」"))}
                if sum(1 for x in self.projects if not x.get("off")) <= 1:
                    return {"ok": False, "msg": "顶栏至少留一个信箱"}
                pj["removed"] = [r for r in pj["removed"] if norm_root(r["root"]) != key]
                pj["removed"].insert(0, {"label": p["label"], "root": p["root"], "hub": p.get("hub", ""),
                                         "at": datetime.now().astimezone().strftime("%m-%d %H:%M")})
                pj["added"] = [a_ for a_ in pj["added"] if norm_root(a_["root"]) != key]
                err = "" if PINNED else self._local_save()
                if err:
                    self._local_refresh()
                    return {"ok": False, "msg": err}
                p["off"] = True
                return {"ok": True, "root": p["root"], "msg": "已移出「%s」。磁盘上的信箱文件夹没动%s" % (p["label"], tail)}
            if op not in ("back", "add"):
                return {"ok": False, "msg": "bad op"}
            root = str(d.get("root") or "").strip().strip('"').strip()
            if not root:
                return {"ok": False, "msg": "还没填路径"}
            key = norm_root(root)
            hit = next((r for r in pj["removed"] if norm_root(r["root"]) == key), None)
            if op == "back" and not hit:
                return {"ok": False, "msg": "这个信箱不在「已移出」里"}
            live = next((k for k, x in enumerate(self.projects) if norm_root(x["root"]) == key), None)
            if live is not None and not self.projects[live].get("off"):
                return {"ok": False, "i": live, "msg": "这个信箱已经在顶栏里了"}
            if hit:
                rec = {"label": hit["label"], "root": hit["root"], "hub": hit.get("hub", "")}
            else:
                label = " ".join(str(d.get("label") or "").split())[:24]
                if not label:
                    return {"ok": False, "msg": "还没填名字"}
                if not Path(root).is_absolute():
                    return {"ok": False, "msg": "路径要写完整（从盘符开始）"}
                rec = {"label": label, "root": str(Path(root)), "hub": " ".join(str(d.get("hub") or "").split())[:60]}
            try:
                info = tower.load_json(Path(rec["root"]) / "format" / "info.json")
            except (OSError, ValueError):
                info = None
            if not isinstance(info, dict):
                return {"ok": False, "msg": ("接不回来：那个文件夹现在读不到（可能挪走了，或者共享盘没连上）：%s" % rec["root"]) if hit
                        else "这个文件夹里没有 format/info.json，看起来不是信箱，没有接入"}
            pj["removed"] = [r for r in pj["removed"] if norm_root(r["root"]) != key]
            if key not in self._base_roots and not any(norm_root(a_["root"]) == key for a_ in pj["added"]):
                pj["added"].append(dict(rec))
            err = "" if PINNED else self._local_save()
            if err:
                self._local_refresh()
                return {"ok": False, "msg": err}
            if live is not None:
                self.projects[live].pop("off", None)
                for cache in (self._scans, self._cards, self._team):
                    cache.pop(live, None)
            else:
                self.projects.append(dict(rec, desktop=""))
                live = len(self.projects) - 1
            return {"ok": True, "i": live, "msg": "%s「%s」，正在重新读一遍%s" % ("已接回" if hit else "已接入", rec["label"], tail)}

    # ---------- v2.5：成员卡设置，只存本机 ----------
    def card(self, i, who, op, d):
        if self.read_only:
            return {"ok": False, "msg": "只读模式，没有写入"}
        s = self._scans.get(i) or self._scan(i)
        with self._local_lock:
            self._local_refresh()
            c = self._local["cards"].setdefault(norm_root(self.projects[i]["root"]), {})
            if not isinstance(c.get("m"), dict):
                c["m"] = {}
            if op == "order":
                order = d.get("order")
                if not isinstance(order, list) or len(order) > 300:
                    return {"ok": False, "msg": "bad order"}
                c["order"] = [str(w)[:60] for w in order]
            else:
                if who == self.human or who not in s["participants"]:
                    return {"ok": False, "msg": "信箱里没有这个成员"}
                if op == "reset":
                    c["m"].pop(who, None)
                elif op == "set":
                    m = c["m"].setdefault(who, {})
                    if "nick" in d:
                        m["nick"] = " ".join(str(d["nick"] or "").split())[:12]
                    if "tag" in d:
                        m["tag"] = " ".join(str(d["tag"] or "").split())[:6]
                    if d.get("skin") in SKINS:
                        m["skin"] = d["skin"]
                    if "glyph" in d:
                        m["glyph"] = str(d["glyph"] or "").strip()[:1]
                    if "narrow" in d:
                        m["narrow"] = bool(d["narrow"])
                elif op == "quota":
                    m = c["m"].setdefault(who, {})
                    if d.get("h5") is None:
                        m.pop("q", None)
                    else:
                        try:
                            h5 = int(d["h5"])
                            wk = int(d["wk"]) if d.get("wk") is not None else None
                            assert 0 <= h5 <= 100 and (wk is None or 0 <= wk <= 100)
                        except Exception:
                            return {"ok": False, "msg": "额度填 0–100 的数"}
                        m["q"] = {"h5": h5, "wk": wk, "ts": time.time()}
                else:
                    return {"ok": False, "msg": "bad op"}
                if who in c["m"] and not any(v for k, v in c["m"][who].items() if not (k == "skin" and v == "plain")):
                    c["m"].pop(who)
            err = self._local_save()
        return {"ok": not err, "msg": err}

    # ---------- v2.5：重要信点过「已阅」，只记在本机，信箱里不留痕 ----------
    def imp_seen(self, i, letter_id):
        if self.read_only:
            return {"ok": False, "msg": "只读模式，没有写入"}
        if not letter_id or any(c in letter_id for c in "/\\:*?\"<>|") or len(letter_id) > 120:
            return {"ok": False, "msg": "信件号不对"}
        with self._local_lock:
            self._local_refresh()
            key = norm_root(self.projects[i]["root"])
            lst = self._local["imp"].setdefault(key, [])
            if not isinstance(lst, list):
                lst = self._local["imp"][key] = []
            if letter_id not in lst:
                lst.append(letter_id)
                del lst[:-500]
            err = self._local_save()
            now = self._local["imp"].get(key)   # 没存上时这里已经退回落盘的那一份
            return {"ok": not err, "msg": err, "seen": [str(x) for x in now] if isinstance(now, list) else []}

    # ---------- v2.6：设置。提示音和称呼，都只记在本机 ----------
    def _chime(self, tone=None, level=None):
        sp = self._shown["sound"]
        tone = tone if tone in SOUND_TONES else sp["tone"]
        level = level if level in SOUND_LEVELS else sp["level"]
        try:
            if self.chime_hook:
                self.chime_hook(tone, level)
            else:
                import tower_shell
                tower_shell.play_chime(tone, level)
        except Exception:
            pass

    def sound(self, op, d):
        """mute 静音开关；set 改音色 / 音量 / 哪些事会响 / 免打扰时段；test 试听；folder 打开放自定义声音的文件夹。
        只读模式下也能改：那时不落盘，只在这次运行里有效。"""
        if op == "test":
            self._chime(d.get("tone"), d.get("level"))
            return {"ok": True, "msg": ""}
        if op == "folder":
            try:
                os.startfile(str(base.state_dir()))
            except Exception as exc:
                return {"ok": False, "msg": "打不开文件夹：%s" % exc}
            return {"ok": True, "msg": "已打开。把你的 .wav 改名为 %s 放进去" % SOUND_FILE}
        new = {}
        if op == "mute":
            new["mute"] = bool(d.get("on"))
        elif op == "set":
            if d.get("level") in SOUND_LEVELS:
                new["level"] = d["level"]
            if d.get("tone") in SOUND_TONES:
                new["tone"] = d["tone"]
            if isinstance(d.get("on"), dict):
                new["on"] = {k: bool(v) for k, v in d["on"].items() if k in SOUND_ON}
            if isinstance(d.get("quiet"), dict):
                f, t = str(d["quiet"].get("from") or "").strip(), str(d["quiet"].get("to") or "").strip()
                if not f and not t:
                    new["quiet"] = {"from": "", "to": ""}
                elif hhmm(f) and hhmm(t) and hhmm(f) != hhmm(t):
                    new["quiet"] = {"from": hhmm(f), "to": hhmm(t)}
                else:
                    return {"ok": False, "msg": "两个时间写成 23:00 这样，而且不能相同；两格都空着是不设"}
            if not new:
                return {"ok": False, "msg": "没有要改的"}
        else:
            return {"ok": False, "msg": "bad op"}

        def apply(sp):
            for k, v in new.items():
                if k == "on":
                    sp["on"].update(v)
                else:
                    sp[k] = v

        with self._local_lock:
            if self.read_only:
                apply(self._local["sound"])
                apply(self._shown["sound"])
                err, tail = "", "（只读模式：只在这次运行里有效）"
            else:
                self._local_refresh()
                apply(self._local["sound"])
                err, tail = self._local_save(), ""
            now = json.loads(json.dumps(self._shown["sound"]))
        if err:
            return {"ok": False, "msg": err, "mute": now["mute"], "sound": now}
        if (op == "mute" and not new["mute"]) or (op == "set" and d.get("play")):
            self._chime()      # 从静音切回来、或者换了音色音量：响一声给人听
        msg = ("提示音已静音" if new["mute"] else "提示音已打开") if op == "mute" else "记下了"
        return {"ok": True, "mute": now["mute"], "sound": now, "msg": msg + tail}

    def me(self, d):
        """用户想被怎么称呼。记在本机；同时写成各信箱里用户自己的昵称（走内核 alias），成员在信里就看得到。
        空着就是不取名字，界面和文档里统称「用户」。"""
        if self.read_only:
            return {"ok": False, "msg": "只读模式，没有写入"}
        name = " ".join(str(d.get("name") or "").split())[:16]
        with self._local_lock:
            self._local_refresh()
            self._local["me"]["name"] = name
            err = self._local_save()
        if err:
            return {"ok": False, "msg": err}
        done, failed = 0, []
        for i, p in enumerate(self.projects):
            if p.get("off"):
                continue
            try:
                s = self._scan(i)
                if self.human not in s["participants"]:
                    continue          # 还没加入的信箱：不替用户加入，只在本机显示这个名字
                ok, _ = self._mailroom(i, ["alias", "--me", self.human] + (["--name", name] if name else ["--clear"]))
            except Exception:
                ok = False
            if ok:
                done += 1
            else:
                failed.append(p["label"])
        msg = "以后叫你「%s」" % (name or "用户")
        if done:
            msg += "，已写进 %d 个信箱" % done
        if failed:
            msg += "；这几个信箱没写上：" + "、".join(failed)
        return {"ok": True, "name": name, "msg": msg}

    # ---------- v2.6：让一位成员休眠（代打 pause），只走内核 ----------
    def pause_of(self, i, who):
        """mailroom.py pause --me <用户的代号> --of <成员> --reason 塔台手动休眠。休眠本身可以重复做，不需要去重号。
        内核还不认 --of（v2.6 之前的版本）时什么都不会执行，这里把原因说成人话。"""
        if self.read_only:
            return {"ok": False, "msg": "只读模式，没有写入"}
        s = self._scan(i)
        if not who or who == self.human or who not in s["participants"]:
            return {"ok": False, "msg": "信箱里没有这个成员"}
        row = next((r for r in s["member_rows"] if r.get("who") == who), None)
        if row and row.get("state") == "paused":
            return {"ok": True, "msg": "%s 已经在休眠了" % who}
        ok, out = self._mailroom(i, ["pause", "--me", self.human, "--of", who, "--reason", PAUSE_REASON])
        self._team.pop(i, None)
        if ok:
            return {"ok": True, "msg": "已让 %s 休眠。TA 自己下次查信或发信时会醒来" % who}
        if "unrecognized arguments" in out or "invalid choice" in out:
            return {"ok": False, "old_kernel": True,
                    "msg": "这一版内核还不会替别人休眠（缺 pause --of），什么都没改。"
                           "可以先到 %s 的窗口让 TA 自己休眠" % who}
        return {"ok": False, "msg": "没休眠成：" + out}

    # ---------- v2.5：两个写信箱的动作，都只走内核 ----------
    def resolve(self, i, kind, key, frm, nonce, note=""):
        """带备注的消待办：高危待办一直没被对方消掉时，用户在塔台手动标成处理过。
        这只是收起待办，不产生授权——执行端只认用户在它窗口里当面说的话。备注写进信箱，留给审计看。"""
        if not note or kind != "need_human":
            return super().resolve(i, kind, key, frm, nonce)

        def execute(rec):
            s = self._scan(i)
            live = [h for h in (s.get("human_tasks") or []) if h["kind"] == kind and h["key"] == key and h["from"] == frm]
            if not live:
                return {"ok": True, "msg": "这件已经不在待办里了"}
            ok, out = self._mailroom(i, ["resolve-human", "--me", self.human, "--id", key, "--note", note])
            return {"ok": ok, "msg": "已标成处理过，信箱里记了一笔「%s」" % note if ok else "没消掉：" + out}
        return self._once(nonce, ["resolve", self.projects[i]["root"], kind, key, frm, note], lambda rec: None, execute)

    def _resolve_again(self, i, kind, key, frm, nonce):
        """消项可以安全重做（先看它还在不在待办里）。同一个去重号上一次的结果是「没消掉」时，
        不拿那次的失败当答案，重做一遍（codex-007 ②）。"""
        with self._lock:
            rec = self._done.get(nonce)
            if rec is not None and rec.get("_state") != "pending" and not rec.get("ok"):
                del self._done[nonce]
        return self.resolve(i, kind, key, frm, nonce)

    def answer(self, i, kind, key, frm, text, nonce):
        """在待办卡里直接回一句：给提问的成员发一封（照单点留言的规矩抄送中枢），发出去了再把这条待办消掉。
        发信和消项各记各的进度：信发出去了、消项没成，同一个去重号再来一次只补消项，不会发第二封。
        要当面处理的待办这里不接。"""
        text = " ".join((text or "").split())
        if not text:
            return {"ok": False, "msg": "还没写回复"}
        if not nonce or len(nonce) > 70:
            return {"ok": False, "msg": "缺少去重号"}
        with self._lock:
            started = nonce in self._done
        if not started:
            # 一次新的回复：发之前重新扫一遍，不信缓存也不信页面。待办必须还在，而且允许在塔台直答。
            # 这个去重号已经有记录的（信发过了，或上次发到一半），按当时那一份接着做，不在这里重新核对。
            if self.read_only:
                return {"ok": False, "msg": "只读模式，没有写入"}
            s = self._scan(i)
            live = next((h for h in (s.get("human_tasks") or [])
                         if h["kind"] == kind and h["key"] == key and h["from"] == frm), None)
            if not live:
                return {"ok": False, "msg": "这条待办已经不在了（可能刚被消掉），没有发出"}
            if live.get("gate_owner") or live.get("via") == "window":
                return {"ok": False, "msg": "这件要到 %s 的窗口当面处理，塔台回不了" % frm}
        lead = ("回 %s：" % key) if kind == "need_human" else "回你挂的等待："
        r = self.send(i, "one", lead + text, nonce, who=frm, cc_hub=True)
        msg = str(r.get("msg"))
        if not r.get("ok") and ("找不到中枢" in msg or (started and "换了内容" in msg)):
            r = self.send(i, "one", lead + text, nonce, who=frm, cc_hub=False)   # 没有中枢可抄送的信箱：只发给提问的人
        if not r.get("ok"):
            return r
        r2 = self._resolve_again(i, kind, key, frm, nonce + ":done")
        if r2.get("ok"):
            return {"ok": True, "posted": r.get("posted"), "msg": "%s，这条待办一起消掉了" % r.get("msg", "已发出")}
        return {"ok": False, "sent": True, "posted": r.get("posted"),
                "msg": "%s；但待办没消掉：%s" % (r.get("msg", "信已发出"), r2.get("msg", ""))}


PAUSE_REASON = "塔台手动休眠"   # 代打休眠时写进信箱的原因，固定文字，不由页面决定


def make_server(backend, port=0, token=None):
    """和 tower_ui.py 同一套回环防护（Host 校验、一次性口令换会话 Cookie、Origin 校验），多 todo / open 两条路由。"""
    fixed = token
    boots = set()
    session = secrets.token_urlsafe(24)

    class H(BaseHTTPRequestHandler):
        server_version = "TowerUI24"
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

        def _project(self, raw):
            i = int(raw)
            assert 0 <= i < len(backend.projects) and not backend.projects[i].get("off")
            return i

        def do_GET(self):
            g = self._guard()
            if not g:
                return
            name, qs = g
            if name == "":
                page = HTML.read_bytes()
                if DEBUG and DEBUG_JS.is_file():
                    page = page.replace(b"</head>", b"<script>\n" + DEBUG_JS.read_bytes() + b"\n</script>\n</head>", 1)
                return self._send(200, page, "text/html; charset=utf-8")
            if name == "state":
                return self._send(200, backend.vm(full=True))
            if name in ("member", "letter", "team", "probe"):
                try:
                    i = self._project(qs.get("p", ["0"])[0])
                except Exception:
                    return self._send(400, {"ok": False, "msg": "bad project", "text": "bad project"})
                if name == "team":
                    return self._send(200, backend.team(i))
                if name == "probe":
                    try:
                        return self._send(200, backend.probe(i))
                    except Exception as exc:   # 体检自己出错也要说人话，不能让页面干等
                        return self._send(200, {"ok": False, "checks": [{"name": "体检", "ok": False, "detail": str(exc)}],
                                                "members": [], "gaps": []})
                if name == "member":
                    return self._send(200, backend.member(i, qs.get("who", [""])[0][:60]))
                return self._send(200, backend.letter(i, qs.get("id", [""])[0][:120]))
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
                assert 0 < n <= 60000
                d = json.loads(self.rfile.read(n).decode("utf-8"))
                assert isinstance(d, dict)
                if name == "proj":   # 接入 / 接回不针对哪个现有项目；移出 / 人工接力自己核对下标
                    op = d.get("op") if d.get("op") in ("relay", "remove", "back", "add") else ""
                    return self._send(200, backend.proj(op, d))
                if name == "sound":  # 提示音和称呼是整个塔台的设置，不针对哪个项目
                    return self._send(200, backend.sound(d.get("op") if d.get("op") in ("mute", "set", "test", "folder") else "", d))
                if name == "me":
                    return self._send(200, backend.me(d))
                i = self._project(d.get("p", 0))
            except Exception:
                return self._send(400, {"ok": False, "msg": "bad request"})
            if name in ("resolve", "answer"):
                kind = d.get("kind")
                if kind not in ("need_human", "wait"):
                    return self._send(400, {"ok": False, "msg": "bad kind"})
                backend._team.pop(i, None)
                key, frm, nonce = str(d.get("key", ""))[:120], str(d.get("from", ""))[:60], str(d.get("nonce", ""))
                if name == "answer":
                    return self._send(200, backend.answer(i, kind, key, frm, str(d.get("text", "")), nonce))
                # 备注不由页面决定：只有「高危待办手动标成处理过」这一种，文字是固定的
                self._send(200, backend.resolve(i, kind, key, frm, nonce, note=GATE_NOTE if d.get("gate") is True else ""))
            elif name == "card":
                op = d.get("op") if d.get("op") in ("set", "quota", "reset", "order") else ""
                self._send(200, backend.card(i, str(d.get("who", ""))[:60], op, d))
            elif name == "imp":
                self._send(200, backend.imp_seen(i, str(d.get("id", ""))[:120]))
            elif name == "pause":
                self._send(200, backend.pause_of(i, str(d.get("who", ""))[:60]))
            elif name == "send":
                backend._team.pop(i, None)
                to = d.get("to") if d.get("to") in ("all", "one") else "hub"
                self._send(200, backend.send(i, to, str(d.get("text", "")), str(d.get("nonce", "")),
                                             who=str(d.get("who", ""))[:60] if to == "one" else "",
                                             cc_hub=d.get("cc_hub") is not False,
                                             urgent=d.get("urgent") is not False))
            elif name == "open":
                self._send(200, backend.open_artifact(i, str(d.get("id", ""))[:120], str(d.get("name", ""))[:80]))
            elif name == "seen":
                self._send(200, backend.seen(i, "set" if d.get("op") == "set" else "get", d.get("ms")))
            elif name == "todo":
                op = d.get("op") if d.get("op") in ("add", "toggle", "clear") else ""
                scope = "global" if d.get("scope") == "global" else "project"
                self._send(200, backend.todo(i, op, scope, str(d.get("text", "")), str(d.get("id", ""))[:20]))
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


def print_check():
    """--check：不起界面，把接线体检打在命令行里。给成员和排查用。只读。"""
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--project", action="append")
    ap.add_argument("--projects-file")
    ap.add_argument("--human", default="owner")
    args, _ = ap.parse_known_args()
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    backend = Backend24(base.load_projects(args), human=args.human, read_only=True)
    bad = 0
    for i, p in enumerate(backend.projects):
        d = backend.probe(i)
        print("== %s  %s" % (p["label"], p["root"]))
        for c in d["checks"]:
            bad += not c["ok"]
            print("  [%s] %s：%s" % ("对" if c["ok"] else "错", c["name"], c["detail"]))
        for m in d["members"]:
            print("  %s → %s    %s" % (m["who"], m["word"], m["why"]))
            for s in m["signals"]:
                print("      %-4s  %-26s %-10s %s" % (s["k"], s["v"], s["age"], s["src"]))
            t = m["tally"]
            print("      对账  扫描器 %s  内核 %s  直接数 %s  %s" % (
                "发%s/未读%s" % t["scan"], ("发%s/未读%s" % tuple(t["kernel"])) if t["kernel"] else "没取到",
                "发%s/未读%s" % tuple(t["raw"]), "一致" if t["ok"] else "对不上"))
        for g in d["gaps"]:
            print("  还没接上：" + g)
    if not backend.projects:
        print("没有配置信箱。用 --project '名字|信箱路径|中枢代号' 或 --projects-file 指定。")
    sys.exit(1 if bad else 0)


def take_state_dir():
    """--state-dir 目录：本机记录改存到那里。指定了清单（--projects-file）又没给它，就是「指定清单启动」。"""
    global PINNED
    given = False
    if "--state-dir" in sys.argv:
        k = sys.argv.index("--state-dir")
        try:
            target = Path(sys.argv[k + 1]).resolve()
            target.mkdir(parents=True, exist_ok=True)
        except (IndexError, OSError) as exc:
            fatal("--state-dir 后面要跟一个能写的目录：%s" % exc)
        del sys.argv[k:k + 2]
        base.state_dir = lambda: target
        given = True
    PINNED = any(a == "--projects-file" or a.startswith("--projects-file=") for a in sys.argv) and not given


def main():
    global DEBUG
    take_state_dir()
    if "--check" in sys.argv:
        sys.argv.remove("--check")
        return print_check()
    if "--debug" in sys.argv:   # 调试盘：页面里用假数据顶替读接口；后端同时强制只读，真信箱一个字都不写
        sys.argv.remove("--debug")
        DEBUG = True
        if "--read-only" not in sys.argv:
            sys.argv.append("--read-only")
    import tower_shell as shell
    shell.SUFFIX = "-debug" if DEBUG else ""
    base.Backend = Backend24
    base.make_server = make_server
    base.run_tk = shell.run_tk      # 胶囊 + 托盘 + 主板窗口管理用 tower_shell.py
    base.PANEL_W, base.PANEL_H = 1180, 760
    if "--serve-only" not in sys.argv:
        try:
            import tkinter  # noqa: F401
        except ImportError:
            fatal("这个 Python 没带 tkinter，起不了顶部胶囊。\n请装 python.org 的 Python 3（默认带 tkinter），"
                  "或者用环境变量 MAILROOM_PYTHON 指到一个带 tkinter 的 python.exe。")
    try:
        base.main()
    except SystemExit:
        raise
    except Exception as exc:
        import traceback
        try:
            (base.state_dir() / "tower-v24-crash.txt").write_text(traceback.format_exc(), encoding="utf-8")
        except OSError:
            pass
        fatal("塔台出错退出了：%s\n详细记录在 %%LOCALAPPDATA%%\\AgentMailroomTower\\tower-v24-crash.txt" % exc)


if __name__ == "__main__":
    main()
