"""s1asd: engineering documents from requirements, drafted by a local model and traced.

s1asd extract PROJECT                  what the sources hold, without a model
s1asd srs PROJECT --store DIR          draft the SRS and version it in DIR
s1asd srs PROJECT --store DIR --fake   the same with a stand-in model (no Ollama)
s1asd trace verify                     check the trace log's hash chain
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from s1aip.models import FakeBackend, ModelError, OllamaBackend
from s1aip.prompts import PromptError, PromptStore
from s1aip.trace import TraceLog

from .derive import Deriver
from .extract import extract
from .project import ProjectError, load
from .srs import TemplateError, build, dumps, load_template, render
from .store import StoreError, publish

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_MODEL = "qwen2.5:7b"


def fake_reply(messages: list[dict]) -> str:
    """A stand-in model: allocates each system requirement as one software requirement,
    restating it, so the pipeline runs end to end with no model installed."""
    ask = json.loads(messages[1]["content"])
    req = ask["system_requirement"]
    text = req["text"]
    for subject in ("The system shall", "The gateway shall", "The platform shall"):
        text = text.replace(subject, "The software shall", 1)
    return json.dumps(
        {
            "allocated_to_software": True,
            "reason": "",
            "requirements": [{"statement": text, "verification": "Test", "sources": [req["id"]]}],
        }
    )


def cmd_extract(args: argparse.Namespace) -> int:
    project = load(args.project)
    ex = extract(project.sources)
    for r in ex.requirements.values():
        print(f"{r.kind:5} {r.id:14} {r.source}:{r.line}  {r.text}")
    for d in ex.decisions:
        print(f"MOM   {d.id:22} applies to {', '.join(d.refs) or 'nothing named'}: {d.text}")
    for w in ex.warnings:
        print(f"warning: {w}")
    for e in ex.errors:
        print(f"error: {e}")
    return 1 if ex.errors else 0


def cmd_srs(args: argparse.Namespace) -> int:
    project = load(args.project)
    ex = extract(project.sources)
    if ex.errors:
        for e in ex.errors:
            print(f"error: {e}", file=sys.stderr)
        return 1
    template = load_template(args.template, project)
    prompt = PromptStore(args.prompts).resolve(args.prompt)
    backend = FakeBackend(reply_fn=fake_reply) if args.fake else OllamaBackend(args.ollama)
    deriver = Deriver(backend, args.model, prompt, TraceLog(args.trace), project.id)
    sysrs = ex.of_kind("SYSRS")
    print(
        f"{project.name}: {len(sysrs)} system requirements, {len(ex.of_kind('IRS'))} interface requirements, "
        f"{len(ex.decisions)} decisions; model {deriver.info.name}"
    )
    record = build(project, ex, deriver, template)
    c = record["checks"]
    files = {"SRS.json": dumps(record), "SRS.md": render(record, project, template)}
    inputs = ", ".join(f"{i['name']} {i['sha256'][:12]}" for i in record["inputs"])
    g = record["generated_by"]
    message = (
        f"Generated from {inputs}.\n"
        f"Model {g['model']['name']} ({g['model']['digest'][:12]}), prompt {g['prompt']['ref']}, "
        f"template {g['template']['name']} ({g['template']['sha256'][:12]}), {g['tool']}.\n"
        f"Checks: {len(c['errors'])} errors, {len(c['warnings'])} warnings."
    )
    published = publish(args.store, project.id, "SRS", files, message)
    print(
        f"  {c['software_requirements']} software requirements: {c['allocated']} system requirements allocated, "
        f"{c['not_allocated']} not, {c['needs_review']} needing review"
    )
    for e in c["errors"]:
        print(f"  error: {e}")
    for w in c["warnings"]:
        print(f"  warning: {w}")
    state = "new version" if published.changed else "unchanged"
    print(f"  {published.tag} ({state}) at {Path(args.store) / project.id}, commit {published.commit[:12]}")
    return 0 if c["passed"] else 2


def cmd_trace(args: argparse.Namespace) -> int:
    result = TraceLog(args.trace).verify()
    if result.ok:
        print(f"trace log holds: {result.count} records, head {result.head}")
        return 0
    print(f"trace log broken at line {result.line}: {result.problem}", file=sys.stderr)
    return 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="s1asd", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--trace", type=Path, default=Path(os.environ.get("S1ASD_TRACE", "var/trace.jsonl")))
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("extract", help="list the requirements and decisions the sources hold")
    p.add_argument("project", type=Path)
    p.set_defaults(func=cmd_extract)

    p = sub.add_parser("srs", help="draft the SRS and version it")
    p.add_argument("project", type=Path)
    p.add_argument("--store", type=Path, required=True, help="git repository the documents are versioned in")
    p.add_argument("--model", default=os.environ.get("S1ASD_MODEL", DEFAULT_MODEL))
    p.add_argument("--ollama", default=os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434"))
    p.add_argument("--fake", action="store_true", help="a stand-in model, for tests and demos without Ollama")
    p.add_argument("--template", type=Path, default=ROOT / "templates" / "srs.toml")
    p.add_argument("--prompts", type=Path, default=ROOT / "prompts")
    p.add_argument("--prompt", default="srs-derive")
    p.set_defaults(func=cmd_srs)

    p = sub.add_parser("trace", help="check the trace log")
    p.add_argument("action", choices=["verify"])
    p.set_defaults(func=cmd_trace)

    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except (ProjectError, TemplateError, PromptError, StoreError, ModelError) as e:
        print(f"s1asd: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
