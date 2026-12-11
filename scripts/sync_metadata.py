#!/usr/bin/env python3
"""补齐/校验自建清单的 per-version 元数据。

目录与 Bedrock-OSS/BDS-Versions 保持同构：

    windows/<version>.json
    windows_preview/<version>.json
    linux/<version>.json
    linux_preview/<version>.json

一次性回填可从上游仓库克隆后运行：

    python scripts/sync_metadata.py --source ../BDS-Versions

没有 --source 时只为清单中的当前 stable/preview 生成最小元数据（含下载
地址），历史版本缺失的文件会被报告。--check 不写文件，用于 CI/人工核对。
"""

from __future__ import annotations

import argparse
import json
import pathlib
import shutil
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
VERSIONS_FILE = ROOT / "versions.json"
PLATFORMS = ("windows", "linux")
CDN_ROOT = "https://www.minecraft.net/bedrockdedicatedserver"


def metadata_dir(platform: str, preview: bool) -> str:
    return f"{platform}_preview" if preview else platform


def load_manifest(path: pathlib.Path | None = None) -> dict:
    path = path or VERSIONS_FILE
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise SystemExit(f"{path} 根节点必须是对象")
    return data


def expected_entries(manifest: dict):
    for platform in PLATFORMS:
        info = manifest.get(platform) or {}
        for preview, key in ((False, "versions"), (True, "preview_versions")):
            for version in info.get(key) or []:
                yield platform, preview, str(version)


def minimal_metadata(platform: str, version: str, preview: bool) -> dict:
    tag = "win" if platform == "windows" else "linux"
    if preview:
        tag += "-preview"
    download_url = f"{CDN_ROOT}/bin-{tag}/bedrock-server-{version}.zip"
    return {
        "version": version,
        "platform": platform,
        "type": "preview" if preview else "stable",
        "download_url": download_url,
    }


def sync(source: pathlib.Path | None, check: bool, overwrite: bool) -> int:
    manifest = load_manifest()
    missing = []
    written = 0
    for platform, preview, version in expected_entries(manifest):
        folder = metadata_dir(platform, preview)
        target = ROOT / folder / f"{version}.json"
        if check:
            if not target.exists():
                missing.append(str(target.relative_to(ROOT)))
            continue
        if target.exists() and not overwrite:
            continue
        source_file = source / folder / f"{version}.json" if source else None
        target.parent.mkdir(parents=True, exist_ok=True)
        if source_file and source_file.is_file():
            shutil.copyfile(source_file, target)
        else:
            target.write_text(
                json.dumps(minimal_metadata(platform, version, preview), ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
                newline="\n",
            )
        written += 1

    if check:
        if missing:
            print("缺少元数据文件:", file=sys.stderr)
            for path in missing:
                print(f"  - {path}", file=sys.stderr)
            return 1
        print("per-version 元数据齐全")
        return 0

    print(f"已写入 {written} 个元数据文件")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="同步 per-version 元数据")
    parser.add_argument("--source", type=pathlib.Path, help="上游仓库根目录（含 windows/linux 等目录）")
    parser.add_argument("--check", action="store_true", help="只检查元数据是否齐全")
    parser.add_argument("--overwrite", action="store_true", help="覆盖已有文件")
    args = parser.parse_args(argv)
    return sync(args.source, args.check, args.overwrite)


if __name__ == "__main__":
    sys.exit(main())
