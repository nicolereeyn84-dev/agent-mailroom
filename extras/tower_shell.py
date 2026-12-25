"""塔台 v2.4 外壳 · 候选（fable，2026-12-06）：顶部胶囊 + 托盘图标 + 主板窗口管理。

用户在主机上指出的三处，都在这一层：
  1. 单击胶囊会把已经开着的主板关掉 —— 现在单击只做「打开，或者把已开的叫到前面」，永远不关。
     关主板只有三条路：主板自己的 ×、胶囊右键菜单、托盘右键菜单。
  2. 关掉主板后没有托盘 —— 现在塔台一启动就在托盘里放一个图标，关了主板它还在；
     左键点图标重新打开主板，右键有菜单（打开 / 关闭主板、立即刷新、退出塔台）。
  3. 重复启动 —— 第二次双击不再多出一个胶囊，而是让已经在跑的那个把主板叫出来。

胶囊本身的画法、悬停一瞥、拖动吸边原样照搬同目录 tower_ui.py 的 run_tk（那部分没有问题）。
tower_ui.py 的胶囊代码没动：tower_ui_v24.py 启动时把它的 run_tk 换成这里的，--panel tk 仍走旧的。
纯标准库，托盘用 ctypes 直接调系统接口。
"""
import ctypes
import io
import json
import math
import os
import queue
import struct
import sys
from array import array
import subprocess
import threading
import time
import wave
import webbrowser
from datetime import datetime

import tower
import tower_ui as base

NT = os.name == "nt"
SUFFIX = ""          # 调试启动时由 tower_ui_v24 改成 "-debug"，两种启动互不干扰
TITLE = "塔台"       # 主板页面的标题，找窗口时用
# 胶囊和悬停一瞥的配色：跟主板一套（绿 = 运行中，橙 = 等你，红 = 卡住，米色空心 = 静默）。
# 旧底座 tower_ui.py 里「运行中」是玫红色，放在新主板旁边会被看成出事了，所以这里另起一份，不改旧的。
C = dict(base.C, smoke="#232a33", hi="#2d3642", well="#1c222a", ink="#eef2f5", ink2="#bac4ce", ink3="#8d99a6",
         run="#6dd6a6", need="#f5a95c", stuck="#f47d6e", quiet="#d2c5a4", paused="#a096cc", ok="#6dd6a6",
         gold_t="#3f4a57", gold_b="#333d49", lamp="#6dd6a6", dark="#14211b")
LEVELS = ("need", "stuck", "run", "quiet")
LEVEL_RGB = {"need": (0xf5, 0xa9, 0x5c), "stuck": (0xf4, 0x7d, 0x6e), "run": (0x6d, 0xd6, 0xa6), "quiet": (0xd2, 0xc5, 0xa4)}

