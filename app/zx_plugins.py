# -*- coding: utf-8 -*-
"""ZENITH-X 插件系统（独立模块，不侵入主程序业务逻辑）。

设计原则
  1. 只做三件事：扫描插件清单 / 往首页注入 css+js / 服务插件静态文件与开关 API。
  2. 任何异常都不允许把主程序带崩——render_index() 出错就原样返回原 HTML。
  3. 插件目录可多个，按优先级扫描；路径穿越一律拒绝。

清单格式 plugins/<id>/plugin.json
  {
    "id": "claude-style",            # 必填，小写字母数字下划线连字符
    "name": "Claude Code Style",     # 必填，显示名
    "version": "0.16.2",
    "author": "...",
    "description": "...",
    "css": ["style.css"],            # 可选，字符串或数组，相对插件目录
    "js":  ["main.js"],              # 可选，字符串或数组，相对插件目录
    "enabledByDefault": true,        # 可选，首次发现时是否默认启用
    "tools": [ ... ]                 # 可选，声明给智能体调用的工具（见下）
  }

工具声明（v2，本模块负责执行，前端负责注册给模型）
  {
    "name": "sys_disk",              # 必填，全局唯一，小写字母数字下划线
    "description": "查看磁盘剩余空间",  # 必填，模型据此决定何时调用
    "parameters": {JSON Schema},      # 可选，缺省为无参对象
    "timeout": 60,                   # 可选，1~300 秒
    "exec": {
      "type": "stdio",               # stdio：跑子进程，stdin 收 JSON，stdout 出结果
      "command": ["python", "main.py"],   # 数组=不经 shell；字符串=经 shell
      "cwd": "."                     # 可选，必须落在插件目录内
    }
  }
  或
    "exec": {"type":"http", "url":"http://127.0.0.1:9000/tool", "method":"POST"}

  调用约定（stdio）：进程从 stdin 读入一个 JSON：
      {"tool":"名字","plugin":"插件id","arguments":{...}}
    stdout 原样作为工具结果回灌给模型；退出码非 0 时 stderr 作为错误信息。

DSH 插件接入
  纯 UI 插件（Cordis + React slot）无法在千问助手里运行，只读取元数据并标注不兼容。
  若某个 DSH 插件目录下带 zx.plugin.json 适配清单，则只注册它的 tools，
  绝不注入它的 client.js —— 那是 DSH 的运行时，加载会直接报错。

状态文件 plugins/plugins.state.json
  {"enabled": ["claude-style"], "disabled": []}
"""
import json
import os
import re
import subprocess
import mimetypes
import urllib.parse
import urllib.request

__all__ = [
    "PLUGIN_ROOTS", "DSH_ROOTS", "scan", "render_index", "handle",
    "set_enabled", "state_snapshot", "plugins_payload", "run_tool", "tool_index",
]

_HERE = os.path.dirname(os.path.abspath(__file__))
_DATA = os.path.join(_HERE, "zx_data")

# 优先级从高到低；同名 id 先命中者胜
PLUGIN_ROOTS = [
    os.path.join(_HERE, "plugins"),
    os.path.join(_DATA, "plugins"),
]

# DeepSeek Harness 的插件目录：只读扫描，不注入其前端资源
DSH_ROOTS = [
    os.path.join(os.path.expanduser("~"), ".dsh", "plugins"),
]
_ADAPTER_NAME = "zx.plugin.json"

_TOOL_NAME_RE = re.compile(r"^[a-z][a-z0-9_]{1,39}$")
_TOOL_OUT_MAX = 20000
_TOOL_TIMEOUT_MAX = 300

_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
_STATE_NAME = "plugins.state.json"
_ALLOWED_EXT = {
    ".css", ".js", ".mjs", ".json", ".svg", ".png", ".jpg", ".jpeg", ".webp",
    ".gif", ".ico", ".woff", ".woff2", ".ttf", ".otf", ".html", ".txt", ".md",
}
_MIME = {
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".mjs": "application/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".woff2": "font/woff2",
    ".woff": "font/woff",
    ".ttf": "font/ttf",
    ".otf": "font/otf",
    ".html": "text/html; charset=utf-8",
    ".txt": "text/plain; charset=utf-8",
    ".md": "text/plain; charset=utf-8",
}

_cache = {"stamp": None, "plugins": [], "state": {"enabled": [], "disabled": []}}


# ---------------------------------------------------------------- 状态

def _state_path():
    root = PLUGIN_ROOTS[0]
    try:
        os.makedirs(root, exist_ok=True)
    except Exception:
        pass
    return os.path.join(root, _STATE_NAME)


def _load_state():
    path = _state_path()
    data = {"enabled": [], "disabled": []}
    try:
        with open(path, "r", encoding="utf-8") as f:
            raw = json.load(f)
        if isinstance(raw, dict):
            for key in ("enabled", "disabled"):
                val = raw.get(key)
                if isinstance(val, list):
                    data[key] = [str(x) for x in val if isinstance(x, str)]
    except Exception:
        pass
    return data


def _save_state(state):
    path = _state_path()
    tmp = path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
        return True
    except Exception:
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except Exception:
            pass
        return False


# ---------------------------------------------------------------- 扫描

def _norm_list(value):
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        return [str(v) for v in value if isinstance(v, str) and v.strip()]
    return []


def _safe_rel(rel):
    """把清单里的相对路径规整成安全的相对路径；非法返回 None。"""
    rel = (rel or "").replace("\\", "/").strip()
    if not rel or rel.startswith("/") or ":" in rel:
        return None
    parts = [p for p in rel.split("/") if p not in ("", ".")]
    if not parts or any(p == ".." for p in parts):
        return None
    return "/".join(parts)


