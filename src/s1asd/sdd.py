"""Build a Software Design Description from the SRS and the code.

The model is asked one thing per software requirement: which of the code's components
implement it, and in a sentence or two, how, from what their documentation says. Its
answer is checked:

  every component it names exists in the code
  it names at least one, or says why none does (a gap in the code)
  its rationale states no number that the requirement or those components do not

Everything else comes from the code by code: the architecture (components, their sizes
and dependencies), each component's description (its own doc comment, written by the
people who wrote it), its exported names, the configuration (every command-line flag,
its default and environment variable) and the traceability both ways. A component's
description is never written by the model.
"""

from __future__ import annotations

import hashlib
import re

from . import __version__
from .asking import Asker
from .code import Code
from .derive import _SHALL, numbers
from .project import Project
from .srs import Template

SCHEMA = "s1asd.sdd/v1"
CONTENTS = ("references", "architecture", "components", "configuration", "traceability", "checks")


def question(req: dict, srs: dict, code: Code) -> dict:
    texts = {r["id"]: r["text"] for r in srs["system_requirements"]}
    return {
        "software_requirement": {
            "id": req["id"],
            "statement": req["statement"],
            "sources": [{"id": s, "text": texts[s]} for s in req["sources"] if s in texts],
        },
        "components": [
            {
                "path": p.path,
                "documentation": p.doc,
                "exported": p.exported[:30],
                "flags": [f"-{f.name}: {f.usage}" for f in p.flags],
            }
            for p in code.packages.values()
        ],
    }


def check(answer: dict, req: dict, code: Code) -> tuple[dict, list[str]]:
    problems: list[str] = []
    comps = answer.get("components")
    if not isinstance(comps, list) or not all(isinstance(c, str) for c in comps):
        return {"components": [], "rationale": "", "reason": ""}, ['"components" must be a list of paths']
    comps = list(dict.fromkeys(c.strip() for c in comps))
    rationale = re.sub(r"\s+", " ", str(answer.get("rationale") or "")).strip()
    reason = re.sub(r"\s+", " ", str(answer.get("reason") or "")).strip()
    unknown = [c for c in comps if c not in code.packages]
    if unknown:
        problems.append(
            f"{', '.join(unknown)} is not a component of the code: choose from {', '.join(code.packages)}"
        )
    known = [c for c in comps if c in code.packages]
    if comps and not rationale:
        problems.append('"rationale" must say what each component does for the requirement')
    if not comps and not reason:
        problems.append('no component is named, and "reason" does not say why')
    if _SHALL.search(rationale):
        problems.append('the rationale describes the design: it must not say "shall"')
    facts = req["statement"] + " " + " ".join(code.text_of(c) for c in known)
    invented = sorted(numbers(rationale) - numbers(facts))
    if invented:
        problems.append(
            f"the rationale states {', '.join(invented)}, which neither the requirement nor those components say"
        )
    return {"components": known, "rationale": rationale, "reason": reason}, problems


def build(
    project: Project,
    srs: dict,
    srs_tag: str,
    srs_commit: str,
    srs_sha256: str,
    code: Code,
    asker: Asker,
    template: Template,
) -> dict:
    allocations = []
    for req in srs["software_requirements"]:
        a = asker.ask(
            req["id"],
            question(req, srs, code),
            lambda ans, r=req: check(ans, r, code),
            {"components": [], "rationale": "", "reason": ""},
        )
        allocations.append(
            {
                "requirement": req["id"],
                "statement": req["statement"],
                "components": a.value["components"],
                "rationale": a.value["rationale"],
                "reason": a.value["reason"],
                "problems": a.problems,
                "attempts": a.attempts,
                "trace": a.trace,
            }
        )
    record = {
        "schema": SCHEMA,
        "project": {"id": project.id, "name": project.name},
        "status": "DRAFT",
        "generated_by": {
            "tool": f"s1asd {__version__}",
            "model": {"backend": asker.info.backend, "name": asker.info.name, "digest": asker.info.digest},
            "prompt": {"ref": asker.prompt.ref, "sha256": asker.prompt.sha256},
            "template": {"name": template.path.name, "sha256": template.sha256},
        },
        "inputs": {
            "srs": {"tag": srs_tag, "commit": srs_commit, "sha256": srs_sha256},
            "code": {
                "language": code.language,
                "module": code.module,
                "root": code.root.name,
                "commit": code.commit,
                "dirty": code.dirty,
                "sha256": code.sha256,
            },
        },
        "components": [
            {
                "path": p.path,
                "name": p.name,
                "command": p.command,
                "summary": p.summary,
                "doc": p.doc,
                "files": p.files,
                "lines": p.lines,
                "imports": p.imports,
                "exported": p.exported,
                "flags": [vars(f) for f in p.flags],
            }
            for p in code.packages.values()
        ],
        "allocations": allocations,
    }
    record["checks"] = checks(record, srs)
    return record


