"""Build an SRS: derive each system requirement, check the whole, and render it.

The model writes requirement statements and nothing else. Scope, references,
qualification, traceability and notes come from the sources and the project file, by
code, so they cannot be invented. The result is two files: SRS.json, the record (every
requirement with its parent and sources, the inputs' hashes, the model, prompt and
template), and SRS.md, the document a person reads, laid out by the template.

Neither carries a date or a version: the same inputs give the same files, and the
store gives each change its version.
"""

from __future__ import annotations

import hashlib
import json
import tomllib
from dataclasses import dataclass
from pathlib import Path

from . import __version__
from .derive import Derived, Deriver
from .extract import Extraction
from .project import Project

SCHEMA = "s1asd.srs/v1"
CONTENTS = ("requirements", "references", "qualification", "traceability", "decisions", "checks")


class TemplateError(Exception):
    pass


@dataclass(frozen=True)
class Template:
    path: Path
    sha256: str
    kind: str
    title: str
    sections: tuple[tuple[str, str], ...]  # (title, content)


def load_template(
    path: Path, project: Project, kind: str = "SRS", contents: tuple[str, ...] = CONTENTS
) -> Template:
    raw = path.read_bytes()
    try:
        data = tomllib.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as e:
        raise TemplateError(f"{path}: {e}") from e
    doc = data.get("document") or {}
    sections = []
    for i, s in enumerate(data.get("section") or [], start=1):
        title, content = s.get("title"), s.get("content", "")
        if not isinstance(title, str) or not title:
            raise TemplateError(f"{path}: section {i} has no title")
        if content.startswith("project."):
            if content.removeprefix("project.") not in project.text:
                raise TemplateError(
                    f"{path}: section {title!r} wants {content}, which project.toml does not set"
                )
        elif content not in contents:
            raise TemplateError(f"{path}: section {title!r}: unknown content {content!r}")
        sections.append((title, content))
    if doc.get("kind") != kind or not sections:
        raise TemplateError(f'{path}: needs [document] kind = "{kind}" and at least one [[section]]')
    return Template(path, hashlib.sha256(raw).hexdigest(), kind, doc.get("title", kind), tuple(sections))


def build(project: Project, ex: Extraction, deriver: Deriver, template: Template) -> dict:
    """The SRS record: every system requirement derived, in source order."""
    derived: list[Derived] = [deriver.derive(r, ex) for r in ex.of_kind("SYSRS")]
    software = []
    for d in derived:
        for n, s in enumerate(d.statements, start=1):
            software.append(
                {
                    "id": project.software_id(d.parent, n),
                    "statement": s.statement,
                    "verification": s.verification,
                    "parent": d.parent,
                    "sources": s.sources,
                    "group": project.group_of(d.parent),
                    "needs_review": bool(d.problems),
                }
            )
    record = {
        "schema": SCHEMA,
        "project": {"id": project.id, "name": project.name},
        "status": "DRAFT",
        "generated_by": {
            "tool": f"s1asd {__version__}",
            "model": {
                "backend": deriver.info.backend,
                "name": deriver.info.name,
                "digest": deriver.info.digest,
            },
            "prompt": {"ref": deriver.prompt.ref, "sha256": deriver.prompt.sha256},
            "template": {"name": template.path.name, "sha256": template.sha256},
        },
        "inputs": [{"kind": s.kind, "name": s.name, "sha256": s.sha256} for s in project.sources],
        "system_requirements": [
            {"id": r.id, "kind": r.kind, "text": r.text, "source": f"{r.source}:{r.line}"}
            for r in ex.requirements.values()
        ],
        "decisions": [
            {"id": d.id, "text": d.text, "applies_to": list(d.refs), "source": f"{d.source}:{d.line}"}
            for d in ex.decisions
        ],
        "allocations": [
            {
                "parent": d.parent,
                "allocated": d.allocated,
                "reason": d.reason,
                "software": [project.software_id(d.parent, n) for n in range(1, len(d.statements) + 1)],
                "problems": d.problems,
                "attempts": d.attempts,
                "trace": d.trace,
            }
            for d in derived
        ],
        "software_requirements": software,
    }
    record["checks"] = checks(record, ex)
    return record


def checks(record: dict, ex: Extraction) -> dict:
    """What a person must still look at. Errors stop a baseline; warnings do not."""
    errors: list[str] = list(ex.errors)
    warnings: list[str] = list(ex.warnings)
    for a in record["allocations"]:
        if a["problems"]:
            errors.append(
                f"{a['parent']}: the model's answer still fails after {a['attempts']} attempts: "
                + "; ".join(a["problems"])
            )
        elif not a["allocated"]:
            warnings.append(f"{a['parent']}: not allocated to software ({a['reason']}): confirm it")
    cited = {s for r in record["software_requirements"] for s in r["sources"]}
    for r in ex.of_kind("IRS"):
        if r.id not in cited:
            warnings.append(f"{r.id}: no software requirement cites this interface requirement")
    for d in ex.decisions:
        if d.refs and d.id not in cited:
            warnings.append(f"{d.id}: no software requirement cites this decision on {', '.join(d.refs)}")
    sysrs = [a for a in record["allocations"]]
    return {
        "system_requirements": len(sysrs),
        "allocated": sum(1 for a in sysrs if a["allocated"] and not a["problems"]),
        "not_allocated": sum(1 for a in sysrs if not a["allocated"] and not a["problems"]),
        "needs_review": sum(1 for a in sysrs if a["problems"]),
        "software_requirements": len(record["software_requirements"]),
        "errors": errors,
        "warnings": warnings,
        "passed": not errors,
    }


