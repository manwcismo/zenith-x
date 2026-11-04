# -*- coding: utf-8 -*-
# 由 ZenithX.py 抽出的账号体系：登录、token、本机信任、人脸与图案锁。
# 模块级依赖不直接 import，统一走 _ZX.<name> 读宿主的当前值，
# 这样 ZenithX.py 里对 CFG / DATA_DIR 等的重新绑定依然生效。

_ZX = None


def bind(host):
    global _ZX
    _ZX = host


def _auth_load(path, default):
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            d = _ZX.json.load(f)
        return d if isinstance(d, dict) else default
    except Exception:
        return default

def _auth_save(path, obj):
    try:
        _ZX.save_json_atomic(path, obj)
    except Exception as e:
        _ZX.logging.error("写账号数据失败: %s", e)

def _auth_users():
    d = _ZX._auth_load(_ZX.AUTH_FILE, {})
    d.setdefault("users", {})
    return d

def _auth_public(user):
    """给前端的用户信息：不带盐、不带哈希。"""
    if not isinstance(user, dict):
        return {}
    return {
        "uid": user.get("uid"),
        "name": user.get("name") or "",
        "created": user.get("created"),
        "last_login": user.get("last_login"),
    }

def _hash_pwd(password, salt=None):
    import hashlib
    if salt is None:
        salt = _ZX.os.urandom(16).hex()
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"),
                             bytes.fromhex(salt), _ZX._PBKDF2_ROUNDS)
    return salt, dk.hex()

def _verify_pwd(password, salt, expect):
    try:
        _, got = _ZX._hash_pwd(password, salt)
        return _ZX.hmac.compare_digest(got, str(expect))
    except Exception:
        return False

def _auth_issue_token(user, days=30):
    tok = _ZX.uuid.uuid4().hex + _ZX.uuid.uuid4().hex[:16]
    exp = _ZX.time.time() + max(1, int(days)) * 86400
    with _ZX._AUTH_LOCK:
        _ZX._AUTH_TOKENS[tok] = {"uid": user.get("uid"), "exp": exp}
    return tok, exp

def _auth_by_token(tok):
    if not tok:
        return None
    with _ZX._AUTH_LOCK:
        rec = _ZX._AUTH_TOKENS.get(tok)
        if not rec:
            return None
        if rec["exp"] < _ZX.time.time():
            _ZX._AUTH_TOKENS.pop(tok, None)
            return None
    d = _ZX._auth_users()
    return d["users"].get(rec["uid"])

def _auth_find(name):
    d = _ZX._auth_users()
    key = str(name or "").strip().lower()
    for uid, u in d["users"].items():
        if str(u.get("name") or "").strip().lower() == key:
            return u
    return None

# ---- 本机免登录：确认"是这台电脑的主人"就直接进，不再输密码 ----
# 认两样东西：机器指纹（换电脑就变）+ 当前 Windows 用户名（换账号就变）。
# 任何一样对不上都退回密码登录，所以把文件拷到别人电脑上并不会自动放行。
def _os_user():
    try:
        import getpass
        return (getpass.getuser() or "").strip().lower()
    except Exception:
        pass
    for k in ("USERNAME", "USER", "LOGNAME"):
        v = (_ZX.os.environ.get(k) or "").strip()
        if v:
            return v.lower()
    return ""

def _trust_load():
    d = _ZX._auth_load(_ZX.AUTH_FILE, {})
    t = d.get("trust")
    return t if isinstance(t, dict) else {}

def _trust_setup(user, enabled=True):
    """把某个账号登记成这台电脑的主人。"""
    db = _ZX._auth_users()
    db["trust"] = {
        "enabled": bool(enabled),
        "uid": user.get("uid"),
        "name": user.get("name") or "",
        "machine": _ZX._machine_id(),
        "os_user": _ZX._os_user(),
        "since": _ZX.time.time(),
    }
    _ZX._auth_save(_ZX.AUTH_FILE, db)

def _trust_check():
    """返回 (user, reason)。user 为 None 表示不能免登录。"""
    t = _ZX._trust_load()
    if not t.get("uid"):
        return None, "unset"
    if not t.get("enabled"):
        return None, "off"
    if t.get("machine") and t["machine"] != _ZX._machine_id():
        return None, "machine"       # 换电脑了
    if t.get("os_user") and t["os_user"] != _ZX._os_user():
        return None, "user"          # 换 Windows 账号了
    db = _ZX._auth_users()
    u = (db.get("users") or {}).get(t["uid"])
    if not u:
        return None, "nouser"
    return u, "ok"

def _trust_autofill(user):
    """第一次在本机登录的人 = 主人，之后启动免登录。
       用户自己关掉过就别再偷偷打开，只填从来没设置过的情况。"""
    try:
        if not _ZX._trust_load().get("uid"):
            _ZX._trust_setup(user, True)
            _ZX.logging.info("[登录] 已把 %s 登记为本机主人，下次启动免登录",
                         user.get("name"))
    except Exception as e:
        _ZX.logging.warning("登记本机主人失败: %s", e)

def _machine_id():
    """用 MAC + 主机名 + 主板 UUID 拼一个稳定指纹。换机器就变，重装系统也不变。"""
    import platform
    parts = []
    try:
        parts.append(str(_ZX.uuid.getnode()))
    except Exception:
        pass
    try:
        parts.append(platform.node() or "")
    except Exception:
        pass
    try:
        flags = 0x08000000 if _ZX.os.name == "nt" else 0
        out = _ZX.subprocess.run(["wmic", "csproduct", "get", "uuid"],
                             capture_output=True, text=True, timeout=8,
                             creationflags=flags)
        for line in (out.stdout or "").splitlines():
            line = line.strip()
            if len(line) >= 20 and "-" in line and "UUID" not in line.upper():
                parts.append(line)
                break
    except Exception:
        pass
    raw = "|".join(parts) or "unknown-machine"
    import hashlib
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]

