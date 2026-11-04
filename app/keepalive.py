"""ZENITH-X · 模型常驻守护

作用：让 llama-server 一直在后台跑着，这样打开界面就是"秒开"
（界面本身只需 2 秒，而模型冷加载要 8.6 秒）。

工作方式：
  * 每 5 秒检查一次模型服务健康状态，挂了就按配置重新拉起；
  * 连续快速失败会退避，避免疯狂重启；
  * 通过 <data>/model_keepalive.json 的 enabled 字段开关（默认开）；
  * idle_timeout_min > 0 时，空闲超过该分钟数就卸载模型释放显存；
  * 一般由开机自启脚本（安装开机自启.ps1）拉起，也可以手动运行。

空闲判定的实现说明（2026-10-11 修复）：
  活动信号取自 llama-server 的 /slots 接口里的 id_task —— 它是服务端的任务
  序号，每处理一次请求就前进，空闲时保持不变。旧版用的是一个每轮都被无条件
  刷新的 last_used 变量，导致 (now - last_used) 永远只有 5 秒，空闲卸载从来
  没有生效过；而且卸载后下一轮会立刻重新拉起，即使计时修好了也等于白卸。
  现在卸载由 idle_unloaded 置位阻止自动拉起，等外部（ask-zx.ps1 -EnsureOnly
  或ZENITH-X界面）重新加载后，健康分支会自动恢复常规守护。

注意：常驻会一直占着约 10 GB 显存；置 idle_timeout_min 后可自动释放。
"""

import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request

APP_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(APP_DIR, "zx_data")
CONFIG_FILE = os.path.join(DATA_DIR, "client_config.json")
KEEP_FILE = os.path.join(DATA_DIR, "model_keepalive.json")
LOG_FILE = os.path.join(DATA_DIR, "keepalive.log")
PAUSE_FILE = os.path.join(DATA_DIR, "model_paused.flag")

CHECK_INTERVAL = 5          # 正常轮询间隔（秒）
BOOT_TIMEOUT = 240          # 拉起后等模型加载完成的耐心值（秒）——模型加载实测约 11s，给足余量
FAIL_BACKOFF = [10, 20, 30, 60, 120]   # 连续失败时的退避


def log(msg):
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}\n")
    except Exception:
        pass


def load_json(path, default):
    """读 JSON。用 utf-8-sig：PowerShell 的 Set-Content -Encoding UTF8 会写 BOM，
    用普通 utf-8 解析会抛 "Unexpected UTF-8 BOM"，静默回落到默认值。"""
    for enc in ("utf-8-sig", "utf-8", "gbk"):
        try:
            with open(path, "r", encoding=enc) as f:
                return json.load(f)
        except FileNotFoundError:
            return default
        except Exception:
            continue
    return default


def keep_enabled():
    d = load_json(KEEP_FILE, {})
    # 与 App 端保持一致：文件缺失时按"关"处理（用户没安装守护就不该占显存）
    return bool(d.get("enabled", False))


def idle_timeout_min():
    """空闲多少分钟后自动卸载模型；0 或缺失 = 不自动卸载（一直常驻）。"""
    d = load_json(KEEP_FILE, {})
    try:
        return max(0, int(d.get("idle_timeout_min", 0) or 0))
    except Exception:
        return 0


def paused():
    """显式停机标记（由 ask-zx.ps1 -Stop 写入）。

    存在时守护不再自动拉起模型，避免"刚关掉又被装回来"；
    等模型被外部重新拉起后，由守护在健康分支自动清除。
    """
    return os.path.exists(PAUSE_FILE)


def port_open(port):
    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", port)) == 0


def healthy(port, timeout=3):
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=timeout) as r:
            return r.status == 200
    except Exception:
        return False


