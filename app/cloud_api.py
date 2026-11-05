# -*- coding: utf-8 -*-
"""云端模型接入（OpenAI 兼容 / Anthropic / 自定义网关）。

设计前提：这个应用是"本地优先"的，云端只是**可选外挂**。
所以三条规矩写死在这里：

1. 密钥只存在本机 data/api_providers.json，前端永远只拿到掩码；
2. 所有请求由本机后端转发，前端不直连厂商（顺带也绕开了浏览器的 CORS）；
3. 关掉开关，对话立刻回到本地 llama-server，不需要改任何代码。

协议差异在这里全部吃掉：OpenAI 兼容的流式原样转发，Anthropic 的
（/v1/messages + content_block 事件流）转成 OpenAI 的 SSE 形状再吐出去，
前端那套 parser 一行都不用改。
"""

import json
import os
import re
import tempfile
import time
import uuid
import urllib.request
import urllib.error

# ZenithX 启动时会 bind(data_dir=DATA_DIR)，把咀嚼过的迁移后路径传进来。
_DATA_DIR = os.environ.get("ZX_DATA_DIR") or os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "zx_data")
_STORE = None
_LOCK = None


def bind(data_dir=None, lock=None):
    """让 ZenithX 把真正的数据目录（含 qwen_data 迁移后的路径）交给我们。"""
    global _DATA_DIR, _STORE, _LOCK
    if data_dir:
        _DATA_DIR = data_dir
    _STORE = os.path.join(_DATA_DIR, "api_providers.json")
    if lock is not None:
        _LOCK = lock


def store_path():
    return _STORE or os.path.join(_DATA_DIR, "api_providers.json")


def _atomic_write(path, obj):
    d = os.path.dirname(path) or "."
    os.makedirs(d, exist_ok=True)
    # 每次用独立临时文件：同一进程里两个请求同时保存时，按 pid 命名会撞同一个路径，
    # 一个线程可能 os.replace 掉另一个线程写到一半的内容。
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


# ===== 厂商预设：省得用户记那一长串域名 =====
# hint 只做输入框下方的灰字提示，不参与任何请求。
PRESETS = [
    {"name": "DeepSeek", "protocol": "openai",
     "base_url": "https://api.deepseek.com/v1", "hint": "deepseek-chat / deepseek-reasoner"},
    {"name": "智谱 GLM", "protocol": "openai",
     "base_url": "https://open.bigmodel.cn/api/paas/v4", "hint": "glm-4.6 / glm-4-flash"},
    {"name": "Moonshot Kimi", "protocol": "openai",
     "base_url": "https://api.moonshot.cn/v1", "hint": "kimi-k2 系列"},
    {"name": "阿里百炼（兼容模式）", "protocol": "openai",
     "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1", "hint": "qwen-plus / qwen-max"},
    {"name": "火山方舟", "protocol": "openai",
     "base_url": "https://ark.cn-beijing.volces.com/api/v3", "hint": "doubao 系列"},
    {"name": "硅基流动", "protocol": "openai",
     "base_url": "https://api.siliconflow.cn/v1", "hint": "开源模型一件代发"},
    {"name": "OpenRouter", "protocol": "openai",
     "base_url": "https://openrouter.ai/api/v1", "hint": "一个地址逛几百个模型"},
    {"name": "OpenAI", "protocol": "openai",
     "base_url": "https://api.openai.com/v1", "hint": "gpt-4o / gpt-5 系列"},
    {"name": "Anthropic Claude", "protocol": "anthropic",
     "base_url": "https://api.anthropic.com", "hint": "claude-sonnet / opus"},
    {"name": "本机 Ollama", "protocol": "openai",
     "base_url": "http://127.0.0.1:11434/v1", "hint": "另一台引擎也能挂进来"},
    {"name": "本机 LM Studio", "protocol": "openai",
     "base_url": "http://127.0.0.1:1234/v1", "hint": "LM Studio 的本地网关"},
    {"name": "自定义 / 兼容网关", "protocol": "openai",
     "base_url": "", "hint": "只要说 OpenAI 话的都行"},
]

