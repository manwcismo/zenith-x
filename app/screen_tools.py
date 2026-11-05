"""ZENITH-X · 屏幕读取与操作

给模型两类能力（都走本地系统接口，不联网、不上传）：

  读取
    screen_info        屏幕尺寸 / 缩放 / 当前最前端窗口
    list_windows       屏幕上开着的窗口（标题 + 位置）
    read_screen_text   读界面上的文字和它们的坐标（主要靠 Windows UI Automation）
    capture_screen     截屏存成图片

  操作
    click / move_mouse / scroll / type_text / press_keys / focus_window

设计要点

1. 坐标一律用**物理像素**。本机缩放 150% 时截图是 2560x1600，而未声明 DPI 感知的
   进程里 GetSystemMetrics / SetCursorPos / UIA 矩形用的是 1707x1067 这类逻辑坐标。
   模型看的是截图，所以对外只暴露物理像素，内部按 scale 换算。
   scale 用"截图宽度 ÷ 逻辑宽度"自学习得到，比猜 DPI API 可靠
   （GetDpiForMonitor 在 unaware 进程里返回 96，DESKTOPVERTRES 在部分驱动上返回 1）。
   这里绝不调用 SetProcessDpiAwareness —— 那会改变整个进程的坐标语义，
   连带影响界面窗口尺寸，属于不该有的副作用。

2. 操作类工具必须 approved。和 agent_tools / file_tools 一致：本模块只判"能不能"，
   确认弹窗由界面负责。

3. 读界面文字时跳过密码框（UIA IsPassword），不采集密码内容。

依赖：Pillow（已装）、comtypes（读界面文字用，纯 Python）；都不需要编译扩展。
"""

import ctypes
import io
import os
import time
from ctypes import wintypes

# 档位常量统一在 zx_tiers 里定义
from zx_tiers import FULL, VIEW_ONLY, WORKSPACE  # noqa: E402

MAX_UI_ITEMS = 120
MAX_UI_CHARS = 6000
TYPE_INTERVAL = 0.012

user32 = ctypes.windll.user32
gdi32 = ctypes.windll.gdi32

user32.GetSystemMetrics.restype = ctypes.c_int
user32.SetForegroundWindow.argtypes = [wintypes.HWND]
user32.IsWindow.restype = wintypes.BOOL


# ---------------- DPI / 坐标换算 ----------------

class _RECT(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


class _POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


_SCALE = None
_PHYS = None


def _logical_size():
    """本进程眼里的屏幕尺寸（DPI 未感知时是缩放后的逻辑值）。"""
    return (int(user32.GetSystemMetrics(0) or 0),
            int(user32.GetSystemMetrics(1) or 0))


def _grab_all():
    from PIL import ImageGrab
    return ImageGrab.grab(all_screens=True)


def _calibrate():
    """截图实际尺寸 ÷ 逻辑尺寸 = 缩放系数。截不到就退回 1.0。"""
    global _SCALE, _PHYS
    if _SCALE is not None:
        return
    lw, lh = _logical_size()
    pw, ph = lw, lh
    try:
        img = _grab_all()
        pw, ph = img.size
    except Exception:
        pass
    s = (pw / lw) if lw else 1.0
    if not (0.8 <= s <= 4.0):
        s = 1.0
    _SCALE = round(s, 4)
    _PHYS = (int(pw), int(ph))


def scale():
    _calibrate()
    return _SCALE


def physical_size():
    _calibrate()
    return _PHYS


def reset_calibration():
    """显示设置变了（换显示器/改缩放）之后可以重算一次。"""
    global _SCALE, _PHYS
    _SCALE = _PHYS = None


def l2p(v, is_y=False):
    """逻辑坐标 -> 物理像素"""
    return int(round(v * scale()))


def p2l(v):
    """物理像素 -> 逻辑坐标（SetCursorPos 用）"""
    s = scale()
    return int(round(v / s)) if s else int(round(v))


def rect_l2p(r):
    return [l2p(r.left), l2p(r.top), l2p(r.right), l2p(r.bottom)]


def in_screen(x, y):
    w, h = physical_size()
    return 0 <= x < w and 0 <= y < h


# ---------------- SendInput 结构 ----------------

INPUT_MOUSE, INPUT_KEYBOARD = 0, 1
MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP = 0x0002, 0x0004
MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP = 0x0008, 0x0010
MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP = 0x0020, 0x0040
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_ABSOLUTE = 0x8000
MOUSEEVENTF_VIRTUALDESK = 0x4000   # 归一化坐标覆盖整个虚拟桌面（多屏必需）
KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_UNICODE = 0x0004
KEYEVENTF_KEYUP = 0x0008

_ULONG_PTR = ctypes.c_ulonglong if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_ulong


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", ctypes.c_long), ("dy", ctypes.c_long),
                ("mouseData", wintypes.DWORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", _ULONG_PTR)]


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD),
                ("dwExtraInfo", _ULONG_PTR)]