def checks(record: dict, srs: dict) -> dict:
    errors, warnings = [], []
    code = record["inputs"]["code"]
    if code["dirty"]:
        warnings.append(
            f"the code at {code['commit'][:12]} has uncommitted changes: the SDD describes them too"
        )
    if not code["commit"]:
        warnings.append("the code is not in a git repository: the SDD cannot name the revision it describes")
    for r in srs["software_requirements"]:
        if r.get("needs_review"):
            warnings.append(
                f"{r['id']} needs review in {record['inputs']['srs']['tag']}: its design may change with it"
            )
    implemented = set()
    for a in record["allocations"]:
        if a["problems"]:
            errors.append(
                f"{a['requirement']}: the model's answer still fails after {a['attempts']} attempts: "
                + "; ".join(a["problems"])
            )
        elif not a["components"]:
            warnings.append(
                f"{a['requirement']}: no component implements it ({a['reason']}): a gap in the code, or a wrong answer"
            )
        implemented |= set(a["components"])
    for c in record["components"]:
        if not c["doc"]:
            warnings.append(f"{c['path']}: no doc comment, so the SDD cannot describe it")
        if c["path"] not in implemented:
            warnings.append(
                f"{c['path']}: implements no software requirement: confirm it is needed, or a requirement is missing"
            )
    return {
        "components": len(record["components"]),
        "software_requirements": len(record["allocations"]),
        "allocated": sum(1 for a in record["allocations"] if a["components"] and not a["problems"]),
        "unimplemented": sum(1 for a in record["allocations"] if not a["components"] and not a["problems"]),
        "needs_review": sum(1 for a in record["allocations"] if a["problems"]),
        "errors": errors,
        "warnings": warnings,
        "passed": not errors,
    }


def fake_reply(question: dict) -> dict:
    """A stand-in: the component whose documentation shares most words with the requirement."""
    words = set(re.findall(r"[a-z]{4,}", question["software_requirement"]["statement"].lower()))
    best = max(
        question["components"],
        key=lambda c: len(words & set(re.findall(r"[a-z]{4,}", c["documentation"].lower()))),
    )
    return {
        "components": [best["path"]],
        "rationale": f"Its documentation covers this: {best['path']}.",
        "reason": "",
    }


# --- rendering -------------------------------------------------------------------------


def render(record: dict, project: Project, template: Template) -> str:
    g = record["generated_by"]
    out = [
        f"# {template.title}: {project.name}",
        "",
        "**Status: DRAFT.** Generated, not reviewed. It is not a baseline until a person approves it.",
        "",
        (
            f"Generated by {g['tool']} with model {g['model']['name']} (digest {g['model']['digest'][:12]}), "
            f"prompt {g['prompt']['ref']} and template {g['template']['name']}. The model chose which "
            "components implement each requirement, and wrote the rationale beside each choice. Every "
            "other part of this document, the component descriptions included, comes from the code and "
            "the SRS."
        ),
        "",
    ]
    for number, (title, content) in enumerate(template.sections, start=1):
        out += [f"## {number} {title}", ""]
        if content.startswith("project."):
            out += [project.text[content.removeprefix("project.")], ""]
        else:
            out += _SECTIONS[content](record, number)
    return "\n".join(out).rstrip() + "\n"