# /models 里混进来的这些账号在不是"能聊天的模型"上，列出来只会误导
_MODEL_SKIP_KW = ("embed", "embedding", "text-embedding", "bge-", "gte-", "rerank",
                  "reranker", "similarity", "whisper", "asr", "tts", "sensevoice",
                  "moderation", "dall-e", "gpt-image", "tts-", "speech", "vits",
                  "clip", "siglip", "minilm", "jina", "vector", "score")

_EMPTY = {"v": 1, "providers": [], "active": {"provider": "", "model": "", "enabled": False}}


def load():
    p = store_path()
    try:
        with open(p, encoding="utf-8-sig") as f:
            d = json.load(f)
    except Exception:
        d = None
    if not isinstance(d, dict):
        d = {}
    provs = d.get("providers")
    if not isinstance(provs, list):
        provs = []
    act = d.get("active")
    if not isinstance(act, dict):
        act = {}
    out = {"v": 1, "providers": provs,
           "active": {"provider": str(act.get("provider") or ""),
                      "model": str(act.get("model") or ""),
                      "enabled": bool(act.get("enabled"))}}
    return out


def save(data):
    _atomic_write(store_path(), data)


def mask_key(k):
    """前端展示用：只留头尾，中间打码。"""
    s = str(k or "")
    if not s:
        return ""
    if len(s) <= 10:
        return s[:2] + "…" + "*" * max(0, len(s) - 3)
    return s[:6] + "…" + s[-4:]


def public(p):
    return {
        "id": p.get("id"),
        "name": p.get("name") or "未命名",
        "protocol": p.get("protocol") or "openai",
        "base_url": p.get("base_url") or "",
        "key_masked": mask_key(p.get("api_key")),
        "has_key": bool(p.get("api_key")),
        "models": list(p.get("models") or []),
        "added": p.get("added"),
    }


def state_full():
    d = load()
    active_id = d["active"].get("provider") or ""
    cur = None
    for p in d["providers"]:
        if p.get("id") == active_id:
            cur = p
            break
    return {
        "ok": True,
        "enabled": bool(d["active"].get("enabled")) and cur is not None,
        "configured": cur is not None,
        "provider": active_id,
        "model": d["active"].get("model") or "",
        "protocol": (cur or {}).get("protocol") or "openai",
        "base_url": (cur or {}).get("base_url") or "",
        "providers": [public(p) for p in d["providers"]],
        "presets": PRESETS,
    }


def get_provider(pid):
    if not pid:
        return None
    for p in load()["providers"]:
        if p.get("id") == pid:
            return p
    return None


def upsert_provider(pid, name, protocol, base_url, api_key, models=None, key_keep=False):
    d = load()
    provs = d["providers"]
    hit = None
    for p in provs:
        if p.get("id") == pid and pid:
            hit = p
            break
    if hit is None:
        hit = {"id": pid or ("p_" + uuid.uuid4().hex[:10]), "added": int(time.time())}
        provs.append(hit)
    hit["name"] = str(name or "").strip() or "未命名服务"
    hit["protocol"] = "anthropic" if str(protocol or "").lower() == "anthropic" else "openai"
    hit["base_url"] = str(base_url or "").strip().rstrip("/")
    # api_key 留空且要求保持原值时不动密钥 —— 前端回传掩码会覆盖真密钥，必须挡住
    if api_key and not (key_keep and str(api_key).count("…")):
        hit["api_key"] = str(api_key).strip()
    elif not hit.get("api_key"):
        hit["api_key"] = ""
    if models is not None:
        hit["models"] = [str(m) for m in models if str(m).strip()]
    d["active"]["provider"] = hit["id"]
    if models is not None:
        if d["active"].get("model") not in (hit.get("models") or []):
            d["active"]["model"] = (hit.get("models") or [""])[0]
    save(d)
    return hit


