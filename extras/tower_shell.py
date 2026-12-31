"""塔台外壳：桌面小胶囊 + 托盘图标 + 塔台窗口管理。

三条规矩：
  1. 单击胶囊只做「打开塔台，或者把已开的叫到前面」，永远不关。关塔台用它自己的 ×。
  2. 塔台一启动就在托盘里放一个图标，关了窗口它还在；左键打开塔台，右键是和胶囊同一份菜单。
  3. 第二次双击不再多出一个胶囊，而是让已经在跑的那个把塔台叫出来。

3.2.0 的胶囊：平时只有一个圆点，只显示最急的一样；停上去长成一张小卡，点哪件就直接打开哪件；
新来一件等用户的事展开说一句；有程序全屏时自己让开，退出全屏再补说。
窗口用系统的分层窗口、GDI+ 来画，边缘是平滑的；每块屏幕按自己的放大倍数画，停在哪块屏幕记得住。
tower_ui.py 的胶囊代码没动：tower_ui_v24.py 启动时把它的 run_tk 换成这里的，--panel tk 仍走旧的。
纯标准库，系统接口用 ctypes 直接调。
"""
import collections
import ctypes
import io
import json
import math
import os
import queue
import re
import struct
import sys
from array import array
import subprocess
import threading
import time
import wave
import webbrowser
import zlib
from datetime import datetime
from pathlib import Path
from urllib.parse import unquote

import tower
import tower_ui as base

NT = os.name == "nt"
SUFFIX = ""          # 调试启动时由 tower_ui_v24 改成 "-debug"，两种启动互不干扰
TITLE = "塔台"       # 主板页面的标题，找窗口时用
LEVELS = ("need", "stuck", "run", "quiet")
LEVEL_RGB = {"need": (0xf7, 0xa1, 0x4c), "stuck": (0xff, 0x85, 0x77), "run": (0x62, 0xcf, 0x9b), "quiet": (0x9a, 0x9f, 0xa9)}
CAP = {"light": (0xd6, 0xe2, 0xf4), "dark": (0x16, 0x1b, 0x24)}    # 塔台窗口标题栏的底色，和网页里的 --cap 一样，两块才接得上

if NT:
    from ctypes import wintypes as W

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    shcore = ctypes.WinDLL("shcore")
    dwmapi = ctypes.WinDLL("dwmapi")
    gdip = ctypes.WinDLL("gdiplus")
    winmm = ctypes.WinDLL("winmm")
    LRESULT = ctypes.c_ssize_t
    WNDPROC = ctypes.WINFUNCTYPE(LRESULT, W.HWND, W.UINT, W.WPARAM, W.LPARAM)
    ENUMPROC = ctypes.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)
    MONPROC = ctypes.WINFUNCTYPE(W.BOOL, W.HMONITOR, W.HDC, ctypes.POINTER(W.RECT), W.LPARAM)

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

    class MONITORINFOEXW(ctypes.Structure):
        _fields_ = [("cbSize", W.DWORD), ("rcMonitor", W.RECT), ("rcWork", W.RECT), ("dwFlags", W.DWORD), ("szDevice", W.WCHAR * 32)]

    class TRACKMOUSEEVENT(ctypes.Structure):
        _fields_ = [("cbSize", W.DWORD), ("dwFlags", W.DWORD), ("hwndTrack", W.HWND), ("dwHoverTime", W.DWORD)]

    class BLENDFUNCTION(ctypes.Structure):
        _fields_ = [(n, ctypes.c_ubyte) for n in ("BlendOp", "BlendFlags", "SourceConstantAlpha", "AlphaFormat")]

    class GpStartup(ctypes.Structure):
        _fields_ = [("version", ctypes.c_uint32), ("callback", ctypes.c_void_p), ("no_thread", W.BOOL), ("no_codecs", W.BOOL)]

    class RectF(ctypes.Structure):
        _fields_ = [(n, ctypes.c_float) for n in "xywh"]

    class PointF(ctypes.Structure):
        _fields_ = [(n, ctypes.c_float) for n in "xy"]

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
    _sig(user32.CopyIcon, W.HICON, W.HICON)
    _sig(user32.DestroyIcon, W.BOOL, W.HICON)
    _sig(user32.keybd_event, None, ctypes.c_ubyte, ctypes.c_ubyte, W.DWORD, ctypes.c_size_t)
    _sig(user32.IsWindow, W.BOOL, W.HWND)
    _sig(user32.SendMessageTimeoutW, LRESULT, W.HWND, W.UINT, W.WPARAM, W.LPARAM, W.UINT, W.UINT, ctypes.POINTER(ctypes.c_size_t))
    try:
        _sig(user32.GetDpiForWindow, W.UINT, W.HWND)
        _sig(user32.GetSystemMetricsForDpi, ctypes.c_int, ctypes.c_int, W.UINT)
    except AttributeError:      # Windows 10 1607 以前没有
        pass
    _sig(kernel32.GetModuleHandleW, W.HMODULE, W.LPCWSTR)
    _sig(kernel32.CreateMutexW, W.HANDLE, W.LPVOID, W.BOOL, W.LPCWSTR)
    _sig(kernel32.OpenProcess, W.HANDLE, W.DWORD, W.BOOL, W.DWORD)
    _sig(kernel32.QueryFullProcessImageNameW, W.BOOL, W.HANDLE, W.DWORD, W.LPWSTR, ctypes.POINTER(W.DWORD))
    _sig(kernel32.CloseHandle, W.BOOL, W.HANDLE)
    _sig(kernel32.WaitForSingleObject, W.DWORD, W.HANDLE, W.DWORD)
    _sig(kernel32.TerminateProcess, W.BOOL, W.HANDLE, W.UINT)
    _sig(kernel32.LocalFree, ctypes.c_void_p, ctypes.c_void_p)
    _sig(shell32.CommandLineToArgvW, ctypes.POINTER(W.LPWSTR), W.LPCWSTR, ctypes.POINTER(ctypes.c_int))
    _sig(user32.PeekMessageW, W.BOOL, ctypes.POINTER(W.MSG), W.HWND, W.UINT, W.UINT, W.UINT)
    _sig(user32.MsgWaitForMultipleObjectsEx, W.DWORD, W.DWORD, ctypes.c_void_p, W.DWORD, W.DWORD, W.DWORD)
    _sig(user32.GetWindowRect, W.BOOL, W.HWND, ctypes.POINTER(W.RECT))
    _sig(user32.GetWindowLongW, W.LONG, W.HWND, ctypes.c_int)
    _sig(user32.SetWindowPos, W.BOOL, W.HWND, W.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, W.UINT)
    _sig(user32.EnumDisplayMonitors, W.BOOL, W.HDC, ctypes.POINTER(W.RECT), MONPROC, W.LPARAM)
    _sig(user32.GetMonitorInfoW, W.BOOL, W.HMONITOR, ctypes.POINTER(MONITORINFOEXW))
    _sig(user32.SetCapture, W.HWND, W.HWND)
    try:
        _sig(user32.SetThreadDpiAwarenessContext, ctypes.c_void_p, ctypes.c_void_p)
    except AttributeError:      # Windows 10 1607 以前没有
        pass
    _sig(user32.ReleaseCapture, W.BOOL)
    _sig(user32.TrackMouseEvent, W.BOOL, ctypes.POINTER(TRACKMOUSEEVENT))
    _sig(user32.LoadCursorW, W.HANDLE, W.HINSTANCE, ctypes.c_void_p)
    _sig(user32.SystemParametersInfoW, W.BOOL, W.UINT, W.UINT, ctypes.c_void_p, W.UINT)
    _sig(user32.UpdateLayeredWindow, W.BOOL, W.HWND, W.HDC, ctypes.POINTER(W.POINT), ctypes.POINTER(W.SIZE), W.HDC,
         ctypes.POINTER(W.POINT), W.DWORD, ctypes.POINTER(BLENDFUNCTION), W.DWORD)
    _sig(gdi32.CreateCompatibleDC, W.HDC, W.HDC)
    _sig(gdi32.SelectObject, W.HANDLE, W.HDC, W.HANDLE)
    _sig(gdi32.DeleteDC, W.BOOL, W.HDC)
    _sig(shcore.GetDpiForMonitor, ctypes.c_long, W.HMONITOR, ctypes.c_int, ctypes.POINTER(W.UINT), ctypes.POINTER(W.UINT))
    _sig(dwmapi.DwmGetWindowAttribute, ctypes.c_long, W.HWND, W.DWORD, ctypes.c_void_p, W.DWORD)
    _sig(winmm.timeBeginPeriod, W.UINT, W.UINT)
    _sig(winmm.timeEndPeriod, W.UINT, W.UINT)
    _P, _F, _I, _U = ctypes.c_void_p, ctypes.c_float, ctypes.c_int, ctypes.c_uint32
    for _name, _args in {
        "GdiplusStartup": (_P, _P, _P), "GdipCreateBitmapFromScan0": (_I, _I, _I, _I, _P, _P), "GdipGetImageGraphicsContext": (_P, _P),
        "GdipSetSmoothingMode": (_P, _I), "GdipSetPixelOffsetMode": (_P, _I), "GdipSetInterpolationMode": (_P, _I),
        "GdipSetTextRenderingHint": (_P, _I), "GdipDeleteGraphics": (_P,), "GdipDisposeImage": (_P,), "GdipGraphicsClear": (_P, _U),
        "GdipFlush": (_P, _I), "GdipStringFormatGetGenericTypographic": (_P,), "GdipCloneStringFormat": (_P, _P),
        "GdipSetStringFormatFlags": (_P, _I), "GdipSetStringFormatTrimming": (_P, _I), "GdipSetStringFormatAlign": (_P, _I),
        "GdipSetStringFormatLineAlign": (_P, _I), "GdipCreateFontFamilyFromName": (W.LPCWSTR, _P, _P),
        "GdipGetGenericFontFamilySansSerif": (_P,), "GdipCreateFont": (_P, _F, _I, _I, _P),
        "GdipMeasureString": (_P, W.LPCWSTR, _I, _P, _P, _P, _P, _P, _P), "GdipDrawString": (_P, W.LPCWSTR, _I, _P, _P, _P, _P),
        "GdipCreateSolidFill": (_U, _P), "GdipDeleteBrush": (_P,), "GdipCreatePen1": (_U, _F, _I, _P), "GdipDeletePen": (_P,),
        "GdipSetPenLineCap197819": (_P, _I, _I, _I), "GdipSetPenLineJoin": (_P, _I), "GdipCreatePath": (_I, _P), "GdipDeletePath": (_P,),
        "GdipAddPathArc": (_P, _F, _F, _F, _F, _F, _F), "GdipClosePathFigure": (_P,), "GdipFillPath": (_P, _P, _P),
        "GdipDrawPath": (_P, _P, _P), "GdipDrawLines": (_P, _P, _P, _I), "GdipSetClipPath": (_P, _P, _I), "GdipResetClip": (_P,),
        "GdipCreateImageAttributes": (_P,), "GdipDisposeImageAttributes": (_P,),
        "GdipSetImageAttributesColorMatrix": (_P, _I, W.BOOL, _P, _P, _I),
        "GdipDrawImageRectRect": (_P, _P, _F, _F, _F, _F, _F, _F, _F, _F, _I, _P, _P, _P),
        "GdipCreateLineBrush": (_P, _P, _U, _U, _I, _P), "GdipCreatePen2": (_P, _F, _I, _P), "GdipAddPathPolygon": (_P, _P, _I),
        "GdipCreateHICONFromBitmap": (_P, _P),
    }.items():
        _sig(getattr(gdip, _name), ctypes.c_int, *_args)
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
    _sig(shell32.SHChangeNotify, None, W.LONG, W.UINT, ctypes.c_void_p, ctypes.c_void_p)

WM_DESTROY, WM_CLOSE, WM_NULL, WM_CONTEXTMENU = 0x0002, 0x0010, 0x0000, 0x007B
WM_LBUTTONUP, WM_LBUTTONDBLCLK, WM_RBUTTONUP = 0x0202, 0x0203, 0x0205
WM_TRAY, WM_SYNC, WM_OPEN, WM_QUIT_REQ = 0x8001, 0x8002, 0x8003, 0x8004   # WM_APP + n
WM_GETICON, WM_SETICON = 0x007F, 0x0080