def _stamp():
    """目录 mtime 摘要，用于缓存失效。"""
    bits = []
    for root in list(PLUGIN_ROOTS) + list(DSH_ROOTS):
        try:
            bits.append("%s:%d" % (root, int(os.path.getmtime(root))))
        except Exception:
            bits.append("%s:-" % root)
    try:
        bits.append(str(int(os.path.getmtime(_state_path()))))
    except Exception:
        bits.append("-")
    return "|".join(bits)


def _clamp_timeout(value, default=60):
    try:
        n = int(value)
    except Exception:
        n = default
    return max(1, min(_TOOL_TIMEOUT_MAX, n))


def _tool_cwd(pdir, rel):
    """把 tools[].exec.cwd 限制在插件目录内，越界返回 None。"""
    if not rel or rel in (".", "./"):
        return pdir
    safe = _safe_rel(rel)
    if safe is None:
        return None
    full = os.path.normpath(os.path.join(pdir, *safe.split("/")))
    root = os.path.normpath(pdir) + os.sep
    return full if (full + os.sep).startswith(root) else None


def _parse_tools(meta, pdir, pid):
    """解析 tools 声明。任何一条不合法就丢弃该条，并在 errors 里留痕。"""
    raw = meta.get("tools")
    out, errors = [], []
    if not isinstance(raw, list):
        return out, errors
    for i, t in enumerate(raw):
        if not isinstance(t, dict):
            errors.append("tools[%d] 不是对象" % i)
            continue
        name = str(t.get("name") or "").strip().lower()
        if not _TOOL_NAME_RE.match(name):
            errors.append("tools[%d].name 不合法：%r" % (i, t.get("name")))
            continue
        desc = str(t.get("description") or "").strip()
        if not desc:
            errors.append("tools[%d] 缺少 description" % i)
            continue
        params = t.get("parameters")
        if not isinstance(params, dict) or not params:
            params = {"type": "object", "properties": {}}
        if str(params.get("type") or "") != "object":
            params = {"type": "object", "properties": {}}
        params.setdefault("properties", {})
        exec_spec = t.get("exec")
        if not isinstance(exec_spec, dict):
            errors.append("%s 缺少 exec" % name)
            continue
        etype = str(exec_spec.get("type") or "").strip().lower()
        spec = {"timeout": _clamp_timeout(t.get("timeout") or exec_spec.get("timeout"))}
        if etype == "stdio":
            cmd = exec_spec.get("command")
            if isinstance(cmd, str):
                cmd = cmd.strip()
                if not cmd:
                    errors.append("%s.command 为空" % name)
                    continue
            elif isinstance(cmd, list) and cmd and all(isinstance(x, str) for x in cmd):
                cmd = list(cmd)
            else:
                errors.append("%s.command 必须是字符串或字符串数组" % name)
                continue
            cwd = _tool_cwd(pdir, exec_spec.get("cwd"))
            if cwd is None:
                errors.append("%s.cwd 越出插件目录" % name)
                continue
            spec.update(type="stdio", command=cmd, cwd=cwd)
        elif etype == "http":
            url = str(exec_spec.get("url") or "").strip()
            if not (url.startswith("http://") or url.startswith("https://")):
                errors.append("%s.url 必须是 http(s) 地址" % name)
                continue
            spec.update(type="http", url=url,
                        method=str(exec_spec.get("method") or "POST").upper())
        else:
            errors.append("%s.exec.type 只支持 stdio / http" % name)
            continue
        out.append({
            "name": name,
            "description": desc,
            "parameters": params,
            "exec": spec,
            "plugin": pid,
        })
    return out, errors


def _dsh_meta(path):
    """读取 DSH 插件的 package.json 元数据；失败返回 None。"""
    pkg = os.path.join(path, "package.json")
    try:
        with open(pkg, "r", encoding="utf-8") as f:
            raw = json.load(f)
    except Exception:
        return None
    if not isinstance(raw, dict):
        return None
    dsh = raw.get("dsh") if isinstance(raw.get("dsh"), dict) else {}
    client = dsh.get("client") if isinstance(dsh.get("client"), dict) else {}
    inject = client.get("inject") if isinstance(client.get("inject"), list) else []
    # 判定依据：有 client（哪怕 inject 为空）就是带前端半身的插件；
    # 只有 bundle 的是 Cordis 补丁包；两者都没有但有 main 的才是纯主进程插件。
    if "client" in dsh:
        kind = "client"
    elif "bundle" in dsh:
        kind = "bundle"
    elif raw.get("main"):
        kind = "host"
    else:
        kind = "unknown"
    return {
        "package": str(raw.get("name") or os.path.basename(path)),
        "name": str(raw.get("name") or os.path.basename(path)),
        "version": str(raw.get("version") or ""),
        "description": str(raw.get("description") or ""),
        "author": str((raw.get("author") or "") if isinstance(raw.get("author"), str) else ""),
        "kind": kind,
        "inject": [str(x) for x in inject],
    }