# --- rendering -------------------------------------------------------------------------


def _short(sha: str) -> str:
    return sha[:12]


def render(record: dict, project: Project, template: Template) -> str:
    g = record["generated_by"]
    out = [
        f"# {template.title}: {project.name}",
        "",
        "**Status: DRAFT.** Generated, not reviewed. It is not a baseline until a person approves it.",
        "",
        (
            f"Generated by {g['tool']} with model {g['model']['name']} (digest {_short(g['model']['digest'])}), "
            f"prompt {g['prompt']['ref']} and template {g['template']['name']}. "
            "Every software requirement names the sources it was derived from; nothing else in this "
            "document was written by the model."
        ),
        "",
    ]
    for number, (title, content) in enumerate(template.sections, start=1):
        out += [f"## {number} {title}", ""]
        if content.startswith("project."):
            out += [project.text[content.removeprefix("project.")], ""]
        else:
            out += _SECTIONS[content](record, project, number)
    return "\n".join(out).rstrip() + "\n"


def _references(record: dict, project: Project, number: int) -> list[str]:
    rows = ["| Kind | Document | SHA-256 |", "|---|---|---|"]
    rows += [f"| {i['kind']} | {i['name']} | `{_short(i['sha256'])}` |" for i in record["inputs"]]
    return rows + [""]


def _requirements(record: dict, project: Project, number: int) -> list[str]:
    out: list[str] = []
    groups = list(project.groups) + sorted(
        {r["group"] for r in record["software_requirements"]} - set(project.groups)
    )
    sub = 0
    for group in groups:
        reqs = [r for r in record["software_requirements"] if r["group"] == group]
        if not reqs:
            continue
        sub += 1
        out += [f"### {number}.{sub} {project.groups.get(group, group)}", ""]
        for r in reqs:
            out.append(f"**{r['id']}** {r['statement']}")
            out.append("")
            out.append(
                f"*Verification: {r['verification'] or 'none given'}. Sources: {', '.join(r['sources'])}.*"
            )
            if r["needs_review"]:
                out += [
                    "",
                    "> **Needs review.** The checks below found problems in this requirement's derivation.",
                ]
            out.append("")
    excluded = [a for a in record["allocations"] if not a["allocated"] and not a["problems"]]
    if excluded:
        sub += 1
        out += [f"### {number}.{sub} Not allocated to software", ""]
        out += [f"- **{a['parent']}**: {a['reason']}" for a in excluded]
        out.append("")
    return out or ["No software requirements were derived.", ""]


def _qualification(record: dict, project: Project, number: int) -> list[str]:
    rows = ["| Requirement | Method |", "|---|---|"]
    rows += [f"| {r['id']} | {r['verification'] or '—'} |" for r in record["software_requirements"]]
    return rows + [""]


def _traceability(record: dict, project: Project, number: int) -> list[str]:
    texts = {r["id"]: r for r in record["system_requirements"]}
    rows = ["| System requirement | Source | Software requirements |", "|---|---|---|"]
    for a in record["allocations"]:
        to = ", ".join(a["software"]) or ("not allocated" if not a["problems"] else "needs review")
        rows.append(f"| {a['parent']} | {texts[a['parent']]['source']} | {to} |")
    return rows + [""]


def _decisions(record: dict, project: Project, number: int) -> list[str]:
    if not record["decisions"]:
        return ["No design-review decisions were given.", ""]
    cited = {s for r in record["software_requirements"] for s in r["sources"]}
    out = ["Decisions recorded in design reviews, and the software requirements that cite them:", ""]
    for d in record["decisions"]:
        by = sorted(r["id"] for r in record["software_requirements"] if d["id"] in r["sources"])
        note = f"cited by {', '.join(by)}" if by else ("not cited" if d["id"] not in cited else "")
        out.append(f"- **{d['id']}** ({d['source']}): {d['text']} *({note})*")
    return out + [""]


def _checks(record: dict, project: Project, number: int) -> list[str]:
    c = record["checks"]
    out = [
        (
            f"{c['system_requirements']} system requirements: {c['allocated']} allocated to software, "
            f"{c['not_allocated']} not, {c['needs_review']} needing review. "
            f"{c['software_requirements']} software requirements."
        ),
        "",
        (
            'Each software requirement was checked for one "shall", a known verification method, sources '
            "that exist and include its parent, and no number that its sources do not state."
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
    "requirements": _requirements,
    "qualification": _qualification,
    "traceability": _traceability,
    "decisions": _decisions,
    "checks": _checks,
}


def dumps(record: dict) -> str:
    return json.dumps(record, indent=2, ensure_ascii=False) + "\n"
