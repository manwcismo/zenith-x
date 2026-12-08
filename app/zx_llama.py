# -*- coding: utf-8 -*-
# 由 ZenithX.py 抽出的本地模型服务管理：LlamaServerManager。
# 模块级依赖不直接 import，统一走 _ZX.<name> 读宿主的当前值，
# 这样 ZenithX.py 里对 CFG / DATA_DIR 等的重新绑定依然生效。

_ZX = None


def _read_effort_for_model(effort, model_path):
    """把界面上选的"推理等级"翻译成**这个模型的 chat template 真正认的词**。

    不同模型认的词不一样，而且一旦对不上就 raise_exception，整个请求直接 400，
    用户只看到一段 Jinja 堆栈（实测截图里的 "Unexpected reasoning effort"）：

      · gpt-oss / Harmony : minimal / low / medium / high
      · Qwen3.x           : low / medium / xhigh        ← 没有 high，最高档叫 xhigh

    Qwen3.8 模板源码原文：
        {%- if resolved_reasoning_effort not in ('xhigh', 'medium', 'low') %}
            {{- raise_exception('Unexpected reasoning effort ' ~ reasoning_effort ...) }}

    所以"高"要翻成 xhigh；认不出来的模型一律不传，让模型用它自己的默认值 ——
    宁可不调这个旋钮，也不能让一句参数把整个对话打成 400。
    """
    e = (effort or "").strip().lower()
    if not e:
        return ""
    name = _ZX.os.path.basename(model_path or "").lower()
    if "gpt-oss" in name or "harmony" in name:
        return e if e in ("minimal", "low", "medium", "high") else ""
    if "qwen3" in name:
        if e in ("low", "medium", "xhigh"):
            return e
        if e in ("high", "max"):
            return "xhigh"        # 用户点"高/Max"就是想要最强
        if e in ("minimal", "off", "none", "关"):
            return "low"          # Qwen3 没有"不思考"这一档，退到最低
        return ""
    return ""                     # 不认识的模型：不传，别赌


def bind(host):
    global _ZX
    _ZX = host


