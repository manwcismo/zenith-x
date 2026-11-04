"""ZENITH-X · 多媒体能力（看图 / 生图 / 看视频 / 生视频）

把界面上已有的四个本地服务包装成模型能自己调用的工具：

  understand_image   看图说话、读图中文字        → 独立视觉服务（Qwen-VL）
  generate_image     文字生成图片、按图改图      → SD WebUI / Forge（7860）
  understand_video   看视频内容、总结剧情画面    → OpenCV 抽帧 + 视觉模型
  generate_video     文生视频、图生视频          → ComfyUI（8188）

要点
1. 全部走本机服务，不联网、不上传任何图片视频到外部。
2. 服务没起来时给"怎么启动"的明确错误，而不是抛连接异常让模型瞎猜。
3. 生成类（图/视频）耗时较长且会写文件，必须 approved；
   识别类（图/视频）只读本机已有文件，不需要确认，但仍受权限档约束。
4. 视频识别不能整片塞给模型 —— 视觉模型一次只能吃几张图，
   所以按"均匀抽 N 帧 → 逐帧描述 → 汇总"来做，N 有上限。

依赖都是本机已有的：Pillow、opencv-python、llama-server、SD/Forge、ComfyUI。
"""

import os
import time

# 档位常量统一在 zx_tiers 里定义
from zx_tiers import FULL, VIEW_ONLY, WORKSPACE  # noqa: E402

# 一次喂给视觉模型的帧数上限。太多会把 8K 上下文的视觉服务撑爆，
# 而且每帧都要跑一次推理，时间线性增长。
MAX_FRAMES = 8
DEFAULT_FRAMES = 6
FRAME_LONG_EDGE = 768       # 抽出来的帧先缩到长边 768：识别够用且快很多
MAX_VIDEO_SECONDS_SCAN = 600

IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif")
VIDEO_EXTS = (".mp4", ".webm", ".mov", ".mkv", ".avi", ".gif", ".webp")


def normalize_tier(v):
    try:
        n = int(v)
    except Exception:
        return VIEW_ONLY
    return n if n in (VIEW_ONLY, WORKSPACE, FULL) else VIEW_ONLY


# 需要用户确认才会执行（会生成文件 / 耗时长 / 占用显存）
CONFIRM_TOOLS = {"generate_image", "generate_video"}


def _s(d):
    return {"type": "string", "description": d}


def _n(d):
    return {"type": "integer", "description": d}


