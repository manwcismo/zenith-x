"""ZENITH-X · 文件操作工具（读写改）

给模型提供真正的文件能力，而不是只能靠 run_command 拼命令行：
  read_file   读文件（带行号，支持分段）
  write_file  写文件（新建或整体覆盖）
  edit_file   精确替换（改文件里的一段）
  list_dir    列目录
  find_files  按名字/通配符找文件
  make_dir    建目录

安全边界（与 agent_tools 的权限档一致）：
  * 仅可查看(0)：一律拒绝，且不把工具暴露给模型
  * 工作区内修改(1)：所有路径必须落在 workspace 内
  * 完全权限(2)：允许工作区外，但仍拦系统关键位置
  * 所有写操作都要用户在界面上确认（本模块只判"能不能"，不负责弹窗）
"""

import fnmatch
import os
import re
import shutil
import sys
import time

# 档位常量统一在 zx_tiers 里定义
from zx_tiers import FULL, VIEW_ONLY, WORKSPACE  # noqa: E402

MAX_READ = 200_000        # 单次读取字符上限
MAX_WRITE = 2_000_000     # 单次写入字符上限
MAX_LIST = 500            # 列目录条数上限
MAX_FIND = 200

# 完全权限下也不许碰的位置（系统关键目录 / 用户配置）
# 注意：不要整目录封 AppData —— Temp 之类是正常工位，封了会把临时文件操作也一起弄坏。
# 这里只封真正敏感的子树。
FORBIDDEN_PREFIXES = [
    r"c:\windows", r"c:\program files", r"c:\program files (x86)",
    r"c:\programdata", r"c:\$recycle.bin", r"c:\recovery",
]
# 用户级敏感目录按「当前登录用户」拼，别写死某个用户名：换机器、换账号、多用户
# 登录时写死的那份会全部失效（该拦的没拦，或者把别人的正常目录拦掉）。
_HOME_LOW = os.path.abspath(
    os.environ.get("USERPROFILE") or os.path.expanduser("~")
).lower().rstrip("\\")
for _sub in (".ssh", ".dsh", ".aws", ".gnupg", ".config",
             r"appdata\roaming\microsoft", r"appdata\local\microsoft",
             r"appdata\local\programs"):
    FORBIDDEN_PREFIXES.append(os.path.join(_HOME_LOW, _sub))
FORBIDDEN_EXACT_NAMES = {
    "ntuser.dat", "boot.ini", "bcd", "system", "sam", "security", "software",
}
FORBIDDEN_EXT = {".sys", ".drv", ".efi", ".msi", ".exe", ".dll", ".scr", ".cpl"}


class Denied(Exception):
    """路径被权限策略拒绝。"""


def _norm(p):
    return os.path.abspath(os.path.expanduser(str(p or "").strip().strip('"')))


def _under(path, root):
    try:
        path = os.path.abspath(path).lower().rstrip("\\/")
        root = os.path.abspath(root).lower().rstrip("\\/")
        return path == root or path.startswith(root + os.sep)
    except Exception:
        return False


def check_path(path, tier, workdir, want_write=False):
    """判定一个路径在当前权限下能否访问。返回 (ok, reason, abspath)。

    相对路径一律先按工作区解析 —— 这样「工作区内修改」档下 fd.write("a.txt")
    会正确落到工作区，而不是进程当前目录。
    """
    try:
        tier = int(tier)
    except Exception:
        tier = VIEW_ONLY
    if tier not in (VIEW_ONLY, WORKSPACE, FULL):
        tier = VIEW_ONLY

    if not path or not str(path).strip():
        return False, "路径为空", ""
    if tier == VIEW_ONLY:
        return False, ("当前是「仅可查看」权限，我不能读写文件。"
                       "需要动手请在左下角切换到「工作区内修改」。"), ""
    try:
        p = _norm(resolve(path, workdir))
    except Exception as e:
        return False, f"路径不合法: {e}", ""

    low = p.lower()
    for pre in FORBIDDEN_PREFIXES:
        if low == pre or low.startswith(pre + os.sep):
            return False, f"系统关键位置不允许访问：{p}", p
    if os.path.basename(low) in FORBIDDEN_EXACT_NAMES:
        return False, f"系统关键文件不允许访问：{os.path.basename(p)}", p
    ext = os.path.splitext(low)[1]
    if want_write and ext in FORBIDDEN_EXT:
        return False, f"出于安全考虑不写入可执行文件类型（{ext}）：{p}", p

    if tier == WORKSPACE:
        if not _under(p, workdir):
            return False, (f"「工作区内修改」权限只能操作 {workdir} 内的文件，"
                           f"这个路径在外面：{p}"), p
    return True, "允许", p