def delete_provider(pid):
    d = load()
    before = len(d["providers"])
    d["providers"] = [p for p in d["providers"] if p.get("id") != pid]
    if d["active"].get("provider") == pid:
        d["active"] = {"provider": "", "model": "", "enabled": False}
    save(d)
    return len(d["providers"]) < before


def activate(pid, model=None, enabled=None):
    d = load()
    p = get_provider(pid)
    if p is None:
        d["active"] = {"provider": "", "model": "", "enabled": False}
        save(d)
        return None
    d["active"]["provider"] = pid
    if model:
        d["active"]["model"] = str(model)
    elif d["active"].get("model") not in (p.get("models") or []):
        d["active"]["model"] = (p.get("models") or [""])[0]
    if enabled is not None:
        d["active"]["enabled"] = bool(enabled)
    save(d)
    return p


def active_pair(provider_id=None, model=None):
    """取当前要用的 (provider, model, err)。显式传参用于"先测再开"。"""
    d = load()
    pid = provider_id or d["active"].get("provider") or ""
    p = get_provider(pid)
    if p is None:
        return None, None, "还没有配置云端服务"
    mdl = model or d["active"].get("model") or ""
    if not mdl:
        return p, None, "还没有选择模型"
    return p, mdl, None


# ============================ 地址 / 请求 ============================

def openai_root(base_url):
    """无论用户填的是 ...com、.../v1 还是 .../compatible-mode/v1，都补到带 /v1 的根。"""
    s = str(base_url or "").strip().rstrip("/")
    if not s:
        return ""
    if not re.search(r"/v\d+$", s):
        s = s + "/v1"
    return s


def anthropic_root(base_url):
    s = str(base_url or "").strip().rstrip("/")
    s = re.sub(r"/v\d+$", "", s)
    return s


def _req(url, data=None, headers=None, method=None, timeout=60):
    body = None
    if data is not None:
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
    h = {"Content-Type": "application/json"}
    if headers:
        h.update(headers)
    r = urllib.request.Request(url, data=body, headers=h, method=method)
    return urllib.request.urlopen(r, timeout=timeout)


def _err_text(e):
    if isinstance(e, urllib.error.HTTPError):
        try:
            raw = e.read().decode("utf-8", "ignore")
        except Exception:
            raw = ""
        try:
            j = json.loads(raw)
            msg = ((j.get("error") or {}) if isinstance(j.get("error"), dict) else {})
            m = msg.get("message") or j.get("message") or j.get("msg")
            if m:
                return "HTTP %d · %s" % (e.code, str(m)[:300])
        except Exception:
            pass
        return "HTTP %d · %s" % (e.code, (raw or e.reason or "")[:300])
    return "%s" % (e,)


def fetch_models(base_url, api_key, protocol="openai", timeout=25):
    """拉远端模型列表。返回 (names, error)。"""
    key = str(api_key or "").strip()
    if protocol == "anthropic":
        url = anthropic_root(base_url) + "/v1/models?limit=200"
        headers = {"x-api-key": key, "anthropic-version": "2023-06-01"}
    else:
        url = openai_root(base_url) + "/models"
        headers = {"Authorization": "Bearer " + key} if key else {}
    try:
        with _req(url, headers=headers, timeout=timeout) as r:
            j = json.loads(r.read().decode("utf-8", "ignore"))
    except Exception as e:
        return [], _err_text(e)
    rows = j.get("data")
    if not isinstance(rows, list):
        # 少数网关返回 {"models":[...]} 或裸数组
        rows = j.get("models") if isinstance(j.get("models"), list) else []
    names = []
    for it in rows:
        if isinstance(it, dict):
            mid = it.get("id") or it.get("name") or it.get("model")
        else:
            mid = it
        if not mid:
            continue
        mid = str(mid)
        low = mid.lower()
        if any(k in low for k in _MODEL_SKIP_KW):
            continue
        names.append(mid)
    return sorted(set(names)), ("" if names else "没有拿到模型列表")


