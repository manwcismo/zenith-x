try:
    import webview
except ImportError:
    webview = None  # 网页版（--web）不需要 pywebview
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
import threading
import time
import subprocess
import os
import socket
try:
    import ctypes
    from ctypes import wintypes
except ImportError:      # 非 Windows（网页版部署）下驾驶舱只显示模型指标
    ctypes = None
    wintypes = None
import json
import logging
import sys
import signal
import base64
import uuid
import hmac
import hashlib
import mimetypes
import glob
import re
import traceback
try:
    from kb_service import KB
except Exception:
    KB = None
import urllib.request
import urllib.error
import urllib.parse
import tempfile
from http.server import ThreadingHTTPServer

# 命令执行与权限分级放在独立模块，便于单独做安全测试
try:
    _HERE = os.path.dirname(os.path.abspath(__file__))
    if _HERE not in sys.path:
        sys.path.insert(0, _HERE)
    import agent_tools
except Exception as _e:            # 极端情况下不让整个应用起不来
    agent_tools = None
    print(f"[warn] agent_tools 模块加载失败，命令执行功能将不可用: {_e}")

# 参数自适应：按模型结构 + 此刻真实可用显存算 --n-cpu-moe / ctx，
# 避免把"12G 显存 + 11.27G 模型"这一个特例的魔数写死给所有场景。
try:
    import zx_autotune
except Exception as _e:
    zx_autotune = None
    print(f"[warn] zx_autotune 模块加载失败，将沿用固定参数: {_e}")

# 本地画图服务（Forge / A1111 兼容 API）
try:
    import image_service
except Exception as _e:
    image_service = None
    print(f"[warn] image_service 模块加载失败，画图功能将不可用: {_e}")

# 文件读写工具（读/写/改/列目录/查找/建目录）
try:
    import file_tools
except Exception as _e:
    file_tools = None
    print(f"[warn] file_tools 模块加载失败，文件读写功能将不可用: {_e}")

# 插件系统（扫描 plugins/ 并把插件 css/js 注入首页）
try:
    import zx_plugins
except Exception as _e:
    zx_plugins = None
    print("[warn] zx_plugins not loaded, plugin system disabled: %r" % (_e,))

# 屏幕读取与操作（截图/界面文字/鼠标键盘）
try:
    import screen_tools
except Exception as _e:
    screen_tools = None
    print(f"[warn] screen_tools 模块加载失败，屏幕功能将不可用: {_e}")

# 图片/视频能力（识图、生图、识视频、生视频）
try:
    import media_tools
except Exception as _e:
    media_tools = None
    print(f"[warn] media_tools 模块加载失败，图片视频功能将不可用: {_e}")

# 本地人脸识别（YuNet 检测 + SFace 特征，模型随程序走，不联网）
try:
    import face_auth
except Exception as _e:
    face_auth = None
    print(f"[warn] face_auth 模块加载失败，人脸登录将不可用: {_e}")
try:
    import face_cam
except Exception as _e:
    face_cam = None
    print(f"[warn] face_cam 模块加载失败，人脸登录将不可用: {_e}")
# 人脸模板的落盘保护：DPAPI 加密，老明文模板读到即升级
try:
    import face_vault
except Exception as _e:
    face_vault = None
    print(f"[warn] face_vault 模块加载失败，人脸模板将以明文保存: {_e}")

# 联网时的云端模型接入（OpenAI 兼容 / Anthropic），密钥只落在本地磁盘。
# 数据目录要等下面的迁移逻辑跑完才定得下来，所以这里只 import，bind 放后面。
try:
    import cloud_api
except Exception as _e:
    cloud_api = None
    print(f"[warn] cloud_api 模块加载失败，云端模型将不可用: {_e}")

# 按机器实际情况挑并行参数（线程数/批大小）。默认值在这里等于"按别人的机器配"，
# 实测同一份权重换个线程数，预填充能差 2.3 倍，也就是首字延迟差 6 秒。
try:
    import perf_tune
except Exception as _e:
    perf_tune = None
    print(f"[warn] perf_tune 模块加载失败，性能参数将使用固定默认值: {_e}")

APP_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.dirname(APP_DIR)          # 程序根目录（models / llama-* / workspace 都在这层）


def _discover_llama_server():
    r"""llama-server 定位：环境变量 > 程序根目录 llama-*/ > 常见安装根目录 > 旧默认。

    不写死绝对路径：整个目录改名/搬到别的盘、或者程序被装进
    %LOCALAPPDATA%\Programs 而引擎还留在原地，都能自己找到。
    """
    for key in ("ZX_LLAMA_SERVER", "QWEN_LLAMA_SERVER"):
        v = os.environ.get(key)
        if v and os.path.isfile(v):
            return v
    for base in (ROOT_DIR, r"C:\zenith", r"C:\qwen"):
        for pat in (os.path.join(base, "llama-*", "llama-server.exe"),
                    os.path.join(base, "*", "llama-server.exe")):
            hits = sorted(glob.glob(pat))
            if hits:
                return hits[0]
    return r"C:\zenith\llama-b11146-bin-win-cuda-13.4-x64\llama-server.exe"


def _discover_default_model():
    """默认主模型：llama-server 同级 models 里的第一个非投影 gguf。"""
    mdir = os.path.join(os.path.dirname(LLAMA_SERVER), "models")
    try:
        names = sorted(x for x in os.listdir(mdir)
                       if x.lower().endswith(".gguf")
                       and "mmproj" not in x.lower()
                       and "-vl" not in x.lower())
    except Exception:
        names = []
    if names:
        return os.path.join(mdir, names[0])
    return (r"C:\qwen\llama-b11146-bin-win-cuda-13.4-x64\models"
            r"\Qwen3.8-27B-Uncensored-HauhauCS-Aggressive-Q4_K_P.gguf")


LLAMA_SERVER = _discover_llama_server()
MODEL_FILE = _discover_default_model()

# 数据目录：安装版由安装器通过 ZX_DATA_DIR 指到 %LOCALAPPDATA%\ZENITH-X\data，
# 这样程序可以装在只读位置，卸载时也能选择"保留我的对话"。
DATA_DIR = os.environ.get("ZX_DATA_DIR") or os.path.join(APP_DIR, "zx_data")
# 老版本叫 qwen_data：直接改名，聊天记录 / 配置 / 头像一起搬过来。
# 改名失败（比如被占用）就退回旧目录，保证应用还能起来。
_OLD_DATA_DIR = os.path.join(APP_DIR, "qwen_data")
if os.path.isdir(_OLD_DATA_DIR) and not os.path.exists(DATA_DIR):
    try:
        os.rename(_OLD_DATA_DIR, DATA_DIR)
        print("[ZX] 数据目录已迁移: qwen_data -> zx_data")
    except Exception as _e:
        print("[ZX] 数据目录迁移失败，继续使用旧目录:", _e)
        DATA_DIR = _OLD_DATA_DIR
LOG_FILE = os.path.join(DATA_DIR, "llama_server.log")
CONFIG_FILE = os.path.join(DATA_DIR, "client_config.json")
MEDIA_DIR = os.path.join(DATA_DIR, "media")
TRAIN_DIR = os.path.join(DATA_DIR, "training")
LOGO_PATH = os.path.join(DATA_DIR, "logo_zenith_256.png")
# logo 读不到时用这张 1x1 透明 PNG 顶住：页面上有 4 处 <img src="/logo">
# （自绘标题栏、侧栏、登录页、欢迎页），回 404 就是四个碎图标同时出现。
_BLANK_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAACklEQVR4nGMAAQAABQAB"
    "DQottAAAAABJRU5ErkJggg==")
T2V_WF_FILE = os.path.join(DATA_DIR, "comfy_t2v_workflow.json")
I2V_WF_FILE = os.path.join(DATA_DIR, "comfy_i2v_workflow.json")
# WebView2 用户数据目录：会话历史 / 长期记忆 / 设置都靠 localStorage 存在这里，必须固定下来
STORAGE_PATH = os.path.join(DATA_DIR, "webview_storage")
# 背景视觉层 HALOFLUX（第三方，PolyForm Noncommercial 1.0.0，仅供个人非商业使用）
HALO_DIR = os.path.join(APP_DIR, "vendor", "haloflux")


def _resolve_app_icon():
    """任务栏 / Alt-Tab 用的图标路径，找不到就返回 None（宁可没图标也不能起不来）。

    pywebview 在 Windows 上只认 .ico：给 .png 的话 WinForms 建 Icon 时会直接抛异常，
    窗口整个起不来。所以：先找现成的 .ico；只有 png 时用 PIL 现转一份并缓存，
    PIL 不在也无所谓——反正无边框之后标题栏上是看不到图标的，只影响任务栏。
    """
    for p in (os.path.join(APP_DIR, "zenith.ico"),
              os.path.join(os.path.dirname(APP_DIR) or APP_DIR, "zenith.ico")):
        if os.path.isfile(p):
            return p
    out = os.path.join(DATA_DIR, "app_icon.ico")
    if os.path.isfile(out):
        return out
    if not os.path.isfile(LOGO_PATH):
        return None
    try:
        from PIL import Image
        im = Image.open(LOGO_PATH).convert("RGBA")
        im.save(out, format="ICO",
                sizes=[(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (16, 16)])
        return out
    except Exception:
        return None

# ===================== 驾驶舱：真实指标采样 =====================
# 驾驶舱里显示的每一个数字都必须来自这台机器的真实状态，不能是装饰用的假数据。
# 不引入 psutil / pynvml 之类的新依赖，全部走系统 API 与 nvidia-smi：
# 后台线程每 2 秒采一次，请求来了直接读缓存，绝不让 UI 去等采样。
class _MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [("dwLength", wintypes.DWORD), ("dwMemoryLoad", wintypes.DWORD),
                ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]


class _FILETIME(ctypes.Structure):
    _fields_ = [("dwLowDateTime", wintypes.DWORD), ("dwHighDateTime", wintypes.DWORD)]


_METRICS = {"gpu_used": 0, "gpu_total": 0, "gpu_util": 0, "gpu_temp": 0,
            "gpu_name": "", "ram_pct": 0, "ram_total_gb": 0, "ram_used_gb": 0,
            "cpu_pct": 0.0, "at": 0.0}
_METRICS_LOCK = threading.Lock()


def _ft_val(f):
    return (f.dwHighDateTime << 32) | f.dwLowDateTime


def _metrics_sampler():
    prev = None
    k32 = ctypes.windll.kernel32
    while True:
        # CPU：GetSystemTimes 两次快照取差值，空闲占比反过来就是占用率
        try:
            idle, kern, user = _FILETIME(), _FILETIME(), _FILETIME()
            if k32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kern), ctypes.byref(user)):
                cur = (_ft_val(idle), _ft_val(kern), _ft_val(user))
                if prev is not None:
                    di = cur[0] - prev[0]
                    tot = di + (cur[1] - prev[1]) + (cur[2] - prev[2])
                    if tot > 0:
                        with _METRICS_LOCK:
                            _METRICS["cpu_pct"] = round((tot - di) * 100.0 / tot, 1)
                prev = cur
        except Exception:
            pass
        # 内存
        try:
            st = _MEMORYSTATUSEX()
            st.dwLength = ctypes.sizeof(st)
            if k32.GlobalMemoryStatusEx(ctypes.byref(st)):
                with _METRICS_LOCK:
                    _METRICS["ram_pct"] = st.dwMemoryLoad
                    _METRICS["ram_total_gb"] = round(st.ullTotalPhys / 1073741824.0, 1)
                    _METRICS["ram_used_gb"] = round(
                        (st.ullTotalPhys - st.ullAvailPhys) / 1073741824.0, 1)
        except Exception:
            pass
        # 显卡
        try:
            out = subprocess.run(
                ["nvidia-smi", "--query-gpu=name,memory.used,memory.total,utilization.gpu,temperature.gpu",
                 "--format=csv,noheader,nounits"],
                capture_output=True, text=True, timeout=8,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            if out.returncode == 0 and out.stdout.strip():
                p = [x.strip() for x in out.stdout.strip().split("\n")[0].split(",")]
                if len(p) >= 5:
                    with _METRICS_LOCK:
                        _METRICS.update(gpu_name=p[0], gpu_used=int(float(p[1])),
                                        gpu_total=int(float(p[2])), gpu_util=int(float(p[3])),
                                        gpu_temp=int(float(p[4])), at=time.time())
        except Exception:
            pass
        time.sleep(2.0)


def cockpit_snapshot():
    """给驾驶舱的一份真实快照：模型 + 硬件 + 服务状态。"""
    with _METRICS_LOCK:
        m = dict(_METRICS)
    try:
        st = server_manager.status()
    except Exception:
        st = {}
    return {
        "ok": True,
        "model": st.get("model") or os.path.basename(str(CFG.get("model_file") or "")),
        "running": bool(st.get("running")),
        "ctx_size": CFG.get("ctx_size") or 0,
        "port": CFG.get("port"),
        "gpu": {"name": m.get("gpu_name") or "", "used": m.get("gpu_used", 0),
                "total": m.get("gpu_total", 0), "util": m.get("gpu_util", 0),
                "temp": m.get("gpu_temp", 0)},
        "cpu_pct": m.get("cpu_pct", 0.0),
        "ram_pct": m.get("ram_pct", 0),
        "ram_used_gb": m.get("ram_used_gb", 0),
        "ram_total_gb": m.get("ram_total_gb", 0),
        "sampled_at": m.get("at", 0),
    }
HALO_OK = os.path.isfile(os.path.join(HALO_DIR, "lab.html"))
# 原生 HALOFLUX（仓库里那个壁纸版，一行渲染代码都没改，只在外层加了桥接脚本）。
# 驾驶舱中央那颗"大风车"就是它，由本机真实指标驱动。
HALO_NATIVE_OK = os.path.isfile(os.path.join(HALO_DIR, "native", "index.html"))
for _d in (DATA_DIR, MEDIA_DIR, TRAIN_DIR, STORAGE_PATH):
    os.makedirs(_d, exist_ok=True)

logging.basicConfig(
    filename=LOG_FILE,
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s'
)

# ThreadingHTTPServer 会并发处理请求，而多处是“整文件重写”。
# 用一把全局锁 + 临时文件替换，避免两个写入者交错产出坏 JSON
# （client_config.json 一旦损坏，load_config 会静默回退默认值，用户的设置就“消失”了）。
CFG_LOCK = threading.RLock()

# 云端接入需要知道数据目录在哪（可能刚从 qwen_data 迁过来），这里才 bind 得上
if cloud_api is not None:
    try:
        cloud_api.bind(data_dir=DATA_DIR, lock=CFG_LOCK)
    except Exception as _e:
        print(f"[warn] cloud_api 初始化失败: {_e}")


def _cloud_deactivate():
    """关掉云端：服务列表留着，只是不再启用，对话回到本地 llama-server。"""
    if cloud_api is None:
        return
    try:
        d = cloud_api.load()
        d["active"] = {"provider": "", "model": "", "enabled": False}
        cloud_api.save(d)
    except Exception as _e:
        logging.error("关闭云端失败: %s", _e)


def save_json_atomic(path, obj):
    """先写同目录临时文件再 os.replace，保证读到的永远是完整 JSON。"""
    with CFG_LOCK:
        d = os.path.dirname(path) or "."
        os.makedirs(d, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".tmp_", suffix=".json", dir=d)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(obj, f, ensure_ascii=False, indent=2)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, path)
        except Exception:
            try:
                os.unlink(tmp)
            except Exception:
                pass
            raise

_CFG_VERSION = 2

# ===== 模型自动发现 =====
# 不绑模型：扫到什么就能用什么，DeepSeek 满血、1B 小模型、多模态都一样对待。
# 只有"根本不能对话"的辅助权重（视觉投影 / 向量 / 重排 / 语音）才跳过。
_GGUF_SKIP_KW = ("mmproj", "clip", "siglip", "vae", "embedding", "embed-", "embed_",
                 "reranker", "rerank", "bge-", "bge_", "gte-", "gte_", "minilm",
                 "e5-", "e5_", "jina", "whisper", "asr", "tts", "vits", "sovits",
                 "sensevoice", "paraformer", "onnx")
# 不按大小挑模型：满血 671B 的 DeepSeek 和 0.5B 的小钢炮一视同仁，扫到就列出来。
# 门槛只用来挡"半个文件 / 占位文件"这种明显不是模型的碎片（1MB 都算不上）。
_MIN_MODEL_BYTES = 1024 * 1024
_MODEL_SCAN = {"ts": 0.0, "key": "", "items": []}
_MODEL_SCAN_TTL = 4.0                   # 秒；同一目录 4 秒内只真正扫一次盘
_MODEL_SCAN_LOCK = threading.Lock()


def models_dir_of(server_exe=None):
    """模型目录：和 llama-server 同级。传 None 时用内置路径。"""
    exe = str(server_exe or LLAMA_SERVER)
    return os.path.join(os.path.dirname(exe), "models")


# 常见模型存放位置：不用用户手动填，只要存在就一起扫。
# （LM Studio 默认就装在这里，很多人第一个 gguf 其实躺在它那儿）
_DEFAULT_MODEL_DIRS = (
    os.path.join(os.path.expanduser("~"), ".lmstudio", "models"),
    os.path.join(os.path.expanduser("~"), ".cache", "lm-studio", "models"),
    os.path.join(os.path.expanduser("~"), ".ollama", "models"),
    os.path.join(os.path.expanduser("~"), "models"),
)


def extra_model_dirs():
    """额外模型目录 = 用户在设置里填的 + 本机常见模型仓库（存在才收）。
    模型散在别的盘也能扫到，不用非得塞进 llama-server 旁边。"""
    out = []
    try:
        cfg = globals().get("CFG") or {}
        raw = cfg.get("model_dirs") or []
        if isinstance(raw, str):
            raw = re.split(r"[\r\n;]+", raw)
        for d in raw:
            s = str(d or "").strip().strip('"')
            if s and os.path.isdir(s) and s not in out:
                out.append(s)
    except Exception:
        pass
    for d in _DEFAULT_MODEL_DIRS:
        try:
            if os.path.isdir(d) and d not in out:
                out.append(d)
        except Exception:
            pass
    return out


def _gguf_ok(fn):
    low = fn.lower()
    if not low.endswith(".gguf") or low.startswith("."):
        return False
    for kw in _GGUF_SKIP_KW:
        if kw in low:
            return False
    # 多分片模型只收第一片（00001-of-0000N / 00001.gguf），否则一个模型会出现 N 次
    m = re.search(r'-(\d{5})(?:-of-(\d{5}))?\.gguf$', low)
    if m and m.group(1) != "00001":
        return False
    return True


def _is_vision_name(name):
    low = str(name or "").lower()
    return ("-vl" in low) or ("vl-" in low) or ("vision" in low)


def scan_gguf_models(server_exe=None, use_cache=True, max_depth=3, include_vision=True):
    """扫描所有模型目录里可用的 gguf，按名字排序返回。

    不挑模型：只要是个能对话的 gguf（DeepSeek 满血、1B 小模型、多模态）就收，
    只挡住 mmproj / 向量 / 重排 / 语音这类根本不能对话的权重。
    除 llama-server 旁边的 models/，还会扫用户额外指定的目录。
    """
    roots = [models_dir_of(server_exe)] + extra_model_dirs()
    key = "|".join(os.path.normcase(os.path.abspath(r)) for r in roots)
    now = time.time()
    if use_cache:
        with _MODEL_SCAN_LOCK:
            if _MODEL_SCAN["key"] == key and (now - _MODEL_SCAN["ts"]) < _MODEL_SCAN_TTL:
                items = list(_MODEL_SCAN["items"])
                return items if include_vision else [m for m in items
                                                     if not _is_vision_name(m["name"])]
    items = []
    seen = set()
    try:
        for root in roots:
            if not os.path.isdir(root):
                continue
            base_depth = os.path.abspath(root).rstrip("\\/").count(os.sep)
            for dirpath, dirnames, filenames in os.walk(root):
                if os.path.abspath(dirpath).rstrip("\\/").count(os.sep) - base_depth >= max_depth:
                    dirnames[:] = []
                dirnames[:] = [d for d in dirnames if not d.startswith(".")]
                for fn in filenames:
                    if not _gguf_ok(fn):
                        continue
                    fp = os.path.join(dirpath, fn)
                    nk = os.path.normcase(os.path.abspath(fp))
                    if nk in seen:
                        continue
                    try:
                        st = os.stat(fp)
                    except OSError:
                        continue
                    if st.st_size < _MIN_MODEL_BYTES:
                        continue
                    seen.add(nk)
                    items.append({"path": fp, "name": fn,
                                  "size": st.st_size, "mtime": st.st_mtime})
    except Exception as e:
        logging.error("扫描模型目录失败: %s", e)
    # 纯文本对话模型排前面；视觉模型也能当主模型用，但排在后面，免得抢了默认位置
    items.sort(key=lambda it: (_is_vision_name(it["name"]), it["name"].lower(), it["path"].lower()))
    with _MODEL_SCAN_LOCK:
        _MODEL_SCAN.update({"ts": now, "key": key, "items": items})
    return list(items) if include_vision else [m for m in items
                                               if not _is_vision_name(m["name"])]


def find_model_in_scan(path, server_exe=None):
    """把用户传来的路径对回扫描结果，防止路径穿越 / 指向目录外的文件。"""
    if not path:
        return None
    want = os.path.normcase(os.path.abspath(str(path)))
    for m in scan_gguf_models(server_exe, use_cache=False, include_vision=True):
        if os.path.normcase(os.path.abspath(m["path"])) == want:
            return m
    return None


def pretty_model_label(name):
    """给自动发现的模型起个人类可读的名字：去扩展名，过长截断。"""
    s = re.sub(r'\.gguf$', '', str(name or ''), flags=re.I)
    return s if len(s) <= 52 else s[:25] + '…' + s[-24:]


def load_config():
    cfg = {
        "server_exe": LLAMA_SERVER,
        "model_file": MODEL_FILE,
        "host": "127.0.0.1",
        "port": 8080,
        "ui_port": 8081,
        "ctx_size": 65536,
        "gpu_layers": 99,
        "parallel": 1,
        "batch_size": 1024,
        "ubatch_size": 512,
        # 0 = 按机器自动决定（逻辑核 × 2/3）。千万别默认全开：
        # 实测 24 核全开时预填充只有 48.6 t/s，16 线程有 113 t/s —— 多出来的核
        # 只是在同步栅栏上空等，把首字延迟从 3 秒拖到 10 秒。见 perf_tune.py。
        "threads": 0,
        "threads_batch": 0,
        # 实测出来的最优线程数（实测过一次就不再自动算，除非手动改）
        "threads_measured": 0,
        # 前缀缓存复用的最小块（token）。多轮对话里上一轮内容被裁掉时，
        # 靠它保住还没失效的那段 KV，不用整段重算。
        "cache_reuse": 256,
        "mlock": False,
        "cache_k": "q8_0",
        "cache_v": "q8_0",
        "flash_attn": True,
        "jinja": True,
        "reasoning_effort": "medium",
        "reasoning_budget": -1,
        # 空闲多少分钟自动卸载模型（0 = 永不）。默认 10 分钟：
        # 这个模型光权重就要十几 GB 显存，闲置半小时还占着就是耍流氓。
        "idle_unload_min": 10,
        # 额外模型目录：模型散在别的盘也能扫到（设置里一行一个）
        "model_dirs": [],
        "extra_args": ["--n-cpu-moe", "24"],
        # 自适应：按模型结构 + 实时可用显存算 --n-cpu-moe（关掉才用 extra_args 里的固定值）
        "auto_tune": True,
        "vision_port": 8082,
        "vision_gpu_layers": 99,
        "vision_model": "",
        "mmproj": "",
        "mmproj_on_main": False,
        "vision_endpoint": "",
        "sd_url": "http://127.0.0.1:7860",
        "comfy_url": "http://127.0.0.1:8188",
        "lora_path": "",
        "train_exe": "",
        "train_enabled": False,
        "agent_mode": False,
        "permission_tier": 0,
        "workspace": (agent_tools.DEFAULT_WORKDIR if agent_tools else r"C:\qwen\workspace"),
        "screen_mode": False,
        # 无边框窗口：去掉系统那条原生标题栏，改用应用内自绘的一条（下次启动生效）
        "frameless": True,
        "screen_ocr": True,
        "media_mode": False,
        "video_wait_seconds": 900,
        "_cfg_version": 0,
    }
    _existed = os.path.exists(CONFIG_FILE)
    try:
        if _existed:
            with open(CONFIG_FILE, "r", encoding="utf-8-sig") as f:
                cfg.update(json.load(f))
    except Exception as e:
        logging.error(f"读取配置失败: {e}")

    # ---- 性能档位迁移：只在文件存在且版本落后时跑一次 ----
    _did_migrate = False
    try:
        _v = int(cfg.get("_cfg_version") or 0)
    except Exception:
        _v = 0
    if _existed and _v < _CFG_VERSION:
        try:
            if int(cfg.get("ctx_size") or 0) == 32768:
                cfg["ctx_size"] = 65536
                logging.info("上下文窗口已按本机内存/显存上调：32768 -> 65536")
            if int(cfg.get("gpu_layers") or 0) <= 0:
                cfg["gpu_layers"] = 99
            if int(cfg.get("vision_gpu_layers") or 0) <= 0:
                cfg["vision_gpu_layers"] = 99
            if str(cfg.get("cache_k") or "").lower() in ("", "f16", "f32"):
                cfg["cache_k"] = "q8_0"
            if str(cfg.get("cache_v") or "").lower() in ("", "f16", "f32"):
                cfg["cache_v"] = "q8_0"
            cfg["flash_attn"] = True
            _ea = [str(x) for x in (cfg.get("extra_args") or [])]
            if "--n-cpu-moe" not in _ea:
                _ea += ["--n-cpu-moe", "24"]
                cfg["extra_args"] = _ea
                logging.info("已启用 MoE 专家 CPU 协同：--n-cpu-moe 24")
        except Exception as e:
            logging.error("性能档位迁移失败: %s", e)
        cfg["_cfg_version"] = _CFG_VERSION
        _did_migrate = True
    elif not _existed:
        cfg["_cfg_version"] = _CFG_VERSION

    # 视觉模型自动填充（保持原逻辑不变）
    if not cfg.get("vision_model") or not os.path.exists(str(cfg.get("vision_model"))):
        _mdir = os.path.join(os.path.dirname(str(cfg.get("server_exe") or "")), "models")
        _vm = _mm = ""
        try:
            if os.path.isdir(_mdir):
                import glob as _glob
                cands = [p for p in _glob.glob(os.path.join(_mdir, "*.gguf"))
                         if "-VL" in os.path.basename(p).upper()
                         and "mmproj" not in os.path.basename(p).lower()]
                if cands:
                    _vm = sorted(cands)[0]
                    mm = [p for p in _glob.glob(os.path.join(_mdir, "mmproj*.gguf"))]
                    _mm = sorted(mm)[0] if mm else ""
        except Exception:
            pass
        if _vm and _mm:
            cfg["vision_model"], cfg["mmproj"] = _vm, _mm

    # ---- 主模型自动检查：配置里的文件不在了，就从 models 目录捡一个能用的 ----
    # 场景：换了 gguf 文件名、重下了量化版本、从别人机器拷来的配置 ——
    # 以前这几种情况都会"启动失败，找不到 MODEL"，现在自动落到目录里的第一个可用模型。
    _mf_now = str(cfg.get("model_file") or "")
    if not (os.path.isfile(_mf_now) and _mf_now.lower().endswith(".gguf")):
        _cands = scan_gguf_models(cfg.get("server_exe"), use_cache=False, include_vision=True)
        _non_vl = [m for m in _cands if "-vl" not in m["name"].lower()
                   and "vision" not in m["name"].lower()]
        _pick = (_non_vl or _cands or [None])[0]
        if _pick:
            cfg["model_file"] = _pick["path"]
            logging.warning("主模型文件不存在，已自动改用: %s",
                            os.path.basename(_pick["path"]))
            _did_migrate = True
        else:
            logging.error("主模型文件不存在，且 %s 下也没扫到可用的 .gguf",
                          models_dir_of(cfg.get("server_exe")))

    if _did_migrate:
        try:
            save_json_atomic(CONFIG_FILE, cfg)
        except Exception as e:
            logging.error("写回迁移后的配置失败: %s", e)
    return cfg