class _INPUTU(ctypes.Union):
    _fields_ = [("mi", _MOUSEINPUT), ("ki", _KEYBDINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("ii", _INPUTU)]


user32.SendInput.argtypes = (wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int)
user32.SendInput.restype = wintypes.UINT

_BLOCKED_HINT = ("目标程序可能以管理员权限运行，Windows 会拒绝普通程序代它操作鼠标键盘。"
                 "这种窗口只能在界面上手动操作。")


def _send(items):
    if not items:
        return 0
    arr = (INPUT * len(items))(*items)
    n = user32.SendInput(len(items), arr, ctypes.sizeof(INPUT))
    if n != len(items):
        raise RuntimeError("鼠标键盘事件被系统拒绝注入（成功 %d/%d）。%s"
                           % (n, len(items), _BLOCKED_HINT))
    return n


# 绝对坐标注入要用虚拟桌面的"归一化 0..65535"，并且要考虑副屏在负方向的排布：
# dx = (x - xMin) * 65535 / (xMax - xMin)。直接按主屏尺寸归一化会在多屏时点偏。
class _RECTV(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


def _virtual_bounds():
    """虚拟桌面边界（逻辑像素）。SM_XVIRTUALSCREEN 等是官方口径。"""
    x = user32.GetSystemMetrics(76)      # SM_XVIRTUALSCREEN
    y = user32.GetSystemMetrics(77)      # SM_YVIRTUALSCREEN
    w = user32.GetSystemMetrics(78)      # SM_CXVIRTUALSCREEN
    h = user32.GetSystemMetrics(79)      # SM_CYVIRTUALSCREEN
    if w <= 0 or h <= 0:
        w, h = _logical_size()
        x, y = 0, 0
    return x, y, w, h


def _norm(dx, dy):
    """物理像素 -> SendInput 归一化值（含多屏负偏移）。

    归一化基准是"虚拟桌面"的逻辑尺寸，不是主屏 —— 有副屏排在负方向时，
    不减掉原点会把坐标算飞。
    """
    vx, vy, vw, vh = _virtual_bounds()
    s = scale()
    lx, ly = dx / s, dy / s               # 物理 -> 逻辑
    nx = int(round((lx - vx) * 65535.0 / max(1, vw)))
    ny = int(round((ly - vy) * 65535.0 / max(1, vh)))
    return max(0, min(65535, nx)), max(0, min(65535, ny))


def _mouse(flags, nx=0, ny=0, data=0, absolute=True):
    inp = INPUT()
    inp.type = INPUT_MOUSE
    inp.ii.mi.dx = nx
    inp.ii.mi.dy = ny
    fl = flags
    if absolute:
        # VIRTUALDESK 让归一化坐标覆盖整个虚拟桌面（多屏必需），否则只在主屏内归一化
        fl |= MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK
    inp.ii.mi.dwFlags = fl
    inp.ii.mi.mouseData = data & 0xFFFFFFFF
    return inp


_BUTTONS = {"left": (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP),
            "right": (MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP),
            "middle": (MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP)}

# 落点校验容差（物理像素）：归一化换算本身有 1-2 像素误差，鼠标也可能被别的程序抢
CURSOR_TOL = 14


def current_cursor():
    pt = _POINT()
    user32.GetCursorPos(ctypes.byref(pt))
    # 光标坐标是本进程眼里的逻辑值（副屏为负），换算回物理像素
    vx, vy, _, _ = _virtual_bounds()
    s = scale()
    return (int(round((pt.x - vx) * s)), int(round((pt.y - vy) * s)))


def _moved(x_phys, y_phys):
    got = current_cursor()
    return got, (abs(got[0] - x_phys) <= CURSOR_TOL and abs(got[1] - y_phys) <= CURSOR_TOL)


def do_move(x_phys, y_phys):
    """把光标移到物理坐标。

    两条通道：先 SetCursorPos（真实桌面上普通程序都能用，系统会按 DPI 正确换算），
    失败或没到位再用 SendInput 归一化绝对移动兜底。
    最后读回光标做闭环校验 —— 没到位就报错，绝不"假装点到了"。
    """
    if not in_screen(x_phys, y_phys):
        w, h = physical_size()
        raise ValueError("坐标 (%d,%d) 超出屏幕（屏幕为 %dx%d 物理像素）。"
                         "坐标要取自截图或 read_screen_text 的矩形，别猜。" % (x_phys, y_phys, w, h))

    try:
        if user32.SetCursorPos(p2l(x_phys), p2l(y_phys)):
            got, ok = _moved(x_phys, y_phys)
            if ok:
                return {"x": x_phys, "y": y_phys, "cursor": list(got), "via": "SetCursorPos"}
    except Exception:
        pass

    nx, ny = _norm(x_phys, y_phys)
    for attempt in range(2):
        try:
            _send([_mouse(MOUSEEVENTF_MOVE, nx, ny)])
        except RuntimeError:
            raise
        time.sleep(0.02 + attempt * 0.03)
        got, ok = _moved(x_phys, y_phys)
        if ok:
            return {"x": x_phys, "y": y_phys, "cursor": list(got), "via": "SendInput"}
    raise RuntimeError("移动光标没到位：想去 (%d,%d)，实际在 (%d,%d)。"
                       "可能是鼠标被其他程序占用、刚改过显示缩放，或该窗口以管理员权限运行"
                       "（系统拒绝普通程序代它操作）。可以先用 screen_info 核对屏幕尺寸。"
                       % (x_phys, y_phys, got[0], got[1]))


def do_click(x_phys, y_phys, button="left", clicks=1):
    button = str(button or "left").lower()
    down, up = _BUTTONS.get(button, _BUTTONS["left"])
    button = button if button in _BUTTONS else "left"
    try:
        clicks = max(1, min(int(clicks), 5))
    except Exception:
        clicks = 1
    do_move(x_phys, y_phys)
    time.sleep(0.04)
    nx, ny = _norm(x_phys, y_phys)
    events = []
    for i in range(clicks):
        events.append(_mouse(down, nx, ny))
        events.append(_mouse(up, nx, ny))
        if i < clicks - 1:
            time.sleep(0.04)
    _send(events)
    return {"x": x_phys, "y": y_phys, "button": button, "clicks": clicks}


def do_scroll(x_phys, y_phys, amount):
    """amount 为滚动"格数"：正数向上、负数向下，一格 120。"""
    try:
        n = int(amount)
    except Exception:
        raise ValueError("amount 必须是整数（正数向上、负数向下）")
    if n == 0:
        raise ValueError("滚动量不能为 0")
    delta = max(-2400, min(2400, n * 120))
    do_move(x_phys, y_phys)
    time.sleep(0.02)
    nx, ny = _norm(x_phys, y_phys)
    _send([_mouse(MOUSEEVENTF_WHEEL, nx, ny, delta)])
    return {"x": x_phys, "y": y_phys, "notches": n, "delta": delta}


# ---------------- 键盘 ----------------

_VK = {
    "enter": 0x0D, "return": 0x0D, "esc": 0x1B, "escape": 0x1B, "tab": 0x09,
    "space": 0x20, "backspace": 0x08, "delete": 0x2E, "del": 0x2E, "insert": 0x2D,
    "home": 0x24, "end": 0x23, "pageup": 0x21, "pagedown": 0x22,
    "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27,
    "ctrl": 0x11, "control": 0x11, "alt": 0x12, "shift": 0x10,
    "win": 0x5B, "meta": 0x5B, "cmd": 0x5B, "menu": 0x5D, "capslock": 0x14,
    "printscreen": 0x2C, "numlock": 0x90, "scrolllock": 0x91,
    "volume_mute": 0xAD, "volume_down": 0xAE, "volume_up": 0xAF,
    "media_next": 0xB0, "media_prev": 0xB1, "media_stop": 0xB2, "media_play": 0xB3,
}
for _c in range(ord("A"), ord("Z") + 1):
    _VK[chr(_c).lower()] = _c
for _d in range(10):
    _VK[str(_d)] = 0x30 + _d
for _n in range(1, 25):
    _VK["f%d" % _n] = 0x70 + _n - 1
for _n in range(0, 10):
    _VK["numpad%d" % _n] = 0x60 + _n
# 0xDB=VK_OEM_4 左方括号，0xDC=VK_OEM_5 反斜杠，0xDD=VK_OEM_6 右方括号，0xDE=VK_OEM_7 单引号。
# 以前右方括号写成 0xDC、反斜杠写成 0xDE：敲右方括号会打出反斜杠，敲反斜杠会打出单引号。
_VK.update({"-": 0xBD, "=": 0xBB, "[": 0xDB, "]": 0xDD, "\\": 0xDC, ";": 0xBA,
            "'": 0xDE, ",": 0xBC, ".": 0xBE, "/": 0xBF, "`": 0xC0})
# 只有"第二套扫描码"的键才需要 KEYEVENTF_EXTENDEDKEY。
# Ctrl/Shift/Alt 必须留空：给它们加扩展位会被系统当成右手的键，
# 组合键虽然多数程序等效，但游戏和某些软件会直接失灵（这个坑按硬件扫描码表核对过）。
_EXT = {0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28,   # PageUp/Down/Home/End/方向键
        0x2C,                                            # PrintScreen
        0x5B, 0x5D,                                      # Win / 应用菜单键
        0x90,                                            # NumLock
        0xAD, 0xAE, 0xAF, 0xB0, 0xB1, 0xB2, 0xB3}        # 音量与媒体键
# Insert/Delete 也走扩展扫描码
_EXT |= {0x2D, 0x2E}


def _kb(vk=0, scan=0, flags=0):
    inp = INPUT()
    inp.type = INPUT_KEYBOARD
    inp.ii.ki.wVk = vk
    inp.ii.ki.wScan = scan
    inp.ii.ki.dwFlags = flags
    return inp


def do_press_keys(keys):
    """keys 可以是 ["ctrl","c"]、"ctrl+c"、["f5"]。
    多位时最后一项当动作键、前面的当修饰键（按下顺序、逆序抬起）。"""
    if isinstance(keys, str):
        keys = keys.replace("++", "+").split("+")
    seq = [str(k).strip().lower() for k in (keys or []) if str(k or "").strip()]
    if not seq:
        raise ValueError("没有给出按键")
    vks = []
    for name in seq:
        vk = _VK.get(name)
        if vk is None:
            raise ValueError("不认识的按键：%s。支持 a-z、0-9、f1-f24、"
                             "enter/esc/tab/space/backspace/delete/home/end/"
                             "pageup/pagedown/上下左右/ctrl/alt/shift/win" % name)
        vks.append(vk)
    mods, main = (vks[:-1], vks[-1]) if len(vks) > 1 else ([], vks[0])
    events = []
    for vk in mods:
        events.append(_kb(vk=vk, flags=KEYEVENTF_EXTENDEDKEY if vk in _EXT else 0))
    fl = KEYEVENTF_EXTENDEDKEY if main in _EXT else 0
    events.append(_kb(vk=main, flags=fl))
    events.append(_kb(vk=main, flags=fl | KEYEVENTF_KEYUP))
    for vk in reversed(mods):
        events.append(_kb(vk=vk, flags=(KEYEVENTF_EXTENDEDKEY if vk in _EXT else 0) | KEYEVENTF_KEYUP))
    _send(events)
    return {"keys": "+".join(seq), "count": len(seq)}


def do_type_text(text, enter=False, interval=TYPE_INTERVAL):
    """用 KEYEVENTF_UNICODE 逐字输入：中英文都能打，不受键盘布局影响。"""
    text = "" if text is None else str(text)
    if not text:
        raise ValueError("没有要输入的文字")
    if len(text) > 3000:
        raise ValueError("一次输入的文字太长（%d 字符），请分几次输入" % len(text))
    try:
        gap = max(0.0, min(0.2, float(interval)))
    except Exception:
        gap = TYPE_INTERVAL
    count = 0
    for ch in text:
        cp = ord(ch)
        pairs = [cp]
        if cp > 0xFFFF:          # emoji 等补充平面拆成代理对
            v = cp - 0x10000
            pairs = [0xD800 + (v >> 10), 0xDC00 + (v & 0x3FF)]
        for p in pairs:
            _send([_kb(scan=p, flags=KEYEVENTF_UNICODE),
                   _kb(scan=p, flags=KEYEVENTF_UNICODE | KEYEVENTF_KEYUP)])
            count += 1
        if gap:
            time.sleep(gap)
    if enter:
        _send([_kb(vk=0x0D), _kb(vk=0x0D, flags=KEYEVENTF_KEYUP)])
    return {"chars": len(text), "events": count, "enter": bool(enter)}


# ---------------- 窗口 ----------------

def _title(hwnd):
    n = user32.GetWindowTextLengthW(hwnd)
    if not n:
        return ""
    buf = ctypes.create_unicode_buffer(n + 1)
    user32.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value or ""


def _class(hwnd):
    buf = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, buf, 255)
    return buf.value or ""


def list_windows():
    """可见且有标题的窗口，矩形换算成物理像素。"""
    rows = []
    Proto = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_long)

    def cb(h, _l):
        hwnd = int(h)
        try:
            if not user32.IsWindowVisible(hwnd):
                return True
            t = _title(hwnd)
            if not t.strip():
                return True
            r = _RECT()
            user32.GetWindowRect(hwnd, ctypes.byref(r))
            # 最小化窗口的矩形在 (-32000,-32000)，标出来免得模型去点
            mini = r.left <= -32000 or r.top <= -32000
            rows.append({"hwnd": hwnd, "title": t[:100], "class": _class(hwnd)[:36],
                         "rect": rect_l2p(r), "minimized": mini,
                         "foreground": hwnd == user32.GetForegroundWindow()})
        except Exception:
            pass
        return True

    user32.EnumWindows(Proto(cb), 0)
    rows.sort(key=lambda x: (not x["foreground"], x["minimized"], x["title"]))
    return rows


