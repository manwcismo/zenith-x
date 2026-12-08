# -*- coding: utf-8 -*-
"""测试公共设施。

两条约定：
1. 所有用例必须能离线跑——不加载模型、不绑定端口、不依赖 GPU。
2. 只覆盖"不可回退的行为"：权限判定、配置迁移、入口守卫、静态文件 Range。
   这些一旦改坏，表现是"功能静默消失"或"越权放行"，靠手点是发现不了的。
"""
import io
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.path.join(ROOT, "app")
if APP not in sys.path:
    sys.path.insert(0, APP)


class FakeHandler:
    """不依赖 socket 的假 Handler。

    把 Handler 上的纯逻辑方法直接挂过来，这样测的是真实实现，
    而不是测试里另写一份"看起来一样"的逻辑——后者只能证明测试自己是对的。
    """

    _host_ok = None
    _origin_ok = None
    _deny = None
    _guard = None

    def __init__(self, headers=None, path="/api/config", command="POST"):
        self.headers = headers or {}
        self.path = path
        self.command = command
        self.sent = None
        self.close_connection = False

    def _json(self, obj, code=200, close=False):
        self.sent = (code, obj)
        if close:
            self.close_connection = True
        return False

    def _drain_body(self, limit=1 << 20):
        """真实实现要读 rfile；用例里没有请求体，直接当作读干净。"""
        return True


def make_handler_cls():
    """延迟绑定：导入 ZenithX 有副作用（建目录、配日志），只在真正跑用例时发生。"""
    import ZenithX

    FakeHandler._host_ok = ZenithX.Handler._host_ok
    FakeHandler._origin_ok = ZenithX.Handler._origin_ok
    FakeHandler._deny = ZenithX.Handler._deny
    FakeHandler._guard = ZenithX.Handler._guard
    return FakeHandler


class FakeResponse:
    """够 _serve_file 用的最小响应对象。"""

    def __init__(self, headers=None):
        self.headers = headers or {}
        self.wfile = io.BytesIO()
        self.code = None
        self.headers_out = {}
        self.json_sent = None

    def send_response(self, code, message=None):
        self.code = code

    def send_header(self, key, value):
        self.headers_out[key] = value

    def end_headers(self):
        pass

    def _json(self, obj, code=200):
        self.json_sent = (code, obj)
        return False
