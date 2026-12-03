"""Build an Interface Control Document from the interfaces, their contracts, the SDD and the code.

For each interface the project declares, code assembles:

  its interface requirements, and the software requirements and components that realise
  them (through the SRS and the SDD's allocations)
  its contract, when it has one: every JSON Schema in the contract's directory as a
  table of fields, types and rules, the conformance cases counted, each file's SHA-256
  each code type that carries the contract, held field by field to its schema: a field
  the schema does not allow, or a required field the type may leave out, is an error

Two checks look for a requirement that disagrees with what was built:

  by code: a path or topic a requirement names (telemetry/v1/..., /vehicles) must appear
  in the contract or the code
  by the model: it is shown the requirements, the contract and the components'
  documentation, and lists what contradicts what. Each finding must quote the
  requirement and the source word for word; one that does not is not kept

A finding is for a person to settle: the requirement may be wrong, or the code.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

from . import __version__
from .asking import Asker
from .code import Code
from .design import Design, Interface
from .project import Project
from .srs import Template

SCHEMA = "s1asd.icd/v1"
CONTENTS = ("references", "interfaces", "checks")
_PATHLIKE = re.compile(r"(?<![\w/])(?:[\w{}.-]+(?:/[\w{}.-]+)+|/[\w{}.-]+(?:/[\w{}.-]+)*)")
_MAX_SOURCE = 12_000  # characters of one contract file shown to the model


class ICDError(Exception):
    pass


# --- contracts ---------------------------------------------------------------------------


def _pointer(doc: dict, pointer: str) -> dict:
    node = doc
    for part in [p for p in pointer.lstrip("/").split("/") if p]:
        node = node[part.replace("~1", "/").replace("~0", "~")]
    return node


def _resolve(node: dict, root: dict) -> tuple[dict, bool]:
    """Follow $ref and a nullable anyOf: (the schema, whether null is allowed too)."""
    nullable = False
    for _ in range(10):
        if "$ref" in node:
            node = _pointer(root, node["$ref"].removeprefix("#"))
            continue
        branches = node.get("anyOf")
        if branches and "properties" not in node and "type" not in node:
            real = [b for b in branches if b.get("type") != "null"]
            nullable = nullable or len(real) < len(branches)
            if len(real) == 1:
                node = real[0]
                continue
        break
    t = node.get("type")
    if isinstance(t, list) and "null" in t:
        nullable = True
    return node, nullable


def _type(node: dict) -> str:
    t = node.get("type")
    if isinstance(t, list):
        t = "|".join(x for x in t if x != "null")
    if not t and node.get("anyOf"):
        t = "|".join(sorted({str(b.get("type")) for b in node["anyOf"] if b.get("type") != "null"}))
    if t == "object" and isinstance(node.get("additionalProperties"), dict):
        inner = node["additionalProperties"].get("type")
        inner = "|".join(inner) if isinstance(inner, list) else inner
        return f"object of {inner}"
    return str(t or "any")


def _rule(node: dict) -> str:
    rules = []
    if "pattern" in node:
        rules.append(f"pattern `{node['pattern']}`")
    if "format" in node:
        rules.append(f"format {node['format']}")
    for key, sign in (
        ("minimum", "≥"),
        ("maximum", "≤"),
        ("exclusiveMinimum", ">"),
        ("exclusiveMaximum", "<"),
    ):
        if key in node:
            rules.append(f"{sign} {node[key]}")
    names = (node.get("propertyNames") or {}).get("pattern")
    if names:
        rules.append(f"names `{names}`")
    if node.get("additionalProperties") is False:
        rules.append("no other fields")
    return "; ".join(rules)


def fields(node: dict, root: dict, prefix: str = "") -> list[dict]:
    node, _ = _resolve(node, root)
    required = set(node.get("required") or [])
    out = []
    for name, child in (node.get("properties") or {}).items():
        resolved, nullable = _resolve(child, root)
        out.append(
            {
                "field": prefix + name,
                "type": _type(resolved) + (" or null" if nullable else ""),
                "required": name in required,
                "rule": _rule(resolved),
                "description": (child.get("description") or resolved.get("description") or "").strip(),
            }
        )
        if resolved.get("properties"):
            out += fields(resolved, root, prefix + name + ".")
    return out


def _one_of_required(node: dict) -> list[str]:
    groups = [b.get("required") for b in node.get("anyOf") or [] if b.get("required")]
    return sorted({n for g in groups for n in g}) if len(groups) > 1 else []


def read_contract(directory: Path) -> dict:
    files, schemas, cases = [], [], []
    for f in sorted(directory.iterdir()):
        if not f.is_file():
            continue
        raw = f.read_bytes()
        files.append({"name": f.name, "sha256": hashlib.sha256(raw).hexdigest()})
        if f.suffix != ".json":
            continue
        try:
            doc = json.loads(raw)
        except json.JSONDecodeError as e:
            raise ICDError(f"{f}: {e}") from e
        if f.name.endswith(".schema.json"):
            s = {"file": f.name, "title": doc.get("title", f.name), "description": doc.get("description", "")}
            if doc.get("type") == "object" or doc.get("properties"):
                s["fields"] = fields(doc, doc)
                s["at_least_one_of"] = _one_of_required(doc)
                s["closed"] = doc.get("additionalProperties") is False
            else:
                s["value"] = {"type": _type(doc), "rule": _rule(doc)}
            schemas.append(s)
        elif isinstance(doc, dict):
            for key, items in doc.items():
                if (
                    isinstance(items, list)
                    and items
                    and all(isinstance(i, dict) and "valid" in i for i in items)
                ):
                    valid = sum(1 for i in items if i["valid"])
                    cases.append({"file": f.name, "of": key, "valid": valid, "invalid": len(items) - valid})
    return {
        "directory": f"{directory.parent.name}/{directory.name}",
        "files": files,
        "schemas": schemas,
        "cases": cases,
    }


def check_type(type_ref: str, schema_ref: str, code: Code, contract_dir: Path) -> list[str]:
    """Errors where a code type and its schema disagree."""
    path, _, name = type_ref.rpartition(".")
    pkg = code.packages.get(path)
    struct = next((s for s in pkg.structs if s.name == name), None) if pkg else None
    if struct is None:
        return [f"{type_ref}: no such struct in the code"]
    file, _, pointer = schema_ref.partition("#")
    root = json.loads((contract_dir / file).read_text(encoding="utf-8"))
    node, _ = _resolve(_pointer(root, pointer), root)
    props = set(node.get("properties") or {})
    required = set(node.get("required") or [])
    carried = {f.json: f for f in struct.fields if f.json and f.json != "-"}
    errors = []
    for extra in sorted(set(carried) - props):
        if node.get("additionalProperties") is False:
            errors.append(f"{type_ref} carries {extra!r}, which {schema_ref} does not allow")
    for missing in sorted(props - set(carried)):
        errors.append(f"{type_ref} cannot carry {missing!r}, which {schema_ref} defines")
    for r in sorted(required & set(carried)):
        if carried[r].omitempty:
            errors.append(f"{type_ref} may leave out {r!r} (omitempty), which {schema_ref} requires")
    return errors


# --- the document --------------------------------------------------------------------------


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[`*_\"'“”‘’]", "", text)).strip().lower().rstrip(".,;:")


def review_question(i: Interface, irs: list[dict], sources: dict[str, str]) -> dict:
    return {
        "interface": {"id": i.id, "name": i.name},
        "interface_requirements": irs,
        "sources": [{"name": n, "text": t} for n, t in sources.items()],
    }


def _values_differ(a: str, b: str) -> bool:
    """Two values in conflict: neither is part of the other ("MAVLink" is part of
    "MAVLink 1 and MAVLink 2": a source that says less, not one that says otherwise)."""
    x, y = re.sub(r"[^a-z0-9]", "", a.lower()), re.sub(r"[^a-z0-9]", "", b.lower())
    return bool(x and y) and x not in y and y not in x


def check_review(answer: dict, irs: dict[str, str], sources: dict[str, str]) -> tuple[list[dict], list[str]]:
    found = answer.get("conflicts")
    if not isinstance(found, list):
        return [], ['"conflicts" must be a list (empty when nothing conflicts)']
    kept, problems = [], []
    for n, c in enumerate(found, start=1):
        if not isinstance(c, dict):
            problems.append(f"conflict {n} is not an object")
            continue
        req, src = str(c.get("requirement", "")), str(c.get("source", ""))
        says, other = str(c.get("requirement_says", "")), str(c.get("source_says", ""))
        rv, sv = str(c.get("requirement_value", "")), str(c.get("source_value", ""))
        why = re.sub(r"\s+", " ", str(c.get("explanation", ""))).strip()
        bad = []
        if req not in irs:
            bad.append(f"{req!r} is not one of this interface's requirements ({', '.join(irs)})")
        elif not _norm(says) or _norm(says) not in _norm(irs[req]):
            bad.append(f"requirement_says {says!r} is not in {req}'s text word for word")
        if src not in sources:
            bad.append(f"source {src!r} is not one of {', '.join(sources)}")
        elif not _norm(other) or _norm(other) not in _norm(sources[src]):
            bad.append(f"source_says {other!r} is not in {src} word for word")
        if not _norm(rv) or _norm(rv) not in _norm(says):
            bad.append(f"requirement_value {rv!r} is not in requirement_says")
        if not _norm(sv) or _norm(sv) not in _norm(other):
            bad.append(f"source_value {sv!r} is not in source_says")
        if not bad and not _values_differ(rv, sv):
            bad.append(
                f"{rv!r} and {sv!r} do not differ: one is part of the other, so the source says less, "
                "not otherwise. That is not a conflict: leave it out"
            )
        if not why:
            bad.append("no explanation")
        if bad:
            problems.append(f"conflict {n}: " + "; ".join(bad))
        else:
            kept.append(
                {
                    "requirement": req,
                    "requirement_says": says,
                    "requirement_value": rv,
                    "source": src,
                    "source_says": other,
                    "source_value": sv,
                    "explanation": why,
                }
            )
    return kept, problems


def verify_question(conflict: dict, irs: dict[str, str]) -> dict:
    return {
        "pair": {
            "requirement": {"id": conflict["requirement"], "text": irs[conflict["requirement"]]},
            "source": {"name": conflict["source"], "says": conflict["source_says"]},
        }
    }


def check_verdict(answer: dict) -> tuple[dict, list[str]]:
    both = answer.get("both_can_be_true")
    why = re.sub(r"\s+", " ", str(answer.get("why") or "")).strip()
    problems = []
    if not isinstance(both, bool):
        problems.append('"both_can_be_true" must be true or false')
    if not why:
        problems.append('"why" must say why, in one sentence')
    return {"both_can_be_true": both, "why": why}, problems


def build(
    project: Project,
    design: Design,
    srs: dict,
    sdd: dict,
    sdd_tag: str,
    sdd_commit: str,
    code: Code,
    asker: Asker | None,
    template: Template,
    verifier: Asker | None = None,
) -> dict:
    irs_text = {r["id"]: r["text"] for r in srs["system_requirements"] if r["kind"] == "IRS"}
    placed = {a["requirement"]: a["components"] for a in sdd["allocations"]}
    interfaces = []
    for i in design.interfaces:
        errors, warnings = [], []
        unknown = [x for x in i.irs if x not in irs_text]
        if unknown:
            errors.append(f"{i.id}: {', '.join(unknown)} is not an interface requirement in the sources")
        swreqs = [r["id"] for r in srs["software_requirements"] if set(r["sources"]) & set(i.irs)]
        comps = sorted({c for s in swreqs for c in placed.get(s, [])})
        if not swreqs:
            warnings.append(f"{i.id}: no software requirement cites {', '.join(i.irs)}")
        elif not comps:
            warnings.append(f"{i.id}: the SDD places its software requirements in no component")
        contract, types = None, []
        sources = {}
        if i.contract:
            contract = read_contract(i.contract)
            for f in sorted(i.contract.iterdir()):
                if f.suffix in (".md", ".json") and f.stat().st_size <= _MAX_SOURCE and "cases" not in f.name:
                    sources[f"contract/{f.name}"] = f.read_text(encoding="utf-8")
            for type_ref, schema_ref in i.types.items():
                problems = check_type(type_ref, schema_ref, code, i.contract)
                types.append({"type": type_ref, "schema": schema_ref, "problems": problems})
                errors += [f"{i.id}: {p}" for p in problems]
        else:
            warnings.append(
                f"{i.id}: no machine-readable contract; the interface is described by its requirements alone"
            )
        for c in comps or list(code.packages):
            sources[c] = code.text_of(c)
        corpus = _norm(" ".join(sources.values()) + " " + " ".join(code.text_of(p) for p in code.packages))
        for x in i.irs:
            for token in _PATHLIKE.findall(irs_text.get(x, "")):
                if _norm(token) not in corpus:
                    warnings.append(f"{x} names {token}, which neither the contract nor the code mentions")
        review = {"conflicts": [], "set_aside": [], "problems": [], "attempts": 0, "trace": []}
        if asker is not None:
            irs = [{"id": x, "text": irs_text[x]} for x in i.irs if x in irs_text]
            a = asker.ask(
                i.id,
                review_question(i, irs, sources),
                lambda ans, t={x["id"]: x["text"] for x in irs}, s=sources: check_review(ans, t, s),
                [],
            )
            texts = {x["id"]: x["text"] for x in irs}
            conflicts, set_aside = [], []
            for c in a.value:
                # A second, narrow look at each finding: can both statements be true at once?
                if verifier is None:
                    conflicts.append(c)
                    continue
                v = verifier.ask(
                    f"{i.id}:{c['requirement']}:{c['source']}", verify_question(c, texts), check_verdict, {}
                )
                c = c | {"verdict": v.value, "verdict_trace": v.trace}
                if v.problems or v.value.get("both_can_be_true") is not True:
                    conflicts.append(c)  # kept when the second look fails: better one too many
                else:
                    set_aside.append(c)
            review = {
                "conflicts": conflicts,
                "set_aside": set_aside,
                "problems": a.problems,
                "attempts": a.attempts,
                "trace": a.trace,
            }
            for c in conflicts:
                warnings.append(f"{c['requirement']} conflicts with {c['source']}: {c['explanation']}")
            if a.problems:
                warnings.append(
                    f"{i.id}: the review's answer still had problems, and those findings were not kept: "
                    + "; ".join(a.problems)
                )
        interfaces.append(
            {
                "id": i.id,
                "name": i.name,
                "requirements": [{"id": x, "text": irs_text.get(x, "")} for x in i.irs],
                "software_requirements": swreqs,
                "components": comps,
                "contract": contract,
                "types": types,
                "review": review,
                "errors": errors,
                "warnings": warnings,
            }
        )
    generated = {
        "tool": f"s1asd {__version__}",
        "template": {"name": template.path.name, "sha256": template.sha256},
    }
    if verifier is not None:
        generated["verify_prompt"] = {"ref": verifier.prompt.ref, "sha256": verifier.prompt.sha256}
    if asker is not None:
        generated["model"] = {
            "backend": asker.info.backend,
            "name": asker.info.name,
            "digest": asker.info.digest,
        }
        generated["prompt"] = {"ref": asker.prompt.ref, "sha256": asker.prompt.sha256}
    covered = {x for i in design.interfaces for x in i.irs}
    loose = sorted(set(irs_text) - covered)
    record = {
        "schema": SCHEMA,
        "project": {"id": project.id, "name": project.name},
        "status": "DRAFT",
        "generated_by": generated,
        "inputs": {
            "sdd": {"tag": sdd_tag, "commit": sdd_commit},
            "srs": sdd["inputs"]["srs"],
            "code": sdd["inputs"]["code"],
        },
        "interfaces": interfaces,
    }
    errors = [e for i in interfaces for e in i["errors"]]
    warnings = [f"{x}: no [[interface]] in project.toml realises it" for x in loose]
    warnings += [w for i in interfaces for w in i["warnings"]]
    record["checks"] = {
        "interfaces": len(interfaces),
        "with_contract": sum(1 for i in interfaces if i["contract"]),
        "types_checked": sum(len(i["types"]) for i in interfaces),
        "conflicts": sum(len(i["review"]["conflicts"]) for i in interfaces),
        "set_aside": sum(len(i["review"]["set_aside"]) for i in interfaces),
        "errors": errors,
        "warnings": warnings,
        "passed": not errors,
    }
    return record


def fake_reply(question: dict) -> dict:
    if "pair" in question:
        return {"both_can_be_true": False, "why": "A stand-in: it keeps every finding."}
    return {"conflicts": []}


# --- rendering -------------------------------------------------------------------------


def render(record: dict, project: Project, template: Template) -> str:
    g = record["generated_by"]
    by = (
        f"The model ({g['model']['name']}, digest {g['model']['digest'][:12]}, prompt {g['prompt']['ref']}) "
        "only reviewed the requirements against the contract and code, quoting both; everything else "
        "comes from the contracts, the code, the SRS and the SDD."
        if "model" in g
        else "No model was used: everything comes from the contracts, the code, the SRS and the SDD."
    )
    out = [
        f"# {template.title}: {project.name}",
        "",
        "**Status: DRAFT.** Generated, not reviewed. It is not a baseline until a person approves it.",
        "",
        f"Generated by {g['tool']} with template {g['template']['name']}. {by}",
        "",
    ]
    for number, (title, content) in enumerate(template.sections, start=1):
        out += [f"## {number} {title}", ""]
        if content.startswith("project."):
            out += [project.text[content.removeprefix("project.")], ""]
        else:
            out += _SECTIONS[content](record, number)
    return "\n".join(out).rstrip() + "\n"


def _cell(text: str) -> str:
    return text.replace("|", "\\|")


def _references(record: dict, number: int) -> list[str]:
    s, d, c = record["inputs"]["srs"], record["inputs"]["sdd"], record["inputs"]["code"]
    out = [
        "| Kind | What | Revision |",
        "|---|---|---|",
        f"| SRS | {s['tag']} | `{s['commit'][:12]}` |",
        f"| SDD | {d['tag']} | `{d['commit'][:12]}` |",
        f"| Code | `{c['module']}` | `{c['commit'][:12] or 'none'}` (source `{c['sha256'][:12]}`) |",
    ]
    for i in record["interfaces"]:
        if i["contract"]:
            for f in i["contract"]["files"]:
                out.append(f"| Contract | {i['contract']['directory']}/{f['name']} | `{f['sha256'][:12]}` |")
    return out + [""]


def _interfaces(record: dict, number: int) -> list[str]:
    out: list[str] = []
    for sub, i in enumerate(record["interfaces"], start=1):
        out += [f"### {number}.{sub} {i['name']} (`{i['id']}`)", ""]
        out += [f"- **{r['id']}** {r['text']}" for r in i["requirements"]] + [""]
        comps = ", ".join(f"`{c}`" for c in i["components"]) or "none placed by the SDD"
        out += [
            (
                f"Realised by software requirements {', '.join(i['software_requirements']) or 'none'}, "
                f"in components {comps}."
            ),
            "",
        ]
        c = i["contract"]
        if not c:
            out += [
                "No machine-readable contract: this interface is described by its requirements alone.",
                "",
            ]
        else:
            out += [f"Contract `{c['directory']}`:", ""]
            for s in c["schemas"]:
                out += [f"**{s['title']}** (`{s['file']}`)", ""]
                if s.get("description"):
                    out += [s["description"], ""]
                if "value" in s:
                    out += [f"A {s['value']['type']}, {s['value']['rule']}.", ""]
                    continue
                out += ["| Field | Type | Required | Rule |", "|---|---|---|---|"]
                out += [
                    f"| `{f['field']}` | {_cell(f['type'])} | {'yes' if f['required'] else 'no'} | {_cell(f['rule'])} |"
                    for f in s["fields"]
                ]
                out.append("")
                if s.get("at_least_one_of"):
                    out += [
                        f"At least one of {', '.join(f'`{n}`' for n in s['at_least_one_of'])} must be present.",
                        "",
                    ]
                if s.get("closed"):
                    out += ["Fields not listed are refused.", ""]
            for k in c["cases"]:
                out.append(
                    f"- Conformance cases, {k['of']} (`{k['file']}`): {k['valid']} valid, {k['invalid']} invalid."
                )
            if c["cases"]:
                out.append("")
        for t in i["types"]:
            verdict = "matches" if not t["problems"] else "does not match"
            out.append(f"- Code type `{t['type']}` {verdict} `{t['schema']}`.")
            out += [f"  - {p}" for p in t["problems"]]
        if i["types"]:
            out.append("")
        r = i["review"]
        if r["conflicts"]:
            out += ["Conflicts found between the requirements and what was built:", ""]
            for x in r["conflicts"]:
                out.append(
                    f'- **{x["requirement"]}** says "{x["requirement_says"]}"; `{x["source"]}` says '
                    f'"{x["source_says"]}". {x["explanation"]}'
                )
            out.append("")
        if r.get("set_aside"):
            out += ["Findings set aside on a second look, where both statements can be true:", ""]
            for x in r["set_aside"]:
                out.append(
                    f'- {x["requirement"]} ("{x["requirement_value"]}") and `{x["source"]}` '
                    f'("{x["source_value"]}"): {x["verdict"]["why"]}'
                )
            out.append("")
    return out


def _checks(record: dict, number: int) -> list[str]:
    c = record["checks"]
    out = [
        (
            f"{c['interfaces']} interfaces, {c['with_contract']} with a machine-readable contract; "
            f"{c['types_checked']} code types held to their schemas; {c['conflicts']} conflicts found, "
            f"{c['set_aside']} more set aside on a second look."
        ),
        "",
    ]
    if c["errors"]:
        out += ["Errors, to resolve before a baseline:", ""] + [f"- {e}" for e in c["errors"]] + [""]
    if c["warnings"]:
        out += ["Warnings, for the reviewer:", ""] + [f"- {w}" for w in c["warnings"]] + [""]
    return out


_SECTIONS = {"references": _references, "interfaces": _interfaces, "checks": _checks}