def resolve(path, workdir):
    """把相对路径解析到工作区下（模型经常给相对路径）。

    注意：必须基于 workdir，而不是调用方传来的 cwd_hint。
    每一层（尤其是下层的解析）都必须用工作区做基准，
    否则相对路径会跑到进程当前目录去，变成越权访问工作区之外。
    """
    p = str(path or "").strip().strip('"')
    if not p:
        return ""
    if os.path.isabs(p):
        return p
    return os.path.join(workdir, p)


# ---------------- 具体操作 ----------------

def read_file(path, tier, workdir, start_line=1, max_lines=2000):
    ok, why, p = check_path(path, tier, workdir)
    if not ok:
        return {"ok": False, "denied": True, "error": why}
    if not os.path.exists(p):
        return {"ok": False, "error": f"文件不存在：{p}"}
    if os.path.isdir(p):
        return {"ok": False, "error": f"这是一个目录，不是文件：{p}（可以用 list_dir）"}
    try:
        size = os.path.getsize(p)
        if size > 20 * 1024 * 1024:
            return {"ok": False, "error": f"文件太大（{size/1e6:.1f} MB），拒绝读取"}
        with open(p, "r", encoding="utf-8", errors="replace") as f:
            lines = f.readlines()
    except Exception as e:
        return {"ok": False, "error": f"读取失败：{e}"}
    try:
        start = max(1, int(start_line or 1))
        want = max(1, min(int(max_lines or 2000), 5000))
    except Exception:
        start, want = 1, 2000
    chunk = lines[start - 1:start - 1 + want]
    numbered = []
    for i, ln in enumerate(chunk, start=start):
        numbered.append(f"{i:>6}\t{ln.rstrip(chr(10)).rstrip(chr(13))}")
    body = "\n".join(numbered)
    trunc = False
    if len(body) > MAX_READ:
        body = body[:MAX_READ] + "\n...(内容过长已截断)"
        trunc = True
    more = (start - 1 + want) < len(lines)
    return {"ok": True, "path": p, "total_lines": len(lines),
            "showing": f"{start}-{min(start+len(chunk)-1, len(lines))}",
            "has_more": more, "truncated": trunc, "content": body}


def write_file(path, content, tier, workdir, approved=False, append=False):
    if not approved:
        return {"ok": False, "denied": True, "error": "未获用户确认，拒绝写入。"}
    ok, why, p = check_path(path, tier, workdir, want_write=True)
    if not ok:
        return {"ok": False, "denied": True, "error": why}
    if not isinstance(content, str):
        return {"ok": False, "error": "content 必须是字符串"}
    if len(content) > MAX_WRITE:
        return {"ok": False, "error": f"内容过大（{len(content)} 字符），拒绝写入"}
    existed = os.path.exists(p)
    old_size = os.path.getsize(p) if existed else 0
    try:
        os.makedirs(os.path.dirname(p) or ".", exist_ok=True)
        mode = "a" if append else "w"
        with open(p, mode, encoding="utf-8", newline="") as f:
            f.write(content)
    except Exception as e:
        return {"ok": False, "error": f"写入失败：{e}"}
    return {"ok": True, "path": p, "action": ("追加" if append else ("覆盖" if existed else "新建")),
            "bytes": len(content.encode("utf-8")), "old_size": old_size,
            "new_size": os.path.getsize(p)}


