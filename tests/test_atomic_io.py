"""scripts/atomic_io.py 的单元测试：原子性、权限继承、临时文件清理。"""

import importlib.util
import os
import pathlib
import tempfile
import unittest
from unittest import mock

MODULE_PATH = pathlib.Path(__file__).resolve().parent.parent / "scripts" / "atomic_io.py"
spec = importlib.util.spec_from_file_location("atomic_io", MODULE_PATH)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


class TestAtomicWriteText(unittest.TestCase):
    def test_writes_content_and_creates_parent(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = pathlib.Path(tmp) / "windows_preview" / "1.2.3.4.json"
            mod.atomic_write_text(target, '{"a": 1}\n')
            self.assertEqual(target.read_text(encoding="utf-8"), '{"a": 1}\n')

    def test_keeps_existing_mode(self):
        if os.name != "posix":
            self.skipTest("文件权限语义仅 POSIX 有效")
        with tempfile.TemporaryDirectory() as tmp:
            target = pathlib.Path(tmp) / "versions.json"
            target.write_text("{}\n", encoding="utf-8")
            target.chmod(0o640)
            mod.atomic_write_text(target, '{"b": 2}\n')
            self.assertEqual(target.stat().st_mode & 0o777, 0o640)

    def test_new_file_is_readable(self):
        if os.name != "posix":
            self.skipTest("文件权限语义仅 POSIX 有效")
        with tempfile.TemporaryDirectory() as tmp:
            target = pathlib.Path(tmp) / "1.0.0.1.json"
            mod.atomic_write_text(target, "{}\n")
            self.assertEqual(target.stat().st_mode & 0o777, 0o644)

    def test_leaves_no_temp_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = pathlib.Path(tmp) / "versions.json"
            mod.atomic_write_text(target, "{}\n")
            leftovers = [p.name for p in pathlib.Path(tmp).iterdir() if p.name != "versions.json"]
            self.assertEqual(leftovers, [])

    def test_original_survives_interrupted_write(self):
        """替换失败时原文件保持不变，且不留下 .tmp。"""
        with tempfile.TemporaryDirectory() as tmp:
            target = pathlib.Path(tmp) / "versions.json"
            target.write_text('{"old": true}\n', encoding="utf-8")
            with mock.patch.object(mod.os, "replace", side_effect=OSError("disk full")):
                with self.assertRaises(OSError):
                    mod.atomic_write_text(target, '{"new": true}\n')
            self.assertEqual(target.read_text(encoding="utf-8"), '{"old": true}\n')
            leftovers = [p.name for p in pathlib.Path(tmp).iterdir() if p.name != "versions.json"]
            self.assertEqual(leftovers, [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
