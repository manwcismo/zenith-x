"""ZENITH-X · 本地画图服务（Forge / A1111 兼容 API）

现状（实测）：
  * Forge 已安装在 <程序根目录>\\forge，自带 python + git，模型在 <程序根目录>\\sd\\models。
  * 显卡是 RTX 5070 Ti（sm_120），而本地 torch 只有 cu121（最高 sm_90），
    **GPU 不可用**，且不允许联网下载 cu128 版本。
  * 因此这里强制走 CPU：启动时设 CUDA_VISIBLE_DEVICES="" 并加 --always-cpu。
  * 实测速度（纯 CPU）：512²/8步 32s，768²/12步 123s，推算 1024²/25步 ≈ 7 分钟。

注意：sd-models 接口在这个 Forge 版本上有 pydantic schema bug（返回缺 config 字段会 500），
所以下面不去调它，改为直接扫模型目录。
"""

import json
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import urllib.error

_ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FORGE_DIR = os.path.join(_ROOT_DIR, "forge")
FORGE_PY = os.path.join(FORGE_DIR, "system", "python", "python.exe")
FORGE_WEBUI = os.path.join(FORGE_DIR, "webui")
FORGE_MODELS = os.path.join(FORGE_WEBUI, "models", "Stable-diffusion")
SD_MODELS_SRC = os.path.join(_ROOT_DIR, "sd", "models", "Stable-diffusion")
DEFAULT_PORT = 7860
DEFAULT_MODEL = "juggernautXL_v9.safetensors"      # 写实向，通用场景更合适
DEFAULT_NEGATIVE = "低质量, 模糊, 畸形, 多余手指, 水印, 文字"

_lock = threading.Lock()
_proc = None            # 我们启动的 Forge 进程句柄

# 本机 loopback 上「端口没开」的 connect 实测要 ~2043ms 才返回 10061（不是毫秒级拒绝），
# 而 /api/image/status 每次都要问两次端口，于是空跑一次要 4 秒。这里给结果加一层短 TTL 缓存：
# 正/负结果都缓存，UI 轮询就不会每次都付这笔钱；真的启停最多晚 2 秒才反映出来。
_UP_CACHE = {"port": None, "ts": 0.0, "ok": False}
_UP_TTL = 2.0


def configured():
    return os.path.exists(FORGE_PY) and os.path.exists(os.path.join(FORGE_WEBUI, "launch.py"))


def list_models():
    """扫盘列出可用的 checkpoint（不调 sd-models，避开该版本的 schema bug）。"""
    out = []
    for d in (FORGE_MODELS, SD_MODELS_SRC):
        if not os.path.isdir(d):
            continue
        for f in os.listdir(d):
            if f.lower().endswith((".safetensors", ".ckpt")):
                p = os.path.join(d, f)
                if p not in out:
                    out.append(f)
    return sorted(set(out))


def is_up(port=DEFAULT_PORT, timeout=3, cached=False):
    """WebUI 是否已起来（含 API 路由）。
    注意：只看端口/根路径是不够的 —— 那时 --api 的路由还没注册，
    调用 /sdapi/* 会得到 404。这里必须确认 API 真的可用。
    cached=True 时结果留 _UP_TTL 秒：轮询路径用这个，启停路径（start/wait）用默认的实时探测。"""
    now = time.time()
    if cached and _UP_CACHE["port"] == port and (now - _UP_CACHE["ts"]) < _UP_TTL:
        return _UP_CACHE["ok"]
    ok = _probe_up(port, timeout)
    if cached:
        _UP_CACHE.update({"port": port, "ts": now, "ok": ok})
    return ok


def _probe_up(port, timeout):
    # 先用短超时的 TCP 探测挡一道：本机端口没开时要 ~2 秒才回 10061（防火墙），
    # 两个 HTTP 探测各付一次就是 4 秒。端口都不通，HTTP 一定不通，直接判定未启动。
    try:
        s = socket.create_connection(("127.0.0.1", int(port)), timeout=min(0.8, timeout))
        s.close()
    except Exception:
        return False
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/internal/ping", timeout=timeout) as r:
            if r.status == 200:
                return True
    except Exception:
        pass
    # 用 /sdapi/v1/options 作为 API 就绪判据（该版本一定存在）
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/sdapi/v1/options", timeout=timeout) as r:
            return r.status == 200
    except urllib.error.HTTPError as e:
        return False            # 404 = 还没注册 API 路由
    except Exception:
        pass
    return False


def _env():
    e = dict(os.environ)
    e["PATH"] = os.pathsep.join([
        os.path.join(FORGE_DIR, "system", "git", "bin"),
        os.path.join(FORGE_DIR, "system", "python"),
        os.path.join(FORGE_DIR, "system", "python", "Scripts"),
        e.get("PATH", ""),
    ])
    e["SKIP_VENV"] = "1"
    e["TRANSFORMERS_CACHE"] = os.path.join(FORGE_DIR, "system", "transformers-cache")
    e["PYTORCH_ENABLE_UNSAFE_LOAD"] = "1"
    e["TORCH_FORCE_WEIGHTS_ONLY_LOAD"] = "0"
    # 关键：本地 torch 不支持 sm_120，强制 CPU（否则一生成就 CUDA kernel 报错）
    e["CUDA_VISIBLE_DEVICES"] = ""
    return e