TOOLS = [
    {"type": "function", "function": {
        "name": "understand_image",
        "description": ("看懂一张本地图片：描述内容、读图中文字、回答关于图的问题。"
                        "path 用本机文件路径或之前生成的 /media/xxx.png。"
                        "问题越具体答得越好（比如\"图里的价格是多少\"比\"这是什么\"好）。"),
        "parameters": {"type": "object", "properties": {
            "path": _s("图片路径或 /media/ 地址"),
            "question": _s("想问这张图什么，留空则做完整描述"),
            "purpose": _s("本次目的")}, "required": ["path"]}}},
    {"type": "function", "function": {
        "name": "generate_image",
        "description": ("用本机 Stable Diffusion 生成图片，返回 /media/ 地址。"
                        "要改已有图片就带 reference_path（图生图）。"
                        "首次调用会自动拉起画图服务，可能要等几十秒到几分钟；"
                        "本机是 CPU 出图，很慢，别连续重试。"),
        "parameters": {"type": "object", "properties": {
            "prompt": _s("画面描述，中文英文都行，越具体越好"),
            "negative": _s("要避免的内容，留空用默认（低质量、模糊、畸形手指等）"),
            "width": _n("宽（默认 768）"), "height": _n("高（默认 768）"),
            "steps": _n("步数（默认 20，越大越细但更慢）"),
            "reference_path": _s("参考图路径，填了就是图生图"),
            "denoise": {"type": "number", "description": "图生图的改动幅度 0-1，越大改得越狠（默认 0.6）"},
            "purpose": _s("本次目的")}, "required": ["prompt"]}}},
    {"type": "function", "function": {
        "name": "understand_video",
        "description": ("看懂一个本地视频：从里面均匀抽几帧交给视觉模型，再汇总成整体描述。"
                        "适合问\"这个视频讲了什么/画面里有什么\"。"
                        "注意只看抽到的关键帧，不是逐帧分析。"),
        "parameters": {"type": "object", "properties": {
            "path": _s("视频路径或 /media/ 地址"),
            "question": _s("想了解视频的什么，留空则整体概述"),
            "frames": _n("抽几帧（默认 6，最多 8；视频很长时可以多点）"),
            "purpose": _s("本次目的")}, "required": ["path"]}}},
    {"type": "function", "function": {
        "name": "generate_video",
        "description": ("用本机 ComfyUI 生成短视频（Wan2.1），返回 /media/ 地址。"
                        "带 image_path 就是图生视频。非常耗时（通常几分钟到几十分钟），"
                        "先用一句话跟用户确认要做什么再调用，不要擅自反复生成。"),
        "parameters": {"type": "object", "properties": {
            "prompt": _s("画面描述"),
            "image_path": _s("起始图片路径，填了走图生视频"),
            "width": _n("宽（默认 832）"), "height": _n("高（默认 480）"),
            "frames": _n("总帧数（默认 33，16 帧约 1 秒）"),
            "fps": _n("帧率（默认 16）"),
            "negative": _s("要避免的内容，留空用默认"),
            "purpose": _s("本次目的")}, "required": ["prompt"]}}},
    {"type": "function", "function": {
        "name": "media_status",
        "description": ("查本机各项多媒体能力的就绪状态：视觉模型（识图/识视频）、"
                        "画图服务、视频生成服务分别在不在、缺什么。"
                        "要用生图/生视频前先查一下，别盲目调用浪费时间。"),
        "parameters": {"type": "object", "properties": {"purpose": _s("本次目的")}}}},
]

TOOL_NAMES = {t["function"]["name"] for t in TOOLS}


def build_tools(agent_on, tier, media_on):
    if not agent_on or not media_on:
        return []
    if normalize_tier(tier) == VIEW_ONLY:
        return []
    return list(TOOLS)


def media_prompt(agent_on, tier, media_on):
    if not agent_on or not media_on or normalize_tier(tier) == VIEW_ONLY:
        return ""
    return ("\n【图片与视频】本机能做四件事：understand_image 看懂图片、"
            "generate_image 生成图片、understand_video 看懂视频、generate_video 生成视频，"
            "都由本机模型完成，不联网。产物是 /media/ 开头的地址，可以直接引用给用户看。"
            "生图和生视频很慢（本机 CPU/显存有限），调用前先用 media_status 看服务在不在，"
            "并跟用户说清楚要等；失败就如实说明原因，绝不虚构已生成的文件或内容。"
            "要看清图上小字优先用 read_screen_text 之类的文字接口，实在不行才用识图。")


# ---------------- 路径处理 ----------------

def resolve_media_path(path, workdir, media_dir):
    """把模型给的相对/绝对路径解析成本地真实文件。

    支持三种写法：/media/xxx.png（应用内地址）、相对工作区、绝对路径。
    """
    p = str(path or "").strip().strip('"').strip("'")
    if not p:
        raise ValueError("没有给出文件路径")
    if p.startswith("/media/"):
        real = os.path.join(media_dir, os.path.basename(p))
        if not os.path.exists(real):
            raise ValueError("%s 在工作台产物目录里不存在" % p)
        return real
    if not os.path.isabs(p):
        cand = [os.path.join(workdir, p), os.path.join(media_dir, p), p]
        real = next((c for c in cand if os.path.exists(c)), None)
        if not real:
            raise ValueError("找不到文件：%s（可以给我绝对路径，或用之前生成的 /media/ 地址）" % path)
        return real
    if not os.path.exists(p):
        raise ValueError("文件不存在：%s" % p)
    return p


def to_media_url(path, media_dir):
    """落在 media 目录里的文件转成 /media/ 地址，其余保持原路径。"""
    try:
        base = os.path.dirname(os.path.abspath(path))
        if os.path.normcase(base) == os.path.normcase(media_dir):
            return "/media/" + os.path.basename(path)
    except Exception:
        pass
    return path


