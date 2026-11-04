# -*- coding: utf-8 -*-
# 由 ZenithX.py 抽出的无边框窗口与原生画面帧：Win32 调用、贴边吸附、帧绘制。
# 模块级依赖不直接 import，统一走 _ZX.<name> 读宿主的当前值，
# 这样 ZenithX.py 里对 CFG / DATA_DIR 等的重新绑定依然生效。

_ZX = None


def bind(host):
    global _ZX
    _ZX = host


def _zx_win32():
    """拿到 win32 句柄工具；非 Windows 或调用失败时返回 None。"""
    try:
        import ctypes
        from ctypes import wintypes
    except Exception:
        return None

    class RECT(ctypes.Structure):
        _fields_ = [('left', ctypes.c_long), ('top', ctypes.c_long),
                    ('right', ctypes.c_long), ('bottom', ctypes.c_long)]

    class MONITORINFO(ctypes.Structure):
        _fields_ = [('cbSize', ctypes.c_ulong), ('rcMonitor', RECT),
                    ('rcWork', RECT), ('dwFlags', ctypes.c_ulong)]

    try:
        user32 = ctypes.windll.user32      # 非 Windows 上这里会 AttributeError
    except Exception:
        return None
    SWP_NOZORDER = 0x0004
    SWP_NOACTIVATE = 0x0010
    SWP_SHOWWINDOW = 0x0040

    def find_hwnd():
        """按进程 + 标题找主窗口（pywebview 的 native 句柄不同版本不一样，这条最稳）。"""
        try:
            pid = _ZX.os.getpid()
            hits = []

            @ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)
            def _cb(hwnd, _lp):
                try:
                    if not user32.IsWindowVisible(hwnd):
                        return True
                    owner = wintypes.DWORD()
                    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
                    if owner.value != pid:
                        return True
                    n = user32.GetWindowTextLengthW(hwnd)
                    if n <= 0:
                        return True
                    buf = ctypes.create_unicode_buffer(n + 1)
                    user32.GetWindowTextW(hwnd, buf, n + 1)
                    if 'ZENITH' in (buf.value or '').upper():
                        hits.append(hwnd)
                        return False
                except Exception:
                    pass
                return True

            user32.EnumWindows(_cb, 0)
            return hits[0] if hits else None
        except Exception:
            return None

    def get_rect(hwnd):
        try:
            r = RECT()
            user32.GetWindowRect(hwnd, ctypes.byref(r))
            return (r.left, r.top, r.right - r.left, r.bottom - r.top)
        except Exception:
            return None

    def work_area(hwnd):
        """当前显示器的工作区（已扣掉任务栏）。"""
        try:
            mon = user32.MonitorFromWindow(hwnd, 2)  # NEAREST
            mi = MONITORINFO()
            mi.cbSize = ctypes.sizeof(MONITORINFO)
            if user32.GetMonitorInfoW(mon, ctypes.byref(mi)):
                w = mi.rcWork
                return (w.left, w.top, w.right - w.left, w.bottom - w.top)
        except Exception:
            pass
        return None

    def set_rect(hwnd, x, y, w, h):
        try:
            return bool(user32.SetWindowPos(hwnd, 0, int(x), int(y), int(w), int(h),
                                            SWP_NOZORDER | SWP_NOACTIVATE | SWP_SHOWWINDOW))
        except Exception:
            return False

    return dict(find=find_hwnd, rect=get_rect, work=work_area, set=set_rect)

def _zx_maximize_to_work(api=None):
    """把窗口铺满工作区（不是整屏），并记住还原矩形。"""
    api = api or _ZX._ZX_WINAPI
    if not (_ZX._ZX_W32 and api):
        return False
    try:
        hwnd = _ZX._ZX_W32['find']()
        if not hwnd:
            return False
        cur = _ZX._ZX_W32['rect'](hwnd)
        wa = _ZX._ZX_W32['work'](hwnd)
        if not (cur and wa):
            return False
        if getattr(api, '_restore_rect', None) is None:
            api._restore_rect = cur
        _ZX._ZX_W32['set'](hwnd, wa[0], wa[1], wa[2], wa[3])
        api._maxed = True
        return True
    except Exception:
        return False

