"""AgentMailroom v3.2.0 — desktop capsule rules (extras/tower_shell.py). Pure logic only: no window, no mailbox, no network.

1. What lights the capsule: blocking, overdue, hall waiting for the owner. Nothing else.
2. Which single state wins when several apply.
3. Click targets, news lines, menu, fullscreen detection, screen memory, restart arguments.
4. Board window: mixed-scale screens, title bar colour follows the page theme.
"""
import json
import re
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for sub in ("scripts", "extras"):
    if str(ROOT / sub) not in sys.path:
        sys.path.insert(0, str(ROOT / sub))

import tower_shell as shell  # noqa: E402

NOW = datetime(2026, 1, 15, 12, 0, tzinfo=timezone.utc)


def iso(minutes):
    return (NOW + timedelta(minutes=minutes)).isoformat()


def project(label, members=(), tasks=(), topics=(), steps=(), **more):
    return dict({"label": label, "root": "/box/" + label, "members": [{"who": w, "st": st, "doing": "读信"} for w, st in members],
                 "tasks": list(tasks), "discuss": {"topics": list(topics)}, "mine_steps": list(steps)}, **more)


def task(ident, tier="blocking", need="选哪个？", **more):
    return dict({"id": ident, "from": "codex", "need": need, "tier": tier, "items": [need], "age_min": 5}, **more)


def view(*projects, **k):
    return shell.capsule_view({"projects": list(projects)}, now=NOW, **k)


def flat(s, px, bold):
    """量字的替身：每个字一样宽。"""
    return len(s) * px * 0.9


class TestCapsuleView(unittest.TestCase):
    def test_only_blocking_overdue_and_hall_light_up(self):
        v = view(project("甲", tasks=[task("a"), task("b", "timed", due=iso(-90)), task("c", "timed", due=iso(20)), task("d", "low")],
                         topics=[{"id": "d-001", "title": "配色", "state": "verdict", "round": 1, "max": 1},
                                 {"id": "d-002", "title": "盲写中", "state": "sealed", "round": 0, "max": 1, "pending": ["x"]},
                                 {"id": "d-003", "title": "都定了", "state": "closed", "round": 1, "max": 1}],
                         steps=[{"key": "s1", "title": "交初稿", "status": "active", "due": iso(-180)},
                                {"key": "s2", "title": "还早", "status": "active", "due": iso(180)}]))
        self.assertEqual([x["id"] for x in v["lit"]], ["a", "s1", "b", "d-001"])      # 卡主线 > 超时（超得久的在前）> 议事厅
        self.assertEqual([x["tag"] for x in v["lit"]], ["卡着主线", "超时 3 小时", "超时 1 小时", "等你定案"])
        self.assertEqual((v["lv"], shell.view_head(v)), ("need", "4 件事等你"))

    def test_overdue_step_waits_for_the_one_before_it(self):
        p = project("甲", steps=[{"key": "s1", "title": "验收", "status": "todo", "due": iso(-60)}])
        self.assertEqual(view(p, held=lambda root: {"s1"})["lit"], [])
        self.assertEqual(len(view(p, held=lambda root: set())["lit"]), 1)

    def test_one_state_wins(self):
        need = project("甲", [("a", "waiting")], [task("t")])
        stuck, run, idle = project("乙", [("b", "stuck")]), project("丙", [("c", "working")]), project("丁", [("d", "idle")])
        lost = dict(project("戊"), error="读不到")
        self.assertEqual(view(need, stuck, run, idle)["lv"], "need")
        self.assertEqual(view(stuck, run, idle)["lv"], "stuck")
        self.assertEqual(view(run, idle)["lv"], "run")
        self.assertEqual(view(idle)["lv"], "quiet")
        self.assertEqual(view()["lv"], "empty")
        self.assertEqual(view(need, broken=True)["lv"], "wire")
        self.assertEqual(view(lost)["lv"], "wire")
        self.assertEqual(shell.capsule_view(None)["lv"], "wait")
        v = view(need, lost)                                  # 只有一个读不到：别的照常报，底下那行说清楚是谁
        self.assertEqual(v["lv"], "need")
        self.assertIn(("戊读不到", True), shell.view_rest(v))

    def test_relay_project_never_counts_as_stuck(self):
        self.assertEqual(view(project("甲", [("a", "stuck")], relay=True))["stuck"], [])

    def test_rest_line_names_the_other_projects(self):
        v = view(project("甲", [("a", "waiting")], [task("t")]), project("乙", [("b", "stuck")]), project("app", [("c", "working")]), project("丁"))
        self.assertEqual(shell.view_rest(v), [("b 卡住了", True), ("app 在干活", False), ("其余歇着", False)])
        self.assertEqual(shell.view_rest(view(project("丁"))), [("都歇着", False)])

    def test_title_is_cut_like_the_board(self):
        self.assertEqual(shell._head_of("塔台：场地定哪一间？大的要提前说"), "场地定哪一间？")
        self.assertEqual(shell._head_of("首页标题用哪句"), "首页标题用哪句")