# ---------------- 服务可用性 ----------------

def service_state(ctx):
    """汇总四类后端是否就绪。ctx 由主程序注入（避免本模块反向依赖主程序）。"""
    out = {}
    vision_cfg = False
    vision_up = False
    try:
        vision_cfg = bool(ctx["vision_configured"]())
        vision_up = bool(ctx["vision_running"]())
    except Exception:
        pass
    out["vision"] = {
        "ready": vision_up, "configured": vision_cfg,
        "note": ("视觉服务已在运行" if vision_up else
                 ("已配置模型，第一次使用时会自动拉起（加载约需 30-90 秒）" if vision_cfg else
                  "未配置视觉模型：设置 → 多模态 里填 Qwen2.5-VL/Qwen3-VL 的 GGUF 与 mmproj")),
    }
    sd = {}
    try:
        sd = ctx["sd_info"]() or {}
    except Exception as e:
        sd = {"available": False, "error": str(e)[:120]}
    out["image_gen"] = {
        "ready": bool(sd.get("available")),
        "models": (sd.get("models") or [])[:8],
        "note": ("画图服务在线" if sd.get("available") else
                 "画图服务（Stable Diffusion WebUI/Forge，默认 127.0.0.1:7860）没启动"),
    }
    comfy_up = False
    comfy_err = ""
    try:
        comfy_up, comfy_err = ctx["comfy_check"]()
    except Exception as e:
        comfy_err = str(e)[:120]
    out["video_gen"] = {
        "ready": bool(comfy_up),
        "note": ("ComfyUI 在线，可以生成视频" if comfy_up else
                 "ComfyUI（默认 127.0.0.1:8188）没启动：%s" % (comfy_err or "无法连接")),
    }
    cv_ok, cv_err = video_decoder_state()
    out["video_read"] = {"ready": bool(cv_ok), "note": cv_err or "OpenCV 可用，能抽帧识别视频"}
    return out


def video_decoder_state():
    try:
        import cv2                                   # noqa: F401
        return True, ""
    except Exception as e:
        return False, "缺少 opencv-python，无法读取视频：%s" % str(e)[:100]


# ---------------- 抽帧 ----------------