def _zx_snap_watch():
    """模拟 Aero Snap：拖到屏幕顶部 → 最大化；拖到左右边缘 → 半屏。
    只在「窗口真的移动了」且「从非贴边变成贴边」时触发，避免误伤。"""
    if not _ZX._ZX_W32:
        return
    last = None
    hits = 0
    hwnd = None
    tick = 0
    while not (_ZX._ZX_SNAP_STOP and _ZX._ZX_SNAP_STOP.is_set()):
        try:
            # 句柄缓存：EnumWindows 每 120ms 跑一次没必要，每 6 秒核对一次即可
            if (not hwnd) or (tick % 50 == 0):
                hwnd = _ZX._ZX_W32['find']()
            tick += 1
            if not hwnd:
                return
            cur = _ZX._ZX_W32['rect'](hwnd)
            wa = _ZX._ZX_W32['work'](hwnd)
            if cur and wa:
                moved = True if last is None else (
                    abs(cur[0] - last[0]) + abs(cur[1] - last[1]) + abs(cur[2] - last[2]) > 4)
                at_top = cur[1] <= wa[1] + 3
                was_top = bool(last) and last[1] <= wa[1] + 3
                near_left = cur[0] <= wa[0] + 3
                was_left = bool(last) and last[0] <= wa[0] + 3
                near_right = (cur[0] + cur[2]) >= (wa[0] + wa[2]) - 3
                was_right = bool(last) and (last[0] + last[2]) >= (wa[0] + wa[2]) - 3
                api = _ZX._ZX_WINAPI
                not_maxed = bool(api) and not api._maxed
                if moved and not_maxed:
                    if at_top and not was_top:
                        hits += 1
                        if hits >= 2:
                            _ZX._zx_maximize_to_work(api)
                            hits = 0
                    elif near_left and not was_left:
                        _ZX._ZX_W32['set'](hwnd, wa[0], wa[1], wa[2] // 2, wa[3])
                        hits = 0
                    elif near_right and not was_right:
                        _ZX._ZX_W32['set'](hwnd, wa[0] + wa[2] - wa[2] // 2, wa[1], wa[2] // 2, wa[3])
                        hits = 0
                    else:
                        hits = 0
            last = cur
        except Exception:
            pass
        _ZX.time.sleep(0.12)

def _zx_native_state():
    s = dict(_ZX._ZX_NATIVE)
    s.pop('proc', None)
    return {'applied': bool(_ZX._ZX_NATIVE['applied']), 'old_style': _ZX._ZX_NATIVE['old_style']}

def _zx_native_frame(on=True):
    """on=True 应用原生边框（外观不变），on=False 撤销回无边框。"""
    if not _ZX._ZX_W32:
        return {'ok': False, 'why': '非 Windows 或 Win32 不可用'}
    try:
        import ctypes
        from ctypes import wintypes
    except Exception:
        return {'ok': False, 'why': 'ctypes 不可用'}

    u = ctypes.windll.user32
    GWL_STYLE, GWLP_WNDPROC = -16, -4
    WS_THICKFRAME, WS_CAPTION = 0x00040000, 0x00C00000
    WS_MAXIMIZEBOX, WS_MINIMIZEBOX, WS_SYSMENU = 0x00010000, 0x00020000, 0x00080000
    SWP_FRAME = 0x0002 | 0x0001 | 0x0004 | 0x0020 | 0x0010  # NOSIZE NOMOVE NOZORDER FRAMECHANGED NOACTIVATE
    WM_NCCALCSIZE = 0x0083

    hwnd = _ZX._ZX_W32['find']()
    if not hwnd:
        return {'ok': False, 'why': '找不到主窗口句柄'}

    try:
        u.GetWindowLongPtrW.restype = ctypes.c_longlong
        u.SetWindowLongPtrW.restype = ctypes.c_longlong
        u.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_longlong]
        u.CallWindowProcW.restype = ctypes.c_longlong
        u.CallWindowProcW.argtypes = [ctypes.c_longlong, wintypes.HWND, ctypes.c_uint,
                                      ctypes.c_ulonglong, ctypes.c_longlong]
    except Exception:
        pass

    # ---------------- 撤销 ----------------
    if not on:
        try:
            if _ZX._ZX_NATIVE['applied']:
                if _ZX._ZX_NATIVE['old_proc']:
                    u.SetWindowLongPtrW(hwnd, GWLP_WNDPROC, _ZX._ZX_NATIVE['old_proc'])
                if _ZX._ZX_NATIVE['old_style'] is not None:
                    u.SetWindowLongPtrW(hwnd, GWL_STYLE, _ZX._ZX_NATIVE['old_style'])
                u.SetWindowPos(hwnd, 0, 0, 0, 0, 0, SWP_FRAME)
            _ZX._ZX_NATIVE.update({'applied': False, 'old_proc': 0, 'old_style': None, 'proc': None})
            # 回到无边框：模拟吸附重新上岗
            try:
                _ZX._zx_start_snap()
            except Exception:
                pass
            return {'ok': True, 'applied': False}
        except Exception as e:
            return {'ok': False, 'why': '撤销失败: %s' % e}

    # ---------------- 应用 ----------------
    if _ZX._ZX_NATIVE['applied']:
        return {'ok': True, 'applied': True, 'why': '已经是原生边框'}
    try:
        old_style = u.GetWindowLongPtrW(hwnd, GWL_STYLE)
        old_proc = u.GetWindowLongPtrW(hwnd, GWLP_WNDPROC)
        u.SetWindowLongPtrW(hwnd, GWL_STYLE,
                            old_style | WS_THICKFRAME | WS_CAPTION | WS_MAXIMIZEBOX | WS_MINIMIZEBOX | WS_SYSMENU)

        WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_longlong, wintypes.HWND, ctypes.c_uint,
                                     ctypes.c_ulonglong, ctypes.c_longlong)

        @WNDPROC
        def _proc(h, msg, wp, lp):
            # 客户区顶满整个窗口：边框样式还在（系统认它是可缩放窗口），但看不见
            try:
                if msg == WM_NCCALCSIZE and wp:
                    return 0
            except Exception:
                pass
            try:
                return u.CallWindowProcW(old_proc, h, msg, wp, lp)
            except Exception:
                return 0

        u.SetWindowLongPtrW(hwnd, GWLP_WNDPROC, ctypes.cast(_proc, ctypes.c_void_p).value)
        u.SetWindowPos(hwnd, 0, 0, 0, 0, 0, SWP_FRAME)

        # 自检：客户区应几乎等于整窗（差 ≤2px），否则说明边框没被吃掉 → 回滚
        class _R(ctypes.Structure):
            _fields_ = [('l', ctypes.c_long), ('t', ctypes.c_long),
                        ('r', ctypes.c_long), ('b', ctypes.c_long)]

        wr, cr = _R(), _R()
        u.GetWindowRect(hwnd, ctypes.byref(wr))
        u.GetClientRect(hwnd, ctypes.byref(cr))
        dw = abs((wr.r - wr.l) - (cr.r - cr.l))
        dh = abs((wr.b - wr.t) - (cr.b - cr.t))
        if dw > 2 or dh > 2 or (cr.r - cr.l) < 200:
            # 立刻回滚
            u.SetWindowLongPtrW(hwnd, GWLP_WNDPROC, old_proc)
            u.SetWindowLongPtrW(hwnd, GWL_STYLE, old_style)
            u.SetWindowPos(hwnd, 0, 0, 0, 0, 0, SWP_FRAME)
            return {'ok': False, 'why': '自检没通过（客户区差 %dx%d），已回滚' % (dw, dh)}

        _ZX._ZX_NATIVE.update({'applied': True, 'old_proc': old_proc,
                           'old_style': old_style, 'proc': _proc})
        # 原生接管贴边，模拟线程要退场，否则两套逻辑互相抢
        try:
            if _ZX._ZX_SNAP_STOP:
                _ZX._ZX_SNAP_STOP.set()
        except Exception:
            pass
        return {'ok': True, 'applied': True, 'client': [cr.r - cr.l, cr.b - cr.t]}
    except Exception as e:
        try:
            u.SetWindowLongPtrW(hwnd, GWL_STYLE, old_style)
            u.SetWindowPos(hwnd, 0, 0, 0, 0, 0, SWP_FRAME)
        except Exception:
            pass
        return {'ok': False, 'why': '应用失败: %s' % e}

