"""A project: its sources, what people wrote about it, and the template its documents follow.

[project]
id = "telemetry-gateway"
name = "Telemetry Gateway"
scope = "..."                   # written by a person: the model never writes it
software_prefix = "SW"          # SYS-TLM-001 is allocated to SW-TLM-001.1, .2, ...

[sources]
sysrs = ["sysrs.md"]            # .md, .txt or .docx, relative to project.toml
irs = ["irs.md"]
mom = ["mom-2026-11-20.md"]

[groups]                        # the requirement sections, in order
TLM = "Telemetry"
"""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from .sources import Source, SourceError, read

_PROJECT_ID = re.compile(r"^[a-z0-9][a-z0-9-]{1,62}$")


class ProjectError(Exception):
    pass


@dataclass
class Project:
    root: Path
    id: str
    name: str
    scope: str
    software_prefix: str
    groups: dict[str, str]
    sources: list[Source] = field(default_factory=list)
    text: dict[str, str] = field(default_factory=dict)  # every [project] string, for templates

    def group_of(self, req_id: str) -> str:
        """SYS-TLM-001 is in group TLM; SYS-001 in the group named after its prefix."""
        parts = req_id.split("-")
        return parts[1] if len(parts) > 2 else parts[0]

    def software_id(self, parent: str, n: int) -> str:
        parts = parent.split("-")
        rest = "-".join(parts[1:]) if len(parts) > 1 else parent
        return f"{self.software_prefix}-{rest}.{n}"


def load(path: Path) -> Project:
    path = Path(path)
    file = path / "project.toml" if path.is_dir() else path
    try:
        data = tomllib.loads(file.read_text(encoding="utf-8"))
    except FileNotFoundError as e:
        raise ProjectError(f"{file}: no such file") from e
    except tomllib.TOMLDecodeError as e:
        raise ProjectError(f"{file}: {e}") from e
    p = data.get("project") or {}
    for key in ("id", "name", "scope"):
        if not isinstance(p.get(key), str) or not p[key].strip():
            raise ProjectError(f"{file}: [project] needs {key}")
    if not _PROJECT_ID.match(p["id"]):
        raise ProjectError(f"{file}: project id {p['id']!r} must be lower case letters, digits and hyphens")
    prefix = p.get("software_prefix", "SW")
    if not re.fullmatch(r"[A-Z][A-Z0-9]{0,9}", prefix):
        raise ProjectError(f"{file}: software_prefix {prefix!r} must be upper case letters and digits")
    groups = data.get("groups") or {}
    project = Project(
        root=file.parent,
        id=p["id"],
        name=p["name"],
        scope=p["scope"].strip(),
        software_prefix=prefix,
        groups={str(k): str(v) for k, v in groups.items()},
        text={k: v.strip() for k, v in p.items() if isinstance(v, str)},
    )
    srcs = data.get("sources") or {}
    unknown = set(srcs) - {"sysrs", "irs", "mom"}
    if unknown:
        raise ProjectError(f"{file}: unknown [sources] {', '.join(sorted(unknown))}: use sysrs, irs and mom")
    if not srcs.get("sysrs"):
        raise ProjectError(f"{file}: [sources] needs at least one sysrs")
    for key in ("sysrs", "irs", "mom"):
        for name in srcs.get(key) or []:
            try:
                project.sources.append(read(key.upper(), file.parent / name, name))
            except SourceError as e:
                raise ProjectError(str(e)) from e
    return project