def scan():
    """返回 (plugins, state)。plugins 为按 id 去重后的清单列表。"""
    try:
        stamp = _stamp()
        if _cache["stamp"] == stamp and _cache["plugins"]:
            return _cache["plugins"], _cache["state"]

        state = _load_state()
        found = {}
        order = []
        for root in PLUGIN_ROOTS:
            try:
                entries = sorted(os.listdir(root))
            except Exception:
                continue
            for entry in entries:
                pdir = os.path.join(root, entry)
                man = os.path.join(pdir, "plugin.json")
                if not os.path.isfile(man):
                    continue
                try:
                    with open(man, "r", encoding="utf-8") as f:
                        meta = json.load(f)
                    if not isinstance(meta, dict):
                        continue
                except Exception:
                    continue
                pid = str(meta.get("id") or entry).strip().lower()
                if not _ID_RE.match(pid) or pid in found:
                    continue
                css = [p for p in (_safe_rel(x) for x in _norm_list(meta.get("css"))) if p]
                js = [p for p in (_safe_rel(x) for x in _norm_list(meta.get("js"))) if p]
                tools, terr = _parse_tools(meta, pdir, pid)
                found[pid] = {
                    "id": pid,
                    "name": str(meta.get("name") or pid),
                    "version": str(meta.get("version") or ""),
                    "author": str(meta.get("author") or ""),
                    "description": str(meta.get("description") or ""),
                    "dir": pdir,
                    "root": root,
                    "origin": "local",
                    "css": [p for p in css if os.path.isfile(os.path.join(pdir, p))],
                    "js": [p for p in js if os.path.isfile(os.path.join(pdir, p))],
                    "tools": tools,
                    "toolErrors": terr,
                    "enabledByDefault": bool(meta.get("enabledByDefault", True)),
                }
                order.append(pid)

        # ---- DSH 插件目录：只接"带适配清单"的，纯 UI 插件不注入 ----
        for root in DSH_ROOTS:
            try:
                entries = sorted(os.listdir(root))
            except Exception:
                continue
            for entry in entries:
                pdir = os.path.join(root, entry)
                adapter = os.path.join(pdir, _ADAPTER_NAME)
                if not os.path.isfile(adapter):
                    continue
                try:
                    with open(adapter, "r", encoding="utf-8") as f:
                        ameta = json.load(f)
                    if not isinstance(ameta, dict):
                        continue
                except Exception:
                    continue
                dsh = _dsh_meta(pdir) or {}
                pid = str(ameta.get("id") or entry).strip().lower()
                if not _ID_RE.match(pid) or pid in found:
                    continue
                tools, terr = _parse_tools(ameta, pdir, pid)
                if not tools:
                    continue
                found[pid] = {
                    "id": pid,
                    "name": str(ameta.get("name") or dsh.get("name") or pid),
                    "version": str(ameta.get("version") or dsh.get("version") or ""),
                    "author": str(ameta.get("author") or dsh.get("author") or "DSH 插件"),
                    "description": str(ameta.get("description") or dsh.get("description") or ""),
                    "dir": pdir,
                    "root": root,
                    "origin": "dsh",
                    "dshPackage": str(dsh.get("package") or entry),
                    # 关键：DSH 的 client.js 依赖 Cordis + React slot，绝不注入
                    "css": [],
                    "js": [],
                    "tools": tools,
                    "toolErrors": terr,
                    "enabledByDefault": bool(ameta.get("enabledByDefault", False)),
                }
                order.append(pid)

        # 新发现的插件：默认启用并落盘，做到"拖进去即生效"
        dirty = False
        for pid in order:
            if pid in state["enabled"] or pid in state["disabled"]:
                continue
            if found[pid]["enabledByDefault"]:
                state["enabled"].append(pid)
            else:
                state["disabled"].append(pid)
            dirty = True
        if dirty:
            _save_state(state)

        plugins = [found[pid] for pid in order]
        _cache.update(stamp=stamp, plugins=plugins, state=state)
        return plugins, state
    except Exception:
        return [], {"enabled": [], "disabled": []}


def _is_on(pid, state):
    if pid in state.get("disabled", []):
        return False
    return pid in state.get("enabled", [])


def state_snapshot():
    plugins, state = scan()
    items = []
    for p in plugins:
        items.append({
            "id": p["id"], "name": p["name"], "version": p["version"],
            "author": p["author"], "description": p["description"],
            "enabled": _is_on(p["id"], state),
            "origin": p.get("origin") or "local",
            "dshPackage": p.get("dshPackage") or "",
            "css": len(p["css"]), "js": len(p["js"]),
            "tools": [{"name": t["name"], "description": t["description"]}
                      for t in (p.get("tools") or [])],
            "toolErrors": list(p.get("toolErrors") or []),
        })
    return {"ok": True, "roots": list(PLUGIN_ROOTS), "plugins": items}


def plugins_payload():
    """设置面板用的完整快照：插件 + 工具 + DSH 目录 + 重名告警。"""
    snap = state_snapshot()
    _tools, dups = tool_index()
    snap["dshRoots"] = list(DSH_ROOTS)
    snap["dsh"] = dsh_catalog()
    snap["dups"] = dups
    snap["toolCount"] = len(_tools)
    return snap


def set_enabled(pid, enabled):
    pid = str(pid or "").strip().lower()
    if not _ID_RE.match(pid):
        return False
    state = _load_state()
    for key in ("enabled", "disabled"):
        if pid in state[key]:
            state[key].remove(pid)
    state["enabled" if enabled else "disabled"].append(pid)
    ok = _save_state(state)
    _cache["stamp"] = None
    return ok


# ---------------------------------------------------------------- 工具注册表

def tool_index():
    """返回 (tools, dups)。tools 形如 {name: {"plugin","pluginName","tool"}}。

    同名工具只保留第一个（按 PLUGIN_ROOTS 优先级），其余记入 dups，
    由面板明确提示"重名未生效"，避免模型调用到非预期的实现。
    """
    plugins, state = scan()
    tools, dups = {}, []
    for p in plugins:
        if not _is_on(p["id"], state):
            continue
        for t in p.get("tools") or []:
            name = t["name"]
            if name in tools:
                dups.append({"name": name, "plugin": p["id"],
                             "keptBy": tools[name]["plugin"]})
                continue
            tools[name] = {"plugin": p["id"], "pluginName": p["name"], "tool": t}
    return tools, dups