def slots_marker(port, timeout=3):
    """读 /slots，返回 (id_task 合计, 是否有槽位正在推理)。

    id_task 是服务端的任务序号，每处理一次请求就前进，空闲时不变，
    因此可以直接当作"模型是否真的被用过"的信号。读不到时返回 None。
    """
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/slots", timeout=timeout) as r:
            slots = json.load(r)
        if not isinstance(slots, list) or not slots:
            return None
        task_sum = 0
        busy = False
        for s in slots:
            try:
                task_sum += int(s.get("id_task") or 0)
            except Exception:
                pass
            if s.get("is_processing"):
                busy = True
        return (task_sum, busy)
    except Exception:
        return None


def build_cmd(cfg):
    """按应用配置拼出启动命令（与应用内保持一致）。"""
    cmd = [
        cfg["server_exe"], "-m", cfg["model_file"],
        "--host", cfg.get("host", "127.0.0.1"), "--port", str(cfg.get("port", 8080)),
        "-ngl", str(cfg.get("gpu_layers", 99)),
        "-c", str(cfg.get("ctx_size", 32768)),
        "--parallel", str(cfg.get("parallel", 1)),
        "--batch-size", str(cfg.get("batch_size", 1024)),
        "--ubatch-size", str(cfg.get("ubatch_size", 512)),
        "--cache-type-k", cfg.get("cache_k", "q8_0"),
        "--cache-type-v", cfg.get("cache_v", "q8_0"),
    ]
    if cfg.get("flash_attn", True):
        cmd += ["-fa", "on"]
    if cfg.get("jinja", True):
        cmd += ["--jinja"]
    if cfg.get("reasoning_effort"):
        cmd += ["--reasoning-effort", cfg["reasoning_effort"]]
    extra = cfg.get("extra_args", [])
    if isinstance(extra, list):
        cmd += [str(x) for x in extra]
    return cmd


def spawn(cfg):
    exe = cfg.get("server_exe", "")
    model = cfg.get("model_file", "")
    if not os.path.exists(exe) or not os.path.exists(model):
        log(f"跳过启动：找不到 exe 或模型（exe={exe} model={model}）")
        return None
    cmd = build_cmd(cfg)
    err_log = open(os.path.join(DATA_DIR, "llama_error.log"), "ab", buffering=0)
    kwargs = dict(cwd=os.path.dirname(exe), stdout=err_log, stderr=err_log)
    if sys.platform == "win32":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        p = subprocess.Popen(cmd, **kwargs)
        log(f"已启动模型服务 pid={p.pid}")
        return p
    except Exception as e:
        log(f"启动失败: {e}")
        return None
    finally:
        try:
            err_log.close()
        except Exception:
            pass


def stop_llama(proc):
    """停掉模型服务：优先停自己启动的；否则按端口找到持有者再停。"""
    if proc is not None and proc.poll() is None:
        try:
            proc.terminate()
            try:
                proc.wait(timeout=15)
            except Exception:
                proc.kill()
            log("已停止自己启动的模型服务")
            return
        except Exception as e:
            log(f"停止模型失败: {e}")
    port = 8080
    try:
        cfg = load_json(CONFIG_FILE, {}) or {}
        port = int(cfg.get("port", 8080))
    except Exception:
        pass
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             f"(Get-NetTCPConnection -LocalPort {port} -State Listen "
             f"-ErrorAction SilentlyContinue).OwningProcess"],
            capture_output=True, text=True, timeout=30).stdout
        for pid in [x for x in out.split() if x.strip()]:
            subprocess.run(["taskkill", "/F", "/PID", pid], capture_output=True)
            log(f"已按端口停止模型服务 pid={pid}")
    except Exception as e:
        log(f"按端口停止失败: {e}")


