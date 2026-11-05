# -*- coding: utf-8 -*-
"""摄像头采集：后台线程持续读帧，前端只看后端给的预览图。

不用浏览器 getUserMedia —— WebView2 的摄像头权限要宿主单独放行，
不可靠；OpenCV 直接开 DirectShow 设备，Windows 上稳得多。
"""
import base64
import threading
import time

import cv2


class FaceCam:
    def __init__(self):
        self.cap = None
        self.thread = None
        self.running = False
        self.frame = None
        self.lock = threading.Lock()
        # 开关串行化：/api/face/cam 与 /api/face/cam/stop 可能同时到，
        # 两次 close() 会在同一个 VideoCapture 上 release 两次，读线程也可能读到已释放的句柄。
        self.cl = threading.Lock()
        self.err = ""
        self.opened_at = 0.0

    def open(self):
        with self.cl:
            return self._open_locked()

    def _open_locked(self):
        if self.running:
            return True
        for backend in (cv2.CAP_DSHOW, cv2.CAP_MSMF, cv2.CAP_ANY):
            cap = cv2.VideoCapture(0, backend)
            if cap.isOpened():
                cap.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
                cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
                cap.set(cv2.CAP_PROP_FPS, 30)
                self.cap = cap
                break
            cap.release()
        if self.cap is None:
            self.err = "没找到摄像头（或被其他程序占用）"
            return False
        self.err = ""
        self.running = True
        self.opened_at = time.time()
        self.thread = threading.Thread(target=self._loop, daemon=True)
        self.thread.start()
        return True

    def _loop(self):
        while self.running:
            cap = self.cap
            if cap is None:
                break
            try:
                ok, fr = cap.read()
            except Exception:
                ok, fr = False, None
            if not ok or fr is None:
                time.sleep(0.06)
                continue
            with self.lock:
                self.frame = fr
            time.sleep(0.02)

    def grab(self):
        with self.lock:
            return None if self.frame is None else self.frame.copy()

    def preview(self, width=260, quality=72):
        """给前端看的小图，别把 640x480 原图每 400ms 传一遍。"""
        fr = self.grab()
        if fr is None:
            return ""
        try:
            h, w = fr.shape[:2]
            nh = int(h * width / max(1, w))
            small = cv2.resize(fr, (width, nh), interpolation=cv2.INTER_AREA)
            ok, buf = cv2.imencode(".jpg", small, [int(cv2.IMWRITE_JPEG_QUALITY), quality])
            if not ok:
                return ""
            return "data:image/jpeg;base64," + base64.b64encode(buf.tobytes()).decode()
        except Exception:
            return ""

    def close(self):
        with self.cl:
            self._close_locked()

    def _close_locked(self):
        self.running = False
        if self.thread:
            try:
                self.thread.join(timeout=1.5)
            except Exception:
                pass
            self.thread = None
        if self.cap is not None:
            try:
                self.cap.release()
            except Exception:
                pass
            self.cap = None
        with self.lock:
            self.frame = None


cam = FaceCam()
