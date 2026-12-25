# -*- coding: utf-8 -*-
"""对比 --no-repack 对预填充/生成速度的影响（启动快 2 秒值不值）。

用法： python speed_bench.py baseline no-repack
"""
import json
import os
import socket
import subprocess
import sys
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
EXE = r"C:\zenith\llama-b11146-bin-win-cuda-13.4-x64\llama-server.exe"
MODEL = (r"C:\Users\owner\.lmstudio\models\HauhauCS"
         r"\Qwen3.6-35B-A3B-Uncensored-HauhauCS-Aggressive"
         r"\Qwen3.6-35B-A3B-Uncensored-HauhauCS-Aggressive-Q4_K_M.gguf")
PORT = 8097
BASE = [EXE, "-m", MODEL, "--host", "127.0.0.1", "--port", str(PORT),
        "-ngl", "99", "-c", "65536", "--parallel", "1",
        "--batch-size", "1024", "--ubatch-size", "512",
        "--cache-type-k", "q8_0", "--cache-type-v", "q8_0",
        "-t", "16", "-tb", "16", "-fa", "on", "--jinja", "--n-cpu-moe", "24"]
CASES = {"baseline": [], "no-repack": ["--no-repack"]}

# 约 2000 token 的密集中文正文，模拟"带一屏上下文再提问"
PARA = ("在嵌入式系统里，中断服务程序必须尽量短小，把耗时的工作推迟到下半部处理。"
        "如果把一段很长的循环放进中断上下文，其它中断会被长时间屏蔽，系统看起来就像卡死了。"
        "常见做法是用环形缓冲区把数据搬走，然后在主循环或工作队列里慢慢解析。")


def port_open():
    with socket.socket() as s:
        s.settimeout(0.2)
        return s.connect_ex(("127.0.0.1", PORT)) == 0


def health_ok():
    try:
        with urllib.request.urlopen("http://127.0.0.1:%d/health" % PORT, timeout=2) as r:
            return r.status == 200 and b'"ok"' in r.read()
    except Exception:
        return False


def chat(prompt, max_tokens):
    body = json.dumps({"messages": [{"role": "user", "content": prompt}],
                       "max_tokens": max_tokens, "temperature": 0,
                       "cache_prompt": False,
                       "chat_template_kwargs": {"enable_thinking": False}}).encode()
    req = urllib.request.Request("http://127.0.0.1:%d/v1/chat/completions" % PORT,
                                 data=body, headers={"Content-Type": "application/json"})
    t = time.time()
    with urllib.request.urlopen(req, timeout=900) as r:
        d = json.loads(r.read())
    return time.time() - t, d.get("timings") or {}


def run_case(name):
    extra = CASES[name]
    log_path = os.path.join(HERE, "speed_log_%s.txt" % name)
    with open(log_path, "wb") as log:
        t0 = time.time()
        p = subprocess.Popen(BASE + extra, stdout=log, stderr=subprocess.STDOUT,
                             creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            while time.time() - t0 < 600:
                if p.poll() is not None:
                    return {"case": name, "error": "exit %s" % p.returncode}
                if port_open() and health_ok():
                    break
                time.sleep(0.1)
            ready = time.time() - t0
            long_prompt = PARA * 60   # ≈ 2000+ 字
            wall, tm = chat(long_prompt, 64)
            return {"case": name, "ready": round(ready, 2),
                    "prompt_n": tm.get("prompt_n"),
                    "prefill_tps": round(tm.get("prompt_per_second") or 0, 1),
                    "gen_tps": round(tm.get("predicted_per_second") or 0, 1),
                    "first_token_s": round((tm.get("prompt_ms") or 0) / 1000, 2),
                    "wall": round(wall, 2)}
        finally:
            try:
                p.kill(); p.wait(timeout=20)
            except Exception:
                pass
            time.sleep(2)


if __name__ == "__main__":
    names = [a for a in sys.argv[1:] if a in CASES] or list(CASES)
    out = []
    for n in names:
        r = run_case(n)
        print(json.dumps(r, ensure_ascii=False), flush=True)
        out.append(r)
    json.dump(out, open(os.path.join(HERE, "speed_bench.json"), "w", encoding="utf-8"),
              ensure_ascii=False, indent=2)