def tool_defs():
    """OpenAI function schema 列表，注入前端后由 toolDefs() 直接合并。"""
    tools, _ = tool_index()
    out = []
    for name in sorted(tools):
        t = tools[name]["tool"]
        out.append({
            "type": "function",
            "function": {
                "name": name,
                "description": t["description"],
                "parameters": t["parameters"],
            },
        })
    return out


def _clip(text, limit=_TOOL_OUT_MAX):
    text = text if isinstance(text, str) else str(text or "")
    if len(text) <= limit:
        return text
    return text[:limit] + "\n…（输出过长已截断，共 %d 字符）" % len(text)


def _tool_env(pid, name):
    env = dict(os.environ)
    env["QWEN_PLUGIN_ID"] = pid
    env["QWEN_TOOL_NAME"] = name
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def run_tool(pid, name, arguments):
    """执行插件工具。返回 {ok, output, error, seconds, plugin, tool}。"""
    import time
    pid = str(pid or "").strip().lower()
    plugins, state = scan()
    p = next((x for x in plugins if x["id"] == pid), None)
    if not p:
        return {"ok": False, "error": "插件不存在：%s" % pid}
    if not _is_on(pid, state):
        return {"ok": False, "error": "插件「%s」已禁用" % p["name"]}
    tool = next((t for t in p.get("tools") or [] if t["name"] == name), None)
    if not tool:
        return {"ok": False, "error": "插件「%s」未声明工具 %s" % (p["name"], name)}
    if not isinstance(arguments, dict):
        arguments = {}
    spec = tool["exec"]
    timeout = spec.get("timeout") or 60
    payload = json.dumps({"tool": name, "plugin": pid, "arguments": arguments},
                         ensure_ascii=False).encode("utf-8")
    t0 = time.time()
    base = {"plugin": pid, "pluginName": p["name"], "tool": name}

    if spec["type"] == "http":
        try:
            req = urllib.request.Request(
                spec["url"], data=payload,
                headers={"Content-Type": "application/json; charset=utf-8"},
                method=spec.get("method") or "POST")
            with urllib.request.urlopen(req, timeout=timeout) as r:
                raw = r.read(_TOOL_OUT_MAX * 4)
                status = getattr(r, "status", 200)
            text = raw.decode("utf-8", "replace")
            ok = 200 <= int(status) < 300
            res = dict(base, ok=ok, output=_clip(text),
                       seconds=round(time.time() - t0, 2))
            if not ok:
                res["error"] = "HTTP %s" % status
            return res
        except Exception as e:
            return dict(base, ok=False, error="调用插件接口失败：%s" % e,
                        output="", seconds=round(time.time() - t0, 2))

    cmd = spec["command"]
    shell = isinstance(cmd, str)
    argv = cmd if shell else list(cmd)
    kwargs = {}
    if os.name == "nt":
        # 不弹黑框；被 timeout 杀掉时连同子进程一起结束
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        proc = subprocess.run(argv, input=payload, cwd=spec["cwd"],
                              env=_tool_env(pid, name),
                              capture_output=True, timeout=timeout,
                              shell=shell, **kwargs)
    except subprocess.TimeoutExpired:
        return dict(base, ok=False, error="插件执行超时（%d 秒）" % timeout,
                    output="", seconds=round(time.time() - t0, 2))
    except FileNotFoundError:
        return dict(base, ok=False, error="找不到命令：%r" % (cmd,),
                    output="", seconds=round(time.time() - t0, 2))
    except Exception as e:
        return dict(base, ok=False, error="启动插件失败：%s" % e,
                    output="", seconds=round(time.time() - t0, 2))

    out = proc.stdout.decode("utf-8", "replace").replace("\r\n", "\n")
    err = proc.stderr.decode("utf-8", "replace").replace("\r\n", "\n")
    ok = proc.returncode == 0
    res = dict(base, ok=ok, output=_clip(out), seconds=round(time.time() - t0, 2))
    if not ok:
        res["error"] = _clip(err.strip() or ("退出码 %d" % proc.returncode), 4000)
        if err.strip():
            res["stderr"] = _clip(err, 4000)
    elif err.strip():
        res["stderr"] = _clip(err, 2000)
    return res


# ---------------------------------------------------------------- DSH 目录

def dsh_catalog():
    """列出 DSH 插件：能接的（带适配清单）与不能接的（纯 UI）分开标注。"""
    items = []
    seen = set()
    for root in DSH_ROOTS:
        try:
            entries = sorted(os.listdir(root))
        except Exception:
            continue
        for entry in entries:
            pdir = os.path.join(root, entry)
            if not os.path.isdir(pdir) or entry in seen:
                continue
            meta = _dsh_meta(pdir)
            if not meta:
                continue
            seen.add(entry)
            adapter = os.path.isfile(os.path.join(pdir, _ADAPTER_NAME))
            if adapter:
                compat, reason = "tools", "已通过 %s 适配，工具可直接调用" % _ADAPTER_NAME
            elif meta["kind"] == "client":
                compat, reason = "ui-only", (
                    "Cordis + React slot 客户端插件（注入 %s），"
                    "需要 DSH 渲染器才能运行，千问助手无法加载"
                    % ("、".join(meta["inject"]) or "dsh-client-ui-slots"))
            elif meta["kind"] == "bundle":
                compat, reason = "ui-only", (
                    "Cordis 补丁包（cordis.patch.yml），必须由 DSH 运行时挂载，无法独立运行")
            else:
                compat, reason = "host-only", (
                    "DSH 主进程插件，依赖 DSH 的 Cordis 服务容器，无法独立运行")
            items.append({
                "id": os.path.splitext(entry)[0],
                "dir": pdir,
                "package": meta["package"],
                "name": meta["name"],
                "version": meta["version"],
                "description": meta["description"],
                "kind": meta["kind"],
                "compat": compat,
                "reason": reason,
                "adapter": adapter,
            })
    return items