if NT:
    from ctypes import wintypes as W

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    LRESULT = ctypes.c_ssize_t
    WNDPROC = ctypes.WINFUNCTYPE(LRESULT, W.HWND, W.UINT, W.WPARAM, W.LPARAM)
    ENUMPROC = ctypes.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)

    class WNDCLASSW(ctypes.Structure):
        _fields_ = [("style", W.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int),
                    ("cbWndExtra", ctypes.c_int), ("hInstance", W.HINSTANCE), ("hIcon", W.HICON),
                    ("hCursor", W.HANDLE), ("hbrBackground", W.HBRUSH), ("lpszMenuName", W.LPCWSTR),
                    ("lpszClassName", W.LPCWSTR)]

    class GUID(ctypes.Structure):
        _fields_ = [("a", W.DWORD), ("b", W.WORD), ("c", W.WORD), ("d", ctypes.c_ubyte * 8)]

    class NOTIFYICONDATAW(ctypes.Structure):
        _fields_ = [("cbSize", W.DWORD), ("hWnd", W.HWND), ("uID", W.UINT), ("uFlags", W.UINT),
                    ("uCallbackMessage", W.UINT), ("hIcon", W.HICON), ("szTip", W.WCHAR * 128),
                    ("dwState", W.DWORD), ("dwStateMask", W.DWORD), ("szInfo", W.WCHAR * 256),
                    ("uVersion", W.UINT), ("szInfoTitle", W.WCHAR * 64), ("dwInfoFlags", W.DWORD),
                    ("guidItem", GUID), ("hBalloonIcon", W.HICON)]

    class ICONINFO(ctypes.Structure):
        _fields_ = [("fIcon", W.BOOL), ("xHotspot", W.DWORD), ("yHotspot", W.DWORD),
                    ("hbmMask", W.HBITMAP), ("hbmColor", W.HBITMAP)]

    class UNICODE_STRING(ctypes.Structure):
        _fields_ = [("Length", W.USHORT), ("MaximumLength", W.USHORT), ("Buffer", ctypes.c_void_p)]

    class BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = [("biSize", W.DWORD), ("biWidth", W.LONG), ("biHeight", W.LONG), ("biPlanes", W.WORD),
                    ("biBitCount", W.WORD), ("biCompression", W.DWORD), ("biSizeImage", W.DWORD),
                    ("biXPelsPerMeter", W.LONG), ("biYPelsPerMeter", W.LONG), ("biClrUsed", W.DWORD),
                    ("biClrImportant", W.DWORD)]

    def _sig(fn, res, *args):
        fn.restype, fn.argtypes = res, list(args)

    _sig(user32.DefWindowProcW, LRESULT, W.HWND, W.UINT, W.WPARAM, W.LPARAM)
    _sig(user32.RegisterClassW, W.ATOM, ctypes.POINTER(WNDCLASSW))
    _sig(user32.CreateWindowExW, W.HWND, W.DWORD, W.LPCWSTR, W.LPCWSTR, W.DWORD, ctypes.c_int, ctypes.c_int,
         ctypes.c_int, ctypes.c_int, W.HWND, W.HMENU, W.HINSTANCE, W.LPVOID)
    _sig(user32.DestroyWindow, W.BOOL, W.HWND)
    _sig(user32.GetMessageW, W.BOOL, ctypes.POINTER(W.MSG), W.HWND, W.UINT, W.UINT)
    _sig(user32.TranslateMessage, W.BOOL, ctypes.POINTER(W.MSG))
    _sig(user32.DispatchMessageW, LRESULT, ctypes.POINTER(W.MSG))
    _sig(user32.PostMessageW, W.BOOL, W.HWND, W.UINT, W.WPARAM, W.LPARAM)
    _sig(user32.PostQuitMessage, None, ctypes.c_int)
    _sig(user32.RegisterWindowMessageW, W.UINT, W.LPCWSTR)
    _sig(user32.FindWindowW, W.HWND, W.LPCWSTR, W.LPCWSTR)
    _sig(user32.CreatePopupMenu, W.HMENU)
    _sig(user32.AppendMenuW, W.BOOL, W.HMENU, W.UINT, ctypes.c_size_t, W.LPCWSTR)
    _sig(user32.SetMenuDefaultItem, W.BOOL, W.HMENU, W.UINT, W.UINT)
    _sig(user32.TrackPopupMenu, W.BOOL, W.HMENU, W.UINT, ctypes.c_int, ctypes.c_int, ctypes.c_int, W.HWND, W.LPVOID)
    _sig(user32.DestroyMenu, W.BOOL, W.HMENU)
    _sig(user32.GetCursorPos, W.BOOL, ctypes.POINTER(W.POINT))
    _sig(user32.SetForegroundWindow, W.BOOL, W.HWND)
    _sig(user32.GetForegroundWindow, W.HWND)
    _sig(user32.BringWindowToTop, W.BOOL, W.HWND)
    _sig(user32.EnumWindows, W.BOOL, ENUMPROC, W.LPARAM)
    _sig(user32.IsWindowVisible, W.BOOL, W.HWND)
    _sig(user32.IsIconic, W.BOOL, W.HWND)
    _sig(user32.ShowWindow, W.BOOL, W.HWND, ctypes.c_int)
    _sig(user32.GetWindow, W.HWND, W.HWND, W.UINT)
    _sig(user32.GetClassNameW, ctypes.c_int, W.HWND, W.LPWSTR, ctypes.c_int)
    _sig(user32.GetWindowTextW, ctypes.c_int, W.HWND, W.LPWSTR, ctypes.c_int)
    _sig(user32.GetWindowThreadProcessId, W.DWORD, W.HWND, ctypes.POINTER(W.DWORD))
    _sig(user32.GetSystemMetrics, ctypes.c_int, ctypes.c_int)
    _sig(user32.GetDC, W.HDC, W.HWND)
    _sig(user32.ReleaseDC, ctypes.c_int, W.HWND, W.HDC)
    _sig(user32.CreateIconIndirect, W.HICON, ctypes.POINTER(ICONINFO))
    _sig(user32.DestroyIcon, W.BOOL, W.HICON)
    _sig(user32.keybd_event, None, ctypes.c_ubyte, ctypes.c_ubyte, W.DWORD, ctypes.c_size_t)
    _sig(kernel32.GetModuleHandleW, W.HMODULE, W.LPCWSTR)
    _sig(kernel32.CreateMutexW, W.HANDLE, W.LPVOID, W.BOOL, W.LPCWSTR)
    _sig(kernel32.OpenProcess, W.HANDLE, W.DWORD, W.BOOL, W.DWORD)
    _sig(kernel32.QueryFullProcessImageNameW, W.BOOL, W.HANDLE, W.DWORD, W.LPWSTR, ctypes.POINTER(W.DWORD))
    _sig(kernel32.CloseHandle, W.BOOL, W.HANDLE)
    _sig(kernel32.WaitForSingleObject, W.DWORD, W.HANDLE, W.DWORD)
    _sig(kernel32.TerminateProcess, W.BOOL, W.HANDLE, W.UINT)
    _sig(kernel32.LocalFree, ctypes.c_void_p, ctypes.c_void_p)
    _sig(shell32.CommandLineToArgvW, ctypes.POINTER(W.LPWSTR), W.LPCWSTR, ctypes.POINTER(ctypes.c_int))
    try:
        ntdll = ctypes.WinDLL("ntdll")
        _sig(ntdll.NtQueryInformationProcess, ctypes.c_long, W.HANDLE, ctypes.c_int, ctypes.c_void_p, W.ULONG,
             ctypes.POINTER(W.ULONG))
    except Exception:
        ntdll = None
    _sig(gdi32.CreateDIBSection, W.HBITMAP, W.HDC, ctypes.POINTER(BITMAPINFOHEADER), W.UINT,
         ctypes.POINTER(ctypes.c_void_p), W.HANDLE, W.DWORD)
    _sig(gdi32.CreateBitmap, W.HBITMAP, ctypes.c_int, ctypes.c_int, W.UINT, W.UINT, W.LPVOID)
    _sig(gdi32.DeleteObject, W.BOOL, W.HANDLE)
    _sig(shell32.Shell_NotifyIconW, W.BOOL, W.DWORD, ctypes.POINTER(NOTIFYICONDATAW))

WM_DESTROY, WM_CLOSE, WM_NULL, WM_CONTEXTMENU = 0x0002, 0x0010, 0x0000, 0x007B
WM_LBUTTONUP, WM_LBUTTONDBLCLK, WM_RBUTTONUP = 0x0202, 0x0203, 0x0205
WM_TRAY, WM_SYNC, WM_OPEN, WM_QUIT_REQ = 0x8001, 0x8002, 0x8003, 0x8004   # WM_APP + n


def tray_class():
    return "AgentMailroomTower24Tray" + SUFFIX


# ====================================================================
# 图标：深色圆底上一颗状态色的点（静默是空心圈）。纯算出来的，不带图片文件。
# ====================================================================
def icon_pixels(level, size):
    """size×size 的 BGRA 字节，自上而下，直通透明度。每个像素取 4×4 个子点抗锯齿。"""
    col = LEVEL_RGB.get(level, LEVEL_RGB["quiet"])
    c0 = (size - 1) / 2.0
    R = size * 0.485
    rim = max(1.0, size * 0.07)
    r = size * (0.27 if level == "need" else 0.21)
    ring = max(1.2, size * 0.085)
    bg, edge = (0x23, 0x2a, 0x33), (0x6b, 0x78, 0x88)
    out = bytearray(size * size * 4)
    n = 4
    for y in range(size):
        for x in range(size):
            acc, hit = [0, 0, 0], 0
            for sy in range(n):
                for sx in range(n):
                    dx, dy = x + (sx + 0.5) / n - 0.5 - c0, y + (sy + 0.5) / n - 0.5 - c0
                    d = (dx * dx + dy * dy) ** 0.5
                    if d > R:
                        continue
                    if level == "quiet":
                        p = col if r - ring <= d <= r else (edge if d > R - rim else bg)
                    else:
                        p = col if d <= r else (edge if d > R - rim else bg)
                    hit += 1
                    acc[0] += p[0]
                    acc[1] += p[1]
                    acc[2] += p[2]
            if hit:
                k = (y * size + x) * 4
                out[k], out[k + 1], out[k + 2] = acc[2] // hit, acc[1] // hit, acc[0] // hit
                out[k + 3] = 255 * hit // (n * n)
    return bytes(out)


