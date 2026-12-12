"""scripts/sync_metadata.py 的单元测试。"""

import importlib.util
import json
import pathlib
import tempfile
import unittest

MODULE_PATH = pathlib.Path(__file__).resolve().parent.parent / "scripts" / "sync_metadata.py"
spec = importlib.util.spec_from_file_location("sync_metadata", MODULE_PATH)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


class TestSyncMetadata(unittest.TestCase):
    def _manifest(self):
        return {
            "schema": 2,
            "generated_at": "2026-01-01T00:00:00Z",
            "cdn_root": "https://www.minecraft.net/bedrockdedicatedserver",
            "windows": {"stable": "1.0.0.1", "versions": ["1.0.0.1"]},
            "linux": {"stable": "1.0.0.1", "versions": ["1.0.0.1"]},
        }

    def test_minimal_metadata_uses_preview_path(self):
        meta = mod.minimal_metadata("windows", "1.2.3.4", True)
        self.assertIn("bin-win-preview", meta["download_url"])
        self.assertEqual(meta["type"], "preview")

    def test_sync_writes_minimal_metadata(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            manifest = self._manifest()
            manifest["windows"]["preview_versions"] = ["1.1.0.1"]
            (root / "versions.json").write_text(json.dumps(manifest), encoding="utf-8")
            old_root = mod.ROOT
            old_versions = mod.VERSIONS_FILE
            mod.ROOT = root
            mod.VERSIONS_FILE = root / "versions.json"
            try:
                self.assertEqual(mod.sync(check=False, overwrite=False), 0)
                self.assertTrue((root / "windows" / "1.0.0.1.json").is_file())
                self.assertTrue((root / "windows_preview" / "1.1.0.1.json").is_file())
                self.assertEqual(mod.sync(check=True, overwrite=False), 0)
                (root / "windows_preview" / "1.1.0.1.json").unlink()
                self.assertEqual(mod.sync(check=True, overwrite=False), 1)
            finally:
                mod.ROOT = old_root
                mod.VERSIONS_FILE = old_versions

    def test_check_passes_when_complete(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            (root / "versions.json").write_text(json.dumps(self._manifest()), encoding="utf-8")
            old_root = mod.ROOT
            old_versions = mod.VERSIONS_FILE
            mod.ROOT = root
            mod.VERSIONS_FILE = root / "versions.json"
            try:
                mod.sync(check=False, overwrite=False)
                self.assertEqual(mod.sync(check=True, overwrite=False), 0)
            finally:
                mod.ROOT = old_root
                mod.VERSIONS_FILE = old_versions


    def test_check_rejects_missing_fields(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            (root / "versions.json").write_text(json.dumps(self._manifest()), encoding="utf-8")
            old_root = mod.ROOT
            old_versions = mod.VERSIONS_FILE
            mod.ROOT = root
            mod.VERSIONS_FILE = root / "versions.json"
            try:
                mod.sync(check=False, overwrite=False)
                target = root / "windows" / "1.0.0.1.json"
                target.write_text(json.dumps({"version": "1.0.0.1", "platform": "windows"}), encoding="utf-8")
                self.assertEqual(mod.sync(check=True, overwrite=False), 1)
            finally:
                mod.ROOT = old_root
                mod.VERSIONS_FILE = old_versions


    def test_check_rejects_orphan_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            (root / "versions.json").write_text(json.dumps(self._manifest()), encoding="utf-8")
            old_root = mod.ROOT
            old_versions = mod.VERSIONS_FILE
            mod.ROOT = root
            mod.VERSIONS_FILE = root / "versions.json"
            try:
                mod.sync(check=False, overwrite=False)
                (root / "windows" / "9.9.9.9.json").write_text(
                    json.dumps({"version": "9.9.9.9", "platform": "windows", "download_url": "https://x/y.zip"}),
                    encoding="utf-8",
                )
                self.assertEqual(mod.sync(check=True, overwrite=False), 1)
            finally:
                mod.ROOT = old_root
                mod.VERSIONS_FILE = old_versions


if __name__ == "__main__":
    unittest.main(verbosity=2)
