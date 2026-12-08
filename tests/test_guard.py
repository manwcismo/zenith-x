# -*- coding: utf-8 -*-
"""入口守卫：Host（防 DNS 重绑定）与 Origin/Content-Type（防 CSRF）。

这一组用例存在的唯一理由，是锁住一个已经发生过的缺陷：
`_do_post_impl` 里 `if not self._host_ok(): logging.warning(...)` 少了 return，
日志写着"拒绝"，请求却继续执行——70 个 POST 分支的防护全部落空。
只要这组用例还在，同样的写法会立刻变红。
"""
import unittest

from base import make_handler_cls

FakeHandler = None


def setUpModule():
    global FakeHandler
    FakeHandler = make_handler_cls()


class GuardTestBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import ZenithX
        cls.port = str(ZenithX.CFG.get("ui_port", 8081))
        cls.api_port = str(ZenithX.CFG.get("port", 8080))
        cls.loopback = "127.0.0.1:" + cls.port

    def post(self, **headers):
        h = {"Content-Type": "application/json"}
        h.update(headers)
        return FakeHandler(h, path="/api/config", command="POST")


class TestHostGuard(GuardTestBase):
    def test_loopback_host_allowed(self):
        self.assertTrue(self.post(Host=self.loopback)._guard(check_origin=True))

    def test_localhost_allowed(self):
        self.assertTrue(self.post(Host="localhost:" + self.port)._guard(check_origin=True))

    def test_host_without_port_allowed(self):
        self.assertTrue(self.post(Host="127.0.0.1")._guard(check_origin=True))

    def test_missing_host_allowed(self):
        # HTTP/1.0 客户端可能不带 Host，不能因此拒绝
        self.assertTrue(self.post()._guard(check_origin=True))

    def test_foreign_host_rejected(self):
        """DNS 重绑定：域名解析到 127.0.0.1，但 Host 头仍是攻击者域名。"""
        h = self.post(Host="evil.example.com:" + self.port)
        self.assertFalse(h._guard(check_origin=True))
        self.assertIsNotNone(h.sent, "守卫必须真的写出 403，而不是只记日志")
        self.assertEqual(h.sent[0], 403)
        self.assertEqual(h.sent[1]["error"], "bad host")

    def test_wrong_port_rejected(self):
        h = self.post(Host="127.0.0.1:1")
        self.assertFalse(h._guard(check_origin=True))
        self.assertEqual(h.sent[0], 403)

    def test_get_guard_rejects_foreign_host(self):
        h = FakeHandler({"Host": "evil.example.com:" + self.port}, path="/api/config", command="GET")
        self.assertFalse(h._guard())
        self.assertEqual(h.sent[0], 403)

    def test_get_guard_allows_loopback(self):
        h = FakeHandler({"Host": self.loopback}, path="/api/config", command="GET")
        self.assertTrue(h._guard())


class TestOriginGuard(GuardTestBase):
    def test_same_origin_allowed(self):
        h = self.post(Host=self.loopback, Origin="http://127.0.0.1:" + self.port)
        self.assertTrue(h._guard(check_origin=True))

    def test_cross_origin_rejected(self):
        h = self.post(Host=self.loopback, Origin="http://evil.example.com")
        self.assertFalse(h._guard(check_origin=True))
        self.assertEqual(h.sent[0], 403)
        self.assertEqual(h.sent[1]["error"], "cross-origin request rejected")

    def test_simple_request_without_json_content_type_rejected(self):
        """text/plain 属于 CORS 简单请求，浏览器不发预检 —— 必须由后端拦。"""
        h = FakeHandler({"Host": self.loopback, "Content-Type": "text/plain"},
                        path="/api/agent/tool", command="POST")
        self.assertFalse(h._guard(check_origin=True))
        self.assertEqual(h.sent[0], 403)

    def test_octet_stream_allowed_only_for_raw_upload(self):
        h = FakeHandler({"Host": self.loopback, "Content-Type": "application/octet-stream"},
                        path="/api/media/upload_raw", command="POST")
        self.assertTrue(h._guard(check_origin=True))

    def test_octet_stream_rejected_elsewhere(self):
        h = FakeHandler({"Host": self.loopback, "Content-Type": "application/octet-stream"},
                        path="/api/agent/tool", command="POST")
        self.assertFalse(h._guard(check_origin=True))


class TestGuardIsEnforcedBeforeDispatch(unittest.TestCase):
    """结构回归：确认 _do_post_impl 里守卫之后紧跟 return。

    行为用例已经覆盖了这一点，这里再从源码层看一眼——
    因为"守卫写了但没用返回值"恰恰是最容易重犯的写法。
    """

    def test_post_impl_returns_on_guard_failure(self):
        import inspect
        import re
        import ZenithX

        src = inspect.getsource(ZenithX.Handler._do_post_impl)
        flat = re.sub(r"\s+", " ", src)
        self.assertIn("if not self._guard(check_origin=True): return", flat)


if __name__ == "__main__":
    unittest.main()