def make_hicon(level, size):
    px = icon_pixels(level, size)
    bmi = BITMAPINFOHEADER(ctypes.sizeof(BITMAPINFOHEADER), size, -size, 1, 32, 0, 0, 0, 0, 0, 0)
    bits = ctypes.c_void_p()
    hdc = user32.GetDC(None)
    color = gdi32.CreateDIBSection(hdc, ctypes.byref(bmi), 0, ctypes.byref(bits), None, 0)
    user32.ReleaseDC(None, hdc)
    if not color:
        return None
    ctypes.memmove(bits, px, len(px))
    mask_bits = bytes(((size + 15) // 16) * 2 * size)
    mask = gdi32.CreateBitmap(size, size, 1, 1, mask_bits)
    info = ICONINFO(True, 0, 0, mask, color)
    icon = user32.CreateIconIndirect(ctypes.byref(info))
    gdi32.DeleteObject(color)
    gdi32.DeleteObject(mask)
    return icon


# ====================================================================
# 托盘
# ====================================================================
class Tray:
    """托盘图标，自己一条线程、自己的消息循环。on_event 在托盘线程里被调，只该做「往队列里放一句话」这种事。"""

    def __init__(self, on_event, is_open, is_muted=None, is_pill_hidden=None):
        self.on_event, self.is_open, self.is_muted = on_event, is_open, is_muted
        self.is_pill_hidden = is_pill_hidden
        self.hwnd = None
        self.ok = False
        self._ready = threading.Event()
        self._lock = threading.Lock()
        self._want = ("quiet", TITLE)
        self._shown = None
        self._icons = {}
        self._thread = None

    def start(self):
        if not NT:
            return False
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        self._ready.wait(5)
        return self.ok

    def set(self, level, tip):
        with self._lock:
            self._want = (level if level in LEVELS else "quiet", tip[:120])
        if self.hwnd:
            user32.PostMessageW(self.hwnd, WM_SYNC, 0, 0)

    def stop(self):
        if self.hwnd:
            user32.PostMessageW(self.hwnd, WM_CLOSE, 0, 0)
        if self._thread and self._thread is not threading.current_thread():
            self._thread.join(2)

    # ---- 以下都在托盘线程里 ----
    def _data(self, flags):
        with self._lock:
            level, tip = self._want
        d = NOTIFYICONDATAW()
        d.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        d.hWnd, d.uID, d.uFlags, d.uCallbackMessage = self.hwnd, 1, flags, WM_TRAY
        if level not in self._icons:
            self._icons[level] = make_hicon(level, max(16, user32.GetSystemMetrics(49)))   # SM_CXSMICON
        d.hIcon = self._icons[level]
        d.szTip = tip
        return d, (level, tip)

    def _add(self):
        d, key = self._data(1 | 2 | 4)   # NIF_MESSAGE | NIF_ICON | NIF_TIP
        self.ok = bool(shell32.Shell_NotifyIconW(0, ctypes.byref(d)))   # NIM_ADD
        self._shown = key if self.ok else None

    def _sync(self):
        d, key = self._data(2 | 4)
        if key != self._shown and shell32.Shell_NotifyIconW(1, ctypes.byref(d)):   # NIM_MODIFY
            self._shown = key

    def _menu(self):
        opened = False
        try:
            opened = bool(self.is_open())
        except Exception:
            pass
        m = user32.CreatePopupMenu()
        user32.AppendMenuW(m, 0, 1, "打开主板" if not opened else "把主板叫到前面")
        user32.AppendMenuW(m, 0 if opened else 1, 2, "关闭主板")      # 1 = MF_GRAYED
        user32.AppendMenuW(m, 0, 3, "立即刷新")
        if self.is_pill_hidden:
            hidden = False
            try:
                hidden = bool(self.is_pill_hidden())
            except Exception:
                pass
            user32.AppendMenuW(m, 0, 6, "显示悬浮胶囊" if hidden else "隐藏悬浮胶囊")
        if self.is_muted:
            muted = False
            try:
                muted = bool(self.is_muted())
            except Exception:
                pass
            user32.AppendMenuW(m, 0, 4, "打开提示音" if muted else "提示音静音")
        user32.AppendMenuW(m, 0, 5, "重启塔台")
        user32.AppendMenuW(m, 0x800, 0, None)                          # MF_SEPARATOR
        user32.AppendMenuW(m, 0, 9, "退出塔台")
        user32.SetMenuDefaultItem(m, 1, 0)
        pt = W.POINT()
        user32.GetCursorPos(ctypes.byref(pt))
        user32.SetForegroundWindow(self.hwnd)   # 不这样做，点菜单外面菜单不会消失
        cmd = user32.TrackPopupMenu(m, 0x100 | 0x80 | 0x2 | 0x20, pt.x, pt.y, 0, self.hwnd, None)
        user32.PostMessageW(self.hwnd, WM_NULL, 0, 0)
        user32.DestroyMenu(m)
        name = {1: "open", 2: "close", 3: "refresh", 4: "mute", 5: "restart", 6: "toggle_pill", 9: "quit"}.get(cmd)
        if name:
            self.on_event(name)

    def _proc(self, hwnd, msg, wp, lp):
        try:
            if msg == WM_TRAY:
                ev = lp & 0xFFFF
                if ev in (WM_LBUTTONUP, WM_LBUTTONDBLCLK):
                    self.on_event("open")
                elif ev in (WM_RBUTTONUP, WM_CONTEXTMENU):
                    self._menu()
                return 0
            if msg == WM_SYNC:
                self._sync()
                return 0
            if msg == WM_OPEN:          # 第二次启动的那个进程发来的：把主板叫出来
                self.on_event("open")
                return 0
            if msg == WM_QUIT_REQ:
                self.on_event("quit")
                return 0
            if msg == self._taskbar_created:   # 资源管理器重启后，图标要重新放一次
                self._add()
                return 0
            if msg == WM_CLOSE:
                d, _ = self._data(0)
                shell32.Shell_NotifyIconW(2, ctypes.byref(d))   # NIM_DELETE
                user32.DestroyWindow(hwnd)
                return 0
            if msg == WM_DESTROY:
                user32.PostQuitMessage(0)
                return 0
        except Exception:
            pass
        return user32.DefWindowProcW(hwnd, msg, wp, lp)

    def _run(self):
        try:
            self._cb = WNDPROC(self._proc)   # 留一个引用，不然会被回收
            inst = kernel32.GetModuleHandleW(None)
            wc = WNDCLASSW()
            wc.lpfnWndProc, wc.hInstance, wc.lpszClassName = self._cb, inst, tray_class()
            user32.RegisterClassW(ctypes.byref(wc))
            self._taskbar_created = user32.RegisterWindowMessageW("TaskbarCreated")
            self.hwnd = user32.CreateWindowExW(0, tray_class(), "塔台托盘", 0, 0, 0, 0, 0, None, None, inst, None)
            if self.hwnd:
                self._add()
        finally:
            self._ready.set()
        if not self.hwnd:
            return
        msg = W.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))
        for icon in self._icons.values():
            if icon:
                user32.DestroyIcon(icon)
        self.hwnd = None


