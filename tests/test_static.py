# -*- coding: utf-8 -*-
"""静态文件发送：Range 解析与边界。

音视频拖动进度条全靠这段逻辑。它的失败模式很讨厌：不是崩溃，而是
"视频能播但拖不动"或"发了一半卡住"，靠肉眼几乎发现不了。
"""
import os
import shutil
import tempfile
import unittest

from base import FakeResponse

import ZenithX

CONTENT = b"0123456789"


class StaticFileTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="zx_static_")
        self.file = os.path.join(self.tmp, "a.txt")
        with open(self.file, "wb") as f:
            f.write(CONTENT)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def serve(self, path=None, rng=None):
        headers = {"Range": rng} if rng else {}
        resp = FakeResponse(headers)
        ZenithX.Handler._serve_file(resp, path or self.file)
        return resp

    def test_full_body_without_range(self):
        r = self.serve()
        self.assertEqual(r.code, 200)
        self.assertEqual(r.headers_out["Content-Length"], str(len(CONTENT)))
        self.assertEqual(r.headers_out["Accept-Ranges"], "bytes")
        self.assertEqual(r.wfile.getvalue(), CONTENT)
        self.assertNotIn("Content-Range", r.headers_out)

    def test_partial_range(self):
        r = self.serve(rng="bytes=2-4")
        self.assertEqual(r.code, 206)
        self.assertEqual(r.headers_out["Content-Range"], "bytes 2-4/%d" % len(CONTENT))
        self.assertEqual(r.headers_out["Content-Length"], "3")
        self.assertEqual(r.wfile.getvalue(), b"234")

    def test_open_ended_range(self):
        r = self.serve(rng="bytes=7-")
        self.assertEqual(r.code, 206)
        self.assertEqual(r.wfile.getvalue(), b"789")

    def test_range_end_clamped(self):
        r = self.serve(rng="bytes=8-999")
        self.assertEqual(r.code, 206)
        self.assertEqual(r.headers_out["Content-Range"], "bytes 8-9/%d" % len(CONTENT))
        self.assertEqual(r.wfile.getvalue(), b"89")

    def test_zero_based_full_range_is_200(self):
        """bytes=0- 覆盖整个文件，按规范回 200 而不是 206。"""
        r = self.serve(rng="bytes=0-")
        self.assertEqual(r.code, 200)
        self.assertEqual(r.wfile.getvalue(), CONTENT)

    def test_out_of_bounds_range_falls_back_to_full(self):
        """越界不能回 416 把播放器搞挂，回整份更稳。"""
        r = self.serve(rng="bytes=999-")
        self.assertEqual(r.code, 200)
        self.assertEqual(r.wfile.getvalue(), CONTENT)

    def test_garbage_range_falls_back_to_full(self):
        for bad in ("bytes=abc", "items=0-1", "bytes=-", "bytes=5-2"):
            with self.subTest(rng=bad):
                r = self.serve(rng=bad)
                self.assertIn(r.code, (200, 206))
                self.assertGreater(len(r.wfile.getvalue()), 0)

    def test_missing_file_returns_404(self):
        r = self.serve(path=os.path.join(self.tmp, "nope.txt"))
        self.assertIsNone(r.code)
        self.assertEqual(r.json_sent[0], 404)

    def test_directory_returns_404_not_500(self):
        """目录请求曾走到 getsize 成功、open() 抛 IsADirectoryError 变成 500。"""
        r = self.serve(path=self.tmp)
        self.assertIsNone(r.code)
        self.assertEqual(r.json_sent[0], 404)


if __name__ == "__main__":
    unittest.main()
