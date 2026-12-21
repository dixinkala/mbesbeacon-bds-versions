#!/usr/bin/env python3
"""补齐/校验自建清单的 per-version 元数据。

目录结构：

    windows/<version>.json
    windows_preview/<version>.json
    linux/<version>.json
    linux_preview/<version>.json

没有归档来源时只为清单中的当前 stable/preview 生成最小元数据（含下载
地址），历史版本缺失的文件会被报告。--check 不写文件，用于 CI/人工核对。
"""

from __future__ import annotations

import argparse
import json
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
VERSIONS_FILE = ROOT / "versions.json"
PLATFORMS = ("windows", "linux")
CDN_ROOT = "https://www.minecraft.net/bedrockdedicatedserver"
SHA1_RE = re.compile(r"^[0-9a-fA-F]{40}$")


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


def metadata_problems(path: pathlib.Path, platform: str, version: str) -> list[str]:
    """校验单个元数据文件的关键字段；sha1 允许缺失（兼容未回填的历史文件）。"""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return [f"无法读取: {exc}"]
    if not isinstance(data, dict):
        return ["根节点必须是对象"]
    problems = []
    if str(data.get("version") or "") != version:
        problems.append(f"version 应为 {version}")
    if str(data.get("platform") or "") != platform:
        problems.append(f"platform 应为 {platform}")
    url = str(data.get("download_url") or "")
    if not url.startswith("https://"):
        problems.append("download_url 必须是 https 地址")
    sha1 = data.get("sha1")
    if sha1 and not SHA1_RE.match(str(sha1)):
        problems.append("sha1 必须是 40 位十六进制")
    size = data.get("size_in_bytes")
    if size is not None and (not isinstance(size, int) or isinstance(size, bool) or size < 0):
        problems.append("size_in_bytes 必须是非负整数")
    return problems


DERIVED_KEYS = ("version", "platform")
# 只有新生成的文件才写 type；历史文件没有也不补，避免一次 --overwrite 产生
# 800+ 个文件的纯噪声 diff。消费端不读这个字段。
OPTIONAL_KEYS = ("type",)


def merge_minimal(existing: dict, minimal: dict) -> dict:
    """补齐缺失字段，并按清单修正可推导字段，保留已采集的摘要。

    ``version`` / ``platform`` 由目录与清单决定，直接重写；``download_url`` 只在
    缺失或不是 https 时替换为 CDN 模板，避免覆盖手写的可用地址；``sha1`` /
    ``size_in_bytes`` / ``date`` 等字段一律保留；``type`` 属于可选字段，不补。
    """
    merged = dict(existing)
    for key, value in minimal.items():
        if key in OPTIONAL_KEYS and key not in merged:
            continue
        merged.setdefault(key, value)
    for key in DERIVED_KEYS:
        merged[key] = minimal[key]
    if not str(merged.get("download_url") or "").startswith("https://"):
        merged["download_url"] = minimal["download_url"]
    return merged


def sync(check: bool, overwrite: bool, force_minimal: bool = False) -> int:
    overwrite = overwrite or force_minimal  # --force-minimal 隐含 --overwrite
    manifest = load_manifest()
    expected = list(expected_entries(manifest))
    expected_keys = {(metadata_dir(platform, preview), version) for platform, preview, version in expected}
    missing = []
    invalid = []
    extra = []
    written = 0
    for platform, preview, version in expected:
        folder = metadata_dir(platform, preview)
        target = ROOT / folder / f"{version}.json"
        if check:
            if not target.exists():
                missing.append(str(target.relative_to(ROOT)))
            else:
                problems = metadata_problems(target, platform, version)
                if problems:
                    invalid.append((str(target.relative_to(ROOT)), problems))
            continue
        existing = None
        if target.exists():
            if not overwrite:
                continue
            try:
                loaded = json.loads(target.read_text(encoding="utf-8"))
                existing = loaded if isinstance(loaded, dict) else None
            except (OSError, json.JSONDecodeError):
                existing = None  # 坏文件：按缺失处理，重写成最小元数据
        minimal = minimal_metadata(platform, version, preview)
        payload = minimal if force_minimal or existing is None else merge_minimal(existing, minimal)
        if existing == payload:
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
            newline="\n",
        )
        written += 1

    if check:
        for platform in PLATFORMS:
            for preview in (False, True):
                folder = metadata_dir(platform, preview)
                directory = ROOT / folder
                if not directory.is_dir():
                    continue
                for path in sorted(directory.glob("*.json")):
                    if (folder, path.stem) not in expected_keys:
                        extra.append(str(path.relative_to(ROOT)))
        if missing:
            print("缺少元数据文件:", file=sys.stderr)
            for path in missing:
                print(f"  - {path}", file=sys.stderr)
        if invalid:
            print("元数据字段不完整:", file=sys.stderr)
            for path, problems in invalid:
                print(f"  - {path}: {'; '.join(problems)}", file=sys.stderr)
        if extra:
            print("清单外的孤儿元数据文件:", file=sys.stderr)
            for path in extra:
                print(f"  - {path}", file=sys.stderr)
        if missing or invalid or extra:
            return 1
        print("per-version 元数据齐全、字段有效且没有孤儿文件")
        return 0

    print(f"已写入 {written} 个元数据文件")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="同步 per-version 元数据")
    parser.add_argument("--check", action="store_true", help="只检查元数据是否齐全且字段有效")
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="补齐已有文件缺失的字段（保留 sha1/size_in_bytes/date 等已有值）",
    )
    parser.add_argument(
        "--force-minimal",
        action="store_true",
        help="用最小字段整份重写已有文件（会丢掉摘要等字段，慎用）",
    )
    args = parser.parse_args(argv)
    return sync(args.check, args.overwrite or args.force_minimal, args.force_minimal)


if __name__ == "__main__":
    sys.exit(main())