class TestCapsuleNews(unittest.TestCase):
    def test_only_what_just_appeared_and_only_once(self):
        n, a, b = shell.News(), project("甲", tasks=[task("t1")]), project("甲", tasks=[task("t1"), task("t2")])
        self.assertEqual(n.feed(view(a)), [])                 # 启动时已经在的，不说
        self.assertEqual([x["id"] for x in n.feed(view(b))], ["t2"])
        self.assertEqual(n.feed(view(b)), [])
        self.assertEqual(n.feed(view(b, project("乙", tasks=[task("old")]))), [])      # 刚接入的信箱里本来就有的，不说
        self.assertEqual(n.feed(view(a)), [])
        self.assertEqual(n.feed(view(b)), [])                 # 消失又回来，还是同一件

    def test_lines(self):
        lit = view(project("甲", tasks=[task("t1"), task("t2", "timed", due=iso(-5))],
                           topics=[{"id": "d", "title": "x", "state": "sealed", "round": 0, "max": 2, "pending": []}],
                           steps=[{"key": "s", "title": "y", "status": "active", "due": iso(-1)}]))["lit"]
        self.assertEqual({x["id"]: shell.say_line(x) for x in lit},
                         {"t1": "codex 在等你", "t2": "codex 的事超时了", "s": "路线上有一步超时了", "d": "议事厅交齐了，等你开封"})


class TestCapsuleLayout(unittest.TestCase):
    def test_card_lists_three_and_folds_the_rest(self):
        v = view(project("甲", tasks=[task("t%d" % k) for k in range(5)]))
        for down in (False, True):
            w, h, ops, zones = shell.lay_card(v, down, flat)
            go = [z[5] for z in zones if z[4] == "go"]
            self.assertEqual([z for z in go if z["to"] == "tasks"], [{"to": "tasks"}])
            self.assertEqual(sorted(z["id"] for z in go if z["to"] == "task"), ["t0", "t1", "t2"])
            head = next(z for z in zones if z[4] == "open")
            self.assertAlmostEqual(head[1] + (head[3] if down else 0), h if down else 0)      # 卡头总在贴边的那一头
            self.assertIn("还有 2 件", [o[1] for o in ops if o[0] == "text"])
            self.assertTrue(all(0 <= z[1] and z[1] + z[3] <= h + 0.01 for z in zones))

    def test_dot_says_what_it_must(self):
        words = lambda v, say=None: [o[1] for o in shell.lay_dot(v, say, flat)[2] if o[0] == "text"]  # noqa: E731
        self.assertEqual(words(view(project("甲", tasks=[task("a"), task("b")]))), ["2"])
        self.assertEqual(words(view(project("甲"))), [])
        self.assertEqual(words(view()), ["还没有项目"])
        self.assertEqual(words(view(broken=True)), ["没接上"])
        self.assertEqual(shell.lay_dot(view(), {"text": "codex 在等你", "item": {"to": "task"}}, flat)[3][0][4:], ("say", {"to": "task"}))

    def test_spring_curve(self):
        pts = [shell.ease(k / 40.0) for k in range(41)]
        self.assertEqual((pts[0], pts[-1]), (0.0, 1.0))
        self.assertEqual(pts, sorted(pts))
        self.assertGreater(shell.ease(0.3), 0.6)

    def test_rests_at_the_edge_of_its_own_screen(self):
        second = {"name": "B", "mon": (1920, 0, 4480, 1440), "work": (1920, 0, 4480, 1392), "main": False, "s": 1.5}
        main = {"name": "A", "mon": (0, 0, 1920, 1080), "work": (0, 0, 1920, 1040), "main": True, "s": 1.0}
        self.assertEqual(shell.pick_screen([main, second], "B")["name"], "B")
        self.assertEqual(shell.pick_screen([main], "B")["name"], "A")                       # 那块屏幕拔掉了：先用主屏
        self.assertEqual(shell.rest_at(second, "top", 0.0, 100, 40), (1932, 9))
        self.assertEqual(shell.rest_at(second, "bottom", 1.0, 100, 40), (4368, 1343))      # 不压任务栏，不出右边
        for h in range(39, 460):                                                           # 往上长的时候，贴边那一头一像素都不动
            self.assertEqual(shell.rest_at(second, "bottom", 0.5, 100, h)[1] + h, 1383)

    def test_board_opens_next_to_the_capsule_and_on_screen(self):
        scr = {"work": (1920, 0, 4480, 1392), "s": 1.5}
        for mid in (None, 1950.0, 3200.0, 4470.0):
            for dock in ("top", "bottom"):
                w, h, x, y = shell.board_place((scr, mid, dock), 1180, 760)
                self.assertTrue(1280 <= x and x + w <= 2987 and 0 <= y and y + h <= 928, (mid, dock, w, h, x, y))


