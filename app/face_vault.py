# -*- coding: utf-8 -*-
"""人脸特征向量的落盘保护：Windows DPAPI 加密 + 老文件迁移。

特征向量不是照片，但它是一份"可复制的凭据"：拿到 faces/<uid>.json 里的 128 个数，
换一台机器照样能跑相似度比对。所以这里不把向量明文写在磁盘上，而是用 DPAPI
（密钥由当前 Windows 用户持有、离开这台机器就解不开）加密后再存。

老版本的明文文件在读取时会被自动识别并升级，用户不需要重新录入人脸。
"""
import base64
import json
import os
import tempfile
import time

VERSION = 2
ENTROPY = b"zenith-x/face-template/v1"
_UI_FORBIDDEN = 0x1


class VaultError(Exception):
    """模板解不开（不是本机、不是本人、或者文件被动过）。"""


def dpapi_available():
    return os.name == "nt"


def _blob_struct():
    import ctypes
    from ctypes import wintypes

    class DATA_BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD),
                    ("pbData", ctypes.POINTER(ctypes.c_byte))]

    return ctypes, wintypes, DATA_BLOB


def _crypt(data, protect):
    """protect=True 加密，False 解密。失败抛 VaultError。"""
    if not dpapi_available():
        raise VaultError("当前系统没有 DPAPI（仅 Windows 可用）")
    ctypes, wintypes, DATA_BLOB = _blob_struct()

    def make(b):
        buf = ctypes.create_string_buffer(bytes(b), len(b))
        return DATA_BLOB(len(b), ctypes.cast(buf, ctypes.POINTER(ctypes.c_byte))), buf

    # src_keep / ent_keep 必须活到调用结束：ctypes 只拿指针，不留引用
    src, src_keep = make(data)
    ent, ent_keep = make(ENTROPY)
    out = DATA_BLOB()
    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    fn = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
    fn.restype = wintypes.BOOL
    fn.argtypes = [ctypes.POINTER(DATA_BLOB), ctypes.c_void_p,
                   ctypes.POINTER(DATA_BLOB), ctypes.c_void_p,
                   ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(DATA_BLOB)]
    ok = fn(ctypes.byref(src), None, ctypes.byref(ent), None, None,
            _UI_FORBIDDEN, ctypes.byref(out))
    if not ok:
        raise VaultError("DPAPI %s失败（错误码 %s）"
                         % ("加密" if protect else "解密", ctypes.get_last_error()))
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(out.pbData)


def wrap(uid, feature, updated=None):
    """把特征向量封装成可落盘的字典。"""
    payload = json.dumps({
        "uid": str(uid),
        "feature": [float(x) for x in list(feature)],
        "updated": float(updated or time.time()),
    }, ensure_ascii=False).encode("utf-8")
    if dpapi_available():
        try:
            return {
                "v": VERSION, "uid": str(uid), "enc": "dpapi",
                "blob": base64.b64encode(_crypt(payload, True)).decode("ascii"),
                "updated": time.time(),
            }
        except VaultError:
            pass  # 降级到下面对明文并打标记，宁可可用也不要登录不了
    return {
        "v": VERSION, "uid": str(uid), "enc": "none",
        "feature": json.loads(payload.decode("utf-8"))["feature"],
        "updated": time.time(),
    }


def unwrap(record):
    """把落盘字典还原成 {"uid","feature","updated"}；坏数据抛 VaultError。"""
    if not isinstance(record, dict):
        raise VaultError("模板内容不是对象")
    # v1：早期明文 {"uid","feature","updated"}
    if "feature" in record and record.get("enc") in (None, "none"):
        f = record.get("feature")
        if not isinstance(f, list) or len(f) < 32:
            raise VaultError("模板向量长度不对")
        return {"uid": str(record.get("uid") or ""),
                "feature": [float(x) for x in f],
                "updated": float(record.get("updated") or 0)}
    if record.get("enc") != "dpapi":
        raise VaultError("未知的模板格式: %r" % (record.get("enc"),))
    try:
        raw = _crypt(base64.b64decode(record.get("blob") or ""), False)
        d = json.loads(raw.decode("utf-8"))
    except VaultError:
        raise
    except Exception as e:
        raise VaultError("模板解密结果无法解析: %s" % e)
    f = d.get("feature")
    if not isinstance(f, list) or len(f) < 32:
        raise VaultError("模板向量长度不对")
    return {"uid": str(d.get("uid") or record.get("uid") or ""),
            "feature": [float(x) for x in f],
            "updated": float(d.get("updated") or 0)}


def load_file(path):
    """读一个模板文件，返回 {"uid","feature","updated","encrypted"} 或 None。"""
    try:
        with open(path, "r", encoding="utf-8") as fh:
            rec = json.load(fh)
    except Exception:
        return None
    try:
        d = unwrap(rec)
    except VaultError:
        return None
    d["encrypted"] = rec.get("enc") == "dpapi"
    return d


def save_file(path, uid, feature, updated=None):
    """原子写入（先写临时文件再替换），避免断电留下半个模板。"""
    d = os.path.dirname(os.path.abspath(path))
    if d:
        os.makedirs(d, exist_ok=True)
    rec = wrap(uid, feature, updated)
    fd, tmp = tempfile.mkstemp(dir=d or ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(rec, fh, ensure_ascii=False)
        os.replace(tmp, path)
    except Exception:
        try:
            os.remove(tmp)
        except Exception:
            pass
        raise
    return rec.get("enc")
