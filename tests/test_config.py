# -*- coding: utf-8 -*-
"""配置装载与版本迁移。

迁移链是"只跑一次、跑错很难发现"的典型：它直接改写用户的配置文件，
一旦把用户显式设过的值当成旧默认覆盖掉，用户只会觉得"设置又自己变了"。
所以用例分两类：该迁的必须迁，不该动的必须不动。
"""
import json
import os
import shutil
import tempfile
import unittest

import base  # noqa: F401

import ZenithX
import zx_config


class ConfigMigrationTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="zx_cfg_")
        self.cfg_path = os.path.join(self.tmp, "client_config.json")
        self.model = os.path.join(self.tmp, "dummy.gguf")
        with open(self.model, "wb") as f:
            f.write(b"\0")

        # load_config 读的是宿主模块属性，所以直接改模块属性即可注入
        self._orig = (ZenithX.CONFIG_FILE, ZenithX.LLAMA_SERVER, ZenithX.MODEL_FILE)
        ZenithX.CONFIG_FILE = self.cfg_path
        ZenithX.MODEL_FILE = self.model
        # 指到空目录：避免真的去扫 C:\zenith\llama-*\models 里那几个 17 GB 的 gguf
        ZenithX.LLAMA_SERVER = os.path.join(self.tmp, "llama-server.exe")

    def tearDown(self):
        ZenithX.CONFIG_FILE, ZenithX.LLAMA_SERVER, ZenithX.MODEL_FILE = self._orig
        shutil.rmtree(self.tmp, ignore_errors=True)

    def write_cfg(self, data):
        with open(self.cfg_path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)

    def test_migrates_old_defaults(self):
        self.write_cfg({
            "_cfg_version": 0,
            "ctx_size": 32768,
            "cache_k": "f16",
            "cache_v": "f16",
            "gpu_layers": 0,
            "idle_unload_min": 10,
            "extra_args": [],
        })
        cfg = zx_config.load_config()

        self.assertEqual(cfg["ctx_size"], 65536)
        self.assertEqual(cfg["cache_k"], "q8_0")
        self.assertEqual(cfg["cache_v"], "q8_0")
        self.assertEqual(cfg["gpu_layers"], 99)
        self.assertEqual(cfg["idle_unload_min"], 30)
        self.assertIn("--n-cpu-moe", cfg["extra_args"])
        self.assertEqual(cfg["_cfg_version"], ZenithX._CFG_VERSION)

    def test_writes_migration_back_to_disk(self):
        self.write_cfg({"_cfg_version": 0, "ctx_size": 32768})
        zx_config.load_config()
        with open(self.cfg_path, "r", encoding="utf-8") as f:
            on_disk = json.load(f)
        self.assertEqual(on_disk["ctx_size"], 65536)
        self.assertEqual(on_disk["_cfg_version"], ZenithX._CFG_VERSION)

    def test_keeps_user_choices(self):
        """用户显式设过的值不是"旧默认"，迁移不能碰。"""
        self.write_cfg({
            "_cfg_version": 0,
            "ctx_size": 16384,
            "idle_unload_min": 45,
            "cache_k": "f16",
        })
        cfg = zx_config.load_config()
        self.assertEqual(cfg["ctx_size"], 16384)
        self.assertEqual(cfg["idle_unload_min"], 45)
        # 但 f16 属于"旧默认"，该迁还是要迁
        self.assertEqual(cfg["cache_k"], "q8_0")

    def test_does_not_rerun_on_current_version(self):
        self.write_cfg({"_cfg_version": ZenithX._CFG_VERSION, "ctx_size": 32768})
        cfg = zx_config.load_config()
        self.assertEqual(cfg["ctx_size"], 32768, "版本已是当前值，不应再次迁移")

    def test_fresh_install_gets_current_version(self):
        cfg = zx_config.load_config()  # 文件不存在
        self.assertEqual(cfg["_cfg_version"], ZenithX._CFG_VERSION)
        self.assertFalse(os.path.exists(self.cfg_path), "全新安装不应凭空写出配置文件")

    def test_broken_json_does_not_crash(self):
        with open(self.cfg_path, "w", encoding="utf-8") as f:
            f.write("{ 这不是 JSON")
        cfg = zx_config.load_config()
        self.assertIn("ui_port", cfg, "配置损坏时应回落到默认值，而不是让应用起不来")


if __name__ == "__main__":
    unittest.main()