def foreground_window():
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return None
    r = _RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(r))
    return {"hwnd": int(hwnd), "title": _title(hwnd), "class": _class(hwnd),
            "rect": rect_l2p(r)}


def find_window(title):
    want = str(title or "").strip().lower()
    if not want:
        return None
    best = None
    for w in list_windows():
        t = w["title"].lower()
        if t == want:
            return w
        if want in t and (best is None or len(t) < len(best["title"])):
            best = w
    return best


def activate_window(hwnd):
    hwnd = int(hwnd)
    if not user32.IsWindow(hwnd):
        raise ValueError("窗口已不存在（可能刚被关掉）")
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, 9)      # SW_RESTORE
        time.sleep(0.25)
    if user32.GetForegroundWindow() == hwnd:
        return True
    # Windows 有"前台锁"：后台进程不能随便把窗口顶到前台。
    # 标准绕法是把当前前台线程的输入队列 attach 过来，再调用 SetForegroundWindow。
    kernel32 = ctypes.windll.kernel32
    fg = user32.GetForegroundWindow()
    fg_tid = user32.GetWindowThreadProcessId(fg, None) if fg else 0
    my_tid = kernel32.GetCurrentThreadId()
    attached = False
    if fg_tid and my_tid and fg_tid != my_tid:
        try:
            attached = bool(user32.AttachThreadInput(my_tid, fg_tid, True))
        except Exception:
            attached = False
    try:
        user32.BringWindowToTop(hwnd)
        user32.ShowWindow(hwnd, 5)          # SW_SHOW
        user32.SetForegroundWindow(hwnd)
        user32.SetActiveWindow(hwnd)
    finally:
        if attached:
            try:
                user32.AttachThreadInput(my_tid, fg_tid, False)
            except Exception:
                pass
    time.sleep(0.25)
    if user32.GetForegroundWindow() == hwnd:
        return True
    # 最后一次尝试：轻点 ALT 解除前台锁（部分系统收到键盘事件后才放行）
    user32.keybd_event(0x12, 0, 0, 0)
    user32.keybd_event(0x12, 0, 2, 0)
    user32.SetForegroundWindow(hwnd)
    time.sleep(0.25)
    return user32.GetForegroundWindow() == hwnd