def _references(record: dict, number: int) -> list[str]:
    s, c = record["inputs"]["srs"], record["inputs"]["code"]
    rev = (
        f"`{c['commit'][:12]}`" + (" with uncommitted changes" if c["dirty"] else "")
        if c["commit"]
        else "no git revision"
    )
    return [
        "| Kind | What | Revision |",
        "|---|---|---|",
        f"| SRS | {s['tag']} | `{s['commit'][:12]}` (SRS.json `{s['sha256'][:12]}`) |",
        f"| Code | {c['language']} module `{c['module']}` | {rev} (source `{c['sha256'][:12]}`) |",
        "",
    ]


def _architecture(record: dict, number: int) -> list[str]:
    comps = record["components"]
    total = sum(c["lines"] for c in comps)
    out = [
        (
            f"The software is {len(comps)} components ({total} lines, tests left out). A component is a "
            "package of the code. A command is a component that builds to a program."
        ),
        "",
        "| Component | Kind | Files | Lines | Purpose (from its documentation) |",
        "|---|---|---|---|---|",
    ]
    for c in comps:
        kind = "command" if c["command"] else "package"
        out.append(
            f"| `{c['path']}` | {kind} | {len(c['files'])} | {c['lines']} | {c['summary'] or '*undocumented*'} |"
        )
    out += ["", "Dependencies between components:", ""]
    deps = [c for c in comps if c["imports"]]
    out += [f"- `{c['path']}` uses {', '.join(f'`{i}`' for i in c['imports'])}" for c in deps] or ["- none"]
    return out + [""]


def _components(record: dict, number: int) -> list[str]:
    out: list[str] = []
    for sub, c in enumerate(record["components"], start=1):
        out += [f"### {number}.{sub} `{c['path']}`", ""]
        if c["doc"]:
            out += [f"> {line}".rstrip() for line in c["doc"].split("\n")] + [""]
        else:
            out += ["*No doc comment.*", ""]
        if c["exported"]:
            out += [f"Exported: {', '.join(f'`{e}`' for e in c['exported'])}.", ""]
        mine = [a for a in record["allocations"] if c["path"] in a["components"] and not a["problems"]]
        if mine:
            out += ["Implements:", ""]
            out += [f"- **{a['requirement']}**: {a['rationale']}" for a in mine]
            out.append("")
    return out


def _configuration(record: dict, number: int) -> list[str]:
    flags = [f for c in record["components"] for f in c["flags"]]
    if not flags:
        return ["The code defines no command-line flags.", ""]
    out = ["| Flag | Environment | Default | Meaning | Defined in |", "|---|---|---|---|---|"]
    for f in flags:
        env = f"`{f['env']}`" if f["env"] else ""
        default = f"`{f['default']}`" if f["default"] else ""
        out.append(
            f"| `-{f['name']}` | {env} | {default} | {f['usage'].replace('|', '/')} | `{f['package']}` |"
        )
    return out + [""]


def _traceability(record: dict, number: int) -> list[str]:
    out = ["| Software requirement | Components |", "|---|---|"]
    for a in record["allocations"]:
        to = ", ".join(f"`{c}`" for c in a["components"]) or ("needs review" if a["problems"] else "none")
        out.append(f"| {a['requirement']} | {to} |")
    out += ["", "| Component | Software requirements |", "|---|---|"]
    for c in record["components"]:
        reqs = [a["requirement"] for a in record["allocations"] if c["path"] in a["components"]]
        out.append(f"| `{c['path']}` | {', '.join(reqs) or 'none'} |")
    return out + [""]


def _checks(record: dict, number: int) -> list[str]:
    c = record["checks"]
    out = [
        (
            f"{c['software_requirements']} software requirements: {c['allocated']} implemented by named "
            f"components, {c['unimplemented']} by none, {c['needs_review']} needing review. "
            f"{c['components']} components."
        ),
        "",
        (
            "Each answer was checked for components that exist in the code, a rationale or a reason, and no "
            "number the requirement or those components do not state."
        ),
        "",
    ]
    if c["errors"]:
        out += ["Errors, to resolve before a baseline:", ""] + [f"- {e}" for e in c["errors"]] + [""]
    if c["warnings"]:
        out += ["Warnings, for the reviewer:", ""] + [f"- {w}" for w in c["warnings"]] + [""]
    return out


_SECTIONS = {
    "references": _references,
    "architecture": _architecture,
    "components": _components,
    "configuration": _configuration,
    "traceability": _traceability,
    "checks": _checks,
}


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()
