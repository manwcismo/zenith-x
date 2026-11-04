"""按机器实际情况挑 llama-server 的并行参数。

这些参数的最优值完全由硬件决定，写死在默认配置里等于用别人的机器给自己定参数。
实测（Ultra 9 275HX，24 核；Qwen3.6-35B-A3B Q4，24 层专家放 CPU）：

    线程数   pp512(预填充)   tg128(生成)
     24        48.6 t/s       33.0 t/s     ← llama.cpp 默认，也就是最差
     12       110.0 t/s       30.0 t/s
     16       113.0 t/s       38.3 t/s     ← 本机最优

预填充直接决定首字延迟：同样一段话，48.6 t/s 要等 10 秒，113 t/s 只等 4 秒。
默认把所有核都开上反而最慢 —— 核数超过内存带宽能喂饱的点之后，多出来的核只是在
栅栏上互相等（本机是 8P+16E 的混合架构，E 核主频低，整队都得等它）。

所以线程数按"逻辑核数 × 2/3"给，且在真机上可以实测覆盖（见 measure_best_threads）。
"""

import json
import os
import platform
import re
import subprocess
import sys

_CACHE = {}
_CACHE_FILE = None


def bind(data_dir):
    """把硬件信息缓存到数据目录，避免每次启动都去问系统。"""
    global _CACHE_FILE
    try:
        _CACHE_FILE = os.path.join(str(data_dir), "hardware.json")
    except Exception:
        _CACHE_FILE = None


def _ps(cmd, timeout=8):
    if sys.platform != "win32":
        return ""
    try:
        flags = 0x08000000  # CREATE_NO_WINDOW
        out = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", cmd],
                             capture_output=True, text=True, timeout=timeout,
                             creationflags=flags)
        return out.stdout or ""
    except Exception:
        return ""


def cpu_info():
    """{name, cores, logical}。cores = 物理核，logical = 线程数。"""
    if "cpu" in _CACHE:
        return _CACHE["cpu"]
    info = {"name": "", "cores": 0, "logical": os.cpu_count() or 8}
    # 先读上次的缓存：硬件不会变，没必要每次都跑 PowerShell（约 0.6 秒）
    try:
        if _CACHE_FILE and os.path.isfile(_CACHE_FILE):
            with open(_CACHE_FILE, "r", encoding="utf-8") as f:
                old = json.load(f) or {}
            c = old.get("cpu") or {}
            if c.get("logical") == info["logical"] and c.get("cores"):
                _CACHE["cpu"] = c
                return c
    except Exception:
        pass
    out = _ps("Get-CimInstance Win32_Processor | "
              "Select-Object -First 1 Name,NumberOfCores,NumberOfLogicalProcessors | "
              "ForEach-Object { \"$($_.Name)|$($_.NumberOfCores)|$($_.NumberOfLogicalProcessors)\" }")
    line = (out or "").strip().splitlines()[-1] if (out or "").strip() else ""
    if "|" in line:
        parts = line.split("|")
        try:
            info["name"] = parts[0].strip()
            info["cores"] = int(parts[1])
            info["logical"] = int(parts[2]) or info["logical"]
        except Exception:
            pass
    if not info["cores"]:
        info["cores"] = info["logical"]
    _CACHE["cpu"] = info
    _save_cache()
    return info