# ---------------- 截图 ----------------

def grab(region=None):
    """截图。region=None 截整个虚拟桌面；否则 (l,t,r,b) 为物理像素。"""
    img = _grab_all()
    if not region:
        return img, (0, 0, img.size[0], img.size[1])
    l, t, r, b = [int(v) for v in region]
    if r <= l or b <= t:
        raise ValueError("截图区域不合法：右/下必须大于左/上")
    l, t = max(0, l), max(0, t)
    r = min(r, img.size[0])
    b = min(b, img.size[1])
    if r <= l or b <= t:
        raise ValueError("截图区域完全在屏幕外")
    return img.crop((l, t, r, b)), (l, t, r, b)


def image_to_jpeg(img, quality=82):
    buf = io.BytesIO()
    # JPEG 比 PNG 小 5-10 倍：整屏 PNG 常有 3-5MB，存盘和后续读取都慢
    img.convert("RGB").save(buf, format="JPEG", quality=quality, optimize=True)
    return buf.getvalue()


# ---------------- 界面文字（UI Automation） ----------------

_UIA_FAILED = False


def _uia():
    """每个线程各自创建 IUIAutomation 实例（COM 套间不能跨线程复用）。"""
    global _UIA_FAILED
    if _UIA_FAILED:
        raise RuntimeError("读界面文字不可用（之前初始化就失败了）")
    try:
        import comtypes
        import comtypes.client
        mod = comtypes.client.GetModule("UIAutomationCore.dll")
        auto = comtypes.client.CreateObject(mod.CUIAutomation, interface=mod.IUIAutomation)
        return auto
    except Exception as e:
        raise RuntimeError("读界面文字初始化失败：%s（需要 comtypes）" % str(e)[:160])


