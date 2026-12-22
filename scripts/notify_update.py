"""版本清单提交后，向仓库 owner 发 GitHub 通知。

GitHub 已于 2026-10-15 停止发送仓库 push 事件的邮件通知，单纯 Watch 仓库
收不到「清单已更新」的提醒。这里改为：清单提交成功后，在固定的通知 issue
下追加一条评论，并 @ 仓库 owner、保持指派给他——「被 @」和「被指派」都会
写入 GitHub 通知中心并按通知设置发邮件，且不依赖 push 邮件。

去重：已有评论里出现同一提交的短 sha 时跳过，避免重跑刷屏。
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import subprocess
import sys
import urllib.error
import urllib.request

API_ROOT = "https://api.github.com"
USER_AGENT = "mbesbeacon-bds-versions-notify/1.0"
ISSUE_TITLE = "版本清单更新通知（自动）"
NOTIFY_LABEL = "automated"
PLATFORMS = ("windows", "linux")
KINDS = ("stable", "preview")
MANIFEST_PATHS = ("versions.json", "windows", "windows_preview", "linux", "linux_preview")
DEFAULT_REPO = "dixinkala/mbesbeacon-bds-versions"
ROOT = pathlib.Path(__file__).resolve().parent.parent
VERSIONS_FILE = ROOT / "versions.json"


def load_pointers(manifest):
    """取出 windows/linux × stable/preview 四个指针。"""
    pointers = {}
    for platform in PLATFORMS:
        block = manifest.get(platform) or {}
        for kind in KINDS:
            pointers[f"{platform}.{kind}"] = block.get(kind) or "未知"
    return pointers


def changed_dirs(paths):
    """把 git 改动路径收敛成清单顶层目录，顺序稳定。"""
    touched = {str(path).split("/")[0] for path in paths if path}
    return [name for name in MANIFEST_PATHS if name in touched]


def short_sha(sha):
    return (sha or "")[:7] or "unknown"


def build_body(pointers, dirs, sha, repo, owner, run_url=None):
    """拼装 issue 评论正文（Markdown）。"""
    lines = [
        "## 版本清单已更新",
        "",
        "**提交**：[`%s`](https://github.com/%s/commit/%s)" % (short_sha(sha), repo, sha or "HEAD"),
    ]
    if run_url:
        lines.append("**运行**：%s" % run_url)
    lines += [
        "",
        "| 平台 | stable | preview |",
        "| --- | --- | --- |",
    ]
    for platform in PLATFORMS:
        lines.append(
            "| %s | %s | %s |"
            % (
                platform,
                pointers.get("%s.stable" % platform, "未知"),
                pointers.get("%s.preview" % platform, "未知"),
            )
        )
    if dirs:
        lines += ["", "改动：`" + "`、`".join(dirs) + "`"]
    lines += ["", "@%s" % owner]
    return "\n".join(lines)


def already_notified(comments, sha):
    """评论里出现过同一提交的短 sha 就认为已通知过。"""
    marker = short_sha(sha)
    if marker == "unknown":
        return False
    for comment in comments or []:
        if marker in (comment.get("body") or ""):
            return True
    return False


def count_parents(rev_list_output):
    """统计 `git rev-list --parents -n 1` 的父提交数量。

    0 = 浅克隆里父提交不可用（按根提交处理），2+ = 合并提交；两种情况都不该
    拿来做「改动目录」，否则会把整棵树都算成改动。
    """
    return max(len((rev_list_output or "").split()) - 1, 0)


def git_output(args, root=ROOT):
    try:
        done = subprocess.run(
            ["git", *args], cwd=root, capture_output=True, text=True, check=True
        )
    except (OSError, subprocess.CalledProcessError) as exc:
        print("git %s 失败：%s" % (" ".join(args), exc), file=sys.stderr)
        return ""
    return done.stdout.strip()


def api(method, path, token, payload=None, timeout=30):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    request = urllib.request.Request(
        API_ROOT + path,
        data=data,
        method=method,
        headers={
            "Authorization": "Bearer %s" % token,
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": USER_AGENT,
        },
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        raw = response.read()
    return json.loads(raw) if raw else None


def ensure_label(repo, token):
    try:
        api("GET", "/repos/%s/labels/%s" % (repo, NOTIFY_LABEL), token)
    except urllib.error.HTTPError as exc:
        if exc.code != 404:
            raise
        api(
            "POST",
            "/repos/%s/labels" % repo,
            token,
            {"name": NOTIFY_LABEL, "color": "0e8a16", "description": "由 GitHub Actions 自动创建"},
        )


def find_issue(repo, token):
    """找出固定标题的通知 issue；issue 满了要翻页的仓库很少，最多翻 5 页。"""
    for page in range(1, 6):
        issues = api(
            "GET",
            "/repos/%s/issues?state=all&per_page=100&page=%d" % (repo, page),
            token,
        )
        for item in issues or []:
            if "pull_request" in item:
                continue
            if item.get("title") == ISSUE_TITLE:
                return item
        if not issues or len(issues) < 100:
            break
    return None


def upsert_issue(repo, token, owner):
    """找到（必要时创建/重开）通知 issue。"""
    issue = find_issue(repo, token)
    if issue is None:
        ensure_label(repo, token)
        return api(
            "POST",
            "/repos/%s/issues" % repo,
            token,
            {
                "title": ISSUE_TITLE,
                "body": "此 issue 由 GitHub Actions 自动维护：每次版本清单有更新，"
                "会在这里追加一条评论并 @ 仓库 owner，以便收到 GitHub 通知。"
                "可以关闭，下次更新会自动重开。",
                "assignees": [owner],
                "labels": [NOTIFY_LABEL],
            },
        )
    if issue.get("state") == "closed":
        issue = api("PATCH", "/repos/%s/issues/%d" % (repo, issue["number"]), token, {"state": "open"})
    if owner not in [user.get("login") for user in issue.get("assignees") or []]:
        issue = api(
            "PATCH",
            "/repos/%s/issues/%d" % (repo, issue["number"]),
            token,
            {"assignees": [owner]},
        )
    return issue


def main(argv=None):
    parser = argparse.ArgumentParser(description="清单更新后给仓库 owner 发 GitHub 通知")
    parser.add_argument("--commit", default="", help="触发通知的提交 sha，默认取 HEAD")
    parser.add_argument("--run-url", default="", help="Actions 运行链接，可留空")
    parser.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY") or DEFAULT_REPO)
    parser.add_argument("--owner", default="", help="要通知的账号，默认取仓库 owner")
    parser.add_argument("--token", default=os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN") or "")
    parser.add_argument("--force", action="store_true", help="忽略去重，强制发一条")
    parser.add_argument("--dry-run", action="store_true", help="只打印正文，不调用 API")
    args = parser.parse_args(argv)

    manifest = json.loads(VERSIONS_FILE.read_text(encoding="utf-8"))
    pointers = load_pointers(manifest)
    sha = args.commit or git_output(["rev-parse", "HEAD"])
    dirs = []
    if sha and count_parents(git_output(["rev-list", "--parents", "-n", "1", sha])) == 1:
        listing = git_output(["show", "--name-only", "--format=", sha])
        dirs = changed_dirs(listing.splitlines())
    owner = args.owner or args.repo.split("/")[0]
    body = build_body(pointers, dirs, sha, args.repo, owner, args.run_url or None)

    if args.dry_run:
        print(body)
        return 0
    if not args.token:
        print("缺少 GITHUB_TOKEN（或 GH_TOKEN），无法发送通知", file=sys.stderr)
        return 1

    issue = upsert_issue(args.repo, args.token, owner)
    number = issue["number"]
    if not args.force:
        comments = api(
            "GET", "/repos/%s/issues/%d/comments?per_page=100" % (args.repo, number), args.token
        )
        if already_notified(comments, sha):
            print("提交 %s 已通知过，跳过" % short_sha(sha))
            return 0
    api("POST", "/repos/%s/issues/%d/comments" % (args.repo, number), args.token, {"body": body})
    print("已在 issue #%d 发出通知（%s）" % (number, short_sha(sha)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