# ---------------------------------------------------------------- 注入

# 设置面板里的「插件」区块（挂到 #tab-plugins 的 #qp-section 里）。
# 数据来自 /api/plugins/list，不用首屏内联，避免插件多时把首页撑大。
_PANEL_CSS = r"""
<style id="qp-style">
#qp-section{display:flex;flex-direction:column;gap:10px}
.qp-loading{font-size:12.5px;color:var(--text-faint);padding:14px 2px}
.qp-toolbar{display:flex;align-items:center;gap:10px;font-size:12px;color:var(--text-secondary)}
.qp-toolbar .qp-count{flex:1}
.qp-mini{padding:5px 10px;border-radius:7px;border:1px solid var(--border-color);
  background:var(--glass);color:var(--text-secondary);font-size:12px;transition:all .16s var(--fx-ease)}
.qp-mini:hover{color:var(--text-primary);border-color:var(--accent);transform:translateY(-1px)}
.qp-card{border:1px solid var(--border-color);border-radius:12px;padding:11px 13px;
  background:var(--glass);transition:border-color .18s var(--fx-ease),transform .18s var(--fx-ease)}
.qp-card:hover{border-color:var(--accent)}
.qp-card.off{opacity:.62}
.qp-top{display:flex;align-items:center;gap:8px}
.qp-name{font-size:13.5px;font-weight:600;color:var(--text-primary)}
.qp-ver{font-size:11px;color:var(--text-faint);font-family:var(--mono-font)}
.qp-src{font-size:10.5px;line-height:1;padding:3px 7px;border-radius:20px;letter-spacing:.3px}
.qp-src.local{background:var(--accent-soft);color:var(--accent)}
.qp-src.dsh{background:rgba(120,170,255,.14);color:#7fb0ff}
.qp-src.bad{background:rgba(224,122,106,.14);color:#e07a6a}
.qp-top .toggle{margin-left:auto;flex-shrink:0}
.qp-desc{font-size:12px;color:var(--text-secondary);margin-top:6px;line-height:1.55}
.qp-tools{display:flex;flex-wrap:wrap;gap:6px;margin-top:8px}
.qp-tool{font-family:var(--mono-font);font-size:11px;padding:3px 8px 3px 7px;border-radius:6px;
  background:var(--hover-bg);color:var(--text-primary);border:1px solid transparent;
  border-left:2px solid var(--accent);cursor:help;
  transition:border-color .16s var(--fx-ease)}
.qp-tool:hover{border-color:var(--accent)}
.qp-err{margin-top:8px;font-size:11.5px;color:#e07a6a;line-height:1.5}
.qp-sec{font-size:12px;color:var(--text-secondary);margin:16px 0 2px;
  padding-top:12px;border-top:1px solid var(--border-color)}
.qp-sec small{color:var(--text-faint);font-weight:400}
.qp-dsh-row{display:flex;align-items:baseline;gap:8px;padding:7px 0;font-size:12px;
  border-bottom:1px dashed var(--border-color)}
.qp-dsh-row:last-child{border-bottom:none}
.qp-dsh-name{color:var(--text-primary);font-family:var(--mono-font);font-size:11.5px;flex-shrink:0}
.qp-reason{color:var(--text-faint);font-size:11px;flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.qp-foot{font-size:11px;color:var(--text-faint);line-height:1.6;margin-top:10px;word-break:break-all}
.qp-empty{font-size:12.5px;color:var(--text-faint);line-height:1.7;padding:8px 2px}
.qp-warn{display:flex;align-items:center;gap:10px;padding:9px 11px;border-radius:10px;
  background:rgba(226,164,95,.12);border:1px solid rgba(226,164,95,.3);
  font-size:12px;color:#e2a45f;line-height:1.5}
.qp-warn button{margin-left:auto;flex-shrink:0}
.qp-run{display:none;flex-direction:column;gap:7px;margin-top:9px;padding-top:9px;
  border-top:1px dashed var(--border-color)}
.qp-run-head{display:flex;align-items:center;gap:8px;font-size:11.5px;color:var(--text-secondary)}
.qp-run-head .qp-run-title{flex:1;font-family:var(--mono-font)}
.qp-args{width:100%;box-sizing:border-box;background:var(--glass);border:1px solid var(--border-color);
  border-radius:8px;padding:8px 9px;font-family:var(--mono-font);font-size:11.5px;line-height:1.55;
  color:var(--text-primary);resize:vertical;outline:none;transition:border-color .16s var(--fx-ease)}
.qp-args:focus{border-color:var(--accent)}
.qp-run-bar{display:flex;gap:8px}
.qp-out{display:none;margin:0;padding:8px 10px;border-radius:8px;background:var(--hover-bg);
  border-left:2px solid transparent;font-family:var(--mono-font);font-size:11.5px;line-height:1.6;
  color:var(--text-secondary);white-space:pre-wrap;max-height:220px;overflow:auto}
.qp-out.ok{display:block;border-left-color:#7ee787}
.qp-out.err{display:block;border-left-color:#e07a6a}
</style>
"""

