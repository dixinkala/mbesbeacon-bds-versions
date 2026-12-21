#!/usr/bin/env python3
"""原子写文本文件：先写同目录临时文件，再 os.replace 换上去。

写清单与写 per-version 元数据都必须走这里——中途被打断（Ctrl-C、runner 取消、
磁盘满）时目标文件要么是旧内容、要么是新内容，不会留下半个 JSON。临时文件继承
目标文件原有权限，避免 mkstemp 的 0600 泄漏到 versions.json 之类的共享文件上。
"""

from __future__ import annotations

import os
import pathlib
import tempfile

DEFAULT_MODE = 0o644


def atomic_write_text(path: pathlib.Path | str, text: str) -> None:
    """把 ``text`` 原子写入 ``path``（UTF-8、LF 换行、保留原权限）。"""
    path = pathlib.Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        mode = path.stat().st_mode & 0o777
    except OSError:
        mode = DEFAULT_MODE
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
