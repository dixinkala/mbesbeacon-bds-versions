"""update_versions.py 的单元测试（标准库 unittest，无第三方依赖）。"""

import importlib.util
import json
import pathlib
import tempfile
import unittest
import urllib.error
from unittest import mock

MODULE_PATH = pathlib.Path(__file__).resolve().parent.parent / "scripts" / "update_versions.py"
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

    def test_missing_preview_clears_after_threshold_but_keeps_history(self):
        seeded = mod.apply_updates(
            self.base,
            {"windows": "1.0.0.1", "linux": "1.0.0.1"},
            {"windows": "1.1.0.1", "linux": "1.1.0.1"},
        )
        current = seeded
        for expected_count in (1, 2):
            current = mod.apply_updates(
                current,
                {"windows": "1.0.0.1", "linux": "1.0.0.1"},
                {"windows": "", "linux": ""},
                clear_missing_preview=True,
            )
            self.assertEqual(current["windows"]["preview"], "1.1.0.1")
            self.assertEqual(current["windows"]["preview_missing_count"], expected_count)
        cleared = mod.apply_updates(
            current,
            {"windows": "1.0.0.1", "linux": "1.0.0.1"},
            {"windows": "", "linux": ""},
            clear_missing_preview=True,
        )
        self.assertEqual(cleared["windows"]["preview"], "")
        self.assertIn("1.1.0.1", cleared["windows"]["preview_versions"])

    def test_preview_return_resets_missing_count(self):
        seeded = mod.apply_updates(
            self.base,
            {"windows": "1.0.0.1", "linux": "1.0.0.1"},
            {"windows": "1.1.0.1", "linux": "1.1.0.1"},
        )
        missed = mod.apply_updates(
            seeded,
            {"windows": "1.0.0.1", "linux": "1.0.0.1"},
            {"windows": "", "linux": ""},
            clear_missing_preview=True,
        )
        back = mod.apply_updates(
            missed,
            {"windows": "1.0.0.1", "linux": "1.0.0.1"},
            {"windows": "1.1.0.1", "linux": "1.1.0.1"},
            clear_missing_preview=True,
        )
        self.assertEqual(back["windows"]["preview_missing_count"], 0)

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
            self.assertEqual(mod.write_current_metadata(manifest, discovered, root=root), 0)

    def test_enrich_current_metadata_from_upstream(self):
        manifest = mod.apply_updates(
            mod.empty_manifest(),
            {"windows": "1.0.0.1", "linux": "1.0.0.1"},
            {"windows": "", "linux": ""},
        )
        discovered = {
            "windows": {"stable_url": "https://x/win.zip", "preview_url": ""},
            "linux": {"stable_url": "https://x/linux.zip", "preview_url": ""},
        }
        upstream = {
            "version": "1.0.0.1",
            "platform": "windows",
            "download_url": "https://x/win.zip",
            "sha1": "a" * 40,
            "size_in_bytes": 123,
        }
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            mod.write_current_metadata(manifest, discovered, root=root)
            with mock.patch.object(mod, "fetch_url", return_value=json.dumps(upstream).encode()):
                self.assertEqual(mod.enrich_current_metadata(manifest, root=root), 1)
            data = json.loads((root / "windows" / "1.0.0.1.json").read_text(encoding="utf-8"))
            self.assertEqual(data["sha1"], "a" * 40)
            linux = json.loads((root / "linux" / "1.0.0.1.json").read_text(encoding="utf-8"))
            linux["sha1"] = "b" * 40
            (root / "linux" / "1.0.0.1.json").write_text(json.dumps(linux), encoding="utf-8")
            # 已有 sha1 时不再请求
            with mock.patch.object(mod, "fetch_url") as fetch:
                self.assertEqual(mod.enrich_current_metadata(manifest, root=root), 0)
            fetch.assert_not_called()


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
