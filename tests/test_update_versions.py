"""update_versions.py 的单元测试（标准库 unittest，无第三方依赖）。"""

import contextlib
import importlib.util
import sys
import io
import json
import os
import pathlib
import tempfile
import unittest
import urllib.error
from datetime import datetime, timedelta, timezone
from unittest import mock

MODULE_PATH = pathlib.Path(__file__).resolve().parent.parent / "scripts" / "update_versions.py"
sys.path.insert(0, str(MODULE_PATH.parent))  # 让脚本能 import 同目录的 atomic_io
spec = importlib.util.spec_from_file_location("update_versions", MODULE_PATH)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


class TestVersionOrdering(unittest.TestCase):
    def test_numeric_not_lexical(self):
        versions = ["1.21.80.3", "1.21.80.20", "1.21.100.6", "1.9.0.15"]
        self.assertEqual(
            mod.sort_versions(versions),
            ["1.9.0.15", "1.21.80.3", "1.21.80.20", "1.21.100.6"],
        )

    def test_non_numeric_versions_go_last(self):
        self.assertEqual(mod.sort_versions(["1.2.3.4", "beta", "1.2.3.5"]), ["1.2.3.4", "1.2.3.5", "beta"])

    def test_deduplicates(self):
        self.assertEqual(mod.sort_versions(["1.0.0.1", "1.0.0.1"]), ["1.0.0.1"])


class TestApplyUpdates(unittest.TestCase):
    def setUp(self):
        self.base = mod.empty_manifest()

    def test_adds_new_stable_and_preview(self):
        result = mod.apply_updates(
            self.base, {"windows": "1.2.3.4", "linux": "1.2.3.4"}, {"windows": "1.2.5.1", "linux": "1.2.5.1"}
        )
        self.assertEqual(result["windows"]["stable"], "1.2.3.4")
        self.assertIn("1.2.3.4", result["windows"]["versions"])
        self.assertIn("1.2.5.1", result["windows"]["preview_versions"])

    def test_keeps_history(self):
        seeded = mod.apply_updates(self.base, {"windows": "1.0.0.1", "linux": "1.0.0.1"}, {})
        newer = mod.apply_updates(seeded, {"windows": "1.0.0.2", "linux": "1.0.0.2"}, {})
        self.assertEqual(newer["windows"]["versions"], ["1.0.0.1", "1.0.0.2"])

    def test_does_not_mutate_input(self):
        mod.apply_updates(self.base, {"windows": "1.0.0.1", "linux": "1.0.0.1"}, {})
        self.assertEqual(self.base["windows"]["versions"], [])

    def test_missing_preview_clears_after_window_but_keeps_history(self):
        seeded = mod.apply_updates(
            self.base,
            {"windows": "1.0.0.1", "linux": "1.0.0.1"},
            {"windows": "1.1.0.1", "linux": "1.1.0.1"},
        )
        start = datetime(2026, 1, 1, tzinfo=timezone.utc)
        first = mod.apply_updates(
            seeded,
            {"windows": "1.0.0.1", "linux": "1.0.0.1"},
            {"windows": "", "linux": ""},
            clear_missing_preview=True,
            now=start,
        )
        self.assertEqual(first["windows"]["preview"], "1.1.0.1")
        self.assertTrue(first["windows"]["preview_missing_since"])
        still = mod.apply_updates(
            first,
            {"windows": "1.0.0.1", "linux": "1.0.0.1"},
            {"windows": "", "linux": ""},
            clear_missing_preview=True,
            now=start + timedelta(hours=1),
        )
        self.assertEqual(still["windows"]["preview"], "1.1.0.1")
        self.assertEqual(still["windows"]["preview_missing_since"], first["windows"]["preview_missing_since"])
        cleared = mod.apply_updates(
            still,
            {"windows": "1.0.0.1", "linux": "1.0.0.1"},
            {"windows": "", "linux": ""},
            clear_missing_preview=True,
            now=start + timedelta(hours=4),
        )
        self.assertEqual(cleared["windows"]["preview"], "")
        self.assertEqual(cleared["windows"]["preview_missing_since"], "")
        self.assertIn("1.1.0.1", cleared["windows"]["preview_versions"])

    def test_preview_return_resets_missing_since(self):
        seeded = mod.apply_updates(
            self.base,
            {"windows": "1.0.0.1", "linux": "1.0.0.1"},
            {"windows": "1.1.0.1", "linux": "1.1.0.1"},
        )
        start = datetime(2026, 1, 1, tzinfo=timezone.utc)
        missed = mod.apply_updates(
            seeded,
            {"windows": "1.0.0.1", "linux": "1.0.0.1"},
            {"windows": "", "linux": ""},
            clear_missing_preview=True,
            now=start,
        )
        back = mod.apply_updates(
            missed,
            {"windows": "1.0.0.1", "linux": "1.0.0.1"},
            {"windows": "1.1.0.1", "linux": "1.1.0.1"},
            clear_missing_preview=True,
            now=start + timedelta(minutes=30),
        )
        self.assertEqual(back["windows"]["preview_missing_since"], "")

    def test_seed_keeps_existing_preview_when_missing(self):
        seeded = mod.apply_updates(
            self.base,
            {"windows": "1.0.0.1", "linux": "1.0.0.1"},
            {"windows": "1.1.0.1", "linux": "1.1.0.1"},
        )
        seeded_again = mod.apply_updates(seeded, {"windows": "1.0.0.2", "linux": "1.0.0.2"}, {})
        self.assertEqual(seeded_again["windows"]["preview"], "1.1.0.1")

    def test_diff_reports_changes(self):
        after = mod.apply_updates(self.base, {"windows": "1.0.0.1", "linux": "1.0.0.1"}, {})
        changes = mod.diff_manifests(self.base, after)
        self.assertTrue(any("versions: +1.0.0.1" in c for c in changes))
        self.assertEqual(mod.diff_manifests(after, after), [])