def ping(provider_id=None, timeout=20):
    """连通性自检：拉一次 /models（厂商不收钱），成功即在线。"""
    d = load()
    pid = provider_id or d["active"].get("provider") or ""
    p = get_provider(pid)
    if p is None:
        return {"ok": False, "configured": False, "error": "还没有配置云端服务"}
    t0 = time.time()
    names, err = fetch_models(p.get("base_url"), p.get("api_key"),
                              p.get("protocol") or "openai", timeout=timeout)
    lat = int((time.time() - t0) * 1000)
    if err and not names:
        return {"ok": False, "configured": True, "latency": lat, "error": err}
    return {"ok": True, "configured": True, "latency": lat, "models": len(names)}


# ============================ OpenAI 兼容 ============================

_OPENAI_ONLY_STRIP = ("cache_prompt", "chat_template_kwargs", "timings_per_token",
                      "top_k", "repeat_penalty", "n_predict", "mirostat", "tfs_z",
                      "typical_p", "presence_penalty", "frequency_penalty", "seed",
                      "system_fingerprint", "service_tier", "reasoning")


def _clean_messages(msgs):
    """本地模板里塞了一堆 llama-server 专用字段，网页打出 curl(258) 系列兼容。
    这里做通用清洗：去掉服务端不认的键，图片 URL 保持原样透传。

    另外有些 API 迁移到本地后仍保留 role:'system'，这里统一转成 content 字符串。
    """
    out = []
    for m in (msgs or []):
        if not isinstance(m, dict):
            continue
        role = m.get("role") or "user"
        content = m.get("content")
        if content is None:
            content = ""
        new = {"role": role, "content": content}
        if m.get("tool_calls"):
            new["tool_calls"] = m["tool_calls"]
        if m.get("tool_call_id"):
            new["tool_call_id"] = m["tool_call_id"]
        if role == "assistant" and m.get("reasoning_content"):
            # 部分兼容网关支持接收思考回灌（DeepSeek 要求原样带回）
            new["reasoning_content"] = m.get("reasoning_content")
        if role == "assistant" and m.get("prefix") is True:
            new["prefix"] = True
        out.append(new)
    return out


def _openai_payload(model, body):
    p = {"model": model, "messages": _clean_messages(body.get("messages"))}
    p["stream"] = bool(body.get("stream", True))
    for k in ("temperature", "top_p", "stop", "tools", "tool_choice",
              "parallel_tool_calls", "user", "response_format", "logprobs",
              "reasoning_effort", "thinking"):
        if k in body:
            p[k] = body[k]
    mt = body.get("max_tokens") or body.get("max_completion_tokens")
    if mt:
        p["max_tokens"] = int(mt)
    if p["stream"]:
        p["stream_options"] = {"include_usage": True}
    return p


def _openai_headers(key):
    h = {}
    if key:
        h["Authorization"] = "Bearer " + key
    return h


def stream_openai(model, base_url, key, body, timeout=180):
    """转发 OpenAI 兼容流式，产出 OpenAI 形状的事件字符串。"""
    url = openai_root(base_url) + "/chat/completions"
    payload = _openai_payload(model, body)
    headers = _openai_headers(key)
    try:
        resp = _req(url, payload, headers, timeout=timeout)
    except urllib.error.HTTPError as e:
        raw = ""
        try:
            raw = e.read().decode("utf-8", "ignore")
        except Exception:
            pass
        # 新接口认 max_completion_tokens，旧网关只认 max_tokens：两边都试一遍
        if e.code == 400 and ("max_" in raw or "令牌" in raw or "token" in raw.lower()) \
                and "max_tokens" in payload:
            alt = dict(payload)
            alt["max_completion_tokens"] = alt.pop("max_tokens")
            try:
                resp = _req(url, alt, headers, timeout=timeout)
                payload = alt
            except Exception as e2:
                yield _evt_error(_err_text(e2))
                return
        else:
            yield _evt_error(_err_text(e) if not raw else "HTTP %d · %s" % (e.code, raw[:300]))
            return
    except Exception as e:
        yield _evt_error(_err_text(e))
        return
    try:
        with resp:
            for raw_line in resp:
                line = raw_line.decode("utf-8", "ignore") if isinstance(raw_line, bytes) else raw_line
                line = line.rstrip("\r\n")
                if not line.strip():
                    continue
                yield line + "\n\n"
    except Exception as e:
        yield _evt_error("读取响应中断: %s" % e)


