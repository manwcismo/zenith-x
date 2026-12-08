# -*- coding: utf-8 -*-
# 由 ZenithX.py 抽出的媒体服务：MediaService（Stable Diffusion / ComfyUI 视频）。
# 模块级依赖不直接 import，统一走 _ZX.<name> 读宿主的当前值，
# 这样 ZenithX.py 里对 CFG / DATA_DIR 等的重新绑定依然生效。

_ZX = None


def bind(host):
    global _ZX
    _ZX = host


class MediaService:
    """图片生成（SD WebUI/Forge 兼容接口）与视频生成（ComfyUI）的本地代理。"""

    def __init__(self):
        self.jobs = {}

    # ---------- 基础工具 ----------
    def _http(self, url, payload=None, method="GET", timeout=300):
        headers = {"Content-Type": "application/json"}
        data = None
        if payload is not None:
            data = _ZX.json.dumps(payload).encode("utf-8")
        req = _ZX.urllib.request.Request(url, data=data, headers=headers, method=method)
        with _ZX.urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
        return raw

    def save_bytes(self, data, ext):
        ext = ext.lower().lstrip(".")
        name = _ZX.time.strftime("%Y%m%d_%H%M%S_") + _ZX.uuid.uuid4().hex[:8] + "." + ext
        path = _ZX.os.path.join(_ZX.MEDIA_DIR, name)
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
            data = _ZX.base64.b64decode(b64, validate=True)
        except Exception:
            # 有些 base64 带换行/空格，宽松模式再试一次；仍失败就报错
            try:
                data = _ZX.base64.b64decode(b64)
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
        # /api/meta 每次都会问到 sd_info：端口没开时探测至少 0.5s（防火墙拦 SYN）。
        # Forge 是否在线是分钟级的状态，加 10s TTL 缓存，不抖这一下。
        _now = _ZX.time.time()
        _c = getattr(self, "_sd_info_cache", None)
        if _c and (_now - _c[0]) < 10:
            return _c[1]
        result = self._sd_info_uncached()
        self._sd_info_cache = (_now, result)
        return result

    def _sd_info_uncached(self):
        base = _ZX.CFG.get("sd_url", "http://127.0.0.1:7860").rstrip("/")
        # 端口没开时本机 loopback 要 ~2 秒才回 10061（防火墙），/api/meta 每次都白等这段时间。
        # 先用 0.5s 短超时探一次端口，不通就直接判定不可用。
        try:
            _u = _ZX.urllib.parse.urlsplit(base)
            _h = _u.hostname or "127.0.0.1"
            _p = _u.port or 7860
            with _ZX.socket.socket(_ZX.socket.AF_INET, _ZX.socket.SOCK_STREAM) as _sk:
                _sk.settimeout(0.5)
                if _sk.connect_ex((_h, _p)) != 0:
                    return {"available": False, "error": "画图服务端口未监听", "models": [], "samplers": []}
        except Exception:
            pass
        try:
            models = _ZX.json.loads(self._http(base + "/sdapi/v1/sd-models", timeout=10))
            samplers = _ZX.json.loads(self._http(base + "/sdapi/v1/samplers", timeout=10))
            return {
                "available": True,
                "models": [m.get("model_name", m.get("title", "")) for m in models],
                "samplers": [s.get("name", "") for s in samplers],
            }
        except Exception as e:
            return {"available": False, "error": str(e), "models": [], "samplers": []}

    def _sd_call(self, endpoint, payload):
        base = _ZX.CFG.get("sd_url", "http://127.0.0.1:7860").rstrip("/")
        try:
            raw = self._http(base + endpoint, payload, method="POST", timeout=600)
            data = _ZX.json.loads(raw.decode("utf-8"))
            urls = []
            for img in data.get("images", []):
                # A1111 返回纯 base64（无 data 头），个别分支带 data:image 头
                if "," in img[:40] and img.startswith("data:"):
                    urls.append(self.save_data_url(img))
                else:
                    urls.append(self.save_bytes(_ZX.base64.b64decode(img), ".png"))
            return {"ok": True, "images": urls}
        except _ZX.urllib.error.HTTPError as e:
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
            return _ZX.base64.b64encode(buf.getvalue()).decode()
        except Exception:
            return _ZX.base64.b64encode(data).decode()

    def sd_img2img(self, p):
        init = []
        for img in p.get("images", [])[:1]:
            if img.startswith("/media/"):
                with open(_ZX.os.path.join(_ZX.MEDIA_DIR, _ZX.os.path.basename(img)), "rb") as f:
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
        path = _ZX.T2V_WF_FILE if kind == "t2v" else _ZX.I2V_WF_FILE
        try:
            with open(path, "r", encoding="utf-8") as f:
                return _ZX.json.load(f)
        except Exception:
            return _ZX.json.loads(_ZX.json.dumps(_ZX.DEFAULT_T2V_WORKFLOW if kind == "t2v" else _ZX.DEFAULT_I2V_WORKFLOW))

    def save_workflow(self, kind, wf):
        path = _ZX.T2V_WF_FILE if kind == "t2v" else _ZX.I2V_WF_FILE
        if not isinstance(wf, dict) or not wf:
            # 绝不把 None/空对象写进工作流文件：那会永久破坏用户手调的流程
            raise ValueError("workflow 必须是非空 JSON 对象")
        _ZX.save_json_atomic(path, wf)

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
        return _ZX.CFG.get("comfy_url", "http://127.0.0.1:8188").rstrip("/") + path

    def comfy_upload(self, image):
        """上传图片到 ComfyUI input 目录，返回文件名。"""
        if image.startswith("/media/"):
            fpath = _ZX.os.path.join(_ZX.MEDIA_DIR, _ZX.os.path.basename(image))
            with open(fpath, "rb") as f:
                data = f.read()
            ext = _ZX.os.path.splitext(fpath)[1].lstrip(".") or "png"
        else:
            data, ext = self.parse_data_url(image)
        filename = "qwen_" + _ZX.uuid.uuid4().hex[:10] + "." + ext
        boundary = "----qwencustomer" + _ZX.uuid.uuid4().hex
        body = b""
        body += ("--" + boundary + "\r\n").encode()
        body += ('Content-Disposition: form-data; name="image"; filename="' + filename + '"\r\n').encode()
        body += ("Content-Type: image/" + ext + "\r\n\r\n").encode()
        body += data + b"\r\n"
        body += ("--" + boundary + '\r\nContent-Disposition: form-data; name="overwrite"\r\n\r\ntrue\r\n').encode()
        body += ("--" + boundary + "--\r\n").encode()
        req = _ZX.urllib.request.Request(
            self._comfy_url("/upload/image"), data=body,
            headers={"Content-Type": "multipart/form-data; boundary=" + boundary}, method="POST")
        with _ZX.urllib.request.urlopen(req, timeout=60) as r:
            return _ZX.json.loads(r.read())["name"]

    def comfy_queue(self, kind, p):
        base = _ZX.CFG.get("comfy_url", "http://127.0.0.1:8188").rstrip("/")
        params = {
            "prompt": p.get("prompt", ""),
            "negative": p.get("negative", _ZX.DEFAULT_NEGATIVE),
            "width": int(p.get("width", 832)),
            "height": int(p.get("height", 480)),
            "frames": int(p.get("frames", 33)),
            "fps": int(p.get("fps", 16)),
            "seed": int(p.get("seed", 0)) or _ZX.uuid.uuid4().int % 2_000_000_000,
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
            d = _ZX.json.loads(raw.decode("utf-8"))
            pid = d.get("prompt_id")
            if not pid:
                return {"ok": False, "error": "ComfyUI 未返回任务 ID：" + _ZX.json.dumps(d, ensure_ascii=False)[:400]}
            self.jobs[pid] = {"kind": kind, "queued_at": _ZX.time.time()}
            return {"ok": True, "prompt_id": pid}
        except _ZX.urllib.error.HTTPError as e:
            return {"ok": False, "error": "ComfyUI 工作流校验失败（模型/节点缺失？可在设置里替换为你自己的 API 工作流）：" + e.read().decode("utf-8", "ignore")[:600]}
        except Exception as e:
            return {"ok": False, "error": "无法连接 ComfyUI（默认地址 127.0.0.1:8188）：" + str(e)}

    def comfy_poll(self, pid):
        try:
            raw = self._http(self._comfy_url("/history/" + _ZX.urllib.parse.quote(pid)), timeout=30)
            hist = _ZX.json.loads(raw.decode("utf-8"))
        except Exception as e:
            return {"done": False, "stage": "running", "error": str(e)}
        entry = hist.get(pid)
        if not entry:
            return {"done": False, "stage": "running"}
        status = entry.get("status", {})
        if status.get("status_str") == "error":
            self.jobs.pop(pid, None)          # 任务已终结：jobs 只用于排障，不能一直涨
            return {"done": True, "error": "ComfyUI 执行出错，请查看 ComfyUI 控制台"}
        outputs = entry.get("outputs", {})
        media = []
        for _node, out in outputs.items():
            for key in ("images", "gifs"):
                for item in out.get(key, []) or []:
                    fname = item.get("filename", "")
                    if not fname:
                        continue
                    qs = _ZX.urllib.parse.urlencode({
                        "filename": fname,
                        "subfolder": item.get("subfolder", ""),
                        "type": item.get("type", "output"),
                    })
                    try:
                        data = self._http(self._comfy_url("/view?" + qs), timeout=120)
                        ext = _ZX.os.path.splitext(fname)[1].lstrip(".") or "webp"
                        url = self.save_bytes(data, ext)
                        mtype = "video" if ext.lower() in ("mp4", "webm", "mov", "mkv") else "image"
                        media.append({"type": mtype, "url": url})
                    except Exception as e:
                        _ZX.logging.error(f"下载 ComfyUI 产物失败: {e}")
        if media:
            self.jobs.pop(pid, None)
            return {"done": True, "media": media}
        return {"done": False, "stage": "encoding"}
