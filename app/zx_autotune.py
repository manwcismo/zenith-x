# -*- coding: utf-8 -*-
"""ZENITH-X 参数自适应：按模型结构和「此刻真实可用的显存」算 --n-cpu-moe / ctx。

为什么需要这层：
    --n-cpu-moe 是个必须精确的魔数 —— 它应该等于「显存放不下的专家层数」。
      太小：专家挤进显存，VMM 溢出到主机内存，每 token 走 PCIe，生成速度掉到 4 t/s；
      太大：专家全留在内存，GPU 白空着，同样慢。
    12G 显存跑 11.27G 的 GPT-OSS-20B，这个临界点每换一个模型就变一次；
    开着 ComfyUI 和不开，可用的显存又差好几个 G。写死一个 24 必然有一半场景是错的。

算法：
    1. 读 GGUF 头，拿到层数、每层专家张量的字节数（用 tensor offset 差值算，不依赖量化类型表）；
    2. 算 KV cache 占用（层数 × 上下文 × kv_heads × head_dim × 2 × 每元素字节）；
    3. 预算 = 当前空闲显存 − 安全余量（计算缓冲 / 图 / 碎片）；
    4. 需要放 CPU 的字节 = 模型大小 − (预算 − KV)，除以每层专家字节 = 要 offload 的层数；
    5. 若全部专家都下 CPU 仍装不下，逐级降 ctx，直到能跑。
"""

import os
import struct

# GGUF 元数据值类型 → 固定长度（array / string 单独处理）
_FIXED = {0: 1, 1: 1, 2: 2, 3: 2, 4: 4, 5: 4, 6: 4, 7: 1, 10: 8, 11: 8, 12: 8}

# KV cache 每元素的字节数（含 block 的 scale 开销）
KV_BYTES = {
    "f32": 4.0, "f16": 2.0, "bf16": 2.0,
    "q8_0": 34.0 / 32.0,      # 32 个元素 = 32 + 2 字节 scale
    "q5_1": 24.0 / 32.0, "q5_0": 22.0 / 32.0,
    "q4_1": 20.0 / 32.0, "q4_0": 18.0 / 32.0,
    "iq4_nl": 18.0 / 32.0,
}

_CACHE = {}


def _rstr(f):
    n = struct.unpack("<Q", f.read(8))[0]
    return f.read(n).decode("utf-8", "replace")


def _skip(f, vtype):
    if vtype in _FIXED:
        f.seek(_FIXED[vtype], 1)
    elif vtype == 8:                     # string
        n = struct.unpack("<Q", f.read(8))[0]
        f.seek(n, 1)
    elif vtype == 9:                     # array
        itype = struct.unpack("<I", f.read(4))[0]
        cnt = struct.unpack("<Q", f.read(8))[0]
        if itype in _FIXED:
            f.seek(_FIXED[itype] * cnt, 1)
        elif itype == 8:
            for _ in range(cnt):
                n = struct.unpack("<Q", f.read(8))[0]
                f.seek(n, 1)
        else:
            raise ValueError("array item type %s" % itype)
    else:
        raise ValueError("gguf value type %s" % vtype)


def read_gguf(path):
    """解析 GGUF 头：层数、每层专家字节、总字节。

    只读头部（metadata + tensor info），不碰权重数据，11G 的模型也是毫秒级。
    """
    st = os.stat(path)
    key = (path, st.st_size, int(st.st_mtime))
    if key in _CACHE:
        return _CACHE[key]

    info = {"path": path, "file_bytes": st.st_size, "n_layer": 0,
            "expert_bytes_per_layer": 0, "dense_bytes": 0,
            "n_head": 0, "n_head_kv": 0, "head_dim": 0, "ok": False}
    try:
        with open(path, "rb") as f:
            if f.read(4) != b"GGUF":
                return info
            ver = struct.unpack("<I", f.read(4))[0]
            if ver < 2:
                return info
            n_tensors = struct.unpack("<Q", f.read(8))[0]
            n_kv = struct.unpack("<Q", f.read(8))[0]

            meta = {}
            for _ in range(n_kv):
                k = _rstr(f)
                vtype = struct.unpack("<I", f.read(4))[0]
                if k in ("general.architecture",):
                    meta[k] = _rstr(f)
                elif vtype in _FIXED and vtype not in (8, 9):
                    raw = f.read(_FIXED[vtype])
                    if vtype in (4, 5):
                        meta[k] = struct.unpack("<I" if vtype == 4 else "<i", raw)[0]
                    elif vtype in (10, 11):
                        meta[k] = struct.unpack("<Q" if vtype == 10 else "<q", raw)[0]
                else:
                    _skip(f, vtype)

            arch = str(meta.get("general.architecture") or "").lower()
            n_layer = int(meta.get("%s.block_count" % arch) or 0)
            n_head = int(meta.get("%s.attention.head_count" % arch) or 0)
            n_head_kv = int(meta.get("%s.attention.head_count_kv" % arch) or n_head or 0)
            head_dim = int(meta.get("%s.attention.key_length" % arch) or 0)
            n_embd = int(meta.get("%s.embedding_length" % arch) or 0)
            if not head_dim and n_head and n_embd:
                head_dim = n_embd // n_head

            tensors = []
            for _ in range(n_tensors):
                name = _rstr(f)
                n_dims = struct.unpack("<I", f.read(4))[0]
                f.seek(8 * n_dims, 1)
                ttype = struct.unpack("<I", f.read(4))[0]
                off = struct.unpack("<Q", f.read(8))[0]
                tensors.append((name, off, ttype))

            tensors.sort(key=lambda x: x[1])
            data_start = f.tell()
            # 用相邻 offset 差值还原每个张量的真实字节数（不依赖量化类型表）
            sizes = []
            for i, (name, off, ttype) in enumerate(tensors):
                end = tensors[i + 1][1] if i + 1 < len(tensors) else (st.st_size - data_start)
                sizes.append((name, max(0, end - off)))

            per_layer = {}
            dense = 0
            for name, sz in sizes:
                if name.startswith("blk."):
                    try:
                        layer = int(name.split(".")[1])
                    except Exception:
                        dense += sz
                        continue
                    if "_exps" in name:      # MoE 专家权重
                        per_layer[layer] = per_layer.get(layer, 0) + sz
                    else:
                        dense += sz
                else:
                    dense += sz            # token_embd / output 等

            info.update({
                "n_layer": n_layer,
                "expert_bytes_per_layer": (sum(per_layer.values()) / len(per_layer)) if per_layer else 0,
                "expert_layers": len(per_layer),
                "dense_bytes": dense,
                "n_head": n_head, "n_head_kv": n_head_kv, "head_dim": head_dim,
                "arch": arch,
                "ok": bool(n_layer),
            })
    except Exception as e:
        info["error"] = repr(e)
    _CACHE[key] = info
    return info