class LlamaServerManager:
    def __init__(self):
        self.process = None
        self.is_running = False
        self.started_at = None
        self.restarting = False
        self.err_log = None
        self._crash_count = 0
        self._auto_restart_on = True
        self._start_lock = _ZX.threading.Lock()   # 防止并发重复拉起同一个模型进程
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
        port = port or _ZX.CFG["port"]
        with _ZX.socket.socket(_ZX.socket.AF_INET, _ZX.socket.SOCK_STREAM) as s:
            # 0.25s：回环上已监听的端口 connect 都是毫秒级返回；端口没开时这台机器
            # （防火墙拦 SYN）要吃满超时才返回，0.5s 就是每探一次白等半秒。
            # /api/cockpit 前端每秒轮询，status() 里探测次数一多，handler 就常驻卡在探测上。
            s.settimeout(0.25)
            return s.connect_ex((_ZX.CFG["host"], port)) == 0

    def build_cmd(self):
        # 自适应：先按模型结构 + 当前真实可用显存算一次，再拼命令。
        # 算不出来（没装模块/读不到显存）就退回配置里的固定值，不阻塞启动。
        _plan = self._plan_params()
        _ctx = int(_plan["ctx"]) if _plan else int(_ZX.CFG["ctx_size"])
        cmd = [
            _ZX.CFG["server_exe"], "-m", _ZX.CFG["model_file"],
            "--host", _ZX.CFG["host"], "--port", str(_ZX.CFG["port"]),
            "-ngl", str(_ZX.CFG["gpu_layers"]), "-c", str(_ctx),
            "--parallel", str(_ZX.CFG["parallel"]),
            "--batch-size", str(_ZX.CFG["batch_size"]),
            "--ubatch-size", str(_ZX.CFG["ubatch_size"]),
            "--cache-type-k", _ZX.CFG["cache_k"],
            "--cache-type-v", _ZX.CFG["cache_v"],
        ]
        # 线程数：默认按机器算，别让 llama.cpp 自己决定。
        # 它默认把逻辑核全开，而这台机器（8P+16E）上全开恰好是最慢的：
        # 预填充 48.6 t/s vs 16 线程 113 t/s —— 首字延迟直接差一倍多。
        _t, _ = _ZX._eff_threads()
        if _t > 0:
            cmd += ["-t", str(_t)]
        _tb = int(_ZX.CFG.get("threads_batch") or 0) or _t
        if _tb > 0:
            cmd += ["-tb", str(_tb)]
        # 前缀复用：多轮对话里历史被裁掉一段后，靠它保住没失效的那截 KV，
        # 而不是从第一个 token 重新算。
        try:
            _cr = int(_ZX.CFG.get("cache_reuse") or 0)
            if _cr > 0:
                cmd += ["--cache-reuse", str(_cr)]
        except Exception:
            pass
        if _ZX.CFG.get("mlock"):
            cmd += ["--mlock"]
        if _ZX.CFG["flash_attn"]:
            cmd += ["-fa", "on"]
        if _ZX.CFG["jinja"]:
            cmd += ["--jinja"]
        _eff = _read_effort_for_model(_ZX.CFG.get("reasoning_effort"),
                                      _ZX.CFG.get("model_file"))
        if _eff:
            cmd += ["--reasoning-effort", _eff]
        # 思考 token 硬预算：-1 不限制，0 立即结束思考，N>0 最多想 N 个 token
        if _ZX.CFG.get("reasoning_budget") is not None:
            cmd += ["--reasoning-budget", str(int(_ZX.CFG["reasoning_budget"]))]
        if _ZX.CFG.get("mmproj_on_main") and _ZX.CFG.get("mmproj") and _ZX.os.path.exists(_ZX.CFG["mmproj"]):
            cmd += ["--mmproj", _ZX.CFG["mmproj"]]
        if _ZX.CFG.get("lora_path") and _ZX.os.path.exists(_ZX.CFG["lora_path"]):
            cmd += ["--lora", _ZX.CFG["lora_path"]]
        _extra = list(_ZX.CFG.get("extra_args") or [])
        if _plan:
            # 用算出来的专家 offload 层数覆盖配置里那个固定值
            _extra = _ZX._set_flag_value(_extra, "--n-cpu-moe", str(_plan["ncmoe"]))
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
            if _ZX.zx_autotune is None or not _ZX.CFG.get("auto_tune", True):
                return None
            total, free = _ZX.zx_autotune.gpu_vram()
            if not free:
                return None
            plan = _ZX.zx_autotune.plan(
                _ZX.CFG["model_file"], int(_ZX.CFG["ctx_size"]), total or 0, free,
                _ZX.CFG.get("cache_k") or "q8_0",
            )
            if not plan or not plan.get("ok"):
                return None
            # OOM 降级过的下限不能被自适应又拉回去，否则会反复撞墙
            _floor = int(_ZX.CFG.get("_ncmoe_floor") or 0)
            if _floor and int(plan["ncmoe"]) < _floor:
                plan["ncmoe"] = min(_floor, int(plan.get("n_layer") or _floor))
                plan.setdefault("notes", []).append(f"沿用降级下限 {_floor} 层")
            self.last_tune = plan["notes"][-1] if plan.get("notes") else ""
            self.last_plan = plan
            _ZX.logging.info("[自适应] %s", self.last_tune)
            return plan
        except Exception as _e:
            _ZX.logging.error("自适应参数计算失败，沿用固定参数: %s", _e)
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
            _ZX.logging.info("端口已被占用，复用现有模型服务。")
            # 注意：这里不设置 is_running=True。复用的是外部进程，我们没有它的句柄，
            # 一旦它退出，status() 会永远报告 running=true 而实际端口已关闭。
            self.started_at = _ZX.time.time()
            return
        if not _ZX.os.path.exists(_ZX.CFG["server_exe"]):
            _ZX.logging.error(f"启动失败: 找不到 llama-server。EXE: {_ZX.CFG['server_exe']}")
            return
        # 模型文件被删/改名时不再直接摆烂：扫一遍 models 目录，捡一个能用的顶上，
        # 顺手写回配置，下次启动也就不用再找。这就是"只要有模型就能启动"。
        if not _ZX.os.path.isfile(str(_ZX.CFG.get("model_file") or "")):
            _cands = _ZX.scan_gguf_models(_ZX.CFG.get("server_exe"), use_cache=False, include_vision=True)
            _non_vl = [m for m in _cands if "-vl" not in m["name"].lower()
                       and "vision" not in m["name"].lower()]
            _pick = (_non_vl or _cands or [None])[0]
            if not _pick:
                _ZX.logging.error("启动失败: 配置的模型不存在，且 %s 下没有可用的 .gguf",
                              _ZX.models_dir_of(_ZX.CFG.get("server_exe")))
                return
            with _ZX.CFG_LOCK:
                _ZX.CFG["model_file"] = _pick["path"]
                try:
                    _ZX.save_json_atomic(_ZX.CONFIG_FILE, dict(_ZX.CFG))
                except Exception as e:
                    _ZX.logging.error("写回自动发现的模型失败: %s", e)
            _ZX.logging.warning("配置的模型不存在，已自动改用: %s", _ZX.os.path.basename(_pick["path"]))
        _ZX.logging.info("正在后台启动本地模型...")
        cmd = self.build_cmd()          # 放在 try 内，配置有问题时不会让调用方崩溃
        exe_dir = _ZX.os.path.dirname(_ZX.CFG["server_exe"])
        try:
            self._close_err_log()
            _log_path = _ZX.os.path.join(_ZX.DATA_DIR, "llama_error.log")
            # 记下启动前的日志长度：失败时只看"这次"新写的部分，
            # 否则上一次运行留下的 OOM 记录会让每次启动都误判成显存不足。
            try:
                self._err_offset = _ZX.os.path.getsize(_log_path)
            except Exception:
                self._err_offset = 0
            try:
                self.err_log = open(_log_path, "ab", buffering=0)
            except Exception:
                self.err_log = None
            kwargs = dict(cwd=exe_dir, stdout=self.err_log or _ZX.subprocess.DEVNULL,
                          stderr=self.err_log or _ZX.subprocess.DEVNULL)
            if _ZX.sys.platform == "win32":
                kwargs["creationflags"] = _ZX.subprocess.CREATE_NO_WINDOW
            proc = _ZX.subprocess.Popen(cmd, **kwargs)
            self.process = proc
            self.is_running = True
            self.started_at = _ZX.time.time()
            _ZX.logging.info("模型进程已启动，等待端口响应...")
            _ZX.threading.Thread(target=self._watchdog, daemon=True).start()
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
                    _ready = _ZX.time.time() - (self.started_at or _ZX.time.time())
                    _ZX.logging.info("模型服务已就绪！耗时 %.1f 秒", _ready)
                    self._remember_boot(_ready)
                    self._crash_count = 0   # 成功跑起来就清掉崩溃计数
                    # 端口通了不等于"第一次提问会快"。
                    # 实测：模型刚加载后的第一个请求，CUDA 图还没建好
                    # （日志里 graphs reused = 1），预填充只有 66-140 tok/s，
                    # 一个 3342 token 的 prompt 要 24 秒 —— 用户体感就是"卡死/断掉"。
                    # 这里在后台主动热身，把建图代价提前付掉，用户第一次提问就是快的。
                    _ZX.threading.Thread(target=self._warmup, daemon=True).start()
                    return
                if proc.poll() is not None:
                    # 端口没开就退了：最常见的原因是上下文/层数太激进把显存撑爆，
                    # 或者换了主模型后 mmproj 还挂着旧的投影文件。
                    # 读这次新增的日志，认得出就自动改参数重来，而不是直接放弃。
                    if self._try_mmproj_fallback():
                        return self.start_server()
                    if self._try_oom_fallback():
                        return self.start_server()
                    _ZX.logging.error("模型进程意外退出（非显存原因，或已降到最低档）。")
                    self.is_running = False
                    return
                _ZX.time.sleep(0.1)
            _ZX.logging.warning("模型加载超时。")
        except Exception as e:
            _ZX.logging.error(f"启动模型异常: {e}")

    def _health_ok(self):
        """端口开了 ≠ 模型能用：llama-server 是先监听、后加载权重，
        加载期间 /health 返回 503。只有 200 + "ok" 才算真正就绪。"""
        try:
            with _ZX.urllib.request.urlopen(
                    f"http://127.0.0.1:{_ZX.CFG['port']}/health", timeout=2) as r:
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
            tail = _ZX._read_from(_ZX.os.path.join(_ZX.DATA_DIR, "llama_error.log"),
                              self._err_offset).lower()
            if not any(h in tail for h in _ZX._MMPROJ_HINTS):
                return False
            if not (_ZX.CFG.get("mmproj_on_main") and _ZX.CFG.get("mmproj")):
                return False
            with _ZX.CFG_LOCK:
                _ZX.CFG["mmproj_on_main"] = False
                try:
                    _ZX.save_json_atomic(_ZX.CONFIG_FILE, dict(_ZX.CFG))
                except Exception as e:
                    _ZX.logging.error("写回 mmproj 配置失败: %s", e)
            self.last_downgrade = ("主模型与 mmproj 投影文件不匹配，"
                                   "已自动关闭「mmproj 挂主模型」，识图请用独立视觉服务")
            _ZX.logging.warning(self.last_downgrade + "，正在重试…")
            try:
                if self.process and self.process.poll() is None:
                    self.process.kill()
            except Exception:
                pass
            self.is_running = False
            _ZX.time.sleep(1.0)
            return True
        except Exception as e:
            _ZX.logging.error("mmproj 自动降级判断失败: %s", e)
            return False

    def _try_oom_fallback(self):
        """检测到显存不足时，退一档参数并返回 True（调用方据此重启一次）。

        降级顺序只动两个真正吃显存的量：上下文窗口、MoE 专家放 CPU 的层数。
        其它参数（ngl / KV 量化 / flash-attn）保持不变 —— 它们已经是本机能给的最优值。
        """
        try:
            tail = _ZX._read_from(_ZX.os.path.join(_ZX.DATA_DIR, "llama_error.log"), self._err_offset)
            if not _ZX._looks_like_oom(tail):
                return False
            cur = int(_ZX.CFG.get("ctx_size") or 0)
            nxt = next((c for c in _ZX._FALLBACK_CTX if c < cur), None)
            if nxt is None:
                _ZX.logging.error("显存不足，且上下文已降到最低档（%s），不再重试。" % cur)
                return False
            _ZX.CFG["ctx_size"] = nxt
            # 降到 16K 还不行，就把更多专家挪到内存里（牺牲速度换能跑起来）
            if nxt <= 16384:
                _ZX._bump_cpu_moe(_ZX.CFG, 8)
                # 自适应会按显存重新算 n-cpu-moe，可能又算回小值再次 OOM。
                # 记一个下限，让自适应只往上加、不往回退。
                try:
                    _base = int((getattr(self, "last_plan", None) or {}).get("ncmoe") or _ZX._cfg_ncmoe(_ZX.CFG) or 24)
                    _ZX.CFG["_ncmoe_floor"] = max(int(_ZX.CFG.get("_ncmoe_floor") or 0), _base + 8)
                except Exception:
                    pass
            self.last_downgrade = "显存不足：上下文已自动降到 %d（KV 量化 q8_0 保持不变）" % nxt
            _ZX.logging.warning(self.last_downgrade + "，正在用降级参数重试…")
            try:
                if self.process and self.process.poll() is None:
                    self.process.kill()
            except Exception:
                pass
            self.is_running = False
            _ZX.time.sleep(1.0)
            return True
        except Exception as e:
            _ZX.logging.error("自动降级判断失败: %s" % e)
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
            url = f"http://127.0.0.1:{_ZX.CFG['port']}/v1/chat/completions"
            data = _ZX.json.dumps(payload).encode("utf-8")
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
                    with _u.urlopen(f"http://127.0.0.1:{_ZX.CFG['port']}/health", timeout=3) as r:
                        if int(getattr(r, "status", 200)) == 200:
                            body = r.read()
                            if b'"ok"' in body or b"loading" not in body:
                                break
                except Exception:
                    pass
                _ZX.time.sleep(0.2)
            t0 = _ZX.time.time()
            try:
                _post(_msg("你好"))
            except Exception as e:
                _ZX.logging.info(f"热身（最小档）跳过: {e}")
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
                _ZX.logging.info(f"热身（带工具）跳过: {e}")
            _ZX.logging.info(f"最小热身完成，用时 {_ZX.time.time()-t0:.1f} 秒")
        except Exception as e:
            _ZX.logging.info(f"热身整体跳过: {e}")
        # 长提示热身放到后台，等确认没人用再动手
        try:
            _ZX.threading.Thread(target=self._idle_warm, daemon=True).start()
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
        deadline = _ZX.time.time() + 300
        # 先等一会儿：用户大概率正在打字，把这段死时间用来热身最划算
        while _ZX.time.time() < deadline:
            _ZX.time.sleep(5)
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
                _ZX.logging.info("热身（长提示）跳过：已经有对话在用这个模型了")
                return
            idle = _ZX.time.time() - max(self.last_active or 0, self.started_at or 0)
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
        t0 = _ZX.time.time()
        try:
            req = _u.Request("http://127.0.0.1:%s/v1/chat/completions" % _ZX.CFG["port"],
                             data=_ZX.json.dumps(payload).encode("utf-8"),
                             headers={"Content-Type": "application/json"})
            with _u.urlopen(req, timeout=180) as r:
                r.read()
            _ZX.logging.info("空闲长提示热身完成，用时 %.1f 秒（此后首字延迟按短提示算）",
                         _ZX.time.time() - t0)
            return True
        except Exception as e:
            _ZX.logging.info("空闲长提示热身跳过: %s", e)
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
        elapsed = (_ZX.time.time() - (self.started_at or _ZX.time.time()))
        self.is_running = False
        if elapsed < 15:
            self._crash_count += 1
        else:
            self._crash_count = 0
        if self._crash_count >= 3:
            _ZX.logging.error("模型进程连续快速崩溃，停止自动重启。详见 zx_data/llama_error.log")
            return
        _ZX.logging.warning(f"检测到模型进程退出，{5}秒后自动重启...")
        _ZX.time.sleep(5)
        if self.process is proc and not self.is_port_open():
            self.process = None
            self._close_err_log()      # 重启会重新打开日志，先释放旧句柄
            self.start_server()

    def kill_port_owner(self, port=None):
        """按端口结束持有者。外部（keepalive/手动）拉起的实例也必须能停，
        否则改 --reasoning-budget 只会被 start_server 的"端口已占用"分支复用掉，永远不生效。"""
        port = port or _ZX.CFG["port"]
        killed = []
        try:
            flags = 0x08000000 if _ZX.os.name == "nt" else 0
            out = _ZX.subprocess.run(
                ["powershell", "-NoProfile", "-Command",
                 f"(Get-NetTCPConnection -State Listen -LocalPort {port} -ErrorAction SilentlyContinue).OwningProcess"],
                capture_output=True, text=True, timeout=25, creationflags=flags)
            pids = {x.strip() for x in (out.stdout or "").splitlines() if x.strip().isdigit()}
            for one in pids:
                # 只杀 llama-server：8080 万一被别的服务占了，不能连坐
                try:
                    q = _ZX.subprocess.run(["tasklist", "/FI", "PID eq " + one, "/FO", "CSV", "/NH"],
                                       capture_output=True, text=True, timeout=15,
                                       creationflags=flags)
                    if "llama-server" not in (q.stdout or "").lower():
                        _ZX.logging.warning("端口 %s 的持有者 pid=%s 不是 llama-server，跳过", port, one)
                        continue
                except Exception:
                    pass
                _ZX.subprocess.run(["taskkill", "/F", "/PID", one],
                               capture_output=True, timeout=15, creationflags=flags)
                killed.append(one)
                _ZX.logging.info(f"已按端口停止模型服务 pid={one} (port={port})")
        except Exception as e:
            _ZX.logging.error(f"按端口停止失败: {e}")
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
        _ZX.logging.info("模型服务已关闭。")

    # ---------- 空闲自动卸载：不用就退，把显存还给系统 ----------
    def touch(self, why=""):
        """记一次真实活动。前端发消息、或 /slots 的 id_task 前进时调用。"""
        self.last_active = _ZX.time.time()

    def _slots_marker(self):
        """读 llama-server 的 /slots，返回 (id_task, busy)。

        前端是直连 8080 的，app 看不到那些请求，只能靠这个判断是不是真的在用
        （读不到就返回 None，宁可多占一会儿也不误卸）。
        """
        try:
            host = _ZX.CFG.get("host", "127.0.0.1")
            port = int(_ZX.CFG.get("port", 8080))
            with _ZX.urllib.request.urlopen("http://%s:%s/slots" % (host, port), timeout=3) as r:
                data = _ZX.json.loads(r.read().decode("utf-8"))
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
        self._idle_thread = _ZX.threading.Thread(target=self._idle_loop, daemon=True)
        self._idle_thread.start()
        _n = int(_ZX.CFG.get("idle_unload_min") or 0)
        _ZX.logging.info("空闲卸载看门狗已启动（阈值 %s 分钟）", _n if _n > 0 else "永不")

    def _idle_loop(self):
        while not self._idle_stop:
            _ZX.time.sleep(20)
            try:
                n = int(_ZX.CFG.get("idle_unload_min") or 0)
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
                if base and (_ZX.time.time() - base) > n * 60:
                    _ZX.logging.info("模型空闲超过 %s 分钟，自动卸载释放显存", n)
                    self.unload_model("idle")
            except Exception as e:
                _ZX.logging.error("空闲看门狗异常: %s", e)

    def unload_model(self, reason="idle"):
        """停掉模型。外部拉起的也按端口停 —— 用户要的就是"别占我后台"。"""
        self.stop_server()
        if self.is_port_open():
            self.kill_port_owner()
        self.unloaded_reason = reason
        self.last_active = 0.0
        self._last_id_task = None
        _ZX.logging.info("模型已卸载（%s）", reason)

    def switch_restart(self, wait_release=True):
        """换模型专用重启：干净地停 → 清端口遗留 → 起新的，全程持有 restarting 互斥。

        为什么不能像以前那样在路由里直接 kill_port_owner() + restart_server()：
        kill_port_owner() 是"按端口杀进程"，它不会清 self.process 引用，
        看门狗一看进程没了，就判定成崩溃、安排 5 秒后自动重启；与此同时切换
        流程自己也在 start_server —— 两个启动撞在一起，一个把另一个踢掉，
        用户看到的是一次 57 秒的加载里被浪费掉 20 秒（实测 27B 模型）。

        这里先走 stop_server()（它会把 self.process 置空，看门狗就不会误判），
        再用 kill_port_owner() 兜底清掉外部拉起的遗留实例，最后等端口真的放开。
        """
        if self.restarting:
            _ZX.logging.info("切换模型：已有重启在进行，忽略本次")
            return False
        self.restarting = True
        self._eta_cache = None       # 换了模型，旧的加载耗时估算立刻作废

        def _do():
            try:
                self.stop_server()
                # 换模型先把独立视觉服务停掉：12G 显存跑 27B 主模型本来就没余量，
                # 视觉服务（8082）还挂着 1.9G 权重的话，新模型加载期大概率 OOM 走降级。
                try:
                    _ZX.vision_manager.stop_server()
                except Exception:
                    pass
                self.kill_port_owner()
                if wait_release:
                    # 等端口释放，否则 start_server 会走"端口已占用 → 复用"分支，
                    # 新参数一行都不生效，用户会以为"换了模型没变化"
                    for _ in range(40):
                        if not self.is_port_open():
                            break
                        _ZX.time.sleep(0.25)
                self.start_server()
            except Exception as e:
                _ZX.logging.error(f"切换模型重启失败: {e}")
            finally:
                self.restarting = False

        _ZX.threading.Thread(target=_do, daemon=True).start()
        return True

    def restart_server(self):
        if self.restarting:
            return False
        self.restarting = True
        def _do():
            try:
                self.stop_server()
                _ZX.time.sleep(2)
                self.start_server()
            except Exception as e:
                # 必须捕获：否则 restarting 永远为 True，之后所有 /api/restart 都会返回 ok:false
                _ZX.logging.error(f"重启模型服务失败: {e}")
            finally:
                self.restarting = False
        _ZX.threading.Thread(target=_do, daemon=True).start()
        return True

    def _boot_stats_path(self):
        return _ZX.os.path.join(_ZX.DATA_DIR, "boot_stats.json")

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
                got = float(_ZX.json.load(f).get("avg_ready") or 0)
            if 1.0 <= got <= 600:
                v = got
        except Exception:
            pass
        # 历史均值只代表"上一个模型"。刚从小模型换成 27B 时，那条 3.8 秒的
        # 旧记录还在，界面就会一直喊"马上就好"，而实际要等将近一分钟。
        # 所以再按**当前模型体积**给一个下限：实测 1.8G≈4 秒、16.7G≈57 秒，
        # 大致 3.5 秒/GB（含权重读盘 + 显存搬运 + KV 分配）。
        try:
            size_gb = self._model_size_gb()
            if size_gb:
                v = max(v, min(180.0, size_gb * 3.5))
        except Exception:
            pass
        self._eta_cache = v
        return v

    def _model_size_gb(self):
        """当前模型的体积（GB）。读不到就返回 0，不猜。"""
        try:
            mf = _ZX.CFG.get("model_file") or ""
            if mf and _ZX.os.path.isfile(mf):
                return _ZX.os.path.getsize(mf) / float(1024 ** 3)
        except Exception:
            pass
        return 0.0

    def _remember_boot(self, seconds):
        """记下这次的真实加载耗时，下次的进度提示就更贴近实际。"""
        try:
            if not (1.0 <= seconds <= 600):
                return
            avg = self.load_eta()
            new = seconds if avg <= 0 else (avg * 0.6 + seconds * 0.4)
            _ZX.save_json_atomic(self._boot_stats_path(),
                             {"avg_ready": round(new, 2), "last_ready": round(seconds, 2)})
            self._eta_cache = new
        except Exception as e:
            _ZX.logging.info("记录加载耗时失败: %s", e)

    def _port_open_cached(self):
        """status() 专用的端口探测缓存，TTL 按状态自适应。

        端口没开时本机防火墙是丢 SYN，connect 要吃掉整个 0.25 秒超时。
        驾驶舱每 2 秒轮询一次 status()，所以固定 1.5 秒的缓存等于没缓存 ——
        每次轮询都正好过期。按状态分开：

          端口开着       0.5s   探测本身是毫秒级，缓存只是为了合并并发
          加载中         1.0s   进度条要跟手，不能等太久
          没在加载       5.0s   模型已卸载/外部实例，状态分钟级才变一次
                                 → 空闲时的探测开销从 12% 单核降到 5%

        只在 status() 里用：start_server() 等端口时是 0.1 秒一轮的真实探测，
        套上缓存会把"就绪"的发现推迟，那是实打实的启动变慢。
        """
        now = _ZX.time.time()
        c = getattr(self, "_port_cache", None)
        if c:
            if c[1]:
                ttl = 0.5
            elif self.started_at:
                ttl = 1.0
            else:
                ttl = 5.0
            if (now - c[0]) < ttl:
                return c[1]
        val = self.is_port_open()
        self._port_cache = (now, val)
        return val

    def status(self):
        # 端口只探一次。原实现里 running / idle_seconds / loading / load_elapsed
        # 各自独立调 is_port_open()，模型没起来时一次 status() 要吃 3~6 个探测 ×
        # 0.5s 超时 —— 而驾驶舱前端每秒轮询一次 cockpit（内部调 status），
        # 等于把 handler 线程常驻按在探测上。各结果字段与原来完全等价。
        port_open = self._port_open_cached()
        running = self.is_running or port_open
        loading = bool(self.started_at and not port_open)
        _base = max(self.last_active or 0, self.started_at or 0)
        return {
            "running": running,
            "port_open": port_open,
            "started_at": self.started_at,
            "restarting": self.restarting,
            "ctx_size": _ZX.CFG.get("ctx_size"),
            "model": _ZX.os.path.basename(_ZX.CFG["model_file"]),
            "model_exists": _ZX.os.path.isfile(str(_ZX.CFG.get("model_file") or "")),
            "port": _ZX.CFG["port"],
            # 本次启动是否因显存不足自动降过档（前端据此提示用户）
            "downgrade": self.last_downgrade,
            # 本次启动按显存算出来的参数结论（为什么是这个 n-cpu-moe）
            "tune": self.last_tune,
            "tune_ncmoe": int((self.last_plan or {}).get("ncmoe") or 0),
            # 空闲卸载：前端据此显示"还有多久自动释放"
            "idle_unload_min": int(_ZX.CFG.get("idle_unload_min") or 0),
            # 基线只认「本进程启动时刻 / 最近一次活跃」；两者都没有（例如服务是外部拉起的）
            # 时不能拿 epoch 0 当基线，否则会算出 1.79e9 秒这种离谱的空闲时长。
            "idle_seconds": int(_ZX.time.time() - _base)
                            if (running and _base > 0) else 0,
            "unloaded_reason": self.unloaded_reason,
            # 连续快速崩溃放弃重启后置位：前端据此显示"启动失败"而不是永远"加载中"
            "crashed": self._crash_count >= 3 and not running,
            # 加载进度：前端据此显示"约还需几秒"，不再写死 11 秒
            "loading": loading,
            "load_elapsed": round(_ZX.time.time() - (self.started_at or _ZX.time.time()), 1)
                            if loading else 0,
            "load_eta": round(self.load_eta(), 1),
        }