def _face_allowed():
    """人脸功能是否允许在这台机器上用。首次运行会把当前机器号写进去。"""
    if _ZX.face_auth is None or not _ZX.face_auth.available():
        return False
    try:
        cur = _ZX._machine_id()
        if not _ZX.os.path.exists(_ZX.MACHINE_FILE):
            try:
                with open(_ZX.MACHINE_FILE, "w", encoding="utf-8") as f:
                    f.write(cur)
            except Exception:
                pass
            return True
        with open(_ZX.MACHINE_FILE, "r", encoding="utf-8") as f:
            saved = (f.read() or "").strip()
        return (not saved) or saved == cur
    except Exception:
        return True

def _pattern_load():
    return _ZX._auth_load(_ZX.PATTERN_FILE, {})

def _pattern_save(obj):
    try:
        _ZX.save_json_atomic(_ZX.PATTERN_FILE, obj)
    except Exception as e:
        _ZX.logging.error("写图案锁失败: %s", e)

def _lock_clear():
    """刚拿密码/人脸重新验过身份 → 放行图案锁。

    不然「忘了图案？用账号密码重新登录」是个死循环：锁是启动就上的，
    退出登录再登回来，锁还在原地等着你。
    """
    with _ZX._LOCK_LOCK:
        _ZX._LOCK["locked"] = False
        _ZX._LOCK["init"] = True

def _pattern_norm(p):
    """只接受 "0-1-2-5" 这种序列，去重相邻重复。"""
    raw = [x for x in str(p or "").replace(",", "-").split("-") if x.strip().isdigit()]
    seq = []
    for x in raw:
        i = int(x)
        if 0 <= i <= 8 and (not seq or seq[-1] != i) and i not in seq:
            seq.append(i)
    return seq

def _face_path(uid):
    return _ZX.os.path.join(_ZX.FACE_DIR, str(uid) + ".json")

def _face_has(uid):
    return _ZX.os.path.isfile(_ZX._face_path(uid))

def _face_save(uid, feature):
    _ZX.os.makedirs(_ZX.FACE_DIR, exist_ok=True)
    if _ZX.face_vault is not None:
        try:
            _ZX.face_vault.save_file(_ZX._face_path(uid), uid, feature)
            return
        except Exception as e:
            _ZX.logging.error("人脸模板加密保存失败，退回明文: %s", e)
    _ZX.save_json_atomic(_ZX._face_path(uid), {
        "uid": uid,
        "feature": [float(x) for x in list(feature)],
        "updated": _ZX.time.time(),
    })

def _face_all():
    """返回 [(uid, feature_list)]。文件坏了直接跳过，不让一个人拖垮整个登录。"""
    out = []
    try:
        if _ZX.os.path.isdir(_ZX.FACE_DIR):
            for fn in _ZX.os.listdir(_ZX.FACE_DIR):
                if not fn.endswith(".json"):
                    continue
                path = _ZX.os.path.join(_ZX.FACE_DIR, fn)
                d = None
                if _ZX.face_vault is not None:
                    d = _ZX.face_vault.load_file(path)
                    if d and not d.get("encrypted"):
                        # 老版本留下的明文模板：读到就顺手升级
                        try:
                            _ZX.face_vault.save_file(path, d["uid"], d["feature"])
                            _ZX.logging.info("[人脸] 明文模板已升级为 DPAPI 加密: %s", fn)
                        except Exception as e:
                            _ZX.logging.warning("[人脸] 模板升级失败 %s: %s", fn, e)
                if not d:
                    d = _ZX._auth_load(path, {})
                f = d.get("feature")
                if d.get("uid") and isinstance(f, list) and len(f) >= 32:
                    out.append((d.get("uid"), f))
    except Exception as e:
        _ZX.logging.error("读人脸特征失败: %s", e)
    return out

def _face_live_step(state, info):
    """推进一次活体挑战。返回 (是否通过, 给用户看的提示, 新的状态字典)。"""
    st = dict(state or {})
    yaw = info.get("yaw") if isinstance(info, dict) else None
    if yaw is None:
        st["hit"] = 0
        return (bool(st.get("passed")), st.get("msg") or "没检测到人脸", st)
    yaw = float(yaw)
    if st.get("base") is None:
        # 先攒几帧取中位当"正面"基准，避免拿第一帧的偶然偏移当基准
        s = list(st.get("samples") or []) + [yaw]
        st["samples"] = s[-5:]
        if len(st["samples"]) < 3:
            st["msg"] = "请正对镜头…"
            return False, st["msg"], st
        st["base"] = float(sorted(st["samples"])[len(st["samples"]) // 2])
        st["msg"] = "请正对镜头，然后把脸慢慢向一侧转一点（活体校验）"
        return False, st["msg"], st
    d = abs(yaw - st["base"])
    st["hit"] = int(st.get("hit") or 0) + 1 if d >= _ZX.LIVE_TURN else 0
    if int(st["hit"]) >= _ZX.LIVE_CONFIRM:
        st["passed"] = True
        st["msg"] = "活体校验通过"
        return True, st["msg"], st
    st["msg"] = "把脸向一侧转一点（%d%%）" % int(min(0.99, d / _ZX.LIVE_TURN) * 100)
    return False, st["msg"], st