def already_running():
    """已经有一个塔台在跑：让它把主板叫出来，自己不再起第二个。返回 True 表示该退出了。"""
    if not NT:
        return False
    already_running.handle = kernel32.CreateMutexW(None, False, "AgentMailroomTower24" + SUFFIX)
    if ctypes.get_last_error() != 183:      # ERROR_ALREADY_EXISTS
        return False
    for _ in range(20):                     # 那一个可能也刚起来，托盘窗口还没建好
        h = user32.FindWindowW(tray_class(), None)
        if h:
            user32.PostMessageW(h, WM_OPEN, 0, 0)
            break
        time.sleep(0.25)
    return True


# ====================================================================
# 主板窗口（Edge 的应用窗口）
# ====================================================================
def profile_dir():
    """这个塔台专用的 Edge 配置目录。普通启动和调试启动各用各的，别的程序不会用它。主板窗口就靠它认。"""
    return str(base.state_dir() / ("edge-profile-v24" + SUFFIX))


def proc_info(pid):
    """一个进程的 (程序路径, 启动参数表)。读不到就是 ("", [])。"""
    h = kernel32.OpenProcess(0x1000, False, pid)   # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return "", []
    exe, line = "", ""
    try:
        buf, n = ctypes.create_unicode_buffer(520), W.DWORD(520)
        if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)):
            exe = buf.value
        if ntdll is not None:
            need = W.ULONG(0)
            ntdll.NtQueryInformationProcess(h, 60, None, 0, ctypes.byref(need))   # 60 = 启动命令行；先问要多大
            if 0 < need.value < 1 << 20:
                raw = ctypes.create_string_buffer(need.value)
                if ntdll.NtQueryInformationProcess(h, 60, raw, need.value, ctypes.byref(need)) == 0:
                    us = UNICODE_STRING.from_buffer(raw)
                    if us.Buffer and us.Length:
                        line = ctypes.wstring_at(us.Buffer, us.Length // 2)
    except Exception:
        pass
    finally:
        kernel32.CloseHandle(h)
    args = []
    if line:
        argc = ctypes.c_int(0)
        argv = shell32.CommandLineToArgvW(line, ctypes.byref(argc))
        if argv:
            try:
                args = [argv[k] for k in range(argc.value)]
            finally:
                kernel32.LocalFree(argv)
    return exe, args


def uses_profile(pid, folder):
    """这个进程是不是用 folder 当配置目录启动的 Edge。目录要整个相等，「…v24」不会认到「…v24-debug」。"""
    exe, args = proc_info(pid)
    if os.path.basename(exe).lower() != "msedge.exe":
        return False
    want = os.path.normcase(os.path.normpath(folder))
    key = "--user-data-dir="
    for a in args[1:]:
        if a.lower().startswith(key):
            return os.path.normcase(os.path.normpath(a[len(key):].strip('"'))) == want
    return False


class Board:
    """主板窗口。只认自己的：窗口所在的进程必须是我启动的那个 Edge，或者是用我这个专用配置目录启动的 Edge。
    不再按窗口标题认——标题一样的窗口可能是另一个塔台（普通 / 调试）的，认错了退出时会把人家的关掉。
    认不出来的一律当作不是我的：宁可多开一个，也不碰别人的窗口。"""

    def __init__(self, new_url):
        self.new_url = new_url
        self.proc = None
        self._lock = threading.Lock()   # 只护着 self.proc 的换手
        self._closing = {}              # 刚请它关、还没来得及消失的窗口：{句柄: 什么时候请的}。这几秒里不再当它开着
        self._until = 0.0     # 刚启动、窗口还没出来的这几秒，也算「开着」，免得连点开出两个

    def _owns(self, pid):
        if self.proc and self.proc.pid == pid and self.proc.poll() is None:
            return True
        return uses_profile(pid, profile_dir())

    def windows(self):
        """我名下的主板窗口，[(句柄, 进程号)]，标题对得上的排前面。"""
        if not NT:
            return []
        hits, rest, known = [], [], {}
        buf = ctypes.create_unicode_buffer(260)

        def each(hwnd, _):
            try:
                if not user32.IsWindowVisible(hwnd) or user32.GetWindow(hwnd, 4):   # GW_OWNER：弹出的小窗不算
                    return True
                user32.GetClassNameW(hwnd, buf, 260)
                if buf.value != "Chrome_WidgetWin_1" or time.time() - self._closing.get(hwnd, 0) < 5:
                    return True
                pid = W.DWORD()
                user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                if pid.value not in known:
                    known[pid.value] = self._owns(pid.value)
                if known[pid.value]:
                    user32.GetWindowTextW(hwnd, buf, 260)
                    (hits if buf.value == TITLE else rest).append((hwnd, pid.value))
            except Exception:
                pass
            return True

        cb = ENUMPROC(each)
        user32.EnumWindows(cb, 0)
        return hits + rest

    def find(self):
        """主板窗口的句柄，没开就是 None。"""
        ws = self.windows()
        if ws:
            self._until = 0.0
        return ws[0][0] if ws else None

    def sweep(self, wait=3.0):
        """启动时清场。同一种塔台同时只有一个在跑，所以这时候我的配置目录里要是还有窗口，
        只能是上一个塔台没正常退出留下的：它连的服务已经不在了，页面是死的。请它关掉，等会儿开新的。"""
        n = len(self.windows())
        if n:
            self.close(wait=wait, block=True)   # 等它走完再开新的，免得新窗口交给一个正在退出的进程
        return n

    def is_open(self):
        return self.find() is not None or time.time() < self._until

    def show(self, w, h, x, y):
        """打开主板；已经开着就叫到前面。永远不关。"""
        hwnd = self.find()
        if hwnd:
            if user32.IsIconic(hwnd):
                user32.ShowWindow(hwnd, 9)          # SW_RESTORE
            user32.BringWindowToTop(hwnd)
            user32.SetForegroundWindow(hwnd)
            if user32.GetForegroundWindow() != hwnd:   # 系统不让抢前台时的老办法：点一下 Alt 再来
                user32.keybd_event(0x12, 0, 0, 0)
                user32.keybd_event(0x12, 0, 2, 0)
                user32.SetForegroundWindow(hwnd)
            return "front"
        if time.time() < self._until:
            return "starting"
        edge = base.find_edge() if NT else None
        if edge:
            def launch():   # 每次都要一个新地址：地址里的口令只能用一次
                return subprocess.Popen([
                    edge, "--app=" + self.new_url(), "--window-size=%d,%d" % (w, h), "--window-position=%d,%d" % (x, y),
                    "--user-data-dir=" + profile_dir(),
                    "--disable-features=Translate,msEdgeTranslate", "--no-first-run", "--no-default-browser-check",
                    "--disable-sync", "--disable-extensions"])
            try:
                proc = launch()
                with self._lock:
                    self.proc = proc
                self._until = time.time() + 6
                threading.Thread(target=self._nurse, args=(proc, launch), daemon=True).start()
                return "started"
            except Exception:
                pass
        webbrowser.open(self.new_url())    # 没有 Edge：用默认浏览器开，这种情况下认不了窗口
        return "browser"

    def _nurse(self, proc, launch, tries=3):
        """看着刚开的主板，直到窗口出来。
        Edge 发现这个配置目录还被别的进程占着时（多半是刚关掉、还没退干净的那一个），会自己马上退出，
        结果谁也没开出窗口，点了等于没点。碰到这种情况等一等再开一次，最多补开 3 次。"""
        gone_at, end = None, time.time() + 25
        try:
            while time.time() < end:
                time.sleep(0.15)
                if self.proc is not proc:          # 这期间被关掉了
                    return
                try:
                    if self.windows():             # 窗口出来了：启动保护到此为止（下面 finally 里清掉）。
                        return                     # 之后她马上关掉再点托盘，就是一次正常的重开，不能再当「还在启动」吞掉
                except Exception:
                    return
                if proc.poll() is None:            # 进程还在，窗口还没画出来：接着等，这段时间一直算「启动中」
                    self._until = max(self._until, time.time() + 2)
                    continue
                gone_at = gone_at or time.time()
                if time.time() - gone_at < 3:      # 也可能是把窗口交给了一个活着的进程，给它一点时间
                    self._until = max(self._until, time.time() + 4)
                    continue
                if tries <= 0:
                    return
                try:
                    new = launch()
                except Exception:
                    return
                with self._lock:
                    if self.proc is not proc:      # 正好在这一下被关了：新开的不留
                        try:
                            new.terminate()
                        except Exception:
                            pass
                        return
                    self.proc = proc = new
                gone_at, tries = None, tries - 1
                self._until = time.time() + 6
        finally:
            # 不管是看到窗口了、补开用完了还是等够了：只要我看着的还是当前这一个，保护期就跟着我一起结束。
            # 保护只该盖住「已经启动、窗口还没出来」这一段；留着它，下一次点托盘会被白白吞掉。
            with self._lock:
                if self.proc is proc:
                    self._until = 0.0

    def close(self, wait=1.5, block=False):
        """请主板窗口自己关（和点 × 一样）；过一会儿还没走再结束进程。退出塔台时 block=True 等它走完。
        只动 windows() 认下来的窗口和我自己启动的那个进程，别的塔台、别的 Edge 窗口一概不碰。"""
        ws = self.windows()
        with self._lock:
            proc, self.proc = self.proc, None      # 摘掉：正在看着窗口的那条线程看到就会停手
        self._closing = {hwnd: time.time() for hwnd, _pid in ws}
        # 要送走的进程：窗口真正所在的那些，加上我最后启动的那个（多半是同一个，也可能不是：
        # Edge 会把窗口交给同一配置目录里已经在跑的进程）。先拿住句柄，后面等的、结束的就一定是它们本身。
        pids = {pid for _hwnd, pid in ws}
        if proc and proc.poll() is None:
            pids.add(proc.pid)
        hs = [(pid, h) for pid, h in ((pid, kernel32.OpenProcess(0x100001, False, pid)) for pid in pids) if h]   # 等待 + 结束
        for hwnd, _pid in ws:
            user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
        self._until = 0.0
        if not hs:
            return

        def reap():
            end = time.time() + wait
            for _pid, h in hs:
                kernel32.WaitForSingleObject(h, int(max(0.0, end - time.time()) * 1000))
            try:
                busy = {pid for _hwnd, pid in self.windows()}   # 这期间又被拿去开了新主板的进程：留着
            except Exception:
                busy = set(pids)
            for pid, h in hs:
                # 还没走、名下也没有新窗口：结束它。留着它占住配置目录，下一次就开不出主板
                if kernel32.WaitForSingleObject(h, 0) != 0 and pid not in busy:
                    kernel32.TerminateProcess(h, 0)
                kernel32.CloseHandle(h)
        if block:
            reap()
        else:
            threading.Thread(target=reap, daemon=True).start()


def crash_note():
    """外壳里某个动作出了错：不弹窗、不停摆，在本机留一笔，事后好查。"""
    try:
        import traceback
        p = base.state_dir() / "tower-v24-crash.txt"
        old = p.read_text(encoding="utf-8", errors="replace")[-20000:] if p.is_file() else ""
        p.write_text(old + time.strftime("\n[%m-%d %H:%M:%S] 外壳" + SUFFIX + "\n") + traceback.format_exc(), encoding="utf-8")
    except Exception:
        pass


# ====================================================================
# 提示音（v2.6）：只在新出现「卡线 / 要当面授权」的事时轻轻响一声
# ====================================================================
CHIME_FILE = "tower-sound.wav"   # 想用自己的声音：把 .wav 用这个名字放进本机记录目录，再在设置里选「自己的文件」
# 三款内置音，全部现场合成，不带任何声音文件。每款：(名字, 总时长, 衰减快慢, 泛音[(倍数, 比重)], 音符[(频率, 起点秒, 起音时的音高上滑量)])
# 12-10 宿主机实测说「听不太清楚」：三款都拉长、衰减放慢、加一点泛音，音量三档整体抬高。
TONES = {
    "rise": ("叮咚", 0.90, 5.0, ((1, 1.0), (2, 0.25), (3, 0.08)), ((783.99, 0.00, 0.0), (1046.50, 0.16, 0.0))),
    "drop": ("水滴", 0.55, 8.0, ((1, 1.0), (2, 0.18)), ((1174.66, 0.00, 0.35),)),
    "bell": ("风铃", 1.20, 4.0, ((1, 1.0), (2.76, 0.15), (5.4, 0.05)), ((1046.50, 0.00, 0.0), (1318.51, 0.11, 0.0), (1567.98, 0.22, 0.0))),
}
LEVELS_VOL = {"soft": 0.35, "mid": 0.60, "loud": 0.90}   # 轻 / 中 / 响：合成后的峰值占满幅的多少
LEAD = 0.08       # 开头留 80 毫秒空白：不少声卡和蓝牙耳机从休眠里醒来会吃掉最前面一小段，短音最怕这个
RATE = 22050
_tone_cache, _chime_cache = {}, {}


def _tone_shape(tone):
    """一款音的波形，峰值归一到 1。算一次就记住，三档音量共用。"""
    if tone not in _tone_cache:
        _, total, decay, partials, notes = TONES[tone]
        n_all = int(RATE * total)
        buf = [0.0] * n_all
        sin, exp, tau = math.sin, math.exp, 2 * math.pi / RATE
        for freq, start, glide in notes:
            phase = [0.0] * len(partials)
            for n in range(int(start * RATE), n_all):
                u = n / RATE - start
                f = freq * (1.0 - glide * exp(-u * 60.0)) if glide else freq   # 水滴那一款：起音从低处很快滑到本音
                env = (u / 0.006 if u < 0.006 else 1.0) * exp(-u * decay)      # 6 毫秒起音，清脆但不爆；之后自然衰减
                v = 0.0
                for k, (mult, weight) in enumerate(partials):
                    phase[k] += tau * f * mult
                    v += weight * sin(phase[k])
                buf[n] += env * v
        fade = int(RATE * 0.04)                                     # 最后 40 毫秒收到零，尾巴不留咔哒声
        for n in range(n_all - fade, n_all):
            buf[n] *= (n_all - 1 - n) / fade
        peak = max(abs(x) for x in buf) or 1.0
        _tone_cache[tone] = [x / peak for x in buf]
    return _tone_cache[tone]


def chime_bytes(tone="rise", level="soft"):
    """合成一声提示音，返回一段完整的 wav。纯标准库，不依赖任何外部文件。"""
    tone = tone if tone in TONES else "rise"
    level = level if level in LEVELS_VOL else "soft"
    if (tone, level) not in _chime_cache:
        gain = LEVELS_VOL[level] * 32767
        pcm = array("h", [0] * int(RATE * LEAD))
        pcm.extend(int(x * gain) for x in _tone_shape(tone))
        if sys.byteorder == "big":
            pcm.byteswap()
        out = io.BytesIO()
        with wave.open(out, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(RATE)
            w.writeframes(pcm.tobytes())
        _chime_cache[(tone, level)] = out.getvalue()
    return _chime_cache[(tone, level)]


def warm_chimes():
    """塔台一起来就在后台把三款音算好，第一次响、第一次试听都不用现算。"""
    def run():
        try:
            for tone in TONES:
                _tone_shape(tone)
        except Exception:
            pass
    threading.Thread(target=run, daemon=True).start()


def chime_file():
    """用户自己放的那个声音文件；没有、太小或太大都当没有。"""
    try:
        p = base.state_dir() / CHIME_FILE
        return p if p.is_file() and 44 < p.stat().st_size <= 3 * 1024 * 1024 else None
    except OSError:
        return None


def play_chime(tone="rise", level="soft"):
    """响一声。另起一条线程放，不挡界面；没有声卡、不是 Windows、文件坏了，都安静地算了。
    tone="file" 播用户自己的文件（这时音量跟系统走，调不了）；文件播不了就退回内置的叮咚。"""
    def run():
        try:
            import winsound
            custom = chime_file() if tone == "file" else None
            if custom:
                try:
                    winsound.PlaySound(str(custom), winsound.SND_FILENAME | winsound.SND_NODEFAULT)
                    return
                except Exception:
                    pass
            winsound.PlaySound(chime_bytes(tone, level), winsound.SND_MEMORY | winsound.SND_NODEFAULT)
        except Exception:
            pass
    threading.Thread(target=run, daemon=True).start()


class Chime:
    """该不该响的判断，和出声分开（好测）。规矩：
    默认只认两种事——卡主线的待办（blocking）和要当面授权的（gate）。另有三种可以在设置里打开：
    限时的事还剩不到半小时、新来的重要信、有成员卡住。小事和用户自己记的待办永远不响。
    同一件事只响一次；刚启动时、刚接入一个信箱时已经在那里的，不响；
    两声之间至少隔 COOLDOWN 秒，冷却里冒出来的并进上一声，不补响；
    静音或免打扰时段里照样记成听过，之后不补响旧事；中途才打开的种类，当时已经在的也不补响。"""
    COOLDOWN = 45.0
    SOON_MIN = 30.0
    DEFAULT_ON = {"blocking": True, "gate": True, "timed": False, "important": False, "stuck": False}

    def __init__(self, play, clock=time.monotonic, wall=None):
        self.play, self.clock = play, clock
        self.wall = wall or (lambda: datetime.now().astimezone())
        self.heard, self.roots, self.last = set(), None, None

    def keys(self, p):
        """这个项目里此刻所有可能要响的事：{钥匙: 它属于哪几类}。"""
        root, out, now = str(p.get("root") or p.get("label") or ""), {}, None
        for t in p.get("tasks") or []:
            k = root + "|" + str(t.get("id"))
            cats = [c for c, hit in (("blocking", t.get("tier") == "blocking"), ("gate", bool(t.get("gate")))) if hit]
            if cats:
                out[k] = cats
            elif t.get("tier") == "timed" and t.get("due"):
                due = tower.parse_iso(t["due"])
                try:
                    now = now or self.wall()
                    if due is not None and (due - now).total_seconds() / 60.0 <= self.SOON_MIN:
                        out[k + "|soon"] = ["timed"]
                except (TypeError, ValueError):
                    pass
        seen = set(p.get("imp_seen") or [])
        for r in p.get("timeline") or []:
            if r.get("imp") and r.get("to_me") and r.get("id") not in seen:
                out[root + "|imp|" + str(r.get("id"))] = ["important"]
        for m in p.get("members") or []:
            if m.get("st") == "stuck":
                out[root + "|stuck|" + str(m.get("who"))] = ["stuck"]
        for t in (p.get("discuss") or {}).get("topics") or []:
            st = t.get("state")
            if st == "verdict" or (st in ("sealed", "open") and not (t.get("pending") or [])):
                out[root + "|discuss|" + str(t.get("id")) + "|" + str(st) + "|" + str(t.get("round", 0))] = ["discuss"]
        return out

    def quiet_now(self, q):
        """现在是不是在免打扰时段里。时段可以跨过半夜（23:00 到 08:00）。"""
        f, t = str((q or {}).get("from") or ""), str((q or {}).get("to") or "")
        if not f or not t or f == t:
            return False
        hm = self.wall().strftime("%H:%M")
        return f <= hm < t if f < t else (hm >= f or hm < t)

    def feed(self, vm, muted=None):
        """喂一份新数据，返回这次有没有响。静音、音色、音量、哪些事会响、免打扰，都从数据里的 sound 读。"""
        sp = (vm or {}).get("sound") or {}
        on = dict(self.DEFAULT_ON)
        on.update({k: bool(v) for k, v in (sp.get("on") or {}).items()})
        on["discuss"] = bool((vm or {}).get("discuss_chime", True))
        if muted is None:
            muted = bool(sp.get("mute"))
        first = self.roots is None
        if first:
            self.roots = set()
        fresh = set()
        for p in (vm or {}).get("projects") or []:
            if p.get("error") or p.get("off"):
                continue                      # 这一轮没读到：不当成「事都没了」，下次读到也不重响
            root = str(p.get("root") or p.get("label") or "")
            now = self.keys(p)
            if first or root not in self.roots:
                self.roots.add(root)          # 头一回见这个信箱：里面已有的事只记下，不响
            else:
                fresh |= {k for k, cats in now.items() if k not in self.heard and any(on.get(c) for c in cats)}
            self.heard |= set(now)
        if len(self.heard) > 4000:            # 长时间开着也不无限长大；留下的仍然够防重复
            self.heard = set(sorted(self.heard)[-2000:]) | fresh
        if not fresh or muted or self.quiet_now(sp.get("quiet")):
            return False
        t = self.clock()
        if self.last is not None and t - self.last < self.COOLDOWN:
            return False
        self.last = t
        self.play(sp.get("tone") or "rise", sp.get("level") or "soft")
        return True


def worst(vm):
    """所有项目里最要紧的那个级别，和托盘图标上悬停时的一句话。"""
    ps = (vm or {}).get("projects") or []
    if not ps:
        return "quiet", TITLE + (" · 未配置信箱" if vm else " · 读取中")
    p = min(ps, key=lambda x: LEVELS.index(x["level"]) if x["level"] in LEVELS else 9)
    lvl = p["level"] if p["level"] in LEVELS else "quiet"
    n = sum(x["count"] for x in ps if x["level"] == "need")
    word = {"need": "%d 件事在等你" % n, "stuck": p.get("fig") or "有人卡住", "run": "运行中", "quiet": "静默"}[lvl]
    return lvl, "%s · %s%s\n单击打开主板，右键菜单" % (TITLE, (p["label"] + " ") if len(ps) > 1 and lvl != "quiet" else "", word)


# ====================================================================
# 胶囊（画法照搬封版）+ 上面两样接在一起
# ====================================================================
_sealed_run_tk = base.run_tk


def load_shell_ui_state(path):
    """读取本机胶囊位置与显隐偏好（损坏时退回安全默认）。"""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raw = {}
    except Exception:
        raw = {}
    dock = raw.get("dock", "top")
    try:
        xfrac = float(raw.get("xfrac", 0.5))
    except (TypeError, ValueError):
        xfrac = 0.5
    return {
        "dock": dock if dock in ("top", "bottom") else "top",
        "xfrac": min(1.0, max(0.0, xfrac)),
        "pill_hidden": bool(raw.get("pill_hidden", False)),
    }


def save_shell_ui_state(path, dock, xfrac, pill_hidden):
    """持久化胶囊位置与隐藏偏好（只写本机状态目录）。"""
    try:
        path.write_text(json.dumps({
            "dock": dock if dock in ("top", "bottom") else "top",
            "xfrac": round(min(1.0, max(0.0, float(xfrac))), 4),
            "pill_hidden": bool(pill_hidden),
        }, ensure_ascii=False), encoding="utf-8")
        return True
    except OSError:
        return False


def run_tk(backend, panel_mode, refresh_sec, start_open=False):
    if panel_mode != "web":
        return _sealed_run_tk(backend, panel_mode, refresh_sec, start_open=start_open)
    if already_running():
        return
    import tkinter as tk
    from tkinter import font as tkfont

    if NT:
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass

    root = tk.Tk()
    root.title(TITLE)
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
        if not NT:
            return
        try:
            h = hwnd_of(win)
            st = ctypes.windll.user32.GetWindowLongW(h, -20)
            ctypes.windll.user32.SetWindowLongW(h, -20, (st | 0x80) & ~0x40000)
        except Exception:
            pass

    def dwm_round(win, pref=2):
        if not NT:
            return
        try:
            v = ctypes.c_int(pref)
            ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd_of(win), 33, ctypes.byref(v), 4)
        except Exception:
            pass

    st_file = base.state_dir() / "tower-ui-state.json"
    saved = load_shell_ui_state(st_file)
    app = {"vm": None, "sig": "", "dock": saved["dock"],
           "xfrac": saved["xfrac"], "pill_hidden": saved["pill_hidden"],
           "drag": None, "peek": None, "peek_job": None,
           "rings": [], "w": S(60)}
    results = queue.Queue()
    wake = threading.Event()
    board = Board(base.make_server(backend)[1])
    try:
        board.sweep()
    except Exception:
        pass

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
        if NT:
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
        if SUFFIX and ps:   # 调试启动：主板里是假数据，胶囊上仍是真信箱的状态，写明白免得对不上
            cv.create_text(x, cy, text="调试中 · 真信箱", font=f_txt, fill=C["ink3"], anchor="w")
            x += f_txt.measure("调试中 · 真信箱") + S(12)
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
                col = C["need"] if (lvl == "need" or "交齐" in str(p["fig"])) else C["stuck"] if lvl == "stuck" else C["ink3"]
                cv.create_text(x, cy, text=p["fig"], font=f_txt, anchor="w", fill=col)
                x += f_txt.measure(p["fig"])
        w = x + S(11)
        cv.create_line(h // 2, 0, w - h // 2, 0, fill=C["gold_t"])
        cv.create_line(h // 2, h - 1, w - h // 2, h - 1, fill=C["gold_b"])
        cv.create_arc(0, 0, h - 1, h - 1, start=90, extent=180, style="arc", outline=C["gold_t"])
        cv.create_arc(w - h, 0, w - 1, h - 1, start=270, extent=180, style="arc", outline=C["gold_t"])
        app["w"] = w
        cv.config(width=w)
        if not app["pill_hidden"]:
            place_pill()

    def animate():
        """运行中的那一圈光：3 秒一次。"""
        t = (time.time() % 3.0) / 3.0
        for item, cx, cy in app["rings"]:
            try:
                if t < 0.7:
                    k = t / 0.7
                    r = S(3.5) + S(4) * k
                    cv.coords(item, cx - r, cy - r, cx + r, cy + r)
                    cv.itemconfig(item, outline=base.blend(C["run"], C["smoke"], 0.3 + 0.7 * k))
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
        if app["peek"] is not None or app["drag"] or not app["vm"] or board.is_open():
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
        tk.Label(box, text="单击打开主板 · 右键菜单", bg=C["smoke"], fg=C["ink3"], font=F(8)).pack(anchor="w", pady=(S(2), 0))
        tip.update_idletasks()
        x = max(S(8), min(root.winfo_screenwidth() - tip.winfo_reqwidth() - S(8), root.winfo_x()))
        y = root.winfo_y() + S(28) + S(6) if app["dock"] == "top" else root.winfo_y() - tip.winfo_reqheight() - S(6)
        tip.geometry("+%d+%d" % (x, y))
        toolwindow(tip)
        dwm_round(tip)
        app["peek"] = tip

    # ---------- 主板：只有「打开 / 叫到前面」和「关」两个动作，单击胶囊永远是前一个 ----------
    def open_board():
        hide_peek()
        sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
        w, h = min(S(base.PANEL_W), sw - S(24)), min(S(base.PANEL_H), sh - S(110))
        if app["pill_hidden"]:
            x = int(max(S(12), (sw - w) / 2))
            y = int(max(S(20), (sh - h) / 2))
        else:
            x = int(max(S(12), min(sw - w - S(12), root.winfo_x() + app["w"] / 2 - w / 2)))
            y = root.winfo_y() + S(28) + S(8) if app["dock"] == "top" else root.winfo_y() - h - S(8)
        # Edge 的窗口尺寸和位置都按未缩放像素算
        board.show(int(w / scale), int(h / scale), int(x / scale), int(max(0, y) / scale))

    def set_pill_visible(show):
        """v3.0.3：隐藏/显示桌面悬浮小胶囊；隐藏时托盘图标、变灯、提示音、主板和扫描器全部照常工作。"""
        app["pill_hidden"] = not bool(show)
        save_shell_ui_state(st_file, app["dock"], app["xfrac"], app["pill_hidden"])
        if app["pill_hidden"]:
            hide_peek()
            try:
                root.withdraw()
            except tk.TclError:
                pass
        else:
            try:
                root.deiconify()
                toolwindow(root)
                draw_pill()
                root.attributes("-topmost", True)
                root.lift()
            except tk.TclError:
                pass

    def toggle_pill():
        set_pill_visible(app["pill_hidden"])

    def quit_all():   # 退出一定要走完：前面哪一步出错都不能把塔台留成关不掉的样子
        for step in (lambda: getattr(backend, "_lan_stop_silent", lambda: None)(), lambda: board.close(block=True), tray.stop):
            try:
                step()
            except Exception:
                crash_note()
        root.destroy()

    def restart_all():   # v3.0.2：托盘/胶囊原地重启塔台（升级版本后一键生效）
        was_open = False
        try:
            was_open = board.is_open()
        except Exception:
            pass
        for step in (lambda: getattr(backend, "_lan_stop_silent", lambda: None)(), lambda: board.close(block=True), tray.stop):
            try:
                step()
            except Exception:
                crash_note()
        if NT and getattr(already_running, "handle", None):
            try:
                kernel32.CloseHandle(already_running.handle)
                already_running.handle = None
            except Exception:
                pass
        try:
            argv = [sys.executable] + list(sys.argv)
            if was_open and "--open" not in argv:
                argv.append("--open")
            kw = {"env": dict(os.environ, TOWER_DETACHED="1"), "close_fds": True,
                  "stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
            if NT:
                kw["creationflags"] = 0x08000000 | 0x00000200
            subprocess.Popen(argv, **kw)
        except Exception:
            crash_note()
        root.destroy()

    # ---------- 提示音：新出现卡线 / 要当面授权的事时响一声；托盘右键、胶囊右键、主板顶栏都能静音 ----------
    chime = Chime(play_chime)
    warm_chimes()

    def muted():
        return bool(((app["vm"] or {}).get("sound") or {}).get("mute"))

    def toggle_mute():
        fn = getattr(backend, "sound", None)
        if not fn:
            return
        r = fn("mute", {"on": not muted()})
        if r.get("ok") and app["vm"] is not None:
            app["vm"]["sound"] = {"mute": bool(r.get("mute"))}   # 菜单上的字马上跟着变，不等下一轮扫描
        refresh_now()

    def on_tray(name):   # 在托盘线程里：只往队列放，真正的动作回到 Tk 线程做
        act = {"open": open_board, "close": board.close, "refresh": refresh_now, "mute": toggle_mute,
               "toggle_pill": toggle_pill, "restart": restart_all, "quit": quit_all}.get(name)
        if act:
            results.put((lambda _r, a=act: a(), None))

    tray = Tray(on_tray, board.is_open, muted if hasattr(backend, "sound") else None, lambda: app["pill_hidden"])

    # ---------- 数据到了 ----------
    def on_vm(vm):
        app["vm"] = vm
        try:
            chime.feed(vm)
        except Exception:
            crash_note()
        sig = json.dumps([[p["label"], p["level"], p["fig"], p["count"]] for p in vm["projects"]], ensure_ascii=False)
        if sig != app["sig"]:
            app["sig"] = sig
            draw_pill()
            tray.set(*worst(vm))

    def pump():
        try:
            while True:
                cb, r = results.get_nowait()
                try:
                    cb(r)
                except tk.TclError:
                    pass
                except Exception:   # 一个动作出错不能把整条队列拖死（否则托盘菜单、刷新从此全都没反应）：记下来，接着处理后面的
                    crash_note()
        except queue.Empty:
            pass
        try:
            root.after(120, pump)
        except tk.TclError:
            pass

    def keep_on_top():
        if not app["pill_hidden"]:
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
            return open_board()
        app["dock"] = "top" if e.y_root < root.winfo_screenheight() / 2 else "bottom"
        app["xfrac"] = (root.winfo_x() + app["w"] / 2) / max(1, root.winfo_screenwidth())
        place_pill()
        save_shell_ui_state(st_file, app["dock"], app["xfrac"], app["pill_hidden"])

    def on_menu(e):
        opened = board.is_open()
        menu = tk.Menu(root, tearoff=0)
        menu.add_command(label="把主板叫到前面" if opened else "打开主板", command=open_board)
        menu.add_command(label="关闭主板", command=board.close, state="normal" if opened else "disabled")
        menu.add_command(label="立即刷新", command=refresh_now)
        menu.add_command(label="隐藏悬浮胶囊", command=toggle_pill)
        if hasattr(backend, "sound"):
            menu.add_command(label="打开提示音" if muted() else "提示音静音", command=toggle_mute)
        menu.add_command(label="重启塔台", command=restart_all)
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
    if app["pill_hidden"]:
        root.withdraw()
    tray.start()
    tray.set(*worst(None))
    threading.Thread(target=scanner, daemon=True).start()
    pump()
    animate()
    keep_on_top()
    if start_open:
        root.after(600, open_board)
    try:
        root.mainloop()
    finally:
        tray.stop()