_PANEL_JS = r"""(function(){
  var host = null;
  function esc(s){
    return String(s==null?'':s).replace(/[&<>"']/g,function(c){
      return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c];
    });
  }
  function el(tag, cls, text){
    var n=document.createElement(tag);
    if(cls)n.className=cls;
    if(text!=null)n.textContent=text;
    return n;
  }
  function empty(msg){
    host.innerHTML='';
    host.appendChild(el('div','qp-empty',msg));
  }
  // 单个工具的试运行面板：给一段 JSON 参数，直接打 /api/plugins/run。
  // 这样不依赖模型、不依赖智能体模式，就能当场验证"这个工具到底能不能跑"。
  function buildRunner(p,getTool){
    var box=el('div','qp-run');
    var head=el('div','qp-run-head');
    head.appendChild(el('span','qp-run-title','试运行'));
    var close=el('button','qp-mini qp-run-close','收起');
    close.onclick=function(){ box.style.display='none'; };
    head.appendChild(close);
    box.appendChild(head);
    var ta=document.createElement('textarea');
    ta.className='qp-args'; ta.rows=3; ta.value='{}'; ta.spellcheck=false;
    box.appendChild(ta);
    var bar=el('div','qp-run-bar');
    var go=el('button','qp-mini qp-run-go','运行');
    bar.appendChild(go);
    box.appendChild(bar);
    var out=el('pre','qp-out','');
    box.appendChild(out);
    go.onclick=function(){
      var t=getTool(); if(!t)return;
      var args;
      try{ args=JSON.parse(ta.value||'{}'); }
      catch(e){ out.className='qp-out err'; out.textContent='参数不是合法 JSON：'+e.message; return; }
      go.disabled=true; go.textContent='运行中…';
      out.className='qp-out'; out.textContent='';
      fetch('/api/plugins/run',{method:'POST',headers:{'Content-Type':'application/json'},
        body:JSON.stringify({plugin:p.id,tool:t.name,arguments:args})})
        .then(function(r){ return r.json(); })
        .then(function(res){
          go.disabled=false; go.textContent='运行';
          out.className='qp-out '+(res.ok?'ok':'err');
          var h=(res.ok?'✓ ':'✗ ')+(res.seconds!=null?res.seconds+'s  ':'');
          out.textContent=h+(res.ok?(res.output||'(无输出)')
            :((res.error||'执行失败')+(res.output?('\n\n'+res.output):'')));
        })
        .catch(function(e){
          go.disabled=false; go.textContent='运行';
          out.className='qp-out err'; out.textContent='请求失败：'+e;
        });
    };
    return box;
  }
  function card(p){
    var c=el('div','qp-card'+(p.enabled?'':' off'));
    var top=el('div','qp-top');
    top.appendChild(el('span','qp-name',p.name||p.id));
    if(p.version)top.appendChild(el('span','qp-ver','v'+p.version));
    top.appendChild(el('span','qp-src '+(p.origin==='dsh'?'dsh':'local'),
      p.origin==='dsh'?'DSH':'本地'));
    var tg=el('div','toggle'+(p.enabled?' on':''));
    tg.title=p.enabled?'点击停用':'点击启用';
    tg.onclick=function(){
      tg.style.pointerEvents='none';
      var on=p.enabled?'0':'1';
      fetch('/api/plugins/toggle?id='+encodeURIComponent(p.id)+'&enabled='+on)
        .then(function(){ location.reload(); })
        .catch(function(){ location.reload(); });
    };
    top.appendChild(tg);
    c.appendChild(top);
    if(p.description)c.appendChild(el('div','qp-desc',p.description));
    var tools=p.tools||[];
    var runner=null, cur=null;
    if(tools.length){
      var box=el('div','qp-tools');
      tools.forEach(function(t){
        var chip=el('code','qp-tool plug',t.name);
        chip.title=(t.description||'')+'\n（点击可单独试运行）';
        chip.onclick=function(){
          cur=t;
          if(!runner){ runner=buildRunner(p,function(){ return cur; }); c.appendChild(runner); }
          runner.style.display='flex';
          runner.querySelector('.qp-run-title').textContent='试运行 · '+t.name;
          runner.querySelector('.qp-args').focus();
        };
        box.appendChild(chip);
      });
      c.appendChild(box);
    }
    var errs=p.toolErrors||[];
    if(errs.length){
      c.appendChild(el('div','qp-err','有 '+errs.length+' 条工具声明被忽略：'+errs.join('；')));
    }
    return c;
  }
  function dshRow(d){
    var r=el('div','qp-dsh-row');
    r.appendChild(el('span','qp-dsh-name',d.package));
    if(d.version)r.appendChild(el('span','qp-ver',d.version));
    r.appendChild(el('span','qp-src '+(d.compat==='tools'?'local':'bad'),
      d.compat==='tools'?'已适配':'不兼容'));
    var why=el('div','qp-reason',d.reason||'');
    why.title=d.reason||'';
    r.appendChild(why);
    return r;
  }
  function render(data){
    host.innerHTML='';
    var bar=el('div','qp-toolbar');
    var n=(data.plugins||[]).length, tc=data.toolCount||0;
    bar.appendChild(el('span','qp-count',n+' 个插件 · '+tc+' 个工具可用'));
    var btn=el('button','qp-mini','重新扫描');
    btn.onclick=function(){ btn.disabled=true; btn.textContent='扫描中…'; load(); };
    bar.appendChild(btn);
    host.appendChild(bar);

    // 最容易被忽略的前提：智能体模式没开时，工具列表根本不会发给模型，
    // 用户会以为"插件装了但没用"。这里直接给结论 + 一键开启。
    var anyTools=(data.plugins||[]).some(function(p){ return (p.tools||[]).length>0; });
    var on=(typeof window.__qwenAgentToolsOn==='function')?window.__qwenAgentToolsOn():true;
    if(anyTools&&!on){
      var warn=el('div','qp-warn');
      warn.appendChild(el('span',null,'智能体模式未开启：工具已经就绪，但模型现在还看不到它们。'));
      var wb=el('button','qp-mini','开启并刷新');
      wb.onclick=function(){
        wb.disabled=true; wb.textContent='设置中…';
        var ok=false;
        try{ ok=window.__qwenEnableAgentTools&&window.__qwenEnableAgentTools(); }catch(e){ ok=false; }
        if(ok)location.reload();
        else { wb.disabled=false; wb.textContent='开启失败，请手动设置'; }
      };
      warn.appendChild(wb);
      host.appendChild(warn);
    }

    (data.plugins||[]).forEach(function(p){ host.appendChild(card(p)); });
    if(!n){
      host.appendChild(el('div','qp-empty',
        '还没有插件。在下面任一目录里建一个子目录，放 plugin.json 即会被识别：\n'
        +(data.roots||[]).join('\n')));
    }
    var dsh=data.dsh||[];
    if(dsh.length){
      var sec=el('div','qp-sec');
      sec.appendChild(document.createTextNode('DSH 插件目录（只读） '));
      sec.appendChild(el('small',null,'— 纯 UI 插件需要 DSH 运行时，无法加载'));
      host.appendChild(sec);
      dsh.forEach(function(d){ host.appendChild(dshRow(d)); });
    }
    var foot=el('div','qp-foot','插件目录：'+(data.roots||[]).join('   |   ')
      +(data.dshRoots&&data.dshRoots.length?('\nDSH 目录：'+data.dshRoots.join('   |   ')):''));
    foot.style.whiteSpace='pre-wrap';
    host.appendChild(foot);
  }
  function load(){
    fetch('/api/plugins/list',{cache:'no-store'})
      .then(function(r){ return r.json(); })
      .then(render)
      .catch(function(){ empty('读取插件列表失败（后端未响应）'); });
  }
  function mount(){
    host=document.getElementById('qp-section');
    if(!host||host.getAttribute('data-ready')==='1')return;
    host.setAttribute('data-ready','1');
    load();
    // 打开设置时如果已经渲染过，顺手刷新一次，装完插件不用重启
    document.addEventListener('click',function(e){
      var b=e.target&&e.target.closest?e.target.closest('.settings-tabs button[data-tab="plugins"]'):null;
      if(b)setTimeout(load,30);
    },true);
  }
  if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',mount);
  else mount();
})();"""