def screen(name, x, y, w, h, s, bar=0):
    return {"name": name, "mon": (x, y, x + w, y + h), "work": (x, y, x + w, y + h - bar), "main": (x, y) == (0, 0), "s": s}


class TestMixedScaleScreens(unittest.TestCase):
    """Edge 的 --window-position 按它自己拼的那张屏幕图算，几块屏幕放大倍数不一样时，不能拿真实像素直接除。"""

    def test_map_matches_edge(self):
        a = screen("A", 0, 0, 1920, 1080, 1.0)
        at = lambda *m: shell.edge_map(m)  # noqa: E731
        self.assertEqual(at(a, screen("B", 1920, 200, 2560, 1440, 1.5))["B"], (1920, 200))      # 除出来会是 (1280, 133)，那还在主屏上
        self.assertEqual(at(a, screen("B", -2560, 0, 2560, 1440, 1.5))["B"], (-1707, 0))
        lap = screen("L", 0, 0, 2560, 1600, 1.5)
        self.assertEqual(at(lap, screen("B", 2560, 0, 1920, 1080, 1.0))["B"], (1707, 0))        # 150% 的笔记本右边接 100% 的显示器
        self.assertEqual(at(lap, screen("B", 0, -1600, 2560, 1600, 1.75))["B"], (0, -915))      # 主机实测过的那种：副屏在正上方
        c = at(a, screen("B", 1920, 0, 2560, 1440, 2.0), screen("C", 4480, 0, 1920, 1080, 1.0))
        self.assertEqual((c["B"], c["C"]), ((1920, 0), (3200, 0)))                               # 一块接一块往外拼
        self.assertEqual(at(a, screen("B", 1920, -360, 2560, 1440, 1.0))["B"], (1920, -360))    # 底边对齐
        self.assertEqual(at(), {})

    def test_board_lands_on_the_screen_it_was_asked_for(self):
        sets = [[screen("A", 0, 0, 1920, 1080, 1.0, 40), screen("B", 1920, 0, 2560, 1440, 1.5, 48)],
                [screen("A", 0, 0, 2560, 1600, 1.5, 72), screen("B", 2560, 0, 1920, 1080, 1.0, 40)],
                [screen("A", 0, 0, 2560, 1600, 1.5, 72), screen("B", -3840, 0, 3840, 2160, 2.0, 96)],
                [screen("A", 0, 0, 2560, 1600, 1.5, 72), screen("B", 0, -1600, 2560, 1600, 1.75, 84)]]
        for all_ in sets:
            for m in all_:
                (l, t, r, b), s, (ox, oy) = m["work"], m["s"], shell.edge_map(all_)[m["name"]]
                for mid in (None, l + 30.0, (l + r) / 2.0, r - 30.0):
                    for dock in ("top", "bottom"):
                        w, h, x, y = shell.board_place((m, mid, dock), 1180, 760, all_)
                        # 换回真实像素，应该整个落在要它去的那块屏幕里，不压任务栏
                        L, T = m["mon"][0] + (x - ox) * s, m["mon"][1] + (y - oy) * s
                        self.assertTrue(l <= L and L + w * s <= r and t <= T and T + h * s <= b, (m["name"], mid, dock, w, h, x, y))
                        self.assertTrue(w > 900 and h > 500)


