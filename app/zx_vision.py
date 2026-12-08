# -*- coding: utf-8 -*-
# 由 ZenithX.py 抽出的视觉模型服务：VisionServerManager。
# import 期依赖（基类等）：必须在新模块里先拿到，不能等 bind。
from zx_llama import LlamaServerManager
# 模块级依赖不直接 import，统一走 _ZX.<name> 读宿主的当前值，
# 这样 ZenithX.py 里对 CFG / DATA_DIR 等的重新绑定依然生效。

_ZX = None


def bind(host):
    global _ZX
    _ZX = host


class VisionServerManager(LlamaServerManager):
    """独立的视觉模型服务（Qwen2.5-VL / Qwen3-VL 的 GGUF + mmproj），跑在另一个端口。"""

    def is_port_open(self, port=None):
        port = _ZX.CFG.get("vision_port", 8082)
        with _ZX.socket.socket(_ZX.socket.AF_INET, _ZX.socket.SOCK_STREAM) as s:
            s.settimeout(0.5)
            return s.connect_ex((_ZX.CFG["host"], port)) == 0

    def configured(self):
        return bool(_ZX.CFG.get("vision_model") and _ZX.CFG.get("mmproj")
                    and _ZX.os.path.exists(_ZX.CFG["vision_model"])
                    and _ZX.os.path.exists(_ZX.CFG["mmproj"])
                    and _ZX.os.path.exists(_ZX.CFG["server_exe"]))

    def build_cmd(self):
        # 视觉模型上显卡：3B 的 VL + mmproj 只占 2~3G 显存。
        # 但主模型开到 64K 后几乎吃满 12G（实测剩不到 500M），这时再上卡必然 OOM，
        # 所以先看一眼剩余显存，不够就自动退回 CPU —— 识图慢一点，但不会起不来。
        ngl = int(_ZX.CFG.get("vision_gpu_layers", 99) or 0)
        _free = _ZX._gpu_free_mib()
        if ngl > 0 and _free is not None and _free < 3600:
            _ZX.logging.info("显存仅剩 %s MiB，视觉模型本次改用 CPU（避免与主模型抢显存）", _free)
            ngl = 0
        return [
            _ZX.CFG["server_exe"], "-m", _ZX.CFG["vision_model"],
            "--mmproj", _ZX.CFG["mmproj"],
            "--host", _ZX.CFG["host"], "--port", str(_ZX.CFG.get("vision_port", 8082)),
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
                _ZX.threading.Thread(target=self.start_server, daemon=True).start()
        deadline = _ZX.time.time() + timeout
        while _ZX.time.time() < deadline:
            if self.is_port_open():
                return True
            _ZX.time.sleep(0.15)
        return False

    def start_server(self):
        if not self.configured():
            _ZX.logging.info("未配置视觉模型/mmproj，跳过视觉服务。")
            return
        if self.is_port_open():
            self.is_running = True
            return
        # 同样加锁：/api/vision/start 与 /api/vision/ensure 可能同时到达
        with self._start_lock:
            if self.process is not None and self.process.poll() is None:
                _ZX.logging.info("视觉模型已在启动中，跳过重复启动。")
                return
            cmd = self.build_cmd()
        exe_dir = _ZX.os.path.dirname(_ZX.CFG["server_exe"])
        kwargs = dict(cwd=exe_dir, stdout=_ZX.subprocess.DEVNULL, stderr=_ZX.subprocess.DEVNULL)
        if _ZX.sys.platform == "win32":
            kwargs["creationflags"] = _ZX.subprocess.CREATE_NO_WINDOW
        try:
            self.process = _ZX.subprocess.Popen(cmd, **kwargs)
            self.is_running = True
            self.started_at = _ZX.time.time()
            _ZX.logging.info("视觉模型服务启动中...")
            for _ in range(600):
                if self.is_port_open():
                    _ZX.logging.info("视觉模型服务已就绪！")
                    return
                if self.process.poll() is not None:
                    _ZX.logging.error("视觉模型进程意外退出。")
                    self.is_running = False
                    return
                _ZX.time.sleep(0.15)
        except Exception as e:
            _ZX.logging.error(f"启动视觉模型异常: {e}")

    def status(self):
        # 端口探测带缓存，TTL 按状态分开。
        # vision 没启动时，本机防火墙是丢 SYN 而不是回 RST，connect 要吃掉整个
        # 0.5 秒超时；而 /api/meta 与驾驶舱都会问 status()，等于每问一次白等半秒。
        #   端口开着  0.5s（探测本身很快，缓存只为合并并发）
        #   端口关着  5.0s（视觉服务是分钟级状态，不必每问一次都探）
        # 注意：按需拉起走 start_server() 里的 is_port_open()，不经过这个缓存。
        _now = _ZX.time.time()
        _c = getattr(self, "_status_cache", None)
        if _c:
            _ttl = 0.5 if _c[1] else 5.0
            if (_now - _c[0]) < _ttl:
                _running = _c[1]
            else:
                _running = self.is_port_open()
                self._status_cache = (_now, _running)
        else:
            _running = self.is_port_open()
            self._status_cache = (_now, _running)
        return {
            "running": _running,
            "configured": self.configured(),
            "port": _ZX.CFG.get("vision_port", 8082),
            "model": _ZX.os.path.basename(_ZX.CFG.get("vision_model", "")),
            "mmproj": _ZX.os.path.basename(_ZX.CFG.get("mmproj", "")),
            "endpoint": _ZX.CFG.get("vision_endpoint", ""),
        }
