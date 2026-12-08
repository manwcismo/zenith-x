"""ZENITH-X · 命令执行与权限分级

三档权限（与界面一致）：
  0 = 仅可查看   只读，拒绝一切命令执行（模型仍可正常聊天）
  1 = 工作区内修改  只允许在工作区目录内执行；默认 shell=False，按 argv 直接 exec
  2 = 完全权限   可执行任意已批准的命令（仍是逐条用户确认）

执行方式（与旧版最重要的区别）：
  * 「工作区内修改」档 **不再用 shell=True 解释用户字符串**。
    命令先被解析成 argv，再用 subprocess.run(argv, shell=False) 直接 exec，
    因此分号、&、|、> 这类元字符根本不会被任何人解释。
  * 只有 cmd 内建命令（dir/type/copy/... 这些没有独立 exe 的）才走
    cmd.exe /d /s /c；走这条路之前会先做一次严格审计：
    拒绝所有 shell 元字符、重定向、百分号变量、叹号延迟展开、脱字符转义、括号与换行。
  * 「工作区内修改」档拒绝解释器跳板：python -c / powershell -c / node -e /
    cmd /c / mshta / wscript / rundll32 ... 不给"用一行内联脚本绕开黑名单"的口子。
  * 「完全权限」档仍允许 shell=True（用户已逐条确认，语义就是"随便跑"）。

边界说明（不要把它当沙箱）：
  * 这是"防手滑 + 防提示词误触"的护栏，不是安全沙箱。
    允许执行的解释器（python script.py）本身仍能做任何事——
    真正需要隔离时请把权限降到「仅可查看」，或不要在工作区里放敏感数据。

设计原则：
  * 每一条命令都必须经过用户在界面上确认（本模块只做"是否允许"的判定，不负责弹窗）。
  * 默认拒绝：任何异常输入一律拒绝。
  * 输出有大小上限与超时，避免把内存/界面撑爆。
"""

import os
import re
import shutil
import subprocess
import sys
import time

# 档位常量统一在 zx_tiers 里定义（这里再导出，老代码 from agent_tools import 照样能用）
from zx_tiers import FULL, TIER_DESC, TIER_NAMES, VIEW_ONLY, WORKSPACE, normalize_tier  # noqa: E402

_ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_WORKDIR = os.path.join(_ROOT_DIR, "workspace")

MAX_OUTPUT = 20000          # 输出字符上限
DEFAULT_TIMEOUT = 120       # 单条命令超时（秒）
MAX_TIMEOUT = 600

# ---- 任何权限下都不执行的命令 ----
BLOCKED_ALWAYS = [
    r"\bshutdown\b", r"\breboot\b", r"\brestart-computer\b", r"\bstop-computer\b",
    r"\bformat\b", r"\bdiskpart\b", r"\bchkdsk\b", r"\bbcdedit\b",
    r"\bnet\s+user\b", r"\bnet\s+localgroup\b", r"\brunas\b",
    r"\btaskkill\b", r"\bsc\s+delete\b", r"\bsc\s+stop\b",
    r"\breg\s+delete\b",
    r"\bschtasks\b",
]

# ---- 工作区模式额外禁止 ----
BLOCKED_WORKSPACE = [
    # 删除类
    r"\bdel\b", r"\berase\b", r"\brmdir\b", r"\brd\s+/", r"\brm\b",
    r"\bremove-item\b", r"\bri\b",
    # 联网下载
    r"\bcurl\b", r"\bwget\b", r"\binvoke-webrequest\b", r"\biwr\b",
    r"\bstart-bitstransfer\b", r"\bbitsadmin\b", r"\bftp\b", r"\bssh\b",
    r"\bscp\b", r"\btelnet\b",
    # 安装
    r"\bpip\s+install\b", r"\bpip3\s+install\b", r"\bconda\s+install\b",
    r"\bnpm\s+install\b", r"\bwinget\b", r"\bchoco\s+install\b",
    r"\bgit\s+clone\b", r"\bgit\s+push\b",
    # 改环境变量/注册表
    r"\bsetx\b", r"\breg\s+add\b",
    # 改权限/属性
    r"\btakeown\b", r"\bicacls\b", r"\bcacls\b", r"\battrib\s+-",
    r"\bchmod\b", r"\bchown\b",
    # 起浏览器/打开任意目标
    r"\bstart\b", r"\bexplorer\b",
    # 编码执行的 powershell
    r"-encodedcommand\b", r"\bpowershell\s+-e\b",
]