class TestTitleBar(unittest.TestCase):
    def test_look_comes_from_the_page_cookie(self):
        self.assertEqual(shell.look_of("a=1; tower_look=%7B%22theme%22%3A%22light%22%2C%22rs%22%3A15%7D; b=2"), "light")
        for bad in (None, "", "tower_look=", "tower_look=%7B", "tower_look=%5B%5D", "tower_look=%7B%22theme%22%3A%22pink%22%7D", "other=%7B%22theme%22%3A%22dark%22%7D"):
            self.assertEqual(shell.look_of(bad), "")
        self.assertEqual((shell.tone_of("light"), shell.tone_of("dark")), ("light", "dark"))
        self.assertIn(shell.tone_of("auto"), shell.CAP)

    def test_listening_does_not_change_the_request(self):
        class Served:
            def __init__(self, cookie):
                self.headers, self.done = {"Cookie": cookie}, 0

            def do_GET(self):
                self.done += 1
        srv, heard = type("S", (), {"RequestHandlerClass": Served})(), []
        shell.hear_look(srv, heard.append)
        for cookie in ("tower_look=%7B%22theme%22%3A%22dark%22%7D", None):
            h = srv.RequestHandlerClass(cookie)
            h.do_GET()
            self.assertEqual(h.done, 1)
        self.assertEqual(heard, ["dark"])

    @unittest.skipUnless(shell.NT, "Windows only")
    def test_edge_is_started_with_the_page_colour(self):
        class Proc:
            pid = 0

            def poll(self):
                return 0
        ran, keep = [], (shell.subprocess.Popen, shell.base.find_edge, shell.Board.windows, shell.Board._nurse)
        try:
            shell.subprocess.Popen = lambda a, **k: ran.append(a) or Proc()
            shell.base.find_edge, shell.Board.windows, shell.Board._nurse = (lambda: "msedge.exe"), (lambda self: []), (lambda self, *a, **k: None)
            for tone, want in (("light", "214,226,244"), ("dark", "22,27,36")):
                b = shell.Board(lambda: "http://127.0.0.1/", lambda t=tone: t)
                self.assertEqual((b.wears, b.show(1180, 760, 0, 0), b.wears), ("", "started", tone))
                self.assertIn("--install-autogenerated-theme=" + want, ran[-1])
        finally:
            shell.subprocess.Popen, shell.base.find_edge, shell.Board.windows, shell.Board._nurse = keep

    def test_page_top_uses_the_same_colour(self):
        html = (ROOT / "extras" / "tower_ui_v24.html").read_text(encoding="utf-8")
        got = dict(zip(("light", "dark"), re.search(r":root\{--cap:(#\w{6})\}:root\[data-theme=dark\]\{--cap:(#\w{6})\}", html).groups()))
        self.assertEqual(got, {k: "#%02x%02x%02x" % v for k, v in shell.CAP.items()})
        self.assertIn("@media (display-mode:standalone)", html)
        self.assertIn(":root[data-keys] .top::before{background:linear-gradient(var(--cap),", html)               # 往下滚时顶栏那层磨砂也从标题栏的颜色淡下来
        self.assertRegex(html, r'<link rel="icon" href="data:image/svg\+xml,')


class TestPageFixesFromTheHostRun(unittest.TestCase):
    def test_tokens(self):
        html = (ROOT / "extras" / "tower_ui_v24.html").read_text(encoding="utf-8")
        for tok in (".ln-n .bl{flex:none;align-self:center;width:6px;height:6px",                 # 收起的小线有变动，父级线上的蓝点看得见
                    "if(tdBusy.has(id))return;if(ro()){roSay();return;}",                         # 只读时点打勾要说一声
                    "手机上只能看，不能改", "现在是只读，没有写入", '<p class="qr-l num">'):
            self.assertIn(tok, html)


