# -*- coding: utf-8 -*-
"""验证：按 ZenithX.py 真实启动时用的那套参数建窗口，系统标题栏到底有没有去掉。

不看代码、不看截图 —— 直接读顶层窗口的 GWL_STYLE 位和 标题栏高度：
  WS_CAPTION (0x00C00000) = 有标题栏
  WS_THICKFRAME(0x00040000)= 可拉伸边框
标题栏高度用 (窗口外框高 - 客户区高 - 边框) 实测。
用法: python _frameless_probe.py [fr|sys]
"""
import sys
import time
import ctypes
from ctypes import wintypes

import webview

MODE = sys.argv[1] if len(sys.argv) > 1 else "fr"
TITLE = "ZX-FRAME-PROBE"

u = ctypes.windll.user32
EnumWindows = u.EnumWindows
EnumWindowsProc = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)
GetWindowTextW = u.GetWindowTextW
GetWindowTextLengthW = u.GetWindowTextLengthW
GetWindowLongW = u.GetWindowLongW
GetWindowRect = u.GetWindowRect
GetClientRect = u.GetClientRect

WS_CAPTION = 0x00C00000
WS_THICKFRAME = 0x00040000
WS_SYSMENU = 0x00080000


def find_hwnd(title):
    hits = []

    def cb(h, _):
        n = GetWindowTextLengthW(h)
        if n:
            buf = ctypes.create_unicode_buffer(n + 1)
            GetWindowTextW(h, buf, n + 1)
            if buf.value == title:
                hits.append(h)
        return True

    EnumWindows(EnumWindowsProc(cb), 0)
    return hits[0] if hits else None


class W:
    def minimize(self):
        pass

    def maximize(self):
        pass

    def close(self):
        pass

    def resize_by(self, a, b):
        pass


def probe():
    time.sleep(3.0)
    h = find_hwnd(TITLE)
    if not h:
        print("RESULT hwnd=None (窗口没找到)")
    else:
        style = GetWindowLongW(h, -16)
        wr = wintypes.RECT()
        cr = wintypes.RECT()
        GetWindowRect(h, ctypes.byref(wr))
        GetClientRect(h, ctypes.byref(cr))
        oh = wr.bottom - wr.top
        ch = cr.bottom - cr.top
        # 无边框时外框=客户区；有标题栏时多出来的那截就是标题栏+边框
        print("RESULT style=0x%08X caption=%s thick=%s sysmenu=%s outerH=%d clientH=%d nonClient=%d"
              % (style,
                 bool(style & WS_CAPTION),
                 bool(style & WS_THICKFRAME),
                 bool(style & WS_SYSMENU),
                 oh, ch, oh - ch))
    try:
        webview.windows[0].destroy()
    except Exception as e:
        print("destroy err", e)


HTML = ("<html><body style='background:#161616;color:#eee;font:16px sans-serif'>"
        "<div style='padding:40px'>frameless probe</div></body></html>")


def main():
    kw = dict(title=TITLE, html=HTML, width=900, height=600,
              background_color="#161616", min_size=(860, 600), text_select=True)
    if MODE == "fr":
        kw["frameless"] = True
        kw["easy_drag"] = True
        kw["js_api"] = W()
    print("MODE", MODE, "kwargs keys", sorted(kw))
    webview.create_window(**kw)
    webview.start(func=probe)


if __name__ == "__main__":
    main()