def tray_class():
    return "AgentMailroomTower24Tray" + SUFFIX


# ====================================================================
# 图标：深色圆底上一颗状态色的点（歇着是空心圈，有人卡住是感叹号）。纯算出来的，不带图片文件。
# ====================================================================
def icon_pixels(level, size):
    """size×size 的 BGRA 字节，自上而下，直通透明度。每个像素取 4×4 个子点抗锯齿。"""
    col = LEVEL_RGB.get(level, LEVEL_RGB["quiet"])
    c0 = (size - 1) / 2.0
    R = size * 0.485
    rim = max(1.0, size * 0.07)
    r = size * (0.27 if level == "need" else 0.21)
    ring = max(1.2, size * 0.085)
    bg, edge = (0x1b, 0x1d, 0x22), (0x6e, 0x72, 0x7c)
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
                    elif level == "stuck":
                        on = abs(dx) <= size * 0.075 and (-size * 0.27 <= dy <= size * 0.08 or size * 0.16 <= dy <= size * 0.29)
                        p = col if on else (edge if d > R - rim else bg)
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
# 塔台窗口的图标：深炭黑圆角底，一枚衬线体的 M，右下角一颗琥珀点。和网页里那枚 SVG 是同一张图，都画在 48×48 的格子上。
# 网页图标交给 Edge 会先压成 16×16，任务栏再放大就糊了，所以窗口上的这枚由外壳按屏幕要的大小直接画。
# ====================================================================
BADGE_M = ((9.5, 14), (17.5, 14), (24.4, 27.4), (30.2, 14), (36.5, 14), (36.5, 16), (34, 16), (34, 32), (36.5, 32), (36.5, 34), (27, 34),
           (27, 32), (29.5, 32), (29.5, 19), (23, 34), (21.8, 34), (14.3, 19.2), (14.3, 32), (17.3, 32), (17.3, 34), (9.5, 34), (9.5, 32),
           (12.2, 32), (12.2, 16), (9.5, 16))
BADGE = {"top": 0xFF232730, "foot": 0xFF14171D, "rim": 0x38FFFFFF, "rim2": 0x12FFFFFF, "ink": 0xFFF2F3F5, "dot": 0xFFF7A14C,
         "r": 11.0, "at": (40.6, 31.7, 2.4)}
_badges, _badge_lock = {}, threading.Lock()


def _ensure_gdip():
    if "gdip" not in _badges:
        token, start = ctypes.c_size_t(), GpStartup(1, None, False, False)
        if gdip.GdiplusStartup(ctypes.byref(token), ctypes.byref(start), None):
            return False
        _badges["gdip"] = token
    return True


def _render_badge_bgra(size):
    """用与窗口图标完全同一套 GDI+ 路径画一枚 size×size 的 32 位 BGRA 衬线 M，返回 (GpBitmap指针, BGRA字节数组)。"""
    if not NT or not _ensure_gdip():
        return None, None
    k, new = size / 48.0, ctypes.c_void_p
    buf = (ctypes.c_ubyte * (size * size * 4))()
    img, g, brush, pen = new(), new(), new(), new()
    gdip.GdipCreateBitmapFromScan0(size, size, size * 4, 0x26200A, ctypes.cast(buf, ctypes.c_void_p), ctypes.byref(img))
    gdip.GdipGetImageGraphicsContext(img, ctypes.byref(g))
    gdip.GdipSetSmoothingMode(g, 4)
    gdip.GdipSetPixelOffsetMode(g, 4)

    def fade(a, b):
        out = new()
        gdip.GdipCreateLineBrush(ctypes.byref(PointF(0, 0)), ctypes.byref(PointF(0, size)), a, b, 3, ctypes.byref(out))
        return out
    body, brush = Ink.round_path(0, 0, size, size, BADGE["r"] * k), fade(BADGE["top"], BADGE["foot"])
    gdip.GdipFillPath(g, brush, body)
    gdip.GdipDeleteBrush(brush)
    gdip.GdipDeletePath(body)
    w = max(1.0, k)                                                                       # 描边至少一个像素，整条落在图标里面
    rim, brush = Ink.round_path(w / 2, w / 2, size - w, size - w, BADGE["r"] * k - w / 2), fade(BADGE["rim"], BADGE["rim2"])
    gdip.GdipCreatePen2(brush, w, 2, ctypes.byref(pen))
    gdip.GdipDrawPath(g, pen, rim)
    gdip.GdipDeletePen(pen)
    gdip.GdipDeleteBrush(brush)
    gdip.GdipDeletePath(rim)
    x, y, r = (v * k for v in BADGE["at"])
    letter, dot = new(), Ink.round_path(x - r, y - r, 2 * r, 2 * r, r)
    gdip.GdipCreatePath(0, ctypes.byref(letter))
    gdip.GdipAddPathPolygon(letter, (PointF * len(BADGE_M))(*[PointF(a * k, b * k) for a, b in BADGE_M]), len(BADGE_M))
    for path, color in ((letter, BADGE["ink"]), (dot, BADGE["dot"])):
        gdip.GdipCreateSolidFill(color, ctypes.byref(brush))
        gdip.GdipFillPath(g, brush, path)
        gdip.GdipDeleteBrush(brush)
        gdip.GdipDeletePath(path)
    gdip.GdipFlush(g, 1)
    gdip.GdipDeleteGraphics(g)
    return img, buf


def badge_hicon(size):
    """画一枚 size×size 的窗口图标。同一个尺寸只画一次，一直留着：窗口还在用的图标不能销毁。"""
    with _badge_lock:
        if size in _badges:
            return _badges[size]
        img, buf = _render_badge_bgra(size)
        if not img:
            return None
        icon = ctypes.c_void_p()
        gdip.GdipCreateHICONFromBitmap(img, ctypes.byref(icon))
        gdip.GdipDisposeImage(img)
        del buf
        _badges[size] = icon.value
        return icon.value


def _encode_png_rgba(size, bgra_bytes):
    """纯标准库将 size×size 的 BGRA 像素编码为标准 PNG 字节（供多尺寸 tower.ico 复用）。"""
    stride = size * 4
    rows = bytearray()
    for y in range(size):
        rows.append(0)  # filter type 0 (None)
        row = bgra_bytes[y * stride:(y + 1) * stride]
        rgba = bytearray(stride)
        rgba[0::4] = row[2::4]
        rgba[1::4] = row[1::4]
        rgba[2::4] = row[0::4]
        rgba[3::4] = row[3::4]
        rows.extend(rgba)

    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(bytes(rows), 9)) + chunk(b"IEND", b"")


def badge_png_bytes(size):
    """画一枚 size×size 的高清衬线 M，返回 PNG 字节。"""
    with _badge_lock:
        img, buf = _render_badge_bgra(size)
        if not img:
            return b""
        raw = bytes(buf)
        gdip.GdipDisposeImage(img)
    return _encode_png_rgba(size, raw)


def build_badge_ico(sizes=(256, 64, 48, 32, 16)):
    """打包多尺寸 PNG-in-ICO（与桌面/开始菜单快捷方式兼容，Windows 10/11 任意缩放下都清晰）。"""
    blobs = []
    for s in sizes:
        png = badge_png_bytes(s)
        if png:
            blobs.append((s, png))
    if not blobs:
        return b""
    header = struct.pack("<HHH", 0, 1, len(blobs))
    offset = 6 + 16 * len(blobs)
    entries = bytearray()
    payload = bytearray()
    for s, png in blobs:
        dim = 0 if s >= 256 else s
        entries.extend(struct.pack("<BBBBHHII", dim, dim, 0, 0, 1, 32, len(png), offset))
        payload.extend(png)
        offset += len(png)
    return header + bytes(entries) + bytes(payload)


def ensure_badge_ico(path, notify_shell=True):
    """把本机快捷方式共用的 tower.ico 保持为最新版高清衬线 M；只有内容真变了才写盘，并在替换旧图标时通知桌面刷新。"""
    if not NT:
        return False
    ico_bytes = build_badge_ico()
    if not ico_bytes:
        return False
    target = Path(path)
    existed = target.is_file()
    if existed:
        try:
            if target.read_bytes() == ico_bytes:
                return False
        except OSError:
            pass
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(".ico.tmp")
        tmp.write_bytes(ico_bytes)
        os.replace(tmp, target)
    except OSError:
        return False
    if notify_shell and existed:
        try:
            shell32.SHChangeNotify(0x00002000, 0x0005, ctypes.c_wchar_p(str(target)), None)  # SHCNE_UPDATEITEM
            shell32.SHChangeNotify(0x08000000, 0x0000, None, None)   # SHCNE_ASSOCCHANGED：刷新快捷方式图标缓存
        except Exception:
            pass
    return True


def badge_sizes(hwnd):
    """这扇窗口所在的屏幕要多大的图标：(大的，给任务栏和 Alt+Tab；小的)。"""
    try:
        dpi = user32.GetDpiForWindow(hwnd) or 96
        return max(48, user32.GetSystemMetricsForDpi(11, dpi)), max(16, user32.GetSystemMetricsForDpi(49, dpi))
    except AttributeError:
        return 48, 24


def _alt_badge_hicon(size):
    """与 badge_hicon(size) 像素完全一致的第二枚常驻句柄，供 force=True 触发任务栏重绘且永不闪回 Edge 图标。"""
    key = ("alt", size)
    with _badge_lock:
        if key in _badges:
            return _badges[key] or None
    base_icon = badge_hicon(size)
    if not base_icon:
        return None
    with _badge_lock:
        if key not in _badges:
            _badges[key] = user32.CopyIcon(base_icon) or 0
        return _badges[key] or None


def wear_badge(hwnd, force=False):
    """窗口上现在不是这枚图标就换上。换了返回 True。
    force=True 时，即使句柄已是这枚，也借一枚像素相同的常驻副本切换一次，强迫 Windows 11 任务栏重画（零闪屏）。"""
    did = False
    for kind, size in zip((1, 0), badge_sizes(hwnd)):                                         # 1 大图标，0 小图标
        icon, now = badge_hicon(size), ctypes.c_size_t()
        if not icon or not user32.SendMessageTimeoutW(hwnd, WM_GETICON, kind, 0, 2, 400, ctypes.byref(now)):
            continue
        if now.value != icon:
            did = bool(user32.SendMessageTimeoutW(hwnd, WM_SETICON, kind, icon, 2, 400, ctypes.byref(now))) or did
        elif force:
            alt = _alt_badge_hicon(size)
            user32.SendMessageTimeoutW(hwnd, WM_SETICON, kind, alt or 0, 2, 400, ctypes.byref(now))
            time.sleep(0.03)
            did = bool(user32.SendMessageTimeoutW(hwnd, WM_SETICON, kind, icon, 2, 400, ctypes.byref(now))) or did
    return did


# ====================================================================
# 托盘
# ====================================================================
class Tray:
    """托盘图标，自己一条线程、自己的消息循环。on_event 在托盘线程里被调，只该做「往队列里放一句话」这种事。"""

    def __init__(self, on_event, menu):
        self.on_event, self.menu = on_event, menu        # menu()：现在该列哪几项，见 menu_items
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
        name = popup_menu(self.hwnd, self.menu(), up=True)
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


def look_of(cookie):
    """页面把外观记在 tower_look 这个 Cookie 里，每次来取数都带着。取出选的是 auto / light / dark，看不懂就是空。"""
    for piece in (cookie or "").split(";"):
        k, _, v = piece.strip().partition("=")
        if k == "tower_look":
            try:
                got = json.loads(unquote(v)).get("theme")
                return got if got in ("auto", "light", "dark") else ""
            except Exception:
                return ""
    return ""


def hear_look(srv, tell):
    """页面来取数时顺便听一下它选的深浅，好给下一次开的窗口配标题栏。只听，请求本身原样交给后端。"""
    served = srv.RequestHandlerClass

    class Ear(served):
        def do_GET(self):
            got = look_of(self.headers.get("Cookie"))
            if got:
                tell(got)
            served.do_GET(self)
    srv.RequestHandlerClass = Ear


