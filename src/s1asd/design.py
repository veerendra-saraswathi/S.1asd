"""A project's design settings: where its code is, and its external interfaces.

[code]
root = "../app"                  # a Go module's directory, relative to project.toml
include = ["cmd", "internal"]    # package directories to describe (default: all)
exclude = ["internal/testutil"]

[[interface]]
id = "telemetry-out"
name = "Telemetry to the data platform"
irs = ["IRS-PLT-001"]            # the interface requirements it realises
contract = "../contracts/v1"     # optional: a directory of JSON Schemas (and a README)
[interface.types]                # optional: the code's types that carry the contract
"internal/s2.Message" = "message.schema.json"
"internal/s2.Position" = "message.schema.json#/$defs/position"
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from .code import Code, read_go
from .project import Project, ProjectError


@dataclass(frozen=True)
class Interface:
    id: str
    name: str
    irs: tuple[str, ...]
    contract: Path | None
    types: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class Design:
    code_root: Path
    include: tuple[str, ...]
    exclude: tuple[str, ...]
    interfaces: tuple[Interface, ...]

    def read_code(self) -> Code:
        return read_go(self.code_root, list(self.include), list(self.exclude))


def load_design(project: Project) -> Design:
    file = project.root / "project.toml"
    data = tomllib.loads(file.read_text(encoding="utf-8"))
    code = data.get("code") or {}
    if not isinstance(code.get("root"), str):
        raise ProjectError(f"{file}: the design documents need [code] root, the code they describe")
    root = (project.root / code["root"]).resolve()
    if not root.is_dir():
        raise ProjectError(f"{file}: [code] root {code['root']} is not a directory ({root})")
    interfaces = []
    for i, x in enumerate(data.get("interface") or [], start=1):
        for key in ("id", "name"):
            if not isinstance(x.get(key), str) or not x[key]:
                raise ProjectError(f"{file}: [[interface]] {i} needs {key}")
        contract = None
        if x.get("contract"):
            contract = (project.root / x["contract"]).resolve()
            if not contract.is_dir():
                raise ProjectError(
                    f"{file}: interface {x['id']}: contract {x['contract']} is not a directory"
                )
        interfaces.append(
            Interface(x["id"], x["name"], tuple(x.get("irs") or ()), contract, dict(x.get("types") or {}))
        )
    return Design(root, tuple(code.get("include") or ()), tuple(code.get("exclude") or ()), tuple(interfaces))
