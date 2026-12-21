"""scripts/backfill_sha1.py 的单元测试。"""

import importlib.util
import sys
import json
import pathlib
import tempfile
import unittest
from unittest import mock

MODULE_PATH = pathlib.Path(__file__).resolve().parent.parent / "scripts" / "backfill_sha1.py"
sys.path.insert(0, str(MODULE_PATH.parent))  # 让脚本能 import 同目录的 atomic_io
spec = importlib.util.spec_from_file_location("backfill_sha1", MODULE_PATH)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


class TestBackfillSha1(unittest.TestCase):
    def _root(self, tmp):
        root = pathlib.Path(tmp)
        (root / "windows").mkdir()
        (root / "linux").mkdir()
        manifest = {
            "windows": {"stable": "1.0.0.1", "versions": ["1.0.0.1"]},
            "linux": {"stable": "1.0.0.1", "versions": ["1.0.0.1"]},
        }
        (root / "versions.json").write_text(json.dumps(manifest), encoding="utf-8")
        for platform in ("windows", "linux"):
            (root / platform / "1.0.0.1.json").write_text(
                json.dumps(
                    {
                        "version": "1.0.0.1",
                        "platform": platform,
                        "download_url": f"https://cdn/{platform}.zip",
                    }
                ),
                encoding="utf-8",
            )
        return root

    def test_fills_missing_sha1(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._root(tmp)
            with (
                mock.patch.object(mod, "ROOT", root),
                mock.patch.object(mod, "VERSIONS_FILE", root / "versions.json"),
                mock.patch.object(mod, "_download_sha1", return_value=("a" * 40, 12345)),
            ):
                self.assertEqual(mod.main([]), 0)
            data = json.loads((root / "windows" / "1.0.0.1.json").read_text(encoding="utf-8"))
            self.assertEqual(data["sha1"], "a" * 40)
            self.assertEqual(data["size_in_bytes"], 12345)
            with mock.patch.object(mod, "ROOT", root), mock.patch.object(mod, "VERSIONS_FILE", root / "versions.json"):
                self.assertEqual(mod.main(["--check"]), 0)

    def test_check_reports_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._root(tmp)
            with mock.patch.object(mod, "ROOT", root), mock.patch.object(mod, "VERSIONS_FILE", root / "versions.json"):
                self.assertEqual(mod.main(["--check"]), 1)

    def test_current_only_skips_history(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._root(tmp)
            history = root / "windows" / "9.9.9.9.json"
            history.write_text(
                json.dumps({"version": "9.9.9.9", "platform": "windows", "download_url": "https://cdn/old.zip"}),
                encoding="utf-8",
            )
            with (
                mock.patch.object(mod, "ROOT", root),
                mock.patch.object(mod, "VERSIONS_FILE", root / "versions.json"),
                mock.patch.object(mod, "_download_sha1", return_value=("b" * 40, 999)),
            ):
                self.assertEqual(mod.main(["--current-only"]), 0)
            self.assertNotIn("sha1", json.loads(history.read_text(encoding="utf-8")))

    def test_failure_is_recorded(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._root(tmp)
            with (
                mock.patch.object(mod, "ROOT", root),
                mock.patch.object(mod, "VERSIONS_FILE", root / "versions.json"),
                mock.patch.object(mod, "_download_sha1", side_effect=RuntimeError("boom")),
            ):
                self.assertEqual(mod.main(["--strict"]), 1)
            self.assertNotIn("sha1", json.loads((root / "windows" / "1.0.0.1.json").read_text(encoding="utf-8")))

    def _with_summary(self, root):
        for platform in ("windows", "linux"):
            path = root / platform / "1.0.0.1.json"
            data = json.loads(path.read_text(encoding="utf-8"))
            data.update({"sha1": "a" * 40, "size_in_bytes": 12345})
            path.write_text(json.dumps(data), encoding="utf-8")

    def test_verify_sample_matches_and_rejects(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._root(tmp)
            self._with_summary(root)
            with (
                mock.patch.object(mod, "ROOT", root),
                mock.patch.object(mod, "VERSIONS_FILE", root / "versions.json"),
                mock.patch.object(mod, "_download_sha1", return_value=("a" * 40, 12345)),
            ):
                self.assertEqual(mod.main(["--verify-sample", "1"]), 0)
            with (
                mock.patch.object(mod, "ROOT", root),
                mock.patch.object(mod, "VERSIONS_FILE", root / "versions.json"),
                mock.patch.object(mod, "_download_sha1", return_value=("b" * 40, 12345)),
            ):
                self.assertEqual(mod.main(["--verify-sample", "1"]), 1)

    def test_verify_sample_tolerates_partial_download_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._root(tmp)
            self._with_summary(root)
            with (
                mock.patch.object(mod, "ROOT", root),
                mock.patch.object(mod, "VERSIONS_FILE", root / "versions.json"),
                mock.patch.object(
                    mod, "_download_sha1", side_effect=[RuntimeError("503"), ("a" * 40, 12345)]
                ),
            ):
                self.assertEqual(mod.main(["--verify-sample", "2"]), 0)

    def test_verify_sample_fails_when_every_download_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._root(tmp)
            self._with_summary(root)
            with (
                mock.patch.object(mod, "ROOT", root),
                mock.patch.object(mod, "VERSIONS_FILE", root / "versions.json"),
                mock.patch.object(mod, "_download_sha1", side_effect=RuntimeError("503")),
            ):
                self.assertEqual(mod.main(["--verify-sample", "2"]), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
