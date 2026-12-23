"""Formatters, config persistence and the entry point."""

import importlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from src.config import config_manager
from src.config.defaults import CONFIG_DEFAULTS
from src.utils.formatters import format_eta, format_speed


class FormatterTests(unittest.TestCase):
    def test_speed(self):
        self.assertEqual(format_speed(0), "")
        self.assertEqual(format_speed(512), "512 B/s")
        self.assertEqual(format_speed(1536), "1.5 KB/s")
        self.assertEqual(format_speed(20 * 1024 ** 2), "20.0 MB/s")

    def test_eta(self):
        self.assertEqual(format_eta(0), "")
        self.assertEqual(format_eta(45), "approx. 45s")
        self.assertEqual(format_eta(86), "approx. 1m26s")
        self.assertEqual(format_eta(3720), "approx. 1h02m")


class ConfigTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "config.json"
        patcher = mock.patch.object(config_manager, "_CONFIG_PATH", self.path)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_defaults_when_no_file(self):
        self.assertEqual(config_manager.ConfigManager().all, CONFIG_DEFAULTS)

    def test_set_persists_and_leaves_no_temp_file(self):
        config_manager.ConfigManager().set("max_concurrent_downloads", 3)
        self.assertEqual(json.loads(self.path.read_text())["max_concurrent_downloads"], 3)
        self.assertEqual([p.name for p in self.path.parent.iterdir()], ["config.json"])
        self.assertEqual(config_manager.ConfigManager().get("max_concurrent_downloads"), 3)

    def test_stored_values_override_defaults_and_new_keys_appear(self):
        self.path.write_text(json.dumps({"theme_mode": "light"}))
        cfg = config_manager.ConfigManager()
        self.assertEqual(cfg.get("theme_mode"), "light")
        self.assertEqual(cfg.get("roku_max_fps"), CONFIG_DEFAULTS["roku_max_fps"])

    def test_corrupt_file_falls_back_to_defaults(self):
        self.path.write_text("{not json")
        self.assertEqual(config_manager.ConfigManager().all, CONFIG_DEFAULTS)


class EntryPointTests(unittest.TestCase):
    def test_importing_main_does_not_start_the_app(self):
        with mock.patch("PySide6.QtWidgets.QApplication.exec") as mainloop:
            module = importlib.import_module("src.main")
        mainloop.assert_not_called()
        self.assertTrue(callable(module.main))


if __name__ == "__main__":
    unittest.main()
