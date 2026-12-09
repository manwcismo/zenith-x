# -*- coding: utf-8 -*-
"""只测速，不启服务：打已经在跑的 llama-server。"""
import json, os, sys, time, urllib.request

PORT = int(os.environ.get("ZX_PORT", "8080"))

def run(prompt, max_tokens=200):
    payload = {
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": max_tokens, "temperature": 0.7, "stream": True,
        "stream_options": {"include_usage": True},
        "chat_template_kwargs": {"enable_thinking": False},
    }
    req = urllib.request.Request("http://127.0.0.1:%d/v1/chat/completions" % PORT,
                                 data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json"})
    t0 = time.time(); ttft = None; n = 0; usage = {}
    with urllib.request.urlopen(req, timeout=600) as r:
        for raw in r:
            line = raw.decode("utf-8", "replace").strip()
            if not line.startswith("data:"):
                continue
            d = line[5:].strip()
            if d == "[DONE]":
                break
            try:
                j = json.loads(d)
            except Exception:
                continue
            if j.get("usage"):
                usage = j["usage"]
            delta = (j.get("choices") or [{}])[0].get("delta") or {}
            if delta.get("content") or delta.get("reasoning_content"):
                if ttft is None:
                    ttft = time.time() - t0
                n += 1
    total = time.time() - t0
    dec = n / (total - ttft) if ttft and total > ttft else 0
    return ttft or -1, dec, n, usage.get("prompt_tokens"), total

if __name__ == "__main__":
    print("SHORT", "%.2f %.1f %d %s %.1f" % run("用一句话说明什么是量子纠缠。"))
    long_p = ("以下是背景材料，读完后一句话总结主题。\n" +
              ("本地大模型推理依赖显存带宽，专家混合模型每次只激活部分专家。" * 90))
    print("LONG ", "%.2f %.1f %d %s %.1f" % run(long_p, 160))
    print("WARM ", "%.2f %.1f %d %s %.1f" % run("1+1等于几？只回答数字。", 8))