def read_ui_text(hwnd=None, max_items=MAX_UI_ITEMS, include_offscreen=False):
    """读界面上的文字 + 坐标。

    返回 items: "类型|文字@左,上,右,下"（物理像素）。
    密码框内容一律跳过。
    """
    auto = _uia()
    if hwnd:
        el = auto.ElementFromHandle(int(hwnd))
        if el is None:
            raise ValueError("找不到该窗口（可能已经关闭）")
    else:
        fg = user32.GetForegroundWindow()
        el = auto.ElementFromHandle(fg) if fg else auto.GetRootElement()
    arr = el.FindAll(4, auto.CreateTrueCondition())   # 4 = descendants
    n = arr.Length
    limit = max(1, min(int(max_items or MAX_UI_ITEMS), 400))
    items, seen, chars, truncated = [], set(), 0, False
    for i in range(n):
        if len(items) >= limit:
            truncated = True
            break
        try:
            e = arr.GetElement(i)
            name = (e.CurrentName or "").strip()
            if not name:
                continue
            try:
                if e.CurrentIsPassword:
                    continue        # 密码内容绝不采集
            except Exception:
                pass
            if not include_offscreen:
                try:
                    if e.CurrentIsOffscreen:
                        continue
                except Exception:
                    pass
            r = e.CurrentBoundingRectangle
            if r.right <= r.left or r.bottom <= r.top:
                continue
            ctype = e.CurrentLocalizedControlType or "元素"
            rect = rect_l2p(r)
            key = (name, rect[0], rect[1])
            if key in seen:
                continue
            seen.add(key)
            line = "%s|%s@%d,%d,%d,%d" % (ctype, name[:160], rect[0], rect[1], rect[2], rect[3])
            if chars + len(line) > MAX_UI_CHARS:
                truncated = True
                break
            items.append(line)
            chars += len(line) + 1
        except Exception:
            continue
    title = _title(int(hwnd)) if hwnd else _title(user32.GetForegroundWindow())
    return {"title": title, "nodes": int(n), "count": len(items),
            "items": items, "truncated": truncated}


# ---------------- 权限与工具定义 ----------------

def normalize_tier(v):
    try:
        n = int(v)
    except Exception:
        return VIEW_ONLY
    return n if n in (VIEW_ONLY, WORKSPACE, FULL) else VIEW_ONLY