CFG = load_config()

# ===== 显存溢出自动降级 =====
# 12G 显存的笔记本跑 20G 的 MoE 模型，本来就靠 --n-cpu-moe 把一部分专家赶到内存里。
# 上下文从 32K 提到 64K 之后 KV cache 会再涨一截，激进的参数组合有概率直接 OOM。
# 与其让用户看到"模型起不来"，不如自己读日志认出来、退一档参数重来。
_FALLBACK_CTX = (49152, 32768, 24576, 16384)
_OOM_HINTS = (
    "out of memory", "failed to allocate", "cudamalloc", "cuda error",
    "erroroutofdevicememory", "unable to allocate", "insufficient memory",
    "alloc failed", "failed to allocate cuda", "ggml_backend_cuda_buffer_type_alloc_buffer",
    "no buffer space", "bad_alloc",
)
_MMPROJ_HINTS = (
    "mismatch between text model", "failed to load multimodal model",
)


def _looks_like_oom(text):
    """日志里出现这些字样，基本可以判定是显存/内存不足，而不是参数写错。"""
    t = (text or "").lower()
    return any(k in t for k in _OOM_HINTS)


def _read_from(path, offset, max_bytes=20000):
    """只读 offset 之后新增的日志，避免上一次运行的 OOM 记录把这次误判成失败。"""
    try:
        with open(path, "rb") as f:
            f.seek(0, 2)
            size = f.tell()
            start = max(int(offset or 0), size - max_bytes, 0)
            if start >= size:
                return ""
            f.seek(start)
            return f.read(size - start).decode("utf-8", "replace")
    except Exception:
        return ""


def _mmproj_matches(model_path, mmproj_path):
    """粗判 mmproj 是否配套主模型：只比文件名里的型号标记。

    够用且便宜：`mmproj-Qwen2.5-VL-3B-Instruct-Q8_0.gguf` 的标记是 `qwen2.5-vl-3b`，
    必须能在主模型文件名里找到。GPT-OSS-20B（n_embd 2880）配这个投影文件
    （n_embd 2048）会直接 `mtmd_init_from_file: mismatch` 然后 0.04 秒退出。
    判断不出来时返回 True —— 宁可让它试一次，崩了还有 _try_mmproj_fallback 兜底。
    """
    if not mmproj_path:
        return True
    mb = os.path.basename(str(model_path or "")).lower()
    pb = os.path.basename(str(mmproj_path)).lower()
    if not mb or not pb:
        return True
    pb = re.sub(r"^mmproj[-_]?", "", pb)
    if pb.endswith(".gguf"):
        pb = pb[:-5]
    # 只按 - 和 _ 拆：版本号里的点（qwen3.6 / qwen2.5）是型号的一部分，拆开就对不上了
    parts = [p for p in re.split(r"[-_]", pb) if p]
    if len(parts) < 2:
        return True          # 名字里没有型号信息，判断不了就放行，交给运行时兜底
    # 型号标记带尺寸（qwen2.5-vl-3b）：只对到 qwen2.5-vl 会把 7B 模型配上 3B 的投影
    for n in (4, 3):
        key = "-".join(parts[:n])
        if key and len(key) >= 4 and key in mb:
            return True
    # 型号没对上，但投影文件明显是视觉投影（vl / vision）：
    # 主模型是纯文本（比如 gpt-oss）时挂上去必崩，直接判不配套
    if "-vl" in pb or pb.startswith("vl") or "vision" in pb:
        return False
    return True


def _bump_cpu_moe(cfg, delta):
    """把 --n-cpu-moe 的值加 delta（没有这个参数就补上）。"""
    ea = [str(x) for x in (cfg.get("extra_args") or [])]
    try:
        i = ea.index("--n-cpu-moe")
        ea[i + 1] = str(int(ea[i + 1]) + delta)
    except Exception:
        ea += ["--n-cpu-moe", str(24 + delta)]
    cfg["extra_args"] = ea


def _cfg_ncmoe(cfg):
    """读配置里 --n-cpu-moe 的当前值，没有就返回 0。"""
    ea = [str(x) for x in (cfg.get("extra_args") or [])]
    try:
        return int(ea[ea.index("--n-cpu-moe") + 1])
    except Exception:
        return 0


def _set_flag_value(args, flag, value):
    """把 args 里 --flag 的值改成 value（支持 `--flag v` 和 `--flag=v`），没有就追加一对。

    自适应算出来的 n-cpu-moe 要覆盖用户配置里的固定值，又不想破坏其它参数顺序。
    """
    out = []
    hit = False
    i = 0
    args = [str(a) for a in (args or [])]
    while i < len(args):
        a = args[i]
        if a == flag:
            out += [flag, str(value)]
            hit = True
            i += 2
            continue
        if a.startswith(flag + "="):
            out.append(f"{flag}={value}")
            hit = True
            i += 1
            continue
        out.append(a)
        i += 1
    if not hit:
        out += [flag, str(value)]
    return out


def _gpu_free_mib():
    """查询显卡剩余显存（MiB）。查不到返回 None。

    只用于一个判断：视觉模型该放 GPU 还是退回 CPU。
    主模型用 64K 上下文时会吃掉几乎全部 12G，此时再把 3B 视觉模型塞进显卡必然 OOM。
    这里用系统自带的 nvidia-smi（不下载任何东西），失败就按配置值走。
    """
    try:
        kwargs = {}
        if os.name == "nt":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.free", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=6, **kwargs)
        vals = []
        for line in (out.stdout or "").splitlines():
            line = line.strip()
            if line.isdigit():
                vals.append(int(line))
        return min(vals) if vals else None
    except Exception:
        return None


class LlamaServerManager:
    def __init__(self):
        self.process = None
        self.is_running = False
        self.started_at = None
        self.restarting = False
        self.err_log = None
        self._crash_count = 0
        self._auto_restart_on = True
        self._start_lock = threading.Lock()   # 防止并发重复拉起同一个模型进程
        self._err_offset = 0                  # 本次启动前的日志长度，用于只看新日志
        self.last_downgrade = ""              # 最近一次自动降级的说明（状态接口会带出去）
        self.last_tune = ""                   # 本次自适应参数的计算结论（状态接口会带出去）
        self.last_plan = None                 # 本次自适应的完整结果（降级时要用）
        # ---- 空闲自动卸载 ----
        self.last_active = 0.0                # 最后一次确认"真的在用"的时间
        self._last_id_task = None             # llama-server /slots 里的任务序号
        self._idle_thread = None
        self._idle_stop = False
        self.unloaded_reason = ""             # idle / manual / quit，状态接口带出去
        self._eta_cache = None                # 加载耗时预估（历史平均）

    def is_port_open(self, port=None):
        port = port or CFG["port"]
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.settimeout(0.5)
            return s.connect_ex((CFG["host"], port)) == 0

    def build_cmd(self):
        # 自适应：先按模型结构 + 当前真实可用显存算一次，再拼命令。
        # 算不出来（没装模块/读不到显存）就退回配置里的固定值，不阻塞启动。
        _plan = self._plan_params()
        _ctx = int(_plan["ctx"]) if _plan else int(CFG["ctx_size"])
        cmd = [
            CFG["server_exe"], "-m", CFG["model_file"],
            "--host", CFG["host"], "--port", str(CFG["port"]),
            "-ngl", str(CFG["gpu_layers"]), "-c", str(_ctx),
            "--parallel", str(CFG["parallel"]),
            "--batch-size", str(CFG["batch_size"]),
            "--ubatch-size", str(CFG["ubatch_size"]),
            "--cache-type-k", CFG["cache_k"],
            "--cache-type-v", CFG["cache_v"],
        ]
        # 线程数：默认按机器算，别让 llama.cpp 自己决定。
        # 它默认把逻辑核全开，而这台机器（8P+16E）上全开恰好是最慢的：
        # 预填充 48.6 t/s vs 16 线程 113 t/s —— 首字延迟直接差一倍多。
        _t, _ = _eff_threads()
        if _t > 0:
            cmd += ["-t", str(_t)]
        _tb = int(CFG.get("threads_batch") or 0) or _t
        if _tb > 0:
            cmd += ["-tb", str(_tb)]
        # 前缀复用：多轮对话里历史被裁掉一段后，靠它保住没失效的那截 KV，
        # 而不是从第一个 token 重新算。
        try:
            _cr = int(CFG.get("cache_reuse") or 0)
            if _cr > 0:
                cmd += ["--cache-reuse", str(_cr)]
        except Exception:
            pass
        if CFG.get("mlock"):
            cmd += ["--mlock"]
        if CFG["flash_attn"]:
            cmd += ["-fa", "on"]
        if CFG["jinja"]:
            cmd += ["--jinja"]
        if CFG["reasoning_effort"]:
            cmd += ["--reasoning-effort", CFG["reasoning_effort"]]
        # 思考 token 硬预算：-1 不限制，0 立即结束思考，N>0 最多想 N 个 token
        if CFG.get("reasoning_budget") is not None:
            cmd += ["--reasoning-budget", str(int(CFG["reasoning_budget"]))]
        if CFG.get("mmproj_on_main") and CFG.get("mmproj") and os.path.exists(CFG["mmproj"]):
            cmd += ["--mmproj", CFG["mmproj"]]
        if CFG.get("lora_path") and os.path.exists(CFG["lora_path"]):
            cmd += ["--lora", CFG["lora_path"]]
        _extra = list(CFG.get("extra_args") or [])
        if _plan:
            # 用算出来的专家 offload 层数覆盖配置里那个固定值
            _extra = _set_flag_value(_extra, "--n-cpu-moe", str(_plan["ncmoe"]))
        cmd += _extra
        return cmd

    def _plan_params(self):
        """按模型结构和此刻真实可用显存，算 n-cpu-moe / ctx。

        - 显存放得下全模型 → ncmoe=0
        - 放不下 → 只把放不下的那部分专家压到 CPU，别一刀切全下 CPU
        - 连全下 CPU 都装不下 → 降 ctx 再算
        返回 None 表示算不出来，调用方沿用配置里的固定参数。
        """
        try:
            if zx_autotune is None or not CFG.get("auto_tune", True):
                return None
            total, free = zx_autotune.gpu_vram()
            if not free:
                return None
            plan = zx_autotune.plan(
                CFG["model_file"], int(CFG["ctx_size"]), total or 0, free,
                CFG.get("cache_k") or "q8_0",
            )
            if not plan or not plan.get("ok"):
                return None
            # OOM 降级过的下限不能被自适应又拉回去，否则会反复撞墙
            _floor = int(CFG.get("_ncmoe_floor") or 0)
            if _floor and int(plan["ncmoe"]) < _floor:
                plan["ncmoe"] = min(_floor, int(plan.get("n_layer") or _floor))
                plan.setdefault("notes", []).append(f"沿用降级下限 {_floor} 层")
            self.last_tune = plan["notes"][-1] if plan.get("notes") else ""
            self.last_plan = plan
            logging.info("[自适应] %s", self.last_tune)
            return plan
        except Exception as _e:
            logging.error("自适应参数计算失败，沿用固定参数: %s", _e)
            return None

    def _close_err_log(self):
        """关闭上一次启动留下的日志句柄，避免看门狗自动重启时句柄泄漏。"""
        if self.err_log:
            try:
                self.err_log.close()
            except Exception:
                pass
            self.err_log = None

    def start_server(self):
        if self.is_port_open():
            logging.info("端口已被占用，复用现有模型服务。")
            # 注意：这里不设置 is_running=True。复用的是外部进程，我们没有它的句柄，
            # 一旦它退出，status() 会永远报告 running=true 而实际端口已关闭。
            self.started_at = time.time()
            return
        if not os.path.exists(CFG["server_exe"]):
            logging.error(f"启动失败: 找不到 llama-server。EXE: {CFG['server_exe']}")
            return
        # 模型文件被删/改名时不再直接摆烂：扫一遍 models 目录，捡一个能用的顶上，
        # 顺手写回配置，下次启动也就不用再找。这就是"只要有模型就能启动"。
        if not os.path.isfile(str(CFG.get("model_file") or "")):
            _cands = scan_gguf_models(CFG.get("server_exe"), use_cache=False, include_vision=True)
            _non_vl = [m for m in _cands if "-vl" not in m["name"].lower()
                       and "vision" not in m["name"].lower()]
            _pick = (_non_vl or _cands or [None])[0]
            if not _pick:
                logging.error("启动失败: 配置的模型不存在，且 %s 下没有可用的 .gguf",
                              models_dir_of(CFG.get("server_exe")))
                return
            with CFG_LOCK:
                CFG["model_file"] = _pick["path"]
                try:
                    save_json_atomic(CONFIG_FILE, dict(CFG))
                except Exception as e:
                    logging.error("写回自动发现的模型失败: %s", e)
            logging.warning("配置的模型不存在，已自动改用: %s", os.path.basename(_pick["path"]))
        logging.info("正在后台启动本地模型...")
        cmd = self.build_cmd()          # 放在 try 内，配置有问题时不会让调用方崩溃
        exe_dir = os.path.dirname(CFG["server_exe"])
        try:
            self._close_err_log()
            _log_path = os.path.join(DATA_DIR, "llama_error.log")
            # 记下启动前的日志长度：失败时只看"这次"新写的部分，
            # 否则上一次运行留下的 OOM 记录会让每次启动都误判成显存不足。
            try:
                self._err_offset = os.path.getsize(_log_path)
            except Exception:
                self._err_offset = 0
            try:
                self.err_log = open(_log_path, "ab", buffering=0)
            except Exception:
                self.err_log = None
            kwargs = dict(cwd=exe_dir, stdout=self.err_log or subprocess.DEVNULL,
                          stderr=self.err_log or subprocess.DEVNULL)
            if sys.platform == "win32":
                kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
            proc = subprocess.Popen(cmd, **kwargs)
            self.process = proc
            self.is_running = True
            self.started_at = time.time()
            logging.info("模型进程已启动，等待端口响应...")
            threading.Thread(target=self._watchdog, daemon=True).start()
            # 0.1 秒一问：llama-server 是"加载完才 listen"，端口一通就能立刻进热身，
            # 不用像以前那样最坏干等满 1 秒才被发现。
            for _ in range(6000):
                # 用户切模型/关服务时会把 self.process 置空。用局部 proc 比较，
                # 避免旧启动线程访问 None 后抛 'NoneType' has no attribute 'poll'。
                if self.process is not proc or not self.is_running:
                    return
                # 只认 /health 200：llama-server 先监听后加载，光看端口会把
                # "马上要崩的假就绪"（加载失败 0.6 秒退出）当成成功
                if self.is_port_open() and self._health_ok():
                    _ready = time.time() - (self.started_at or time.time())
                    logging.info("模型服务已就绪！耗时 %.1f 秒", _ready)
                    self._remember_boot(_ready)
                    self._crash_count = 0   # 成功跑起来就清掉崩溃计数
                    # 端口通了不等于"第一次提问会快"。
                    # 实测：模型刚加载后的第一个请求，CUDA 图还没建好
                    # （日志里 graphs reused = 1），预填充只有 66-140 tok/s，
                    # 一个 3342 token 的 prompt 要 24 秒 —— 用户体感就是"卡死/断掉"。
                    # 这里在后台主动热身，把建图代价提前付掉，用户第一次提问就是快的。
                    threading.Thread(target=self._warmup, daemon=True).start()
                    return
                if proc.poll() is not None:
                    # 端口没开就退了：最常见的原因是上下文/层数太激进把显存撑爆，
                    # 或者换了主模型后 mmproj 还挂着旧的投影文件。
                    # 读这次新增的日志，认得出就自动改参数重来，而不是直接放弃。
                    if self._try_mmproj_fallback():
                        return self.start_server()
                    if self._try_oom_fallback():
                        return self.start_server()
                    logging.error("模型进程意外退出（非显存原因，或已降到最低档）。")
                    self.is_running = False
                    return
                time.sleep(0.1)
            logging.warning("模型加载超时。")
        except Exception as e:
            logging.error(f"启动模型异常: {e}")

    def _health_ok(self):
        """端口开了 ≠ 模型能用：llama-server 是先监听、后加载权重，
        加载期间 /health 返回 503。只有 200 + "ok" 才算真正就绪。"""
        try:
            with urllib.request.urlopen(
                    f"http://127.0.0.1:{CFG['port']}/health", timeout=2) as r:
                return r.status == 200 and b'"ok"' in r.read()
        except Exception:
            return False

    def _try_mmproj_fallback(self):
        """主模型与 mmproj 不匹配（换模型后最常见的崩溃源）时自动摘掉 mmproj。

        典型日志：mtmd_init_from_file: error: mismatch between text model
        (n_embd = 2880) and mmproj (n_embd = 2048) —— GPT-OSS 配了 Qwen2.5-VL
        的投影文件，llama-server 每次启动 0.04 秒就退出，看门狗会陷入崩溃循环。
        只关 mmproj_on_main（不再挂到主服务上）；CFG["mmproj"] 本身保留，
        独立视觉服务（8082）还要用它。
        """
        try:
            tail = _read_from(os.path.join(DATA_DIR, "llama_error.log"),
                              self._err_offset).lower()
            if not any(h in tail for h in _MMPROJ_HINTS):
                return False
            if not (CFG.get("mmproj_on_main") and CFG.get("mmproj")):
                return False
            with CFG_LOCK:
                CFG["mmproj_on_main"] = False
                try:
                    save_json_atomic(CONFIG_FILE, dict(CFG))
                except Exception as e:
                    logging.error("写回 mmproj 配置失败: %s", e)
            self.last_downgrade = ("主模型与 mmproj 投影文件不匹配，"
                                   "已自动关闭「mmproj 挂主模型」，识图请用独立视觉服务")
            logging.warning(self.last_downgrade + "，正在重试…")
            try:
                if self.process and self.process.poll() is None:
                    self.process.kill()
            except Exception:
                pass
            self.is_running = False
            time.sleep(1.0)
            return True
        except Exception as e:
            logging.error("mmproj 自动降级判断失败: %s", e)
            return False

    def _try_oom_fallback(self):
        """检测到显存不足时，退一档参数并返回 True（调用方据此重启一次）。

        降级顺序只动两个真正吃显存的量：上下文窗口、MoE 专家放 CPU 的层数。
        其它参数（ngl / KV 量化 / flash-attn）保持不变 —— 它们已经是本机能给的最优值。
        """
        try:
            tail = _read_from(os.path.join(DATA_DIR, "llama_error.log"), self._err_offset)
            if not _looks_like_oom(tail):
                return False
            cur = int(CFG.get("ctx_size") or 0)
            nxt = next((c for c in _FALLBACK_CTX if c < cur), None)
            if nxt is None:
                logging.error("显存不足，且上下文已降到最低档（%s），不再重试。" % cur)
                return False
            CFG["ctx_size"] = nxt
            # 降到 16K 还不行，就把更多专家挪到内存里（牺牲速度换能跑起来）
            if nxt <= 16384:
                _bump_cpu_moe(CFG, 8)
                # 自适应会按显存重新算 n-cpu-moe，可能又算回小值再次 OOM。
                # 记一个下限，让自适应只往上加、不往回退。
                try:
                    _base = int((getattr(self, "last_plan", None) or {}).get("ncmoe") or _cfg_ncmoe(CFG) or 24)
                    CFG["_ncmoe_floor"] = max(int(CFG.get("_ncmoe_floor") or 0), _base + 8)
                except Exception:
                    pass
            self.last_downgrade = "显存不足：上下文已自动降到 %d（KV 量化 q8_0 保持不变）" % nxt
            logging.warning(self.last_downgrade + "，正在用降级参数重试…")
            try:
                if self.process and self.process.poll() is None:
                    self.process.kill()
            except Exception:
                pass
            self.is_running = False
            time.sleep(1.0)
            return True
        except Exception as e:
            logging.error("自动降级判断失败: %s" % e)
            return False

    def _warmup(self):
        """预热 CUDA 图和 KV 缓存，让用户第一次提问就是快的。

        为什么需要：服务端口一通就返回的话，第一个真实请求要独自承担
        全部的图构建开销。实测那次 3342 token 的 prompt 预填充花了 24 秒
        （graphs reused = 1），而图建好后同样长度只要 7.5 秒。

        做法：分几档喂不同规模的请求，覆盖实际会遇到的批大小。
        失败不影响使用，只是没有加速，所以整体包在 try 里。
        """
        import urllib.request as _u

        def _post(payload, timeout=600):
            url = f"http://127.0.0.1:{CFG['port']}/v1/chat/completions"
            data = json.dumps(payload).encode("utf-8")
            req = _u.Request(url, data=data, headers={"Content-Type": "application/json"})
            with _u.urlopen(req, timeout=timeout) as r:
                r.read()

        def _msg(text):
            return {"messages": [{"role": "user", "content": text}],
                    "max_tokens": 1, "temperature": 0, "cache_prompt": False,
                    "chat_template_kwargs": {"enable_thinking": False}}

        # 预热档位必须跟着机器实际速度走。原先是 [0,400,1600]，
        # 1600 段 ≈ 2 万 token；在本机（CPU 协同跑 MoE）一次要几十分钟，
        # 而且 llama-server 只有 1 个槽位 —— 预热期间用户的每条消息都在排队。
        #
        # 现在分两步，两类开销分开付：
        #   1) 立刻做一次极小的（几十 token，约 1 秒）：把第一次调用的固定开销吃掉；
        #   2) 空闲时再补一次长提示（约 1000 token）。实测这一步是决定性的：
        #      一次 1977 token 的预热之后，84 token 的提示从 3.91s 降到 1.29s，
        #      245 token 从 3.50s 降到 1.49s —— 建图和计算缓冲是一次性的，付一次大的，
        #      后面所有更短的提示词都跟着快。但它要十几秒，所以绝不在用户要用时抢槽位。
        try:
            # 等健康检查通过（端口开着但可能还在加载权重）
            for _ in range(1500):
                try:
                    with _u.urlopen(f"http://127.0.0.1:{CFG['port']}/health", timeout=3) as r:
                        if int(getattr(r, "status", 200)) == 200:
                            body = r.read()
                            if b'"ok"' in body or b"loading" not in body:
                                break
                except Exception:
                    pass
                time.sleep(0.2)
            t0 = time.time()
            try:
                _post(_msg("你好"))
            except Exception as e:
                logging.info(f"热身（最小档）跳过: {e}")
            # 带工具定义再热一次：工具定义是 prompt 的一部分，
            # 会走不同的模板分支，也值得提前建图
            try:
                sys_p = "你是一个助手。"
                tools = [{"type": "function", "function": {
                    "name": "read_file", "description": "读文件",
                    "parameters": {"type": "object",
                                   "properties": {"path": {"type": "string"}},
                                   "required": ["path"]}}}]
                _post({"messages": [{"role": "system", "content": sys_p},
                                    {"role": "user", "content": "读一下 a.txt"}],
                       "max_tokens": 1, "temperature": 0, "cache_prompt": False,
                       "chat_template_kwargs": {"enable_thinking": False},
                       "tools": tools, "tool_choice": "auto"})
            except Exception as e:
                logging.info(f"热身（带工具）跳过: {e}")
            logging.info(f"最小热身完成，用时 {time.time()-t0:.1f} 秒")
        except Exception as e:
            logging.info(f"热身整体跳过: {e}")
        # 长提示热身放到后台，等确认没人用再动手
        try:
            threading.Thread(target=self._idle_warm, daemon=True).start()
        except Exception:
            pass

    def _idle_warm(self):
        """空闲时长提示热身：一次付清建图/缓冲开销，之后所有更短的提示都快。

        只在"这次加载后还没有任何人发过请求"时做，且要连着一小段空闲才动手。
        理由：占着唯一的槽位做十几秒的无关计算，比不热身更让人难受。用户第一句
        已经发出去之后就永久跳过 —— 那时候再热，只会打断正在进行的对话。
        """
        try:
            base = self._slots_marker()
            base_task = base[0] if base else None
        except Exception:
            base_task = None
        deadline = time.time() + 300
        # 先等一会儿：用户大概率正在打字，把这段死时间用来热身最划算
        while time.time() < deadline:
            time.sleep(5)
            if not (self.is_running or self.is_port_open()):
                return
            try:
                mk = self._slots_marker()
            except Exception:
                mk = None
            if mk is None:
                return                      # 读不到 /slots 就别冒险占用槽位
            if mk[1]:
                continue                    # 正在生成，绝不插队
            if base_task is not None and mk[0] != base_task:
                logging.info("热身（长提示）跳过：已经有对话在用这个模型了")
                return
            idle = time.time() - max(self.last_active or 0, self.started_at or 0)
            if idle < 12:
                continue
            if self._long_warm_payload():
                return

    def _long_warm_payload(self):
        """发一次约 1000 token 的空转请求。返回 True 表示已经做过。"""
        import urllib.request as _u
        # 中文大约 0.58 token/字，1800 字 ≈ 1000 token；够覆盖绝大多数真实提问
        filler = ("这是一段用来预先铺开计算缓冲的填充文本，内容本身没有意义，"
                  "只是为了让提示词达到真实对话的长度。") * 110
        payload = {"messages": [{"role": "user", "content": filler[:1800] + "只回复一个字：好"}],
                   "max_tokens": 1, "temperature": 0, "cache_prompt": False,
                   "chat_template_kwargs": {"enable_thinking": False}}
        t0 = time.time()
        try:
            req = _u.Request("http://127.0.0.1:%s/v1/chat/completions" % CFG["port"],
                             data=json.dumps(payload).encode("utf-8"),
                             headers={"Content-Type": "application/json"})
            with _u.urlopen(req, timeout=180) as r:
                r.read()
            logging.info("空闲长提示热身完成，用时 %.1f 秒（此后首字延迟按短提示算）",
                         time.time() - t0)
            return True
        except Exception as e:
            logging.info("空闲长提示热身跳过: %s", e)
            return True

    def _watchdog(self):
        """模型进程崩溃后自动拉起（快速连崩则放弃，避免无限循环）。"""
        proc = self.process
        if proc is None:
            return
        try:
            proc.wait()
        except Exception:
            return
        if proc is not self.process or not self._auto_restart_on or self.restarting:
            return
        elapsed = (time.time() - (self.started_at or time.time()))
        self.is_running = False
        if elapsed < 15:
            self._crash_count += 1
        else:
            self._crash_count = 0
        if self._crash_count >= 3:
            logging.error("模型进程连续快速崩溃，停止自动重启。详见 zx_data/llama_error.log")
            return
        logging.warning(f"检测到模型进程退出，{5}秒后自动重启...")
        time.sleep(5)
        if self.process is proc and not self.is_port_open():
            self.process = None
            self._close_err_log()      # 重启会重新打开日志，先释放旧句柄
            self.start_server()

    def kill_port_owner(self, port=None):
        """按端口结束持有者。外部（keepalive/手动）拉起的实例也必须能停，
        否则改 --reasoning-budget 只会被 start_server 的"端口已占用"分支复用掉，永远不生效。"""
        port = port or CFG["port"]
        killed = []
        try:
            flags = 0x08000000 if os.name == "nt" else 0
            out = subprocess.run(
                ["powershell", "-NoProfile", "-Command",
                 f"(Get-NetTCPConnection -State Listen -LocalPort {port} -ErrorAction SilentlyContinue).OwningProcess"],
                capture_output=True, text=True, timeout=25, creationflags=flags)
            pids = {x.strip() for x in (out.stdout or "").splitlines() if x.strip().isdigit()}
            for one in pids:
                # 只杀 llama-server：8080 万一被别的服务占了，不能连坐
                try:
                    q = subprocess.run(["tasklist", "/FI", "PID eq " + one, "/FO", "CSV", "/NH"],
                                       capture_output=True, text=True, timeout=15,
                                       creationflags=flags)
                    if "llama-server" not in (q.stdout or "").lower():
                        logging.warning("端口 %s 的持有者 pid=%s 不是 llama-server，跳过", port, one)
                        continue
                except Exception:
                    pass
                subprocess.run(["taskkill", "/F", "/PID", one],
                               capture_output=True, timeout=15, creationflags=flags)
                killed.append(one)
                logging.info(f"已按端口停止模型服务 pid={one} (port={port})")
        except Exception as e:
            logging.error(f"按端口停止失败: {e}")
        return killed

    def stop_server(self):
        if self.process:
            proc = self.process
            self.process = None  # 先解除引用，避免看门狗误判为崩溃而自动重启
            try:
                proc.terminate()
                proc.wait(timeout=10)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        if self.err_log:
            try:
                self.err_log.close()
            except Exception:
                pass
            self.err_log = None
        self.is_running = False
        logging.info("模型服务已关闭。")

    # ---------- 空闲自动卸载：不用就退，把显存还给系统 ----------
    def touch(self, why=""):
        """记一次真实活动。前端发消息、或 /slots 的 id_task 前进时调用。"""
        self.last_active = time.time()

    def _slots_marker(self):
        """读 llama-server 的 /slots，返回 (id_task, busy)。

        前端是直连 8080 的，app 看不到那些请求，只能靠这个判断是不是真的在用
        （读不到就返回 None，宁可多占一会儿也不误卸）。
        """
        try:
            host = CFG.get("host", "127.0.0.1")
            port = int(CFG.get("port", 8080))
            with urllib.request.urlopen("http://%s:%s/slots" % (host, port), timeout=3) as r:
                data = json.loads(r.read().decode("utf-8"))
            if isinstance(data, dict):
                data = data.get("slots") or []
            if not isinstance(data, list) or not data:
                return (None, False)
            first = data[0] if isinstance(data[0], dict) else {}
            return (first.get("id_task"), bool(first.get("is_processing")))
        except Exception:
            return None

    def start_idle_watch(self):
        if self._idle_thread and self._idle_thread.is_alive():
            return
        self._idle_stop = False
        self._idle_thread = threading.Thread(target=self._idle_loop, daemon=True)
        self._idle_thread.start()
        _n = int(CFG.get("idle_unload_min") or 0)
        logging.info("空闲卸载看门狗已启动（阈值 %s 分钟）", _n if _n > 0 else "永不")

    def _idle_loop(self):
        while not self._idle_stop:
            time.sleep(20)
            try:
                n = int(CFG.get("idle_unload_min") or 0)
                if n <= 0:
                    continue
                if not (self.is_running or self.is_port_open()):
                    continue
                marker = self._slots_marker()
                if marker is None:
                    continue
                id_task, busy = marker
                if busy or id_task != self._last_id_task:
                    self._last_id_task = id_task
                    self.touch()
                base = max(self.last_active or 0, self.started_at or 0)
                if base and (time.time() - base) > n * 60:
                    logging.info("模型空闲超过 %s 分钟，自动卸载释放显存", n)
                    self.unload_model("idle")
            except Exception as e:
                logging.error("空闲看门狗异常: %s", e)

    def unload_model(self, reason="idle"):
        """停掉模型。外部拉起的也按端口停 —— 用户要的就是"别占我后台"。"""
        self.stop_server()
        if self.is_port_open():
            self.kill_port_owner()
        self.unloaded_reason = reason
        self.last_active = 0.0
        self._last_id_task = None
        logging.info("模型已卸载（%s）", reason)

    def restart_server(self):
        if self.restarting:
            return False
        self.restarting = True
        def _do():
            try:
                self.stop_server()
                time.sleep(2)
                self.start_server()
            except Exception as e:
                # 必须捕获：否则 restarting 永远为 True，之后所有 /api/restart 都会返回 ok:false
                logging.error(f"重启模型服务失败: {e}")
            finally:
                self.restarting = False
        threading.Thread(target=_do, daemon=True).start()
        return True

    def _boot_stats_path(self):
        return os.path.join(DATA_DIR, "boot_stats.json")

    def load_eta(self):
        """预估"加载完还要多久"：用这机器实测的历史平均值，而不是写死 11 秒。

        换小模型 / 换盘之后实际耗时差别很大（3B 两秒就起来，21G 的 MoE 要十秒），
        写死的数字只会让进度提示越来越不准。
        """
        if getattr(self, "_eta_cache", None) is not None:
            return self._eta_cache
        v = 11.0
        try:
            with open(self._boot_stats_path(), "r", encoding="utf-8") as f:
                got = float(json.load(f).get("avg_ready") or 0)
            if 1.0 <= got <= 600:
                v = got
        except Exception:
            pass
        self._eta_cache = v
        return v

    def _remember_boot(self, seconds):
        """记下这次的真实加载耗时，下次的进度提示就更贴近实际。"""
        try:
            if not (1.0 <= seconds <= 600):
                return
            avg = self.load_eta()
            new = seconds if avg <= 0 else (avg * 0.6 + seconds * 0.4)
            save_json_atomic(self._boot_stats_path(),
                             {"avg_ready": round(new, 2), "last_ready": round(seconds, 2)})
            self._eta_cache = new
        except Exception as e:
            logging.info("记录加载耗时失败: %s", e)

    def status(self):
        return {
            "running": self.is_running or self.is_port_open(),
            "port_open": self.is_port_open(),
            "started_at": self.started_at,
            "restarting": self.restarting,
            "ctx_size": CFG.get("ctx_size"),
            "model": os.path.basename(CFG["model_file"]),
            "model_exists": os.path.isfile(str(CFG.get("model_file") or "")),
            "port": CFG["port"],
            # 本次启动是否因显存不足自动降过档（前端据此提示用户）
            "downgrade": self.last_downgrade,
            # 本次启动按显存算出来的参数结论（为什么是这个 n-cpu-moe）
            "tune": self.last_tune,
            "tune_ncmoe": int((self.last_plan or {}).get("ncmoe") or 0),
            # 空闲卸载：前端据此显示"还有多久自动释放"
            "idle_unload_min": int(CFG.get("idle_unload_min") or 0),
            "idle_seconds": int(time.time() - max(self.last_active or 0, self.started_at or 0))
                            if (self.is_running or self.is_port_open()) else 0,
            "unloaded_reason": self.unloaded_reason,
            # 连续快速崩溃放弃重启后置位：前端据此显示"启动失败"而不是永远"加载中"
            "crashed": self._crash_count >= 3
                       and not (self.is_running or self.is_port_open()),
            # 加载进度：前端据此显示"约还需几秒"，不再写死 11 秒
            "loading": bool(self.started_at and not self.is_port_open()),
            "load_elapsed": round(time.time() - (self.started_at or time.time()), 1)
                            if (self.started_at and not self.is_port_open()) else 0,
            "load_eta": round(self.load_eta(), 1),
        }

