#!/usr/bin/env python3
"""从官方 CDN 下载缺失摘要的版本，流式计算 sha1 与 size 并回填元数据。

不依赖任何外部清单仓库：下载地址取自每个版本自己的 ``download_url``，
缺失时按官方 CDN 模板生成。文件不会落盘，只保留哈希结果。

用法::

    python scripts/backfill_sha1.py                 # 补全所有缺少 sha1 的文件
    python scripts/backfill_sha1.py --current-only  # 只补当前 stable/preview
    python scripts/backfill_sha1.py --limit 1       # 先试一个
    python scripts/backfill_sha1.py --check         # 只检查是否还有缺失
"""

from __future__ import annotations

import argparse
import hashlib
import json
import pathlib
import random
import sys
import time
import urllib.error
import urllib.request

from atomic_io import atomic_write_text

ROOT = pathlib.Path(__file__).resolve().parent.parent
VERSIONS_FILE = ROOT / "versions.json"
CDN_ROOT = "https://www.minecraft.net/bedrockdedicatedserver"
PLATFORMS = ("windows", "linux")
USER_AGENT = "MbesBeacon-sha1-backfill/1.0"
CHUNK = 1024 * 1024


def metadata_files(root: pathlib.Path | None = None):
    root = root or ROOT
    for platform in PLATFORMS:
        for preview in (False, True):
            folder = f"{platform}_preview" if preview else platform
            directory = root / folder
            if not directory.is_dir():
                continue
            for path in sorted(directory.glob("*.json")):
                yield platform, preview, path


def fallback_url(platform: str, preview: bool, version: str) -> str:
    tag = "win" if platform == "windows" else "linux"
    if preview:
        tag += "-preview"
    return f"{CDN_ROOT}/bin-{tag}/bedrock-server-{version}.zip"


def _download_sha1(url: str, attempts: int = 3, timeout: int = 120) -> tuple[str, int]:
    last_error = None
    for attempt in range(1, attempts + 1):
        digest = hashlib.sha1()
        total = 0
        first = b""
        try:
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                while True:
                    chunk = resp.read(CHUNK)
                    if not chunk:
                        break
                    if not first:
                        first = chunk[:4]
                    digest.update(chunk)
                    total += len(chunk)
            if total < 1024 * 1024:
                raise ValueError(f"文件过小（{total} 字节），可能是错误页")
            if first != b"PK\x03\x04":
                raise ValueError("下载内容不是 ZIP")
            return digest.hexdigest(), total
        except Exception as exc:  # noqa: BLE001 - 网络错误类型较多，统一重试
            last_error = exc
            print(f"    第 {attempt}/{attempts} 次失败: {exc}", file=sys.stderr)
            if attempt < attempts:
                time.sleep(min(2**attempt, 30))
    raise RuntimeError(f"下载失败: {last_error}")


def current_versions(manifest: dict) -> set[tuple[str, str, bool]]:
    current: set[tuple[str, str, bool]] = set()
    for platform in PLATFORMS:
        info = manifest.get(platform) or {}
        for preview, key in ((False, "stable"), (True, "preview")):
            version = str(info.get(key) or "")
            if version:
                current.add((platform, version, preview))
    return current


def verify_sample(count: int) -> int:
    """重新下载少量版本，核对元数据里的 sha1/size 是否与实际包一致。"""
    rows = []
    for platform, preview, path in metadata_files():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        version = str(data.get("version") or path.stem)
        if data.get("sha1") and data.get("size_in_bytes"):
            url = str(data.get("download_url") or fallback_url(platform, preview, version))
            rows.append((platform, version, path, data, url))
    if not rows:
        print("没有可用于抽查的摘要", file=sys.stderr)
        return 1
    sample = random.sample(rows, min(max(1, count), len(rows)))
    mismatches = 0
    download_failures = 0
    for platform, version, path, data, url in sample:
        print(f"抽查 {platform} {version} <- {url}")
        try:
            sha1, size = _download_sha1(url)
        except Exception as exc:  # noqa: BLE001
            print(f"  下载失败: {exc}", file=sys.stderr)
            download_failures += 1
            continue
        if sha1 != data.get("sha1") or size != data.get("size_in_bytes"):
            print(
                f"  不一致: 元数据 sha1={data.get('sha1')} size={data.get('size_in_bytes')}，"
                f"实际 sha1={sha1} size={size}",
                file=sys.stderr,
            )
            mismatches += 1
        else:
            print(f"  一致: sha1={sha1} size={size}")
    print(f"抽查 {len(sample)} 个：不一致 {mismatches} 个，下载失败 {download_failures} 个")
    if mismatches:
        return 1
    if download_failures == len(sample):
        print("所有抽查样本都下载失败：检查网络或官方 CDN 是否可用", file=sys.stderr)
        return 1
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="从官方 CDN 补全 per-version sha1")
    parser.add_argument("--check", action="store_true", help="只统计还缺多少 sha1")
    parser.add_argument("--current-only", action="store_true", help="只处理当前 stable/preview")
    parser.add_argument("--limit", type=int, default=0, help="最多成功补全多少个（0 表示不限）")
    parser.add_argument("--dry-run", action="store_true", help="只列出将下载的地址")
    parser.add_argument("--strict", action="store_true", help="有失败时返回非零")
    parser.add_argument("--verify-sample", type=int, default=0, metavar="N", help="重新下载 N 个版本核对 sha1")
    args = parser.parse_args(argv)

    if args.verify_sample:
        return verify_sample(args.verify_sample)

    manifest = json.loads(VERSIONS_FILE.read_text(encoding="utf-8"))
    current = current_versions(manifest)
    pending = []
    for platform, preview, path in metadata_files():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            print(f"跳过无法读取的文件 {path}: {exc}", file=sys.stderr)
            continue
        version = str(data.get("version") or path.stem)
        if args.current_only and (platform, version, preview) not in current:
            continue
        if data.get("sha1") and data.get("size_in_bytes"):
            continue
        url = str(data.get("download_url") or fallback_url(platform, preview, version))
        pending.append((platform, preview, version, path, data, url))

    if args.check:
        if pending:
            print(f"仍有 {len(pending)} 个文件缺少 sha1/size_in_bytes", file=sys.stderr)
            for platform, _preview, version, path, _data, _url in pending[:20]:
                print(f"  - {path.relative_to(ROOT)} ({platform} {version})", file=sys.stderr)
            return 1
        print("所有 per-version 元数据均含 sha1 与 size_in_bytes")
        return 0

    if args.dry_run:
        for _platform, _preview, _version, path, _data, url in pending:
            print(f"{path.relative_to(ROOT)} <- {url}")
        print(f"待处理 {len(pending)} 个")
        return 0

    done = 0
    failed = []
    for platform, _preview, version, path, data, url in pending:
        if args.limit and done >= args.limit:
            break
        print(f"[{done + 1}/{len(pending)}] {platform} {version} <- {url}")
        try:
            sha1, size = _download_sha1(url)
        except Exception as exc:  # noqa: BLE001
            print(f"    失败: {exc}", file=sys.stderr)
            failed.append((path, str(exc)))
            continue
        data["sha1"] = sha1
        data["size_in_bytes"] = size
        atomic_write_text(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")
        done += 1
        print(f"    sha1={sha1} size={size}")

    print(f"完成 {done} 个，失败 {len(failed)} 个，剩余 {max(0, len(pending) - done - len(failed))} 个")
    if failed:
        for path, reason in failed[:20]:
            print(f"  - {path.relative_to(ROOT)}: {reason}", file=sys.stderr)
        return 1 if args.strict else 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