class TestVersion(unittest.TestCase):
    def test_same_number_everywhere(self):
        now = re.search(r'^VERSION = "agent-mailroom (\d+\.\d+\.\d+) ', (ROOT / "scripts" / "mailroom.py").read_text(encoding="utf-8"), re.M)[1]
        for name, words in (("SKILL.md", "# 项目信件室（v%s）"), ("SKILL.md", "## 目录结构（v%s）"), ("QUICKSTART-HUMAN.md", "# 项目信件室 v%s "),
                            ("references/PLAYBOOKS.md", "（Playbooks · v%s）"), ("extras/tower_ui_v24.html", "确认最新 v%s 规矩")):
            self.assertIn(words % now, (ROOT / name).read_text(encoding="utf-8"), name)


class TestPickWeapons(unittest.TestCase):
    """「加一个项目」里逐条挑全局武器库。"""

    def test_picks_are_what_gets_sent(self):
        import tower_ui_v24 as page
        html = (ROOT / "extras" / "tower_ui_v24.html").read_text(encoding="utf-8")
        first = re.search(r"const KD=\[([^\]]+)\]\.map\(k=>'builtin-'\+k\),KM=(\d+),", html)
        ids = ["builtin-" + x for x in re.findall(r"'([^']+)'", first[1])]
        self.assertEqual(sorted(ids), sorted(x["id"] for x in page.BUILTIN_PLAYBOOKS))     # 默认全选：后端加了新的一条，这里也要跟着加
        self.assertLessEqual(len(ids), int(first[2]))
        self.assertIn("kbItems:d.kb?got():[]", html)                                       # 「让 AI 替你建」带的是同一份名单
        src = (ROOT / "extras" / "tower_ui_v24.py").read_text(encoding="utf-8")
        self.assertIn("for gid in raw_seed[:%s]:" % first[2], src)                         # 页面让挑几条，后端就收几条
        self.assertIn("kbItems.slice(0,%s)" % first[2], html)
        self.assertIn("d.kb&&got().length?{seed_gkb:got().map(x=>x.id)}:{}", html)         # 只发挑中的；一条没挑就不发

    def test_every_client_has_a_label(self):
        """内核认得的每一种客户端，页面上都有好看的名字，不会冒出 undefined。"""
        import mailroom
        table = re.search(r"KC=\{([^}]+)\}", (ROOT / "extras" / "tower_ui_v24.html").read_text(encoding="utf-8"))[1]
        names = dict(re.findall(r"'?([a-z-]+)'?:'([^']+)'", table))
        self.assertEqual(set(names), set(mailroom.KB_CLIENTS) - {"all"})
        self.assertEqual(names["dsh"], "DSH")


class TestFullscreen(unittest.TestCase):
    MON, WORK = (0, 0, 1920, 1080), (0, 0, 1920, 1040)

    def hit(self, *wins):
        return shell.covers_screen(self.MON, self.WORK, wins)

    def test_real_fullscreen_only(self):
        full, big = ("Video", 0x96000000, 0, self.MON), ("App", 0x16CF0000 | 0x01000000, 0, (-8, -8, 1928, 1048))
        desk, small = ("Progman", 0x96000000, 0, self.MON), ("Tool", 0x16CF0000, 0, (200, 200, 900, 700))
        self.assertTrue(self.hit(full))
        self.assertTrue(self.hit(small, full, desk))
        self.assertFalse(self.hit(big, desk))
        self.assertFalse(self.hit(big, full, desk))           # 全屏的在后面，前面是最大化的窗口
        self.assertFalse(self.hit(small, desk))
        self.assertFalse(self.hit(desk))
        self.assertFalse(self.hit(("Overlay", 0x96000000, 0x20 | 0x80000, self.MON), desk))      # 鼠标穿透的覆盖层不算
        self.assertFalse(self.hit(("App", 0x17CF0000, 0, (-8, -8, 1928, 1088)), desk))           # 任务栏自动隐藏时的最大化
        self.assertFalse(self.hit(("Video", 0x96000000, 0, (1920, 0, 3840, 1080)), desk))        # 在另一块屏幕上全屏


def page_html():
    return (ROOT / "extras" / "tower_ui_v24.html").read_text(encoding="utf-8")