def system_dark():
    """Windows 的应用主题是不是深色。"""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as k:
            return winreg.QueryValueEx(k, "AppsUseLightTheme")[0] == 0
    except (ImportError, OSError):
        return False


def tone_of(look):
    """这时候开出来的页面会是深色还是浅色：选定了就照选的，跟随系统就问系统。"""
    return look if look in CAP else "dark" if system_dark() else "light"


class Board:
    """主板窗口。只认自己的：窗口所在的进程必须是我启动的那个 Edge，或者是用我这个专用配置目录启动的 Edge。
    不再按窗口标题认——标题一样的窗口可能是另一个塔台（普通 / 调试）的，认错了退出时会把人家的关掉。
    认不出来的一律当作不是我的：宁可多开一个，也不碰别人的窗口。"""

    def __init__(self, new_url, tone=None):
        self.new_url = new_url
        self.tone, self.wears = tone or (lambda: tone_of("auto")), ""      # 开窗口时该用的深浅；现在开着的这一扇，标题栏用的是哪个
        self.proc = None
        self._lock = threading.Lock()   # 只护着 self.proc 的换手
        self._closing = {}              # 刚请它关、还没来得及消失的窗口：{句柄: 什么时候请的}。这几秒里不再当它开着
        self._until = 0.0     # 刚启动、窗口还没出来的这几秒，也算「开着」，免得连点开出两个
        self._worn = None     # 正由一条线程看着图标的那扇窗口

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
            self._dress(hwnd)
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
                self.wears = self.tone()
                return subprocess.Popen([
                    edge, "--app=" + self.new_url(), "--window-size=%d,%d" % (w, h), "--window-position=%d,%d" % (x, y),
                    "--user-data-dir=" + profile_dir(),
                    "--disable-features=Translate,msEdgeTranslate", "--no-first-run", "--no-default-browser-check",
                    "--disable-sync", "--disable-extensions",
                    # 标题栏是 Edge 自己画的，系统的 DWMWA_CAPTION_COLOR 管不到它；这个参数管得到，只在启动时认，只影响这个专用配置目录
                    "--install-autogenerated-theme=%d,%d,%d" % CAP[self.wears]])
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

    def _dress(self, hwnd):
        """给这扇窗口换上塔台的图标，一直看到它关掉：网页图标载入以后，Edge 会把自己那枚小的设回来。"""
        if self._worn == hwnd:
            return
        self._worn, pid = hwnd, W.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))

        def mind():
            t0, now, confirm_at, nudged = time.time(), W.DWORD(), 0.0, set()
            try:
                while self._worn == hwnd and user32.IsWindow(hwnd):
                    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(now))
                    if now.value != pid.value:        # 窗口关了，句柄又被别的程序拿去用：不碰
                        break
                    t = time.time()
                    if wear_badge(hwnd):
                        confirm_at = t + 0.8          # 刚拦下 Edge 覆盖：0.8s 后无闪屏补发一次重绘，兜住 Win11 任务栏竞态
                    else:
                        for mark in (3.0, 9.0):
                            if mark not in nudged and t - t0 >= mark:
                                nudged.add(mark)
                                confirm_at = t
                        if confirm_at and t >= confirm_at:
                            confirm_at = 0.0
                            wear_badge(hwnd, force=True)
                    time.sleep(0.2 if t - t0 < 8 else 2)
            except Exception:
                crash_note()
            finally:
                if self._worn == hwnd:
                    self._worn = None
        threading.Thread(target=mind, daemon=True).start()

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
                    ws = self.windows()
                    if ws:                         # 窗口出来了：启动保护到此为止（下面 finally 里清掉）。
                        self._dress(ws[0][0])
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


# ====================================================================
# 胶囊上写什么：从各项目的读数里挑出最急的。只算数据，不碰窗口，好测
# ====================================================================
_PRE = re.compile(r"^塔台[里上]?[：:]\s*")
_CUT = re.compile(r"^(.{4,}?)([？?]|[：:。；])(.+)$")
_TWO = re.compile(r"(?:^|[；;。\s])(?:二[、.．]|2[、.．)）])")
LOST = "未初始化"     # 扫描器找不到信箱文件夹时给的状态


def _head_of(text):
    """一件事的头半句。和主板任务表同一个切法：到第一个问号、冒号或句号为止。"""
    s = " ".join(_PRE.sub("", str(text or "")).split())
    m = _CUT.match(s)
    return m.group(1) + (m.group(2) if m.group(2) in "？?" else "") if m else s


def _sp(s):
    """名字以字母数字结尾时，后面接中文要空一格。"""
    return s + " " if s[-1:].isascii() and s[-1:].isalnum() else s


