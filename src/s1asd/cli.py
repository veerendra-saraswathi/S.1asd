"""s1asd: engineering documents from requirements, drafted by a local model and traced.

s1asd extract PROJECT                  what the sources hold, without a model
s1asd srs PROJECT --store DIR          draft the SRS and version it in DIR
s1asd srs PROJECT --store DIR --fake   the same with a stand-in model (no Ollama)
s1asd file PROJECT --store DIR         file the latest SRS into S2 as drafts (S.1asd's account)
s1asd baseline PROJECT --store DIR     ask for its baseline, as a person (S2_TOKEN)
s1asd apply-pack PACK                  apply a pack to S2 (S2_TOKEN of an ontology admin)
s1asd trace verify                     check the trace log's hash chain
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from s1aip.models import FakeBackend, ModelError, OllamaBackend
from s1aip.prompts import PromptError, PromptStore
from s1aip.trace import TraceLog

from . import ontology
from .derive import Deriver
from .extract import extract
from .file import FileError, Filer, latest, request_baseline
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


def _post(url: str, data: bytes, headers: dict[str, str]) -> dict:
    req = urllib.request.Request(url, data=data, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read())
    except urllib.error.HTTPError as e:
        raise FileError(f"{url}: HTTP {e.code}: {e.read().decode(errors='replace')[:300]}") from e
    except urllib.error.URLError as e:
        raise FileError(f"{url}: {e.reason}") from e


def drafter_token(args: argparse.Namespace) -> str:
    """S.1asd's own service account (client credentials). The secret comes from the
    environment; the default is the Compose stack's (S2's keycloak-clients/s1asd.json)."""
    form = {
        "grant_type": "client_credentials",
        "client_id": args.client_id,
        "client_secret": os.environ.get("S1ASD_SECRET", "s1asd-dev-secret"),
    }
    reply = _post(args.token_url, urllib.parse.urlencode(form).encode(), {})
    return reply["access_token"]


def person_token() -> str:
    token = os.environ.get("S2_TOKEN", "")
    if not token:
        raise FileError("set S2_TOKEN to your own S2 token (in S2: make -s token AS=operator)")
    return token


def cmd_file(args: argparse.Namespace) -> int:
    project = load(args.project)
    srs, tag, commit = latest(args.store, project.id)
    onto = ontology.Ontology.connect(args.api, drafter_token(args))
    f = Filer(onto).file(srs, tag, commit)
    print(f"{tag} ({commit[:12]}) filed in S2 as {f.document_id}")
    print(
        f"  {len(f.created)} created, {len(f.revised)} revised, {f.unchanged} unchanged, "
        f"{len(f.linked)} derivations linked, {len(f.superseded)} superseded"
    )
    for line in f.for_a_person:
        print(f"  for a person: {line}")
    if srs["checks"]["passed"]:
        print(
            f"  next: a person asks for the baseline (S2_TOKEN=... s1asd baseline {args.project} --store {args.store}),"
            " and a second person approves it in S2"
        )
    else:
        print(f"  its checks have {len(srs['checks']['errors'])} errors: no baseline until they are resolved")
    return 0


def cmd_baseline(args: argparse.Namespace) -> int:
    project = load(args.project)
    srs, tag, commit = latest(args.store, project.id)
    onto = ontology.Ontology.connect(args.api, person_token())
    ex = request_baseline(onto, srs, tag, commit)
    print(
        f"baselineDocument {ex.parameters['documentId']} {ex.parameters['revision']}: {ex.status} (execution {ex.id})"
    )
    if ex.status == "pending_approval":
        print("  a second person approves or rejects it in S2's Approvals")
    return 0


def cmd_apply_pack(args: argparse.Namespace) -> int:
    body = args.pack.read_bytes()
    reply = _post(
        f"{args.api.rstrip('/')}/v1/ontology/packs:apply",
        body,
        {"Authorization": f"Bearer {person_token()}", "Content-Type": "application/json"},
    )
    print(f"applied {reply.get('name', args.pack)} {reply.get('version', '')}")
    return 0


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

    def s2_args(p: argparse.ArgumentParser) -> None:
        p.add_argument("--api", default=os.environ.get("S2_API", "http://localhost:8000"))
        p.add_argument(
            "--token-url",
            default=os.environ.get(
                "S2_TOKEN_URL", "http://localhost:8080/realms/s2/protocol/openid-connect/token"
            ),
        )
        p.add_argument("--client-id", default="s1asd", help="S.1asd's Keycloak client (service account)")

    p = sub.add_parser("file", help="file the latest SRS into S2 as drafts")
    p.add_argument("project", type=Path)
    p.add_argument("--store", type=Path, required=True)
    s2_args(p)
    p.set_defaults(func=cmd_file)

    p = sub.add_parser("baseline", help="ask for the filed SRS's baseline, as a person")
    p.add_argument("project", type=Path)
    p.add_argument("--store", type=Path, required=True)
    s2_args(p)
    p.set_defaults(func=cmd_baseline)

    p = sub.add_parser("apply-pack", help="apply a pack to S2, as an ontology admin")
    p.add_argument("pack", type=Path)
    s2_args(p)
    p.set_defaults(func=cmd_apply_pack)

    p = sub.add_parser("trace", help="check the trace log")
    p.add_argument("action", choices=["verify"])
    p.set_defaults(func=cmd_trace)

    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except ontology.S2Error as e:
        reasons = "".join(f"\n  - {r}" for r in e.reasons)
        print(f"s1asd: {e}{reasons}", file=sys.stderr)
        return 1
    except (ProjectError, TemplateError, PromptError, StoreError, ModelError, FileError) as e:
        print(f"s1asd: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
