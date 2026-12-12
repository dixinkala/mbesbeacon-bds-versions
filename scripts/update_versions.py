#!/usr/bin/env python3
"""维护 BDS 版本清单 versions.json。

数据来源（只用官方接口）：
    https://net-secondary.web.minecraft-services.net/api/v1.0/download/links
返回 4 个 BDS 下载链接（Windows/Linux × 稳定版/预览版），版本号在 URL 里：
    https://www.minecraft.net/bedrockdedicatedserver/bin-win/bedrock-server-1.26.66.1.zip

官方接口只给"当前"稳定版与预览版，不给历史列表，因此本清单是**累积式**的：
首次用已有清单做种子，之后每次运行把新出现的版本并入，历史版本只增不减。

用法：
    python scripts/update_versions.py              # 拉官方接口，并入并写回 versions.json
    python scripts/update_versions.py --dry-run    # 只打印将要发生的变化
    python scripts/update_versions.py --check      # 只校验现有 versions.json
    python scripts/update_versions.py --seed URL   # 用外部清单做一次性种子（http/https/本地路径）

退出码：0 成功（含无变化）；1 校验失败或拉取失败。
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import pathlib
import re
import sys
import tempfile
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

ROOT = pathlib.Path(__file__).resolve().parent.parent
VERSIONS_FILE = ROOT / "versions.json"

LINKS_API = "https://net-secondary.web.minecraft-services.net/api/v1.0/download/links"
CDN_ROOT = "https://www.minecraft.net/bedrockdedicatedserver"
UPSTREAM_RAW = "https://raw.githubusercontent.com/Bedrock-OSS/BDS-Versions/main"
SCHEMA_VERSION = 1
PREVIEW_CLEAR_THRESHOLD = 3
PLATFORMS = ("windows", "linux")

# links API 的 downloadType -> (平台, 是否预览)
LINK_TYPES = {
    "serverBedrockWindows": ("windows", False),
    "serverBedrockLinux": ("linux", False),
    "serverBedrockPreviewWindows": ("windows", True),
    "serverBedrockPreviewLinux": ("linux", True),
}

VERSION_RE = re.compile(r"^(\d+)\.(\d+)\.(\d+)\.(\d+)$")
URL_VERSION_RE = re.compile(r"bedrock-server-(\d+(?:\.\d+){3})\.zip", re.I)
USER_AGENT = "MbesBeacon-BDS-Versions (+https://github.com/dixinkala/mbesbeacon-bds-versions)"
TIMESTAMP_FORMAT = "%Y-%m-%dT%H:%M:%SZ"


class ManifestError(Exception):
    """清单内容不合法或数据源不可用。"""


def version_key(version: str) -> tuple:
    """版本号排序键；不符合四段数字的（beta/rc 等）排在最后。"""
    match = VERSION_RE.match(version)
    if not match:
        return (1, 0, 0, 0, 0, version)
    return (0, *(int(part) for part in match.groups()), version)


def sort_versions(versions) -> list[str]:
    return sorted({str(v) for v in versions if v}, key=version_key)


def now_utc() -> str:
    return datetime.now(timezone.utc).strftime(TIMESTAMP_FORMAT)


def fetch_url(url: str, timeout: int = 20, attempts: int = 3) -> bytes:
    """请求 URL；失败按指数退避重试，429 优先遵守 Retry-After。"""
    last_error = None
    for attempt in range(attempts):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read()
        except urllib.error.HTTPError as exc:
            last_error = exc
            delay = 1.0 * (2**attempt)
            if exc.code == 429:
                retry_after = (exc.headers or {}).get("Retry-After") if exc.headers else None
                with contextlib.suppress(TypeError, ValueError):
                    delay = min(float(retry_after), 30.0)
            if attempt + 1 < attempts:
                time.sleep(delay)
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            last_error = exc
            if attempt + 1 < attempts:
                time.sleep(1.0 * (2**attempt))
    raise ManifestError(f"请求失败 {url}: {last_error}")


def discover_versions() -> dict:
    """从官方 links API 读出当前稳定版/预览版。"""
    payload = json.loads(fetch_url(LINKS_API).decode("utf-8", "ignore"))
    links = (payload.get("result") or {}).get("links") or []
    found: dict[str, dict[str, str]] = {platform: {} for platform in PLATFORMS}
    for link in links:
        kind = link.get("downloadType")
        if kind not in LINK_TYPES:
            continue
        platform, preview = LINK_TYPES[kind]
        match = URL_VERSION_RE.search(link.get("downloadUrl") or "")
        if not match:
            continue
        kind_name = "preview" if preview else "stable"
        found[platform][kind_name] = match.group(1)
        found[platform][f"{kind_name}_url"] = link.get("downloadUrl") or ""
    for platform in PLATFORMS:
        if "stable" not in found[platform]:
            raise ManifestError(f"links API 未返回 {platform} 稳定版下载链接")
        if "preview" not in found[platform]:
            print(f"提示: links API 本次未返回 {platform} 预览版，当前 preview 将被清空", file=sys.stderr)
    return found


def empty_manifest() -> dict:
    return {
        "schema": SCHEMA_VERSION,
        "generated_at": now_utc(),
        "cdn_root": CDN_ROOT,
        **{
            platform: {
                "stable": "",
                "preview": "",
                "preview_missing_count": 0,
                "versions": [],
                "preview_versions": [],
            }
            for platform in PLATFORMS
        },
    }


def load_manifest(path: pathlib.Path = VERSIONS_FILE) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ManifestError(f"找不到 {path}") from exc
    except json.JSONDecodeError as exc:
        raise ManifestError(f"{path} 不是合法 JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise ManifestError("清单根节点必须是对象")
    return data


def apply_updates(
    manifest: dict,
    stable_map: dict,
    preview_map: dict,
    extra: dict | None = None,
    *,
    clear_missing_preview: bool = False,
) -> dict:
    """把 stable/preview 与额外的历史版本列表并入清单（不修改入参）。

    ``clear_missing_preview=True`` 用于官方 links API 的更新：连续
    ``PREVIEW_CLEAR_THRESHOLD`` 次没有返回 preview 时才清空当前 ``preview``
    指针，保留 ``preview_versions`` 历史；单次抖动只累计计数，不清空。
    种子导入保持旧值，避免一次不完整的种子把当前预览版抹掉。
    """
    result = json.loads(json.dumps(manifest))
    result.setdefault("schema", SCHEMA_VERSION)
    result.setdefault("cdn_root", CDN_ROOT)
    extra = extra or {}
    for platform in PLATFORMS:
        info = result.setdefault(platform, {})
        versions = set(info.get("versions") or [])
        previews = set(info.get("preview_versions") or [])
        stable = stable_map.get(platform) or info.get("stable") or ""
        previous_preview = info.get("preview") or ""
        missing_count = int(info.get("preview_missing_count") or 0)
        if clear_missing_preview:
            incoming = preview_map.get(platform) or ""
            if incoming:
                preview = incoming
                missing_count = 0
            elif previous_preview:
                missing_count += 1
                if missing_count >= PREVIEW_CLEAR_THRESHOLD:
                    preview = ""
                else:
                    preview = previous_preview
            else:
                preview = ""
        else:
            preview = preview_map.get(platform) or previous_preview
        info["preview_missing_count"] = missing_count
        if stable:
            versions.add(stable)
        if preview:
            previews.add(preview)
        versions |= set((extra.get(platform) or {}).get("versions") or [])
        previews |= set((extra.get(platform) or {}).get("preview_versions") or [])
        info["stable"] = stable
        info["preview"] = preview
        info["versions"] = sort_versions(versions)
        info["preview_versions"] = sort_versions(previews)
    return result


def diff_manifests(before: dict, after: dict) -> list[str]:
    """返回人类可读的变化列表（用于日志与"是否需要提交"判断）。"""
    changes: list[str] = []
    for platform in PLATFORMS:
        old = before.get(platform) or {}
        new = after.get(platform) or {}
        if old.get("stable") != new.get("stable"):
            changes.append(f"{platform}.stable: {old.get('stable') or '(空)'} -> {new.get('stable')}")
        if old.get("preview") != new.get("preview"):
            changes.append(f"{platform}.preview: {old.get('preview') or '(空)'} -> {new.get('preview')}")
        old_missing = int(old.get("preview_missing_count") or 0)
        new_missing = int(new.get("preview_missing_count") or 0)
        if old_missing != new_missing:
            changes.append(f"{platform}.preview_missing_count: {old_missing} -> {new_missing}")
        added = sorted(set(new.get("versions") or []) - set(old.get("versions") or []), key=version_key)
        if added:
            changes.append(f"{platform}.versions: +{', '.join(added)}")
        added_preview = sorted(
            set(new.get("preview_versions") or []) - set(old.get("preview_versions") or []), key=version_key
        )
        if added_preview:
            changes.append(f"{platform}.preview_versions: +{', '.join(added_preview)}")
    return changes


def validate_manifest(manifest: dict) -> None:
    problems: list[str] = []
    if manifest.get("schema") != SCHEMA_VERSION:
        problems.append(f"schema 应为 {SCHEMA_VERSION}，实际 {manifest.get('schema')!r}")
    if not str(manifest.get("cdn_root") or "").startswith("https://"):
        problems.append("cdn_root 必须是 https 地址")
    generated = manifest.get("generated_at")
    try:
        datetime.strptime(str(generated), TIMESTAMP_FORMAT)
    except (TypeError, ValueError):
        problems.append(f"generated_at 格式应为 {TIMESTAMP_FORMAT}，实际 {generated!r}")
    for platform in PLATFORMS:
        info = manifest.get(platform)
        if not isinstance(info, dict):
            problems.append(f"缺少 {platform} 段")
            continue
        versions = info.get("versions")
        previews = info.get("preview_versions")
        for key, values in (("versions", versions), ("preview_versions", previews)):
            if not isinstance(values, list):
                problems.append(f"{platform}.{key} 必须是数组")
                continue
            bad = [v for v in values if not VERSION_RE.match(str(v))]
            if bad:
                problems.append(f"{platform}.{key} 含非法版本号: {bad[:3]}")
            if len(values) != len(set(values)):
                problems.append(f"{platform}.{key} 有重复项")
            if values != sort_versions(values):
                problems.append(f"{platform}.{key} 未按版本升序排列")
        stable = info.get("stable")
        if not stable:
            problems.append(f"{platform}.stable 为空")
        elif VERSION_RE.match(str(stable)) and stable not in (versions or []):
            problems.append(f"{platform}.stable={stable} 不在 versions 中")
        preview = info.get("preview")
        if preview and VERSION_RE.match(str(preview)) and preview not in (previews or []):
            problems.append(f"{platform}.preview={preview} 不在 preview_versions 中")
        missing_count = info.get("preview_missing_count", 0)
        if not isinstance(missing_count, int) or isinstance(missing_count, bool) or missing_count < 0:
            problems.append(f"{platform}.preview_missing_count 必须是非负整数")
    if problems:
        raise ManifestError("清单校验失败:\n  - " + "\n  - ".join(problems))


def write_manifest(manifest: dict, path: pathlib.Path = VERSIONS_FILE) -> None:
    text = json.dumps(manifest, ensure_ascii=False, indent=2) + "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def metadata_dir(platform: str, preview: bool) -> str:
    return f"{platform}_preview" if preview else platform


def write_current_metadata(manifest: dict, discovered: dict, root: pathlib.Path = ROOT) -> int:
    """为当前 stable/preview 补齐元数据文件；已有文件不覆盖。"""
    written = 0
    for platform in PLATFORMS:
        info = manifest.get(platform) or {}
        for preview, version_key, url_key in (
            (False, "stable", "stable_url"),
            (True, "preview", "preview_url"),
        ):
            version = str(info.get(version_key) or "")
            if not version:
                continue
            target = root / metadata_dir(platform, preview) / f"{version}.json"
            if target.exists():
                continue
            download_url = (discovered.get(platform) or {}).get(url_key) or ""
            if not download_url:
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "version": version,
                "platform": platform,
                "type": "preview" if preview else "stable",
                "download_url": download_url,
            }
            target.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
                newline="\n",
            )
            written += 1
    return written


def enrich_current_metadata(manifest: dict, root: pathlib.Path = ROOT) -> int:
    """为已有最小元数据的当前版本补上游的 sha1/size 等字段。"""
    written = 0
    for platform in PLATFORMS:
        info = manifest.get(platform) or {}
        for preview, version_key in ((False, "stable"), (True, "preview")):
            version = str(info.get(version_key) or "")
            if not version:
                continue
            folder = metadata_dir(platform, preview)
            target = root / folder / f"{version}.json"
            if not target.exists():
                continue
            try:
                local = json.loads(target.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                local = {}
            if local.get("sha1"):
                continue
            try:
                upstream = json.loads(
                    fetch_url(f"{UPSTREAM_RAW}/{folder}/{version}.json", attempts=2).decode("utf-8", "ignore")
                )
            except (ManifestError, json.JSONDecodeError):
                continue
            if (
                isinstance(upstream, dict)
                and str(upstream.get("version") or "") == version
                and str(upstream.get("platform") or "") == platform
                and upstream.get("download_url")
            ):
                target.write_text(
                    json.dumps(upstream, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8",
                    newline="\n",
                )
                written += 1
    return written


def load_seed(source: str) -> dict:
    """读取种子清单：支持 http(s) 与本地路径。"""
    if source.startswith(("http://", "https://")):
        raw = fetch_url(source)
    else:
        raw = pathlib.Path(source).read_bytes()
    data = json.loads(raw.decode("utf-8", "ignore"))
    if not isinstance(data, dict):
        raise ManifestError("种子清单根节点必须是对象")
    return data


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="更新/校验 BDS 版本清单")
    parser.add_argument("--check", action="store_true", help="只校验现有清单，不联网")
    parser.add_argument("--dry-run", action="store_true", help="只打印变化，不写文件")
    parser.add_argument("--seed", metavar="URL_OR_PATH", help="把外部清单并入后再更新（一次性播种）")
    args = parser.parse_args(argv)

    try:
        if args.check:
            validate_manifest(load_manifest())
            print(f"校验通过: {VERSIONS_FILE.name}")
            return 0

        original = load_manifest() if VERSIONS_FILE.exists() else empty_manifest()
        working = original

        if args.seed:
            seed = load_seed(args.seed)
            working = apply_updates(
                working,
                {platform: (seed.get(platform) or {}).get("stable") or "" for platform in PLATFORMS},
                {platform: (seed.get(platform) or {}).get("preview") or "" for platform in PLATFORMS},
                {platform: seed.get(platform) or {} for platform in PLATFORMS},
            )
            print(f"已并入种子: {args.seed}")

        discovered = discover_versions()
        merged = apply_updates(
            working,
            {platform: discovered[platform].get("stable", "") for platform in PLATFORMS},
            {platform: discovered[platform].get("preview", "") for platform in PLATFORMS},
            clear_missing_preview=True,
        )
        validate_manifest(merged)

        changes = diff_manifests(original, merged)
        for line in changes:
            print(f"变化: {line}")
        if not changes:
            if args.dry_run:
                print("无变化（清单已是最新）；--dry-run 未补充元数据")
                return 0
            written = write_current_metadata(merged, discovered)
            enriched = enrich_current_metadata(merged)
            if written or enriched:
                print(f"清单无变化，补充元数据: 新增 {written}，补摘要 {enriched}")
            else:
                print("无变化（清单已是最新）")
            return 0

        merged["generated_at"] = now_utc()
        if args.dry_run:
            print("--dry-run：未写入文件")
            return 0

        write_manifest(merged)
        write_current_metadata(merged, discovered)
        enriched = enrich_current_metadata(merged)
        print(
            f"已写入 {VERSIONS_FILE.name}: "
            + ", ".join(f"{p}={merged[p]['stable']}({len(merged[p]['versions'])})" for p in PLATFORMS)
            + (f"；补摘要 {enriched}" if enriched else "")
        )
        return 0
    except ManifestError as exc:
        print(str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