class TestValidation(unittest.TestCase):
    def test_valid_manifest_passes(self):
        manifest = mod.apply_updates(
            mod.empty_manifest(), {"windows": "1.0.0.1", "linux": "1.0.0.1"}, {"windows": "1.1.0.1", "linux": ""}
        )
        mod.validate_manifest(manifest)  # 不抛异常即通过

    def test_old_schema_rejected(self):
        manifest = mod.apply_updates(
            mod.empty_manifest(), {"windows": "1.0.0.1", "linux": "1.0.0.1"}, {"windows": "", "linux": ""}
        )
        manifest["schema"] = 1
        with self.assertRaisesRegex(mod.ManifestError, "schema 应为 2"):
            mod.validate_manifest(manifest)

    def test_unsorted_versions_rejected(self):
        manifest = mod.apply_updates(mod.empty_manifest(), {"windows": "1.0.0.1", "linux": "1.0.0.1"}, {})
        manifest["windows"]["versions"] = ["1.0.0.1", "0.0.0.1"]
        with self.assertRaises(mod.ManifestError):
            mod.validate_manifest(manifest)

    def test_stable_must_be_listed(self):
        manifest = mod.apply_updates(mod.empty_manifest(), {"windows": "1.0.0.1", "linux": "1.0.0.1"}, {})
        manifest["windows"]["versions"] = []
        with self.assertRaises(mod.ManifestError):
            mod.validate_manifest(manifest)

    def test_bad_timestamp_rejected(self):
        manifest = mod.apply_updates(mod.empty_manifest(), {"windows": "1.0.0.1", "linux": "1.0.0.1"}, {})
        manifest["generated_at"] = "2026-11-27 12:00:00"
        with self.assertRaises(mod.ManifestError):
            mod.validate_manifest(manifest)


class TestWriteLoad(unittest.TestCase):
    def test_roundtrip(self):
        manifest = mod.apply_updates(mod.empty_manifest(), {"windows": "1.0.0.1", "linux": "1.0.0.1"}, {})
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / "versions.json"
            mod.write_manifest(manifest, path)
            loaded = mod.load_manifest(path)
            self.assertEqual(loaded["windows"]["versions"], ["1.0.0.1"])
            raw = path.read_text(encoding="utf-8")
            self.assertTrue(raw.endswith("\n"))
            json.loads(raw)

    def test_writes_current_metadata_only_when_missing(self):
        manifest = mod.apply_updates(
            mod.empty_manifest(),
            {"windows": "1.0.0.1", "linux": "1.0.0.1"},
            {"windows": "1.1.0.1", "linux": "1.1.0.1"},
        )
        discovered = {
            "windows": {"stable_url": "https://x/win.zip", "preview_url": "https://x/win-preview.zip"},
            "linux": {"stable_url": "https://x/linux.zip", "preview_url": "https://x/linux-preview.zip"},
        }
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            self.assertEqual(mod.write_current_metadata(manifest, discovered, root=root), 4)
            self.assertTrue((root / "windows" / "1.0.0.1.json").is_file())
            self.assertTrue((root / "windows_preview" / "1.1.0.1.json").is_file())
            # 与 sync_metadata 生成的最小元数据保持同一字段集（不含 type）
            for path in (
                root / "windows" / "1.0.0.1.json",
                root / "windows_preview" / "1.1.0.1.json",
                root / "linux" / "1.0.0.1.json",
                root / "linux_preview" / "1.1.0.1.json",
            ):
                payload = json.loads(path.read_text(encoding="utf-8"))
                self.assertEqual(set(payload), {"version", "platform", "download_url"})
            self.assertEqual(mod.write_current_metadata(manifest, discovered, root=root), 0)



    @unittest.skipIf(os.name != "posix", "文件权限语义仅 POSIX 有效")
    def test_write_manifest_keeps_file_mode(self):
        manifest = mod.apply_updates(mod.empty_manifest(), {"windows": "1.0.0.1", "linux": "1.0.0.1"}, {})
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / "versions.json"
            path.write_text("{}\n", encoding="utf-8")
            path.chmod(0o644)
            mod.write_manifest(manifest, path)
            self.assertEqual(path.stat().st_mode & 0o777, 0o644)
            self.assertEqual(mod.load_manifest(path)["windows"]["versions"], ["1.0.0.1"])

    def test_write_manifest_defaults_to_readable_mode(self):
        manifest = mod.apply_updates(mod.empty_manifest(), {"windows": "1.0.0.1", "linux": "1.0.0.1"}, {})
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / "versions.json"
            mod.write_manifest(manifest, path)
            if os.name == "posix":
                self.assertEqual(path.stat().st_mode & 0o777, 0o644)


