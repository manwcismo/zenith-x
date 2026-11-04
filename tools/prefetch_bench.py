# -*- coding: utf-8 -*-
"""验证"启动 llama-server 的同时顺序预读模型文件"是否会拖慢/加速加载。

原理：mmap 是按需 4KB 缺页，随机缺页效率低于大块顺序读。
如果预读线程先把页缓存填热，llama-server 的缺页就变成内存命中。
"""
import json
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
EXE = r"C:\zenith\llama-b11146-bin-win-cuda-13.4-x64\llama-server.exe"
MODEL = (r"C:\Users\adong\.lmstudio\models\HauhauCS"
         r"\Qwen3.6-35B-A3B-Uncensored-HauhauCS-Aggressive"
         r"\Qwen3.6-35B-A3B-Uncensored-HauhauCS-Aggressive-Q4_K_M.gguf")
PORT = 8098
BASE = [EXE, "-m", MODEL, "--host", "127.0.0.1", "--port", str(PORT),
        "-ngl", "99", "-c", "65536", "--parallel", "1",
        "--batch-size", "1024", "--ubatch-size", "512",
        "--cache-type-k", "q8_0", "--cache-type-v", "q8_0",
        "-t", "16", "-tb", "16", "-fa", "on", "--jinja", "--n-cpu-moe", "24"]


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


def prefetcher(stop, stats):
    buf = bytearray(8 << 20)
    read = 0
    try:
        with open(MODEL, "rb", buffering=0) as f:
            while not stop.is_set():
                n = f.readinto(buf)
                if not n:
                    break
                read += n
    except Exception:
        pass
    stats["read_gb"] = round(read / 1024 ** 3, 2)


def run(prefetch):
    stop = threading.Event()
    stats = {}
    with open(os.devnull, "wb") as dn:
        t0 = time.time()
        p = subprocess.Popen(BASE, stdout=dn, stderr=subprocess.STDOUT,
                             creationflags=subprocess.CREATE_NO_WINDOW)
        th = None
        if prefetch:
            th = threading.Thread(target=prefetcher, args=(stop, stats), daemon=True)
            th.start()
        try:
            while time.time() - t0 < 600:
                if p.poll() is not None:
                    return {"prefetch": prefetch, "error": p.returncode}
                if port_open() and health_ok():
                    break
                time.sleep(0.1)
            ready = time.time() - t0
        finally:
            stop.set()
            try:
                p.kill(); p.wait(timeout=20)
            except Exception:
                pass
        if th:
            th.join(timeout=5)
        time.sleep(2)
    return {"prefetch": prefetch, "ready": round(ready, 2), **stats}


if __name__ == "__main__":
    out = []
    for pf in (False, True, True, False):
        r = run(pf)
        print(json.dumps(r, ensure_ascii=False), flush=True)
        out.append(r)
    json.dump(out, open(os.path.join(HERE, "prefetch_bench.json"), "w", encoding="utf-8"),
              ensure_ascii=False, indent=2)
