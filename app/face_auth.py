# -*- coding: utf-8 -*-
"""本地人脸识别：YuNet 检测 + SFace 特征。

全程离线：模型文件随程序放在 models/face/，不上传任何图像。
只保存 128 维特征向量（不是照片），从向量反推不出人脸。
"""
import base64
import json
import os
import threading

import numpy as np
import cv2

HERE = os.path.dirname(os.path.abspath(__file__))
MODEL_DIR = os.path.join(HERE, "models", "face")
DETECT_MODEL = os.path.join(MODEL_DIR, "face_detection_yunet_2023mar.onnx")
RECOG_MODEL = os.path.join(MODEL_DIR, "face_recognition_sface_2021dec.onnx")

# SFace 官方建议余弦阈值 0.363；这里抬到 0.42，宁可让本人重试，也别让人混进来
MATCH_THRESHOLD = 0.42

_lock = threading.Lock()
_det = None
_rec = None
_load_err = ""


def available():
    """模型文件在不在（不加载，快速判断）。"""
    return os.path.isfile(DETECT_MODEL) and os.path.isfile(RECOG_MODEL)


def status():
    ok = _ensure()
    return {"available": available(), "ready": ok, "error": _load_err}


def _ensure():
    global _det, _rec, _load_err
    if _det is not None and _rec is not None:
        return True
    with _lock:
        if _det is not None and _rec is not None:
            return True
        try:
            if not available():
                _load_err = "缺少人脸模型文件（models/face/*.onnx）"
                return False
            _det = cv2.FaceDetectorYN.create(DETECT_MODEL, "", (320, 320), 0.85, 0.3, 5000)
            _rec = cv2.FaceRecognizerSF.create(RECOG_MODEL, "")
            _load_err = ""
            return True
        except Exception as e:
            _load_err = "加载人脸模型失败: %s" % e
            return False


def decode(b64):
    """dataURL / 纯 base64 -> BGR ndarray。失败返回 None。"""
    s = str(b64 or "").strip()
    if not s:
        return None
    if s.lower().startswith("data:") and "," in s:
        s = s.split(",", 1)[1]
    try:
        raw = base64.b64decode(s)
        arr = np.frombuffer(raw, dtype=np.uint8)
        img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
        return img
    except Exception:
        return None


def embed(b64):
    """单张图 -> (feature(1x128), face_box) ；失败 (None, 错误文案)。"""
    img = decode(b64)
    if img is None:
        return None, "图片无法解析"
    return embed_frame(img)


def embed_frame(img):
    """已经解码的 BGR 帧 -> (feature, face_box) 或 (None, 错误文案)。"""
    if not _ensure():
        return None, _load_err or "人脸模型不可用"
    if img is None:
        return None, "没有画面"
    h, w = img.shape[:2]
    if w < 80 or h < 80:
        return None, "图片太小"
    try:
        _det.setInputSize((w, h))
        _, faces = _det.detect(img)
    except Exception as e:
        return None, "检测失败: %s" % e
    if faces is None or len(faces) == 0:
        return None, "没检测到人脸，请正对镜头"
    # 多张脸取面积最大的，避免背景里的人抢镜
    best = max(faces, key=lambda f: float(f[2]) * float(f[3]))
    if len(faces) > 1 and float(best[2]) * float(best[3]) < 0.02 * w * h:
        return None, "画面里人脸太多或太小，请只保留一个人"
    try:
        aligned = _rec.alignCrop(img, best)
        feat = _rec.feature(aligned)
    except Exception as e:
        return None, "特征提取失败: %s" % e
    # 鼻尖相对双眼中点的横向偏移（按双眼间距归一）：正面接近 0，转头才会明显偏离。
    # 刷脸登录用它做一次"把脸转一下"的活体挑战——举一张静态照片给不出这个变化。
    re_x, le_x, nose_x = float(best[4]), float(best[6]), float(best[8])
    span = abs(le_x - re_x)
    yaw = (nose_x - (re_x + le_x) / 2.0) / span if span > 4.0 else 0.0
    return feat, {"w": int(best[2]), "h": int(best[3]), "yaw": round(float(yaw), 4)}


def average(feats):
    """多帧取平均再归一化，比单帧稳。"""
    if not feats:
        return None
    v = np.mean(np.vstack(feats), axis=0, keepdims=True)
    n = np.linalg.norm(v)
    return v / n if n else v


def similarity(a, b):
    """余弦相似度（SFace 特征已归一化时等于点积）。"""
    try:
        a = np.asarray(a, dtype=np.float32).reshape(1, -1)
        b = np.asarray(b, dtype=np.float32).reshape(1, -1)
        na = np.linalg.norm(a)
        nb = np.linalg.norm(b)
        if not na or not nb:
            return 0.0
        return float(np.dot(a[0], b[0]) / (na * nb))
    except Exception:
        return 0.0
