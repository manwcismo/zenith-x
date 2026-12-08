# -*- coding: utf-8 -*-
# 由 ZenithX.py 抽出的配置装载：load_config。
# 模块级依赖不直接 import，统一走 _ZX.<name> 读宿主的当前值，
# 这样 ZenithX.py 里对 CFG / DATA_DIR 等的重新绑定依然生效。

_ZX = None


def bind(host):
    global _ZX
    _ZX = host


def load_config():
    cfg = {
        "server_exe": _ZX.LLAMA_SERVER,
        "model_file": _ZX.MODEL_FILE,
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
        # 空闲多少分钟自动卸载模型（0 = 永不）。默认 30 分钟：
        # 卸载是免费的，重新加载不是 —— 密集模型要 60-76 秒、MoE 也要 9 秒，
        # 10 分钟就卸等于"离开泡杯咖啡回来再等一次加载"。30 分钟兼顾省显存与体感。
        "idle_unload_min": 30,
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
        "workspace": (_ZX.agent_tools.DEFAULT_WORKDIR if _ZX.agent_tools else r"C:\qwen\workspace"),
        "screen_mode": False,
        # 无边框窗口：去掉系统那条原生标题栏，改用应用内自绘的一条（下次启动生效）
        "frameless": True,
        "screen_ocr": True,
        "media_mode": False,
        # 联网搜索：默认开启。用户要的就是"她能自己查资料"，
        # 再让他在设置里翻开关属于白瞎了这个功能。
        # 每次搜索只发一两个请求（几十到几百 KB），10 分钟内同问题走缓存，
        # 对流量敏感的用户可以在设置里关掉。
        "web_mode": True,
        # 联网搜索的出口与范围：
        #   web_proxy  形如 http://127.0.0.1:7890。填了之后 Google/DuckDuckGo/维基
        #              才会被启用；不填就只能访问直连可达的站点（国内 + HN/arXiv）。
        #              只支持 HTTP 代理，socks5 需要额外依赖，这里不做半吊子支持。
        #   web_region auto=中文走国内、英文走全球；cn=只用国内；global=优先全球
        "web_proxy": "",
        "web_region": "auto",
        "video_wait_seconds": 900,
        "_cfg_version": 0,
    }
    _existed = _ZX.os.path.exists(_ZX.CONFIG_FILE)
    try:
        if _existed:
            with open(_ZX.CONFIG_FILE, "r", encoding="utf-8-sig") as f:
                cfg.update(_ZX.json.load(f))
    except Exception as e:
        _ZX.logging.error(f"读取配置失败: {e}")

    # ---- 性能档位迁移：只在文件存在且版本落后时跑一次 ----
    _did_migrate = False
    try:
        _v = int(cfg.get("_cfg_version") or 0)
    except Exception:
        _v = 0
    if _existed and _v < _ZX._CFG_VERSION:
        try:
            if int(cfg.get("ctx_size") or 0) == 32768:
                cfg["ctx_size"] = 65536
                _ZX.logging.info("上下文窗口已按本机内存/显存上调：32768 -> 65536")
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
                _ZX.logging.info("已启用 MoE 专家 CPU 协同：--n-cpu-moe 24")
            # v2→v3：空闲卸载旧默认 10 分钟太激进（卸载免费，重新加载要几十秒），
            # 还是 10 的按旧默认迁到 30；用户显式设过其它值的不动。
            if int(cfg.get("idle_unload_min") or 0) == 10:
                cfg["idle_unload_min"] = 30
                _ZX.logging.info("空闲自动卸载阈值已从旧默认 10 分钟放宽到 30 分钟")
        except Exception as e:
            _ZX.logging.error("性能档位迁移失败: %s", e)
        cfg["_cfg_version"] = _ZX._CFG_VERSION
        _did_migrate = True
    elif not _existed:
        cfg["_cfg_version"] = _ZX._CFG_VERSION

    # 视觉模型自动填充（保持原逻辑不变）
    if not cfg.get("vision_model") or not _ZX.os.path.exists(str(cfg.get("vision_model"))):
        _mdir = _ZX.os.path.join(_ZX.os.path.dirname(str(cfg.get("server_exe") or "")), "models")
        _vm = _mm = ""
        try:
            if _ZX.os.path.isdir(_mdir):
                import glob as _glob
                cands = [p for p in _glob.glob(_ZX.os.path.join(_mdir, "*.gguf"))
                         if "-VL" in _ZX.os.path.basename(p).upper()
                         and "mmproj" not in _ZX.os.path.basename(p).lower()]
                if cands:
                    _vm = sorted(cands)[0]
                    mm = [p for p in _glob.glob(_ZX.os.path.join(_mdir, "mmproj*.gguf"))]
                    _mm = sorted(mm)[0] if mm else ""
        except Exception:
            pass
        if _vm and _mm:
            cfg["vision_model"], cfg["mmproj"] = _vm, _mm

    # ---- 主模型自动检查：配置里的文件不在了，就从 models 目录捡一个能用的 ----
    # 场景：换了 gguf 文件名、重下了量化版本、从别人机器拷来的配置 ——
    # 以前这几种情况都会"启动失败，找不到 MODEL"，现在自动落到目录里的第一个可用模型。
    _mf_now = str(cfg.get("model_file") or "")
    if not (_ZX.os.path.isfile(_mf_now) and _mf_now.lower().endswith(".gguf")):
        _cands = _ZX.scan_gguf_models(cfg.get("server_exe"), use_cache=False, include_vision=True)
        _non_vl = [m for m in _cands if "-vl" not in m["name"].lower()
                   and "vision" not in m["name"].lower()]
        _pick = (_non_vl or _cands or [None])[0]
        if _pick:
            cfg["model_file"] = _pick["path"]
            _ZX.logging.warning("主模型文件不存在，已自动改用: %s",
                            _ZX.os.path.basename(_pick["path"]))
            _did_migrate = True
        else:
            _ZX.logging.error("主模型文件不存在，且 %s 下也没扫到可用的 .gguf",
                          _ZX.models_dir_of(cfg.get("server_exe")))

    if _did_migrate:
        try:
            _ZX.save_json_atomic(_ZX.CONFIG_FILE, cfg)
        except Exception as e:
            _ZX.logging.error("写回迁移后的配置失败: %s", e)
    return cfg