class TestDiscoverVersions(unittest.TestCase):
    LINKS = [
        {"downloadType": "serverBedrockWindows", "downloadUrl": "https://cdn/bin-win/bedrock-server-1.21.80.3.zip"},
        {"downloadType": "serverBedrockLinux", "downloadUrl": "https://cdn/bin-linux/bedrock-server-1.21.80.3.zip"},
        {
            "downloadType": "serverBedrockPreviewWindows",
            "downloadUrl": "https://cdn/bin-win-preview/bedrock-server-1.22.0.1.zip",
        },
        {
            "downloadType": "serverBedrockPreviewLinux",
            "downloadUrl": "https://cdn/bin-linux-preview/bedrock-server-1.22.0.1.zip",
        },
    ]

    def _discover(self, links):
        payload = json.dumps({"result": {"links": links}}).encode("utf-8")
        with (
            mock.patch.object(mod, "fetch_url", return_value=payload),
            contextlib.redirect_stderr(io.StringIO()) as stderr,
        ):
            found = mod.discover_versions()
        return found, stderr.getvalue()

    def test_parses_all_four_link_types(self):
        found, _ = self._discover(self.LINKS)
        for platform in mod.PLATFORMS:
            self.assertEqual(found[platform]["stable"], "1.21.80.3")
            self.assertEqual(found[platform]["preview"], "1.22.0.1")
            self.assertTrue(found[platform]["stable_url"].endswith("bedrock-server-1.21.80.3.zip"))
            self.assertIn("preview", found[platform]["preview_url"])

    def test_unknown_download_type_ignored(self):
        links = self.LINKS + [
            {"downloadType": "serverBedrockJava", "downloadUrl": "https://cdn/java/bedrock-server-9.9.9.9.zip"}
        ]
        found, _ = self._discover(links)
        self.assertEqual(found["windows"]["stable"], "1.21.80.3")
        self.assertEqual(found["linux"]["preview"], "1.22.0.1")

    def test_stable_url_without_version_raises(self):
        links = [
            {"downloadType": "serverBedrockWindows", "downloadUrl": "https://cdn/bin-win/latest.zip"},
            self.LINKS[1],
            self.LINKS[2],
            self.LINKS[3],
        ]
        with self.assertRaisesRegex(mod.ManifestError, "windows 稳定版"):
            self._discover(links)

    def test_missing_preview_only_warns(self):
        found, stderr = self._discover(self.LINKS[:2])
        self.assertEqual(found["windows"]["stable"], "1.21.80.3")
        self.assertNotIn("preview", found["windows"])
        self.assertNotIn("preview_url", found["linux"])
        self.assertIn("预览版", stderr)
        self.assertIn("保留当前 preview", stderr)

    def test_empty_payload_raises_manifest_error(self):
        with mock.patch.object(mod, "fetch_url", return_value=b"{}"), contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(mod.ManifestError):
                mod.discover_versions()


class TestFetchRetry(unittest.TestCase):
    def test_retries_with_backoff_then_succeeds(self):
        class _Resp:
            def read(self):
                return b"{}"

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        with (
            mock.patch.object(mod.urllib.request, "urlopen", side_effect=[urllib.error.URLError("x"), _Resp()]),
            mock.patch.object(mod.time, "sleep") as sleep,
        ):
            self.assertEqual(mod.fetch_url("https://example.invalid"), b"{}")
        sleep.assert_called_once_with(1.0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
