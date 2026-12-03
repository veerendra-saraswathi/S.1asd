"""Version generated documents in a git repository of their own.

Each project's documents live in <store>/<project>/. Publishing writes the files, and
when they differ from the last version commits them and tags the commit
<KIND>-<project>-v<N>. The same output a second time is not a new version. git is
local: nothing is pushed, so it works on a site with no network.
"""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass
from pathlib import Path


class StoreError(Exception):
    pass


@dataclass(frozen=True)
class Published:
    tag: str
    commit: str
    changed: bool


def _git(store: Path, *args: str) -> str:
    done = subprocess.run(["git", "-C", str(store), *args], check=False, capture_output=True, text=True)
    if done.returncode != 0:
        raise StoreError(f"git {' '.join(args)}: {done.stderr.strip() or done.stdout.strip()}")
    return done.stdout.strip()


def publish(store: Path, project: str, kind: str, files: dict[str, str], message: str) -> Published:
    store = Path(store)
    store.mkdir(parents=True, exist_ok=True)
    if not (store / ".git").exists():
        _git(store, "init", "-q", "-b", "main")
    folder = store / project
    folder.mkdir(exist_ok=True)
    for name, text in files.items():
        (folder / name).write_text(text, encoding="utf-8")
    _git(store, "add", "--", *(f"{project}/{name}" for name in files))
    pattern = re.compile(rf"^{re.escape(kind)}-{re.escape(project)}-v(\d+)$")
    versions = sorted(
        int(m.group(1)) for t in _git(store, "tag", "--list").splitlines() if (m := pattern.match(t))
    )
    staged = (
        subprocess.run(["git", "-C", str(store), "diff", "--cached", "--quiet"], check=False).returncode != 0
    )
    if not staged:
        if not versions:
            raise StoreError(f"{store}: {project}'s files are committed but carry no {kind} tag")
        tag = f"{kind}-{project}-v{versions[-1]}"
        return Published(tag, _git(store, "rev-list", "-n", "1", tag), False)
    tag = f"{kind}-{project}-v{(versions[-1] if versions else 0) + 1}"
    _git(store, "commit", "-q", "-m", f"{tag}\n\n{message}")
    _git(store, "tag", tag)
    return Published(tag, _git(store, "rev-parse", "HEAD"), True)
