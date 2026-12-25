# -*- coding: utf-8 -*-
"""模拟 ZenithX.py 修复后的建窗流程，确认最终真正传进去的是哪些参数，
   以及 Window 模型有没有真的拿到 frameless / easy_drag / js_api / win=fr。
   不启动 GUI（create_window 只是登记窗口），跑起来是瞬时的。
"""
import inspect
import os
import webview

params = set(inspect.signature(webview.create_window).parameters)
print("create_window 支持:", sorted(params))

_ui_url = "http://127.0.0.1:8081"


class JsApi:
    def minimize(self):
        pass

    def maximize(self):
        pass

    def close(self):
        pass

    def resize_by(self, a, b):
        pass


_api = JsApi()
win_kwargs = dict(
    title="ZENITH-X",
    url=_ui_url,
    width=1200,
    height=820,
    background_color="#161616",
    min_size=(860, 600),
    text_select=True,
)
if {"frameless", "easy_drag", "js_api"} <= params:
    win_kwargs["frameless"] = True
    win_kwargs["easy_drag"] = True
    win_kwargs["js_api"] = _api
    win_kwargs["url"] = _ui_url + "/?win=fr"
for _k in [k for k in list(win_kwargs) if k not in params]:
    win_kwargs.pop(_k, None)

print("最终传入 create_window:", sorted(win_kwargs))
w = webview.create_window(**win_kwargs)
print("Window.frameless =", w.frameless)
print("Window.easy_drag =", w.easy_drag)
print("Window.js_api 有 =", w.js_api is not None)
print("Window.url =", w._url if hasattr(w, "_url") else getattr(w, "url", "?"))

# 图标：只能进 start()，而且是 .ico
sp = set(inspect.signature(webview.start).parameters)
print("start 支持 icon =", "icon" in sp)
for cand in (r"C:\Users\owner\AppData\Local\Programs\ZENITH-X\app\zenith.ico",
             r"C:\Users\owner\AppData\Local\Programs\ZENITH-X\zenith.ico",
             r"C:\Users\owner\AppData\Local\ZENITH-X\data\app_icon.ico"):
    if os.path.isfile(cand):
        print("找到 .ico:", cand)
        break
else:
    print("没有现成 .ico（启动时才会从 png 现转）")