def start(port=DEFAULT_PORT, log_path=None, wait=420):
    """启动 Forge（CPU 模式）。已启动则直接返回。返回 (ok, message)。"""
    if not configured():
        return False, "没找到 Forge（<程序根目录>\\forge），无法启动画图服务。"
    if is_up(port):
        return True, "画图服务已在运行。"
    with _lock:
        if is_up(port):
            return True, "画图服务已在运行。"
        log_path = log_path or os.path.join(os.environ.get("TEMP", "."), "forge_service.log")
        args = [
            FORGE_PY, "launch.py",
            "--api", "--skip-torch-cuda-test", "--always-cpu",
            # --no-half 是 CPU 上出正确图的关键（--precision full 会得到彩虹噪点）
            "--no-half", "--disable-nan-check",
            "--no-download-sd-model", "--skip-version-check",
            # 这里原本还有 --enable-insecure-extension-access：它把扩展的 API 访问
            # 对所有本机请求一律放开，等于把 7860 变成一个能装/能跑任意扩展的口子。
            # 默认不给。确实要用扩展 API（ControlNet 之类）时，临时把它加回来即可。
            # 显式绑定回环：不给 --listen（那是 0.0.0.0），也没有鉴权，
            # 所以这个端口只能本机访问。
            "--server-name", "127.0.0.1",
            "--port", str(port),
        ]
        try:
            lf = open(log_path, "ab")
        except Exception:
            lf = subprocess.DEVNULL
        kwargs = dict(cwd=FORGE_WEBUI, env=_env(),
                      stdout=lf, stderr=subprocess.STDOUT)
        if sys.platform == "win32":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            global _proc
            _proc = subprocess.Popen(args, **kwargs)
        except Exception as e:
            return False, f"启动画图服务失败: {e}"
        t0 = time.time()
        while time.time() - t0 < wait:
            if is_up(port):
                return True, f"画图服务已就绪（{int(time.time()-t0)} 秒）。"
            time.sleep(2)
        return False, f"画图服务启动超时（{wait} 秒）。详见 {log_path}"


def status(port=DEFAULT_PORT):
    return {
        "configured": configured(),
        "running": is_up(port, cached=True),
        "port": port,
        "models": list_models(),
        "default_model": DEFAULT_MODEL,
        "device": "cpu",
        "note": "本地 torch 不支持此显卡(sm_120)，只能 CPU 生成；1024²/25步 约 7 分钟一张。",
    }


def txt2img(prompt, negative="", steps=25, width=1024, height=1024,
            cfg=6.0, sampler="DPM++ 2M", seed=-1, model=None, port=DEFAULT_PORT,
            timeout=3600):
    """调用 Forge 生成图片；返回 {ok, images:[data-url], error, seconds, info}。"""
    if not is_up(port):
        return {"ok": False, "error": "画图服务没在运行，请先点“启动画图服务”。"}
    payload = {
        "prompt": prompt or "",
        "negative_prompt": negative or "",
        "steps": max(1, min(int(steps or 25), 150)),
        "width": max(64, min(int(width or 1024), 2048)),
        "height": max(64, min(int(height or 1024), 2048)),
        "cfg_scale": float(cfg or 6.0),
        "sampler_name": sampler or "DPM++ 2M",
        "seed": int(seed if seed is not None else -1),
        "batch_size": 1, "n_iter": 1,
    }
    mdl = model or DEFAULT_MODEL
    if mdl:
        # 显式指定 checkpoint，避免受 Forge 启动时选中的模型影响
        payload["override_settings"] = {"sd_model_checkpoint": mdl}
        payload["override_settings_restore_afterwards"] = False
    data = json.dumps(payload).encode()
    req = urllib.request.Request(f"http://127.0.0.1:{port}/sdapi/v1/txt2img",
                                 data=data, headers={"Content-Type": "application/json"})
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            j = json.loads(r.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        body = ""
        try:
            body = e.read().decode("utf-8", "replace")[:400]
        except Exception:
            pass
        return {"ok": False, "error": f"HTTP {e.code} {body}"}
    except Exception as e:
        return {"ok": False, "error": f"请求失败: {e}"}
    imgs = j.get("images") or []
    if not imgs:
        return {"ok": False, "error": "服务没有返回图片。"}
    secs = round(time.time() - t0, 1)
    return {"ok": True, "images": imgs, "seconds": secs,
            "info": j.get("info", "")[:2000],
            "model": mdl, "size": f"{payload['width']}x{payload['height']}",
            "steps": payload["steps"]}


def stop(port=DEFAULT_PORT):
    """停掉画图服务：优先杀我们自己启动的进程；若是外部启动的则按命令行匹配。"""
    global _proc
    killed = []
    if _proc is not None and _proc.poll() is None:
        try:
            _proc.terminate()
            try:
                _proc.wait(timeout=15)
            except Exception:
                _proc.kill()
            killed.append(_proc.pid)
        except Exception:
            pass
        _proc = None
    if sys.platform == "win32":
        # 兜底：按命令行找 Forge（launch.py + webui 目录），不碰其它 python
        ps = ("Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" | "
              "Where-Object { $_.CommandLine -like '*launch.py*' -and "
              "$_.CommandLine -like '*forge*' } | "
              "ForEach-Object { Stop-Process -Id $_.ProcessId -Force; $_.ProcessId }")
        try:
            out = subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                                 capture_output=True, text=True, timeout=60).stdout.strip()
            if out:
                killed += [x for x in out.split() if x.strip()]
        except Exception:
            pass
        return {"ok": True, "killed": killed}
    return {"ok": False, "error": "仅支持 Windows"}