class TestBadge(unittest.TestCase):
    """窗口图标、网页图标、开场介绍里的标志，是同一枚。"""

    def test_same_drawing_everywhere(self):
        want = [tuple(map(float, p)) for p in shell.BADGE_M]
        html = page_html()
        icon = re.search(r'<link rel="icon" href="data:image/svg\+xml,([^"]+)">', html)[1]
        mark = re.search(r"const MARK='([^']+)'", html)[1]
        for name, svg, q in (("favicon", icon, "'"), ("intro", mark, '"')):
            pts = re.search("points=%s([^%s]+)%s" % (q, q, q), svg)[1].split()
            self.assertEqual([tuple(map(float, p.split(","))) for p in pts], want, name)
            x, y, r = (float(re.search("<circle|%3Ccircle", svg) and re.search(" %s=%s([\\d.]+)%s" % (k, q, q), svg[svg.index("circle"):])[1]) for k in ("cx", "cy", "r"))
            self.assertEqual((x, y, r), shell.BADGE["at"], name)
            for part in ("top", "foot", "ink", "dot"):
                self.assertIn("%06x" % (shell.BADGE[part] & 0xFFFFFF), svg, name)
        self.assertNotIn("#", icon)                    # 网址里的 # 要写成 %23，不然后半截会被截掉

    @unittest.skipUnless(shell.NT, "Windows only")
    def test_every_size_is_drawn_once(self):
        for size in (16, 24, 36, 48, 64):
            icon = shell.badge_hicon(size)
            self.assertTrue(icon, size)
            self.assertEqual(shell.badge_hicon(size), icon)

    @unittest.skipUnless(shell.NT, "Windows only")
    def test_window_wears_it_and_is_left_alone_after(self):
        import ctypes
        from ctypes import wintypes as W
        u = ctypes.WinDLL("user32")
        u.CreateWindowExW.restype = W.HWND
        u.CreateWindowExW.argtypes = [W.DWORD, W.LPCWSTR, W.LPCWSTR, W.DWORD] + [ctypes.c_int] * 4 + [W.HWND, W.HMENU, W.HINSTANCE, W.LPVOID]
        u.DestroyWindow.argtypes = [W.HWND]
        hwnd = u.CreateWindowExW(0, "STATIC", "badge test", 0, 0, 0, 10, 10, None, None, None, None)     # 看不见的小窗口
        self.assertTrue(hwnd)
        try:
            big, small = shell.badge_sizes(hwnd)
            self.assertGreaterEqual(big, 48)
            self.assertGreaterEqual(small, 16)
            self.assertTrue(shell.wear_badge(hwnd))
            self.assertFalse(shell.wear_badge(hwnd))                                                   # 已经戴着就不再动它
        finally:
            u.DestroyWindow(hwnd)


class TestWaiting(unittest.TestCase):
    def test_reading_the_mailbox(self):
        html = page_html()
        for tok in ("function seaKit(N){", "<p>正在读信箱…</p>", "信件比较多，马上就好", "if(!VM&&fails<2)seaOn();else if(SEA)SEA();",
                    "if(!calm.matches)raf=requestAnimationFrame(loop);"):                                # 关掉动效的人看到的是停住的一帧
            self.assertIn(tok, html)
        self.assertRegex(html, r"\.rdg \.rdg-l\{[^}]*animation:rdg-in \.8s 6s ")                          # 过 6 秒才补那一句


class TestIntro(unittest.TestCase):
    def test_only_shows_itself_to_someone_new(self):
        html = page_html()
        self.assertIn("if(one&&!PROJECTS.length&&!S.intro&&!ro())intro(true);", html)
        self.assertIn("if(IN||!VM||VM.lan_view)return;S.intro=1;lookSave();", html)                    # 一出现就记下，手机上不放
        self.assertIn("paper:S.paper,intro:S.intro}", html)
        self.assertEqual(html.count("intro(true)"), 1)

    def test_ways_back_in(self):
        html = page_html()
        for tok in ("row('in','开场介绍','再看一遍')", "in:()=>closeSheet(()=>intro())", 'data-do="intro">看看它怎么用', "fn('开场介绍',"):
            self.assertIn(tok, html)
        dbg = (ROOT / "extras" / "tower_debug.js").read_text(encoding="utf-8")
        for tok in ("btn('replay','1','开场介绍')", "btn('wait','1','正在读信箱（9 秒）')"):
            self.assertIn(tok, dbg)

    def test_the_viewer_is_in_charge(self):
        html = page_html()
        body = html[html.index("function intro(auto){"):html.index("document.addEventListener('keydown',e=>{\n  if(IN)")]
        for tok in ('class="in-skip">跳过', "addEventListener('cancel',e=>{e.preventDefault();end();})", "x==='ArrowRight'||x==='ArrowLeft'", "x===' '",
                    "on=!calm.matches", "addProj(b);end();"):
            self.assertIn(tok, body)
        self.assertNotRegex(body, r"https?://|<img|<video|<audio|import\(")                             # 全是自己画的


