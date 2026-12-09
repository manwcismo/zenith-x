# -*- coding: utf-8 -*-
"""zenith 参数基准：启动 llama-server -> 量首字/解码/内存 -> 关闭。只操作自己的子进程。"""
import json, os, re, subprocess, sys, time, urllib.request, urllib.error

EXE = r"C:\zenith\llama-b11146-bin-win-cuda-13.4-x64\llama-server.exe"
MODEL = r"C:\Users\adong\.lmstudio\models\HauhauCS\Qwen3.6-35B-A3B-Uncensored-HauhauCS-Aggressive\Qwen3.6-35B-A3B-Uncensored-HauhauCS-Aggressive-Q4_K_M.gguf"
PORT = int(os.environ.get("ZX_PORT", "8090"))
LOG = os.path.join(os.environ.get("TEMP", "."), "zx_bench_server.log")

def post(path, payload, timeout=600):
    req = urllib.request.Request(
        "http://127.0.0.1:%d%s" % (PORT, path),
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    return urllib.request.urlopen(req, timeout=timeout)

def health():
    try:
        with urllib.request.urlopen("http://127.0.0.1:%d/health" % PORT, timeout=3) as r:
            return r.status == 200
    except Exception:
        return False

def mem_mb(pid):
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "(Get-Process -Id %d).WorkingSet64" % pid],
            capture_output=True, text=True, timeout=10)
        return int(out.stdout.strip()) / 1024 / 1024
    except Exception:
        return -1

def vram_used():
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=8)
        return int(out.stdout.strip().splitlines()[0])
    except Exception:
        return -1

def sys_free_gb():
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "[math]::Round((Get-CimInstance Win32_OperatingSystem).FreePhysicalMemory/1MB,2)"],
            capture_output=True, text=True, timeout=10)
        return float(out.stdout.strip())
    except Exception:
        return -1

def run_stream(prompt, max_tokens=220):
    """返回 (首字秒, 解码 tok/s, 生成 token 数, prompt token 数)"""
    payload = {
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": max_tokens,
        "temperature": 0.7,
        "stream": True,
        "stream_options": {"include_usage": True},
        "chat_template_kwargs": {"enable_thinking": False},
    }
    t0 = time.time()
    ttft = None
    n_tok = 0
    usage = {}
    with post("/v1/chat/completions", payload) as r:
        for raw in r:
            line = raw.decode("utf-8", "replace").strip()
            if not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if data == "[DONE]":
                break
            try:
                j = json.loads(data)
            except Exception:
                continue
            if j.get("usage"):
                usage = j["usage"]
            ch = (j.get("choices") or [{}])[0]
            delta = ch.get("delta") or {}
            if delta.get("content") or delta.get("reasoning_content"):
                if ttft is None:
                    ttft = time.time() - t0
                n_tok += 1
    total = time.time() - t0
    dec = (n_tok / (total - (ttft or 0))) if ttft and total > (ttft or 0) else 0
    return ttft, dec, n_tok, usage.get("prompt_tokens"), total

def main():
    ncmoe = int(sys.argv[1])
    ctx = int(sys.argv[2])
    threads = int(sys.argv[3]) if len(sys.argv) > 3 else 16
    cmd = [
        EXE, "-m", MODEL, "--host", "127.0.0.1", "--port", str(PORT),
        "-ngl", "99", "-c", str(ctx), "--parallel", "1",
        "--batch-size", "1024", "--ubatch-size", "512",
        "--cache-type-k", "q8_0", "--cache-type-v", "q8_0",
        "-t", str(threads), "-tb", str(threads),
        "-fa", "on", "--jinja",
        "--n-cpu-moe", str(ncmoe),
    ] + sys.argv[4:]
    print("CMD:", " ".join(cmd[1:]))
    free_before = sys_free_gb()
    t0 = time.time()
    with open(LOG, "wb") as lf:
        p = subprocess.Popen(cmd, stdout=lf, stderr=subprocess.STDOUT,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    try:
        deadline = time.time() + 420
        while time.time() < deadline:
            if p.poll() is not None:
                print("!! 进程提前退出，码", p.returncode)
                print(open(LOG, "r", encoding="utf-8", errors="replace").read()[-3000:])
                return
            if health():
                break
            time.sleep(1)
        else:
            print("!! 加载超时")
            return
        load = time.time() - t0
        time.sleep(1)
        mem = mem_mb(p.pid)
        vram = vram_used()
        free_after = sys_free_gb()
        print("RESULT load_s=%.1f mem_mb=%.0f vram_mb=%d free_before=%.2f free_after=%.2f"
              % (load, mem, vram, free_before, free_after))

        # 短对话
        ttft, dec, n, pt, total = run_stream("用一句话说明什么是量子纠缠。")
        print("SHORT ttft=%.2f dec=%.1f gen=%d prompt=%s total=%.1f" % (ttft or -1, dec, n, pt, total))
        # 长对话 ~3000 token
        long_prompt = ("以下是需要你记住的背景材料，请读完后用一句话总结它的主题。\n" +
                       ("本地大模型推理依赖显存带宽，专家混合模型每次只激活部分专家。" * 90))
        ttft, dec, n, pt, total = run_stream(long_prompt, 200)
        print("LONG ttft=%.2f dec=%.1f gen=%d prompt=%s total=%.1f" % (ttft or -1, dec, n, pt, total))
        # 超长对话 ~8000 token：验证大上下文下不吃爆显存
        xl = ("以下是需要你记住的背景材料，请读完后用一句话总结它的主题。\n" +
              ("本地大模型推理依赖显存带宽，专家混合模型每次只激活部分专家。" * 450))
        ttft, dec, n, pt, total = run_stream(xl, 120)
        print("XLONG ttft=%.2f dec=%.1f gen=%d prompt=%s total=%.1f vram=%d"
              % (ttft or -1, dec, n, pt, total, vram_used()))
        # 稳态再测一次短对话
        ttft, dec, n, pt, total = run_stream("1+1等于几？只回答数字。")
        print("WARM ttft=%.2f dec=%.1f gen=%d prompt=%s total=%.1f" % (ttft or -1, dec, n, pt, total))
        print("MEM_AFTER mem_mb=%.0f free=%.2f vram=%d" % (mem_mb(p.pid), sys_free_gb(), vram_used()))
    finally:
        try:
            p.terminate()
            p.wait(timeout=15)
        except Exception:
            try:
                p.kill()
            except Exception:
                pass
        time.sleep(2)

if __name__ == "__main__":
    main()
