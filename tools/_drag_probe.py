# -*- coding: utf-8 -*-
"""验证 pywebview 的 easy_drag 到底是"只有标题栏能拖"还是"全页面都能拖"。

做法：建一个无边框窗口，用**合成鼠标事件**（不真的动用户的鼠标）在页面里
  A. 在一个普通 div 上 mousedown 再 mousemove
  B. 在带 .pywebview-drag-region 的 div 上做同样的事
然后读窗口坐标，看它有没有被拖走。

结论直接决定 ZenithX 能不能开 easy_drag：
  开着的话，画图案锁会把整个窗口拖走，推理等级滑块也会拖着窗口跑。
用法: python _drag_probe.py on|off
"""
import sys
import time
import ctypes
from ctypes import wintypes

import webview

EASY = (sys.argv[1] if len(sys.argv) > 1 else "on").lower() == "on"
TITLE = "ZX-DRAG-PROBE"

u = ctypes.windll.user32
EnumWindows = u.EnumWindows
EnumWindowsProc = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)
GetWindowTextW = u.GetWindowTextW
GetWindowTextLengthW = u.GetWindowTextLengthW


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


def rect_of(h):
    r = wintypes.RECT()
    u.GetWindowRect(h, ctypes.byref(r))
    return (r.left, r.top)


# 合成事件：mousedown(screen 100,100 / client 10,10) + mousemove(screen 610,410)
# → pywebview 算出来的位移是 (600,400)，窗口会被挪到那儿。
JS_PLAIN = """
(function(){
  var t=document.getElementById('plain');
  t.dispatchEvent(new MouseEvent('mousedown',{bubbles:true,screenX:100,screenY:100,clientX:10,clientY:10}));
  t.dispatchEvent(new MouseEvent('mousemove',{bubbles:true,screenX:610,screenY:410,clientX:10,clientY:10}));
  t.dispatchEvent(new MouseEvent('mouseup',{bubbles:true,screenX:610,screenY:410}));
  return 'ok';
})()
"""
JS_DRAG = JS_PLAIN.replace("getElementById('plain')", "getElementById('drag')")

HTML = """<html><body style='background:#161616'>
<div id='plain' style='position:absolute;left:50px;top:50px;width:200px;height:80px;background:#333'>plain</div>
<div id='drag' class='pywebview-drag-region' style='position:absolute;left:50px;top:200px;width:200px;height:80px;background:#444'>drag-region</div>
</body></html>"""


def probe():
    time.sleep(3.0)
    h = find_hwnd(TITLE)
    if not h:
        print("RESULT hwnd 没找到")
        return
    try:
        w = webview.windows[0]
        before = rect_of(h)
        w.evaluate_js(JS_PLAIN)
        time.sleep(1.0)
        mid = rect_of(h)
        w.evaluate_js(JS_DRAG)
        time.sleep(1.0)
        after = rect_of(h)
        moved_plain = mid != before
        moved_drag = after != mid
        print("RESULT easy_drag=%s | 普通div拖动后窗口移动=%s (%s->%s) | 标题栏区域拖动后移动=%s (%s->%s)"
              % (EASY, moved_plain, before, mid, moved_drag, mid, after))
    except Exception as e:
        print("RESULT err", repr(e))
    try:
        webview.windows[0].destroy()
    except Exception:
        pass


def main():
    kw = dict(title=TITLE, html=HTML, width=900, height=600,
              background_color="#161616", frameless=True)
    kw["easy_drag"] = EASY
    print("MODE easy_drag=%s frameless=True" % EASY)
    webview.create_window(**kw)
    webview.start(func=probe)


if __name__ == "__main__":
    main()