# ---- 解释器跳板：工作区档一律拒绝（它们能用一行内联脚本绕开一切词法黑名单）----
_INTERP_INLINE = [
    ("cmd", ("/c",)),
    ("powershell", ("-c", "-command", "-e", "-encodedcommand", "-f")),
    ("pwsh", ("-c", "-command", "-e", "-encodedcommand", "-f")),
    ("python", ("-c",)),
    ("python3", ("-c",)),
    ("py", ("-c",)),
    ("node", ("-e", "-p", "--eval")),
    ("perl", ("-e",)),
    ("ruby", ("-e",)),
]
_INTERP_ALWAYS = ("mshta", "wscript", "cscript", "rundll32", "regsvr32", "forfiles", "msiexec")

# 即使是完全权限，也拦住这些"把机器搞坏"的
BLOCKED_EVEN_FULL = [
    r"\bformat\s+[a-z]:", r"\bdiskpart\b", r"\bbcdedit\b",
]

# cmd 内建命令：没有独立 exe，只能借 cmd.exe 跑；走这条路前必须通过 _audit_for_cmd
CMD_BUILTINS = {
    "dir", "type", "echo", "cls", "ver", "vol", "cd", "chdir", "md", "mkdir",
    "rd", "rmdir", "copy", "move", "ren", "rename", "del", "erase", "set",
    "path", "prompt", "title", "color", "time", "date", "assoc", "ftype",
    "more", "tree", "where", "find", "findstr", "sort", "comp", "fc", "subst",
}
# cmd.exe 重新解析字符串时仍然有特殊含义的字符：一个都不放过
_CMD_METACHARS = set("&|<>^%!()" + chr(96) + "\n\r\t")


class Denied(Exception):
    """命令被权限策略拒绝。"""


def ensure_workdir(path):
    """确保工作区目录存在，返回绝对路径。"""
    path = os.path.abspath(path or DEFAULT_WORKDIR)
    os.makedirs(path, exist_ok=True)
    return path


def _lower(cmd):
    return (cmd or "").lower()


def _matches(cmd_lower, patterns):
    """返回第一个命中的模式（用于给出理由），没有则返回 None。"""
    for pat in patterns:
        if re.search(pat, cmd_lower, re.IGNORECASE):
            return pat
    return None


def parse_argv(cmd):
    """把命令行拆成 argv。采用 Windows 风格：引号内的空格不切分，反斜杠不当转义。

    解析失败（引号未闭合等）直接抛 ValueError，由调用方按"拒绝"处理。
    """
    args, buf, quote = [], [], None
    for ch in cmd:
        if quote:
            if ch == quote:
                quote = None
            else:
                buf.append(ch)
        elif ch in ("'", '"'):
            quote = ch
        elif ch.isspace():
            if buf:
                args.append("".join(buf))
                buf = []
        else:
            buf.append(ch)
    if quote:
        raise ValueError("引号未闭合")
    if buf:
        args.append("".join(buf))
    return args


def _abs_paths_in(text):
    """粗扫文本里出现的绝对路径（盘符 / UNC），用于工作区 containment 检查。"""
    found = []
    for m in re.finditer(r'[A-Za-z]:[\\/][^"\'\s|&<>,;)]*', text):
        found.append(m.group(0))
    for m in re.finditer(r'\\\\[^"\'\s|&<>,;)]+', text):
        found.append(m.group(0))
    return found


def _under(path, root):
    try:
        p = os.path.normcase(os.path.abspath(path))
        r = os.path.normcase(os.path.abspath(root))
    except Exception:
        return False
    return p == r or p.startswith(r + os.sep)


def _audit_for_cmd(cmd, workdir):
    """准备交给 cmd.exe 重新解析前的审计。返回 (ok, reason)。"""
    bad = sorted(set(ch for ch in cmd if ch in _CMD_METACHARS))
    if bad:
        return False, ("命令里含 shell 特殊字符（%s），工作区权限下不交给 cmd 解释。"
                       % " ".join(repr(c) for c in bad))
    if ".." in cmd:
        return False, "命令里包含 ..，可能跳出工作区目录，已拒绝。"
    for p in _abs_paths_in(cmd):
        if not _under(p, workdir):
            return False, "路径 %s 不在工作区 %s 内，已拒绝。" % (p, workdir)
    return True, "允许"


def _check_paths(cmd, workdir):
    """检查命令行里所有绝对路径都在工作区内。"""
    for p in _abs_paths_in(cmd):
        if not _under(p, workdir):
            return False, "路径 %s 不在工作区 %s 内，已拒绝。" % (p, workdir)
    return True, "允许"