READ_TOOLS = {"screen_info", "list_windows", "read_screen_text", "capture_screen"}
ACTION_TOOLS = {"click", "type_text", "press_keys", "scroll", "move_mouse", "focus_window"}
# 会真正动到鼠标键盘的，必须用户确认
CONFIRM_TOOLS = ACTION_TOOLS


def _s(d):
    return {"type": "string", "description": d}


def _n(d):
    return {"type": "integer", "description": d}


TOOLS = [
    {"type": "function", "function": {
        "name": "screen_info",
        "description": "看屏幕基本情况：分辨率、缩放比例、当前最前端窗口、光标位置。",
        "parameters": {"type": "object", "properties": {"purpose": _s("本次目的")}}}},
    {"type": "function", "function": {
        "name": "list_windows",
        "description": "列出屏幕上打开的窗口标题和位置。想知道有哪些程序在开着时用它。",
        "parameters": {"type": "object", "properties": {"purpose": _s("本次目的")}}}},
    {"type": "function", "function": {
        "name": "read_screen_text",
        "description": ("读界面上的文字和坐标，返回每行「类型|文字@左,上,右,下」。"
                        "这是看屏幕内容最准确的方式（比截图快、不用视觉模型）。"
                        "要点某个按钮就用它给的矩形中心：x=(左+右)/2、y=(上+下)/2。"
                        "读不到文字说明是不含文字的界面（如画图、游戏），那时改用 capture_screen。"),
        "parameters": {"type": "object", "properties": {
            "title": _s("窗口标题片段，留空表示当前最前端的窗口"),
            "max_items": _n("最多返回多少条（默认 80）"),
            "purpose": _s("本次目的")}}}},
    {"type": "function", "function": {
        "name": "capture_screen",
        "description": "截屏并保存为图片，返回图片路径。用于看界面长相、确认操作后的效果。"
                       "要读界面上的文字优先用 read_screen_text（快且准）；"
                       "只有游戏、画图等读不到文字的界面才把 read_text 设为 true 走图片识别（较慢，首次要等模型加载）。",
        "parameters": {"type": "object", "properties": {
            "title": _s("只截某个窗口（标题片段），留空截整屏"),
            "left": _n("区域左边（物理像素）"), "top": _n("上边"),
            "right": _n("右边"), "bottom": _n("下边"),
            "read_text": {"type": "boolean",
                          "description": "是否用视觉模型读图中文字（慢，仅在 read_screen_text 读不到时用）"},
            "purpose": _s("本次目的")}}}},
    {"type": "function", "function": {
        "name": "click",
        "description": ("移动鼠标并点击（单击/双击/右键）。坐标必须是物理像素，"
                        "从 read_screen_text 的矩形中心或截图上量出来。"),
        "parameters": {"type": "object", "properties": {
            "x": _n("横坐标（物理像素，0 ~ 屏幕宽度）"),
            "y": _n("纵坐标（物理像素，0 ~ 屏幕高度）"),
            "button": {"type": "string", "enum": ["left", "right", "middle"],
                       "description": "鼠标键，默认 left"},
            "clicks": _n("点击次数，双击填 2（默认 1）"),
            "purpose": _s("点这里是为了做什么")}, "required": ["x", "y"]}}},
    {"type": "function", "function": {
        "name": "type_text",
        "description": "往当前聚焦的输入框打字（中文英文都行）。先用 click 点进输入框再输入。",
        "parameters": {"type": "object", "properties": {
            "text": _s("要输入的文字"),
            "enter": {"type": "boolean", "description": "输入完顺带按回车"},
            "purpose": _s("本次目的")}, "required": ["text"]}}},
    {"type": "function", "function": {
        "name": "press_keys",
        "description": ("按按键或组合键，如 keys=[\"ctrl\",\"c\"]、[\"alt\",\"tab\"]、"
                        "[\"enter\"]、[\"f5\"]。多项时最后一项是动作键、前面当修饰键。"),
        "parameters": {"type": "object", "properties": {
            "keys": {"type": "array", "items": {"type": "string"},
                     "description": "按键序列"},
            "purpose": _s("本次目的")}, "required": ["keys"]}}},
    {"type": "function", "function": {
        "name": "scroll",
        "description": "在某坐标位置滚动滚轮翻页。amount 正数向上、负数向下（一格约一行）。",
        "parameters": {"type": "object", "properties": {
            "x": _n("横坐标（物理像素）"), "y": _n("纵坐标（物理像素）"),
            "amount": _n("滚动格数，如 -5 表示向下 5 格"),
            "purpose": _s("本次目的")}, "required": ["x", "y", "amount"]}}},
    {"type": "function", "function": {
        "name": "move_mouse",
        "description": "只把光标移到某个坐标，不点击（可用于触发悬停提示）。",
        "parameters": {"type": "object", "properties": {
            "x": _n("横坐标（物理像素）"), "y": _n("纵坐标（物理像素）"),
            "purpose": _s("本次目的")}, "required": ["x", "y"]}}},
    {"type": "function", "function": {
        "name": "focus_window",
        "description": ("把某个窗口切到最前面（最小化的会先恢复）。"
                        "要操作某个软件前先切过去，否则文字和点击都落在别的窗口上。"),
        "parameters": {"type": "object", "properties": {
            "title": _s("窗口标题片段"), "purpose": _s("本次目的")}, "required": ["title"]}}},
]