class _WinApi:
        """给自绘标题栏用的窗口控制接口（pywebview js_api）。

        无边框之后系统那条标题栏没了，最小化/最大化/关闭/拉伸都得自己来。
        每个方法都吞掉异常：宁可按钮没反应，也不能抛到前端把页面逻辑打断。
        """
        def __init__(self, w, h):
            self._w, self._h = w, h
            self._maxed = False
            self._restore_rect = None      # 最大化前的窗口矩形（还原用）
            globals()['_ZX_WINAPI'] = self

        @staticmethod
        def _win():
            try:
                return _ZX.webview.windows[0]
            except Exception:
                return None

        def minimize(self):
            w = self._win()
            try:
                w.minimize()
            except Exception:
                pass

        def maximize(self):
            w = self._win()
            if not w:
                return
            # 先走 Win32：最大化只铺满「工作区」，不压任务栏
            try:
                hwnd = _ZX._ZX_W32['find']() if _ZX._ZX_W32 else None
                if hwnd:
                    if self._maxed:
                        rr = self._restore_rect
                        if rr:
                            _ZX._ZX_W32['set'](hwnd, rr[0], rr[1], rr[2], rr[3])
                        self._maxed = False
                        self._restore_rect = None
                    else:
                        if _ZX._zx_maximize_to_work(self):
                            return
            except Exception:
                pass
            # 兜底：退回 pywebview 原生（会铺满整屏，但至少能用）
            try:
                if self._maxed:
                    w.restore()
                    self._maxed = False
                else:
                    w.maximize()
                    self._maxed = True
            except Exception:
                pass

        def close(self):
            w = self._win()
            try:
                w.destroy()
            except Exception:
                pass

        def resize_by(self, dw, dh):
            w = self._win()
            if not w:
                return
            try:
                self._w = max(int(w.width or self._w) + int(dw), 860)
                self._h = max(int(w.height or self._h) + int(dh), 600)
                w.resize(self._w, self._h)
                self._maxed = False
            except Exception:
                pass

        def native_frame(self, on=True):
            """原生窗口边框开关（实验）：开了之后 Aero Snap / 最大化扣任务栏都是系统原生行为。
            外观与无边框一致（边框被 WM_NCCALCSIZE 藏掉），失败自动回滚。"""
            try:
                return _ZX._zx_native_frame(True if on in (True, 'true', 1, '1') else False)
            except Exception as e:
                return {'ok': False, 'why': str(e)}

        def native_frame_state(self):
            try:
                return _ZX._zx_native_state()
            except Exception:
                return {'applied': False}