def _span(mins):
    if mins < 1:
        return "不到 1 分钟"
    if mins < 60:
        return "%d 分钟" % round(mins)
    return "%d 小时" % (mins // 60) if mins < 1440 else "%d 天" % round(mins / 1440)


def _names(labels):
    return "%d 个项目" % len(labels) if len(labels) > 2 else _sp("、".join(labels))


def capsule_view(vm, held=None, now=None, broken=False):
    """vm：后端给胶囊的那份读数（移出的、归档的已经不在里面）。
    held(root)：这个项目里前一步还没做完、因此还轮不到的步骤。broken：连着几次都没读到。

    亮橙色、算进数字的只有三样：卡着主线的、已经超时的、议事厅等用户定的。快到点的不算。
    几样同时有，只显示最急的：没接上 > 等你 > 卡住 > 在干活 > 歇着。"""
    now = now or datetime.now().astimezone()

    def late(due):
        dt = tower.parse_iso(due) if due else None
        if dt is None:
            return None
        if dt.tzinfo is None:
            dt = dt.astimezone()
        mins = (now - dt).total_seconds() / 60.0
        return mins if mins > 0 else None

    v = {"lit": [], "stuck": [], "work": [], "idle": [], "lost": [], "roots": []}
    for p in (vm or {}).get("projects") or []:
        if p.get("off"):
            continue
        root, label = str(p.get("root") or p.get("label") or ""), str(p.get("label") or "")
        if p.get("error") or p.get("status") == LOST:
            v["lost"].append(label)
            continue
        v["roots"].append(root)
        ms = {m.get("who"): m for m in p.get("members") or []}
        alias = p.get("aliases") or {}

        def name(w):
            return str((ms.get(w) or {}).get("alias") or alias.get(w) or w or "")

        def glyph(w):
            return str((ms.get(w) or {}).get("glyph") or (w or "?")[0])

        def add(kind, ident, title, who, tag, rank, over=None, age=0, key=None, g="", cn=False):
            v["lit"].append({"key": "|".join((root, kind, key or ident)), "root": root, "label": label, "kind": kind,
                             "id": ident, "title": title, "who": who, "tag": tag, "glyph": g, "cn": cn,
                             "over": over is not None, "_o": (rank, -(over or 0), -(age or 0))})
        for t in p.get("tasks") or []:
            hard, over = t.get("tier") == "blocking", late(t.get("due"))
            if not hard and over is None:
                continue
            many = len(t.get("items") or []) > 1 or bool(_TWO.search(str(t.get("need") or "")))
            add("task", str(t.get("id")), (t.get("sub") or "几件事要你定") if many else _head_of(t.get("need")), name(t.get("from")),
                "要你批准" if t.get("gate") else "卡着主线" if hard else "超时 " + _span(over),
                0 if hard else 1, over, t.get("age_min"), g=glyph(t.get("from")))
        for t in (p.get("discuss") or {}).get("topics") or []:
            st, rnd = t.get("state"), t.get("round") or 0
            if st == "verdict" or (st in ("sealed", "open") and not t.get("pending")):
                tag = "等你定案" if st == "verdict" or (st == "open" and rnd >= (t.get("max") or 0)) else \
                    "等你开封" if st == "sealed" else "等你开第 %d 轮" % (rnd + 1)
                add("hall", str(t.get("id")), str(t.get("title") or ""), "议事厅", tag, 3,
                    key="%s|%s|%s" % (t.get("id"), st, rnd), g="议", cn=True)
        steps = [x for x in p.get("mine_steps") or [] if late(x.get("due")) is not None]
        wait = (held(root) if held and steps else None) or ()
        for x in steps:
            if x.get("status") == "todo" and x.get("key") in wait:
                continue                      # 前一步还没做完，轮不到用户，不催
            over = late(x["due"])
            add("step", str(x.get("key")), str(x.get("title") or ""), "路线", "超时 " + _span(over), 1, over, g="路", cn=True)
        if not p.get("relay"):                # 人工接力的项目，信没读是常态，不算卡住
            for w, m in ms.items():
                if m.get("st") == "stuck":
                    v["stuck"].append({"root": root, "label": label, "id": w, "title": name(w), "glyph": glyph(w),
                                       "doing": str(m.get("doing") or "")})
        v["work" if any(m.get("st") == "working" for m in ms.values()) else "idle"].append(label)
    v["lit"].sort(key=lambda x: x.pop("_o"))
    v["lv"] = "wire" if broken or (v["lost"] and not v["roots"]) else "wait" if vm is None else "empty" if not v["roots"] else \
        "need" if v["lit"] else "stuck" if v["stuck"] else "run" if v["work"] else "quiet"
    return v


def view_head(v):
    n = len(v["stuck"])
    return {"wire": "信箱没接上", "empty": "还没有项目", "wait": "正在读信箱", "need": "%d 件事等你" % len(v["lit"]),
            "stuck": "%d 位卡住了" % n if n > 1 else "有人卡住了"}.get(v["lv"], "没有事等你")


def view_rest(v):
    """小卡最底下那一行：上面没列出来的项目怎么样。[(文字, 要不要标红)]"""
    if v["lv"] == "wire":
        return [("正在自动重试", False)]
    if v["lv"] in ("empty", "wait"):
        return [("打开塔台，加一个就能用", False)] if v["lv"] == "empty" else []
    used = {x["label"] for x in (v["lit"] if v["lv"] == "need" else v["stuck"] if v["lv"] == "stuck" else [])}
    work, idle = [x for x in v["work"] if x not in used], [x for x in v["idle"] if x not in used]
    out = []
    if v["lost"]:
        out.append((_names(v["lost"]) + "读不到", True))
    if v["lv"] == "need" and v["stuck"]:
        who = [x["title"] for x in v["stuck"]]
        out.append((("%d 位成员" % len(who) if len(who) > 2 else _sp("、".join(who))) + "卡住了", True))
    if work:
        out.append((_names(work) + "在干活", False))
    if idle:
        out.append(("其余歇着" if work or used or v["lost"] else "都歇着", False))
    return out


def say_line(it):
    """来了一件新的，胶囊上说的那一句。"""
    if it["kind"] == "hall":
        return "议事厅交齐了，" + it["tag"]
    if it["over"] and it["tag"].startswith("超时"):
        return "路线上有一步超时了" if it["kind"] == "step" else _sp(it["who"]) + "的事超时了"
    return _sp(it["who"]) + "在等你"


class News:
    """哪些等用户的事是新冒出来的。刚启动、刚接入一个信箱时已经在那里的，不算新；同一件只算一次。"""

    def __init__(self):
        self.roots, self.seen = None, set()

    def feed(self, v):
        first = self.roots is None
        self.roots = self.roots or set()
        fresh = [x for x in v["lit"] if x["key"] not in self.seen and not first and x["root"] in self.roots]
        self.seen |= {x["key"] for x in v["lit"]}
        self.roots |= set(v["roots"])
        if first and not v["roots"]:
            self.roots = None                 # 头一次什么都没读到，不算见过
        return fresh


def tray_face(v, dodging=False):
    """托盘图标的样子，和鼠标停上去的那句话。"""
    lv = v["lv"] if v["lv"] in LEVELS else "quiet"
    return lv, "%s：%s%s" % (TITLE, view_head(v), "（全屏中，先藏着）" if dodging else "")


def menu_items(is_pill_hidden, muted, lan, auto_hide):
    """右键菜单，胶囊和托盘用同一份。[(文字, 动作名, 勾没勾)]，"-" 是分隔线，动作是列表就是下一层。"""
    out = [("打开塔台", "open", False)]
    if muted is not None:
        out.append(("提示音", "mute", not muted))
    if lan:
        out.append(("关掉「手机上看」", "lan_off", False))
    out.append(("显示胶囊" if is_pill_hidden else "藏起胶囊", "toggle_pill", False))
    out.append(("更多", [("全屏时自动藏", "auto_hide", bool(auto_hide)), ("重启塔台", "restart", False)], False))
    return out + ["-", ("退出塔台", "quit", False)]


# ====================================================================
# 有没有程序正在全屏：有的话胶囊先让开
# ====================================================================
WS_CAPTION, WS_THICKFRAME, WS_MAXIMIZE = 0x00C00000, 0x00040000, 0x01000000
EX_SKIP = 0x20 | 0x80 | 0x08000000      # 鼠标穿透的（显卡、聊天软件盖在最上面的那层）、工具窗、不抢焦点的，都不算
DESKTOP = ("Progman", "WorkerW")


def covers_screen(mon, work, wins):
    """wins：从最上面往下排的窗口 [(类名, 样式, 扩展样式, (左, 上, 右, 下))]。
    只看第一个把这块屏幕占满的窗口：没有标题栏的是全屏；有标题栏的只是最大化，不算；先碰到桌面也不算。"""
    def over(r, box):
        return r[0] <= box[0] and r[1] <= box[1] and r[2] >= box[2] and r[3] >= box[3]
    for cls, style, ex, r in wins:
        if ex & EX_SKIP:
            continue
        if cls in DESKTOP:
            return False
        if over(r, mon):
            framed = style & WS_CAPTION == WS_CAPTION or (style & WS_MAXIMIZE and style & WS_THICKFRAME)
            return not framed
        if over(r, work):
            return False
    return False


def windows_down():
    """从最上面往下，看得见的顶层窗口。自己的不算。"""
    out, me, buf = [], os.getpid(), ctypes.create_unicode_buffer(64)

    def each(h, _):
        try:
            if not user32.IsWindowVisible(h) or user32.IsIconic(h):
                return True
            pid, r, off = W.DWORD(), W.RECT(), ctypes.c_int(0)
            user32.GetWindowThreadProcessId(h, ctypes.byref(pid))
            if pid.value == me:
                return True
            dwmapi.DwmGetWindowAttribute(h, 14, ctypes.byref(off), 4)      # 14 = 被系统藏起来的（别的虚拟桌面、挂起的应用）
            if off.value:
                return True
            user32.GetWindowRect(h, ctypes.byref(r))
            if r.right - r.left < 200 or r.bottom - r.top < 200:
                return True
            user32.GetClassNameW(h, buf, 64)
            out.append((buf.value, user32.GetWindowLongW(h, -16) & 0xFFFFFFFF, user32.GetWindowLongW(h, -20) & 0xFFFFFFFF,
                        (r.left, r.top, r.right, r.bottom)))
        except Exception:
            pass
        return True
    user32.EnumWindows(ENUMPROC(each), 0)
    return out


# ====================================================================
# 胶囊长什么样：先排好版（每样东西在哪、点了去哪），再拿去画。单位都是没放大过的像素
# ====================================================================
CARD_W, DOT_H, ROW_H, HEAD_H = 344, 26, 57, 44
HUE = {"bg": 0xFF1B1D22, "text": 0xFFF2F3F5, "dim": 0xFFA5AAB4, "link": 0xFF8DB4FF, "red": 0xFFFF8577, "need": 0xFFF7A14C,
       "run": 0xFF62CF9B, "quiet": 0xFF8F949E, "hover": 0x17FFFFFF, "line": 0x1AFFFFFF, "rim": 0x26FFFFFF}


def lay_dot(v, say, measure):
    """平时的一个点，或者展开说的那一句。返回 (宽, 高, 画什么, 点哪里)。"""
    lv = "need" if say and say.get("item") else v["lv"]
    word = say["text"] if say else {"need": str(len(v["lit"])), "wire": "没接上", "empty": "还没有项目"}.get(lv, "")
    x, ops = 17.0, [("mark", lv, 17.0, DOT_H / 2)]
    x += measure("!", 15, True) if lv == "stuck" else 9
    for s, c in ((word, "text"), ("调试中 · 真信箱" if SUFFIX and not say else "", "dim")):   # 调试盘里主板是假数据，胶囊仍是真信箱，写明白
        if s:
            w = min(measure(s, 13, True), CARD_W - 34 - 16)
            ops.append(("text", s, x + 7, 0, w + 1, DOT_H, 13, True, c, 0))
            x += 7 + w
    return x + 17, DOT_H, ops, [(0, 0, x + 17, DOT_H, "say" if say else "open", say.get("item") if say else None)]


def lay_card(v, down, measure):
    """停上去长成的小卡：最多三件，多的合成一行，最底下一行说其余的项目。
    down：胶囊停在屏幕下边，整张卡倒过来排，卡头留在贴边的那一头，停上去再点不会误点到某一件。"""
    blocks = [(HEAD_H, [("mark", v["lv"], 18, 22), ("text", view_head(v), 36 if v["lv"] != "stuck" else 33, 12, 190, 20, 13, True, "text", 0),
                        ("go", 312, 22)], [(0, 0, CARD_W, HEAD_H, "open", None)])]
    rows = []
    if v["lv"] == "need":
        for x in v["lit"][:3]:
            rows.append((x["glyph"], x["cn"], x["title"], " · ".join(s for s in (x["label"], x["who"], x["tag"]) if s),
                         {"to": x["kind"], "root": x["root"], "id": x["id"]}))
    elif v["lv"] == "stuck":
        for x in v["stuck"][:3]:
            rows.append((x["glyph"], False, x["title"], " · ".join(s for s in (x["label"], x["doing"]) if s),
                         {"to": "member", "root": x["root"], "id": x["id"]}))
    for g, cn, title, sub, to in rows:
        blocks.append((ROW_H, [("glyph", g, 18, 16, cn), ("text", title, 52, 7, 274, 22.5, 15, True, "text", 0),
                               ("text", sub, 52, 29.5, 274, 19.5, 13, False, "dim", 0)], [(8, 0, CARD_W - 16, ROW_H, "go", to)]))
    more = len(v["lit"] if v["lv"] == "need" else v["stuck"] if v["lv"] == "stuck" else []) - len(rows)
    if more > 0:
        blocks.append((33.5, [("text", "还有 %d %s" % (more, "件" if v["lv"] == "need" else "位"), 52, 7, 274, 19.5, 13, False, "link", 0)],
                       [(8, 0, CARD_W - 16, 33.5, "go", {"to": "tasks"} if v["lv"] == "need" else None)]))
    foot = view_rest(v)
    if foot:
        ops, x, line = [], 18.0, 0
        for k, (s, red) in enumerate(foot):                 # 一段一段接着写，这一行放不下就换行，不截断
            s += "，" if k < len(foot) - 1 else ""
            w = measure(s, 13, False)
            if x > 18 and x + w > CARD_W - 18:
                x, line = 18.0, line + 1
            ops.append([s, x, line, min(w, CARD_W - 18 - x) + 1, "red" if red else "dim"])
            x += w
        body = 19.5 * (line + 1)
        top = (14 if down else 17) if rows else (14 if down else -6)
        h = body + (31 if rows else 8)
        out = [("text", s, x, top + n * 19.5, w, 19.5, 13, False, c, 0) for s, x, n, w, c in ops]
        if rows:
            out.append(("line", 18, 14 + body + 10 if down else 6, CARD_W - 36))
        blocks.append((h, out, []))
    elif rows:
        blocks.append((8, [], []))
    y, ops, zones = 0.0, [], []
    for h, os_, zs in reversed(blocks) if down else blocks:
        for o in os_:
            k = {"mark": 3, "text": 3, "go": 2, "glyph": 3, "line": 2}[o[0]]
            ops.append(o[:k] + (o[k] + y,) + o[k + 1:])
        zones += [(z[0], z[1] + y) + z[2:] for z in zs]
        y += h
    return CARD_W, y, ops, zones


def ease(t):
    """定稿里那条弹簧曲线 cubic-bezier(.32, .72, 0, 1)：起步快，收得慢。"""
    if t <= 0 or t >= 1:
        return 0.0 if t <= 0 else 1.0
    lo, hi = 0.0, 1.0
    for _ in range(18):
        u = (lo + hi) / 2
        if 0.96 * (1 - u) * (1 - u) * u + u * u * u < t:
            lo = u
        else:
            hi = u
    return 2.16 * (1 - u) * (1 - u) * u + 3 * (1 - u) * u * u + u * u * u


# ====================================================================
# 画笔（只在 Windows 上）：GDI+ 画到一块带透明度的位图上，整块交给系统当窗口的样子。边缘是平滑的，不用裁窗口
# ====================================================================
class Sheet:
    """一块画布：w×h，自上而下，预乘透明度。"""

    def __init__(self, w, h):
        self.w, self.h = w, h
        self.dc, self.bmp, self.old, self.img, self.g = None, None, None, ctypes.c_void_p(), ctypes.c_void_p()
        bmi, bits = BITMAPINFOHEADER(ctypes.sizeof(BITMAPINFOHEADER), w, -h, 1, 32, 0, 0, 0, 0, 0, 0), ctypes.c_void_p()
        self.dc = gdi32.CreateCompatibleDC(None)
        self.bmp = gdi32.CreateDIBSection(self.dc, ctypes.byref(bmi), 0, ctypes.byref(bits), None, 0)
        if not self.dc or not self.bmp:
            self.free()
            raise OSError("画布没建成：%d×%d" % (w, h))
        self.old = gdi32.SelectObject(self.dc, self.bmp)
        gdip.GdipCreateBitmapFromScan0(w, h, w * 4, 0xE200B, bits, ctypes.byref(self.img))      # 32 位，预乘透明度
        gdip.GdipGetImageGraphicsContext(self.img, ctypes.byref(self.g))
        gdip.GdipSetSmoothingMode(self.g, 4)
        gdip.GdipSetPixelOffsetMode(self.g, 4)
        gdip.GdipSetInterpolationMode(self.g, 5)

    def free(self):
        if self.g:
            gdip.GdipDeleteGraphics(self.g)
        if self.img:
            gdip.GdipDisposeImage(self.img)
        if self.old:
            gdi32.SelectObject(self.dc, self.old)
        if self.bmp:
            gdi32.DeleteObject(self.bmp)
        if self.dc:
            gdi32.DeleteDC(self.dc)
        self.dc = self.bmp = self.old = None
        self.img, self.g = ctypes.c_void_p(), ctypes.c_void_p()


class Ink:
    """字体、量字、画形状。只在胶囊那一条线程里用。"""
    FACES = {"ui": ("Microsoft YaHei UI", "Microsoft YaHei", "Segoe UI"), "latin": ("Georgia", "Times New Roman"),
             "song": ("Noto Serif SC", "Source Han Serif SC", "STZhongsong", "SimSun", "Microsoft YaHei UI")}

    def __init__(self):
        self.token = ctypes.c_size_t()
        start = GpStartup(1, None, False, False)
        if gdip.GdiplusStartup(ctypes.byref(self.token), ctypes.byref(start), None):
            raise OSError("GDI+ 没起来")
        self.families, self.fonts, self.widths = {}, {}, {}
        base_fmt, self.fmt = ctypes.c_void_p(), ctypes.c_void_p()
        gdip.GdipStringFormatGetGenericTypographic(ctypes.byref(base_fmt))
        gdip.GdipCloneStringFormat(base_fmt, ctypes.byref(self.fmt))
        gdip.GdipSetStringFormatFlags(self.fmt, 0x4 | 0x800 | 0x1000 | 0x4000)     # 不换行，量字时算上结尾的空格
        gdip.GdipSetStringFormatTrimming(self.fmt, 3)                              # 放不下就用省略号收尾
        gdip.GdipSetStringFormatLineAlign(self.fmt, 1)
        self.probe = Sheet(8, 8)

    def font(self, px, bold, face="ui"):
        key = (round(px, 2), bold, face)
        if key not in self.fonts:
            if face not in self.families:
                fam = ctypes.c_void_p()
                for name in self.FACES[face]:
                    if gdip.GdipCreateFontFamilyFromName(name, None, ctypes.byref(fam)) == 0:
                        break
                else:
                    gdip.GdipGetGenericFontFamilySansSerif(ctypes.byref(fam))
                self.families[face] = fam
            f = ctypes.c_void_p()
            if gdip.GdipCreateFont(self.families[face], px, 1 if bold else 0, 2, ctypes.byref(f)):
                gdip.GdipCreateFont(self.families[face], px, 0, 2, ctypes.byref(f))
            self.fonts[key] = f
        return self.fonts[key]

    def measure(self, s, px, bold):
        key = (s, round(px, 2), bold)
        if key not in self.widths:
            if len(self.widths) > 600:
                self.widths.clear()
            box = RectF()
            gdip.GdipSetTextRenderingHint(self.probe.g, 3 if px < 20 else 4)
            gdip.GdipSetStringFormatAlign(self.fmt, 0)
            gdip.GdipMeasureString(self.probe.g, s, len(s.encode("utf-16-le")) // 2, self.font(px, bold), ctypes.byref(RectF(0, 0, 4000, 200)),
                                   self.fmt, ctypes.byref(box), None, None)
            self.widths[key] = box.w
        return self.widths[key]

    def text(self, g, s, x, y, w, h, px, bold, color, align=0, face="ui"):
        b = ctypes.c_void_p()
        gdip.GdipCreateSolidFill(color, ctypes.byref(b))
        gdip.GdipSetTextRenderingHint(g, 3 if px < 20 else 4)
        gdip.GdipSetStringFormatAlign(self.fmt, align)
        gdip.GdipDrawString(g, s, len(s.encode("utf-16-le")) // 2, self.font(px, bold, face), ctypes.byref(RectF(x, y, w, h)), self.fmt, b)
        gdip.GdipDeleteBrush(b)

    @staticmethod
    def round_path(x, y, w, h, r):
        p, d = ctypes.c_void_p(), max(0.1, min(2 * r, w, h))
        gdip.GdipCreatePath(0, ctypes.byref(p))
        for ax, ay, a in ((x, y, 180), (x + w - d, y, 270), (x + w - d, y + h - d, 0), (x, y + h - d, 90)):
            gdip.GdipAddPathArc(p, ax, ay, d, d, a, 90)
        gdip.GdipClosePathFigure(p)
        return p

    def round_rect(self, g, x, y, w, h, r, fill=None, edge=None, width=1.0):
        p, t = self.round_path(x, y, w, h, r), ctypes.c_void_p()
        if fill is not None:
            gdip.GdipCreateSolidFill(fill, ctypes.byref(t))
            gdip.GdipFillPath(g, t, p)
            gdip.GdipDeleteBrush(t)
        if edge is not None:
            gdip.GdipCreatePen1(edge, width, 2, ctypes.byref(t))
            gdip.GdipDrawPath(g, t, p)
            gdip.GdipDeletePen(t)
        gdip.GdipDeletePath(p)

    def strokes(self, g, pts, color, width):
        t = ctypes.c_void_p()
        gdip.GdipCreatePen1(color, width, 2, ctypes.byref(t))
        gdip.GdipSetPenLineCap197819(t, 2, 2, 2)            # 两头是圆的
        gdip.GdipSetPenLineJoin(t, 2)
        arr = (PointF * len(pts))(*[PointF(x, y) for x, y in pts])
        gdip.GdipDrawLines(g, t, arr, len(pts))
        gdip.GdipDeletePen(t)

    def stamp(self, g, sheet, x, y, alpha):
        """把画好的内容盖上去，带一层淡入。"""
        attr = None
        if alpha < 0.995:
            attr, m = ctypes.c_void_p(), (ctypes.c_float * 25)(*[1.0 if k % 6 == 0 else 0.0 for k in range(25)])
            m[18] = max(0.0, alpha)
            gdip.GdipCreateImageAttributes(ctypes.byref(attr))
            gdip.GdipSetImageAttributesColorMatrix(attr, 0, True, ctypes.byref(m), None, 0)
        gdip.GdipDrawImageRectRect(g, sheet.img, x, y, sheet.w, sheet.h, 0, 0, sheet.w, sheet.h, 2, attr, None, None)
        if attr:
            gdip.GdipDisposeImageAttributes(attr)

    def paint(self, g, ops, zones, hot, s):
        """照排好的版画。hot：鼠标正停着的那一块。s：放大倍数。"""
        hz = zones[hot] if hot is not None and hot < len(zones) else None
        if hz and hz[4] == "go":
            self.round_rect(g, hz[0] * s, hz[1] * s, hz[2] * s, hz[3] * s, 12 * s, fill=HUE["hover"])
        for o in ops:
            if o[0] == "text":
                _, t, x, y, w, h, px, bold, c, al = o
                self.text(g, t, x * s, y * s, w * s, h * s, px * s, bold, HUE[c], al)
            elif o[0] == "glyph":
                _, t, x, y, cn = o
                if cn:
                    self.text(g, t, (x - 4) * s, y * s, 30 * s, 24 * s, 13 * s, False, HUE["dim"], 1)
                else:
                    self.text(g, t, (x - 4) * s, y * s, 30 * s, 24 * s, 20 * s, True, HUE["text"], 1, "latin" if t.isascii() else "song")
            elif o[0] == "line":
                self.round_rect(g, o[1] * s, o[2] * s, o[3] * s, max(1, round(s)), 0.01, fill=HUE["line"])
            elif o[0] == "go":
                c = HUE["text"] if hz and hz[4] == "open" else HUE["dim"]
                self.text(g, "打开塔台", (o[1] - 90) * s, (o[2] - 10) * s, 90 * s, 20 * s, 13 * s, False, c, 2)
                self.strokes(g, [((o[1] + 4 + a) * s, (o[2] + b) * s) for a, b in ((3.75, -2.9), (6.67, 0), (3.75, 2.9))], c, 1.3 * s)
            elif o[0] == "mark":
                _, lv, x, cy = o
                if lv == "stuck":
                    self.text(g, "!", x * s, (cy - 11) * s, 14 * s, 22 * s, 15 * s, True, HUE["red"], 0)
                elif lv in ("need", "run"):
                    self.round_rect(g, x * s, (cy - 4.5) * s, 9 * s, 9 * s, 4.5 * s, fill=HUE[lv])
                else:                                       # 空心圈：歇着是灰的，没接上是红的
                    self.round_rect(g, (x + 1) * s, (cy - 3.5) * s, 7 * s, 7 * s, 3.5 * s, edge=HUE["red" if lv == "wire" else "quiet"], width=2 * s)


# ====================================================================
# 胶囊窗口（Windows）：自己一条线程、自己的消息循环，和托盘一样
# ====================================================================
def screens():
    """接着的屏幕：[{名字, 整块, 去掉任务栏的那块, 是不是主屏, 放大倍数}]。"""
    out, back = [], None

    def each(h, _dc, _r, _p):
        mi = MONITORINFOEXW()
        mi.cbSize = ctypes.sizeof(mi)
        if user32.GetMonitorInfoW(h, ctypes.byref(mi)):
            x, y = W.UINT(96), W.UINT(96)
            try:
                shcore.GetDpiForMonitor(h, 0, ctypes.byref(x), ctypes.byref(y))
            except Exception:
                pass
            out.append({"name": mi.szDevice, "mon": (mi.rcMonitor.left, mi.rcMonitor.top, mi.rcMonitor.right, mi.rcMonitor.bottom),
                        "work": (mi.rcWork.left, mi.rcWork.top, mi.rcWork.right, mi.rcWork.bottom), "main": bool(mi.dwFlags & 1),
                        "s": max(1.0, x.value / 96.0)})
        return True
    try:
        back = user32.SetThreadDpiAwarenessContext(-4)      # 哪条线程来问都给真实像素，不给系统换算过的
    except Exception:
        pass
    try:
        user32.EnumDisplayMonitors(None, None, MONPROC(each), 0)
    finally:
        if back:
            user32.SetThreadDpiAwarenessContext(back)
    return out


def edge_map(all_):
    """Edge 认的那张屏幕图：每块屏幕先按自己的放大倍数缩小，再从主屏开始一块挨一块重新拼。返回 {屏幕名: 左上角}。
    几块屏幕倍数不一样时，这和「拿真实像素直接除以倍数」不是一回事：150% 的副屏接在 1920 宽的主屏右边，
    左边缘还是 1920，不是 1280。拼法照 Chromium 的 ui/display/win/scaling_util.cc 和 display_layout.cc。"""
    def size(m):
        (l, t, r, b), s = m["mon"], m["s"]
        return math.ceil(r / s) - math.floor(l / s), math.ceil(b / s) - math.floor(t / s)

    def along(p0, p1, c0, c1, ps, cs, pw, cw):
        """沿着相接的那条边，副屏错开多少。p、c 是两块屏幕在这条边上的起止（真实像素），pw、cw 是缩小后的长度。"""
        if p1 == c1 and c0 != p0:
            off = pw - cw
        elif p0 <= c0 <= p1:
            off = math.floor((c0 - p0) / ps)
        elif p0 <= c1 <= p1:
            off = pw - math.floor((p1 - c1) / ps) - cw
        else:
            off = math.floor((c0 - p0) / cs)
        return max(-cw, min(pw, off))

    at = {m["name"]: (m["mon"][0] / m["s"], m["mon"][1] / m["s"]) for m in all_}      # 谁也不挨着的，就这么算
    todo = [m for m in all_ if m["mon"][:2] == (0, 0)][:1]
    rest = [m for m in all_ if m not in todo]
    while todo:
        p = todo.pop()
        (pl, pt, pr, pb), (px, py), (pw, ph) = p["mon"], at[p["name"]], size(p)
        for c in list(rest):
            (l, t, r, b), (w, h) = c["mon"], size(c)
            if (l == pr or r == pl) and t <= pb and pt <= b and t != pb and not (b == pt and l == pr):      # 只碰着一个角时算哪边，也照它的
                at[c["name"]] = (px + pw if l == pr else px - w, py + along(pt, pb, t, b, p["s"], c["s"], ph, h))
            elif (t == pb or b == pt) and l <= pr and pl <= r:
                at[c["name"]] = (px + along(pl, pr, l, r, p["s"], c["s"], pw, w), py + ph if t == pb else py - h)
            else:
                continue
            rest.remove(c)
            todo.append(c)
    return at


def pick_screen(all_, name):
    """记住的那块屏幕；拔掉了就先用主屏，插回来再回去。"""
    return next((m for m in all_ if m["name"] == name), None) or next((m for m in all_ if m["main"]), None) or \
        (all_[0] if all_ else {"name": "", "mon": (0, 0, 1280, 720), "work": (0, 0, 1280, 720), "main": True, "s": 1.0})


def rest_at(scr, dock, xfrac, w, h):
    """w×h（实际像素）停在这块屏幕的哪儿：贴着上边或下边，不压任务栏，不出屏幕。"""
    (l, t, r, b), s = scr["work"], scr["s"]
    x = max(l + 8 * s, min(r - w - 8 * s, l + (r - l) * xfrac - w / 2.0))
    return round(x), round(t + 6 * s) if dock == "top" else round(b - 6 * s) - h     # 贴边的那一头先取整，长高长矮都不挪


def popup_menu(hwnd, items, up=False):
    """在鼠标那儿弹出一份菜单，返回选中的动作名；没选就是 None。"""
    names = {}

    def fill(m, rows):
        for it in rows:
            if it == "-":
                user32.AppendMenuW(m, 0x800, 0, None)
            elif isinstance(it[1], list):
                sub = user32.CreatePopupMenu()
                fill(sub, it[1])
                user32.AppendMenuW(m, 0x10, sub, it[0])
            else:
                names[len(names) + 1] = it[1]
                user32.AppendMenuW(m, 0x8 if it[2] else 0, len(names), it[0])
        return m
    m, pt = fill(user32.CreatePopupMenu(), items), W.POINT()
    user32.SetMenuDefaultItem(m, 1, 0)
    user32.GetCursorPos(ctypes.byref(pt))
    user32.SetForegroundWindow(hwnd)        # 不这样做，点菜单外面菜单不会消失
    cmd = user32.TrackPopupMenu(m, 0x100 | 0x80 | 0x2 | (0x20 if up else 0), pt.x, pt.y, 0, hwnd, None)
    user32.PostMessageW(hwnd, WM_NULL, 0, 0)
    user32.DestroyMenu(m)
    return names.get(cmd)


class Pill:
    """桌面小胶囊。三种样子：dot 平时一个点，say 展开说一句，card 停上去长成的小卡。
    外面往里送的（feed、say、set_hidden、set_auto）都只排个队，真正的动作在胶囊自己这条线程里做；
    点了什么从 on_event(名字, 附带) 出去，那边也只该做「往队列里放一句话」这种事。"""
    HOVER, LEAVE, SAY_LEAVE, NEWS, MOVE, FADE = 0.25, 0.28, 1.2, 5.0, 0.42, 0.25

    def __init__(self, on_event, menu, saved, clock=time.monotonic):
        self.on_event, self.menu, self.clock = on_event, menu, clock
        self.dock, self.xfrac, self.screen = saved["dock"], saved["xfrac"], saved["screen"]
        self.hidden, self.auto = saved["pill_hidden"], saved["auto_hide"]
        self.v, self.mode, self.told = capsule_view(None), "dot", None
        self.dodging, self.pend, self.quiet = False, [], False
        self.inside, self.hot, self.press, self.drag = False, None, None, None
        self.due, self.todo = {}, collections.deque()
        self.hwnd, self.ok, self.ink, self.sheet, self.page, self.page_key = None, False, None, None, None, None
        self.scr, self.zones, self.size = None, [], (0, 0)
        self.box, self.goal, self.move = None, None, None    # 现在的 (x, y, 宽, 高, 圆角, 阴影)，要去的，正在去的
        self.opacity, self.fade, self.fresh = 0.0, None, 0.0
        self.shown, self.calm, self.brisk = False, False, False
        self._ready, self._thread = threading.Event(), None

    # ---- 外面调的，哪条线程都行 ----
    def start(self):
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        self._ready.wait(5)
        return self.ok

    def _ask(self, fn, *a):
        self.todo.append((fn, a))
        if self.hwnd:
            user32.PostMessageW(self.hwnd, WM_NULL, 0, 0)

    def feed(self, v, fresh=(), quiet=False):
        self._ask(self._feed, v, list(fresh), quiet)

    def say(self, text, item=None, ms=1800, then=None):
        self._ask(self._say, text, item, ms / 1000.0, then)

    def set_hidden(self, on):
        self._ask(self._set, "hidden", bool(on))

    def set_auto(self, on):
        self._ask(self._set, "auto", bool(on))

    def stop(self):
        if self.hwnd:
            user32.PostMessageW(self.hwnd, WM_CLOSE, 0, 0)
        if self._thread and self._thread is not threading.current_thread():
            self._thread.join(2)

    def anchor(self):
        """塔台窗口该贴着哪儿开：(屏幕, 胶囊中线, 停在上边还是下边)。藏着的时候没有中线。"""
        scr = self.scr or {"work": (0, 0, 1280, 720), "s": 1.0}
        l, _t, r, _b = scr["work"]
        return scr, None if self.hidden else l + (r - l) * self.xfrac, self.dock

    # ---- 以下都在胶囊线程里 ----
    def _visible(self):
        return not self.hidden and not self.dodging

    def _feed(self, v, fresh, quiet):
        self.v, self.quiet = v, quiet
        if fresh and not self.hidden and not quiet:
            if self.dodging:
                self.pend += fresh                          # 全屏时先攒着，退出来再说
            elif self.mode != "card" and not self.drag:
                self._news(fresh, self.told["n"] if self.mode == "say" and self.told and self.told.get("n") else 0)
        self._draw()

    def _news(self, items, had=0):
        n = len(items) + had
        item = {"to": items[0]["kind"], "root": items[0]["root"], "id": items[0]["id"]} if n == 1 else {"to": "tasks"}
        self._say(say_line(items[0]) if n == 1 else "%d 件新的在等你" % n, item, self.NEWS, None, n)

    def _say(self, text, item, sec, then=None, n=0):
        if not self._visible() or self.drag:
            return then() if then else None
        self.told, self.mode = {"text": text, "item": item, "n": n}, "say"
        self.due.pop("card", None)
        self.due["end"] = self.clock() + sec
        if then:
            self.due["then"], self._then = self.clock() + max(0.2, sec - 0.1), then
        self._draw()

    def _set(self, name, on):
        setattr(self, name, on)
        if name == "hidden" and not on:
            self.mode, self.told = "dot", None
        if name == "auto":
            self._watch()
        self._draw()

    def _to_dot(self, now=False):
        self.mode, self.told = "dot", None
        for k in ("card", "back", "end"):
            self.due.pop(k, None)
        self._draw(now)

    def _due(self):
        t = self.clock()
        for k in [k for k, at in self.due.items() if at <= t]:
            self.due.pop(k, None)
            if k == "card" and self.mode == "dot" and self.inside and not self.drag and self._visible():
                self.mode = "card"
                self._draw()
            elif k == "back" and self.mode == "card":
                self._to_dot()
            elif k == "end" and self.mode == "say":
                if self.inside:
                    self.due["end"] = t + 0.5               # 鼠标还停在这句话上：先不收
                else:
                    self._to_dot()
            elif k == "then":
                self._then()
            elif k == "watch":
                self.due["watch"] = t + 0.6
                self._watch()
            elif k == "pend":
                alive = {x["key"] for x in self.v["lit"]}
                items, self.pend = [x for x in self.pend if x["key"] in alive], []
                if items and not self.quiet:
                    self._news(items)

    def _watch(self):
        """有没有程序正在全屏；顺手把自己留在最上面。"""
        on = bool(self.auto and not self.hidden and self.scr and covers_screen(self.scr["mon"], self.scr["work"], windows_down()))
        if on != self.dodging:
            self.dodging = on
            if on:
                if self.drag:
                    user32.ReleaseCapture()
                self.drag, self.inside = None, False
                self._to_dot()
            elif self.pend:
                self.due["pend"] = self.clock() + 0.45
            self._draw()
            self.on_event("dodge", on)
        if self.shown and self._visible():
            user32.SetWindowPos(self.hwnd, W.HWND(-1), 0, 0, 0, 0, 0x13)
        if self.inside and not self.drag and self._hit(*self._cursor()) is None and not self._over():
            self._leave()

    @staticmethod
    def _cursor():
        pt = W.POINT()
        user32.GetCursorPos(ctypes.byref(pt))
        return pt.x, pt.y

    def _over(self):
        (x, y), b = self._cursor(), self.box or (0, 0, 0, 0)
        return b[0] - 2 <= x <= b[0] + b[2] + 2 and b[1] - 2 <= y <= b[1] + b[3] + 2

    def _hit(self, x, y):
        """屏幕上这一点落在哪一块上。"""
        if not self.box or not self.scr:
            return None
        s, (cw, ch) = self.scr["s"], self.size
        px = (x - self.box[0] - (self.box[2] - cw * s) / 2.0) / s
        py = (y - (self.box[1] if self.dock == "top" else self.box[1] + self.box[3] - ch * s)) / s
        for k, z in enumerate(self.zones):
            if z[0] <= px <= z[0] + z[2] and z[1] <= py < z[1] + z[3]:
                return k
        return None

    # ---- 画 ----
    def _draw(self, now=False):
        """内容或位置变了：排版、画好内容，再决定是直接到位还是长过去。"""
        if not self.hwnd:
            return
        if not self.drag:
            self.scr = pick_screen(screens(), self.screen)
        s = self.scr["s"]

        def measure(t, px, bold):
            return self.ink.measure(t, px * s, bold) / s
        if self.mode == "card":
            w, h, ops, zones = lay_card(self.v, self.dock == "bottom", measure)
        else:
            w, h, ops, zones = lay_dot(self.v, self.told if self.mode == "say" else None, measure)
        self.zones, self.size = zones, (w, h)
        if self.hot is not None and self.hot >= len(zones):
            self.hot = None
        key = repr((ops, s, self.hot))
        if key != self.page_key:
            pw, ph = max(1, math.ceil(w * s)), max(1, math.ceil(h * s))
            if self.page is None or (self.page.w, self.page.h) != (pw, ph):
                if self.page:
                    self.page.free()
                self.page = Sheet(pw, ph)
            gdip.GdipGraphicsClear(self.page.g, 0)
            self.ink.paint(self.page.g, ops, zones, self.hot, s)
            if self.page_key and self.page_mode != self.mode and not now and not self.calm:
                self.fresh = self.clock() + (0.09 if self.mode == "card" else 0.04)      # 新内容慢半拍淡进来
            self.page_key, self.page_mode = key, self.mode
        W_, H_ = round(w * s), round(h * s)
        if self.drag:
            cx, cy = self._cursor()
            x, y = round(cx - W_ / 2.0), round(cy - 13 * s)
        else:
            x, y = rest_at(self.scr, self.dock, self.xfrac, W_, H_)
        goal = (x, y, W_, H_, (22 if self.mode == "card" else 13) * s, (15 if self.mode == "card" else 3) * s)
        if goal != self.goal:
            self.goal = goal
            self.move = None if now or self.calm or self.box is None or self.drag or not self.shown else (self.clock(), self.box)
        if self.move is None:
            self.box = goal
        want = 1.0 if self._visible() else 0.0
        if self.opacity != want and (self.fade is None or self.fade[2] != want):
            self.fade = (self.clock(), self.opacity, want)
            if self.calm:
                self.opacity, self.fade = want, None
        self._frame()

    def busy(self):
        return bool(self.move or self.fade or self.clock() < self.fresh + 0.26)

    def _frame(self):
        """画一帧，交给系统。"""
        t = self.clock()
        if self.move:
            k = ease((t - self.move[0]) / self.MOVE)
            self.box = tuple(a + (b - a) * k for a, b in zip(self.move[1], self.goal)) if k < 1 else self.goal
            if k >= 1:
                self.move = None
        if self.fade:
            k = min(1.0, (t - self.fade[0]) / self.FADE)
            self.opacity = self.fade[1] + (self.fade[2] - self.fade[1]) * k
            if k >= 1:
                self.fade = None
        if self.opacity <= 0 and not self.fade:
            if self.shown:
                user32.ShowWindow(self.hwnd, 0)
                self.shown = False
            return
        x, y, w, h, r, shade = self.box
        s, m = self.scr["s"], math.ceil(shade) + 2
        ox, oy = math.floor(x) - m, math.floor(y) - m
        ww, hh = math.ceil(x + w) + m - ox, math.ceil(y + h) + m - oy
        if self.sheet is None or self.sheet.w < ww or self.sheet.h < hh:
            old = self.sheet
            self.sheet = Sheet(max(ww, old.w if old else 0), max(hh, old.h if old else 0))
            if old:
                old.free()
        g, bx, by = self.sheet.g, x - ox, y - oy
        gdip.GdipResetClip(g)
        gdip.GdipGraphicsClear(g, 0)
        n = max(1, int(shade))
        for k in range(1, n + 1):                           # 一圈一圈往外淡的影子
            a = int(255 * 0.17 * (1 - k / (n + 1.0)) ** 2)
            if a:
                e, d = k - 0.5, shade * 0.22 * k / n
                self.ink.round_rect(g, bx - e, by - e + d, w + 2 * e, h + 2 * e, r + e, edge=a << 24, width=1.35)
        self.ink.round_rect(g, bx, by, w, h, r, fill=HUE["bg"])
        p = self.ink.round_path(bx, by, w, h, r)
        gdip.GdipSetClipPath(g, p, 0)
        gdip.GdipDeletePath(p)
        cw, ch = self.page.w, self.page.h
        px = bx + (w - self.size[0] * s) / 2.0
        py = by if self.dock == "top" else by + h - self.size[1] * s
        self.ink.stamp(g, self.page, round(px), round(py), min(1.0, max(0.0, (t - self.fresh) / 0.26)) if self.fresh else 1.0)
        gdip.GdipResetClip(g)
        e = max(1.0, round(s)) / 2.0
        self.ink.round_rect(g, bx + e, by + e, w - 2 * e, h - 2 * e, r - e, edge=HUE["rim"], width=2 * e)
        gdip.GdipFlush(g, 1)
        blend = BLENDFUNCTION(0, 0, int(255 * self.opacity), 1)
        user32.UpdateLayeredWindow(self.hwnd, None, ctypes.byref(W.POINT(ox, oy)), ctypes.byref(W.SIZE(ww, hh)), self.sheet.dc,
                                   ctypes.byref(W.POINT(0, 0)), 0, ctypes.byref(blend), 2)
        if not self.shown:
            user32.ShowWindow(self.hwnd, 4)                 # 露面，但不抢正在用的窗口
            user32.SetWindowPos(self.hwnd, W.HWND(-1), 0, 0, 0, 0, 0x13)
            self.shown = True

    # ---- 鼠标 ----
    def _enter(self):
        self.inside = True
        self.due.pop("back", None)
        if self.mode == "dot" and not self.drag:
            self.due["card"] = self.clock() + self.HOVER

    def _leave(self):
        self.inside = False
        self.due.pop("card", None)
        if self.hot is not None:
            self.hot = None
            self._draw()
        if self.mode == "say":
            self.due["end"] = self.clock() + self.SAY_LEAVE
        elif self.mode == "card":
            self.due["back"] = self.clock() + self.LEAVE

    def _moved(self):
        x, y = self._cursor()
        if self.press and not self.drag:
            if self.press[3] and max(abs(x - self.press[0]), abs(y - self.press[1])) > 5 * self.scr["s"]:
                self.drag = True
                self.hot = None
                self._to_dot(True)
            return
        if self.drag:
            m = next((m for m in screens() if m["mon"][0] <= x < m["mon"][2] and m["mon"][1] <= y < m["mon"][3]), None)
            if m:
                self.scr, self.screen = m, m["name"]
            return self._draw(True)
        hot = self._hit(x, y)
        if hot != self.hot:
            self.hot = hot
            self._draw()

    def _drop(self):
        """松手：离哪边近停哪边，记住是哪块屏幕。"""
        x, y = self._cursor()
        l, t, r, b = self.scr["work"]
        self.dock = "top" if y < (t + b) / 2.0 else "bottom"
        self.xfrac = min(1.0, max(0.0, (x - l) / float(max(1, r - l))))
        self.drag, self.inside, self.goal = None, False, None
        self._draw()
        self.on_event("moved", (self.dock, self.xfrac, self.screen))

    def _click(self, k):
        z = self.zones[k]
        act, to = z[4], z[5]
        if act == "open" and self.v["lv"] == "wire":
            to = {"to": "wire"}
        user32.SetForegroundWindow(self.hwnd)               # 先接过焦点再交给塔台：页面靠「重新拿到焦点」知道该看新的一份了
        self.on_event("open", to)                           # 鼠标还停在这儿：移开再回来之前不长卡，免得盖住刚打开的塔台
        self._to_dot()

    def _open_menu(self):
        self.inside, self.press = False, None
        self._to_dot(True)
        name = popup_menu(self.hwnd, self.menu(), self.dock == "bottom")
        if name:
            self.on_event(name, None)

    def _proc(self, hwnd, msg, wp, lp):
        try:
            if msg == 0x0200:                               # 鼠标在动
                if not self.inside:
                    self._enter()
                    ev = TRACKMOUSEEVENT(ctypes.sizeof(TRACKMOUSEEVENT), 2, hwnd, 0)
                    user32.TrackMouseEvent(ctypes.byref(ev))
                self._moved()
                return 0
            if msg == 0x02A3:                               # 鼠标离开了
                if not self.press:
                    self._leave()
                return 0
            if msg == 0x0201:
                x, y = self._cursor()
                k = self._hit(x, y)
                if k is not None:
                    self.press = (x, y, k, self.zones[k][4] != "go")       # 卡里的某一件上按住不拖，免得误拖
                    self.due.pop("card", None)
                    user32.SetCapture(hwnd)
                return 0
            if msg == 0x0202:
                p, self.press = self.press, None
                was, k = self.drag, self._hit(*self._cursor())
                user32.ReleaseCapture()
                if was:
                    self._drop()
                elif p and k == p[2]:
                    self._click(k)
                return 0
            if msg == 0x0215 and self.drag and self.press:    # 拖到一半被系统打断：就停在这儿
                self.press = None
                self._drop()
                return 0
            if msg == WM_RBUTTONUP:
                self._open_menu()
                return 0
            if msg == 0x0021:                               # 点胶囊不抢正在用的窗口
                return 3
            if msg in (0x007E, 0x02E0, 0x001A):             # 换了分辨率、放大倍数，任务栏挪了
                self.goal = None
                self._ask(self._draw, True)
                return 0
            if msg == WM_CLOSE:
                user32.DestroyWindow(hwnd)
                return 0
            if msg == WM_DESTROY:
                user32.PostQuitMessage(0)
                return 0
        except Exception:
            crash_note()
        return user32.DefWindowProcW(hwnd, msg, wp, lp)

    def _run(self):
        try:
            try:
                user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))    # 每块屏幕按自己的放大倍数画，都是清楚的
            except Exception:
                pass
            flag = W.BOOL(True)
            user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(flag), 0)
            self.calm = not flag.value                      # 系统里关了动画效果：直接到位
            self.ink = Ink()
            self._cb = WNDPROC(self._proc)
            wc, inst, name = WNDCLASSW(), kernel32.GetModuleHandleW(None), "AgentMailroomTower24Pill" + SUFFIX
            wc.lpfnWndProc, wc.hInstance, wc.lpszClassName = self._cb, inst, name
            wc.hCursor = user32.LoadCursorW(None, ctypes.c_void_p(32649))
            user32.RegisterClassW(ctypes.byref(wc))
            # 分层 + 工具窗（不进任务栏，跨虚拟桌面都看得见）+ 总在最上 + 不抢焦点
            self.hwnd = user32.CreateWindowExW(0x80000 | 0x80 | 0x8 | 0x8000000, name, "塔台小胶囊", 0x80000000, 0, 0, 1, 1, None, None, inst, None)
            if self.hwnd:
                self.scr = pick_screen(screens(), self.screen)
                self.due["watch"] = self.clock() + 0.6
                self._draw(True)
                self.ok = True
        except Exception:
            crash_note()
        finally:
            self._ready.set()
        if not self.ok:
            return
        msg = W.MSG()
        while True:
            while user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):
                if msg.message == 0x0012:
                    self.hwnd = None
                    if self.brisk:
                        winmm.timeEndPeriod(1)
                    return
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
            try:
                while self.todo:
                    fn, a = self.todo.popleft()
                    fn(*a)
                self._due()
                if self.busy():
                    self._frame()
            except Exception:
                crash_note()
                self.move = self.fade = None
                self.fresh = 0.0
            # 动着的时候每 7 毫秒一帧，不动就睡到下一件到点的事。不去等系统的屏幕刷新（DwmFlush）：虚拟机里它一等就是四分之一秒
            on = self.busy()
            if on != self.brisk:
                self.brisk = on
                (winmm.timeBeginPeriod if on else winmm.timeEndPeriod)(1)       # 系统平时的定时只准到 16 毫秒，动的这一会儿调细，动完还回去
            wait = 0.007 if on else min(list(self.due.values()) or [self.clock() + 1]) - self.clock()
            user32.MsgWaitForMultipleObjectsEx(0, None, int(max(0.0, min(1.0, wait)) * 1000) + (0 if on else 1), 0x4FF, 4)