TOOL_NAMES = {t["function"]["name"] for t in TOOLS}


def build_tools(agent_on, tier, screen_on):
    """屏幕工具要三个条件同时满足才暴露：智能体开、权限不是仅可查看、用户打开屏幕开关。"""
    if not agent_on or not screen_on:
        return []
    if normalize_tier(tier) == VIEW_ONLY:
        return []
    return list(TOOLS)


def screen_prompt(agent_on, tier, screen_on):
    """往系统提示词说明屏幕能力边界和坐标取法。"""
    if not agent_on or not screen_on or normalize_tier(tier) == VIEW_ONLY:
        return ""
    w, h = physical_size()
    return ("\n【屏幕读取与操作】你现在能看屏幕也能动鼠标键盘。"
            "看：screen_info、list_windows、read_screen_text（首选，直接给文字和坐标）、capture_screen（截图）。"
            "动：click、type_text、press_keys、scroll、move_mouse、focus_window。"
            f"坐标一律用屏幕物理像素，当前屏幕 {w}x{h}，显示缩放约 {int(round(scale()*100))}%。"
            "要点某个按钮，先 read_screen_text 拿到它的矩形，点中心 x=(左+右)/2、y=(上+下)/2；"
            "绝不凭感觉猜坐标。操作某个软件之前先用 focus_window 切到它。"
            "每做完一步操作，要用 read_screen_text 或 capture_screen 检查实际结果再继续，"
            "不要声称已经点击或输入成功——必须等工具返回结果，失败就如实说明。"
            "涉及发送、删除、付款等不可逆操作，先问用户。")


