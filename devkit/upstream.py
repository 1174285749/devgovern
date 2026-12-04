"""Resolve upstream master references across local clones and CI checkouts."""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

from devkit.config import load_config


class UpstreamError(RuntimeError):
    pass


def _git(root: Path, *args: str, check: bool = False) -> subprocess.CompletedProcess:
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    proc = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, env=env)
    if check and proc.returncode != 0:
        raise UpstreamError(f"git {' '.join(args)} 失败：{proc.stderr.strip()[:200]}")
    return proc


def upstream_candidates(root: Path, *, explicit: str | None = None) -> list[str]:
    """Return strict explicit refs, or canonical/CI/local fallbacks in priority order."""
    if explicit:
        return [explicit]
    cfg = load_config(root)
    master = cfg.string("project.master_ref", "master") or "master"
    candidates = [cfg.string("project.remote_ref")]
    remotes = _git(root, "remote", check=False).stdout.splitlines()
    if remotes:
        candidates.append(f"{remotes[0]}/{master}")
    candidates.extend([master, "master"])
    return list(dict.fromkeys(item for item in candidates if item))


def merge_base_upstream(root: Path, *, explicit: str | None = None) -> tuple[str, str]:
    """Return ``(merge-base sha, ref used)`` or fail closed with all candidates in the error."""
    candidates = upstream_candidates(root, explicit=explicit)
    for candidate in candidates:
        proc = _git(root, "merge-base", "HEAD", candidate, check=False)
        if proc.returncode == 0 and proc.stdout.strip():
            return proc.stdout.strip(), candidate
    raise UpstreamError(
        f"无法确定 HEAD 与上游分支的 merge-base（尝试过：{', '.join(candidates) or '无'}；浅克隆或缺少 master？）"
    )