def _is_interpreter_trampoline(argv):
    """判断 argv 是否是"解释器 + 内联脚本"的跳板。返回命中的名字或 None。"""
    if not argv:
        return None
    exe = os.path.basename(argv[0]).lower()
    if exe.endswith(".exe"):
        exe = exe[:-4]
    if exe in _INTERP_ALWAYS:
        return exe
    for name, flags in _INTERP_INLINE:
        if exe == name:
            for a in [x.lower() for x in argv[1:3]]:
                for fl in flags:
                    if a == fl or (a.startswith("-") and a.startswith(fl)):
                        return name + " " + fl
    return None


def check_command(cmd, tier, workdir):
    """判定一条命令在当前权限下是否允许执行。

    返回 (ok: bool, reason: str)
    """
    tier = normalize_tier(tier)
    if not isinstance(cmd, str) or not cmd.strip():
        return False, "命令为空"

    c = _lower(cmd)
    workdir = os.path.abspath(workdir or DEFAULT_WORKDIR)

    if tier == VIEW_ONLY:
        return False, ("当前是「仅可查看」权限，我不能执行任何命令。"
                       "如果你需要我动手，请在左下角把权限切换到「工作区内修改」。")

    for bad in BLOCKED_EVEN_FULL:
        if re.search(bad, c, re.IGNORECASE):
            return False, "命令包含被禁止的操作（%s），任何权限下都不执行。" % bad

    hit = _matches(c, BLOCKED_ALWAYS)
    if hit:
        return False, "命令包含被禁止的操作（%s），不会执行。" % hit

    if tier == WORKSPACE:
        hit = _matches(c, BLOCKED_WORKSPACE)
        if hit:
            return False, ("「工作区内修改」权限不允许该操作（命中规则 %s）："
                           "删除、下载、安装、改环境变量/权限都被拦截。"
                           "确实需要请切到「完全权限」。" % hit)
        try:
            argv = parse_argv(cmd)
        except ValueError as e:
            return False, "命令无法安全解析（%s），已拒绝。" % e
        if not argv:
            return False, "命令为空"
        tramp = _is_interpreter_trampoline(argv)
        if tramp:
            return False, ("「工作区内修改」权限不允许内联脚本跳板（%s）："
                           "它可以用一行脚本绕开所有检查。"
                           "请把脚本存成工作区里的文件再执行，例如 python tools/x.py；"
                           "或切到「完全权限」。" % tramp)
        if ".." in cmd:
            return False, "命令里包含 ..，可能跳出工作区目录，已拒绝。"
        ok, reason = _check_paths(cmd, workdir)
        if not ok:
            return False, reason
        head = argv[0].lower()
        if head.endswith(".exe"):
            head = head[:-4]
        # 只要目标是 cmd 内建，就必须过审计 —— 判据里不能再掺 shutil.which()。
        # 原来的写法是 `head in CMD_BUILTINS and not shutil.which(argv[0])`，
        # 而 PATH 里完全可能有一个同名 exe（本机装了 Git，echo/type 会命中
        # PortableGit 的 coreutils），于是审计被整段跳过：
        #   "echo hi > out.txt" 判为允许 → 实际以 shell=False 执行 echo.exe，
        #   ">" 被当成普通参数，文件根本没生成，模型却以为重定向成功了。
        # 内建命中就审计，行为与 PATH 无关，也和工具说明里"不支持管道/重定向"一致。
        if head in CMD_BUILTINS:
            return _audit_for_cmd(cmd, workdir)
        if not shutil.which(argv[0]) and not _under(argv[0], workdir):
            return False, ("找不到可执行文件 %s。工作区权限下只能运行 PATH 里的程序"
                           "或工作区内的文件（请写完整路径）。" % argv[0])

    return True, "允许"