def kv_bytes(gg, ctx, cache_type="q8_0"):
    """KV cache 在给定上下文下的字节数（K 和 V 各一份）。"""
    b = KV_BYTES.get(str(cache_type or "f16").lower(), 2.0)
    return float(gg.get("n_layer") or 0) * float(ctx) * float(gg.get("n_head_kv") or 0) \
        * float(gg.get("head_dim") or 0) * 2.0 * b


def gpu_vram():
    """返回 (总显存 MiB, 空闲显存 MiB)；查不到返回 (0, 0)。

    先走 zx_gpu 的 NVML 直调（<1ms，带 1s 缓存）；NVML 打不开时它内部会退回
    nvidia-smi。多卡时取空闲最多的一张。这个函数在每次启动模型（build_cmd →
    _plan_params）时都会被调，原来每次都要拉起一个 ~185ms 的 nvidia-smi。
    """
    try:
        import zx_gpu
        t, fr = zx_gpu.vram_best()
        if fr > 0:
            return (t, fr)
    except Exception:
        pass
    import subprocess
    try:
        kwargs = {}
        if os.name == "nt":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.total,memory.free",
             "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=6, **kwargs)
        best = (0, 0)
        for line in (out.stdout or "").splitlines():
            parts = [p.strip() for p in line.split(",")]
            if len(parts) >= 2 and parts[0].isdigit() and parts[1].isdigit():
                t, fr = int(parts[0]), int(parts[1])
                if fr > best[1]:
                    best = (t, fr)
        return best
    except Exception:
        return (0, 0)


def plan(model_path, ctx, vram_total_mb, vram_free_mb, cache_type="q8_0",
         reserve_mb=1000, min_ctx=8192):
    """算出这份模型在这台机器上应该怎么摆。

    返回 dict：
        ncmoe      建议的 --n-cpu-moe（0 = 专家全在 GPU）
        ctx        实际可用上下文（装不下时会降）
        notes      人话解释，直接进日志/状态栏

    2026-12-09 实测：reserve 从 1400 降到 1000 后，12G 卡上 35B-A3B
    多放一层专家进显存（ncmoe 27→26），解码 36→42 tok/s，8K 长文峰值显存
    11.0G 仍有余量；再往下（25）显存吃满，速度反而掉到 29。
    """
    gg = read_gguf(model_path)
    out = {"ok": False, "ncmoe": 0, "ctx": int(ctx), "notes": []}
    if not gg.get("ok"):
        out["notes"].append("读不到 GGUF 结构，保持原参数")
        return out

    total = float(vram_total_mb or 0)
    free = float(vram_free_mb or 0) or total
    budget = min(total, free) - float(reserve_mb)          # MiB
    budget_b = budget * 1024 * 1024
    model_b = float(gg["file_bytes"])
    per_layer = float(gg.get("expert_bytes_per_layer") or 0)
    n_layer = int(gg["n_layer"])
    cur_ctx = int(ctx)

    def _fit(use_ctx):
        kvb = kv_bytes(gg, use_ctx, cache_type)
        return budget_b - kvb, kvb

    avail, kvb = _fit(cur_ctx)
    # 1) 连「专家全下 CPU」都装不下 → 逐级降 ctx
    floor_b = model_b - per_layer * n_layer          # 专家全在 CPU 时 GPU 仍需放的字节
    while floor_b > avail and cur_ctx > min_ctx:
        cur_ctx = max(min_ctx, cur_ctx // 2)
        avail, kvb = _fit(cur_ctx)
        out["notes"].append("显存不足，上下文降到 %d" % cur_ctx)

    # 2) 需要 offload 的专家层数
    if model_b <= avail:
        ncmoe = 0
    elif per_layer > 0:
        need = model_b - avail
        ncmoe = int(-(-need // per_layer))           # 向上取整
    else:
        ncmoe = n_layer                              # 非 MoE：整模型靠 ngl 控制
    ncmoe = max(0, min(ncmoe, n_layer))

    out.update({"ok": True, "ncmoe": ncmoe, "ctx": cur_ctx,
                "model_gb": round(model_b / 1024 ** 3, 2),
                "kv_gb": round(kvb / 1024 ** 3, 2),
                "budget_gb": round(budget_b / 1024 ** 3, 2),
                "layers": n_layer,
                "expert_layer_gb": round(per_layer / 1024 ** 3, 2)})
    out["notes"].append("模型 %.2fG，KV %.2fG，可用 %.2fG → 专家下 CPU %d/%d 层"
                        % (out["model_gb"], out["kv_gb"], out["budget_gb"], ncmoe, n_layer))
    return out