def gpu_info():
    """[{name, total_mb, free_mb}]；没装 NVIDIA 驱动时返回空列表。"""
    if "gpu" in _CACHE:
        return _CACHE["gpu"]
    rows = []
    try:
        flags = 0x08000000 if sys.platform == "win32" else 0
        out = subprocess.run(["nvidia-smi", "--query-gpu=name,memory.total,memory.free",
                              "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=6, creationflags=flags)
        for ln in (out.stdout or "").splitlines():
            p = [x.strip() for x in ln.split(",")]
            if len(p) >= 3 and p[1].isdigit():
                rows.append({"name": p[0], "total_mb": int(p[1]), "free_mb": int(p[2])})
    except Exception:
        pass
    _CACHE["gpu"] = rows
    if rows:
        _save_cache()
    return rows


def _save_cache():
    try:
        if not _CACHE_FILE:
            return
        old = {}
        if os.path.isfile(_CACHE_FILE):
            try:
                with open(_CACHE_FILE, "r", encoding="utf-8") as f:
                    old = json.load(f) or {}
            except Exception:
                old = {}
        old.update({"cpu": _CACHE.get("cpu") or old.get("cpu") or {},
                    "gpu": _CACHE.get("gpu") or old.get("gpu") or [],
                    "os": platform.platform()})
        tmp = _CACHE_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(old, f, ensure_ascii=False, indent=1)
        os.replace(tmp, _CACHE_FILE)
    except Exception:
        pass


def recommend_threads(logical=None, cores=None):
    """生成线程数。

    逻辑核 ≤ 8 时全用（小机器没得挑）；再往上按 2/3 取偶数：
    多出来的核喂不饱内存带宽，只会在同步栅栏上空等，反而拖慢预填充。
    24 核 → 16，20 核 → 12，16 核 → 10，32 核 → 20。
    """
    logical = int(logical or (os.cpu_count() or 8))
    if logical <= 8:
        return logical
    t = int(round(logical * 2.0 / 3.0))
    if t % 2:
        t -= 1                      # 取偶数，少一半栅栏抖动
    return max(6, min(t, logical))


def recommend(cfg, model_bytes=None):
    """给一份配置算出建议值。返回值里的键可以直接写回 cfg。"""
    cpu = cpu_info()
    out = {
        "threads": recommend_threads(cpu["logical"], cpu["cores"]),
        # 批大小不用往上调：本机实测 ubatch 512 → 1024 之后预填充从 112.96 掉到
        # 104.89 t/s，生成也从 38.3 掉到 37.6。"更大批更快"只在大显存+纯 GPU 时成立，
        # 这里专家有一部分在 CPU 上跑，批太大只是让 CPU 那段更堵。
        "batch_size": 1024,
        "ubatch_size": 512,
        "cache_reuse": 256,
        "notes": [],
    }
    out["threads_batch"] = out["threads"]
    if model_bytes and model_bytes > 0:
        # 模型比内存还大时不要 mlock：锁不住只会把系统拖进交换
        total_mb = _ram_mb()
        if total_mb and model_bytes / 1024 ** 2 < total_mb * 0.55:
            out["mlock"] = True
            out["notes"].append("模型装得进内存，锁定驻留避免换页")
        else:
            out["mlock"] = False
    gpus = gpu_info()
    if gpus:
        out["gpu"] = gpus[0]["name"]
    out["cpu"] = cpu["name"] or ("%d 核" % cpu["logical"])
    return out


def _ram_mb():
    try:
        import ctypes

        class _M(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                        ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                        ("a", ctypes.c_ulonglong), ("b", ctypes.c_ulonglong),
                        ("c", ctypes.c_ulonglong), ("d", ctypes.c_ulonglong),
                        ("e", ctypes.c_ulonglong)]
        m = _M()
        m.dwLength = ctypes.sizeof(_M)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m)):
            return int(m.ullTotalPhys / 1024 ** 2)
    except Exception:
        pass
    return 0


def vram_free_mb():
    g = gpu_info()
    return g[0]["free_mb"] if g else 0


def measure_best_threads(server_exe, model_file, extra_args=None, ctx=4096,
                         candidates=None, timeout=1200, progress=None):
    """用随包附带的 llama-bench 实测本机最优线程数。

    只测 pp（预填充）和 tg（生成）各一次，够用来排序；每次换线程数都要重新载入
    模型，所以候选值控制在 3 个以内 —— 全跑一遍大约 3-6 分钟，只做一次。
    """
    exe_dir = os.path.dirname(str(server_exe))
    bench = os.path.join(exe_dir, "llama-bench.exe")
    if not os.path.isfile(bench):
        return {"ok": False, "error": "这个 llama.cpp 包里没有 llama-bench.exe，无法实测"}
    cpu = cpu_info()
    if not candidates:
        n = cpu["logical"]
        candidates = sorted({recommend_threads(n), max(4, n // 2), n})
    best, rows = None, []
    for t in candidates:
        if progress:
            progress("正在测 %d 线程（%d/%d）…" % (t, candidates.index(t) + 1, len(candidates)))
        cmd = [bench, "-m", str(model_file), "-ngl", "99", "-fa", "1",
               "-t", str(t), "-p", "256", "-n", "64", "-r", "1", "-c", str(ctx)]
        cmd += [str(x) for x in (extra_args or [])]
        try:
            flags = 0x08000000 if sys.platform == "win32" else 0
            r = subprocess.run(cmd, capture_output=True, text=True,
                               timeout=timeout, creationflags=flags, cwd=exe_dir)
        except Exception as e:
            rows.append({"threads": t, "error": str(e)})
            continue
        pp = _bench_val(r.stdout, "pp256")
        tg = _bench_val(r.stdout, "tg64")
        rows.append({"threads": t, "pp": pp, "tg": tg})
        if pp and tg:
            # 预填充权重更高：它决定"按下回车到看见第一个字"的等待
            score = pp * 0.7 + tg * 0.3 * 4
            if best is None or score > best["score"]:
                best = {"threads": t, "pp": pp, "tg": tg, "score": score}
    if not best:
        return {"ok": False, "error": "实测没有拿到有效结果", "rows": rows}
    return {"ok": True, "best": best["threads"], "pp": best["pp"], "tg": best["tg"],
            "rows": rows}


def _bench_val(text, key):
    for ln in (text or "").splitlines():
        if key in ln and "±" in ln:
            try:
                return float(re.split(r"\s*\|\s*", ln.strip())[-2].split("±")[0].strip())
            except Exception:
                continue
    return 0.0