def edit_file(path, old_text, new_text, tier, workdir, approved=False, replace_all=False):
    if not approved:
        return {"ok": False, "denied": True, "error": "未获用户确认，拒绝修改。"}
    ok, why, p = check_path(path, tier, workdir, want_write=True)
    if not ok:
        return {"ok": False, "denied": True, "error": why}
    if not os.path.exists(p):
        return {"ok": False, "error": f"文件不存在：{p}"}
    if not isinstance(old_text, str) or not old_text:
        return {"ok": False, "error": "old_text 不能为空"}
    try:
        with open(p, "r", encoding="utf-8", errors="replace") as f:
            src = f.read()
    except Exception as e:
        return {"ok": False, "error": f"读取失败：{e}"}
    n = src.count(old_text)
    if n == 0:
        return {"ok": False, "error": "文件里找不到要替换的内容（old_text 必须与原文完全一致，包括空格和缩进）"}
    if n > 1 and not replace_all:
        return {"ok": False, "replacements": n,
                "error": f"要替换的内容出现了 {n} 次，为避免误改请提供更长的上下文，或显式要求全部替换"}
    out = src.replace(old_text, new_text) if replace_all else src.replace(old_text, new_text, 1)
    try:
        # 改之前留一份备份，误改可回退
        bak = p + ".bak_qwen"
        shutil.copy2(p, bak)
        with open(p, "w", encoding="utf-8", newline="") as f:
            f.write(out)
    except Exception as e:
        return {"ok": False, "error": f"写入失败：{e}"}
    return {"ok": True, "path": p, "replaced": (n if replace_all else 1),
            "backup": bak, "old_size": len(src), "new_size": len(out)}


def list_dir(path, tier, workdir, pattern=None):
    ok, why, p = check_path(path or workdir, tier, workdir)
    if not ok:
        return {"ok": False, "denied": True, "error": why}
    if not os.path.isdir(p):
        return {"ok": False, "error": f"不是目录：{p}"}
    try:
        names = os.listdir(p)
    except Exception as e:
        return {"ok": False, "error": f"读取目录失败：{e}"}
    rows = []
    for n in sorted(names, key=lambda x: x.lower()):
        if pattern and not fnmatch.fnmatch(n.lower(), pattern.lower()):
            continue
        full = os.path.join(p, n)
        try:
            isdir = os.path.isdir(full)
            size = 0 if isdir else os.path.getsize(full)
            mt = time.strftime("%Y-%m-%d %H:%M", time.localtime(os.path.getmtime(full)))
        except Exception:
            isdir, size, mt = False, 0, "?"
        rows.append(f"{'[目录]' if isdir else '      '} {n}"
                    + ("" if isdir else f"   ({size} 字节)"))
        if len(rows) >= MAX_LIST:
            rows.append(f"...(还有更多，已截断)")
            break
    return {"ok": True, "path": p, "count": len(rows), "entries": "\n".join(rows) or "(空目录)"}


def find_files(path, tier, workdir, pattern="*", recursive=True, max_results=MAX_FIND):
    ok, why, p = check_path(path or workdir, tier, workdir)
    if not ok:
        return {"ok": False, "denied": True, "error": why}
    if not os.path.isdir(p):
        return {"ok": False, "error": f"不是目录：{p}"}
    pat = pattern or "*"
    hits = []
    try:
        if recursive:
            for root, dirs, files in os.walk(p):
                dirs[:] = [d for d in dirs if d not in (".git", "__pycache__", "node_modules", ".venv")]
                for n in files + dirs:
                    if fnmatch.fnmatch(n.lower(), pat.lower()):
                        hits.append(os.path.join(root, n))
                        if len(hits) >= max_results:
                            raise StopIteration
        else:
            for n in os.listdir(p):
                if fnmatch.fnmatch(n.lower(), pat.lower()):
                    hits.append(os.path.join(p, n))
    except StopIteration:
        pass
    except Exception as e:
        return {"ok": False, "error": f"查找失败：{e}"}
    return {"ok": True, "path": p, "pattern": pat, "count": len(hits),
            "matches": "\n".join(hits[:max_results]) or "(没有匹配)"}


