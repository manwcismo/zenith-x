# -*- coding: utf-8 -*-
"""ZENITH-X 安装器（用户级，不需要管理员）。

为什么不用 PowerShell：这台机器上 PS 5.1 的 AMSI 扫描会在编译脚本块时
直接 AccessViolation 崩掉，所以安装/卸载全部用 Python 做。
"""
import os
import shutil
import subprocess
import sys
import winreg

APP_NAME = "ZENITH-X"
VERSION = "1.0.0"
PUBLISHER = "ZENITH-X"

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(os.path.dirname(HERE), "app")
LOCAL = os.environ.get("LOCALAPPDATA", os.path.expanduser("~"))
INSTALL_DIR = os.path.join(LOCAL, "Programs", APP_NAME)
APP_DIR = os.path.join(INSTALL_DIR, "app")
DATA_DIR = os.path.join(LOCAL, APP_NAME, "data")
UNINSTALL_PY = os.path.join(INSTALL_DIR, "uninstall.py")


def _pick_python():
    """找出可用的 Python 解释器，返回 (python.exe, pythonw.exe)。

    以前这里是两行写死的 C:\\Users\\owner\\miniconda3\\pythonw.exe ——
    安装器于是只对作者本机有效：换台机器快捷方式指向不存在的路径，
    而 pythonw 不弹窗，双击后什么都不会发生，连报错都看不到。

    优先级：安装器自己用的解释器 > PATH > py 启动器 > 常见安装位置。
    安装器本身就是用 Python 跑的，sys.executable 永远是最可靠的那个。
    """
    cands = []

    exe = sys.executable or ""
    if exe:
        cands.append(exe)

    for name in ("python.exe", "pythonw.exe"):
        found = shutil.which(name)
        if found:
            cands.append(found)

    # py 启动器：Windows 官方安装包默认会装，能问到真实解释器路径
    try:
        out = subprocess.run(["py", "-3", "-c", "import sys;print(sys.executable)"],
                             capture_output=True, text=True, timeout=15)
        if out.returncode == 0 and out.stdout.strip():
            cands.append(out.stdout.strip())
    except Exception:
        pass

    local = os.environ.get("LOCALAPPDATA", "")
    for ver in ("313", "312", "311", "310"):
        cands.append(os.path.join(local, "Programs", "Python", "Python" + ver, "python.exe"))
        cands.append(os.path.join(r"C:\Program Files", "Python" + ver, "python.exe"))

    for path in cands:
        if not path or not os.path.isfile(path):
            continue
        if not os.path.basename(path).lower().startswith("python"):
            continue
        py = path
        # 传进来的是 pythonw 就反推 python，反过来也一样；两个都要能用
        pyw = os.path.join(os.path.dirname(py),
                           "pythonw.exe" if py.lower().endswith("python.exe") else "python.exe")
        if not os.path.isfile(pyw):
            pyw = py
        return py, pyw
    return "", ""


PYTHON, PYTHONW = _pick_python()

SKIP_DIRS = {"__pycache__", "zx_data", "_attic"}
SKIP_PREFIX = ("_", ".ep", ".git")
SKIP_FILES = ("uninstall.py", "launcher_src.cs")


def log(msg):
    print(msg, flush=True)


def copy_app():
    if not os.path.isdir(SRC):
        raise SystemExit("找不到源目录: " + SRC)
    os.makedirs(APP_DIR, exist_ok=True)
    n = 0
    for root, dirs, files in os.walk(SRC):
        dirs[:] = [d for d in dirs
                   if d not in SKIP_DIRS and not d.startswith(SKIP_PREFIX)]
        rel = os.path.relpath(root, SRC)
        dst = APP_DIR if rel == "." else os.path.join(APP_DIR, rel)
        os.makedirs(dst, exist_ok=True)
        for fn in files:
            if fn in SKIP_FILES or fn.startswith("_") or ".bak" in fn.lower():
                continue
            shutil.copy2(os.path.join(root, fn), os.path.join(dst, fn))
            n += 1
    log("[2/6] 复制程序文件 %d 个" % n)


def seed_data():
    os.makedirs(DATA_DIR, exist_ok=True)
    src_data = os.path.join(SRC, "zx_data")
    first = not os.path.exists(os.path.join(DATA_DIR, "client_config.json"))
    if first:
        for fn in ("client_config.json", "users.json", "model_keepalive.json",
                   "logo_zenith_256.png", "zenith.ico"):
            s = os.path.join(src_data, fn)
            if os.path.isfile(s):
                shutil.copy2(s, os.path.join(DATA_DIR, fn))
    log("[3/6] 用户数据目录 " + ("已初始化" if first else "已存在，保留原数据"))


