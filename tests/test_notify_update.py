"""scripts/notify_update.py 的单元测试：指针解析、改动目录收敛、正文与去重。"""

import importlib.util
import json
import pathlib
import unittest

MODULE_PATH = pathlib.Path(__file__).resolve().parent.parent / "scripts" / "notify_update.py"
spec = importlib.util.spec_from_file_location("notify_update", MODULE_PATH)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

SHA = "0123456789abcdef0123456789abcdef01234567"


def manifest(windows=("1.26.71.1", "1.27.0.22"), linux=("1.26.71.1", "1.27.0.22")):
    return {
        "windows": {"stable": windows[0], "preview": windows[1]},
        "linux": {"stable": linux[0], "preview": linux[1]},
    }


class TestLoadPointers(unittest.TestCase):
    def test_reads_four_pointers(self):
        pointers = mod.load_pointers(manifest())
        self.assertEqual(
            pointers,
            {
                "windows.stable": "1.26.71.1",
                "windows.preview": "1.27.0.22",
                "linux.stable": "1.26.71.1",
                "linux.preview": "1.27.0.22",
            },
        )

    def test_missing_platform_falls_back(self):
        pointers = mod.load_pointers({"windows": {"stable": "1.2.3.4"}})
        self.assertEqual(pointers["windows.stable"], "1.2.3.4")
        self.assertEqual(pointers["windows.preview"], "未知")
        self.assertEqual(pointers["linux.stable"], "未知")


class TestChangedDirs(unittest.TestCase):
    def test_collapses_to_manifest_order_and_ignores_other_paths(self):
        paths = [
            "linux_preview/1.27.0.22.json",
            "versions.json",
            "README.md",
            "scripts/notify_update.py",
        ]
        self.assertEqual(mod.changed_dirs(paths), ["versions.json", "linux_preview"])

    def test_empty(self):
        self.assertEqual(mod.changed_dirs([]), [])


class TestBuildBody(unittest.TestCase):
    def test_contains_versions_commit_and_mention(self):
        body = mod.build_body(
            mod.load_pointers(manifest()),
            ["versions.json", "windows"],
            SHA,
            "dixinkala/mbesbeacon-bds-versions",
            "dixinkala",
            "https://github.com/dixinkala/mbesbeacon-bds-versions/actions/runs/1",
        )
        self.assertIn("1.27.0.22", body)
        self.assertIn("1.26.71.1", body)
        self.assertIn("`0123456`", body)
        self.assertIn("https://github.com/dixinkala/mbesbeacon-bds-versions/commit/" + SHA, body)
        self.assertIn("actions/runs/1", body)
        self.assertIn("@dixinkala", body)
        self.assertIn("`versions.json`、`windows`", body)

    def test_without_run_url_and_dirs(self):
        body = mod.build_body(mod.load_pointers(manifest()), [], SHA, "o/r", "o")
        self.assertNotIn("**运行**", body)
        self.assertNotIn("改动：", body)
        self.assertTrue(body.endswith("@o"))


class TestAlreadyNotified(unittest.TestCase):
    def test_detects_previous_comment(self):
        comments = [{"body": "旧内容"}, {"body": "提交 `0123456` 已更新"}]
        self.assertTrue(mod.already_notified(comments, SHA))

    def test_other_commit_is_not_duplicate(self):
        comments = [{"body": "提交 `abcdef0` 已更新"}]
        self.assertFalse(mod.already_notified(comments, SHA))

    def test_unknown_sha_never_skips(self):
        self.assertFalse(mod.already_notified([{"body": "任何内容"}], ""))


class TestCountParents(unittest.TestCase):
    def test_normal_commit(self):
        self.assertEqual(mod.count_parents("abc123 def456"), 1)

    def test_merge_commit(self):
        self.assertEqual(mod.count_parents("abc123 def456 789abc"), 2)

    def test_shallow_or_missing_parent(self):
        self.assertEqual(mod.count_parents("abc123"), 0)

    def test_empty_output(self):
        self.assertEqual(mod.count_parents(""), 0)


class TestManifestPaths(unittest.TestCase):
    def test_manifest_paths_cover_all_dirs(self):
        self.assertEqual(
            mod.MANIFEST_PATHS,
            ("versions.json", "windows", "windows_preview", "linux", "linux_preview"),
        )


if __name__ == "__main__":
    unittest.main()