def run_command(cmd, tier, workdir, timeout=DEFAULT_TIMEOUT, approved=False):
    """执行命令。必须 approved=True（表示用户在界面上确认过）。

    返回 dict: {ok, code, stdout, stderr, truncated, seconds, denied}
    """
    if not approved:
        return {"ok": False, "denied": True, "error": "未获用户确认，拒绝执行。"}

    tier = normalize_tier(tier)
    workdir = ensure_workdir(workdir)
    ok, reason = check_command(cmd, tier, workdir)
    if not ok:
        return {"ok": False, "denied": True, "error": reason}

    try:
        timeout = max(1, min(int(timeout), MAX_TIMEOUT))
    except Exception:
        timeout = DEFAULT_TIMEOUT

    kwargs = dict(cwd=workdir, capture_output=True, text=True, timeout=timeout,
                  encoding="utf-8", errors="replace")
    if sys.platform == "win32":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)

    # 决定执行形态：argv 直 exec（默认） / cmd.exe 跑内建 / 完全权限的 shell
    argv, via_shell, exe_args = None, False, None
    try:
        argv = parse_argv(cmd)
    except ValueError:
        argv = None

    if tier == FULL:
        via_shell = True
    elif argv:
        head = argv[0].lower()
        if head.endswith(".exe"):
            head = head[:-4]
        if head in CMD_BUILTINS and not shutil.which(argv[0]):
            exe_args = ["cmd.exe", "/d", "/s", "/c", cmd]
        else:
            exe_args = argv
    else:
        return {"ok": False, "denied": True, "error": "命令无法安全解析，已拒绝。"}

    t0 = time.time()
    try:
        if via_shell:
            proc = subprocess.run(cmd, shell=True, **kwargs)
        else:
            proc = subprocess.run(exe_args, shell=False, **kwargs)
        out, err = proc.stdout or "", proc.stderr or ""
        code = proc.returncode
    except subprocess.TimeoutExpired:
        return {"ok": False, "code": None, "error": "命令超过 %d 秒未结束，已终止。" % timeout,
                "seconds": round(time.time() - t0, 2)}
    except FileNotFoundError:
        return {"ok": False, "code": None, "error": "找不到可执行文件（工作区权限下不经过 shell 查找）。",
                "seconds": round(time.time() - t0, 2)}
    except Exception as e:
        return {"ok": False, "code": None, "error": "执行失败: %s" % e,
                "seconds": round(time.time() - t0, 2)}

    truncated = False
    if len(out) > MAX_OUTPUT:
        out = out[:MAX_OUTPUT] + "\n...(输出过长已截断)"
        truncated = True
    if len(err) > MAX_OUTPUT:
        err = err[:MAX_OUTPUT] + "\n...(错误输出过长已截断)"
        truncated = True

    return {"ok": code == 0, "code": code, "stdout": out, "stderr": err,
            "truncated": truncated, "seconds": round(time.time() - t0, 2),
            "workdir": workdir}


# ---------------- 给模型看的工具定义 ----------------
TOOL_RUN_COMMAND = {
    "type": "function",
    "function": {
        "name": "run_command",
        "description": (
            "在工作区目录中执行一条命令并返回输出。"
            "每条命令都会先弹窗给用户确认，用户拒绝就不会执行。"
            "工作区权限下不经过 shell：不支持管道/重定向/&&，也不能用 python -c 这类内联脚本，"
            "请把脚本写成工作区里的文件再运行。"
            "适合：查看文件、运行脚本、用 git 查看状态、跑 python 等。"
            "不要用它做删除、下载、安装软件或修改系统设置。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "command": {"type": "string", "description": "要执行的完整命令行，例如 dir 或 python main.py"},
                "purpose": {"type": "string", "description": "一句话说明这条命令要做什么，会显示给用户确认"},
            },
            "required": ["command"],
        },
    },
}


def build_tools(agent_on, tier):
    """按开关与权限决定要不要把工具暴露给模型。"""
    if not agent_on:
        return []
    if normalize_tier(tier) == VIEW_ONLY:
        # 仅可查看：不暴露工具，模型就会自然地"只说不做"
        return []
    return [TOOL_RUN_COMMAND]


def permission_prompt(agent_on, tier, workdir):
    """注入系统提示词，让模型清楚自己当前有什么权限。"""
    tier = normalize_tier(tier)
    name = TIER_NAMES[tier]
    if not agent_on:
        return ""
    if tier == VIEW_ONLY:
        return ("\n\n【当前权限：仅可查看】你现在不能执行任何命令、也不能读写文件。"
                "如果用户要求你动手操作，请直接说明当前是「仅可查看」权限，"
                "并告诉他在左下角切换到「工作区内修改」后才能执行。不要假装已经执行了。")
    if tier == WORKSPACE:
        return ("\n\n【当前权限：工作区内修改】你可以调用 run_command 工具，"
                "但它只允许在目录 %s 内执行命令，且删除、下载、安装、"
                "修改环境变量都会被拦截。命令不经过 shell，不能使用管道/重定向/&&，"
                "也不能用 python -c、powershell -c 这类内联脚本——请把脚本保存成工作区里的文件再执行。"
                "每条命令都需要用户确认后才会真正执行。"
                "不要声称命令已执行——必须等工具返回结果后再根据结果回答。" % workdir)
    return ("\n\n【当前权限：完全权限】你可以调用 run_command 工具执行任意命令"
            "（默认工作目录 %s）。每条命令都需要用户确认后才会执行。"
            "执行破坏性操作前应先说明后果。不要声称命令已执行——必须等工具返回结果。" % workdir)
