# -*- coding: utf-8 -*-
"""测量 llama-server 启动期间的真实磁盘读取量 + 加载耗时。

mmap 的页错误不计入进程 IO 计数，所以这里读 PhysicalDisk 性能计数器。
用法： python boot_io.py [case ...]
"""
import json
import os
import re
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
PORT = 8096
BASE = [EXE, "-m", MODEL, "--host", "127.0.0.1", "--port", str(PORT),
        "-ngl", "99", "-c", "65536", "--parallel", "1",
        "--batch-size", "1024", "--ubatch-size", "512",
        "--cache-type-k", "q8_0", "--cache-type-v", "q8_0",
        "-t", "16", "-tb", "16", "-fa", "on", "--jinja", "--n-cpu-moe", "24"]

CASES = {
    "baseline": [],
    "no-repack": ["--no-repack"],
    "no-repack+nowarm": ["--no-repack", "--no-warmup"],
}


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


class DiskSampler(threading.Thread):
    """累计 PhysicalDisk 读取字节（每秒采样）。"""

    def __init__(self):
        super().__init__(daemon=True)
        self.total = 0
        self.stop = False

    def run(self):
        p = subprocess.Popen(["typeperf", r"\PhysicalDisk(_Total)\Disk Read Bytes/sec",
                              "-sc", "600", "-si", "1"],
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                             text=True, creationflags=subprocess.CREATE_NO_WINDOW)
        for line in p.stdout:
            if self.stop:
                p.kill()
                break
            m = re.match(r'"[^"]+","([\d.]+)"', line.strip())
            if m:
                try:
                    self.total += int(float(m.group(1)))
                except ValueError:
                    pass


def run_case(name, extra):
    log_path = os.path.join(HERE, "io_log_%s.txt" % name)
    s = DiskSampler()
    with open(log_path, "wb") as log:
        t0 = time.time()
        p = subprocess.Popen(BASE + extra, stdout=log, stderr=subprocess.STDOUT,
                             creationflags=subprocess.CREATE_NO_WINDOW)
        s.start()
        try:
            while time.time() - t0 < 600:
                if p.poll() is not None:
                    return {"case": name, "error": "exit %s" % p.returncode}
                if port_open() and health_ok():
                    break
                time.sleep(0.1)
            ready = time.time() - t0
        finally:
            s.stop = True
            try:
                p.kill(); p.wait(timeout=20)
            except Exception:
                pass
        time.sleep(1.5)
    return {"case": name, "ready": round(ready, 2),
            "disk_read_gb": round(s.total / 1024 ** 3, 2),
            "eff_gbs": round(s.total / 1024 ** 3 / ready, 2)}


def main():
    names = [a for a in sys.argv[1:] if a in CASES] or ["no-repack"]
    out = []
    for n in names:
        r = run_case(n, CASES[n])
        print(json.dumps(r, ensure_ascii=False), flush=True)
        out.append(r)
    path = os.path.join(HERE, "boot_io.json")
    old = []
    if os.path.exists(path):
        try:
            old = json.load(open(path, encoding="utf-8"))
        except Exception:
            old = []
    json.dump(old + out, open(path, "w", encoding="utf-8"), ensure_ascii=False, indent=2)


if __name__ == "__main__":
    main()
