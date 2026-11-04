# -*- coding: utf-8 -*-
"""测量 llama-server 冷/热启动到"可对话"的时间，比较不同加载参数。

用法： python boot_bench.py            # 每组 2 轮
       python boot_bench.py --rounds 1
结果写入同目录 boot_bench.json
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
MODEL = (r"C:\Users\adong\.lmstudio\models\HauhauCS"
         r"\Qwen3.6-35B-A3B-Uncensored-HauhauCS-Aggressive"
         r"\Qwen3.6-35B-A3B-Uncensored-HauhauCS-Aggressive-Q4_K_M.gguf")
PORT = 8095
BASE = [
    EXE, "-m", MODEL,
    "--host", "127.0.0.1", "--port", str(PORT),
    "-ngl", "99", "-c", "65536",
    "--parallel", "1", "--batch-size", "1024", "--ubatch-size", "512",
    "--cache-type-k", "q8_0", "--cache-type-v", "q8_0",
    "-t", "16", "-tb", "16", "-fa", "on", "--jinja",
    "--n-cpu-moe", "24",
]

CASES = {
    "baseline": [],
    "no-repack": ["--no-repack"],
    "nommap": ["-lm", "none"],
}


def port_open():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.2)
        return s.connect_ex(("127.0.0.1", PORT)) == 0


def health_ok():
    try:
        with urllib.request.urlopen("http://127.0.0.1:%d/health" % PORT, timeout=2) as r:
            body = r.read()
            return r.status == 200 and b'"ok"' in body
    except Exception:
        return False


def first_token():
    body = json.dumps({"messages": [{"role": "user", "content": "你好"}],
                       "max_tokens": 1, "temperature": 0, "cache_prompt": False,
                       "chat_template_kwargs": {"enable_thinking": False}}).encode()
    req = urllib.request.Request("http://127.0.0.1:%d/v1/chat/completions" % PORT,
                                 data=body, headers={"Content-Type": "application/json"})
    t = time.time()
    with urllib.request.urlopen(req, timeout=600) as r:
        r.read()
    return time.time() - t


def load_time_from_log(path):
    """日志里 llama.cpp 自己报的模型加载耗时（ms）。"""
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            txt = f.read()
    except Exception:
        return None
    import re
    m = re.findall(r"load time\s*=\s*([\d.]+)\s*ms", txt)
    return float(m[-1]) / 1000.0 if m else None


def run_case(name, extra, log_path):
    cmd = BASE + extra
    with open(log_path, "wb") as log:
        t0 = time.time()
        p = subprocess.Popen(cmd,
                             stdout=log, stderr=subprocess.STDOUT,
                             creationflags=subprocess.CREATE_NO_WINDOW)
    t_port = t_health = None
    try:
        while time.time() - t0 < 900:
            if p.poll() is not None:
                return {"case": name, "error": "exited %s" % p.returncode}
            if t_port is None and port_open():
                t_port = time.time() - t0
            if t_port is not None and health_ok():
                t_health = time.time() - t0
                break
            time.sleep(0.05)
        if t_health is None:
            return {"case": name, "error": "timeout"}
        t_tok = first_token()
        return {"case": name, "port": round(t_port, 2), "ready": round(t_health, 2),
                "first_tok": round(t_tok, 2), "total_to_first": round(t_health + t_tok, 2),
                "load_time": load_time_from_log(log_path)}
    finally:
        try:
            p.kill()
            p.wait(timeout=20)
        except Exception:
            pass
        time.sleep(2)


def main():
    rounds = 2
    if "--rounds" in sys.argv:
        rounds = int(sys.argv[sys.argv.index("--rounds") + 1])
    out = []
    # 先热一次文件缓存（结果丢弃），否则第一组永远背着冷盘惩罚
    print("预热页缓存（结果不计）…", flush=True)
    run_case("warmup-dump", CASES["baseline"], os.path.join(HERE, "boot_log_tmp.txt"))
    for r in range(rounds):
        for name, extra in CASES.items():
            log_path = os.path.join(HERE, "boot_log_%s.txt" % name)
            res = run_case(name, extra, log_path)
            res["round"] = r + 1
            print(json.dumps(res, ensure_ascii=False), flush=True)
            out.append(res)
    with open(os.path.join(HERE, "boot_bench.json"), "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    main()