# 注入的引导脚本：只负责把插件列表交给前端、并触发 qwen:plugins-ready 事件。
_BOOTSTRAP = """(function(){
  if (window.__QwenPlugins) return;
  var api = {version:'0.1.0', plugins:window.__QWEN_PLUGINS__||[]};
  window.__QwenPlugins = api;
  function fire(){ try{ document.dispatchEvent(new CustomEvent('qwen:plugins-ready',{detail:api})); }catch(e){} }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', fire);
  else fire();
})();"""


def _tags(plugins, state):
    head, body, meta = [], [], []
    for p in plugins:
        if not _is_on(p["id"], state):
            continue
        base = "/plugins/%s/" % p["id"]
        meta.append({"id": p["id"], "name": p["name"], "version": p["version"]})
        for rel in p["css"]:
            head.append('<link rel="stylesheet" href="%s%s" data-qwen-plugin="%s">'
                        % (base, rel, p["id"]))
        for rel in p["js"]:
            body.append('<script src="%s%s" data-qwen-plugin="%s" defer></script>'
                        % (base, rel, p["id"]))
    return head, body, meta


def _all_meta(plugins, state):
    return [{"id": p["id"], "name": p["name"], "version": p["version"],
             "description": p["description"], "enabled": _is_on(p["id"], state),
             "origin": p.get("origin") or "local",
             "tools": len(p.get("tools") or [])}
            for p in plugins]


# 首页渲染结果缓存：键是插件目录 + 开关状态的 mtime 摘要。
# 每注入一次要对 1.6 MB 字符串做 find/切片/lower，实测 21ms；
# 而首页是 no-store、每次开窗刷新都会重来一遍，纯属重复劳动。
_index_cache = {}


def render_index(html):
    """把启用的插件注入首页 HTML。任何失败都返回原串。

    结果按 _stamp() 缓存：插件目录或开关状态一变，stamp 就变，自然失效。
    """
    try:
        stamp = _stamp()
    except Exception:
        stamp = None
    if stamp is not None:
        hit = _index_cache.get(stamp)
        if hit is not None:
            return hit
    out = _render_index_uncached(html)
    if stamp is not None:
        # 只留当前这一版：页面本身 1.6 MB，留多了白占内存
        _index_cache.clear()
        _index_cache[stamp] = out
    return out


