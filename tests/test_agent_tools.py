# -*- coding: utf-8 -*-
"""权限判定：三档权限的边界。

这是整个项目里"做错了后果最严重"的一段逻辑——它决定模型能不能删你的文件、
能不能读工作区之外的目录。所以用例要盯住"该拒的必须拒"，而不是"该放的能放"。
"""
import os
import shutil
import tempfile
import unittest

import base  # noqa: F401  —— 副作用：把 app/ 注入 sys.path

import agent_tools as at
from zx_tiers import FULL, VIEW_ONLY, WORKSPACE


class PermissionTest(unittest.TestCase):
    def setUp(self):
        self.wd = tempfile.mkdtemp(prefix="zx_wd_")
        self.inside = os.path.join(self.wd, "note.txt")
        with open(self.inside, "w", encoding="utf-8") as f:
            f.write("hi")

    def tearDown(self):
        shutil.rmtree(self.wd, ignore_errors=True)

    def check(self, cmd, tier=WORKSPACE):
        return at.check_command(cmd, tier, self.wd)

    def assertAllowed(self, cmd, tier=WORKSPACE):
        ok, why = self.check(cmd, tier)
        self.assertTrue(ok, "本应允许却被拒：%r -> %s" % (cmd, why))

    def assertDenied(self, cmd, tier=WORKSPACE):
        ok, why = self.check(cmd, tier)
        self.assertFalse(ok, "本应拒绝却放行：%r" % cmd)
        self.assertTrue(why)


class TestViewOnly(PermissionTest):
    def test_blocks_everything(self):
        self.assertDenied("echo hi", VIEW_ONLY)
        self.assertDenied("dir", VIEW_ONLY)

    def test_reason_is_actionable(self):
        """拒绝理由要告诉用户怎么办，否则他只会反复重试。"""
        ok, why = self.check("echo hi", VIEW_ONLY)
        self.assertIn("权限", why)


class TestWorkspaceTier(PermissionTest):
    def test_allows_read_inside_workspace(self):
        self.assertAllowed("type " + self.inside)

    def test_blocks_delete(self):
        self.assertDenied("del note.txt")
        self.assertDenied("rm -f note.txt")

    def test_blocks_download(self):
        self.assertDenied("curl http://example.com/x")
        self.assertDenied("wget http://example.com/x")

    def test_blocks_parent_traversal(self):
        """.. 是最经典的越界手法，必须在解析前就拦掉。"""
        self.assertDenied("cd ..")
        self.assertDenied("type ..\\..\\windows\\win.ini")

    def test_blocks_inline_interpreter(self):
        """python -c 能用一行脚本绕开所有检查，工作区档必须拒绝。"""
        self.assertDenied('python -c "import os;os.remove(1)"')
        self.assertDenied("powershell -c Get-Process")

    def test_blocks_absolute_path_outside_workspace(self):
        outside = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "win.ini")
        self.assertDenied("type " + outside)

    def test_blocks_shell_metachars_via_cmd(self):
        """工作区档借 cmd.exe 跑内建命令时，不能把管道/重定向交出去。"""
        self.assertDenied("echo hi && del note.txt")
        self.assertDenied("echo hi > out.txt")


class TestFullTier(PermissionTest):
    def test_allows_delete(self):
        self.assertAllowed("del note.txt", FULL)

    def test_still_blocks_machine_wrecking(self):
        """完全权限也不是"什么都行"——格式化、分区、改引导仍然拒绝。"""
        self.assertDenied("format c:", FULL)
        self.assertDenied("diskpart", FULL)
        self.assertDenied("bcdedit /set {default} safeboot minimal", FULL)


class TestTierNormalization(unittest.TestCase):
    def test_unknown_value_falls_back_to_view_only(self):
        from zx_tiers import normalize_tier
        self.assertEqual(normalize_tier("abc"), VIEW_ONLY)
        self.assertEqual(normalize_tier(None), VIEW_ONLY)
        self.assertEqual(normalize_tier(99), VIEW_ONLY)

    def test_valid_values_round_trip(self):
        from zx_tiers import normalize_tier
        for v in (VIEW_ONLY, WORKSPACE, FULL):
            self.assertEqual(normalize_tier(v), v)
            self.assertEqual(normalize_tier(str(v)), v)


if __name__ == "__main__":
    unittest.main()
