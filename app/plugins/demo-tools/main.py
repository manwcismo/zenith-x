# -*- coding: utf-8 -*-
"""示例插件：stdio 工具入口。

调用约定（qwen_plugins.run_tool 负责实现）：
  stdin  : {"tool":"demo_echo","plugin":"demo-tools","arguments":{...}}
  stdout : 直接回灌给模型的文本（建议人类可读；要结构化就输出 JSON 字符串）
  退出码 : 0 = 成功，非 0 = 失败（stderr 会作为错误信息）

新增工具只需：在 plugin.json 的 tools 里加一条，然后在这里加一个分支。
"""
import json
import os
import platform
import shutil
import sys


def _sysinfo(detail=False):
    disk = shutil.disk_usage("C:\\") if sys.platform.startswith("win") else shutil.disk_usage("/")
    free_gb = disk.free / (1024 ** 3)
    total_gb = disk.total / (1024 ** 3)
    lines = [
        "系统：%s %s" % (platform.system(), platform.release()),
        "架构：%s" % platform.machine(),
        "Python：%s" % platform.python_version(),
        "CPU 核心：%s" % (os.cpu_count() or "未知"),
        "C 盘剩余：%.1f GB / 共 %.1f GB" % (free_gb, total_gb),
    ]
    if detail:
        lines.append("主机名：%s" % platform.node())
        lines.append("处理器：%s" % (platform.processor() or "未知"))
    return "\n".join(lines)


def main():
    try:
        raw = sys.stdin.read()
        req = json.loads(raw) if raw.strip() else {}
    except Exception as e:
        sys.stderr.write("参数不是合法 JSON：%s" % e)
        return 2

    tool = str(req.get("tool") or "")
    args = req.get("arguments") or {}
    if not isinstance(args, dict):
        args = {}

    if tool == "demo_sysinfo":
        print(_sysinfo(bool(args.get("detail"))))
        return 0

    if tool == "demo_echo":
        text = args.get("text")
        if text is None or str(text) == "":
            sys.stderr.write("缺少必填参数 text")
            return 3
        print("插件回显：%s" % text)
        return 0

    sys.stderr.write("未知工具：%s" % tool)
    return 4


if __name__ == "__main__":
    sys.exit(main())