def once_openai(model, base_url, key, body, timeout=180):
    url = openai_root(base_url) + "/chat/completions"
    payload = _openai_payload(model, body)
    payload["stream"] = False
    payload.pop("stream_options", None)
    try:
        with _req(url, payload, _openai_headers(key), timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8", "ignore")), None
    except Exception as e:
        return None, _err_text(e)


# ============================ Anthropic ============================

def _text_of(content):
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        buf = []
        for p in content:
            if isinstance(p, dict) and p.get("type") == "text":
                buf.append(str(p.get("text") or ""))
            elif isinstance(p, dict):
                buf.append(str(p.get("text") or p.get("content") or ""))
        return "\n".join([b for b in buf if b])
    return str(content)


def _image_part(url):
    """data:image/png;base64,xxx -> (media_type, base64)"""
    s = str(url or "")
    mt = "image/jpeg"
    data = ""
    if "," in s and s.lower().startswith("data:"):
        head, data = s.split(",", 1)
        m = re.search(r"data:([^;]+)", head)
        if m:
            mt = m.group(1)
    else:
        data = s
    return mt, data


def to_anthropic_messages(msgs):
    """OpenAI messages -> Anthropic (system, messages)。顺手处理 tool / 图片。"""
    system = []
    out = []

    def push(role, blocks):
        if not blocks:
            return
        if out and out[-1]["role"] == role and isinstance(out[-1]["content"], list) \
                and isinstance(blocks, list):
            out[-1]["content"].extend(blocks)
        else:
            out.append({"role": role, "content": blocks})

    for m in (msgs or []):
        if not isinstance(m, dict):
            continue
        role = m.get("role") or "user"
        content = m.get("content")
        if role == "system":
            system.append(_text_of(content))
            continue
        if role == "tool":
            push("user", [{"type": "tool_result",
                           "tool_use_id": str(m.get("tool_call_id") or ""),
                           "content": _text_of(content)}])
            continue
        if role == "assistant":
            blocks = []
            txt = _text_of(content)
            if txt:
                blocks.append({"type": "text", "text": txt})
            for tc in (m.get("tool_calls") or []):
                fn = tc.get("function") or {}
                args = fn.get("arguments")
                try:
                    inp = json.loads(args) if isinstance(args, str) and args.strip() else (args or {})
                except Exception:
                    inp = {}
                if not isinstance(inp, dict):
                    inp = {}
                blocks.append({"type": "tool_use", "id": str(tc.get("id") or ""),
                               "name": str(fn.get("name") or ""), "input": inp})
            if blocks:
                push("assistant", blocks)
            continue
        # user
        blocks = []
        if isinstance(content, list):
            for p in content:
                if not isinstance(p, dict):
                    continue
                t = p.get("type")
                if t == "text":
                    blocks.append({"type": "text", "text": str(p.get("text") or "")})
                elif t == "image_url":
                    mt, data = _image_part(((p.get("image_url") or {}).get("url") or ""))
                    if data:
                        blocks.append({"type": "image",
                                       "source": {"type": "base64", "media_type": mt, "data": data}})
        else:
            txt = _text_of(content)
            if txt:
                blocks.append({"type": "text", "text": txt})
        push("user", blocks)

    # Anthropic 要求首条必须是 user（system 单列），否则 400
    while out and out[0]["role"] != "user":
        out.pop(0)
    if not system:
        system_txt = ""
    else:
        system_txt = "\n\n".join([s for s in system if s])
    return system_txt, out


def to_anthropic_tools(tools):
    out = []
    for t in (tools or []):
        if not isinstance(t, dict):
            continue
        fn = (t.get("function") if t.get("type") == "function" else t) or {}
        if not fn.get("name"):
            continue
        schema = fn.get("parameters") or {"type": "object", "properties": {}}
        out.append({"name": str(fn.get("name")),
                    "description": str(fn.get("description") or ""),
                    "input_schema": schema})
    return out


def _anthropic_tool_choice(tc):
    if tc in (None, "", "auto", False):
        return {"type": "auto"}
    if tc == "required":
        return {"type": "any"}
    if tc == "none":
        return None
    if isinstance(tc, dict) and (tc.get("function") or tc.get("name")):
        n = (tc.get("function") or {}).get("name") or tc.get("name")
        return {"type": "tool", "name": n}
    return {"type": "auto"}


def _anthropic_payload(model, body):
    system_txt, msgs = to_anthropic_messages(body.get("messages"))
    p = {"model": model, "messages": msgs}
    if system_txt:
        p["system"] = system_txt
    p["max_tokens"] = int(body.get("max_tokens") or 4096)
    # Anthropic：temperature 与 top_p 不能同时给，且必须 <=1
    top_p = body.get("top_p")
    temp = body.get("temperature")
    if top_p is not None and top_p < 1:
        p["top_p"] = top_p
    elif temp is not None:
        p["temperature"] = max(0.0, min(1.0, float(temp)))
    tools = to_anthropic_tools(body.get("tools"))
    if tools:
        p["tools"] = tools
        choice = _anthropic_tool_choice(body.get("tool_choice"))
        if choice:
            p["tool_choice"] = choice
    return p


def _evt(obj):
    return "data: " + json.dumps(obj, ensure_ascii=False) + "\n\n"


def _evt_error(msg):
    return _evt({"error": {"message": str(msg)[:500], "type": "proxy_error"}})


def _openai_chunk(content=None, reasoning=None, tool=None, usage=None,
                  finish=None, model=None):
    delta = {}
    if content is not None:
        delta["content"] = content
    if reasoning is not None:
        delta["reasoning_content"] = reasoning
    if tool is not None:
        delta["tool_calls"] = [tool]
    choice = {"index": 0, "delta": delta}
    if finish:
        choice["finish_reason"] = finish
    out = {"id": "chatcmpl-remote", "object": "chat.completion.chunk",
           "created": int(time.time()), "model": model or "remote",
           "choices": [choice]}
    if usage:
        out["usage"] = usage
    return out


def stream_anthropic(model, base_url, key, body, timeout=180):
    url = anthropic_root(base_url) + "/v1/messages"
    payload = _anthropic_payload(model, body)
    payload["stream"] = True
    headers = {"x-api-key": str(key or ""), "anthropic-version": "2023-06-01"}
    try:
        resp = _req(url, payload, headers, timeout=timeout)
    except Exception as e:
        yield _evt_error(_err_text(e))
        return
    usage = None
    stop_reason = None
    try:
        with resp:
            event = None
            for raw_line in resp:
                line = (raw_line.decode("utf-8", "ignore")
                        if isinstance(raw_line, bytes) else raw_line).rstrip("\r\n")
                if line.startswith("event:"):
                    event = line[6:].strip()
                    continue
                if not line.startswith("data:"):
                    continue
                ds = line[5:].strip()
                if not ds:
                    continue
                try:
                    j = json.loads(ds)
                except Exception:
                    continue
                t = j.get("type")
                if t == "message_start":
                    msg = j.get("message") or {}
                    u = msg.get("usage") or {}
                    usage = {"prompt_tokens": u.get("input_tokens") or 0,
                             "completion_tokens": u.get("output_tokens") or 0}
                    yield _evt(_openai_chunk(content="", model=model))
                elif t == "content_block_start":
                    blk = j.get("content_block") or {}
                    if blk.get("type") == "tool_use":
                        yield _evt(_openai_chunk(
                            tool={"index": int(j.get("index") or 0),
                                  "id": blk.get("id") or "",
                                  "type": "function",
                                  "function": {"name": blk.get("name") or "",
                                               "arguments": ""}},
                            model=model))
                elif t == "content_block_delta":
                    d = j.get("delta") or {}
                    kind = d.get("type")
                    ix = int(j.get("index") or 0)
                    if kind == "text_delta":
                        yield _evt(_openai_chunk(content=d.get("text") or "", model=model))
                    elif kind == "thinking_delta":
                        yield _evt(_openai_chunk(reasoning=d.get("thinking") or "", model=model))
                    elif kind == "input_json_delta":
                        yield _evt(_openai_chunk(
                            tool={"index": ix,
                                  "function": {"arguments": d.get("partial_json") or ""}},
                            model=model))
                elif t == "message_delta":
                    u = j.get("usage") or {}
                    if usage:
                        usage["completion_tokens"] = u.get("output_tokens") or usage.get("completion_tokens", 0)
                    stop_reason = (j.get("delta") or {}).get("stop_reason") or stop_reason
                elif t == "message_stop":
                    fin = "tool_calls" if stop_reason == "tool_use" else (
                        "length" if stop_reason == "max_tokens" else "stop")
                    yield _evt(_openai_chunk(content="", finish=fin, model=model))
                    if usage:
                        yield _evt(_openai_chunk(content="", usage=usage, model=model))
                    break
                elif t == "error":
                    yield _evt_error((j.get("error") or {}).get("message") or "远端返回错误")
                    return
                elif t == "ping":
                    continue
    except Exception as e:
        yield _evt_error("读取响应中断: %s" % e)
    finally:
        yield "data: [DONE]\n\n"


def once_anthropic(model, base_url, key, body, timeout=180):
    url = anthropic_root(base_url) + "/v1/messages"
    payload = _anthropic_payload(model, body)
    payload["stream"] = False
    headers = {"x-api-key": str(key or ""), "anthropic-version": "2023-06-01"}
    try:
        with _req(url, payload, headers, timeout=timeout) as r:
            j = json.loads(r.read().decode("utf-8", "ignore"))
    except Exception as e:
        return None, _err_text(e)
    text = ""
    tool_calls = []
    for blk in (j.get("content") or []):
        if blk.get("type") == "text":
            text += blk.get("text") or ""
        elif blk.get("type") == "thinking":
            continue
        elif blk.get("type") == "tool_use":
            tool_calls.append({"id": blk.get("id"), "type": "function",
                               "function": {"name": blk.get("name"),
                                            "arguments": json.dumps(blk.get("input") or {},
                                                                    ensure_ascii=False)}})
    u = j.get("usage") or {}
    msg = {"role": "assistant", "content": text}
    if tool_calls:
        msg["tool_calls"] = tool_calls
    return {"id": j.get("id") or "chatcmpl-remote", "object": "chat.completion",
            "created": int(time.time()), "model": model,
            "choices": [{"index": 0, "message": msg,
                         "finish_reason": "tool_calls" if tool_calls else
                         ("length" if (j.get("stop_reason") == "max_tokens") else "stop")}],
            "usage": {"prompt_tokens": u.get("input_tokens") or 0,
                      "completion_tokens": u.get("output_tokens") or 0}}, None


# ============================ 统一入口 ============================

def chat_stream(provider, model, body, timeout=180):
    proto = (provider.get("protocol") or "openai").lower()
    if proto == "anthropic":
        return stream_anthropic(model, provider.get("base_url"),
                                provider.get("api_key"), body, timeout)
    return stream_openai(model, provider.get("base_url"),
                         provider.get("api_key"), body, timeout)


def chat_once(provider, model, body, timeout=180):
    proto = (provider.get("protocol") or "openai").lower()
    if proto == "anthropic":
        return once_anthropic(model, provider.get("base_url"),
                              provider.get("api_key"), body, timeout)
    return once_openai(model, provider.get("base_url"),
                       provider.get("api_key"), body, timeout)