# ====================================================================
# 胶囊窗口（不是 Windows 时的简单版）：同样的内容和菜单，用 Tk 画，没有动画，也不认全屏
# ====================================================================
class TkPill:
    def __init__(self, on_event, menu, saved):
        import tkinter as tk
        self.tk, self.on_event, self.menu = tk, on_event, menu
        self.dock, self.xfrac, self.screen, self.hidden = saved["dock"], saved["xfrac"], saved["screen"], saved["pill_hidden"]
        self.v, self.card, self.drag = capsule_view(None), None, None
        self.root = r = tk.Tk()
        r.title(TITLE)
        r.overrideredirect(True)
        r.attributes("-topmost", True)
        self.face = tk.Label(r, bg="#1b1d22", fg="#f2f3f5", padx=14, pady=4, cursor="hand2")
        self.face.pack()
        self.face.bind("<ButtonPress-1>", lambda e: setattr(self, "drag", [e.x_root, e.y_root, False]))
        self.face.bind("<B1-Motion>", self._move)
        self.face.bind("<ButtonRelease-1>", self._up)
        self.face.bind("<Button-3>", self._menu)
        self.face.bind("<Enter>", self._peek)
        self.face.bind("<Leave>", self._unpeek)

    def start(self):
        self._draw()
        return True

    def feed(self, v, fresh=(), quiet=False):
        self.v = v
        self._draw(say_line(fresh[0]) if len(fresh) == 1 and not quiet else "%d 件新的在等你" % len(fresh) if fresh and not quiet else "")

    def say(self, text, item=None, ms=1800, then=None):
        self._draw(text, ms)
        if then:
            self.root.after(ms, then)

    def set_hidden(self, on):
        self.hidden = on
        self._draw()

    def set_auto(self, on):
        pass

    def stop(self):
        try:
            self.root.destroy()
        except self.tk.TclError:
            pass

    def anchor(self):
        w, h = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        return {"work": (0, 0, w, h - 40), "s": 1.0}, None if self.hidden else w * self.xfrac, self.dock

    def _draw(self, said="", ms=5000):
        lv, w, h = self.v["lv"], self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        dot = {"need": "● %d" % len(self.v["lit"]), "stuck": "!", "run": "●", "wire": "○ 没接上", "empty": "○ 还没有项目"}.get(lv, "○")
        self.face.config(text=said or dot, fg={"need": "#f7a14c", "stuck": "#ff8577", "run": "#62cf9b"}.get(lv, "#a5aab4"))
        if said:
            self.root.after(ms, self._draw)
        if self.hidden:
            return self.root.withdraw()
        self.root.deiconify()
        self.root.update_idletasks()
        n = self.root.winfo_reqwidth()
        self.root.geometry("+%d+%d" % (max(8, min(w - n - 8, w * self.xfrac - n / 2)), 6 if self.dock == "top" else h - self.root.winfo_reqheight() - 50))

    def _move(self, e):
        if self.drag and (self.drag[2] or max(abs(e.x_root - self.drag[0]), abs(e.y_root - self.drag[1])) > 5):
            self.drag[2] = True
            self._unpeek()
            self.root.geometry("+%d+%d" % (e.x_root - self.root.winfo_width() // 2, e.y_root - 13))

    def _up(self, e):
        d, self.drag = self.drag, None
        if d and d[2]:
            self.dock = "top" if e.y_root < self.root.winfo_screenheight() / 2 else "bottom"
            self.xfrac = min(1.0, max(0.0, e.x_root / float(max(1, self.root.winfo_screenwidth()))))
            self._draw()
            self.on_event("moved", (self.dock, self.xfrac, self.screen))
        elif d:
            self.on_event("open", {"to": "wire"} if self.v["lv"] == "wire" else None)

    def _menu(self, e):
        self._unpeek()

        def fill(items):
            m = self.tk.Menu(self.root, tearoff=0)
            for it in items:
                if it == "-":
                    m.add_separator()
                elif isinstance(it[1], list):
                    m.add_cascade(label=it[0], menu=fill(it[1]))
                else:
                    m.add_command(label=("✓ " if it[2] else "") + it[0], command=lambda n=it[1]: self.on_event(n, None))
            return m
        fill(self.menu()).tk_popup(e.x_root, e.y_root)

    def _peek(self, _e=None):
        if self.card or self.drag:
            return
        self.card = t = self.tk.Toplevel(self.root)
        t.overrideredirect(True)
        t.attributes("-topmost", True)
        v = self.v
        lines = [view_head(v)] + ["%s（%s · %s · %s）" % (x["title"], x["label"], x["who"], x["tag"]) for x in v["lit"][:3]]
        lines += ["还有 %d 件" % (len(v["lit"]) - 3)] if len(v["lit"]) > 3 else []
        lines += ["%s（%s · %s）" % (x["title"], x["label"], x["doing"]) for x in v["stuck"][:3]] if v["lv"] == "stuck" else []
        lines.append("，".join(s for s, _ in view_rest(v)))
        self.tk.Label(t, text="\n".join(s for s in lines if s), bg="#1b1d22", fg="#f2f3f5", justify="left", padx=14, pady=10).pack()
        t.update_idletasks()
        y = self.root.winfo_y() + self.root.winfo_height() + 6 if self.dock == "top" else self.root.winfo_y() - t.winfo_reqheight() - 6
        t.geometry("+%d+%d" % (max(8, self.root.winfo_x()), y))

    def _unpeek(self, _e=None):
        if self.card:
            self.card.destroy()
            self.card = None


# ====================================================================
# 接在一起：读信箱 → 胶囊、托盘、提示音；点了什么 → 塔台窗口
# ====================================================================
_sealed_run_tk = base.run_tk


def load_shell_ui_state(path):
    """读取本机胶囊的位置、停在哪块屏幕、显隐偏好（损坏时退回安全默认）。"""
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
        "screen": str(raw.get("screen") or "")[:64],
        "auto_hide": bool(raw.get("auto_hide", True)),
        "look": raw.get("look") if raw.get("look") in ("light", "dark") else "auto",
    }


def save_shell_ui_state(path, dock, xfrac, pill_hidden, screen="", auto_hide=True, look="auto"):
    """持久化胶囊位置、屏幕、显隐偏好和页面选的深浅（只写本机状态目录）。"""
    try:
        path.write_text(json.dumps({
            "dock": dock if dock in ("top", "bottom") else "top",
            "xfrac": round(min(1.0, max(0.0, float(xfrac))), 4),
            "pill_hidden": bool(pill_hidden),
            "screen": str(screen or "")[:64],
            "auto_hide": bool(auto_hide),
            "look": look if look in ("light", "dark") else "auto",
        }, ensure_ascii=False), encoding="utf-8")
        return True
    except OSError:
        return False


def held_steps(backend, root):
    """路线上前一步还没做完、因此还轮不到的步骤。扫描器读到的路线里就有，读不到就当没有。"""
    try:
        for i, p in enumerate(backend.projects):
            if str(p.get("root")) == root:
                stones = [x for x in ((backend._scans.get(i) or {}).get("roadmap") or {}).get("milestones") or [] if isinstance(x, dict)]
                state = {x.get("key"): x.get("status") for x in stones}
                return {x.get("key") for x in stones if any(state.get(k, "done") != "done" for k in x.get("after") or [])}
    except Exception:
        pass
    return set()


def board_place(anchor, pw, ph, all_=()):
    """塔台窗口开在哪儿：挨着胶囊，不出这块屏幕。Edge 的窗口尺寸和位置都按没放大过的像素算，起点查 edge_map。"""
    scr, mid, dock = anchor
    s, at = scr["s"], edge_map(all_).get(scr.get("name"))
    dx, dy = (at[0] - scr["mon"][0] / s, at[1] - scr["mon"][1] / s) if at else (0, 0)
    l, t, r, b = (v / s + d for v, d in zip(scr["work"], (dx, dy, dx, dy)))
    w, h = min(pw, r - l - 24), min(ph, b - t - 60)
    if mid is None:
        return int(w), int(h), int(l + (r - l - w) / 2), int(t + (b - t - h) / 2)
    x = max(l + 12, min(r - w - 12, mid / s + dx - w / 2))
    y = t + 40 if dock == "top" else b - 40 - h
    return int(w), int(h), int(x), int(max(t, y))


def restart_args(was_open):
    """照这次启动时的原样再起一个。用没被动过的那份参数：sys.argv 里的 --debug 和 --state-dir 启动时已经被取走了，
    照它重启，调试盘会变成普通塔台，本机记录也会换了地方。Python 3.10 以前没有那份，退回 sys.argv。"""
    argv = [sys.executable] + list(getattr(sys, "orig_argv", None) or [""] + sys.argv)[1:]
    return argv + (["--open"] if was_open and "--open" not in argv else [])


def run_tk(backend, panel_mode, refresh_sec, start_open=False):
    if panel_mode != "web":
        return _sealed_run_tk(backend, panel_mode, refresh_sec, start_open=start_open)
    if already_running():
        return
    if NT:
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass
    st_file = base.state_dir() / "tower-ui-state.json"
    saved = load_shell_ui_state(st_file)
    app = {"vm": None, "view": capsule_view(None), "pill_hidden": saved["pill_hidden"], "auto_hide": saved["auto_hide"],
           "spot": (saved["dock"], saved["xfrac"], saved["screen"]), "goto": None, "dodging": False, "over": False, "look": saved["look"]}
    results = queue.Queue()
    wake = threading.Event()
    read = backend.vm

    def vm_with_goto(full=False, **kw):
        """页面定时来取的那一份里，带上「点了胶囊上的哪一件」。页面认编号，同一次只跳一回。"""
        d, g = read(full=full, **kw), app["goto"]
        if full and g and time.time() - g["at"] < 30:
            d = dict(d, goto={k: v for k, v in g.items() if k != "at"})
        return dict(d, cap=board.wears) if full and board.wears else d      # 标题栏现在的深浅：和页面对不上时，页面会说一声
    backend.vm = vm_with_goto
    if NT and not SUFFIX:
        threading.Thread(target=lambda: ensure_badge_ico(base.state_dir() / "tower.ico"), daemon=True).start()
    srv, new_url = base.make_server(backend)
    board = Board(new_url, lambda: tone_of(app["look"]))
    hear_look(srv, lambda v: v != app["look"] and results.put((set_look, v)))
    try:
        board.sweep()
    except Exception:
        pass

    def scanner():
        misses = 0
        while True:
            try:
                results.put((on_vm, read()))
                misses = 0
            except Exception:
                misses += 1
                if misses >= 2:                 # 偶尔一次没读到不吭声，连着两次才说没接上
                    results.put((on_vm, None))
            wake.wait(refresh_sec)
            wake.clear()

    def refresh_now():
        wake.set()

    def remember():
        save_shell_ui_state(st_file, app["spot"][0], app["spot"][1], app["pill_hidden"], app["spot"][2], app["auto_hide"], app["look"])

    def set_look(v):
        app["look"] = v
        remember()

    # ---------- 塔台窗口：只有「打开 / 叫到前面」，单击胶囊永远不关它；关用窗口自己的 × ----------
    def open_board(to=None):
        if to:
            app["goto"] = dict(to, n=int(time.time() * 1000), at=time.time())
        board.show(*board_place(pill.anchor(), base.PANEL_W, base.PANEL_H, screens() if NT else ()))

    def toggle_pill():
        """藏起 / 显示桌面上的小胶囊；藏着的时候托盘图标、提示音、塔台和扫描器全部照常工作。"""
        def apply():
            pill.set_hidden(app["pill_hidden"])
        app["pill_hidden"] = not app["pill_hidden"]
        remember()
        if app["pill_hidden"] and not app["dodging"]:
            pill.say("藏到右下角托盘了", ms=1500, then=apply)
        else:
            apply()

    def toggle_auto():
        app["auto_hide"] = not app["auto_hide"]
        remember()
        pill.set_auto(app["auto_hide"])
        pill.say("全屏时会自己藏起来" if app["auto_hide"] else "全屏时也一直浮着")

    def moved(spot):
        app["spot"] = spot
        remember()

    def dodge(on):
        app["dodging"] = on
        tray.set(*tray_face(app["view"], on))

    def wind_down():    # 退出一定要走完：前面哪一步出错都不能把塔台留成关不掉的样子
        for step in (lambda: getattr(backend, "_lan_stop_silent", lambda: None)(), pill.stop, lambda: board.close(block=True), tray.stop):
            try:
                step()
            except Exception:
                crash_note()

    def quit_all():
        wind_down()
        app["over"] = True

    def restart_all():   # v3.0.2：托盘/胶囊原地重启塔台（升级版本后一键生效）
        was_open = False
        try:
            was_open = board.is_open()
        except Exception:
            pass
        wind_down()
        if NT and getattr(already_running, "handle", None):
            try:
                kernel32.CloseHandle(already_running.handle)
                already_running.handle = None
            except Exception:
                pass
        try:
            argv = restart_args(was_open)
            kw = {"env": dict(os.environ, TOWER_DETACHED="1", TOWER_RESTARTED="1"), "close_fds": True,
                  "stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
            if NT:
                kw["creationflags"] = 0x08000000 | 0x00000200
            subprocess.Popen(argv, **kw)
        except Exception:
            crash_note()
        app["over"] = True

    # ---------- 提示音：新出现卡线 / 要当面授权的事时响一声；托盘右键、胶囊右键、塔台设置里都能关 ----------
    chime, news = Chime(play_chime), News()
    warm_chimes()

    def sound_of():
        return (app["vm"] or {}).get("sound") or {}

    def toggle_mute():
        on = not sound_of().get("mute")
        r = backend.sound("mute", {"on": on})
        if r.get("ok") and app["vm"] is not None:
            app["vm"]["sound"] = dict(sound_of(), mute=bool(r.get("mute")))   # 菜单上的勾马上跟着变，不等下一轮扫描
            pill.say("提示音关了" if r.get("mute") else "提示音开了")
            if not r.get("mute"):
                play_chime(sound_of().get("tone") or "rise", sound_of().get("level") or "soft")
        refresh_now()

    def lan_off():
        backend.lan_companion("stop")
        if app["vm"] is not None:
            app["vm"]["lan"] = {"on": False}
        pill.say("手机上看不到了")

    def menu():         # 会在托盘、胶囊各自的线程里被调：只读，不动手
        lan = ((app["vm"] or {}).get("lan") or {}).get("on")
        return menu_items(app["pill_hidden"], bool(sound_of().get("mute")) if hasattr(backend, "sound") else None, lan, app["auto_hide"])

    acts = {"open": open_board, "mute": toggle_mute, "lan_off": lan_off, "toggle_pill": toggle_pill, "auto_hide": toggle_auto,
            "restart": restart_all, "quit": quit_all, "moved": moved, "dodge": dodge}

    def on_event(name, arg=None):   # 在托盘、胶囊的线程里：只往队列放，真正的动作回到主线程做
        fn = acts.get(name)
        if fn:
            results.put((lambda _r, f=fn, a=arg: f(a) if a is not None else f(), None))

    tray = Tray(on_event, menu)
    pill = (Pill if NT else TkPill)(on_event, menu, saved)

    # ---------- 数据到了 ----------
    def on_vm(vm):
        if vm is not None:
            app["vm"] = vm
            try:
                chime.feed(vm)
            except Exception:
                crash_note()
        v = app["view"] = capsule_view(app["vm"], held=lambda r: held_steps(backend, r), broken=vm is None)
        pill.feed(v, news.feed(v) if vm is not None else (), chime.quiet_now(sound_of().get("quiet")))
        tray.set(*tray_face(v, app["dodging"]))

    def handle(cb, r):
        try:
            cb(r)
        except Exception:   # 一个动作出错不能把整条队列拖死（否则托盘菜单、胶囊从此全都没反应）：记下来，接着处理后面的
            crash_note()

    pill.start()
    tray.start()
    tray.set(*tray_face(app["view"]))
    threading.Thread(target=scanner, daemon=True).start()
    if start_open:
        results.put((lambda _r: open_board(), None))
    if os.environ.pop("TOWER_RESTARTED", None):
        pill.say("重启好了")
    try:
        if NT:
            while not app["over"]:
                try:
                    handle(*results.get(timeout=1.0))
                except queue.Empty:
                    pass
        else:
            def pump():
                while not app["over"] and not results.empty():
                    handle(*results.get_nowait())
                if not app["over"]:
                    pill.root.after(120, pump)
            pump()
            pill.root.mainloop()
    finally:
        pill.stop()
        tray.stop()
