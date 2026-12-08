# -*- coding: utf-8 -*-
"""ZENITH-X 卸载器。默认保留用户对话，--purge 连数据一起删。"""
import os
import shutil
import subprocess
import sys
import winreg

APP_NAME = "ZENITH-X"
LOCAL = os.environ.get("LOCALAPPDATA", os.path.expanduser("~"))
INSTALL_DIR = os.path.join(LOCAL, "Programs", APP_NAME)
DATA_DIR = os.path.join(LOCAL, APP_NAME)
SILENT = "--silent" in sys.argv
PURGE = "--purge" in sys.argv


def log(m):
    print(m, flush=True)


def stop_running():
    flags = 0x08000000 if os.name == "nt" else 0
    # wmic 在 Win11 24H2+ 已被系统移除（本机就没有），原来这两段查询会静默失败，
    # 卸载时进程根本停不掉。改走 CIM 的 PowerShell 入口，语义与原来一致。
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "Get-CimInstance Win32_Process | Where-Object { $_.Name -match '^python' "
             "-and $_.CommandLine -match 'ZenithX.py' } | ForEach-Object { $_.ProcessId }"],
            capture_output=True, text=True, timeout=30, creationflags=flags)
        for line in (out.stdout or "").splitlines():
            line = line.strip()
            if line.isdigit():
                subprocess.run(["taskkill", "/F", "/PID", line],
                               capture_output=True, creationflags=flags)
                log("  已停止界面进程 pid=" + line)
    except Exception:
        pass
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "Get-CimInstance Win32_Process -Filter \"Name='llama-server.exe'\" | "
             "Where-Object { $_.CommandLine -match 'zenith' } | ForEach-Object { $_.ProcessId }"],
            capture_output=True, text=True, timeout=30, creationflags=flags)
        for line in (out.stdout or "").splitlines():
            line = line.strip()
            if line.isdigit():
                subprocess.run(["taskkill", "/F", "/PID", line],
                               capture_output=True, creationflags=flags)
                log("  已停止模型进程 pid=" + line)
    except Exception:
        pass


def main():
    if not SILENT:
        a = input("卸载 ZENITH-X？（回车取消，输入 y 继续）").strip().lower()
        if a != "y":
            log("已取消")
            return
        p = input("同时删除所有对话和设置？（y/N）").strip().lower()
        if p == "y":
            globals()["PURGE"] = True

    log("停止运行中的程序…")
    stop_running()

    log("删除快捷方式…")
    for p in (
        os.path.join(os.path.expanduser("~"), "Desktop", APP_NAME + ".lnk"),
        os.path.join(os.environ.get("APPDATA", ""),
                     r"Microsoft\Windows\Start Menu\Programs", APP_NAME, APP_NAME + ".lnk"),
    ):
        try:
            if os.path.isfile(p):
                os.remove(p)
        except OSError:
            pass
    start_dir = os.path.join(os.environ.get("APPDATA", ""),
                             r"Microsoft\Windows\Start Menu\Programs", APP_NAME)
    shutil.rmtree(start_dir, ignore_errors=True)

    log("删除注册表项…")
    try:
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER,
                         r"Software\Microsoft\Windows\CurrentVersion\Uninstall\%s" % APP_NAME)
    except OSError:
        pass
    try:
        k = winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_SET_VALUE)
        winreg.DeleteValue(k, "ZX_DATA_DIR")
        winreg.CloseKey(k)
    except OSError:
        pass

    log("删除程序文件…")
    shutil.rmtree(INSTALL_DIR, ignore_errors=True)

    if PURGE:
        log("删除用户数据…")
        shutil.rmtree(DATA_DIR, ignore_errors=True)
    else:
        log("用户数据保留在: " + DATA_DIR)

    log("卸载完成")


if __name__ == "__main__":
    main()
