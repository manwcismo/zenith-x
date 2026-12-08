# -*- coding: utf-8 -*-
"""ZENITH-X · GPU 查询统一入口（NVML 优先，nvidia-smi 兜底）。

以前全项目有 4 处各自拉起 nvidia-smi 子进程（驾驶舱采样、自适应显存计算、
视觉模型放卡判断、设置页硬件信息）。每次调用实测 ~185ms，而驾驶舱采样
每 2 秒就来一发 —— 等于常驻烧掉约 9% 的一个核，笔记本上还费电。

本机驱动在 System32 里带了 nvml.dll（NVML），用 ctypes 直调
单次 <0.2ms，不需要 pip 装任何东西。NVML 打不开（驱动异常/非 NVIDIA）
才退回 nvidia-smi，语义与原来完全一致。

所有查询带 1 秒 TTL 缓存：驾驶舱每秒轮询一次 cockpit，后端采样 2 秒一轮，
同一秒内的重复提问直接吃缓存。NVML 调用加锁（官方声明它不是线程安全的）。
"""

import ctypes
import os
import subprocess
import threading
import time

_LOCK = threading.Lock()
_CACHE = {"ts": 0.0, "items": None}
_TTL = 1.0

# ---- NVML 惰性初始化（第一次查询才加载 dll，不让 import 变慢） ----
_NVML = None
_HND = None
_INITED = False


class _MemV2(ctypes.Structure):
    _fields_ = [("total", ctypes.c_ulonglong), ("free", ctypes.c_ulonglong),
                ("used", ctypes.c_ulonglong), ("reserved", ctypes.c_ulonglong)]


class _MemV1(ctypes.Structure):
    _fields_ = [("total", ctypes.c_ulonglong), ("free", ctypes.c_ulonglong),
                ("used", ctypes.c_ulonglong)]


class _Util(ctypes.Structure):
    _fields_ = [("gpu", ctypes.c_uint), ("memory", ctypes.c_uint)]


def _load_nvml():
    """加载 nvml.dll 并初始化。失败就记住结果，之后不再重试。"""
    global _NVML, _HND, _INITED
    if _INITED:
        return _NVML is not None
    _INITED = True
    cands = ["nvml.dll",
             os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "System32", "nvml.dll"),
             r"C:\Program Files\NVIDIA Corporation\NVSMI\nvml.dll"]
    for p in cands:
        try:
            _NVML = ctypes.WinDLL(p)
            break
        except OSError:
            continue
    if _NVML is None:
        return False
    try:
        rc = _NVML.nvmlInit_v2()
        if rc != 0:
            rc = _NVML.nvmlInit()
        if rc != 0:
            raise OSError("nvmlInit rc=%s" % rc)
        h = ctypes.c_void_p()
        if _NVML.nvmlDeviceGetHandleByIndex_v2(0, ctypes.byref(h)) != 0:
            raise OSError("no NVIDIA device")
        _HND = h
        return True
    except Exception:
        _NVML = None
        _HND = None
        return False


def _decode_name(buf):
    try:
        return bytes(buf).split(b"\x00")[0].decode("utf-8", "replace").strip()
    except Exception:
        return ""


def _via_nvml():
    """NVML 路径：返回本机所有 NVIDIA 卡的指标列表。失败返回 []。"""
    if _NVML is None or _HND is None:
        return []
    out = []
    with _LOCK:
        try:
            name_buf = (ctypes.c_char * 96)()
            if _NVML.nvmlDeviceGetName(_HND, name_buf, 96) == 0:
                name = _decode_name(name_buf)
            else:
                name = ""
            mem = _MemV2()
            fn_v2 = getattr(_NVML, "nvmlDeviceGetMemoryInfo_v2", None)
            if fn_v2 is not None and fn_v2(_HND, ctypes.byref(mem)) != 0:
                fn_v2 = None
            if fn_v2 is None:
                mem = _MemV1()
                if _NVML.nvmlDeviceGetMemoryInfo(_HND, ctypes.byref(mem)) != 0:
                    return []
            util = _Util()
            if _NVML.nvmlDeviceGetUtilizationRates(_HND, ctypes.byref(util)) != 0:
                util.gpu, util.memory = 0, 0
            temp = ctypes.c_uint(0)
            _NVML.nvmlDeviceGetTemperature(_HND, 0, ctypes.byref(temp))
            total = int(mem.total) // (1024 * 1024)
            free = int(mem.free) // (1024 * 1024)
            used = int(mem.used) // (1024 * 1024)
            out.append({"name": name, "total_mib": total, "free_mib": free,
                        "used_mib": used, "util": int(util.gpu), "temp": int(temp.value)})
        except Exception:
            return []
    return out


def _via_smi():
    """nvidia-smi 兜底路径（~185ms/次，只有 NVML 打不开时才会走到）。"""
    rows = []
    try:
        kwargs = {}
        if os.name == "nt":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,memory.used,memory.total,utilization.gpu,temperature.gpu",
             "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=8, **kwargs)
        for line in (out.stdout or "").splitlines():
            p = [x.strip() for x in line.split(",")]
            if len(p) >= 5 and p[1].isdigit() and p[2].isdigit():
                rows.append({"name": p[0], "used_mib": int(p[1]), "total_mib": int(p[2]),
                             "util": int(float(p[3])) if p[3] else 0,
                             "temp": int(float(p[4])) if p[4] else 0,
                             "free_mib": int(p[2]) - int(p[1])})
    except Exception:
        pass
    return rows


def snapshot(refresh=False):
    """[{name, total_mib, free_mib, used_mib, util, temp}]；查不到返回 []。

    1 秒 TTL 缓存：同一秒内的多个调用方（驾驶舱/自适应/放卡判断）共享一次查询。
    """
    now = time.time()
    if not refresh and _CACHE["items"] is not None and (now - _CACHE["ts"]) < _TTL:
        return _CACHE["items"]
    items = _via_nvml() if _NVML is not None or _load_nvml() else []
    if not items:
        items = _via_smi()
    _CACHE["ts"] = now
    _CACHE["items"] = items
    return items


def free_mib():
    """全部卡里空闲显存最少的那张（保守口径，原来 _gpu_free_mib 的语义）。"""
    items = snapshot()
    vals = [int(s.get("free_mib") or 0) for s in items]
    return min(vals) if vals else None


def vram_best():
    """空闲显存最多的一张卡 → (总 MiB, 空闲 MiB)；查不到 (0, 0)（原 gpu_vram 语义）。"""
    items = snapshot()
    best = (0, 0)
    for s in items:
        t, fr = int(s.get("total_mib") or 0), int(s.get("free_mib") or 0)
        if fr > best[1]:
            best = (t, fr)
    return best