class TestDocsUseTheNewNames(unittest.TestCase):
    def test_no_old_buttons(self):
        for name in ("README.md", "QUICKSTART-HUMAN.md", "references/FORMATIONS.md", "HUB_GUIDE.md", "SKILL.md"):
            text = (ROOT / name).read_text(encoding="utf-8")
            for old in ("点「新建项目」", "「新建项目」里选", "选「双核制衡」"):
                self.assertNotIn(old, text, name)
        for name in ("README.md", "QUICKSTART-HUMAN.md", "references/FORMATIONS.md"):
            text = (ROOT / name).read_text(encoding="utf-8")
            for now in ("「加一个项目」", "「新建一个」", "「写细一点」", "「两位核心互相把关」"):
                self.assertIn(now, text, name)
                self.assertIn(now.strip("「」"), page_html())


class TestShellWiring(unittest.TestCase):
    def test_menu(self):
        names = lambda items: [x if x == "-" else x[0] for x in items]  # noqa: E731
        self.assertEqual(names(shell.menu_items(False, False, None, True)), ["打开塔台", "提示音", "藏起胶囊", "更多", "-", "退出塔台"])
        self.assertEqual(names(shell.menu_items(True, True, True, True)), ["打开塔台", "提示音", "关掉「手机上看」", "显示胶囊", "更多", "-", "退出塔台"])
        self.assertEqual(shell.menu_items(False, False, None, False)[3][1], [("全屏时自动藏", "auto_hide", False), ("重启塔台", "restart", False)])

    def test_tray_says_the_same_as_the_capsule(self):
        v = view(project("甲", tasks=[task("a")]))
        self.assertEqual(shell.tray_face(v), ("need", "塔台：1 件事等你"))
        self.assertEqual(shell.tray_face(v, True), ("need", "塔台：1 件事等你（全屏中，先藏着）"))
        self.assertEqual(shell.tray_face(view(broken=True)), ("quiet", "塔台：信箱没接上"))

    def test_state_file_remembers_screen_and_reads_old_files(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "tower-ui-state.json"
            shell.save_shell_ui_state(p, "bottom", 0.7, False, "\\\\.\\DISPLAY2", False)
            self.assertEqual(shell.load_shell_ui_state(p),
                             {"dock": "bottom", "xfrac": 0.7, "pill_hidden": False, "screen": "\\\\.\\DISPLAY2", "auto_hide": False, "look": "auto"})
            shell.save_shell_ui_state(p, "top", 0.5, False, look="light")
            self.assertEqual(shell.load_shell_ui_state(p)["look"], "light")
            p.write_text(json.dumps({"dock": "bottom", "xfrac": 0.2, "pill_hidden": True}), encoding="utf-8")      # 3.1.0 写的
            self.assertEqual(shell.load_shell_ui_state(p), {"dock": "bottom", "xfrac": 0.2, "pill_hidden": True, "screen": "", "auto_hide": True, "look": "auto"})

    def test_restart_keeps_the_options_it_was_started_with(self):
        had, orig = hasattr(sys, "orig_argv"), getattr(sys, "orig_argv", None)
        try:
            sys.orig_argv = ["python", "tower_ui_v24.py", "--debug", "--state-dir", "x"]
            self.assertEqual(shell.restart_args(False), [sys.executable, "tower_ui_v24.py", "--debug", "--state-dir", "x"])
            self.assertEqual(shell.restart_args(True)[-1], "--open")
        finally:
            if had:
                sys.orig_argv = orig
            else:
                del sys.orig_argv

    def test_page_follows_the_capsule(self):
        html = (ROOT / "extras" / "tower_ui_v24.html").read_text(encoding="utf-8")
        for tok in ("if(d.goto)goTo(d.goto)", "async function goTo(g)", "VM.lan_view)return;went=g.n"):
            self.assertIn(tok, html)


if __name__ == "__main__":
    unittest.main()