server_manager = LlamaServerManager()

class VisionServerManager(LlamaServerManager):
    """独立的视觉模型服务（Qwen2.5-VL / Qwen3-VL 的 GGUF + mmproj），跑在另一个端口。"""

    def is_port_open(self, port=None):
        port = CFG.get("vision_port", 8082)
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.settimeout(0.5)
            return s.connect_ex((CFG["host"], port)) == 0

    def configured(self):
        return bool(CFG.get("vision_model") and CFG.get("mmproj")
                    and os.path.exists(CFG["vision_model"])
                    and os.path.exists(CFG["mmproj"])
                    and os.path.exists(CFG["server_exe"]))

    def build_cmd(self):
        # 视觉模型上显卡：3B 的 VL + mmproj 只占 2~3G 显存。
        # 但主模型开到 64K 后几乎吃满 12G（实测剩不到 500M），这时再上卡必然 OOM，
        # 所以先看一眼剩余显存，不够就自动退回 CPU —— 识图慢一点，但不会起不来。
        ngl = int(CFG.get("vision_gpu_layers", 99) or 0)
        _free = _gpu_free_mib()
        if ngl > 0 and _free is not None and _free < 3600:
            logging.info("显存仅剩 %s MiB，视觉模型本次改用 CPU（避免与主模型抢显存）", _free)
            ngl = 0
        return [
            CFG["server_exe"], "-m", CFG["vision_model"],
            "--mmproj", CFG["mmproj"],
            "--host", CFG["host"], "--port", str(CFG.get("vision_port", 8082)),
            "-ngl", str(ngl), "-c", "8192",
            "--batch-size", "512", "--ubatch-size", "256",
            "--cache-type-k", "q8_0", "--cache-type-v", "q8_0",
            "--jinja",
        ]

    def ensure_running(self, timeout=180):
        """按需拉起视觉服务；已在运行则立即返回。阻塞等待就绪，最多 timeout 秒。"""
        if not self.configured():
            return False
        if self.is_port_open():
            self.is_running = True
            return True
        # 只允许一个启动线程：VL 模型加载要几十秒，期间端口一直是关闭的，
        # 重复调用（例如用户连按两次回车）会拉起第二个 llama-server，
        # 而我们只跟踪 self.process 里的那一个，另一个会变成孤儿进程白占显存。
        with self._start_lock:
            already = self.process is not None and self.process.poll() is None
            if not already:
                threading.Thread(target=self.start_server, daemon=True).start()
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self.is_port_open():
                return True
            time.sleep(0.15)
        return False

    def start_server(self):
        if not self.configured():
            logging.info("未配置视觉模型/mmproj，跳过视觉服务。")
            return
        if self.is_port_open():
            self.is_running = True
            return
        # 同样加锁：/api/vision/start 与 /api/vision/ensure 可能同时到达
        with self._start_lock:
            if self.process is not None and self.process.poll() is None:
                logging.info("视觉模型已在启动中，跳过重复启动。")
                return
            cmd = self.build_cmd()
        exe_dir = os.path.dirname(CFG["server_exe"])
        kwargs = dict(cwd=exe_dir, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if sys.platform == "win32":
            kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
        try:
            self.process = subprocess.Popen(cmd, **kwargs)
            self.is_running = True
            self.started_at = time.time()
            logging.info("视觉模型服务启动中...")
            for _ in range(600):
                if self.is_port_open():
                    logging.info("视觉模型服务已就绪！")
                    return
                if self.process.poll() is not None:
                    logging.error("视觉模型进程意外退出。")
                    self.is_running = False
                    return
                time.sleep(0.15)
        except Exception as e:
            logging.error(f"启动视觉模型异常: {e}")

    def status(self):
        return {
            "running": self.is_port_open(),
            "configured": self.configured(),
            "port": CFG.get("vision_port", 8082),
            "model": os.path.basename(CFG.get("vision_model", "")),
            "mmproj": os.path.basename(CFG.get("mmproj", "")),
            "endpoint": CFG.get("vision_endpoint", ""),
        }

vision_manager = VisionServerManager()

def vision_ask(image_path, prompt="把这张图片里的文字尽量完整地念出来，不要编造。",
               max_tokens=1200, timeout=600):
    """用本地视觉模型读一张图（截图读字、识别图中内容）。

    走独立视觉服务，不占用主对话模型显存。没配置视觉模型直接返回提示，
    不静默失败 —— 否则模型会以为"看了但没内容"。
    """
    if not vision_manager.configured():
        return {"ok": False, "error": "还没配置图片识别模型：设置 → 多模态 里"
                                      "选择视觉模型（Qwen2.5-VL / Qwen3-VL 的 GGUF + mmproj）"}
    if not vision_manager.is_port_open():
        if not vision_manager.ensure_running(timeout=180):
            return {"ok": False, "error": "图片识别服务没能启动，可查看 zx_data/llama_error.log"}
    try:
        with open(image_path, "rb") as f:
            raw = f.read()
    except Exception as e:
        return {"ok": False, "error": "读取截图失败：%s" % e}
    import base64 as _b64
    ext = os.path.splitext(image_path)[1].lower().lstrip(".") or "png"
    mime = "image/jpeg" if ext in ("jpg", "jpeg") else ("image/png" if ext == "png" else "image/webp")
    url = "http://%s:%s/v1/chat/completions" % (CFG.get("host", "127.0.0.1"),
                                                CFG.get("vision_port", 8082))
    body = {
        "messages": [{"role": "user", "content": [
            {"type": "text", "text": prompt},
            {"type": "image_url", "image_url": {"url": "data:%s;base64,%s" % (mime, _b64.b64encode(raw).decode())}},
        ]}],
        "max_tokens": max_tokens, "temperature": 0.2,
    }
    req = urllib.request.Request(
        url, data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"}, method="POST")
    last_err = ""
    # 端口开了不等于模型可用：llama-server 起来后还要把 GGUF 载入显存/内存，
    # 这期间请求会拿到 503 Service Unavailable。所以遇到"没就绪"再等一轮重试。
    for attempt in range(2):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                data = json.loads(r.read().decode("utf-8", errors="replace"))
            text = ((data.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
            text = (text or "").strip()
            if not text:
                return {"ok": False, "error": "图片识别没有返回内容"}
            return {"ok": True, "text": text}
        except urllib.error.HTTPError as e:
            last_err = "HTTP %s" % e.code
            if e.code in (503, 429, 500) and attempt == 0:
                logging.info("视觉服务尚未就绪(%s)，等待后重试" % e.code)
                time.sleep(12)
                continue
            try:
                last_err += " " + e.read().decode("utf-8", "ignore")[:120]
            except Exception:
                pass
        except Exception as e:
            last_err = str(e)[:160]
            if attempt == 0:
                time.sleep(6)
                continue
            break
    logging.error("视觉识别失败: %s" % last_err)
    return {"ok": False, "error": "图片识别失败：%s（视觉模型可能还在加载，稍后再试一次）"
                                  % last_err[:120]}

def _screen_vision(path, prompt):
    """给 screen_tools 用的回调：只返回文本，失败返回 None（不影响截图本身成功）。"""
    r = vision_ask(path, prompt)
    return r.get("text") if r.get("ok") else None

def vision_text_only(prompt, max_tokens=900, timeout=180):
    """纯文字追问（把逐帧描述串成整体回答用）。

    走主对话服务而不是视觉服务：汇总不需要看图，主模型中文更顺、
    也不会为了一个总结再占着视觉模型的显存。主服务没起来时退回视觉服务。
    """
    for url in ("http://%s:%s/v1/chat/completions" % (CFG.get("host", "127.0.0.1"), CFG.get("port", 8080)),
                "http://%s:%s/v1/chat/completions" % (CFG.get("host", "127.0.0.1"), CFG.get("vision_port", 8082))):
        body = {"messages": [{"role": "user", "content": prompt}],
                "max_tokens": max_tokens, "temperature": 0.3}
        req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"),
                                     headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                data = json.loads(r.read().decode("utf-8", errors="replace"))
            text = ((data.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
            if str(text).strip():
                return {"ok": True, "text": str(text).strip()}
        except Exception as e:
            logging.info("文字汇总请求失败(%s): %s" % (url, e))
            continue
    return {"ok": False, "error": "文字汇总没成功（模型服务未响应）"}

def comfy_check():
    """ComfyUI 是否在线。返回 (bool, 错误说明)。"""
    base = CFG.get("comfy_url", "http://127.0.0.1:8188").rstrip("/")
    try:
        req = urllib.request.Request(base + "/system_stats", method="GET")
        with urllib.request.urlopen(req, timeout=6) as r:
            json.loads(r.read().decode("utf-8", errors="replace"))
        return True, ""
    except Exception as e:
        return False, str(e)[:140]

def _sd_txt2img_for_tools(p):
    """给 media_tools 用的文生图：优先本机的 SD/Forge（带 --api），没有就退回内置 CPU 画图服务。"""
    if media_service.sd_info().get("available"):
        return media_service.sd_txt2img(p)
    if image_service is not None and image_service.configured():
        r = image_service.txt2img(
            prompt=p.get("prompt", ""), negative=p.get("negative") or image_service.DEFAULT_NEGATIVE,
            steps=p.get("steps") or 20, width=p.get("width") or 768, height=p.get("height") or 768,
            cfg=p.get("cfg") or 6.0, sampler=p.get("sampler") or "DPM++ 2M",
            seed=p.get("seed", -1), model=p.get("model") or image_service.DEFAULT_MODEL)
        if r.get("ok"):
            # image_service 返回的是 base64 字符串列表，要自己落盘成 /media/ 地址；
            # 直接当路径返回会让界面拿到一坨 base64 当文件名。
            out = []
            for one in (r.get("images") or []):
                try:
                    out.append(media_service.save_data_url(one)
                               if isinstance(one, str) and not one.startswith("/media/")
                               else str(one))
                except Exception as e:
                    logging.error("内置画图落盘失败: %s" % e)
            return {"ok": bool(out), "images": out, "seconds": r.get("seconds"),
                    "error": None if out else (r.get("error") or "画图服务没有产出图片")}
        return r
    return {"ok": False, "error": "画图服务没启动：要么开 Stable Diffusion WebUI/Forge"
                                  "（默认 127.0.0.1:7860，需带 --api），要么在设置里启用本机 CPU 画图"}

def to_media_url(path):
    """把落在 MEDIA_DIR 里的文件转成界面可直接引用的 /media/ 地址。"""
    try:
        if os.path.normcase(os.path.dirname(os.path.abspath(path))) == \
           os.path.normcase(MEDIA_DIR):
            return "/media/" + os.path.basename(path)
    except Exception:
        pass
    return path

def _preview_allowed(fp):
    """只允许预览工作区、媒体、训练、数据目录下的文件。
    这个接口原来没有任何路径限制，配合 sanitizeHTML 的 XSS 就是任意文件读取。
    """
    try:
        real = os.path.normcase(os.path.realpath(fp))
    except Exception:
        return False
    ws = CFG.get("workspace") or (agent_tools.DEFAULT_WORKDIR if agent_tools else "")
    for b in (ws, MEDIA_DIR, TRAIN_DIR, DATA_DIR):
        if not b:
            continue
        try:
            base = os.path.normcase(os.path.realpath(b))
        except Exception:
            continue
        if real == base or real.startswith(base + os.sep):
            return True
    return False

# ===== 账号与登录（用户名 + 密码，本地） =====
# 密码只存 PBKDF2 派生值 + 随机盐，绝不落明文。
# 登录一次后发一个 30 天有效的 token，前端存在 localStorage，下次直接进。
AUTH_FILE = os.path.join(DATA_DIR, "users.json")
_AUTH_LOCK = threading.Lock()
_AUTH_TOKENS = {}    # token -> {"uid": str, "exp": ts}
_PBKDF2_ROUNDS = 120000


def _auth_load(path, default):
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else default
    except Exception:
        return default


def _auth_save(path, obj):
    try:
        save_json_atomic(path, obj)
    except Exception as e:
        logging.error("写账号数据失败: %s", e)


def _auth_users():
    d = _auth_load(AUTH_FILE, {})
    d.setdefault("users", {})
    return d


def _auth_public(user):
    """给前端的用户信息：不带盐、不带哈希。"""
    if not isinstance(user, dict):
        return {}
    return {
        "uid": user.get("uid"),
        "name": user.get("name") or "",
        "created": user.get("created"),
        "last_login": user.get("last_login"),
    }


def _hash_pwd(password, salt=None):
    import hashlib
    if salt is None:
        salt = os.urandom(16).hex()
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"),
                             bytes.fromhex(salt), _PBKDF2_ROUNDS)
    return salt, dk.hex()


def _verify_pwd(password, salt, expect):
    try:
        _, got = _hash_pwd(password, salt)
        return hmac.compare_digest(got, str(expect))
    except Exception:
        return False


def _auth_issue_token(user, days=30):
    tok = uuid.uuid4().hex + uuid.uuid4().hex[:16]
    exp = time.time() + max(1, int(days)) * 86400
    with _AUTH_LOCK:
        _AUTH_TOKENS[tok] = {"uid": user.get("uid"), "exp": exp}
    return tok, exp


def _auth_by_token(tok):
    if not tok:
        return None
    with _AUTH_LOCK:
        rec = _AUTH_TOKENS.get(tok)
        if not rec:
            return None
        if rec["exp"] < time.time():
            _AUTH_TOKENS.pop(tok, None)
            return None
    d = _auth_users()
    return d["users"].get(rec["uid"])


def _auth_find(name):
    d = _auth_users()
    key = str(name or "").strip().lower()
    for uid, u in d["users"].items():
        if str(u.get("name") or "").strip().lower() == key:
            return u
    return None


# ---- 本机免登录：确认"是这台电脑的主人"就直接进，不再输密码 ----
# 认两样东西：机器指纹（换电脑就变）+ 当前 Windows 用户名（换账号就变）。
# 任何一样对不上都退回密码登录，所以把文件拷到别人电脑上并不会自动放行。
def _os_user():
    try:
        import getpass
        return (getpass.getuser() or "").strip().lower()
    except Exception:
        pass
    for k in ("USERNAME", "USER", "LOGNAME"):
        v = (os.environ.get(k) or "").strip()
        if v:
            return v.lower()
    return ""


def _trust_load():
    d = _auth_load(AUTH_FILE, {})
    t = d.get("trust")
    return t if isinstance(t, dict) else {}


def _trust_setup(user, enabled=True):
    """把某个账号登记成这台电脑的主人。"""
    db = _auth_users()
    db["trust"] = {
        "enabled": bool(enabled),
        "uid": user.get("uid"),
        "name": user.get("name") or "",
        "machine": _machine_id(),
        "os_user": _os_user(),
        "since": time.time(),
    }
    _auth_save(AUTH_FILE, db)


def _trust_check():
    """返回 (user, reason)。user 为 None 表示不能免登录。"""
    t = _trust_load()
    if not t.get("uid"):
        return None, "unset"
    if not t.get("enabled"):
        return None, "off"
    if t.get("machine") and t["machine"] != _machine_id():
        return None, "machine"       # 换电脑了
    if t.get("os_user") and t["os_user"] != _os_user():
        return None, "user"          # 换 Windows 账号了
    db = _auth_users()
    u = (db.get("users") or {}).get(t["uid"])
    if not u:
        return None, "nouser"
    return u, "ok"


def _trust_autofill(user):
    """第一次在本机登录的人 = 主人，之后启动免登录。
       用户自己关掉过就别再偷偷打开，只填从来没设置过的情况。"""
    try:
        if not _trust_load().get("uid"):
            _trust_setup(user, True)
            logging.info("[登录] 已把 %s 登记为本机主人，下次启动免登录",
                         user.get("name"))
    except Exception as e:
        logging.warning("登记本机主人失败: %s", e)


# ---- 人脸登录：只存 128 维特征向量，不存照片 ----
FACE_DIR = os.path.join(DATA_DIR, "faces")
# 摄像头会话（同一时间只允许一个人刷脸）
_FACE_SESS = {"mode": "", "state": "idle", "msg": "", "shots": [],
              "tries": 0, "result": None, "uid": "", "started": 0.0, "live": {}}
# 活体挑战：要求真的把脸转一下。举一张静态照片时 yaw 不会变，过不去；
# 少量随机抖动的手机翻拍可能蒙混过关，所以它降低的是"打印照片"这类最低成本的冒用。
LIVE_TURN = 0.05      # 鼻尖偏移相对正面基准的变化量（已按双眼间距归一）
LIVE_CONFIRM = 2      # 需要连续几帧都超过这个量才算通过
_FACE_SESS_LOCK = threading.Lock()


# ---- 机器绑定：人脸只在这台机器上可用，拷到别的电脑自动失效 ----
MACHINE_FILE = os.path.join(DATA_DIR, "machine.id")


def _machine_id():
    """用 MAC + 主机名 + 主板 UUID 拼一个稳定指纹。换机器就变，重装系统也不变。"""
    import platform
    parts = []
    try:
        parts.append(str(uuid.getnode()))
    except Exception:
        pass
    try:
        parts.append(platform.node() or "")
    except Exception:
        pass
    try:
        flags = 0x08000000 if os.name == "nt" else 0
        out = subprocess.run(["wmic", "csproduct", "get", "uuid"],
                             capture_output=True, text=True, timeout=8,
                             creationflags=flags)
        for line in (out.stdout or "").splitlines():
            line = line.strip()
            if len(line) >= 20 and "-" in line and "UUID" not in line.upper():
                parts.append(line)
                break
    except Exception:
        pass
    raw = "|".join(parts) or "unknown-machine"
    import hashlib
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def _face_allowed():
    """人脸功能是否允许在这台机器上用。首次运行会把当前机器号写进去。"""
    if face_auth is None or not face_auth.available():
        return False
    try:
        cur = _machine_id()
        if not os.path.exists(MACHINE_FILE):
            try:
                with open(MACHINE_FILE, "w", encoding="utf-8") as f:
                    f.write(cur)
            except Exception:
                pass
            return True
        with open(MACHINE_FILE, "r", encoding="utf-8") as f:
            saved = (f.read() or "").strip()
        return (not saved) or saved == cur
    except Exception:
        return True


# ---- 图案解锁（宿舍场景：锁住界面，画对图案才继续） ----
PATTERN_FILE = os.path.join(DATA_DIR, "pattern.json")
_LOCK = {"locked": False}
_LOCK_LOCK = threading.Lock()


def _pattern_load():
    return _auth_load(PATTERN_FILE, {})


def _pattern_save(obj):
    try:
        save_json_atomic(PATTERN_FILE, obj)
    except Exception as e:
        logging.error("写图案锁失败: %s", e)


def _lock_clear():
    """刚拿密码/人脸重新验过身份 → 放行图案锁。

    不然「忘了图案？用账号密码重新登录」是个死循环：锁是启动就上的，
    退出登录再登回来，锁还在原地等着你。
    """
    with _LOCK_LOCK:
        _LOCK["locked"] = False
        _LOCK["init"] = True


def _pattern_norm(p):
    """只接受 "0-1-2-5" 这种序列，去重相邻重复。"""
    raw = [x for x in str(p or "").replace(",", "-").split("-") if x.strip().isdigit()]
    seq = []
    for x in raw:
        i = int(x)
        if 0 <= i <= 8 and (not seq or seq[-1] != i) and i not in seq:
            seq.append(i)
    return seq



def _face_path(uid):
    return os.path.join(FACE_DIR, str(uid) + ".json")


def _face_has(uid):
    return os.path.isfile(_face_path(uid))


def _face_save(uid, feature):
    os.makedirs(FACE_DIR, exist_ok=True)
    if face_vault is not None:
        try:
            face_vault.save_file(_face_path(uid), uid, feature)
            return
        except Exception as e:
            logging.error("人脸模板加密保存失败，退回明文: %s", e)
    save_json_atomic(_face_path(uid), {
        "uid": uid,
        "feature": [float(x) for x in list(feature)],
        "updated": time.time(),
    })


def _face_all():
    """返回 [(uid, feature_list)]。文件坏了直接跳过，不让一个人拖垮整个登录。"""
    out = []
    try:
        if os.path.isdir(FACE_DIR):
            for fn in os.listdir(FACE_DIR):
                if not fn.endswith(".json"):
                    continue
                path = os.path.join(FACE_DIR, fn)
                d = None
                if face_vault is not None:
                    d = face_vault.load_file(path)
                    if d and not d.get("encrypted"):
                        # 老版本留下的明文模板：读到就顺手升级
                        try:
                            face_vault.save_file(path, d["uid"], d["feature"])
                            logging.info("[人脸] 明文模板已升级为 DPAPI 加密: %s", fn)
                        except Exception as e:
                            logging.warning("[人脸] 模板升级失败 %s: %s", fn, e)
                if not d:
                    d = _auth_load(path, {})
                f = d.get("feature")
                if d.get("uid") and isinstance(f, list) and len(f) >= 32:
                    out.append((d.get("uid"), f))
    except Exception as e:
        logging.error("读人脸特征失败: %s", e)
    return out


def _face_live_step(state, info):
    """推进一次活体挑战。返回 (是否通过, 给用户看的提示, 新的状态字典)。"""
    st = dict(state or {})
    yaw = info.get("yaw") if isinstance(info, dict) else None
    if yaw is None:
        st["hit"] = 0
        return (bool(st.get("passed")), st.get("msg") or "没检测到人脸", st)
    yaw = float(yaw)
    if st.get("base") is None:
        # 先攒几帧取中位当"正面"基准，避免拿第一帧的偶然偏移当基准
        s = list(st.get("samples") or []) + [yaw]
        st["samples"] = s[-5:]
        if len(st["samples"]) < 3:
            st["msg"] = "请正对镜头…"
            return False, st["msg"], st
        st["base"] = float(sorted(st["samples"])[len(st["samples"]) // 2])
        st["msg"] = "请正对镜头，然后把脸慢慢向一侧转一点（活体校验）"
        return False, st["msg"], st
    d = abs(yaw - st["base"])
    st["hit"] = int(st.get("hit") or 0) + 1 if d >= LIVE_TURN else 0
    if int(st["hit"]) >= LIVE_CONFIRM:
        st["passed"] = True
        st["msg"] = "活体校验通过"
        return True, st["msg"], st
    st["msg"] = "把脸向一侧转一点（%d%%）" % int(min(0.99, d / LIVE_TURN) * 100)
    return False, st["msg"], st


def _media_ctx():
    """注入给 media_tools 的依赖，避免该模块反向 import 主程序。"""
    return {
        "media_dir": MEDIA_DIR,
        "workdir": agent_tools.ensure_workdir(CFG.get("workspace") or agent_tools.DEFAULT_WORKDIR)
        if agent_tools else (CFG.get("workspace") or ""),
        "vision_configured": vision_manager.configured,
        "vision_running": vision_manager.is_port_open,
        "vision_ask": vision_ask,
        "vision_text_only": vision_text_only,
        "sd_cfg": lambda: (CFG.get("sd") or {}),
        "sd_txt2img": _sd_txt2img_for_tools,
        "sd_img2img": media_service.sd_img2img,
        "comfy_check": comfy_check,
        "comfy_queue": media_service.comfy_queue,
        "comfy_poll": media_service.comfy_poll,
        "video_wait": lambda: max(30, int(CFG.get("video_wait_seconds") or 900)),
    }

# ---------------------------------------------------------------------------
# ComfyUI 内置工作流（API 格式，来源：ComfyUI 官方 Wan2.1 原生示例）
# 占位符：{{PROMPT}} {{NEGATIVE}} {{SEED}} {{WIDTH}} {{HEIGHT}} {{FRAMES}} {{FPS}} {{IMAGE_NAME}}
# ---------------------------------------------------------------------------
DEFAULT_NEGATIVE = "色调艳丽，过曝，静态，细节模糊不清，字幕，风格，作品，画作，画面，静止，整体发灰，最差质量，低质量，JPEG压缩残留，丑陋的，残缺的，多余的手指，画得不好的手部，画得不好的脸部，畸形的，毁容的，形态畸形的肢体，手指融合，静止不动的画面，杂乱的背景，三条腿，背景人很多，倒着走"

DEFAULT_T2V_WORKFLOW = {
    "37": {"class_type": "UNETLoader", "inputs": {"unet_name": "wan2.1_t2v_1.3B_fp16.safetensors", "weight_dtype": "default"}},
    "38": {"class_type": "CLIPLoader", "inputs": {"clip_name": "umt5_xxl_fp8_e4m3fn_scaled.safetensors", "type": "wan", "device": "default"}},
    "39": {"class_type": "VAELoader", "inputs": {"vae_name": "wan_2.1_vae.safetensors"}},
    "6": {"class_type": "CLIPTextEncode", "inputs": {"text": "{{PROMPT}}", "clip": ["38", 0]}},
    "7": {"class_type": "CLIPTextEncode", "inputs": {"text": "{{NEGATIVE}}", "clip": ["38", 0]}},
    "40": {"class_type": "EmptyHunyuanLatentVideo", "inputs": {"width": "{{WIDTH}}", "height": "{{HEIGHT}}", "length": "{{FRAMES}}", "batch_size": 1}},
    "48": {"class_type": "ModelSamplingSD3", "inputs": {"shift": 8, "model": ["37", 0]}},
    "3": {"class_type": "KSampler", "inputs": {"seed": "{{SEED}}", "steps": 30, "cfg": 6, "sampler_name": "uni_pc", "scheduler": "simple", "denoise": 1, "model": ["48", 0], "positive": ["6", 0], "negative": ["7", 0], "latent_image": ["40", 0]}},
    "8": {"class_type": "VAEDecode", "inputs": {"samples": ["3", 0], "vae": ["39", 0]}},
    "28": {"class_type": "SaveAnimatedWEBP", "inputs": {"images": ["8", 0], "filename_prefix": "qwen_t2v", "fps": "{{FPS}}", "lossless": False, "quality": 90, "method": "default", "audio": ""}}
}

DEFAULT_I2V_WORKFLOW = {
    "37": {"class_type": "UNETLoader", "inputs": {"unet_name": "wan2.1_i2v_480p_14B_fp16.safetensors", "weight_dtype": "default"}},
    "38": {"class_type": "CLIPLoader", "inputs": {"clip_name": "umt5_xxl_fp8_e4m3fn_scaled.safetensors", "type": "wan", "device": "default"}},
    "39": {"class_type": "VAELoader", "inputs": {"vae_name": "wan_2.1_vae.safetensors"}},
    "49": {"class_type": "CLIPVisionLoader", "inputs": {"clip_name": "clip_vision_h.safetensors"}},
    "52": {"class_type": "LoadImage", "inputs": {"image": "{{IMAGE_NAME}}"}},
    "51": {"class_type": "CLIPVisionEncode", "inputs": {"clip_vision": ["49", 0], "image": ["52", 0]}},
    "6": {"class_type": "CLIPTextEncode", "inputs": {"text": "{{PROMPT}}", "clip": ["38", 0]}},
    "7": {"class_type": "CLIPTextEncode", "inputs": {"text": "{{NEGATIVE}}", "clip": ["38", 0]}},
    "50": {"class_type": "WanImageToVideo", "inputs": {"positive": ["6", 0], "negative": ["7", 0], "vae": ["39", 0], "width": "{{WIDTH}}", "height": "{{HEIGHT}}", "length": "{{FRAMES}}", "batch_size": 1, "clip_vision_output": ["51", 0], "start_image": ["52", 0]}},
    "54": {"class_type": "ModelSamplingSD3", "inputs": {"shift": 8, "model": ["37", 0]}},
    "3": {"class_type": "KSampler", "inputs": {"seed": "{{SEED}}", "steps": 20, "cfg": 6, "sampler_name": "uni_pc", "scheduler": "simple", "denoise": 1, "model": ["54", 0], "positive": ["50", 0], "negative": ["50", 1], "latent_image": ["50", 2]}},
    "8": {"class_type": "VAEDecode", "inputs": {"samples": ["3", 0], "vae": ["39", 0]}},
    "28": {"class_type": "SaveAnimatedWEBP", "inputs": {"images": ["8", 0], "filename_prefix": "qwen_i2v", "fps": "{{FPS}}", "lossless": False, "quality": 90, "method": "default", "audio": ""}}
}

def seed_workflow_files():
    for path, wf in ((T2V_WF_FILE, DEFAULT_T2V_WORKFLOW), (I2V_WF_FILE, DEFAULT_I2V_WORKFLOW)):
        if not os.path.exists(path):
            try:
                with open(path, "w", encoding="utf-8") as f:
                    json.dump(wf, f, ensure_ascii=False, indent=2)
            except Exception as e:
                logging.error(f"写入工作流模板失败: {e}")

seed_workflow_files()

class MediaService:
    """图片生成（SD WebUI/Forge 兼容接口）与视频生成（ComfyUI）的本地代理。"""

    def __init__(self):
        self.jobs = {}

    # ---------- 基础工具 ----------
    def _http(self, url, payload=None, method="GET", timeout=300):
        headers = {"Content-Type": "application/json"}
        data = None
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
        return raw

    def save_bytes(self, data, ext):
        ext = ext.lower().lstrip(".")
        name = time.strftime("%Y%m%d_%H%M%S_") + uuid.uuid4().hex[:8] + "." + ext
        path = os.path.join(MEDIA_DIR, name)
        with open(path, "wb") as f:
            f.write(data)
        return "/media/" + name

    @staticmethod
    def _image_ext(data):
        """按文件头识别图片类型；只接受浏览器能直接显示的常见格式。"""
        if data.startswith(b"\x89PNG\r\n\x1a\n"):
            return ".png"
        if data.startswith(b"\xff\xd8\xff"):
            return ".jpg"
        if data.startswith((b"GIF87a", b"GIF89a")):
            return ".gif"
        if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
            return ".webp"
        if data.startswith(b"BM"):
            return ".bmp"
        if len(data) >= 12 and data[4:12] in (b"ftypavif", b"ftypavis"):
            return ".avif"
        return ""

    def parse_data_url(self, s):
        """解析 data URL；非法输入抛 ValueError，由调用方转成 400 而不是 500。"""
        if not isinstance(s, str) or not s.strip():
            raise ValueError("dataUrl 为空")
        if s.startswith("data:"):
            if "," not in s:
                raise ValueError("dataUrl 缺少逗号分隔的 base64 部分")
            header, b64 = s.split(",", 1)
            mime = header.split(";")[0].split(":")[-1].lower()
            if mime and not mime.startswith("image/"):
                raise ValueError("只支持图片 data URL")
        else:
            b64 = s
        try:
            data = base64.b64decode(b64, validate=True)
        except Exception:
            # 有些 base64 带换行/空格，宽松模式再试一次；仍失败就报错
            try:
                data = base64.b64decode(b64)
            except Exception as e:
                raise ValueError(f"base64 解码失败: {e}")
        if not data:
            raise ValueError("图片内容为空")
        ext = self._image_ext(data)
        if not ext:
            raise ValueError("文件内容不是有效图片（支持 PNG/JPEG/GIF/WebP/BMP/AVIF）")
        return data, ext

    def save_data_url(self, s):
        data, ext = self.parse_data_url(s)
        return self.save_bytes(data, ext)

    # ---------- Stable Diffusion (A1111 / Forge / reForge) ----------
    def sd_info(self):
        base = CFG.get("sd_url", "http://127.0.0.1:7860").rstrip("/")
        try:
            models = json.loads(self._http(base + "/sdapi/v1/sd-models", timeout=10))
            samplers = json.loads(self._http(base + "/sdapi/v1/samplers", timeout=10))
            return {
                "available": True,
                "models": [m.get("model_name", m.get("title", "")) for m in models],
                "samplers": [s.get("name", "") for s in samplers],
            }
        except Exception as e:
            return {"available": False, "error": str(e), "models": [], "samplers": []}

    def _sd_call(self, endpoint, payload):
        base = CFG.get("sd_url", "http://127.0.0.1:7860").rstrip("/")
        try:
            raw = self._http(base + endpoint, payload, method="POST", timeout=600)
            data = json.loads(raw.decode("utf-8"))
            urls = []
            for img in data.get("images", []):
                # A1111 返回纯 base64（无 data 头），个别分支带 data:image 头
                if "," in img[:40] and img.startswith("data:"):
                    urls.append(self.save_data_url(img))
                else:
                    urls.append(self.save_bytes(base64.b64decode(img), ".png"))
            return {"ok": True, "images": urls}
        except urllib.error.HTTPError as e:
            return {"ok": False, "error": "画图服务返回错误: " + e.read().decode("utf-8", "ignore")[:500]}
        except Exception as e:
            return {"ok": False, "error": "无法连接画图服务（Stable Diffusion WebUI/Forge），请确认已用 --api 启动：" + str(e)}

    def sd_txt2img(self, p):
        body = {
            "prompt": p.get("prompt", ""),
            "negative_prompt": p.get("negative", ""),
            "steps": int(p.get("steps", 25)),
            "cfg_scale": float(p.get("cfg", 7)),
            "width": int(p.get("width", 768)),
            "height": int(p.get("height", 512)),
            "sampler_name": p.get("sampler", "DPM++ 2M Karras"),
            "seed": int(p.get("seed", -1)),
        }
        if p.get("model"):
            body["override_settings"] = {"sd_model_checkpoint": p["model"]}
        return self._sd_call("/sdapi/v1/txt2img", body)

    @staticmethod
    def _to_rgb_png_b64(data):
        """带透明通道的图会被 SD WebUI 拒绝（RGBA 报错），统一压成白底 RGB 再发。"""
        try:
            from PIL import Image
            import io
            im = Image.open(io.BytesIO(data))
            if im.mode in ("RGBA", "LA", "P"):
                im = im.convert("RGBA")
                bg = Image.new("RGB", im.size, (255, 255, 255))
                bg.paste(im, mask=im.split()[-1])
                im = bg
            elif im.mode != "RGB":
                im = im.convert("RGB")
            buf = io.BytesIO()
            im.save(buf, format="PNG")
            return base64.b64encode(buf.getvalue()).decode()
        except Exception:
            return base64.b64encode(data).decode()

    def sd_img2img(self, p):
        init = []
        for img in p.get("images", [])[:1]:
            if img.startswith("/media/"):
                with open(os.path.join(MEDIA_DIR, os.path.basename(img)), "rb") as f:
                    init.append(self._to_rgb_png_b64(f.read()))
            else:
                data, _ = self.parse_data_url(img)
                init.append(self._to_rgb_png_b64(data))
        body = {
            "prompt": p.get("prompt", ""),
            "negative_prompt": p.get("negative", ""),
            "steps": int(p.get("steps", 25)),
            "cfg_scale": float(p.get("cfg", 7)),
            "denoising_strength": float(p.get("denoise", 0.6)),
            "sampler_name": p.get("sampler", "DPM++ 2M Karras"),
            "seed": int(p.get("seed", -1)),
            "init_images": init,
        }
        if p.get("model"):
            body["override_settings"] = {"sd_model_checkpoint": p["model"]}
        return self._sd_call("/sdapi/v1/img2img", body)

    # ---------- ComfyUI ----------
    def load_workflow(self, kind):
        path = T2V_WF_FILE if kind == "t2v" else I2V_WF_FILE
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return json.loads(json.dumps(DEFAULT_T2V_WORKFLOW if kind == "t2v" else DEFAULT_I2V_WORKFLOW))

    def save_workflow(self, kind, wf):
        path = T2V_WF_FILE if kind == "t2v" else I2V_WF_FILE
        if not isinstance(wf, dict) or not wf:
            # 绝不把 None/空对象写进工作流文件：那会永久破坏用户手调的流程
            raise ValueError("workflow 必须是非空 JSON 对象")
        save_json_atomic(path, wf)

    def _fill(self, node, params):
        if isinstance(node, dict):
            return {k: self._fill(v, params) for k, v in node.items()}
        if isinstance(node, list):
            return [self._fill(v, params) for v in node]
        if isinstance(node, str):
            int_keys = {"{{WIDTH}}", "{{HEIGHT}}", "{{FRAMES}}", "{{FPS}}", "{{SEED}}"}
            if node in int_keys:
                return int(params[node.strip("{}").lower()])
            text = node
            for k, v in params.items():
                text = text.replace("{{" + k.upper() + "}}", str(v))
            return text
        return node

    def _comfy_url(self, path):
        return CFG.get("comfy_url", "http://127.0.0.1:8188").rstrip("/") + path

    def comfy_upload(self, image):
        """上传图片到 ComfyUI input 目录，返回文件名。"""
        if image.startswith("/media/"):
            fpath = os.path.join(MEDIA_DIR, os.path.basename(image))
            with open(fpath, "rb") as f:
                data = f.read()
            ext = os.path.splitext(fpath)[1].lstrip(".") or "png"
        else:
            data, ext = self.parse_data_url(image)
        filename = "qwen_" + uuid.uuid4().hex[:10] + "." + ext
        boundary = "----qwencustomer" + uuid.uuid4().hex
        body = b""
        body += ("--" + boundary + "\r\n").encode()
        body += ('Content-Disposition: form-data; name="image"; filename="' + filename + '"\r\n').encode()
        body += ("Content-Type: image/" + ext + "\r\n\r\n").encode()
        body += data + b"\r\n"
        body += ("--" + boundary + '\r\nContent-Disposition: form-data; name="overwrite"\r\n\r\ntrue\r\n').encode()
        body += ("--" + boundary + "--\r\n").encode()
        req = urllib.request.Request(
            self._comfy_url("/upload/image"), data=body,
            headers={"Content-Type": "multipart/form-data; boundary=" + boundary}, method="POST")
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read())["name"]

    def comfy_queue(self, kind, p):
        base = CFG.get("comfy_url", "http://127.0.0.1:8188").rstrip("/")
        params = {
            "prompt": p.get("prompt", ""),
            "negative": p.get("negative", DEFAULT_NEGATIVE),
            "width": int(p.get("width", 832)),
            "height": int(p.get("height", 480)),
            "frames": int(p.get("frames", 33)),
            "fps": int(p.get("fps", 16)),
            "seed": int(p.get("seed", 0)) or uuid.uuid4().int % 2_000_000_000,
            "image_name": "",
        }
        if kind == "i2v":
            if not p.get("image"):
                return {"ok": False, "error": "图生视频需要先附加一张图片"}
            try:
                params["image_name"] = self.comfy_upload(p["image"])
            except Exception as e:
                return {"ok": False, "error": "上传图片到 ComfyUI 失败（请确认 ComfyUI 已启动）：" + str(e)}
        wf = self._fill(self.load_workflow(kind), params)
        try:
            raw = self._http(base + "/prompt", {"prompt": wf, "client_id": "qwen-local-app"}, method="POST", timeout=60)
            d = json.loads(raw.decode("utf-8"))
            pid = d.get("prompt_id")
            if not pid:
                return {"ok": False, "error": "ComfyUI 未返回任务 ID：" + json.dumps(d, ensure_ascii=False)[:400]}
            self.jobs[pid] = {"kind": kind, "queued_at": time.time()}
            return {"ok": True, "prompt_id": pid}
        except urllib.error.HTTPError as e:
            return {"ok": False, "error": "ComfyUI 工作流校验失败（模型/节点缺失？可在设置里替换为你自己的 API 工作流）：" + e.read().decode("utf-8", "ignore")[:600]}
        except Exception as e:
            return {"ok": False, "error": "无法连接 ComfyUI（默认地址 127.0.0.1:8188）：" + str(e)}

    def comfy_poll(self, pid):
        try:
            raw = self._http(self._comfy_url("/history/" + urllib.parse.quote(pid)), timeout=30)
            hist = json.loads(raw.decode("utf-8"))
        except Exception as e:
            return {"done": False, "stage": "running", "error": str(e)}
        entry = hist.get(pid)
        if not entry:
            return {"done": False, "stage": "running"}
        status = entry.get("status", {})
        if status.get("status_str") == "error":
            return {"done": True, "error": "ComfyUI 执行出错，请查看 ComfyUI 控制台"}
        outputs = entry.get("outputs", {})
        media = []
        for _node, out in outputs.items():
            for key in ("images", "gifs"):
                for item in out.get(key, []) or []:
                    fname = item.get("filename", "")
                    if not fname:
                        continue
                    qs = urllib.parse.urlencode({
                        "filename": fname,
                        "subfolder": item.get("subfolder", ""),
                        "type": item.get("type", "output"),
                    })
                    try:
                        data = self._http(self._comfy_url("/view?" + qs), timeout=120)
                        ext = os.path.splitext(fname)[1].lstrip(".") or "webp"
                        url = self.save_bytes(data, ext)
                        mtype = "video" if ext.lower() in ("mp4", "webm", "mov", "mkv") else "image"
                        media.append({"type": mtype, "url": url})
                    except Exception as e:
                        logging.error(f"下载 ComfyUI 产物失败: {e}")
        if media:
            return {"done": True, "media": media}
        return {"done": False, "stage": "encoding"}

media_service = MediaService()

class TrainService:
    """自我训练：手动开启后收集问答样本 -> 导出 ChatML -> llama-finetune 训练 LoRA -> 挂载。"""

    def __init__(self):
        self.process = None
        self._logf = None
        self.samples_file = os.path.join(TRAIN_DIR, "samples.jsonl")
        self.chatml_file = os.path.join(TRAIN_DIR, "train_chatml.txt")
        self.log_file = os.path.join(TRAIN_DIR, "train.log")
        self.lora_file = os.path.join(TRAIN_DIR, "self_lora.gguf")
        self.ckpt_file = os.path.join(TRAIN_DIR, "lora_checkpoint.gguf")
        self.help_cache = os.path.join(TRAIN_DIR, "finetune_help.txt")

    def _close_log(self):
        """关闭训练日志句柄（子进程继承后父进程要释放，否则每次训练泄漏一个句柄）。"""
        if self._logf:
            try:
                self._logf.close()
            except Exception:
                pass
            self._logf = None

    def load_samples(self):
        if not os.path.exists(self.samples_file):
            return []
        items = []
        with open(self.samples_file, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    try:
                        items.append(json.loads(line))
                    except Exception:
                        pass
        return items

    def save_samples(self, samples):
        with CFG_LOCK:
            d = os.path.dirname(self.samples_file) or "."
            os.makedirs(d, exist_ok=True)
            fd, tmp = tempfile.mkstemp(prefix=".tmp_", suffix=".jsonl", dir=d)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    for s in samples:
                        f.write(json.dumps(s, ensure_ascii=False) + "\n")
                    f.flush()
                    os.fsync(f.fileno())
                os.replace(tmp, self.samples_file)
            except Exception:
                try:
                    os.unlink(tmp)
                except Exception:
                    pass
                raise

    def add_sample(self, data):
        """只收「完整问答对」：角色规范化(ai->assistant)、丢掉垃圾轮次、内容去重。

        以前是把整段会话原样塞进去（role 还写成 ai、连着两条 user），
        这种数据拿去微调只会把模型教坏，所以入口就拦住。
        """
        import hashlib
        raw = data.get("messages") or []
        norm = []
        for m in raw:
            if not isinstance(m, dict):
                continue
            role = m.get("role") or ""
            role = "assistant" if role in ("ai", "assistant", "model") else "user"
            content = (m.get("content") or "").strip()
            if content:
                norm.append({"role": role, "content": content})
        if not norm:
            return {"ok": False, "skipped": "empty"}
        user_idx = [i for i, m in enumerate(norm) if m["role"] == "user"]
        if not user_idx:
            return {"ok": False, "skipped": "no_question"}
        pair = norm[user_idx[-1]:]
        if len(pair) < 2 or pair[-1]["role"] != "assistant":
            return {"ok": False, "skipped": "incomplete_pair"}
        q, a = pair[0]["content"], pair[-1]["content"]
        if len(q) < 2 or q.isdigit():
            return {"ok": False, "skipped": "junk_question"}
        if len(a) < 8:
            return {"ok": False, "skipped": "short_answer"}
        key = hashlib.md5((q + "\x00" + a).encode("utf-8")).hexdigest()[:16]
        samples = self.load_samples()
        for s in samples:
            msgs = s.get("messages") or []
            if s.get("key") == key:
                return {"ok": True, "dup": True, "count": len(samples)}
            if len(msgs) == 2 and (msgs[0].get("content") or "").strip() == q \
                    and (msgs[-1].get("content") or "").strip() == a:
                return {"ok": True, "dup": True, "count": len(samples)}
        samples.append({
            "id": data.get("id") or key, "key": key,
            "ts": data.get("ts") or int(time.time() * 1000),
            "score": data.get("score", 0),
            "messages": [{"role": "user", "content": q},
                         {"role": "assistant", "content": a}],
        })
        if len(samples) > 2000:
            samples = samples[-2000:]
        self.save_samples(samples)
        return {"ok": True, "count": len(samples)}

    def clean_samples(self):
        """把历史样本重写成规范格式，丢掉不完整的/垃圾的，返回前后条数。"""
        old = self.load_samples()
        kept, seen = [], set()
        for s in old:
            msgs = s.get("messages") or []
            norm = []
            for m in msgs:
                role = (m.get("role") or "")
                role = "assistant" if role in ("ai", "assistant", "model") else "user"
                c = (m.get("content") or "").strip()
                if c:
                    norm.append({"role": role, "content": c})
            ui = [i for i, m in enumerate(norm) if m["role"] == "user"]
            if not ui:
                continue
            pair = norm[ui[-1]:]
            if len(pair) < 2 or pair[-1]["role"] != "assistant":
                continue
            q, a = pair[0]["content"], pair[-1]["content"]
            if len(q) < 2 or q.isdigit() or len(a) < 8:
                continue
            key = q + "\x00" + a
            if key in seen:
                continue
            seen.add(key)
            kept.append({"id": s.get("id"), "ts": s.get("ts"),
                         "score": s.get("score", 0),
                         "messages": [{"role": "user", "content": q},
                                      {"role": "assistant", "content": a}]})
        self.save_samples(kept)
        return {"ok": True, "before": len(old), "after": len(kept)}

    def fewshot_examples(self, q, k=3, max_chars=1600):
        """按字符二元组重叠度挑出最相似的历史问答，拼成 few-shot 块。"""
        q = (q or "").strip()
        samples = self.load_samples()
        if not q or not samples:
            return {"ok": True, "count": 0, "block": ""}

        def grams(t):
            t = "".join(ch for ch in t if not ch.isspace())
            return set(t[i:i + 2] for i in range(max(0, len(t) - 1))) or {t}

        qg = grams(q[:400])
        scored = []
        for s in samples:
            msgs = s.get("messages") or []
            if len(msgs) < 2:
                continue
            u = (msgs[0].get("content") or "").strip()
            a = (msgs[-1].get("content") or "").strip()
            if len(u) < 2 or len(a) < 8:
                continue
            g = grams(u[:400])
            inter = len(qg & g)
            score = inter / float(len(qg | g) or 1)
            if inter < 4 or score < 0.18:
                continue
            if s.get("score"):
                score += 0.05
            scored.append((score, u, a))
        scored.sort(key=lambda x: -x[0])
        parts, used = [], 0
        for score, u, a in scored:
            seg = "用户：" + u[:300] + "\n助手：" + a[:600]
            if used + len(seg) > max_chars:
                break
            parts.append(seg)
            used += len(seg)
            if len(parts) >= k:
                break
        if not parts:
            return {"ok": True, "count": 0, "block": ""}
        block = ("\n\n【用户偏好的回答示例】（用户本人认可过的历史问答，"
                 "风格与详略向它们看齐，但不要照抄内容）\n" + "\n---\n".join(parts))
        return {"ok": True, "count": len(parts), "block": block}

    def rate(self, sid, score):
        samples = self.load_samples()
        for s in samples:
            if s.get("id") == sid:
                s["score"] = score
        self.save_samples(samples)

    @staticmethod
    def _clean_content(text):
        text = re.sub(r"^\s*<?think>[\s\S]*?(?:</think>\s*|$)", "", text or "", flags=re.I)
        text = re.sub(r"\[已手动停止生成\][\s\S]*$", "", text)
        return text.strip()

    def export_chatml(self):
        samples = [s for s in self.load_samples() if (s.get("score", 0) is not None and s.get("score", 0) >= 0)]
        blocks = []
        for s in samples:
            lines = []
            for m in s.get("messages", []):
                role = "assistant" if m.get("role") == "ai" else m.get("role")
                if role not in ("system", "user", "assistant"):
                    continue
                content = self._clean_content(m.get("content", ""))
                if not content:
                    continue
                lines.append(f"<|im_start|>{role}\n{content}<|im_end|>")
            if lines:
                blocks.append("\n".join(lines))
        with open(self.chatml_file, "w", encoding="utf-8") as f:
            f.write("\n\n".join(blocks) + "\n")
        return len(blocks)

    def detect_exe(self):
        if CFG.get("train_exe") and os.path.exists(CFG["train_exe"]):
            return CFG["train_exe"]
        exe_dir = os.path.dirname(CFG["server_exe"])
        hits = glob.glob(os.path.join(exe_dir, "*finetune*.exe"))
        return hits[0] if hits else ""

    def _help_text(self, exe):
        if os.path.exists(self.help_cache):
            with open(self.help_cache, "r", encoding="utf-8", errors="ignore") as f:
                return f.read()
        try:
            out = subprocess.run([exe, "--help"], capture_output=True, timeout=25,
                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            text = (out.stdout.decode("utf-8", "ignore") + out.stderr.decode("utf-8", "ignore"))
        except Exception as e:
            text = "获取帮助失败: " + str(e)
        with open(self.help_cache, "w", encoding="utf-8") as f:
            f.write(text)
        return text

    def start(self, rank=8):
        if self.process and self.process.poll() is None:
            return {"ok": False, "error": "训练已在运行中"}
        exe = self.detect_exe()
        if not exe:
            return {"ok": False, "error": "未找到 llama-finetune.exe，可以点“生成 Python 训练脚本包”走方案二"}
        n = self.export_chatml()
        if n < 3:
            return {"ok": False, "error": f"有效训练样本只有 {n} 条，建议至少 20~50 条再训练"}
        help_text = self._help_text(exe)

        def flag(*names):
            return next((x for x in names if x in help_text), None)

        cmd = [exe]
        m_flag = flag("--model-base", "-m")
        d_flag = flag("--train-data", "-f")
        ngl_flag = flag("--n-gpu-layers", "-ngl", "--n-gpu")
        if m_flag:
            cmd += [m_flag, CFG["model_file"]]
        if d_flag:
            cmd += [d_flag, self.chatml_file]
        if ngl_flag:
            cmd += [ngl_flag, str(CFG["gpu_layers"])]
        b_flag = flag("-b", "--batch-size")
        if b_flag:
            cmd += [b_flag, "1"]
        ga_flag = flag("--grad-acc")
        if ga_flag:
            cmd += [ga_flag, "8"]
        for f_name, val in (("--lora-r", rank), ("--lora-alpha", rank * 2)):
            if f_name in help_text:
                cmd += [f_name, str(val)]
        if "--lora-out" in help_text:
            cmd += ["--lora-out", self.lora_file]
        if "--checkpoint-out" in help_text:
            cmd += ["--checkpoint-out", self.ckpt_file, "--save-every", "50"]
        if "--train-only" in help_text:
            cmd += ["--train-only"]
        try:
            self._close_log()
            try:
                logf = open(self.log_file, "ab")
                self._logf = logf          # 保留引用，退出时/重开时关闭，避免句柄泄漏
            except Exception:
                logf = None
                self._logf = None
            kwargs = dict(cwd=os.path.dirname(exe), stdout=logf or subprocess.DEVNULL,
                          stderr=subprocess.STDOUT if logf else subprocess.DEVNULL)
            if sys.platform == "win32":
                kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
            self.process = subprocess.Popen(cmd, **kwargs)
            with open(self.log_file, "a", encoding="utf-8") as f:
                f.write("\n\n==== 训练启动 %s ====\n%s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), " ".join(cmd)))
            return {"ok": True, "cmd": " ".join(cmd)}
        except Exception as e:
            self._close_log()
            return {"ok": False, "error": str(e)}

    def stop(self):
        if self.process and self.process.poll() is None:
            self.process.terminate()
            return {"ok": True}
        return {"ok": False, "error": "没有正在运行的训练"}

    def status(self):
        samples = self.load_samples()
        approved = len([s for s in samples if (s.get("score") or 0) >= 0])
        running = bool(self.process and self.process.poll() is None)
        log_tail = ""
        if os.path.exists(self.log_file):
            with open(self.log_file, "rb") as f:
                f.seek(0, 2)
                size = f.tell()
                f.seek(max(0, size - 3000))
                log_tail = f.read().decode("utf-8", "ignore")
        return {
            "enabled": bool(CFG.get("train_enabled")),
            "total": len(samples),
            "approved": approved,
            "running": running,
            "exe": self.detect_exe(),
            "lora_exists": os.path.exists(self.lora_file),
            "lora_path": self.lora_file,
            "lora_mounted": bool(CFG.get("lora_path")),
            "chatml": self.chatml_file,
            "log_tail": log_tail,
        }

    def gen_script_pack(self):
        self.export_chatml()
        py_path = os.path.join(TRAIN_DIR, "train_q_lora.py")
        with open(py_path, "w", encoding="utf-8") as f:
            f.write(QLORA_SCRIPT)
        guide_path = os.path.join(TRAIN_DIR, "训练说明_宝宝级教程.txt")
        with open(guide_path, "w", encoding="utf-8") as f:
            f.write(TRAIN_GUIDE)
        return {"py": py_path, "guide": guide_path}

train_service = TrainService()
kb_service = KB(os.path.join(DATA_DIR, "kb")) if KB else None

QLORA_SCRIPT = r'''# -*- coding: utf-8 -*-
"""
ZENITH-X · 自我训练方案二（Python QLoRA）
用法：  python train_q_lora.py
数据：  同目录 train_chatml.txt（App 里点“导出训练集”自动生成）
产物：  同目录 zx_lora_out/ （LoRA 适配器）
"""
import os
# 国内镜像，避免超时
os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")
os.environ.setdefault("PIP_INDEX_URL", "https://pypi.tuna.tsinghua.edu.cn/simple")

import torch
from datasets import Dataset
from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig, TrainingArguments
from peft import LoraConfig, get_peft_model
from trl import SFTTrainer

# ===== 按需修改：基座模型（必须是 HF 格式，不能直接喂 GGUF）=====
BASE_MODEL = os.environ.get("ZX_BASE_MODEL", "Qwen/Qwen2.5-7B-Instruct")
HERE = os.path.dirname(os.path.abspath(__file__))
DATA_FILE = os.path.join(HERE, "train_chatml.txt")
OUT_DIR = os.path.join(HERE, "zx_lora_out")

def load_samples(path):
    with open(path, "r", encoding="utf-8") as f:
        blocks = [b.strip() for b in f.read().split("\n\n") if b.strip()]
    return Dataset.from_dict({"text": blocks})

def main():
    tok = AutoTokenizer.from_pretrained(BASE_MODEL, trust_remote_code=True)
    bnb = BitsAndBytesConfig(
        load_in_4bit=True,
        bnb_4bit_quant_type="nf4",
        bnb_4bit_compute_dtype=torch.bfloat16,
        bnb_4bit_use_double_quant=True,
    )
    model = AutoModelForCausalLM.from_pretrained(
        BASE_MODEL, quantization_config=bnb, device_map="auto",
        trust_remote_code=True, torch_dtype=torch.bfloat16)
    model = get_peft_model(model, LoraConfig(
        r=8, lora_alpha=16, lora_dropout=0.05, bias="none",
        task_type="CAUSAL_LM",
        target_modules=["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"]))
    model.print_trainable_parameters()
    ds = load_samples(DATA_FILE)
    args = TrainingArguments(
        output_dir=OUT_DIR, num_train_epochs=3, per_device_train_batch_size=1,
        gradient_accumulation_steps=8, learning_rate=1e-4, logging_steps=5,
        save_strategy="epoch", bf16=True, optim="adamw_torch", warmup_ratio=0.03)
    trainer = SFTTrainer(model=model, args=args, train_dataset=ds,
                         dataset_text_field="text", max_seq_length=2048, tokenizer=tok)
    trainer.train()
    trainer.save_model(OUT_DIR)
    print("训练完成，LoRA 已保存到：", OUT_DIR)

if __name__ == "__main__":
    main()
'''

TRAIN_GUIDE = """【ZENITH-X · 自我训练 宝宝级教程】

这个 App 的“自我训练”分三步走，全部在你本机完成，数据不出本机：

第 1 步：收集训练素材（在 App 里完成）
  1. 打开 设置 → 自我训练，打开“训练模式”开关。
  2. 像平时一样聊天。你点过赞、或编辑后重发的回答会被当成“好答案”；
     点踩的回答不会进入训练集。
  3. 建议攒 20 条以上再训练（越多越稳）。

第 2 步：训练（两条路线二选一）

★ 路线 A：llama.cpp 官方训练程序（推荐，产物直接能用）
  - App 会自动在 llama.cpp 文件夹里找 llama-finetune.exe。
  - 你当前这个整合包里没有该程序。请到 llama.cpp 官方 Releases
    下载含 finetune 的 Windows CUDA 版本，把 llama-finetune.exe
    放到：{exe_dir}
    或在设置里指定 train_exe 路径。
  - 然后在 设置 → 自我训练 里点“开始训练 LoRA”。
  - 训练结束后产物是 self_lora.gguf，点“挂载自训练 LoRA”，
    再点顶部“重启模型”即生效。

★ 路线 B：Python QLoRA 脚本（适合有 Python/PyTorch 环境）
  1. 点“生成 Python 训练脚本包”，本目录会出现 train_q_lora.py。
  2. 安装依赖（已内置清华源与 HF 镜像）：
       pip install -U torch transformers peft datasets accelerate bitsandbytes trl
  3. 脚本默认基座 Qwen/Qwen2.5-7B-Instruct（HF 格式，不是 GGUF），
     可用环境变量换模型： set ZX_BASE_MODEL=你的模型路径
  4. 运行： python train_q_lora.py
  5. 产物 zx_lora_out 是 LoRA 适配器，可在 text-generation-webui 等
     HF 系工具直接挂载；要挂到 llama.cpp 的 GGUF 上，需再用
     llama.cpp 的 convert_lora.py 转成 GGUF 格式。

注意：LoRA 只会学到你的表达习惯和偏好，不会让模型“变聪明”，
      素材质量比数量重要。
""".format(exe_dir=os.path.dirname(CFG["server_exe"]))

# 页面 HTML 单独放在 web/index.html：模板 1.6MB / 3.8 万行，留在 .py 里既没法单独
# diff，也拖累编辑器与语法检查。分发时 web/ 目录必须跟着 ZenithX.py 一起走。
def _load_page():
    p = os.path.join(APP_DIR, "web", "index.html")
    try:
        with open(p, encoding="utf-8") as f:
            return f.read()
    except FileNotFoundError:
        raise SystemExit("[fatal] 缺少页面文件：%s\nweb/ 必须与 ZenithX.py 一起分发。" % p)


html_content = _load_page()

# ---------- 性能自检：把"实际生效的参数"和"本机实测最优"摆在一起 ----------
_PERF_BENCH = {"running": False, "msg": "", "result": None, "at": 0.0}
_PERF_BENCH_LOCK = threading.Lock()


def _eff_threads():
    """(线程数, 来源)。优先级：手动设的 > 实测出来的 > 按机器自动算。"""
    t = int(CFG.get("threads") or 0)
    if t > 0:
        return t, "手动"
    m = int(CFG.get("threads_measured") or 0)
    if m > 0:
        return m, "实测"
    if perf_tune is not None:
        try:
            return int(perf_tune.recommend_threads()), "自动"
        except Exception:
            pass
    return max(4, (os.cpu_count() or 8) * 2 // 3), "自动"


def _perf_effective():
    """这台机器上真正会传给 llama-server 的并行参数。"""
    t, src = _eff_threads()
    tb = int(CFG.get("threads_batch") or 0) or t
    return {"threads": t, "threads_batch": tb, "source": src,
            "batch_size": int(CFG.get("batch_size") or 0),
            "ubatch_size": int(CFG.get("ubatch_size") or 0),
            "cache_reuse": int(CFG.get("cache_reuse") or 0),
            "mlock": bool(CFG.get("mlock"))}


# ===================== 模型协议探测 =====================
# 不同模型的 chat template 认的东西不一样，认错了就会出现"只思考、不出正文"：
# 实测 gpt-oss（Harmony 协议）拿到文本版工具协议（Hermes 模式）时，
# 它会在 analysis 频道写完一句计划就直接 <|end|> 收尾 —— 正文和工具调用都是空的。
# 这类模型必须走原生 function calling（它本身完全支持，实测 tool_calls 返回正常）。
# 这里从 llama-server 的 /props 读真实模板来判定，不靠猜模型名。
_PROPS_CACHE = {"key": None, "ts": 0.0, "data": None}


def _llama_props():
    """返回当前模型服务的能力：harmony（Harmony 协议）/ native_tools（模板支持原生工具）。"""
    info = {"ok": False, "harmony": False, "native_tools": False, "model_path": ""}
    try:
        key = (CFG.get("host"), CFG.get("port"), CFG.get("model_file"))
        now = time.time()
        c = _PROPS_CACHE
        if c["data"] and c["key"] == key and (now - c["ts"]) < 30:
            return c["data"]
        url = "http://%s:%s/props" % (CFG.get("host") or "127.0.0.1", CFG.get("port"))
        with urllib.request.urlopen(url, timeout=2.5) as r:
            j = json.loads(r.read().decode("utf-8", "replace") or "{}")
        tpl = j.get("chat_template") or ""
        path = j.get("model_path") or j.get("model_alias") or ""
        # Harmony（gpt-oss）特征：频道控制符
        harmony = ("<|channel|>" in tpl) or ("<|call|>" in tpl) or ("<|constrain|>" in tpl)
        # 原生工具：模板里有 tools 分支（消融模板没有，只能走文本协议）
        native = harmony or bool(re.search(r"\{\s*%-?\s*if\s+tools\b", tpl)) \
            or ("tool_calls" in tpl and "{%" in tpl)
        info = {"ok": True, "harmony": harmony, "native_tools": native, "model_path": path}
        _PROPS_CACHE.update({"key": key, "ts": now, "data": info})
    except Exception:
        # 服务没起来也不要紧：退化为按文件名判断，够用且不阻塞界面
        mp = str(CFG.get("model_file") or "")
        if re.search(r"gpt[-\s_.]?oss", mp, re.I):
            info = {"ok": False, "harmony": True, "native_tools": True, "model_path": mp}
    return info


def _logs_tail(src="server", n=400):
    """读日志尾部。只 seek 到最后 256KB —— 日志能涨到几百 MB，整份读会直接卡死界面。"""
    fn = "llama_error.log" if str(src) == "error" else "llama_server.log"
    path = os.path.join(DATA_DIR, fn)
    n = max(20, min(2000, int(n or 400)))
    if not os.path.exists(path):
        return {"ok": False, "error": "这个日志文件还不存在（服务可能还没跑过）",
                "path": path, "size": 0, "lines": [], "name": fn}
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as f:
            start = max(0, size - 256 * 1024)
            f.seek(start)
            raw = f.read()
        txt = raw.decode("utf-8", "replace")
        rows = txt.splitlines()
        if start > 0 and rows:
            rows = rows[1:]          # 第一行大概率被截断，丢掉
        rows = rows[-n:]
    except Exception as e:
        return {"ok": False, "error": "读日志失败：%s" % e, "path": path,
                "size": 0, "lines": [], "name": fn}
    out = []
    for ln in rows:

        u = ln.upper()
        if "ERROR" in u or "TRACEBACK" in u or "EXCEPTION" in u:
            lv = "error"
        elif "WARN" in u:
            lv = "warn"
        elif "DEBUG" in u:
            lv = "debug"
        else:
            lv = "info"
        out.append({"lv": lv, "m": ln})
    return {"ok": True, "path": path, "size": size, "name": fn, "lines": out}


def _perf_info():
    hw = {"cpu": "", "cores": 0, "logical": os.cpu_count() or 0, "ram_mb": 0,
          "gpu": "", "vram_mb": 0, "vram_free_mb": 0}
    rec = {}
    if perf_tune is not None:
        try:
            cpu = perf_tune.cpu_info()
            hw.update({"cpu": cpu.get("name") or "", "cores": cpu.get("cores") or 0,
                       "logical": cpu.get("logical") or hw["logical"]})
            hw["ram_mb"] = perf_tune._ram_mb()
            g = perf_tune.gpu_info()
            if g:
                hw.update({"gpu": g[0].get("name") or "", "vram_mb": g[0].get("total_mb") or 0,
                           "vram_free_mb": g[0].get("free_mb") or 0})
            try:
                rec = perf_tune.recommend(CFG, os.path.getsize(CFG.get("model_file") or "") or None)
            except Exception:
                rec = {}
        except Exception as e:
            logging.error("读取硬件信息失败: %s", e)
    with _PERF_BENCH_LOCK:
        bench = dict(_PERF_BENCH)
    if bench.get("result") is None and CFG.get("threads_measured"):
        bench["result"] = {"best": int(CFG.get("threads_measured")), "cached": True}
    return {"ok": True, "hardware": hw, "effective": _perf_effective(),
            "recommend": {k: v for k, v in rec.items() if k in
                          ("threads", "batch_size", "ubatch_size", "mlock", "notes")},
            "bench": bench,
            "model": os.path.basename(str(CFG.get("model_file") or ""))}


def _perf_bench_start():
    """后台实测最优线程数。要独占模型（会重新载入），所以先停掉正在跑的服务。"""
    if perf_tune is None:
        return {"ok": False, "error": "perf_tune 模块没加载"}
    with _PERF_BENCH_LOCK:
        if _PERF_BENCH["running"]:
            return {"ok": False, "error": "已经在测了"}
        _PERF_BENCH.update({"running": True, "msg": "准备中…", "result": None,
                            "at": time.time()})

    def _run():
        try:
            def _p(msg):
                with _PERF_BENCH_LOCK:
                    _PERF_BENCH["msg"] = str(msg)
            _p("先停掉正在运行的服务，把显存让出来…")
            try:
                server_manager.stop_server()
                server_manager.kill_port_owner()
            except Exception:
                pass
            extra = [x for x in (CFG.get("extra_args") or [])
                     if x in ("--n-cpu-moe",) or str(x).isdigit() or str(x).startswith("-")]
            # 只带真正影响速度的那几个（专家层数），别把 mmproj 之类带进 bench
            extra = None
            res = perf_tune.measure_best_threads(
                CFG.get("server_exe"), CFG.get("model_file"),
                extra_args=extra, ctx=4096, progress=_p)
            with _PERF_BENCH_LOCK:
                _PERF_BENCH["result"] = res
                _PERF_BENCH["msg"] = ("实测最优：%s 线程（预填充 %.0f tok/s、生成 %.1f tok/s）"
                                      % (res["best"], res["pp"], res["tg"])) if res.get("ok") else res.get("error", "失败")
            if res.get("ok"):
                with CFG_LOCK:
                    CFG["threads"] = int(res["best"])
                    CFG["threads_measured"] = int(res["best"])
                try:
                    save_json_atomic(CONFIG_FILE, CFG)
                except Exception:
                    pass
                _p("正在用新参数重启模型…")
                try:
                    server_manager.start_server()
                except Exception:
                    pass
        except Exception as e:
            logging.error("实测线程数失败: %s", e)
            with _PERF_BENCH_LOCK:
                _PERF_BENCH["msg"] = "失败：%s" % e
        finally:
            with _PERF_BENCH_LOCK:
                _PERF_BENCH["running"] = False

    threading.Thread(target=_run, daemon=True).start()
    return {"ok": True}



_GET_ROUTES = [
    (lambda path: path in ('/', '/index', '/index.html'), '_h_root'),
    (lambda path: path == '/api/ping', '_h_api_ping'),
    (lambda path: bool((path.startswith('/plugins/') or path.startswith('/api/plugins')) and zx_plugins is not None), '_h_cond'),
    (lambda path: path == '/logo', '_h_logo'),
    (lambda path: path.startswith('/media/'), '_h_media_prefix'),
    (lambda path: path.startswith('/models/'), '_h_models_prefix'),
    (lambda path: path.startswith('/vendor/'), '_h_vendor_prefix'),
    (lambda path: path.startswith('/haloflux/'), '_h_haloflux_prefix'),
    (lambda path: path == '/api/auth/session', '_h_api_auth_session'),
    (lambda path: path == '/api/auth/auto', '_h_api_auth_auto'),
    (lambda path: path == '/api/lock/state', '_h_api_lock_state'),
    (lambda path: path == '/api/face/cam/poll', '_h_api_face_cam_poll'),
    (lambda path: path == '/api/face/status', '_h_api_face_status'),
    (lambda path: path == '/api/auth/state', '_h_api_auth_state'),
    (lambda path: path == '/api/cockpit', '_h_api_cockpit'),
    (lambda path: path == '/api/status', '_h_api_status'),
    (lambda path: path == '/api/image/status', '_h_api_image_status'),
    (lambda path: path == '/api/models', '_h_api_models'),
    (lambda path: path == '/api/cloud/state', '_h_api_cloud_state'),
    (lambda path: path == '/api/cloud/ping', '_h_api_cloud_ping'),
    (lambda path: path == '/api/kb/list', '_h_api_kb_list'),
    (lambda path: path == '/api/logs', '_h_api_logs'),
    (lambda path: path == '/api/perf', '_h_api_perf'),
    (lambda path: path == '/api/meta', '_h_api_meta'),
    (lambda path: path == '/api/config', '_h_api_config'),
    (lambda path: path == '/api/train/status', '_h_api_train_status'),
    (lambda path: path == '/api/train/log', '_h_api_train_log'),
    (lambda path: path.startswith('/api/comfy/poll/'), '_h_api_comfy_poll_prefix'),
    (lambda path: path.startswith('/api/comfy/workflow/'), '_h_api_comfy_workflow_prefix'),
]


def _get_dispatch(path):
    """按表匹配，返回处理方法名；没有匹配返回 None（交给 404 兜底）。"""
    for _pred, _name in _GET_ROUTES:
        if _pred(path):
            return _name
    return None



class Handler(BaseHTTPRequestHandler):
    def _json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self):
        length = int(self.headers.get('Content-Length', 0) or 0)
        if not length:
            return {}
        raw = self.rfile.read(length)
        try:
            return json.loads(raw.decode('utf-8'))
        except Exception:
            return {}

    def _serve_file(self, path, mime=None, cache="no-cache"):
        """发静态文件。支持 Range（音频/视频拖动进度条要用）。"""
        if not os.path.exists(path):
            return self._json({"error": "not found"}, 404)
        mime = mime or (mimetypes.guess_type(path)[0] or "application/octet-stream")
        try:
            size = os.path.getsize(path)
            start, end = 0, size - 1
            rng = (self.headers.get("Range") or "").strip()
            if rng.startswith("bytes="):
                try:
                    a, _, b = rng[6:].partition("-")
                    if a.strip():
                        start = int(a.strip())
                    if b.strip():
                        end = min(int(b.strip()), size - 1)
                except Exception:
                    start, end = 0, size - 1
            if start < 0 or start > end or start >= size:
                start, end = 0, size - 1
            with open(path, "rb") as f:
                if start:
                    f.seek(start)
                data = f.read(end - start + 1)
            partial = start > 0 or end < size - 1
            self.send_response(206 if partial else 200)
            self.send_header('Content-Type', mime)
            self.send_header('Content-Length', str(len(data)))
            self.send_header('Accept-Ranges', 'bytes')
            if partial:
                self.send_header('Content-Range', 'bytes %d-%d/%d' % (start, end, size))
            self.send_header('Cache-Control', cache)
            self.end_headers()
            self.wfile.write(data)
        except Exception as e:
            logging.error('发静态文件失败 %s: %s', path, e)
            try:
                self._json({"error": "read failed"}, 500)
            except Exception:
                pass

    def _stream_cloud(self, provider, model, body):
        """把云端响应按 SSE 转发出去。

        不带 Content-Length，靠连接关闭来标记结束；必须显式回 Connection: close，
        否则 keep-alive 下浏览器拿不到边界，会一直挂到最后才吐字。
        """
        self.send_response(200)
        self.send_header('Content-Type', 'text/event-stream; charset=utf-8')
        self.send_header('Cache-Control', 'no-cache')
        self.send_header('X-Accel-Buffering', 'no')
        self.send_header('Connection', 'close')
        self.end_headers()
        try:
            for chunk in cloud_api.chat_stream(provider, model, body, timeout=300):
                self.wfile.write(chunk.encode('utf-8'))
                self.wfile.flush()
        except Exception:
            logging.error('云端流式转发失败: ' + traceback.format_exc())
            try:
                self.wfile.write(cloud_api._evt_error('本地代理中断').encode('utf-8'))
            except Exception:
                pass
        try:
            self.wfile.write(b'data: [DONE]\n\n')
            self.wfile.flush()
        except Exception:
            pass

    def do_GET(self):
        path = urllib.parse.urlparse(self.path).path
        try:
            if not self._host_ok():
                return self._json({"error": "bad host"}, 403)
        except Exception:
            logging.error('_host_ok 崩溃: ' + traceback.format_exc())
        _name = _get_dispatch(path)
        if _name is not None:
            return getattr(self, _name)(path)
        self._json({"error": "not found"}, 404)

    def _h_root(self, path):
        # 首页不要缓存，保证改完前端一刷新就是新版
        _page = html_content
        try:
            if zx_plugins is not None:
                _page = zx_plugins.render_index(html_content)
        except Exception:
            _page = html_content
        body = _page.encode('utf-8')
        self.send_response(200)
        self.send_header('Content-Type', 'text/html; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store, must-revalidate')
        self.end_headers()
        self.wfile.write(body)

    def _h_api_ping(self, path):
        # 极轻量探针：只回答"后端在不在"，绝不碰模型。
        # 前端用它区分「后端还没起来」和「后端在、但模型还在加载」。
        self._json({"ok": True, "pid": os.getpid()})

    def _h_cond(self, path):
        zx_plugins.handle(self, path)

    def _h_logo(self, path):
        if os.path.exists(LOGO_PATH):
            self._serve_file(LOGO_PATH, 'image/png')
        else:
            # logo 丢了也别回 404：页面上有 4 处 <img src="/logo">，
            # 一 404 就同时冒出四个碎图标（标题栏、侧栏、登录页、欢迎页）。
            # 回一张 1x1 透明 PNG，界面顶多是"这里没图"，不会花掉。
            self.send_response(200)
            self.send_header('Content-Type', 'image/png')
            self.send_header('Content-Length', str(len(_BLANK_PNG)))
            self.send_header('Cache-Control', 'no-store')
            self.end_headers()
            self.wfile.write(_BLANK_PNG)

    def _h_media_prefix(self, path):
        name = os.path.basename(urllib.parse.unquote(path))
        if not re.match(r'^[\w.\-]+\.(png|jpe?g|webp|gif|mp4|webm|mov|mkv)$', name, re.I):
            return self._json({"error": "bad file"}, 400)
        self._serve_file(os.path.join(MEDIA_DIR, name))

    def _h_models_prefix(self, path):
        # 3D 模型（GLB/VRM）：只按文件名取，禁止目录穿越
        name = os.path.basename(urllib.parse.unquote(path))
        if not re.match(r'^[\w.\-]+\.(glb|gltf|vrm|bin)$', name, re.I):
            return self._json({"error": "bad file"}, 400)
        self._serve_file(os.path.join(DATA_DIR, 'models', name), cache="public, max-age=3600")

    def _h_vendor_prefix(self, path):
        # 前端依赖（three.js 等）：限制在 APP_DIR/vendor 之内
        rel = urllib.parse.unquote(path[len('/vendor/'):]).lstrip('/')
        base = os.path.normpath(os.path.join(APP_DIR, 'vendor'))
        full = os.path.normpath(os.path.join(base, rel)) if rel else base
        if full != base and not full.startswith(base + os.sep):
            return self._json({"error": "bad path"}, 400)
        self._serve_file(full, cache="public, max-age=3600")

    def _h_haloflux_prefix(self, path):
        # 背景视觉层静态文件（lab.html + 音乐）。只允许读 HALO_DIR 里的东西。
        if not HALO_OK:
            return self._json({"error": "haloflux not installed"}, 404)
        rel = urllib.parse.unquote(path[len('/haloflux/'):]).lstrip('/')
        base = os.path.normpath(HALO_DIR)
        full = os.path.normpath(os.path.join(base, rel)) if rel else base
        if full != base and not full.startswith(base + os.sep):
            return self._json({"error": "bad path"}, 400)
        if os.path.isdir(full):
            full = os.path.join(full, "lab.html")
        self._serve_file(full, cache="public, max-age=3600")

    def _h_api_auth_session(self, path):
        q = urllib.parse.urlparse(self.path).query
        tok = urllib.parse.parse_qs(q).get("token", [""])[0]
        u = _auth_by_token(tok)
        if not u:
            self._json({"ok": False, "error": "未登录或登录已过期"})
        else:
            self._json({"ok": True, "user": _auth_public(u)})

    def _h_api_auth_auto(self, path):
        # 本机免登录：机器指纹 + 系统账号都对得上就直接发 token
        u, why = _trust_check()
        if not u:
            self._json({"ok": False, "reason": why})
        else:
            db = _auth_users()
            u["last_login"] = time.time()
            db["users"][u["uid"]] = u
            _auth_save(AUTH_FILE, db)
            tok, exp = _auth_issue_token(u, 30)
            logging.info("[登录] 本机免登录直接进入：%s（系统账号 %s）",
                         u.get("name"), _os_user() or "?")
            self._json({"ok": True, "token": tok, "expires": exp,
                        "user": _auth_public(u), "trusted": True})

    def _h_api_lock_state(self, path):
        d = _pattern_load()
        with _LOCK_LOCK:
            if not _LOCK.get("init"):
                _LOCK["init"] = True
                _LOCK["locked"] = bool(d.get("enabled"))
            locked = bool(_LOCK["locked"])
        self._json({"ok": True,
                    "enabled": bool(d.get("enabled")),
                    "has_pattern": bool(d.get("hash")),
                    "locked": locked and bool(d.get("hash")),
                    "idle_lock_min": int(d.get("idle_lock_min") or 5)})

    def _h_api_face_cam_poll(self, path):
        if face_auth is None or face_cam is None:
            self._json({"ok": False, "error": "人脸模块未加载"})
            return
        with _FACE_SESS_LOCK:
            mode = _FACE_SESS["mode"]
            state = _FACE_SESS["state"]
            uid = _FACE_SESS["uid"]
            started = _FACE_SESS["started"]
            shots = list(_FACE_SESS["shots"])
            tries = int(_FACE_SESS["tries"])
            live = dict(_FACE_SESS.get("live") or {})
        if state == "idle":
            self._json({"ok": True, "state": "idle"})
            return
        if state in ("done", "error"):
            with _FACE_SESS_LOCK:
                out = {"ok": True, "state": _FACE_SESS["state"],
                       "msg": _FACE_SESS["msg"], "result": _FACE_SESS["result"]}
            self._json(out)
            return
        if time.time() - started > 90:
            face_cam.cam.close()
            with _FACE_SESS_LOCK:
                _FACE_SESS.update({"state": "error", "msg": "太久没识别到，已自动关闭摄像头"})
            self._json({"ok": True, "state": "error", "msg": "太久没识别到，已自动关闭摄像头"})
            return
        frame = face_cam.cam.grab()
        preview = face_cam.cam.preview() if frame is not None else ""
        if frame is None:
            self._json({"ok": True, "state": "waiting", "msg": "摄像头还没出画面…",
                        "preview": preview})
            return
        f, info = face_auth.embed_frame(frame)
        if f is None:
            self._json({"ok": True, "state": "scanning", "msg": str(info), "preview": preview})
            return
        # 每一帧都推进活体挑战：有脸就开始攒基准/记录转头幅度
        live_ok, live_msg, live = _face_live_step(live, info)
        with _FACE_SESS_LOCK:
            _FACE_SESS["live"] = live
        if mode == "login":
            known = _face_all()
            if not known:
                face_cam.cam.close()
                with _FACE_SESS_LOCK:
                    _FACE_SESS.update({"state": "error", "msg": "本机还没有录入过人脸"})
                self._json({"ok": True, "state": "error", "msg": "本机还没有录入过人脸",
                            "preview": preview})
                return
            best_uid, best_score = None, 0.0
            for k_uid, feat in known:
                sc = face_auth.similarity(f, feat)
                if sc > best_score:
                    best_uid, best_score = k_uid, sc
            if best_uid and best_score >= face_auth.MATCH_THRESHOLD:
                # 认出来了不等于本人站在镜头前：先过活体挑战（要求真的转一下头），
                # 一张打印照片或屏幕截图在这里会被卡住。
                if not live_ok:
                    self._json({"ok": True, "state": "scanning", "msg": live_msg,
                                "score": round(best_score, 3), "liveness": False,
                                "preview": preview})
                    return
                db = _auth_users()
                user = (db.get("users") or {}).get(best_uid)
                if not user:
                    face_cam.cam.close()
                    with _FACE_SESS_LOCK:
                        _FACE_SESS.update({"state": "error", "msg": "这个账号已不存在"})
                    self._json({"ok": True, "state": "error", "msg": "这个账号已不存在",
                                "preview": preview})
                    return
                user["last_login"] = time.time()
                db["users"][best_uid] = user
                _auth_save(AUTH_FILE, db)
                tok, exp = _auth_issue_token(user, 30)
                face_cam.cam.close()
                with _FACE_SESS_LOCK:
                    _FACE_SESS.update({
                        "state": "done", "msg": "识别成功",
                        "result": {"token": tok, "expires": exp,
                                   "user": _auth_public(user),
                                   "score": round(best_score, 3)}})
                logging.info("[人脸] %s 刷脸登录成功（相似度 %.3f）", user.get("name"), best_score)
                self._json({"ok": True, "state": "done", "msg": "识别成功",
                            "result": {"token": tok, "expires": exp,
                                       "user": _auth_public(user),
                                       "score": round(best_score, 3)},
                            "preview": preview})
                return
            tries += 1
            with _FACE_SESS_LOCK:
                _FACE_SESS["tries"] = tries
            self._json({"ok": True, "state": "scanning",
                        "msg": "没认出来，正对镜头再试（相似度 %.2f）" % best_score,
                        "score": round(best_score, 3), "preview": preview})
            return
        # 录入：攒够 5 帧取平均
        shots.append(f.tolist() if hasattr(f, "tolist") else f)
        with _FACE_SESS_LOCK:
            _FACE_SESS["shots"] = shots
        if len(shots) < 5:
            self._json({"ok": True, "state": "scanning",
                        "msg": "还要 %d 帧，保持不动…" % (5 - len(shots)),
                        "progress": len(shots), "preview": preview})
            return
        try:
            import numpy as _np
            avg = face_auth.average([_np.asarray(x, dtype=_np.float32).reshape(1, -1)
                                     for x in shots])
            _face_save(uid, avg)
        except Exception as e:
            face_cam.cam.close()
            with _FACE_SESS_LOCK:
                _FACE_SESS.update({"state": "error", "msg": "保存失败: %s" % e})
            self._json({"ok": True, "state": "error", "msg": "保存失败: %s" % e})
            return
        face_cam.cam.close()
        with _FACE_SESS_LOCK:
            _FACE_SESS.update({"state": "done", "msg": "录入成功",
                               "result": {"enrolled": True}})
        logging.info("[人脸] 录入完成（5 帧）")
        self._json({"ok": True, "state": "done", "msg": "录入成功",
                    "result": {"enrolled": True}, "preview": preview})

    def _h_api_face_status(self, path):
        q = urllib.parse.urlparse(self.path).query
        tok = urllib.parse.parse_qs(q).get("token", [""])[0]
        u = _auth_by_token(tok)
        st = face_auth.status() if face_auth is not None else {"available": False, "ready": False,
                                                              "error": "人脸模块未加载"}
        enrolled = _face_has(u["uid"]) if u else False
        _allowed = _face_allowed()
        self._json({"ok": True,
                    "available": bool(st.get("available")) and _allowed,
                    "bound": _allowed,
                    "ready": st.get("ready"),
                    "error": st.get("error") or "",
                    "enrolled": enrolled,
                    "registered": len(_face_all()),
                    "threshold": getattr(face_auth, "MATCH_THRESHOLD", 0.42) if face_auth else 0})

    def _h_api_auth_state(self, path):
        db = _auth_users()
        t = _trust_load()
        u, why = _trust_check()
        self._json({"ok": True,
                    "needs_setup": len(db.get("users") or {}) == 0,
                    "user_count": len(db.get("users") or {}),
                    "trust": {"enabled": bool(t.get("enabled")),
                              "valid": bool(u),
                              "reason": why,
                              "owner": t.get("name") or "",
                              "os_user": _os_user()}})

    def _h_api_cockpit(self, path):
        # 驾驶舱数据源：模型 + 显卡 + CPU + 内存，全部是本机的真实读数
        self._json(cockpit_snapshot())

    def _h_api_status(self, path):
        self._json(server_manager.status())

    def _h_api_image_status(self, path):
        # 前端轮询这个接口（GET），不要放到 do_POST 里
        if image_service is None:
            self._json({"ok": False, "configured": False, "running": False,
                        "models": [], "error": "画图模块未加载"})
        else:
            st = image_service.status()
            if not isinstance(st, dict):
                st = {"ok": False, "error": "status() 返回了非 dict"}
            st["ok"] = True
            port = st.get("port")
            st["url"] = f"http://127.0.0.1:{port}" if port else ""
            self._json(st)

    def _h_api_models(self, path):
        items = []
        cur_path = str(CFG.get("model_file") or "")
        cur = os.path.basename(cur_path)
        cur_key = os.path.normcase(os.path.abspath(cur_path)) if cur_path else ""
        seen = set()

        # 先定「当前到底走哪条路」：云端开着就走云端，本地模型一律不算当前。
        # 顺序必须在建列表之前 —— 否则本地项会按 cur_key 打勾、云端项按 enabled 打勾，
        # 两条同时成立 → 列表里出现两个 ✓（之前就是这个 bug）。
        cloud_on, cloud_name, cloud_model, cloud_prov = False, "", "", None
        if cloud_api is not None:
            try:
                _cd = cloud_api.load()
                _pid = _cd["active"].get("provider") or ""
                _cp = cloud_api.get_provider(_pid)
                if _cp is not None:
                    cloud_prov = _cp
                    cloud_on = bool(_cd["active"].get("enabled"))
                    cloud_name = _cp.get("name") or _pid
                    cloud_model = _cd["active"].get("model") or ""
            except Exception as e:
                logging.error("读取云端模型失败: %s", e)
        local_active = not cloud_on   # 云端开着时本地项一律不打勾

        def _size_text(nbytes):
            try:
                gb = float(nbytes) / (1024 ** 3)
                return ("%.1f GB" % gb) if gb >= 1 else ("%d MB" % max(1, int(gb * 1024)))
            except Exception:
                return ""

        # 1) 历史 profile（文件已消失的直接跳过 —— 消失的模型不再出现在列表里）
        try:
            names = sorted(x for x in os.listdir(DATA_DIR)
                           if x.startswith("profile_") and x.endswith(".json"))
        except Exception:
            names = []
        for fn in names:
            fp = os.path.join(DATA_DIR, fn)
            try:
                with open(fp, encoding="utf-8") as f:
                    d = json.load(f)
            except Exception:
                continue
            mf = d.get("model_file") or ""
            if not (os.path.isfile(mf) and mf.lower().endswith(".gguf")):
                continue
            k = os.path.normcase(os.path.abspath(mf))
            if k in seen:
                continue
            seen.add(k)
            try:
                st = os.stat(mf)
            except OSError:
                continue
            items.append({
                "id": fn,
                "label": d.get("label") or pretty_model_label(os.path.basename(mf)),
                "desc": d.get("desc") or _size_text(st.st_size),
                "model": os.path.basename(mf),
                "ctx": d.get("ctx_size"),
                "extra": " ".join(d.get("extra_args") or []),
                "active": local_active and (k == cur_key),
                "src": "profile",
            })

        # 2) 自动扫描：目录里每个 gguf 都是一条可切换项，不依赖任何配置文件
        scanned = scan_gguf_models(CFG.get("server_exe"))
        for m in scanned:
            k = os.path.normcase(os.path.abspath(m["path"]))
            if k in seen:
                continue
            seen.add(k)
            items.append({
                "id": "auto:" + m["path"],
                "label": pretty_model_label(m["name"]),
                "desc": "自动发现 · " + _size_text(m["size"]),
                "model": m["name"],
                "ctx": CFG.get("ctx_size"),
                "extra": "",
                "active": local_active and (k == cur_key),
                "src": "auto",
            })

        # 3) 云端模型：联网时可用，和本地模型混在同一个列表里，用 cloud: 前缀区分
        if cloud_prov is not None:
            try:
                for _m in (cloud_prov.get("models") or []):
                    items.append({
                        "id": "cloud:" + cloud_prov.get("id") + ":" + _m,
                        "label": str(_m),
                        "desc": ("当前在用 · " if (cloud_on and _m == cloud_model) else "") + "云端 · " + cloud_name,
                        "model": str(_m),
                        "ctx": None,
                        "extra": (cloud_prov.get("protocol") or "openai"),
                        "active": cloud_on and _m == cloud_model,
                        "src": "cloud",
                    })
            except Exception as e:
                logging.error("列出云端模型失败: %s", e)

        # 当前模型若已经不在目录里（被删/被移走），前端要能标出来
        self._json({
            "ok": True,
            "models": items,
            "current": cur,
            "current_exists": bool(cur_key and cur_key in seen),
            "dir": models_dir_of(CFG.get("server_exe")),
            "scanned": len(scanned),
            "cloud_enabled": cloud_on,
            "cloud_name": cloud_name,
        })

    def _h_api_cloud_state(self, path):
        if cloud_api is None:
            return self._json({"ok": False, "error": "云端模块未加载",
                               "enabled": False, "providers": [], "presets": []})
        self._json(cloud_api.state_full())

    def _h_api_cloud_ping(self, path):
        if cloud_api is None:
            return self._json({"ok": False, "error": "云端模块未加载"})
        self._json(cloud_api.ping())

    def _h_api_kb_list(self, path):
        self._json({"ok": True, "docs": (kb_service.list() if kb_service else [])})

    def _h_api_logs(self, path):
        _q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        _src = (_q.get('src') or ['server'])[0]
        try:
            _tail = int((_q.get('tail') or ['400'])[0])
        except Exception:
            _tail = 400
        self._json(_logs_tail(_src, _tail))

    def _h_api_perf(self, path):
        self._json(_perf_info())

    def _h_api_meta(self, path):
        _mp = _llama_props()
        self._json({
            "model": {"path": _mp.get("model_path") or CFG.get("model_file") or "",
                      "harmony": bool(_mp.get("harmony")),
                      "native_tools": bool(_mp.get("native_tools")),
                      "ok": bool(_mp.get("ok"))},
            "vision": vision_manager.status(),
            "mmproj_on_main": bool(CFG.get("mmproj_on_main")),
            "sd": {"url": CFG.get("sd_url"), **media_service.sd_info()},
            "comfy": {"url": CFG.get("comfy_url")},
            "train": train_service.status(),
            "lora_mounted": bool(CFG.get("lora_path")),
            "data_dir": DATA_DIR,
        })

    def _h_api_config(self, path):
        self._json(CFG)

    def _h_api_train_status(self, path):
        self._json(train_service.status())

    def _h_api_train_log(self, path):
        st = train_service.status()
        self._json({"log": st["log_tail"], "running": st["running"]})

    def _h_api_comfy_poll_prefix(self, path):
        pid = path.rsplit('/', 1)[-1]
        self._json(media_service.comfy_poll(pid))

    def _h_api_comfy_workflow_prefix(self, path):
        kind = path.rsplit('/', 1)[-1]
        if kind in ('t2v', 'i2v'):
            self._json({"workflow": media_service.load_workflow(kind)})
        else:
            self._json({"error": "bad kind"}, 400)

    def _origin_ok(self):
        """防 CSRF：本 API 无鉴权，任意网页都能用 text/plain 的简单请求打到 127.0.0.1。
        只接受同源/无 Origin 的请求，并要求 JSON Content-Type（跨源会触发预检而被浏览器拦下）。"""
        org = self.headers.get('Origin')
        if org:
            allowed = set()
            host = CFG.get('host', '127.0.0.1')
            for h in (host, '127.0.0.1', 'localhost'):
                allowed.add(f'http://{h}:{CFG.get("ui_port", 8081)}')
                allowed.add(f'http://{h}:{CFG.get("port", 8080)}')
            if org not in allowed:
                return False
        ctype = (self.headers.get('Content-Type') or '').split(';')[0].strip().lower()
        if ctype and ctype != 'application/json':
            # 视频上传走二进制流，只对这一个路径放行 octet-stream。
            # 跨源发 octet-stream 不属于简单请求，浏览器会先预检，CSRF 防线没破。
            if not (ctype == 'application/octet-stream'
                    and urllib.parse.urlparse(self.path).path == '/api/media/upload_raw'):
                return False
        return True

    def _host_ok(self):
        """防 DNS 重绑定：攻击者能让自己的域名解析到 127.0.0.1，Origin 检查就失效了，
        但浏览器发来的 Host 头仍然写着他的域名。这里只认回环名 + 本机端口。"""
        raw = (self.headers.get('Host') or '').strip().lower()
        if not raw:
            return True  # HTTP/1.0 客户端可能不带 Host
        host, _, port = raw.partition(':')
        if host.strip('[]') not in ('127.0.0.1', 'localhost', '::1'):
            return False
        if port and port not in (str(CFG.get('ui_port', 8081)), str(CFG.get('port', 8080))):
            return False
        return True

    def _token_required(self, path):
        """破坏性端点逐个校验登录态；只读/页面/静态资源不在此列。"""
        for p in ('/api/agent/', '/api/plugins/run', '/api/restart', '/api/model',
                  '/api/config', '/api/file/', '/api/screen/', '/api/kb/',
                  '/api/cloud/provider/', '/api/face/'):
            if path == p or path.startswith(p):
                return True
        return False

    def _req_token(self, d=None):
        """找出这次请求的 token：header（前端统一注入）优先，其次 body/query（老调用）。
        body 里的 token 只能在已经读完 body 之后用，所以门禁那一步只认 header 与 query。"""
        tok = (self.headers.get('X-ZX-Token') or '').strip()
        if not tok and isinstance(d, dict):
            tok = str(d.get('token') or '').strip()
        if not tok:
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            tok = (qs.get('token') or [''])[0].strip()
        return tok

    def _token_ok(self):
        """校验登录 token：header 优先，其次 ?token=。不读 body，避免把请求体吃掉。"""
        tok = (self.headers.get('X-ZX-Token') or '').strip()
        if not tok:
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            tok = (qs.get('token') or [''])[0].strip()
        if tok:
            try:
                if _auth_by_token(tok):
                    return True
            except Exception:
                logging.error('token 校验崩溃: ' + traceback.format_exc())
        # 一个账号都没有时放行，否则首次启动会把自己锁在门外
        try:
            if not _auth_users().get('users'):
                return True
        except Exception:
            pass
        return False

    def do_POST(self):
        try:
            return self._do_post_impl()
        except Exception:
            logging.error('do_POST 未捕获: ' + traceback.format_exc())
            try:
                self._json({'error': 'internal error', 'detail': 'see llama_server.log'}, 500)
            except Exception:
                pass
    def _do_post_impl(self):
        path = urllib.parse.urlparse(self.path).path
        try:
            ok_origin = self._origin_ok()
        except Exception:
            logging.error('_origin_ok 崩溃: ' + traceback.format_exc())
            raise
        if not ok_origin:
            return self._json({"error": "cross-origin request rejected"}, 403)
        if not self._host_ok():
            logging.warning('拒绝非回环 Host 的请求: ' + str(self.headers.get('Host')))
            return self._json({"error": "bad host"}, 403)
        if self._token_required(path) and not self._token_ok():
            logging.warning('拒绝无 token 的破坏性请求: ' + path)
            return self._json({"ok": False, "need_auth": True,
                               "error": "需要登录后才能执行这个操作"}, 401)
        try:
            # 插件子系统：工具执行（/api/plugins/run）和开关都是 POST，必须在这里先分流，
            # 否则会一路落到最后的 404。handle() 返回 True 表示它已经写出响应。
            if (path.startswith('/api/plugins') or path.startswith('/plugins/')) and zx_plugins is not None:
                if zx_plugins.handle(self, path):
                    return
            if path == '/api/cloud/provider/save':
                if cloud_api is None:
                    return self._json({"ok": False, "error": "云端模块未加载"}, 503)
                d = self._read_json() or {}
                name = str(d.get("name") or "").strip()
                base = str(d.get("base_url") or "").strip()
                if not name:
                    return self._json({"ok": False, "error": "起个名字吧"}, 400)
                if not re.match(r'^https?://', base):
                    return self._json({"ok": False, "error": "地址要以 http(s):// 开头"}, 400)
                try:
                    p = cloud_api.upsert_provider(
                        str(d.get("id") or ""), name,
                        str(d.get("protocol") or "openai"), base,
                        str(d.get("api_key") or ""), d.get("models"),
                        key_keep=bool(d.get("key_keep")))
                except Exception as e:
                    logging.error("保存云端服务失败: %s", traceback.format_exc())
                    return self._json({"ok": False, "error": str(e)[:200]}, 500)
                return self._json({"ok": True, "provider": cloud_api.public(p)})
            if path == '/api/cloud/provider/delete':
                if cloud_api is None:
                    return self._json({"ok": False, "error": "云端模块未加载"}, 503)
                d = self._read_json() or {}
                ok = cloud_api.delete_provider(str(d.get("id") or ""))
                return self._json({"ok": ok})
            if path == '/api/cloud/ping':
                if cloud_api is None:
                    return self._json({"ok": False, "error": "云端模块未加载"}, 503)
                d = self._read_json() or {}
                return self._json(cloud_api.ping(str(d.get("provider") or "") or None))
            if path == '/api/cloud/models':
                if cloud_api is None:
                    return self._json({"ok": False, "error": "云端模块未加载"}, 503)
                d = self._read_json() or {}
                pid = str(d.get("id") or "")
                if pid:
                    p = cloud_api.get_provider(pid)
                    if p is None:
                        return self._json({"ok": False, "error": "服务不存在"}, 404)
                    base, key, proto = p.get("base_url"), p.get("api_key"), p.get("protocol")
                else:
                    base, key = str(d.get("base_url") or ""), str(d.get("api_key") or "")
                    proto = str(d.get("protocol") or "openai")
                    if not re.match(r'^https?://', base):
                        return self._json({"ok": False, "error": "地址要以 http(s):// 开头"}, 400)
                names, err = cloud_api.fetch_models(base, key, proto)
                if pid and names:
                    try:
                        cloud_api.upsert_provider(pid, None, proto, base, None,
                                                  models=names, key_keep=True)
                    except Exception:
                        pass
                return self._json({"ok": bool(names), "models": names, "error": err or ""})
            if path == '/api/cloud/activate':
                if cloud_api is None:
                    return self._json({"ok": False, "error": "云端模块未加载"}, 503)
                d = self._read_json() or {}
                pid = str(d.get("id") or "")
                p = cloud_api.activate(pid, d.get("model"), d.get("enabled"))
                if p is None:
                    # 空 id = 关掉云端，回到本地模型
                    _cloud_deactivate()
                    return self._json({"ok": True, "enabled": False})
                en = cloud_api.load()["active"].get("enabled")
                logging.info("[云端] 切换到 %s / %s（enabled=%s）",
                             p.get("name"), (d.get("model") or ""), en)
                return self._json({"ok": True, "enabled": bool(en),
                                   "provider": p.get("id"),
                                   "model": cloud_api.load()["active"].get("model")})
            if path == '/api/cloud/chat':
                # 云端对话代理：密钥留在服务端，前端只发 OpenAI 形状的请求体。
                # 流式按 SSE 原样（Anthropic 已转换）吐回去，前端解析代码不用改。
                if cloud_api is None:
                    return self._json({"ok": False, "error": "云端模块未加载"}, 503)
                d = self._read_json() or {}
                if not isinstance(d, dict):
                    return self._json({"ok": False, "error": "bad body"}, 400)
                p, model, err = cloud_api.active_pair(str(d.get("provider") or "") or None,
                                                      str(d.get("model") or "") or None)
                if p is None:
                    return self._json({"ok": False, "error": err or "云端未启用"}, 400)
                stream = bool(d.get("stream", True))
                if not stream:
                    data, e2 = cloud_api.chat_once(p, model, d, timeout=300)
                    if e2:
                        return self._json({"ok": False, "error": e2}, 502)
                    if isinstance(data, dict):
                        data["ok"] = True
                    return self._json(data)
                return self._stream_cloud(p, model, d)
            if path == '/api/restart':
                ok = server_manager.restart_server()
                return self._json({"ok": ok})
            if path == '/api/auth/register':
                d = self._read_json() or {}
                name = str(d.get("username") or "").strip()
                pwd = str(d.get("password") or "")
                if not re.fullmatch(r"[\w\u4e00-\u9fa5.\-]{2,24}", name):
                    return self._json({"ok": False, "error": "用户名 2-24 位，只能用中英文、数字、. _ -"}, 400)
                if len(pwd) < 6:
                    return self._json({"ok": False, "error": "密码至少 6 位"}, 400)
                if _auth_find(name):
                    return self._json({"ok": False, "error": "这个用户名已经有人用了"}, 400)
                salt, h = _hash_pwd(pwd)
                uid = "u_" + uuid.uuid4().hex[:12]
                db = _auth_users()
                db["users"][uid] = {
                    "uid": uid, "name": name, "salt": salt, "hash": h,
                    "created": time.time(), "last_login": time.time(),
                }
                _auth_save(AUTH_FILE, db)
                u = db["users"][uid]
                _trust_autofill(u)
                tok, exp = _auth_issue_token(u, 30)
                logging.info("[登录] 新建账号 %s", name)
                return self._json({"ok": True, "token": tok, "expires": exp,
                                   "user": _auth_public(u)})
            if path == '/api/auth/login':
                d = self._read_json() or {}
                name = str(d.get("username") or "").strip()
                pwd = str(d.get("password") or "")
                remember = bool(d.get("remember", True))
                u = _auth_find(name)
                if not u or not _verify_pwd(pwd, u.get("salt"), u.get("hash")):
                    return self._json({"ok": False, "error": "用户名或密码不对"}, 401)
                db = _auth_users()
                u["last_login"] = time.time()
                db["users"][u["uid"]] = u
                _auth_save(AUTH_FILE, db)
                _trust_autofill(u)
                _lock_clear()
                tok, exp = _auth_issue_token(u, 30 if remember else 1)
                logging.info("[登录] %s 登录成功", name)
                return self._json({"ok": True, "token": tok, "expires": exp,
                                   "user": _auth_public(u)})
            if path == '/api/auth/logout':
                d = self._read_json() or {}
                tok = str(d.get("token") or "")
                u = _auth_by_token(tok)
                with _AUTH_LOCK:
                    _AUTH_TOKENS.pop(tok, None)
                # 退出登录视为"换人了"：撤掉本机免登录，
                # 下次用密码/人脸登录时会重新把那个人登记成主人。
                try:
                    if u:
                        db = _auth_users()
                        t = db.get("trust")
                        if isinstance(t, dict) and t.get("uid") == u.get("uid"):
                            db.pop("trust", None)
                            _auth_save(AUTH_FILE, db)
                            logging.info("[登录] %s 退出，已撤销本机免登录", u.get("name"))
                except Exception:
                    pass
                return self._json({"ok": True})
            if path == '/api/auth/trust':
                # 开/关"本机免登录"。开启时把当前登录账号登记为这台电脑的主人。
                d = self._read_json() or {}
                u = _auth_by_token(str(d.get("token") or ""))
                if not u:
                    return self._json({"ok": False, "error": "登录已过期，请重新登录"}, 401)
                on = bool(d.get("enabled", True))
                if on:
                    _trust_setup(u, True)
                else:
                    db = _auth_users()
                    t = db.get("trust")
                    if isinstance(t, dict):
                        t["enabled"] = False
                        db["trust"] = t
                        _auth_save(AUTH_FILE, db)
                logging.info("[登录] 本机免登录 %s（%s）", "开启" if on else "关闭",
                             u.get("name"))
                return self._json({"ok": True, "enabled": on,
                                   "os_user": _os_user()})
            if path == '/api/lock/set':
                dd = self._read_json() or {}
                u = _auth_by_token(str(dd.get("token") or ""))
                if not u:
                    return self._json({"ok": False, "error": "登录已过期，请重新登录"}, 401)
                seq = _pattern_norm(dd.get("pattern"))
                if len(seq) < 4:
                    return self._json({"ok": False, "error": "至少连 4 个点"}, 400)
                salt, h = _hash_pwd("-".join(str(x) for x in seq))
                d = _pattern_load()
                d.update({"salt": salt, "hash": h, "enabled": True,
                          "updated": time.time(),
                          "idle_lock_min": int(dd.get("idle_lock_min") or d.get("idle_lock_min") or 5)})
                _pattern_save(d)
                with _LOCK_LOCK:
                    _LOCK["locked"] = False
                    _LOCK["init"] = True
                logging.info("[锁] %s 设置了图案锁", u.get("name"))
                return self._json({"ok": True})
            if path == '/api/lock/verify':
                dd = self._read_json() or {}
                d = _pattern_load()
                if not d.get("hash"):
                    return self._json({"ok": False, "error": "还没有设置图案"}, 400)
                seq = _pattern_norm(dd.get("pattern"))
                if not _verify_pwd("-".join(str(x) for x in seq), d.get("salt"), d.get("hash")):
                    return self._json({"ok": False, "error": "图案不对"}, 401)
                with _LOCK_LOCK:
                    _LOCK["locked"] = False
                return self._json({"ok": True})
            if path == '/api/lock/toggle':
                dd = self._read_json() or {}
                u = _auth_by_token(str(dd.get("token") or ""))
                if not u:
                    return self._json({"ok": False, "error": "登录已过期"}, 401)
                d = _pattern_load()
                en = bool(dd.get("enabled"))
                if en and not d.get("hash"):
                    return self._json({"ok": False, "error": "先设置一个图案"}, 400)
                d["enabled"] = en
                _pattern_save(d)
                with _LOCK_LOCK:
                    _LOCK["locked"] = en
                    _LOCK["init"] = True
                return self._json({"ok": True, "enabled": en})
            if path == '/api/lock/lock':
                dd = self._read_json() or {}
                u = _auth_by_token(str(dd.get("token") or ""))
                if not u:
                    return self._json({"ok": False, "error": "登录已过期"}, 401)
                d = _pattern_load()
                if not d.get("hash"):
                    return self._json({"ok": False, "error": "还没有设置图案"}, 400)
                with _LOCK_LOCK:
                    _LOCK["locked"] = True
                return self._json({"ok": True})
            if path == '/api/lock/remove':
                dd = self._read_json() or {}
                u = _auth_by_token(str(dd.get("token") or ""))
                if not u:
                    return self._json({"ok": False, "error": "登录已过期"}, 401)
                try:
                    if os.path.exists(PATTERN_FILE):
                        os.remove(PATTERN_FILE)
                except Exception as e:
                    return self._json({"ok": False, "error": str(e)}, 500)
                with _LOCK_LOCK:
                    _LOCK["locked"] = False
                    _LOCK["init"] = True
                return self._json({"ok": True})
            if path == '/api/face/enroll':
                if face_auth is None:
                    return self._json({"ok": False, "error": "人脸模块未加载"}, 503)
                d = self._read_json() or {}
                u = _auth_by_token(self._req_token(d))
                if not u:
                    return self._json({"ok": False, "error": "登录已过期，请重新登录"}, 401)
                imgs = d.get("images") or []
                if not isinstance(imgs, list) or not imgs:
                    return self._json({"ok": False, "error": "没有收到画面"}, 400)
                if len(imgs) >= 2 and len({str(x)[:8192] for x in imgs}) < 2:
                    return self._json({"ok": False,
                                       "error": "这几帧完全一样，像是同一张静态图；请对着镜头重新录入"}, 400)
                feats, errs = [], []
                for one in imgs[:6]:
                    f, info = face_auth.embed(one)
                    if f is None:
                        errs.append(str(info))
                    else:
                        feats.append(f)
                if len(feats) < 2:
                    return self._json({"ok": False,
                                       "error": "有效画面不足，请正对镜头、光线亮一点再试一次",
                                       "detail": errs[:3]}, 400)
                feat = face_auth.average(feats)
                _face_save(u["uid"], feat)
                logging.info("[人脸] %s 录入完成（%d 帧）", u.get("name"), len(feats))
                return self._json({"ok": True, "frames": len(feats)})
            if path == '/api/face/cam/start':
                if face_auth is None or face_cam is None:
                    return self._json({"ok": False, "error": "人脸模块未加载"}, 503)
                d = self._read_json() or {}
                mode = str(d.get("mode") or "login")
                if mode not in ("login", "enroll"):
                    return self._json({"ok": False, "error": "mode 只能是 login / enroll"}, 400)
                uid = ""
                if mode == "enroll":
                    u = _auth_by_token(self._req_token(d))
                    if not u:
                        return self._json({"ok": False, "error": "登录已过期，请重新登录"}, 401)
                    uid = u["uid"]
                if not _face_allowed():
                    return self._json({"ok": False,
                                       "error": "这台电脑没有启用面部登录（换机后自动失效）"}, 503)
                if not face_auth.status().get("ready"):
                    return self._json({"ok": False,
                                       "error": face_auth.status().get("error") or "人脸模型不可用"}, 503)
                if not face_cam.cam.open():
                    return self._json({"ok": False, "error": face_cam.cam.err or "打不开摄像头"}, 503)
                with _FACE_SESS_LOCK:
                    _FACE_SESS.update({"mode": mode, "state": "scanning", "msg": "请正对镜头",
                                       "shots": [], "tries": 0, "result": None, "live": {},
                                       "uid": uid, "started": time.time()})
                return self._json({"ok": True, "mode": mode})
            if path == '/api/face/cam/stop':
                if face_cam is not None:
                    face_cam.cam.close()
                with _FACE_SESS_LOCK:
                    _FACE_SESS.update({"state": "idle", "msg": "", "shots": [], "result": None,
                                       "live": {}})
                return self._json({"ok": True})
            if path == '/api/face/login':
                # 只靠一张图登入无法证明"本人站在镜头前"，举着照片就能过。
                # 默认关闭，需要的话在 config.json 里显式打开 face_photo_login。
                if not CFG.get("face_photo_login"):
                    return self._json({
                        "ok": False,
                        "error": "照片登录已默认关闭（照片无法证明是本人）；请用摄像头刷脸登录"}, 403)
                if face_auth is None:
                    return self._json({"ok": False, "error": "人脸模块未加载"}, 503)
                d = self._read_json() or {}
                f, info = face_auth.embed(d.get("image"))
                if f is None:
                    return self._json({"ok": False, "error": str(info)}, 400)
                known = _face_all()
                if not known:
                    return self._json({"ok": False, "error": "本机还没有录入过人脸"}, 400)
                best_uid, best_score = None, 0.0
                for uid, feat in known:
                    sc = face_auth.similarity(f, feat)
                    if sc > best_score:
                        best_uid, best_score = uid, sc
                if not best_uid or best_score < face_auth.MATCH_THRESHOLD:
                    return self._json({"ok": False, "error": "没认出来，换个角度或调整光线",
                                       "score": round(best_score, 3)}, 401)
                db = _auth_users()
                user = (db.get("users") or {}).get(best_uid)
                if not user:
                    return self._json({"ok": False, "error": "这个账号已不存在"}, 404)
                user["last_login"] = time.time()
                db["users"][best_uid] = user
                _auth_save(AUTH_FILE, db)
                _trust_autofill(user)
                _lock_clear()
                tok, exp = _auth_issue_token(user, 30)
                logging.info("[人脸] %s 刷脸登录成功（相似度 %.3f）", user.get("name"), best_score)
                return self._json({"ok": True, "token": tok, "expires": exp,
                                   "user": _auth_public(user),
                                   "score": round(best_score, 3)})
            if path == '/api/face/remove':
                d = self._read_json() or {}
                u = _auth_by_token(self._req_token(d))
                if not u:
                    return self._json({"ok": False, "error": "登录已过期"}, 401)
                try:
                    if os.path.exists(_face_path(u["uid"])):
                        os.remove(_face_path(u["uid"]))
                except Exception as e:
                    return self._json({"ok": False, "error": str(e)}, 500)
                return self._json({"ok": True})
            if path == '/api/touch':
                # 前端发消息 / 收到回答时打一下，告诉后端"我在用，别卸"
                server_manager.touch()
                return self._json({"ok": True})
            if path == '/api/winmode':
                # 无边框窗口开关：写进 client_config.json，下次启动才生效
                # （前端 settings 存在 localStorage，Python 读不到，只能单独落盘）
                d = self._read_json() or {}
                CFG["frameless"] = d.get("frameless", True) is not False
                try:
                    with open(CONFIG_FILE, "w", encoding="utf-8") as f:
                        json.dump(CFG, f, ensure_ascii=False, indent=2)
                except Exception as e:
                    logging.error(f"保存窗口模式失败: {e}")
                return self._json({"ok": True, "frameless": CFG["frameless"]})
            if path == '/api/model/unload':
                # 手动"释放显存"：立即停模型（外部拉起的也停）
                server_manager.unload_model("manual")
                return self._json({"ok": True, "running": server_manager.is_port_open()})
            if path == '/api/model/load':
                threading.Thread(target=server_manager.start_server, daemon=True).start()
                return self._json({"ok": True})
            if path == '/api/models/switch':
                d = self._read_json()
                name = str(d.get("id") or "")
                newcfg = {}
                if name.startswith("cloud:"):
                    # 切到云端模型：不碰本地 llama-server，只改"用谁聊天"的选择
                    if cloud_api is None:
                        return self._json({"ok": False, "error": "云端模块未加载"}, 503)
                    parts = name.split(":", 2)
                    if len(parts) < 3:
                        return self._json({"ok": False, "error": "非法 id"}, 400)
                    p = cloud_api.get_provider(parts[1])
                    if p is None:
                        return self._json({"ok": False, "error": "云端服务不存在"}, 404)
                    cloud_api.activate(p["id"], parts[2], True)
                    logging.info("切换模型 -> 云端 %s / %s", p.get("name"), parts[2])
                    return self._json({"ok": True, "active": name, "model": parts[2],
                                       "cloud": True})
                if name.startswith("auto:"):
                    # 自动发现的模型：路径必须能在扫描结果里对上，
                    # 这样既支持任意子目录，又不会被 ../../ 之类的路径穿越利用
                    hit = find_model_in_scan(name[5:], CFG.get("server_exe"))
                    if not hit:
                        return self._json({"ok": False, "error": "模型文件不存在（可能刚被移走）"}, 404)
                    mf = hit["path"]
                    newcfg = {"model_file": mf}
                else:
                    if not re.match(r'^profile_[\w.\-]+\.json$', name):
                        return self._json({"ok": False, "error": "非法 id"}, 400)
                    pf = os.path.join(DATA_DIR, name)
                    if not os.path.exists(pf):
                        return self._json({"ok": False, "error": "profile 不存在"}, 404)
                    try:
                        with open(pf, encoding="utf-8") as f:
                            newcfg = json.load(f)
                    except Exception as e:
                        return self._json({"ok": False, "error": f"读取失败: {e}"}, 500)
                    mf = newcfg.get("model_file") or ""
                    if not (os.path.isfile(mf) and mf.lower().endswith(".gguf")):
                        return self._json({"ok": False, "error": "模型文件不存在: " + os.path.basename(mf)}, 400)

                # 选回本地模型就把云端关掉：两边同时挂着只会让状态栏说谎
                try:
                    _cloud_deactivate()
                except Exception:
                    pass

                # 以当前完整配置为底，profile 只覆盖它自己有的键。
                # 原来直接 CFG.clear()+update(newcfg) 会把 profile 里没有的
                # permission_tier / workspace / agent_mode / screen_mode / media_mode 全删掉，
                # 写盘后 client_config.json 永久丢键，重启也恢复不了。
                merged = load_config()
                protected = {"server_exe"}
                for k, v in newcfg.items():
                    if k in merged and k not in protected:
                        merged[k] = v
                # load_config() 会重跑视觉模型自动填充，可能覆盖 profile 里的 vision_model，
                # 所以 profile 里的视觉相关键要再覆盖一次
                for k in ("vision_model", "mmproj", "vision_gpu_layers", "vision_port"):
                    if k in newcfg:
                        merged[k] = newcfg[k]

                # 换模型时旧 mmproj 大概率对不上新的文本模型：GPT-OSS-20B 配
                # Qwen2.5-VL 的投影文件（n_embd 2880 vs 2048）会让服务 0.04 秒
                # 就退出，看门狗连崩三次后放弃 —— 表现就是状态栏永远"模型加载中"。
                # 这里提前摘掉，别等它崩。
                _mp_note = ""
                if merged.get("mmproj_on_main") and not _mmproj_matches(mf, merged.get("mmproj")):
                    merged["mmproj_on_main"] = False
                    _mp_note = ("新模型和原来的 mmproj 投影文件不配套，"
                                "已自动改为「识图走独立视觉服务」")
                    logging.warning(_mp_note)

                save_json_atomic(CONFIG_FILE, merged)
                with CFG_LOCK:
                    CFG.clear()
                    CFG.update(merged)
                logging.info("切换模型 -> " + os.path.basename(mf))
                server_manager.kill_port_owner()
                for _ in range(20):
                    time.sleep(0.5)
                    if not server_manager.is_port_open():
                        break
                server_manager.restart_server()
                return self._json({"ok": True, "active": name, "model": os.path.basename(mf),
                                   "note": _mp_note})
            if path == '/api/reasoning':
                d = self._read_json()
                if not isinstance(d, dict):
                    return self._json({"ok": False, "error": "bad body"}, 400)
                try:
                    budget = int(d.get("budget", -1))
                except Exception:
                    return self._json({"ok": False, "error": "budget 需要整数"}, 400)
                if budget < -1:
                    budget = -1
                # gpt-oss 一类的模型由 --reasoning-effort 控制思考强度（--reasoning-budget 对它无效）。
                # 连续滑杆产生的任意预算按区间映射：关/低 -> low，中 -> medium，高/Max -> high。
                effort_changed = False
                _mp = (CFG.get("model_file") or "").lower()
                if budget < 0:
                    _ne = "high"
                elif budget < 768:
                    _ne = "low"
                elif budget < 4096:
                    _ne = "medium"
                else:
                    _ne = "high"
                with CFG_LOCK:
                    if _ne and "gpt-oss" in _mp and CFG.get("reasoning_effort") != _ne:
                        CFG["reasoning_effort"] = _ne
                        effort_changed = True
                        try:
                            save_json_atomic(CONFIG_FILE, CFG)
                        except Exception:
                            pass
                    old = CFG.get("reasoning_budget")
                    CFG["reasoning_budget"] = budget
                try:
                    save_json_atomic(CONFIG_FILE, CFG)
                except Exception as e:
                    logging.error("保存推理预算失败: " + str(e))
                restarted = False
                # 实测（2026-10-27）：Qwen3 / HauhauCS 一类模板完全忽略 thinking_budget
                # 与 reasoning_budget——逐请求控制已由 chat_template_kwargs.enable_thinking
                # + max_tokens 硬上限承担，命令行 --reasoning-budget 对它们形同虚设。
                # 因此：只有 gpt-oss（--reasoning-effort 命令行真实生效）才允许重启；
                # 其余模型一律只存配置——绝不杀正在加载/推理的服务。
                if effort_changed:
                    if server_manager.is_port_open():
                        # 关键：外部实例不会被 stop_server 停掉，必须按端口杀掉，新参数才写进命令行
                        server_manager.kill_port_owner()
                        for _ in range(20):
                            time.sleep(0.5)
                            if not server_manager.is_port_open():
                                break
                    restarted = server_manager.restart_server()
                logging.info(f"推理预算: {old} -> {budget} (restart={restarted})")
                return self._json({"ok": True, "budget": budget, "restarted": restarted})
            if path == '/api/agent/tool':
                # 统一工具入口：按 name 分发到命令执行或文件操作。
                # 同样不信任前端 —— 写操作必须带 approved=true 且策略层再过一次。
                if agent_tools is None or file_tools is None:
                    return self._json({"ok": False, "error": "工具模块未加载"}, 503)
                d = self._read_json()
                if not isinstance(d, dict):
                    return self._json({"ok": False, "error": "bad body"}, 400)
                name = str(d.get("name") or "")
                args = d.get("arguments")
                if not isinstance(args, dict):
                    try:
                        args = json.loads(args or "{}")
                    except Exception:
                        args = {}
                if not isinstance(args, dict):
                    args = {}
                approved = bool(d.get("approved"))
                tier = agent_tools.normalize_tier(CFG.get("permission_tier", 0))
                wd = agent_tools.ensure_workdir(CFG.get("workspace") or agent_tools.DEFAULT_WORKDIR)
                try:
                    if name == "run_command":
                        try:
                            tmo = int(args.get("timeout") or agent_tools.DEFAULT_TIMEOUT)
                        except Exception:
                            tmo = agent_tools.DEFAULT_TIMEOUT
                        res = agent_tools.run_command(args.get("command"), tier, wd,
                                                      timeout=tmo, approved=approved)
                    elif name == "read_file":
                        res = file_tools.read_file(args.get("path"), tier, wd,
                                                   start_line=args.get("start_line", 1),
                                                   max_lines=args.get("max_lines", 2000))
                    elif name == "write_file":
                        res = file_tools.write_file(args.get("path"), args.get("content"),
                                                    tier, wd, approved=approved,
                                                    append=bool(args.get("append")))
                    elif name == "edit_file":
                        res = file_tools.edit_file(args.get("path"), args.get("old_text"),
                                                   args.get("new_text"), tier, wd,
                                                   approved=approved,
                                                   replace_all=bool(args.get("replace_all")))
                    elif name == "list_dir":
                        res = file_tools.list_dir(args.get("path") or wd, tier, wd,
                                                  pattern=args.get("pattern"))
                    elif name == "find_files":
                        res = file_tools.find_files(args.get("path") or wd, tier, wd,
                                                    pattern=args.get("pattern") or "*",
                                                    recursive=args.get("recursive", True))
                    elif name == "make_dir":
                        res = file_tools.make_dir(args.get("path"), tier, wd, approved=approved)
                    elif screen_tools is not None and name in screen_tools.TOOL_NAMES:
                        # 不信任前端：界面开关关掉了，模型硬猜一个工具名过来也必须拒绝，
                        # 否则"用户以为屏幕功能没开、实际鼠标被点了"这种失控绝不能出现。
                        if not CFG.get("screen_mode", False):
                            return self._json({"ok": False, "denied": True,
                                               "error": "屏幕读取与操作功能未在设置里开启，"
                                                        "我不会读取或操作你的屏幕。"}, 403)
                        res = screen_tools.execute(
                            name, args, tier, approved=approved,
                            save_dir=MEDIA_DIR,
                            vision_fn=(_screen_vision if CFG.get("screen_ocr", True) else None))
                    elif media_tools is not None and name in media_tools.TOOL_NAMES:
                        # 同样不信任前端：开关没开就必须拒绝，避免"用户以为没开、实际在烧积分出图"
                        if not CFG.get("media_mode", False):
                            return self._json({"ok": False, "denied": True,
                                               "error": "图片/视频功能未在设置里开启，"
                                                        "我不会调用识图、生图或视频能力。"}, 403)
                        res = media_tools.execute(name, args, tier,
                                                 ctx=_media_ctx(), approved=approved)
                    else:
                        return self._json({"ok": False, "error": f"未知工具: {name}"}, 400)
                except Exception as e:
                    logging.error(f"工具 {name} 执行异常: {e}")
                    return self._json({"ok": False, "error": f"执行异常: {e}"}, 500)
                status = 200 if (res.get("ok") or not res.get("denied")) else 403
                return self._json(res, status)
            if path == '/api/agent/run':
                # 只有用户在界面上点过"允许执行"才会带上 approved=true 到达这里
                if agent_tools is None:
                    return self._json({"ok": False, "error": "命令执行模块未加载"}, 503)
                d = self._read_json()
                if not isinstance(d, dict):
                    return self._json({"ok": False, "error": "bad body"}, 400)
                cmd = d.get("command")
                approved = bool(d.get("approved"))
                tier = agent_tools.normalize_tier(CFG.get("permission_tier", 0))
                wd = agent_tools.ensure_workdir(CFG.get("workspace") or agent_tools.DEFAULT_WORKDIR)
                try:
                    tmo = int(d.get("timeout") or agent_tools.DEFAULT_TIMEOUT)
                except Exception:
                    tmo = agent_tools.DEFAULT_TIMEOUT
                res = agent_tools.run_command(cmd, tier, wd, timeout=tmo, approved=approved)
                status = 200 if res.get("ok") or not res.get("denied") else 403
                return self._json(res, status)
            if path == '/api/agent/check':
                # 前端在弹窗之前先问一下策略，提前把"一定不行"的命令挡掉
                if agent_tools is None:
                    return self._json({"ok": False, "error": "命令执行模块未加载"}, 503)
                d = self._read_json()
                tier = agent_tools.normalize_tier(CFG.get("permission_tier", 0))
                wd = agent_tools.ensure_workdir(CFG.get("workspace") or agent_tools.DEFAULT_WORKDIR)
                ok, why = agent_tools.check_command((d or {}).get("command"), tier, wd)
                return self._json({"ok": bool(ok), "reason": why,
                                   "tier": tier, "tier_name": agent_tools.TIER_NAMES[tier],
                                   "workdir": wd})
            # ---------- 本地画图服务 ----------
            if path == '/api/image/start':
                if image_service is None:
                    return self._json({"ok": False, "error": "画图模块未加载"}, 503)
                # 同步等待会阻塞很久，这里放线程里跑，前端轮询 /api/image/status
                if image_service.is_up():
                    return self._json({"ok": True, "running": True, "message": "已在运行"})
                threading.Thread(target=image_service.start, daemon=True).start()
                return self._json({"ok": True, "starting": True,
                                   "message": "正在启动画图服务（CPU 模式，约需 20-60 秒）…"})
            if path == '/api/image/stop':
                if image_service is None:
                    return self._json({"ok": False, "error": "画图模块未加载"}, 503)
                return self._json(image_service.stop())
            if path == '/api/image/txt2img':
                if image_service is None:
                    return self._json({"ok": False, "error": "画图模块未加载"}, 503)
                d = self._read_json()
                if not isinstance(d, dict):
                    return self._json({"ok": False, "error": "bad body"}, 400)
                prompt = (d.get("prompt") or "").strip()
                if not prompt:
                    return self._json({"ok": False, "error": "请先描述要画什么"}, 400)
                sd = CFG.get("sd") or {}
                res = image_service.txt2img(
                    prompt=prompt,
                    negative=d.get("negative") or image_service.DEFAULT_NEGATIVE,
                    steps=d.get("steps") or sd.get("steps") or 25,
                    width=d.get("width") or sd.get("width") or 1024,
                    height=d.get("height") or sd.get("height") or 1024,
                    cfg=d.get("cfg") or sd.get("cfg") or 6.0,
                    sampler=d.get("sampler") or sd.get("sampler") or "DPM++ 2M",
                    seed=d.get("seed", -1),
                    model=d.get("model") or image_service.DEFAULT_MODEL,
                )
                return self._json(res, 200 if res.get("ok") else 500)
            if path == '/api/perf/bench':
                return self._json(_perf_bench_start())
            if path == '/api/config':
                data = self._read_json()
                if not isinstance(data, dict):
                    return self._json({"error": "bad body"}, 400)
                # 只接受“类型正确”的值。之前只判断键是否存在，于是 {"port":"abc"} 或
                # {"extra_args":"..."} 这类坏值会被写进 client_config.json，
                # 导致 is_port_open/build_cmd 抛 TypeError：模型永远起不来、/api/restart 永久失效。
                bad = []
                with CFG_LOCK:
                    for k, v in data.items():
                        if k not in CFG or k in ('server_exe',):
                            continue
                        cur = CFG[k]
                        if k == 'extra_args':
                            ok_type = isinstance(v, list) and all(isinstance(x, str) for x in v)
                        elif isinstance(cur, bool):
                            ok_type = isinstance(v, bool)
                        elif isinstance(cur, int):
                            ok_type = isinstance(v, int) and not isinstance(v, bool)
                        elif isinstance(cur, float):
                            ok_type = isinstance(v, (int, float)) and not isinstance(v, bool)
                        elif isinstance(cur, str):
                            ok_type = isinstance(v, str)
                        elif cur is None:
                            ok_type = isinstance(v, (str, int, float, bool)) or v is None
                        else:
                            ok_type = isinstance(v, type(cur))
                        if ok_type:
                            CFG[k] = v
                        else:
                            bad.append(k)
                try:
                    save_json_atomic(CONFIG_FILE, CFG)
                except Exception as e:
                    return self._json({"error": f"写入配置失败: {e}"}, 500)
                return self._json({"ok": True, "rejected": bad})
            if path == '/api/vision/start':
                threading.Thread(target=vision_manager.start_server, daemon=True).start()
                return self._json({"ok": True})
            if path == '/api/vision/ensure':
                ok = vision_manager.ensure_running(timeout=180)
                return self._json({"ok": bool(ok), "port": CFG.get("vision_port", 8082)})
            if path == '/api/vision/stop':
                vision_manager.stop_server()
                return self._json({"ok": True})
            if path == '/api/media/upload':
                data = self._read_json()
                if not isinstance(data, dict):
                    return self._json({"error": "bad body"}, 400)
                try:
                    url = media_service.save_data_url(data.get("dataUrl", ""))
                except ValueError as e:
                    return self._json({"error": str(e)}, 400)
                return self._json({"ok": True, "url": url})
            if path == '/api/sd/txt2img':
                return self._json(media_service.sd_txt2img(self._read_json()))
            if path == '/api/sd/img2img':
                return self._json(media_service.sd_img2img(self._read_json()))
            if path == '/api/sd/info':
                return self._json(media_service.sd_info())
            if path == '/api/comfy/t2v':
                return self._json(media_service.comfy_queue("t2v", self._read_json()))
            if path == '/api/comfy/i2v':
                return self._json(media_service.comfy_queue("i2v", self._read_json()))
            if path.startswith('/api/comfy/poll/'):
                pid = path.rsplit('/', 1)[-1]
                return self._json(media_service.comfy_poll(pid))
            if path.startswith('/api/comfy/workflow/'):
                kind = path.rsplit('/', 1)[-1]
                data = self._read_json()
                # 必须校验 kind：save_workflow 对任何非 't2v' 的值都写 i2v 文件。
                # 之前缺这一步，一个空 body 的 POST /api/comfy/workflow/i2v 就会把
                # 用户手调的工作流覆盖成 None（文件内容变成 "null"，且无法修复）。
                if kind not in ('t2v', 'i2v'):
                    return self._json({"error": "bad kind"}, 400)
                if data.get("reset"):
                    media_service.save_workflow(kind, json.loads(json.dumps(DEFAULT_T2V_WORKFLOW if kind == 't2v' else DEFAULT_I2V_WORKFLOW)))
                    return self._json({"ok": True, "workflow": media_service.load_workflow(kind)})
                wf = data.get("workflow")
                if not isinstance(wf, dict) or not wf:
                    return self._json({"error": "workflow 必须是非空 JSON 对象"}, 400)
                media_service.save_workflow(kind, wf)
                return self._json({"ok": True})
            # ---------- 自我训练 ----------
            if path == '/api/media/upload_raw':
                try:
                    n = int(self.headers.get('Content-Length') or 0)
                    raw_name = urllib.parse.unquote(self.headers.get('X-Filename') or 'upload.bin')
                    if n <= 0:
                        return self._json({'ok': False, 'error': '空文件'})
                    if n > 512 * 1024 * 1024:
                        return self._json({'ok': False, 'error': '文件过大'})
                    ext = os.path.splitext(raw_name)[1].lower()[:10] or '.bin'
                    os.makedirs(MEDIA_DIR, exist_ok=True)
                    name = 'up_' + str(int(time.time() * 1000)) + '_' + str(abs(hash(raw_name)) % 10000) + ext
                    dst = os.path.join(MEDIA_DIR, name)
                    remain = n
                    with open(dst, 'wb') as f:
                        while remain > 0:
                            chunk = self.rfile.read(min(1 << 20, remain))
                            if not chunk:
                                break
                            f.write(chunk)
                            remain -= len(chunk)
                    return self._json({'ok': True, 'url': '/media/' + name, 'name': raw_name})
                except Exception as e:
                    return self._json({'ok': False, 'error': str(e)})
            if path == '/api/kb/add':
                d = self._read_json()
                if kb_service is None:
                    return self._json({"ok": False, "error": "KB 未就绪"})
                return self._json(kb_service.add(d.get("name") or "未命名", d.get("text") or ""))
            if path == '/api/kb/search':
                d = self._read_json()
                if kb_service is None:
                    return self._json({"ok": True, "hits": [], "text": ""})
                try:
                    k = int(d.get("k") or 3)
                except Exception:
                    k = 3
                try:
                    mc = int(d.get("max_chars") or 3000)
                except Exception:
                    mc = 3000
                return self._json(kb_service.search(d.get("q") or "", k, mc, d.get("doc_id")))
            if path == '/api/kb/list':
                return self._json({"ok": True, "docs": (kb_service.list() if kb_service else [])})
            if path == '/api/logs':
                _qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                _src2 = (_qs.get('src') or ['server'])[0]
                try:
                    _t2 = int((_qs.get('tail') or ['400'])[0])
                except Exception:
                    _t2 = 400
                return self._json(_logs_tail(_src2, _t2))
            if path == '/api/kb/delete':
                d = self._read_json()
                return self._json(kb_service.delete(d.get("id") or "") if kb_service else {"ok": True})
            if path == '/api/file/preview':
                d = self._read_json()
                fp = d.get("path") or ""
                try:
                    if not fp:
                        return self._json({"ok": False, "error": "缺少 path"}, 400)
                    if not _preview_allowed(fp):
                        return self._json({"ok": False, "error": "不在允许预览的目录内"}, 403)
                    if not os.path.exists(fp):
                        return self._json({"ok": False, "error": "文件不存在"})
                    if os.path.getsize(fp) > 4 * 1024 * 1024:
                        return self._json({"ok": False, "error": "文件太大"})
                    with open(fp, "r", encoding="utf-8", errors="replace") as f:
                        txt = f.read(300000)
                    return self._json({"ok": True, "path": fp, "size": os.path.getsize(fp), "text": txt})
                except Exception as e:
                    return self._json({"ok": False, "error": str(e)})
            if path == '/api/train/sample':
                return self._json(train_service.add_sample(self._read_json()) or {"ok": True})
            if path == '/api/train/examples':
                d = self._read_json()
                try:
                    k = int(d.get("k") or 3)
                except Exception:
                    k = 3
                return self._json(train_service.fewshot_examples(d.get("q") or "", k))
            if path == '/api/train/clean':
                return self._json(train_service.clean_samples())
            if path == '/api/train/rate':
                d = self._read_json()
                train_service.rate(d.get("id"), int(d.get("score", 0)))
                return self._json({"ok": True})
            if path == '/api/train/export':
                n = train_service.export_chatml()
                return self._json({"ok": True, "count": n, "path": train_service.chatml_file})
            if path == '/api/train/start':
                d = self._read_json()
                return self._json(train_service.start(int(d.get("rank", 8))))
            if path == '/api/train/stop':
                return self._json(train_service.stop())
            if path == '/api/train/toggle':
                d = self._read_json()
                CFG["train_enabled"] = bool(d.get("enabled"))
                save_json_atomic(CONFIG_FILE, CFG)
                return self._json({"ok": True, "enabled": CFG["train_enabled"]})
            if path == '/api/train/apply-lora':
                d = self._read_json()
                enable = bool(d.get("enable"))
                # 明确区分“成功挂载”和“没有 LoRA 文件”，否则前端拿到永远存在的
                # lora_path 键（值为 ""）会提示“已挂载”，而实际什么都没挂。
                if enable and not os.path.exists(train_service.lora_file):
                    return self._json({"ok": False, "lora_path": None,
                                       "error": "还没有训练好的 self_lora.gguf"})
                CFG["lora_path"] = train_service.lora_file if enable else ""
                try:
                    save_json_atomic(CONFIG_FILE, CFG)
                except Exception as e:
                    return self._json({"ok": False, "error": f"写入配置失败: {e}"}, 500)
                return self._json({"ok": True, "lora_path": CFG["lora_path"]})
            if path == '/api/train/gen-script':
                return self._json({"ok": True, **train_service.gen_script_pack()})
            if path == '/api/train/open-folder':
                try:
                    os.startfile(TRAIN_DIR)
                except Exception as e:
                    return self._json({"ok": False, "error": str(e)})
                return self._json({"ok": True})
            return self._json({"error": "not found"}, 404)
        except Exception as e:
            logging.error("API 异常: " + traceback.format_exc())
            return self._json({"error": str(e)}, 500)

    def log_message(self, format, *args):
        pass

def run_server(host=None, port=None):
    host = host or "127.0.0.1"
    if host not in ("127.0.0.1", "localhost", "::1"):
        # 这套 API 的鉴权前提是"只有本机可达"，监听 0.0.0.0 等于把 agent 工具
        # 的执行权交给整个局域网，所以这里直接改回来，不给配置留口子。
        print(f"[安全] 拒绝监听 {host}，已强制使用 127.0.0.1", flush=True)
        host = "127.0.0.1"
    port = port or CFG["ui_port"]
    ThreadingHTTPServer.allow_reuse_address = False  # Windows 下禁止第二个实例偷绑同端口
    server = ThreadingHTTPServer((host, port), Handler)
    print(f"[网页版] ZENITH-X 已启动：http://{host}:{port}", flush=True)
    server.serve_forever()

def parse_args():
    args = {"web": False, "host": "127.0.0.1", "port": None, "no_browser": False}

    def need_value(i, name):
        # sys.argv[i+2] 是当前选项的值；缺值时要给出提示而不是 IndexError 崩溃
        if i + 2 >= len(sys.argv):
            print(f"参数 {name} 缺少取值。用法: ZenithX.py [--web] [--host 地址] [--port 端口] [--no-browser]")
            sys.exit(2)
        return sys.argv[i + 2]

    for i, a in enumerate(sys.argv[1:]):
        if a in ("--web", "--serve"):
            args["web"] = True
        elif a == "--port":
            v = need_value(i, "--port")
            try:
                args["port"] = int(v)
            except ValueError:
                print(f"--port 需要数字，收到 {v!r}")
                sys.exit(2)
        elif a.startswith("--port="):
            v = a.split("=", 1)[1]
            try:
                args["port"] = int(v)
            except ValueError:
                print(f"--port 需要数字，收到 {v!r}")
                sys.exit(2)
        elif a == "--host":
            args["host"] = need_value(i, "--host")
        elif a.startswith("--host="):
            args["host"] = a.split("=", 1)[1]
        elif a == "--no-browser":
            args["no_browser"] = True
    return args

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
            pid = os.getpid()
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


try:
    _ZX_W32 = _zx_win32()
except Exception:
    _ZX_W32 = None
_ZX_WINAPI = None          # 当前窗口控制实例（吸附线程用它同步最大化状态）
_ZX_SNAP_STOP = None


def _zx_maximize_to_work(api=None):
    """把窗口铺满工作区（不是整屏），并记住还原矩形。"""
    api = api or _ZX_WINAPI
    if not (_ZX_W32 and api):
        return False
    try:
        hwnd = _ZX_W32['find']()
        if not hwnd:
            return False
        cur = _ZX_W32['rect'](hwnd)
        wa = _ZX_W32['work'](hwnd)
        if not (cur and wa):
            return False
        if getattr(api, '_restore_rect', None) is None:
            api._restore_rect = cur
        _ZX_W32['set'](hwnd, wa[0], wa[1], wa[2], wa[3])
        api._maxed = True
        return True
    except Exception:
        return False


def _zx_snap_watch():
    """模拟 Aero Snap：拖到屏幕顶部 → 最大化；拖到左右边缘 → 半屏。
    只在「窗口真的移动了」且「从非贴边变成贴边」时触发，避免误伤。"""
    if not _ZX_W32:
        return
    last = None
    hits = 0
    hwnd = None
    tick = 0
    while not (_ZX_SNAP_STOP and _ZX_SNAP_STOP.is_set()):
        try:
            # 句柄缓存：EnumWindows 每 120ms 跑一次没必要，每 6 秒核对一次即可
            if (not hwnd) or (tick % 50 == 0):
                hwnd = _ZX_W32['find']()
            tick += 1
            if not hwnd:
                return
            cur = _ZX_W32['rect'](hwnd)
            wa = _ZX_W32['work'](hwnd)
            if cur and wa:
                moved = True if last is None else (
                    abs(cur[0] - last[0]) + abs(cur[1] - last[1]) + abs(cur[2] - last[2]) > 4)
                at_top = cur[1] <= wa[1] + 3
                was_top = bool(last) and last[1] <= wa[1] + 3
                near_left = cur[0] <= wa[0] + 3
                was_left = bool(last) and last[0] <= wa[0] + 3
                near_right = (cur[0] + cur[2]) >= (wa[0] + wa[2]) - 3
                was_right = bool(last) and (last[0] + last[2]) >= (wa[0] + wa[2]) - 3
                api = _ZX_WINAPI
                not_maxed = bool(api) and not api._maxed
                if moved and not_maxed:
                    if at_top and not was_top:
                        hits += 1
                        if hits >= 2:
                            _zx_maximize_to_work(api)
                            hits = 0
                    elif near_left and not was_left:
                        _ZX_W32['set'](hwnd, wa[0], wa[1], wa[2] // 2, wa[3])
                        hits = 0
                    elif near_right and not was_right:
                        _ZX_W32['set'](hwnd, wa[0] + wa[2] - wa[2] // 2, wa[1], wa[2] // 2, wa[3])
                        hits = 0
                    else:
                        hits = 0
            last = cur
        except Exception:
            pass
        time.sleep(0.12)


def _zx_start_snap():
    """起一个守护线程盯着窗口位置（webview.start 的回调里调用）。"""
    global _ZX_SNAP_STOP
    try:
        if not _ZX_W32:
            return
        import threading
        _ZX_SNAP_STOP = threading.Event()
        threading.Thread(target=_zx_snap_watch, daemon=True, name='zx-snap').start()
    except Exception:
        pass


    # -*- coding: utf-8 -*-
"""原生边框实验：把 Windows 窗口边框样式加回来，再用 WM_NCCALCSIZE 把边框藏掉。
这样系统眼里它就是个普通可缩放窗口 → Aero Snap、最大化扣任务栏、平铺动画全部原生。
失败一律自动回滚，绝不把窗口搞坏。"""

_ZX_NATIVE = {'applied': False, 'old_proc': 0, 'old_style': None, 'proc': None}


def _zx_native_state():
    s = dict(_ZX_NATIVE)
    s.pop('proc', None)
    return {'applied': bool(_ZX_NATIVE['applied']), 'old_style': _ZX_NATIVE['old_style']}


def _zx_native_frame(on=True):
    """on=True 应用原生边框（外观不变），on=False 撤销回无边框。"""
    if not _ZX_W32:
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

    hwnd = _ZX_W32['find']()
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
            if _ZX_NATIVE['applied']:
                if _ZX_NATIVE['old_proc']:
                    u.SetWindowLongPtrW(hwnd, GWLP_WNDPROC, _ZX_NATIVE['old_proc'])
                if _ZX_NATIVE['old_style'] is not None:
                    u.SetWindowLongPtrW(hwnd, GWL_STYLE, _ZX_NATIVE['old_style'])
                u.SetWindowPos(hwnd, 0, 0, 0, 0, 0, SWP_FRAME)
            _ZX_NATIVE.update({'applied': False, 'old_proc': 0, 'old_style': None, 'proc': None})
            # 回到无边框：模拟吸附重新上岗
            try:
                _zx_start_snap()
            except Exception:
                pass
            return {'ok': True, 'applied': False}
        except Exception as e:
            return {'ok': False, 'why': '撤销失败: %s' % e}

    # ---------------- 应用 ----------------
    if _ZX_NATIVE['applied']:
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

        _ZX_NATIVE.update({'applied': True, 'old_proc': old_proc,
                           'old_style': old_style, 'proc': _proc})
        # 原生接管贴边，模拟线程要退场，否则两套逻辑互相抢
        try:
            if _ZX_SNAP_STOP:
                _ZX_SNAP_STOP.set()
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
                return webview.windows[0]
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
                hwnd = _ZX_W32['find']() if _ZX_W32 else None
                if hwnd:
                    if self._maxed:
                        rr = self._restore_rect
                        if rr:
                            _ZX_W32['set'](hwnd, rr[0], rr[1], rr[2], rr[3])
                        self._maxed = False
                        self._restore_rect = None
                    else:
                        if _zx_maximize_to_work(self):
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
                return _zx_native_frame(True if on in (True, 'true', 1, '1') else False)
            except Exception as e:
                return {'ok': False, 'why': str(e)}

        def native_frame_state(self):
            try:
                return _zx_native_state()
            except Exception:
                return {'applied': False}

def main():
    args = parse_args()
    if args["port"]:
        CFG["ui_port"] = args["port"]
    elif args["web"] and CFG.get("ui_port", 8081) == 8081:
        CFG["ui_port"] = 8099  # 网页版默认 8099，避开桌面版 8081

    # 先把空闲卸载看门狗挂上：不管这次是复用已有进程还是新拉起，
    # 只要连着没人用，到点就把显存还回去。
    server_manager.start_idle_watch()
    if ctypes is not None:
        threading.Thread(target=_metrics_sampler, daemon=True).start()
    threading.Thread(target=server_manager.start_server, daemon=True).start()
    # 视觉服务不再开机自启（避免与主模型同时加载抢显存导致崩溃），改为发图时按需拉起

    if args["web"]:
        # 纯网页模式：不依赖 pywebview，浏览器访问即可
        host, port = args["host"], CFG["ui_port"]
        url = f"http://{host}:{port}"

        # 已有一个网页版在跑时，不重复绑定端口，直接打开浏览器
        already = False
        try:
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # 绕过系统代理
            probe = opener.open(url + "/api/meta", timeout=3)
            already = probe.status == 200
        except Exception:
            already = False
        if already:
            print(f"检测到网页版已在运行：{url}，直接打开浏览器…")
            if not args["no_browser"]:
                webbrowser.open(url)
            try:
                while True:
                    time.sleep(1)
            except KeyboardInterrupt:
                pass
            return

        def _serve():
            try:
                run_server(host, port)
            except OSError as e:
                print(f"\n[端口占用] {port} 端口已有程序在运行（可能网页版已启动）。")
                print(f"直接用浏览器打开 {url} 即可；如要重启，请先关闭旧窗口。错误：{e}")
                if not args["no_browser"]:
                    webbrowser.open(url)
        threading.Thread(target=_serve, daemon=True).start()
        time.sleep(1)
        if not args["no_browser"]:
            try:
                webbrowser.open(url)
            except Exception:
                pass
        print("=" * 60)
        print(" ZENITH-X · 网页版已启动")
        print(f" 用浏览器打开：{url}")
        print(" 关闭这个黑窗口（或按 Ctrl+C）即可停止服务")
        print("=" * 60, flush=True)
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            print("\n正在停止模型服务…")
            server_manager.unload_model("quit")
            vision_manager.stop_server()
        return

    threading.Thread(target=run_server, daemon=True).start()
    # 原来这里固定 sleep(1)，等于白白多等 1 秒。改成轮询端口就绪，通常 0.2 秒内即可。
    _ui_port = CFG["ui_port"]
    _t = time.time()
    while time.time() - _t < 10:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as _s:
            _s.settimeout(0.2)
            if _s.connect_ex(("127.0.0.1", _ui_port)) == 0:
                break
        time.sleep(0.05)
    if webview is None:
        # 没装 pywebview 时自动退化为网页版
        print("未检测到 pywebview，自动以网页版模式运行…")
        url = f'http://127.0.0.1:{CFG["ui_port"]}'
        webbrowser.open(url)
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            server_manager.unload_model("quit")
            vision_manager.stop_server()
        return
    _frameless = CFG.get("frameless", True) is not False
    _api = _WinApi(1200, 820) if _frameless else None
    _ui_url = f'http://127.0.0.1:{CFG["ui_port"]}'

    # 不同版本 pywebview 的 create_window / start 收的参数不一样（6.x 就把 icon
    # 从 create_window 挪到了 start）。这里一律按签名筛，绝不能再靠"抛 TypeError
    # 再逐个试"去猜——旧代码正是这么写的，而且它的兜底顺序是「先撤 frameless」，
    # 结果每次启动都静默退化成系统标题栏，设置里无边框还显示"开"。
    def _accepted(func):
        try:
            import inspect as _ins
            return set(_ins.signature(func).parameters)
        except Exception:
            return set()

    _cw_ok = _accepted(webview.create_window)
    win_kwargs = dict(
        title='ZENITH-X',
        url=_ui_url,
        width=1200,
        height=820,
        background_color='#161616',
        min_size=(860, 600),
        # text_select 默认是 False —— pywebview 会往页面注入
        # body{user-select:none}，导致对话文字根本划不动、也没法复制。
        # 这里必须是关键字参数：dict() 调用里混进 'key': value 写法会直接语法报错。
        text_select=True,
    )
    # 无边框三件套必须一起上、一起撤：
    #   撤了 frameless 却留着 URL 上的 win=fr → 自绘的不画、系统的也没了，一条标题栏都没有。
    # 另外 icon 绝不能出现在 create_window 里（见上），它属于 start()。
    if _frameless and {'frameless', 'js_api'} <= _cw_ok:
        win_kwargs['frameless'] = True
        win_kwargs['js_api'] = _api
        # easy_drag 必须显式关掉！pywebview 的 easy_drag 是"window 级监听任意
        # mousedown"，而 DRAG_REGION_DIRECT_TARGET_ONLY 默认 False —— 等于
        # 页面上任何地方按下鼠标都能拖窗口。实测（合成事件）：
        #   easy_drag=True  → 在普通 div 上拖动，整个窗口跟着跑
        #   easy_drag=False → 普通 div 纹丝不动，只有 .pywebview-drag-region 能拖
        # 我们要的是后者：开着它，画图案锁会把窗口一起拖走，推理等级滑块也会拖着窗口跑。
        if 'easy_drag' in _cw_ok:
            win_kwargs['easy_drag'] = False
        # 只有真的建成了无边框窗口，才让前端画那条自绘标题栏
        win_kwargs['url'] = _ui_url + '/?win=fr'
    # 老版本没有的锦上添花项（text_select / min_size…）逐个剔掉，
    # 剔谁都牵连不到无边框——这就是以前那套「抛异常再猜」埋的雷。
    if _cw_ok:
        for _k in [k for k in list(win_kwargs) if k not in _cw_ok]:
            win_kwargs.pop(_k, None)
    try:
        window = webview.create_window(**win_kwargs)
    except TypeError:
        # 还有没料到的不兼容：三件套整组撤掉，宁可用回系统标题栏也要能开
        for _k in ('frameless', 'easy_drag', 'js_api'):
            win_kwargs.pop(_k, None)
        win_kwargs['url'] = _ui_url
        try:
            window = webview.create_window(**win_kwargs)
        except TypeError:
            # 最后兜底：只传必填的，宁可界面朴素一点也不能让用户打不开应用
            try:
                window = webview.create_window(title='ZENITH-X', url=_ui_url)
            except TypeError:
                window = webview.create_window(url=_ui_url)
    # private_mode=False + 固定 storage_path：否则 WebView2 用临时目录，
    # 每次关窗都会清掉 localStorage（会话历史、记忆、设置全部丢失）
    start_kwargs = {'private_mode': False, 'storage_path': STORAGE_PATH}
    _ico = _resolve_app_icon()
    if _ico:
        start_kwargs['icon'] = _ico
    _st_ok = _accepted(webview.start)
    if _st_ok:
        for _k in [k for k in list(start_kwargs) if k not in _st_ok]:
            start_kwargs.pop(_k, None)
    try:
        webview.start(_zx_start_snap, **start_kwargs)
    except TypeError:
        # 兜底也不能丢 storage_path：丢了 WebView2 会用临时目录，localStorage 全清空
        try:
            webview.start(_zx_start_snap, private_mode=False, storage_path=STORAGE_PATH)
        except TypeError:
            try:
                webview.start(_zx_start_snap)
            except TypeError:
                webview.start()
    # 开了「模型常驻」就不要关模型：下次打开界面才能秒开。
    # 常驻开关由 keepalive.py 维护，文件在 zx_data/model_keepalive.json。
    if keepalive_enabled():
        logging.info("模型常驻已开启，关闭界面但保留模型服务。")
    else:
        # 不留残骸：自己拉起的 terminate，外部拉起的按端口杀掉。
        # 以前只 stop_server()，遇到外部实例（keepalive / 手动启动）就停不掉，
        # 关掉界面后那个 llama-server 还挂在后台占着显存。
        server_manager.unload_model("quit")
    vision_manager.stop_server()

def keepalive_enabled():
    """读取模型常驻开关（默认关，避免用户没安装守护时被一直占着显存）。"""
    try:
        p = os.path.join(DATA_DIR, "model_keepalive.json")
        if os.path.exists(p):
            with open(p, "r", encoding="utf-8-sig") as f:
                return bool(json.load(f).get("enabled", False))
    except Exception:
        pass
    return False

if __name__ == "__main__":
    main()