def extract_frames(video_path, n_frames=DEFAULT_FRAMES, long_edge=FRAME_LONG_EDGE):
    """从视频里均匀抽 n 帧，返回 [(秒, jpg路径), ...]。

    用 OpenCV 而不是 ffmpeg：本机 PATH 里那个 ffmpeg.exe 只有 107KB，
    是个残缺的占位程序（连 -hide_banner 都不认），而 bilibili/icat 目录下的是
    别人的私有副本，不该去依赖。OpenCV 本机已装且实测可用。
    """
    import cv2
    cap = cv2.VideoCapture(video_path)
    if not cap.isOpened():
        raise ValueError("打不开这个视频文件（编码不支持或文件损坏）：%s"
                         % os.path.basename(video_path))
    try:
        fps = cap.get(cv2.CAP_PROP_FPS) or 0
        total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
        h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
        duration = (total / fps) if (fps and total) else 0
        n = max(1, min(int(n_frames or DEFAULT_FRAMES), MAX_FRAMES))
        # GIF/动图这类 total 可能为 0 或 1，退化成"从头顺序读 n 张"
        if total <= 1 or not fps:
            indices = list(range(n))
        else:
            step = max(1, total // n)
            indices = [min(total - 1, int(i * step + step // 2)) for i in range(n)]

        want = set(indices)
        got = {}
        idx = 0
        guard = 0
        limit = min(max(total, n), MAX_VIDEO_SECONDS_SCAN * max(fps, 1))
        while guard < limit:
            ret, frame = cap.read()
            if not ret:
                break
            guard += 1
            if idx in want:
                got[idx] = frame
                want.discard(idx)
                if not want:
                    break
            idx += 1
    finally:
        cap.release()

    if not got:
        raise ValueError("这个视频一帧都没读到（可能是纯音频或编码不支持）")

    out_dir = os.path.dirname(video_path)
    stem = os.path.splitext(os.path.basename(video_path))[0][:40]
    frames = []
    for i in sorted(got):
        img = got[i]
        hh, ww = img.shape[:2]
        edge = max(hh, ww)
        if edge > long_edge:
            sc = long_edge / float(edge)
            img = cv2.resize(img, (max(1, int(ww * sc)), max(1, int(hh * sc))))
        name = "%s_f%03d_%06x.jpg" % (stem, i, int(time.time() * 1000) & 0xFFFFFF)
        fp = os.path.join(out_dir, name)
        if not cv2.imwrite(fp, img, [int(cv2.IMWRITE_JPEG_QUALITY), 85]):
            continue
        sec = (i / fps) if fps else 0
        frames.append((round(sec, 1), fp))
    meta = {"fps": round(fps, 2), "frames_total": total, "duration": round(duration, 1),
            "size": [w, h], "picked": len(frames)}
    return frames, meta


def cleanup_frames(frames):
    """抽出来的临时帧用完就删，别堆在 media 目录里。"""
    for _sec, fp in frames:
        try:
            os.remove(fp)
        except Exception:
            pass


# ---------------- 执行 ----------------

def execute(name, args, tier, ctx, approved=False):
    """ctx 由主程序注入，字段见文件底部注释。这样本模块不反向依赖主程序。"""
    args = args if isinstance(args, dict) else {}
    tier = normalize_tier(tier)
    if tier == VIEW_ONLY:
        return {"ok": False, "denied": True,
                "error": "当前是「仅可查看」权限，我不能调用图片或视频能力。"
                         "需要在左下角切换到「工作区内修改」。"}
    if name in CONFIRM_TOOLS and not approved:
        return {"ok": False, "denied": True, "error": "未获用户确认，拒绝执行。"}

    # ctx 缺字段绝不能 KeyError 崩在这里（界面只会看到一个 500，不知道发生了什么）
    media_dir = (ctx or {}).get("media_dir") or ""
    workdir = (ctx or {}).get("workdir") or ""
    need = {"media_status": ["vision_configured", "vision_running", "sd_cfg"],
            "understand_image": ["vision_ask", "vision_configured"],
            "understand_video": ["vision_ask", "vision_text_only", "vision_configured"],
            "generate_image": ["sd_txt2img", "sd_img2img", "sd_cfg"],
            "generate_video": ["comfy_queue", "comfy_poll", "comfy_check"]}.get(name, [])
    missing = [k for k in need if not (ctx or {}).get(k)]
    if missing:
        return {"ok": False, "error": "图片视频能力的后端依赖没接上（缺 %s），"
                                      "请重启ZENITH-X后再试。" % "、".join(missing)}

    try:
        if name == "media_status":
            st = service_state(ctx)
            lines = []
            for k, label in (("vision", "识图/识视频"), ("image_gen", "生成图片"),
                             ("video_gen", "生成视频"), ("video_read", "视频抽帧")):
                v = st.get(k, {})
                lines.append("%s %s：%s" % ("✓" if v.get("ready") else "✗", label, v.get("note") or ""))
            return {"ok": True, "status": st, "summary": "\n".join(lines)}

        if name == "understand_image":
            path = resolve_media_path(args.get("path"), workdir, media_dir)
            ext = os.path.splitext(path)[1].lower()
            if ext not in IMAGE_EXTS:
                return {"ok": False, "error": "%s 不是可识别的图片格式（支持 %s）"
                         % (ext or "(无扩展名)", "、".join(IMAGE_EXTS))}
            if not ctx["vision_configured"]():
                return {"ok": False, "error": "视觉模型未配置，无法看图。"
                                              "设置 → 多模态 里填 Qwen2.5-VL/Qwen3-VL 的 GGUF 与 mmproj"}
            q = str(args.get("question") or "").strip()
            prompt = q if q else ("请详细描述这张图片的内容：主体、场景、颜色构图，"
                                  "以及画面里出现的任何文字（逐字列出）。只说看得到的，不要编造。")
            r = ctx["vision_ask"](path, prompt)
            if not r.get("ok"):
                return {"ok": False, "error": r.get("error") or "看图失败"}
            return {"ok": True, "path": path, "image": to_media_url(path, media_dir),
                    "question": q or "(整体描述)", "answer": r.get("text", "")}

        if name == "understand_video":
            okcv, cerr = video_decoder_state()
            if not okcv:
                return {"ok": False, "error": cerr}
            if not ctx["vision_configured"]():
                return {"ok": False, "error": "视觉模型未配置，无法识别视频内容。"
                                              "设置 → 多模态 里填 Qwen2.5-VL/Qwen3-VL 的 GGUF 与 mmproj"}
            path = resolve_media_path(args.get("path"), workdir, media_dir)
            ext = os.path.splitext(path)[1].lower()
            if ext not in VIDEO_EXTS:
                return {"ok": False, "error": "%s 不是可识别的视频格式（支持 %s）"
                         % (ext or "(无扩展名)", "、".join(VIDEO_EXTS))}
            size = os.path.getsize(path)
            if size > 400 * 1024 * 1024:
                return {"ok": False, "error": "视频太大（%.1f MB），我只处理 400MB 以内的"
                         % (size / 1e6)}
            frames, meta = extract_frames(path, args.get("frames") or DEFAULT_FRAMES)
            if not frames:
                return {"ok": False, "error": "没能从这个视频里抽出画面"}
            q = str(args.get("question") or "").strip()
            shots = []
            errs = []
            try:
                for sec, fp in frames:
                    prompt = (("这是视频第 %.1f 秒的画面。" % sec)
                              + (q if q else "描述这一帧里的人物、物体、场景和画面中的文字，"
                                            "只说看得到的，不要推测前后。"))
                    r = ctx["vision_ask"](fp, prompt)
                    if r.get("ok"):
                        shots.append((sec, r.get("text", "").strip()))
                    else:
                        errs.append("第 %.1f 秒：%s" % (sec, r.get("error")))
            finally:
                cleanup_frames(frames)
            if not shots:
                return {"ok": False, "error": "所有帧都没识别成功：" + "；".join(errs[:3])}
            detail = "\n".join("[%.1fs] %s" % (s, t) for s, t in shots)
            summary = ""
            if q and len(shots) > 1:
                # 让模型把逐帧结果串成整体回答（它已经看过所有帧的描述）
                rs = ctx["vision_text_only"](
                    "下面是一段视频按时间抽取的若干帧描述：\n%s\n\n"
                    "请据此回答用户的问题，并顺带用一两句话概括这段视频整体在讲什么。"
                    "只依据给出的描述，不要补充没出现的内容。\n问题：%s"
                    % (detail, q or "整体讲了什么？"))
                if rs.get("ok"):
                    summary = rs.get("text", "").strip()
            return {"ok": True, "path": path, "video": to_media_url(path, media_dir),
                    "meta": meta, "frames_used": len(shots),
                    "per_frame": detail,
                    "answer": summary or detail,
                    "failed": errs[:3],
                    "note": "结论基于抽到的 %d 个关键帧（视频共 %.1f 秒），不是逐帧完整分析"
                            % (len(shots), meta.get("duration") or 0)}

        if name == "generate_image":
            prompt = str(args.get("prompt") or "").strip()
            if not prompt:
                return {"ok": False, "error": "要先说明画什么（prompt 为空）"}
            sd = ctx["sd_cfg"]() or {}
            res = ctx["sd_txt2img"]({
                "prompt": prompt,
                "negative": args.get("negative") or sd.get("negative") or "",
                "steps": args.get("steps") or sd.get("steps") or 20,
                "width": args.get("width") or sd.get("width") or 768,
                "height": args.get("height") or sd.get("height") or 768,
                "cfg": sd.get("cfg") or 6,
                "sampler": sd.get("sampler") or "DPM++ 2M",
                "model": sd.get("model") or "",
                "seed": -1,
                "images": [],
            })
            # 带参考图就走图生图
            ref = str(args.get("reference_path") or "").strip()
            if ref:
                rp = resolve_media_path(ref, workdir, media_dir)
                res = ctx["sd_img2img"]({
                    "prompt": prompt,
                    "negative": args.get("negative") or sd.get("negative") or "",
                    "steps": args.get("steps") or sd.get("steps") or 20,
                    "denoise": args.get("denoise") or sd.get("denoise") or 0.6,
                    "cfg": sd.get("cfg") or 6,
                    "sampler": sd.get("sampler") or "DPM++ 2M",
                    "model": sd.get("model") or "",
                    "seed": -1,
                    "images": [rp],
                })
            if not res.get("ok"):
                return {"ok": False, "error": res.get("error") or "生成图片失败",
                        "hint": "先 media_status 确认画图服务在线"}
            urls = res.get("images") or []
            return {"ok": True, "images": urls, "count": len(urls),
                    "prompt": prompt, "used_reference": bool(ref),
                    "note": "图片已生成在本机，可直接把 /media/ 地址给用户"}

        if name == "generate_video":
            prompt = str(args.get("prompt") or "").strip()
            img = str(args.get("image_path") or "").strip()
            if not prompt and not img:
                return {"ok": False, "error": "要么描述画面，要么给一张起始图片"}
            kind = "i2v" if img else "t2v"
            payload = {
                "prompt": prompt,
                "negative": args.get("negative") or "",
                "width": args.get("width") or 832,
                "height": args.get("height") or 480,
                "frames": args.get("frames") or 33,
                "fps": args.get("fps") or 16,
            }
            if img:
                payload["image"] = resolve_media_path(img, workdir, media_dir)
            q = ctx["comfy_queue"](kind, payload)
            if not q.get("ok"):
                return {"ok": False, "error": q.get("error") or "提交视频任务失败",
                        "hint": "先 media_status 确认 ComfyUI 在线"}
            pid = q.get("prompt_id")
            # 排队后同步轮询：视频要几分钟，这里给一个上限，超时就返回"仍在跑"
            deadline = time.time() + ctx["video_wait"]()
            polls = 0
            while time.time() < deadline:
                polls += 1
                pr = ctx["comfy_poll"](pid)
                if pr.get("done"):
                    if pr.get("error"):
                        return {"ok": False, "error": pr["error"], "prompt_id": pid}
                    media = pr.get("media") or []
                    vids = [m["url"] for m in media if m.get("type") == "video"]
                    pics = [m["url"] for m in media if m.get("type") != "video"]
                    return {"ok": True, "prompt_id": pid, "videos": vids, "images": pics,
                            "polls": polls, "kind": kind,
                            "note": "视频已生成在本机" if vids else
                                    "任务完成但没有产出视频文件，可能工作流节点缺失"}
                time.sleep(5)
            return {"ok": False, "pending": True, "prompt_id": pid, "kind": kind,
                    "error": "视频还在生成中（本机出视频很慢），已提交的任务 ID：%s。"
                             "不要重复提交同样的任务；稍后可以让我再查一次进度。" % pid}

        return {"ok": False, "error": "未知媒体工具: %s" % name}
    except ValueError as e:
        return {"ok": False, "error": str(e)}
    except Exception as e:
        return {"ok": False, "error": "%s: %s" % (type(e).__name__, str(e)[:200])}


# 主程序需要注入的 ctx 字段：
#   media_dir / workdir           目录
#   vision_configured() -> bool   视觉模型是否配好
#   vision_running()    -> bool   视觉服务是否在跑
#   vision_ask(path, prompt) -> {ok,text,error}      单图识别
#   vision_text_only(prompt)   -> {ok,text,error}    纯文字追问（汇总用）
#   sd_cfg() -> dict            用户设置的出图参数
#   sd_txt2img(payload) -> {ok,images,error}         文生图/图生图
#   sd_img2img(payload) 同上
#   comfy_check() -> (bool, err) ComfyUI 是否在线
#   comfy_queue(kind, payload) / comfy_poll(pid)     视频任务
#   video_wait() -> 秒          同步等待视频的上限
