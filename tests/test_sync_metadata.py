"""scripts/sync_metadata.py 的单元测试。"""

import contextlib
import importlib.util
import sys
import io
import json
import pathlib
import tempfile
import unittest

MODULE_PATH = pathlib.Path(__file__).resolve().parent.parent / "scripts" / "sync_metadata.py"
sys.path.insert(0, str(MODULE_PATH.parent))  # 让脚本能 import 同目录的 atomic_io
spec = importlib.util.spec_from_file_location("sync_metadata", MODULE_PATH)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


class TestSyncMetadata(unittest.TestCase):
    @contextlib.contextmanager
    def _rooted_at(self, root):
        old_root, old_versions = mod.ROOT, mod.VERSIONS_FILE
        mod.ROOT = root
        mod.VERSIONS_FILE = root / "versions.json"
        try:
            yield
        finally:
            mod.ROOT = old_root
            mod.VERSIONS_FILE = old_versions

    def _written(self, **kwargs) -> int:
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            self.assertEqual(mod.sync(**kwargs), 0)
        for line in buf.getvalue().splitlines():
            if line.startswith("已写入 "):
                return int(line.split()[1])
        self.fail(f"未找到写入计数: {buf.getvalue()!r}")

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
        # stable / preview 由目录表达，文件里不再写 type
        self.assertEqual(set(meta), {"version", "platform", "download_url"})

    def test_merge_minimal_keeps_existing_type_but_never_adds_it(self):
        with_type = mod.merge_minimal({"type": "stable"}, mod.minimal_metadata("windows", "1.0.0.1", False))
        self.assertEqual(with_type["type"], "stable")  # 历史残留保持原样，不主动删除
        without_type = mod.merge_minimal({}, mod.minimal_metadata("windows", "1.0.0.1", False))
        self.assertNotIn("type", without_type)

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


    def test_overwrite_keeps_summary_and_repairs_derived_fields(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            (root / "versions.json").write_text(json.dumps(self._manifest()), encoding="utf-8")
            with self._rooted_at(root):
                mod.sync(check=False, overwrite=False)
                for platform in ("windows", "linux"):
                    target = root / platform / "1.0.0.1.json"
                    target.write_text(
                        json.dumps(
                            {
                                "version": "9.9.9.9",          # 与目录不符
                                "platform": "linux",           # 平台错
                                "download_url": "http://old/1.0.0.1.zip",  # 非 https
                                "sha1": "a" * 40,
                                "size_in_bytes": 123,
                                "date": "2026-01-01",
                            }
                        ),
                        encoding="utf-8",
                    )
                self.assertEqual(mod.sync(check=True, overwrite=False), 1)

                self.assertEqual(self._written(check=False, overwrite=True), 2)
                for platform in ("windows", "linux"):
                    data = json.loads((root / platform / "1.0.0.1.json").read_text(encoding="utf-8"))
                    self.assertEqual(data["version"], "1.0.0.1")
                    self.assertEqual(data["platform"], platform)
                    self.assertNotIn("type", data)  # 目录已表达 stable/preview，不写冗余字段
                    self.assertEqual(data["sha1"], "a" * 40)         # 摘要保留
                    self.assertEqual(data["size_in_bytes"], 123)
                    self.assertEqual(data["date"], "2026-01-01")
                    self.assertIn("bedrock-server-1.0.0.1.zip", data["download_url"])
                    self.assertTrue(data["download_url"].startswith("https://"))
                self.assertEqual(mod.sync(check=True, overwrite=False), 0)

    def test_overwrite_is_noop_when_nothing_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            (root / "versions.json").write_text(json.dumps(self._manifest()), encoding="utf-8")
            with self._rooted_at(root):
                self.assertEqual(self._written(check=False, overwrite=False), 2)
                self.assertEqual(self._written(check=False, overwrite=True), 0)

    def test_force_minimal_drops_summary(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            (root / "versions.json").write_text(json.dumps(self._manifest()), encoding="utf-8")
            with self._rooted_at(root):
                mod.sync(check=False, overwrite=False)
                target = root / "windows" / "1.0.0.1.json"
                data = json.loads(target.read_text(encoding="utf-8"))
                data.update({"sha1": "a" * 40, "size_in_bytes": 123})
                target.write_text(json.dumps(data), encoding="utf-8")

                self.assertEqual(self._written(check=False, overwrite=False, force_minimal=True), 1)
                trimmed = json.loads(target.read_text(encoding="utf-8"))
                self.assertEqual(set(trimmed), {"version", "platform", "download_url"})


if __name__ == "__main__":
    unittest.main(verbosity=2)