def main():
    log("守护启动")
    proc = None
    fail = 0
    last_activity = time.time()   # 最后一次"真的处理过请求"的时间
    last_id_task = None           # /slots 里读到的任务序号，用于判断活动
    idle_unloaded = False         # 因空闲卸载后置位，阻止自动拉起

    while True:
        try:
            if not keep_enabled():
                # 关掉常驻 = 全停：停模型 + 自身退出，把显存还给用户
                stop_llama(proc)
                log("按设置停止常驻并退出守护")
                return 0

            cfg = load_json(CONFIG_FILE, None)
            if not cfg:
                log("读不到 client_config.json，稍后重试")
                time.sleep(30)
                continue
            port = int(cfg.get("port", 8080))

            if healthy(port):
                fail = 0
                if idle_unloaded:
                    # 空闲卸载后服务又健康了，说明被外部重新拉起，恢复常规守护
                    idle_unloaded = False
                    last_activity = time.time()
                    log("检测到模型已被外部重新拉起，恢复常驻守护")
                if paused():
                    try:
                        os.remove(PAUSE_FILE)
                    except Exception:
                        pass
                    log("检测到模型已被重新拉起，清除停机标记并恢复守护")
                if proc is not None and proc.poll() is not None:
                    proc = None      # 我们启的进程退了，但服务还在（外部接管）

                # 只有真的处理过请求才算"使用"：看 /slots 的 id_task 有没有前进。
                # 注意不能像旧版那样无条件刷新计时，否则阈值永远达不到。
                marker = slots_marker(port)
                if marker is None:
                    last_activity = time.time()     # 读不到就当作有活动，宁可多占也不误卸
                else:
                    id_task, busy = marker
                    if last_id_task is None or busy or id_task != last_id_task:
                        last_activity = time.time()
                        last_id_task = id_task

                it = idle_timeout_min()
                if it > 0 and last_activity and (time.time() - last_activity) > it * 60:
                    log(f"空闲超过 {it} 分钟（id_task={last_id_task}），停止模型释放显存")
                    stop_llama(proc)
                    proc = None
                    idle_unloaded = True
                    last_activity = None
                    last_id_task = None
                    time.sleep(CHECK_INTERVAL)
                    continue
                time.sleep(CHECK_INTERVAL)
                continue

            # 不健康：先看端口是不是被别的实例占着但还没加载完
            if port_open(port):
                time.sleep(CHECK_INTERVAL)
                continue

            # 因空闲卸载、或被显式要求停机时，都不再自动拉起：等外部
            # （ask-zx.ps1 -EnsureOnly 或ZENITH-X界面）重新加载。
            # 否则刚关掉就立刻装回来，"停机"和"空闲卸载"都等于白做。
            if idle_unloaded or paused():
                time.sleep(CHECK_INTERVAL)
                continue

            # 需要拉起
            if proc is not None and proc.poll() is None:
                time.sleep(CHECK_INTERVAL)
                continue
            delay = FAIL_BACKOFF[min(fail, len(FAIL_BACKOFF) - 1)]
            if fail:
                log(f"第 {fail} 次失败，等待 {delay}s 后重试")
                time.sleep(delay)

            proc = spawn(cfg)
            if proc is None:
                fail += 1
                continue

            # 关键：模型加载要 10 秒以上，必须耐心等它变健康，
            # 否则会误判失败并再拉起第二个 llama-server（第二个抢不到端口，纯属浪费）。
            t_boot = time.time()
            healthy_ok = False
            while time.time() - t_boot < BOOT_TIMEOUT:
                if healthy(port):
                    healthy_ok = True
                    break
                if proc.poll() is not None:
                    log(f"模型进程提前退出 rc={proc.returncode}")
                    break
                time.sleep(1)

            if healthy_ok:
                log(f"模型已就绪（用 {int(time.time()-t_boot)}s）")
                fail = 0
            else:
                fail += 1
                log(f"启动后 {BOOT_TIMEOUT}s 内未就绪，记一次失败（第 {fail} 次）")
                # 进程还在但服务不健康：先停掉它，避免残留一个占显存却不工作的进程
                if proc.poll() is None:
                    try:
                        proc.terminate()
                        try:
                            proc.wait(timeout=15)
                        except Exception:
                            proc.kill()
                    except Exception:
                        pass
                proc = None
            time.sleep(CHECK_INTERVAL)
        except Exception as e:
            log(f"守护异常: {e}")
            time.sleep(10)


if __name__ == "__main__":
    sys.exit(main())