def execute(name, args, tier, approved=False, save_dir=None, vision_fn=None):
    """统一执行入口。返回 dict，风格与 file_tools 一致。

    save_dir：capture_screen 的图片落盘目录
    vision_fn：可选的 (path, prompt) -> text 回调，用本地视觉模型读图
    """
    args = args if isinstance(args, dict) else {}
    tier = normalize_tier(tier)
    if tier == VIEW_ONLY:
        return {"ok": False, "denied": True,
                "error": "当前是「仅可查看」权限，我不能读取或操作屏幕。"
                         "需要请在左下角切换到「工作区内修改」。"}
    if name in CONFIRM_TOOLS and not approved:
        return {"ok": False, "denied": True, "error": "未获用户确认，拒绝执行该屏幕操作。"}
    try:
        if name == "screen_info":
            w, h = physical_size()
            lw, lh = _logical_size()
            fg = foreground_window() or {}
            return {"ok": True, "width": w, "height": h, "scale": scale(),
                    "logical": [lw, lh], "cursor": list(current_cursor()),
                    "foreground": fg.get("title") or "(无)",
                    "foreground_rect": fg.get("rect"),
                    "window_count": len(list_windows())}

        if name == "list_windows":
            rows = list_windows()
            lines = []
            for r in rows[:50]:
                lines.append("%s%s @%d,%d,%d,%d%s" % (
                    "★" if r["foreground"] else " ", r["title"], *r["rect"],
                    "（已最小化，需先 focus_window）" if r["minimized"] else ""))
            return {"ok": True, "count": len(rows),
                    "entries": "\n".join(lines) or "(没有可见窗口)",
                    "hint": "★ 是当前最前端的窗口。坐标为物理像素"}

        if name == "read_screen_text":
            title = str(args.get("title") or "").strip()
            hwnd = None
            if title:
                win = find_window(title)
                if not win:
                    return {"ok": False, "error": "没找到标题含「%s」的窗口。"
                                                  "先用 list_windows 看看实际开着哪些" % title}
                if win["minimized"]:
                    return {"ok": False, "error": "「%s」是最小化状态，先 focus_window 切出来" % win["title"]}
                hwnd = win["hwnd"]
            r = read_ui_text(hwnd=hwnd, max_items=args.get("max_items") or 80)
            body = "\n".join(r["items"])
            scope = r["title"] or "当前最前端窗口"
            # 只读到窗口边框控件（最小化/最大化/关闭/系统菜单）说明这个程序
            # 没把自己的内容暴露给系统辅助功能接口 —— 自绘界面常见（tkinter、游戏、
            # 部分国产软件）。必须明确说"没读到内容"，否则模型会以为界面就这几个按钮。
            frame_only = bool(r["items"]) and all(
                any(k in it for k in ("最小化", "最大化", "还原", "关闭", "|系统"))
                for it in r["items"])
            if frame_only:
                extra = (" 这个程序只暴露了窗口边框按钮，界面内容没有开放给系统"
                         "（tkinter、游戏、部分自绘软件常见）。"
                         "别以为界面就只有这些按钮 —— 要用 capture_screen 看图，"
                         "需要读图中文字时把 read_text 设为 true。")
            elif not r["count"]:
                extra = (" 这个界面读不到文字（可能是不含文字的窗口），改用 capture_screen 看图"
                         "，需要识字就带上 read_text:true。")
            else:
                extra = ""
            return {"ok": True, "window": scope, "count": r["count"], "scanned": r["nodes"],
                    "truncated": r["truncated"], "content": body,
                    "path": "screen://" + (scope or ""), "frame_only": frame_only,
                    "hint": "共扫描 %d 个界面元素，返回 %d 条含文字的。"
                            "点击时取坐标中心：x=(左+右)/2、y=(上+下)/2。"
                            % (r["nodes"], r["count"]) + extra}

        if name == "capture_screen":
            region = None
            title = str(args.get("title") or "").strip()
            if title:
                win = find_window(title)
                if not win:
                    return {"ok": False, "error": "没找到标题含「%s」的窗口" % title}
                region = win["rect"]
            elif all(k in args for k in ("left", "top", "right", "bottom")):
                try:
                    region = [int(args[k]) for k in ("left", "top", "right", "bottom")]
                except Exception:
                    return {"ok": False, "error": "截图区域的 left/top/right/bottom 必须是整数"}
            img, box = grab(region)
            data = image_to_jpeg(img)
            path = None
            if save_dir:
                os.makedirs(save_dir, exist_ok=True)
                path = os.path.join(save_dir, time.strftime("%Y%m%d_%H%M%S_")
                                    + "%06x" % (int(time.time() * 1000) & 0xFFFFFF) + ".jpg")
                with open(path, "wb") as f:
                    f.write(data)
            read_text = None
            want_ocr = bool(args.get("read_text"))
            if vision_fn and path and want_ocr:
                try:
                    read_text = vision_fn(path, "把这张屏幕截图里的文字和界面内容按顺序尽量完整地列出来，"
                                                "读不出来的不要编造。")
                except Exception:
                    read_text = None
            return {"ok": True, "path": path, "url": ("/media/" + os.path.basename(path)) if path else None,
                    "size": list(img.size), "bytes": len(data),
                    "region": list(box), "read_text": read_text,
                    "note": ("图片已保存" if path else "未指定保存目录，只返回尺寸")
                            + ("" if not want_ocr or read_text else
                               "。图中文字识别没成功：可先用 read_screen_text 读界面文字；"
                               "确实需要识图请确认已配置视觉模型")}

        if name == "click":
            x, y = _coord(args)
            if isinstance(x, dict):
                return x
            r = do_click(x, y, args.get("button"), args.get("clicks"))
            time.sleep(0.35)       # 等界面响应
            fg = foreground_window() or {}
            r["foreground_after"] = fg.get("title") or ""
            r["note"] = "点击已发出。界面有没有变要用 read_screen_text 或 capture_screen 确认，别猜。"
            return {"ok": True, **r}

        if name == "move_mouse":
            x, y = _coord(args)
            if isinstance(x, dict):
                return x
            return {"ok": True, **do_move(x, y)}

        if name == "scroll":
            x, y = _coord(args)
            if isinstance(x, dict):
                return x
            return {"ok": True, **do_scroll(x, y, args.get("amount"))}

        if name == "type_text":
            return {"ok": True, **do_type_text(args.get("text"), bool(args.get("enter")))}

        if name == "press_keys":
            return {"ok": True, **do_press_keys(args.get("keys"))}

        if name == "focus_window":
            win = find_window(args.get("title"))
            if not win:
                return {"ok": False, "error": "没找到标题含「%s」的窗口。"
                                              "用 list_windows 确认实际标题" % str(args.get("title") or "")}
            ok = activate_window(win["hwnd"])
            return {"ok": bool(ok), "path": "window://" + win["title"],
                    "title": win["title"], "rect": win["rect"], "activated": bool(ok),
                    "note": ("已切到最前面，现在可以 read_screen_text 看它的内容"
                             if ok else "系统没让该窗口到前台（可能被别的窗口占着）")}

        return {"ok": False, "error": "未知屏幕工具: %s" % name}
    except ValueError as e:
        return {"ok": False, "error": str(e)}
    except RuntimeError as e:
        return {"ok": False, "error": str(e)}
    except Exception as e:
        return {"ok": False, "error": "%s: %s" % (type(e).__name__, str(e)[:200])}


def _coord(args):
    """把 x/y 参数校验成整数物理坐标。返回 (x, y)；出错时返回 (错误dict, None)。"""
    try:
        x, y = int(args.get("x")), int(args.get("y"))
    except Exception:
        return ({"ok": False, "error": "x/y 必须是整数坐标（屏幕物理像素）。"
                                       "从 read_screen_text 的矩形中心取，别猜"}, None)
    w, h = physical_size()
    if not (0 <= x < w and 0 <= y < h):
        return ({"ok": False, "error": "坐标 (%d,%d) 超出屏幕范围（%dx%d 物理像素）。"
                                       "先 read_screen_text 拿到真实矩形" % (x, y, w, h)}, None)
    return (x, y)