def set_env():
    key = winreg.CreateKey(winreg.HKEY_CURRENT_USER, "Environment")
    winreg.SetValueEx(key, "ZX_DATA_DIR", 0, winreg.REG_SZ, DATA_DIR)
    exe = os.path.join(r"C:\zenith\llama-b11146-bin-win-cuda-13.4-x64", "llama-server.exe")
    winreg.SetValueEx(key, "ZX_LLAMA_SERVER", 0, winreg.REG_SZ, exe)
    winreg.CloseKey(key)
    log("[4/6] 环境变量 ZX_DATA_DIR / ZX_LLAMA_SERVER")


def make_shortcut(path, icon):
    from win32com.client import Dispatch
    sh = Dispatch("WScript.Shell")
    lnk = sh.CreateShortcut(path)
    lnk.TargetPath = PYTHONW
    lnk.Arguments = '"%s"' % os.path.join(APP_DIR, "ZenithX.py")
    lnk.WorkingDirectory = APP_DIR
    if os.path.isfile(icon):
        lnk.IconLocation = icon + ",0"
    lnk.Description = "ZENITH-X - local AI workspace"
    lnk.WindowStyle = 1
    lnk.Save()


def shortcuts():
    icon = os.path.join(INSTALL_DIR, "zenith.ico")
    src_icon = os.path.join(SRC, "zx_data", "zenith.ico")
    if os.path.isfile(src_icon):
        shutil.copy2(src_icon, icon)
    desktop = os.path.join(os.path.expanduser("~"), "Desktop")
    make_shortcut(os.path.join(desktop, APP_NAME + ".lnk"), icon)
    start = os.path.join(os.environ.get("APPDATA", ""), r"Microsoft\Windows\Start Menu\Programs", APP_NAME)
    os.makedirs(start, exist_ok=True)
    make_shortcut(os.path.join(start, APP_NAME + ".lnk"), icon)
    log("[5/6] 桌面与开始菜单快捷方式")


def register_uninstall():
    uninstall_src = os.path.join(HERE, "uninstall.py")
    if os.path.isfile(uninstall_src):
        shutil.copy2(uninstall_src, UNINSTALL_PY)
    cmd = '"%s" "%s"' % (PYTHON, UNINSTALL_PY)
    key = winreg.CreateKey(winreg.HKEY_CURRENT_USER,
                           r"Software\Microsoft\Windows\CurrentVersion\Uninstall\%s" % APP_NAME)
    vals = [
        ("DisplayName", APP_NAME),
        ("DisplayVersion", VERSION),
        ("Publisher", PUBLISHER),
        ("DisplayIcon", os.path.join(INSTALL_DIR, "zenith.ico") + ",0"),
        ("InstallLocation", INSTALL_DIR),
        ("UninstallString", cmd),
        ("QuietUninstallString", cmd + " --silent"),
    ]
    for k, v in vals:
        winreg.SetValueEx(key, k, 0, winreg.REG_SZ, v)
    winreg.SetValueEx(key, "NoModify", 0, winreg.REG_DWORD, 1)
    winreg.SetValueEx(key, "NoRepair", 0, winreg.REG_DWORD, 1)
    size = 0
    for root, dirs, files in os.walk(INSTALL_DIR):
        for f in files:
            try:
                size += os.path.getsize(os.path.join(root, f))
            except OSError:
                pass
    winreg.SetValueEx(key, "EstimatedSize", 0, winreg.REG_DWORD, max(1, size // 1024))
    winreg.CloseKey(key)
    log("[6/6] 已注册到「应用和功能」")


def main():
    # 找不到解释器就别往下装了：快捷方式会指向空路径，
    # 用户双击后既没窗口也没报错，只会以为"装坏了"。
    if not PYTHON or not os.path.isfile(PYTHON):
        log("[!] 没有找到可用的 Python 解释器，安装中止。")
        log("    请先安装 Python 3.10 或更高版本，安装时勾选"
            " \"Add python.exe to PATH\"，然后重新运行安装器。")
        raise SystemExit(2)

    log("[1/6] 创建目录")
    log("      解释器: " + PYTHON)
    os.makedirs(INSTALL_DIR, exist_ok=True)
    copy_app()
    seed_data()
    set_env()
    shortcuts()
    register_uninstall()
    print()
    log("安装完成")
    log("  程序: " + INSTALL_DIR)
    log("  数据: " + DATA_DIR)
    log("  卸载: 设置 → 应用 → ZENITH-X，或运行 " + UNINSTALL_PY)


if __name__ == "__main__":
    main()