def make_dir(path, tier, workdir, approved=False):
    if not approved:
        return {"ok": False, "denied": True, "error": "未获用户确认，拒绝创建目录。"}
    ok, why, p = check_path(path, tier, workdir, want_write=True)
    if not ok:
        return {"ok": False, "denied": True, "error": why}
    try:
        os.makedirs(p, exist_ok=True)
    except Exception as e:
        return {"ok": False, "error": f"创建失败：{e}"}
    return {"ok": True, "path": p}


# ---------------- 给模型看的工具定义 ----------------

def _safe(desc):
    # 参数说明里不再追加"相对路径会解析到工作区"这类客套话：
    # 工具定义是每轮请求都要发送的固定开销，实测 8 个工具的中文描述占了 1805 tokens，
    # 直接导致预填充要 12 秒（表现就是"等半天不出字"）。精简后降到约 600。
    return desc


_PURPOSE = {"type": "string", "description": "本次操作的目的"}


TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": _safe("读文本文件，返回带行号内容。大文件用 start_line/max_lines 分段。"),
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "文件路径"},
                    "start_line": {"type": "integer", "description": "从第几行开始（默认 1）"},
                    "max_lines": {"type": "integer", "description": "最多读多少行（默认 2000）"},
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "write_file",
            "description": _safe(
                "写文件（不存在则新建，存在则整体覆盖）。"
                "单次内容请少于 1500 字；更长的文件先用它写第一段，再用 append_file 续写。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "文件路径"},
                    "content": {"type": "string", "description": "要写入的内容（建议不超过 2000 字）"},
                    "purpose": _PURPOSE,
                },
                "required": ["path", "content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "append_file",
            "description": _safe(
                "把内容追加到文件末尾（不存在则新建）。用于分段写长文件，单次少于 1500 字。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "文件路径"},
                    "content": {"type": "string", "description": "要追加的内容（建议不超过 2000 字）"},
                    "purpose": _PURPOSE,
                },
                "required": ["path", "content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "edit_file",
            "description": _safe("修改已有文件：把 old_text 精确替换为 new_text。old_text 必须与原文逐字一致（含空格缩进），否则失败。只改一小段时用它，会自动备份。"),
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "文件路径"},
                    "old_text": {"type": "string", "description": "要被替换的原文（必须完全一致）"},
                    "new_text": {"type": "string", "description": "替换成的新内容"},
                    "replace_all": {"type": "boolean", "description": "是否替换全部匹配项（默认只替换第一处）"},
                    "purpose": _PURPOSE,
                },
                "required": ["path", "old_text", "new_text"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_dir",
            "description": _safe("列出目录内的文件和子目录。"),
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "目录路径，留空表示工作区"},
                    "pattern": {"type": "string", "description": "可选的通配符过滤，如 *.py"},
                },
            },
            "required": [],
        },
    },
    {
        "type": "function",
        "function": {
            "name": "find_files",
            "description": _safe("按文件名通配符递归查找，如 *.py 或 *config*。"),
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "在哪个目录下找，留空表示工作区"},
                    "pattern": {"type": "string", "description": "通配符，如 *.md"},
                    "recursive": {"type": "boolean", "description": "是否递归子目录（默认 true）"},
                },
                "required": ["pattern"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "make_dir",
            "description": _safe("新建目录（已存在则不报错）。"),
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "目录路径"},
                    "purpose": _PURPOSE,
                },
                "required": ["path"],
            },
        },
    },
]

WRITE_TOOLS = {"write_file", "append_file", "edit_file", "make_dir"}


def build_tools(agent_on, tier):
    """按开关与权限决定暴露哪些工具。"""
    if not agent_on:
        return []
    try:
        t = int(tier)
    except Exception:
        t = VIEW_ONLY
    if t == VIEW_ONLY:
        return []
    return list(TOOLS)