def _render_index_uncached(html):
    """真正的注入逻辑。不要直接调用，走 render_index() 以命中缓存。"""
    try:
        plugins, state = scan()
        # 即使一个插件都没有，也要注入面板：设置里的「插件」页签需要给出空状态
        # 和插件目录，否则用户不知道往哪里放插件。
        head, body, meta = _tags(plugins, state) if plugins else ([], [], [])
        head = [_PANEL_CSS] + list(head)     # 面板样式随插件系统一起注入
        # 工具定义：直接编成 OpenAI function schema，前端 toolDefs() 拿来即用
        tdefs, tmeta = [], {}
        for p in plugins:
            if not _is_on(p["id"], state):
                continue
            for t in (p.get("tools") or []):
                if t["name"] in tmeta:
                    continue
                tmeta[t["name"]] = {"plugin": p["id"], "pluginName": p["name"]}
                tdefs.append({"type": "function", "function": {
                    "name": t["name"],
                    "description": t["description"],
                    "parameters": t["parameters"],
                }})
        decl = ('<script>window.__QWEN_PLUGINS__=%s;window.__QWEN_PLUGIN_ROOTS__=%s;'
                'window.__QWEN_PLUGIN_TOOLS__=%s;window.__QWEN_PLUGIN_TOOLMETA__=%s;</script>'
                % (json.dumps(_all_meta(plugins, state), ensure_ascii=False),
                   json.dumps([str(r) for r in PLUGIN_ROOTS], ensure_ascii=False),
                   json.dumps(tdefs, ensure_ascii=False),
                   json.dumps(tmeta, ensure_ascii=False)))
        boot = ("<script>%s</script>\n<script>%s</script>" % (_BOOTSTRAP, _PANEL_JS))
        if head:
            marker = "</head>"
            idx = html.find(marker)
            if idx >= 0:
                html = html[:idx] + "\n".join(head) + "\n" + html[idx:]
        tail = decl + boot + ("\n" + "\n".join(body) if body else "")
        lower = html.lower()
        idx = lower.rfind("</body>")
        if idx >= 0:
            html = html[:idx] + tail + "\n" + html[idx:]
        else:
            html = html + tail
        return html
    except Exception:
        return html


# ---------------------------------------------------------------- HTTP

def _send_bytes(handler, data, mime, code=200):
    handler.send_response(code)
    handler.send_header("Content-Type", mime)
    handler.send_header("Content-Length", str(len(data)))
    handler.send_header("Cache-Control", "no-store, must-revalidate")
    handler.end_headers()
    try:
        handler.wfile.write(data)
    except Exception:
        pass


def _json(handler, obj, code=200):
    _send_bytes(handler, json.dumps(obj, ensure_ascii=False).encode("utf-8"),
                "application/json; charset=utf-8", code)


def _resolve(pid, rel):
    rel = (rel or "").replace("\\", "/").strip("/")
    if rel.lower() == _STATE_NAME.lower():
        return None
    safe = _safe_rel(rel)
    if safe is None:
        return None
    if os.path.splitext(safe)[1].lower() not in _ALLOWED_EXT:
        return None
    plugins, _ = scan()
    for p in plugins:
        if p["id"] != pid:
            continue
        full = os.path.normpath(os.path.join(p["dir"], *safe.split("/")))
        root = os.path.normpath(p["dir"]) + os.sep
        if not full.startswith(root):
            return None
        return full
    return None


def _read_body(handler, limit=1 << 20):
    try:
        length = int(handler.headers.get("Content-Length") or 0)
    except Exception:
        length = 0
    if length <= 0:
        return {}
    if length > limit:
        return {}
    try:
        raw = handler.rfile.read(length)
        data = json.loads(raw.decode("utf-8", "replace") or "{}")
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def handle(handler, path):
    """处理 /plugins/* 与 /api/plugins*；命中后自行写出响应，返回 True。"""
    try:
        path = path or ""
        if path.startswith("/api/plugins"):
            if path == "/api/plugins/list":
                _json(handler, plugins_payload())
                return True
            if path == "/api/plugins/dsh":
                _json(handler, {"ok": True, "roots": list(DSH_ROOTS),
                                "items": dsh_catalog()})
                return True
            if path == "/api/plugins/run":
                if str(getattr(handler, "command", "GET")).upper() != "POST":
                    _json(handler, {"ok": False, "error": "请用 POST"}, 405)
                    return True
                payload = _read_body(handler)
                res = run_tool(payload.get("plugin"), payload.get("tool"),
                               payload.get("arguments") or {})
                _json(handler, res, 200 if res.get("ok") else 400)
                return True
            if path == "/api/plugins/toggle":
                payload = {}
                try:
                    qs = urllib.parse.urlparse(getattr(handler, "path", "") or "").query
                    if qs:
                        q = urllib.parse.parse_qs(qs)
                        payload = {
                            "id": (q.get("id") or [""])[0],
                            "enabled": (q.get("enabled") or [""])[0].lower() in
                                       ("1", "true", "yes", "on"),
                        }
                except Exception:
                    payload = {}
                if not payload:
                    length = int(handler.headers.get("Content-Length") or 0)
                    raw = handler.rfile.read(length) if length > 0 else b"{}"
                    try:
                        payload = json.loads(raw.decode("utf-8", "replace") or "{}")
                    except Exception:
                        payload = {}
                pid = payload.get("id")
                enabled = bool(payload.get("enabled"))
                ok = set_enabled(pid, enabled)
                _json(handler, {"ok": ok, "state": state_snapshot()}, 200 if ok else 400)
                return True
            _json(handler, {"error": "unknown api"}, 404)
            return True

        if not path.startswith("/plugins/"):
            return False
        rest = path[len("/plugins/"):]
        pid, _, rel = rest.partition("/")
        pid = pid.strip().lower()
        if not _ID_RE.match(pid) or not rel:
            _json(handler, {"error": "bad plugin path"}, 400)
            return True
        full = _resolve(pid, rel)
        if not full or not os.path.isfile(full):
            _json(handler, {"error": "not found"}, 404)
            return True
        ext = os.path.splitext(full)[1].lower()
        mime = _MIME.get(ext) or mimetypes.guess_type(full)[0] or "application/octet-stream"
        with open(full, "rb") as f:
            _send_bytes(handler, f.read(), mime)
        return True
    except Exception:
        try:
            _json(handler, {"error": "plugin subsystem failed"}, 500)
        except Exception:
            pass
        return True
