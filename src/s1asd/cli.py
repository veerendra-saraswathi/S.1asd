"""s1asd: engineering documents from requirements, drafted by a local model and traced.

s1asd extract PROJECT                  what the sources hold, without a model
s1asd srs PROJECT --store DIR          draft the SRS and version it in DIR
s1asd srs PROJECT --store DIR --fake   the same with a stand-in model (no Ollama)
s1asd code PROJECT                     what the project's code holds, without a model
s1asd sdd PROJECT --store DIR          draft the SDD from the latest SRS and the code, and version it
s1asd icd PROJECT --store DIR          the ICD from the interfaces' contracts, the SDD and the code
s1asd stp PROJECT --store DIR          the test plan: which of the code's tests verify each requirement
s1asd str PROJECT --store DIR          the test report: run the tests, a verdict for each requirement
s1asd str PROJECT --store DIR --s2     the same, under the plan's approval if S2 holds it baselined
s1asd file PROJECT --store DIR         file the SRS, SDD, ICD, STP and STR into S2 as drafts (S.1asd's account)
s1asd baseline PROJECT --store DIR [--kind STP]  ask for a document's baseline, as a person (S2_TOKEN)
s1asd apply-pack PACK                  apply a pack to S2 (S2_TOKEN of an ontology admin)
s1asd eval run [--suite S] [--fake]    draft each suite's SRS and grade it against its key
s1asd eval gate [--offline]            refuse a prompt, model or code change that scores worse
s1asd eval accept                      make the current results the baseline (a person's call)
s1asd review PROJECT --store DIR       a review sheet (CSV) for the latest SRS (--kind STP: the test plan)
s1asd stp PROJECT --store DIR --review SHEET   the next plan, as a person's review of the latest left it
s1asd review-score SHEET               score a filled-in review sheet
s1asd trace verify                     check the trace log's hash chain
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from s1aip.models import FakeBackend, ModelError, OllamaBackend
from s1aip.prompts import PromptError, PromptStore
from s1aip.trace import TraceLog

from . import evals, icd, ontology, plan_review, sdd, verification
from .asking import Asker
from .code import CodeError
from .derive import Deriver
from .design import load_design
from .extract import extract
from .file import DownstreamFiler, FileError, doc_id, latest, request_baseline, version_of, versioned
from .project import ProjectError, load
from .review import ReviewError, score, sheet
from .srs import TemplateError, build, dumps, load_template, render
from .store import StoreError, publish

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_MODEL = "qwen2.5:7b"


def fake_reply(messages: list[dict]) -> str:
    """A stand-in model: allocates each system requirement as one software requirement,
    restating it, so the pipeline runs end to end with no model installed."""
    ask = json.loads(messages[1]["content"])
    if "software_requirement" in ask:
        return json.dumps(sdd.fake_reply(ask))
    if "requirement_to_verify" in ask or "test_check" in ask:
        return json.dumps(verification.fake_reply(ask))
    if "interface" in ask or "pair" in ask:
        return json.dumps(icd.fake_reply(ask))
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


def cmd_code(args: argparse.Namespace) -> int:
    project = load(args.project)
    code = load_design(project).read_code()
    state = f"{code.commit[:12]}{' (uncommitted changes)' if code.dirty else ''}" if code.commit else "no git"
    print(f"{code.language} module {code.module} at {state}, source {code.sha256[:12]}")
    for p in code.packages.values():
        kind = "command" if p.command else "package"
        print(f"  {p.path:40} {kind:7} {len(p.files):2} files {p.lines:5} lines  {p.summary[:70]}")
        if p.imports:
            print(f"  {'':40} uses {', '.join(p.imports)}")
        for f in p.flags:
            env = f" ${f.env}" if f.env else ""
            print(f"  {'':40} -{f.name}{env} = {f.default!r}")
    return 0


def _design_template(args: argparse.Namespace, project, kind: str, contents: tuple[str, ...]):
    path = args.template or ROOT / "templates" / f"{kind.lower()}.toml"
    return load_template(path, project, kind, contents)


def _version(args, project, kind: str, record: dict, md: str, message: str):
    files = {f"{kind}.json": dumps(record), f"{kind}.md": md}
    published = publish(args.store, project.id, kind, files, message)
    state = "new version" if published.changed else "unchanged"
    print(f"  {published.tag} ({state}) at {Path(args.store) / project.id}, commit {published.commit[:12]}")


def _report(c: dict) -> None:
    for e in c["errors"]:
        print(f"  error: {e}")
    for w in c["warnings"]:
        print(f"  warning: {w}")


def cmd_sdd(args: argparse.Namespace) -> int:
    project = load(args.project)
    code = load_design(project).read_code()
    srs, srs_tag, srs_commit = latest(args.store, project.id)
    srs_sha = sdd.sha256((Path(args.store) / project.id / "SRS.json").read_text(encoding="utf-8"))
    template = _design_template(args, project, "SDD", sdd.CONTENTS)
    asker = Asker(
        _backend(args),
        args.model,
        PromptStore(args.prompts).resolve(args.prompt or "sdd-allocate"),
        TraceLog(args.trace),
        project.id,
    )
    print(
        f"{project.name}: {len(srs['software_requirements'])} software requirements from {srs_tag}, "
        f"{len(code.packages)} components at {code.commit[:12] or 'no git'}; model {asker.info.name}"
    )
    record = sdd.build(project, srs, srs_tag, srs_commit, srs_sha, code, asker, template)
    c = record["checks"]
    print(
        f"  {c['allocated']} requirements placed in components, {c['unimplemented']} in none, "
        f"{c['needs_review']} needing review"
    )
    _report(c)
    g = record["generated_by"]
    _version(
        args,
        project,
        "SDD",
        record,
        sdd.render(record, project, template),
        f"Generated from {srs_tag} ({srs_commit[:12]}) and {code.module} at {code.commit[:12] or 'no git'}"
        f"{' with uncommitted changes' if code.dirty else ''} (source {code.sha256[:12]}).\n"
        f"Model {g['model']['name']} ({g['model']['digest'][:12]}), prompt {g['prompt']['ref']}, "
        f"template {g['template']['name']} ({g['template']['sha256'][:12]}), {g['tool']}.\n"
        f"Checks: {len(c['errors'])} errors, {len(c['warnings'])} warnings.",
    )
    return 0 if c["passed"] else 2


def cmd_icd(args: argparse.Namespace) -> int:
    project = load(args.project)
    design = load_design(project)
    code = design.read_code()
    srs, _, _ = latest(args.store, project.id)
    record_sdd, sdd_tag, sdd_commit = latest(args.store, project.id, "SDD")
    if record_sdd["inputs"]["code"]["sha256"] != code.sha256:
        raise FileError(f"the code has changed since {sdd_tag} described it: run `s1asd sdd` first")
    template = _design_template(args, project, "ICD", icd.CONTENTS)
    asker = verifier = None
    if not args.no_review:
        store, backend, log = PromptStore(args.prompts), _backend(args), TraceLog(args.trace)
        asker = Asker(backend, args.model, store.resolve(args.prompt or "icd-review"), log, project.id)
        verifier = Asker(backend, args.model, store.resolve("icd-verify"), log, project.id)
    print(f"{project.name}: {len(design.interfaces)} interfaces, from {sdd_tag}")
    record = icd.build(project, design, srs, record_sdd, sdd_tag, sdd_commit, code, asker, template, verifier)
    c = record["checks"]
    print(
        f"  {c['with_contract']} with a contract, {c['types_checked']} code types checked against it, "
        f"{c['conflicts']} conflicts found, {c['set_aside']} set aside on a second look"
    )
    _report(c)
    g = record["generated_by"]
    model = (
        f"Model {g['model']['name']} ({g['model']['digest'][:12]}), prompt {g['prompt']['ref']}"
        if "model" in g
        else "No model"
    )
    _version(
        args,
        project,
        "ICD",
        record,
        icd.render(record, project, template),
        f"Generated from {sdd_tag} ({sdd_commit[:12]}) and the interfaces' contracts.\n"
        f"{model}, template {g['template']['name']} ({g['template']['sha256'][:12]}), {g['tool']}.\n"
        f"Checks: {len(c['errors'])} errors, {len(c['warnings'])} warnings.",
    )
    return 0 if c["passed"] else 2


def _same_code(record: dict, tag: str, code, tests: bool = False) -> None:
    have = record["inputs"]["code"]
    if have["sha256"] != code.sha256 or (tests and have.get("tests_sha256") != code.tests_sha256):
        raise FileError(f"the code has changed since {tag} was drawn: draw it again first")


def _reviewer() -> str:
    name = subprocess.run(["git", "config", "user.name"], capture_output=True, text=True, check=False).stdout
    return name.strip() or os.environ.get("USER", "a reviewer")


def cmd_stp_review(args: argparse.Namespace, project, code) -> int:
    """The next plan from a person's review of the latest: no model."""
    record, tag, commit = latest(args.store, project.id, "STP")
    _same_code(record, tag, code, tests=True)
    rows, sha = plan_review.read(args.review)
    reviewer = args.reviewer or _reviewer()
    out = plan_review.revise(record, tag, commit, rows, sha, reviewer, args.review.name)
    out["checks"] = verification.plan_checks(out)
    r, c = out["generated_by"]["review"], out["checks"]
    print(
        f"{project.name}: {tag} as reviewed by {reviewer}: {r['accepted']} accepted, {r['rejected']} rejected, "
        f"{r['added']} added; {c['by_test']} requirements with tests, {c['untested']} with none"
    )
    _report(c)
    template = _design_template(args, project, "STP", verification.STP_CONTENTS)
    _version(
        args,
        project,
        "STP",
        out,
        verification.render_plan(out, project, template),
        f"{tag} as reviewed by {reviewer} (sheet {sha[:12]}): {r['accepted']} accepted, "
        f"{r['rejected']} rejected, {r['added']} added. No model.",
    )
    return 0


def cmd_stp(args: argparse.Namespace) -> int:
    project = load(args.project)
    code = load_design(project).read_code()
    if args.review:
        return cmd_stp_review(args, project, code)
    srs, srs_tag, srs_commit = latest(args.store, project.id)
    record_sdd, sdd_tag, sdd_commit = latest(args.store, project.id, "SDD")
    _same_code(record_sdd, sdd_tag, code)
    template = _design_template(args, project, "STP", verification.STP_CONTENTS)
    store, backend, log = PromptStore(args.prompts), _backend(args), TraceLog(args.trace)
    asker = Asker(backend, args.model, store.resolve(args.prompt or "stp-plan"), log, project.id)
    confirmer = Asker(backend, args.model, store.resolve("stp-confirm"), log, project.id)
    print(
        f"{project.name}: {len(srs['software_requirements'])} software requirements, "
        f"{len(code.tests)} tests in the code; model {asker.info.name}"
    )
    record = verification.build_plan(
        project,
        srs,
        (srs_tag, srs_commit),
        record_sdd,
        (sdd_tag, sdd_commit),
        code,
        asker,
        template,
        confirmer,
    )
    c = record["checks"]
    print(
        f"  {c['by_test']} requirements with tests, {c['untested']} with none, {c['by_person']} by a person, "
        f"{c['needs_review']} needing review; {c['dropped']} tests dropped on reading their source"
    )
    _report(c)
    g = record["generated_by"]
    _version(
        args,
        project,
        "STP",
        record,
        verification.render_plan(record, project, template),
        f"Generated from {srs_tag}, {sdd_tag} and the tests at {code.commit[:12] or 'no git'} "
        f"(tests {code.tests_sha256[:12]}).\n"
        f"Model {g['model']['name']} ({g['model']['digest'][:12]}), prompt {g['prompt']['ref']}, {g['tool']}.\n"
        f"Checks: {len(c['errors'])} errors, {len(c['warnings'])} warnings.",
    )
    return 0 if c["passed"] else 2


def cmd_str(args: argparse.Namespace) -> int:
    project = load(args.project)
    design = load_design(project)
    code = design.read_code()
    stp, stp_tag, stp_commit = latest(args.store, project.id, "STP")
    _same_code(stp, stp_tag, code, tests=True)
    template = _design_template(args, project, "STR", verification.STR_CONTENTS)
    if args.results:
        output, run = verification.read_results(args.results)
        print(f"{project.name}: results from {args.results}")
    else:
        print(f"{project.name}: running the tests ...", flush=True)
        output, run = verification.run_go_test(code, design.include)
    approval = plan_approval(args, project.id, stp_tag) if args.s2 else None
    record = verification.build_report(
        project, stp, (stp_tag, stp_commit), code, output, run, template, approval
    )
    c = record["checks"]
    v = c["verdicts"]
    print(
        f"  {c['tests_run']} tests: {c['passed_tests']} passed, {c['failed_tests']} failed, "
        f"{c['skipped_tests']} skipped"
    )
    print("  " + ", ".join(f"{k} {n}" for k, n in v.items()))
    _report(c)
    _version(
        args,
        project,
        "STR",
        record,
        verification.render_report(record, project, template),
        f"Test report for {stp_tag}: {', '.join(f'{k} {n}' for k, n in v.items())}.\n"
        f"{run.get('command') or run.get('file')}, results {record['inputs']['run']['results_sha256'][:12]}.",
    )
    return 0 if c["passed"] and not v["FAILED"] and not v["NOT_RUN"] else 2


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


def plan_approval(args: argparse.Namespace, project: str, stp_tag: str) -> dict | None:
    """S2's record of a person's approval of the plan, at the revision the report uses."""
    onto = ontology.Ontology.connect(args.api, drafter_token(args))
    plan_id = doc_id(project, "STP")
    try:
        plan = onto.engineering_document.get(plan_id)
    except ontology.S2Error as e:
        if e.status != 404:
            raise
        print(f"  S2 holds no {plan_id}: the plan is not approved")
        return None
    if plan.status == "BASELINED" and plan.revision == version_of(stp_tag):
        print(f"  the plan is approved: {plan_id} {plan.revision} is baselined in S2")
        return {"source": "S2", "document": plan_id, "revision": plan.revision}
    print(
        f"  S2 holds {plan_id} {plan.status} at {plan.revision}, not baselined at {version_of(stp_tag)}: not approved"
    )
    return None


def cmd_file(args: argparse.Namespace) -> int:
    project = load(args.project)
    srs, tag, commit = latest(args.store, project.id)
    onto = ontology.Ontology.connect(args.api, drafter_token(args))
    filer = DownstreamFiler(onto)
    f = filer.file(srs, tag, commit)
    print(f"{tag} ({commit[:12]}) filed in S2 as {f.document_id}")
    print(
        f"  {len(f.created)} created, {len(f.revised)} revised, {f.unchanged} unchanged, "
        f"{len(f.linked)} derivations linked, {len(f.superseded)} superseded"
    )
    for line in f.for_a_person:
        print(f"  for a person: {line}")
    have = onto.engineering_document.get(f.document_id)
    if have.status == "BASELINED" and have.revision == version_of(tag):
        print(f"  {f.document_id} {have.revision} is baselined")
    elif srs["checks"]["passed"]:
        print(
            f"  next: a person asks for the baseline (S2_TOKEN=... s1asd baseline {args.project} --store {args.store}),"
            " and a second person approves it in S2"
        )
    else:
        print(f"  its checks have {len(srs['checks']['errors'])} errors: no baseline until they are resolved")
    d = filer.file_all(project.id, project.name, versioned(args.store, project.id))
    if d.filed or d.for_a_person:
        print(
            f"{', '.join(d.filed) or 'no other document'} filed: {len(d.created)} created, {len(d.revised)} revised, "
            f"{d.unchanged} unchanged, {len(d.linked)} bases linked, {len(d.verified)} requirements recorded as verified"
        )
    for line in d.for_a_person:
        print(f"  for a person: {line}")
    return 0


def cmd_baseline(args: argparse.Namespace) -> int:
    project = load(args.project)
    record, tag, commit = latest(args.store, project.id, args.kind)
    onto = ontology.Ontology.connect(args.api, person_token())
    ex = request_baseline(onto, record, tag, commit, args.kind)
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


def _backend(args: argparse.Namespace):
    return FakeBackend(reply_fn=fake_reply) if args.fake else OllamaBackend(args.ollama)


def _prompt(args: argparse.Namespace):
    return PromptStore(args.prompts).resolve(args.prompt)


def cmd_eval_run(args: argparse.Namespace) -> int:
    prompt = _prompt(args)
    backend = _backend(args)
    results = args.results or (ROOT / "var" / "evals-fake" if args.fake else ROOT / "evals" / "results")
    chosen = [s for s in evals.suites() if not args.suite or s.name in args.suite]
    if not chosen:
        raise evals.EvalError(f"no suite named {', '.join(args.suite)}")
    for suite in chosen:
        print(f"{suite.name}: {prompt.ref} on {args.model} ...", flush=True)
        path, r = evals.run(
            suite,
            backend,
            args.model,
            prompt,
            TraceLog(args.trace),
            results,
            lambda p: load_template(args.template, p),
        )
        sc = r["scores"]
        print(
            f"  allocation {sc['allocation']:.2f}  citations {sc['citations']:.2f}  facts {sc['facts']:.2f}  "
            f"needs review {sc['needs_review']}  first pass {sc['first_pass']:.2f}"
        )
        for i in r["items"]:
            misses = []
            if i["allocated"] != i["expected_allocated"]:
                misses.append("allocated" if i["allocated"] else "not allocated")
            misses += [f"cites no {c}" for c in i["missing_citations"]]
            misses += [f"says no {f!r}" for f in i["missing_facts"]]
            if i["problems"]:
                misses.append("needs review")
            if misses:
                print(f"  {i['id']}: {'; '.join(misses)}")
        print(f"  {path.relative_to(ROOT) if path.is_relative_to(ROOT) else path}")
    return 0


def cmd_eval_gate(args: argparse.Namespace) -> int:
    prompt = _prompt(args)
    digest = None if args.offline else OllamaBackend(args.ollama).describe(args.model).digest
    verdicts = evals.gate(ROOT, prompt, args.model, digest)
    for v in verdicts:
        if v.result:
            sc = v.result["scores"]
            line = (
                f"allocation {sc['allocation']:.2f}, citations {sc['citations']:.2f}, facts {sc['facts']:.2f}, "
                f"{sc['needs_review']} for review"
            )
        else:
            line = "no result"
        print(f"{'pass' if v.passed else 'FAIL'}  {v.suite}: {line}")
        for reason in v.reasons:
            print(f"      {reason}")
    ok = all(v.passed for v in verdicts)
    print(f"gate {'passes' if ok else 'refuses'} {prompt.ref} on {args.model}")
    return 0 if ok else 1


def cmd_eval_accept(args: argparse.Namespace) -> int:
    prompt = _prompt(args)
    baseline = evals.accept(ROOT, prompt, args.model)
    for name, b in baseline["suites"].items():
        sc = b["scores"]
        print(
            f"{name}: allocation {sc['allocation']:.2f}, citations {sc['citations']:.2f}, "
            f"facts {sc['facts']:.2f}, {sc['needs_review']} for review"
        )
    print(f"evals/baseline.json now holds {prompt.ref} on {args.model}: commit it")
    return 0


def cmd_review(args: argparse.Namespace) -> int:
    project = load(args.project)
    record, tag, commit = latest(args.store, project.id, args.kind)
    out = args.out or Path(f"review-{tag}.csv")
    if args.kind == "STP":
        out.write_text(plan_review.sheet(record, tag), encoding="utf-8")
        print(
            f"{out}: {tag} ({commit[:12]}); answer accept (yes/no, a comment for no) on every row, add rows for "
            f"tests it missed, then s1asd stp {args.project} --store {args.store} --review {out}"
        )
        return 0
    out.write_text(sheet(record), encoding="utf-8")
    print(f"{out}: {tag} ({commit[:12]}); fill in correct and traced (yes/no), then s1asd review-score {out}")
    return 0


def cmd_review_score(args: argparse.Namespace) -> int:
    s = score(args.sheet)
    print(f"{s.reviewed} of {s.rows} rows reviewed")
    if s.reviewed:
        print(f"  correct {s.correct}/{s.reviewed} ({s.correct / s.reviewed:.0%})")
        print(f"  traced  {s.traced}/{s.reviewed} ({s.traced / s.reviewed:.0%})")
    for w in s.wrong:
        print(f"  wrong: {w}")
    for u in s.unanswered:
        print(f"  not reviewed: {u}")
    return 0 if not s.unanswered else 2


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

    p = sub.add_parser("code", help="list what the project's code holds")
    p.add_argument("project", type=Path)
    p.set_defaults(func=cmd_code)

    for kind, func, helptext in (
        ("sdd", cmd_sdd, "draft the SDD from the latest SRS and the code"),
        ("icd", cmd_icd, "build the ICD from the contracts, the SDD and the code"),
        ("stp", cmd_stp, "draft the test plan from the SRS, the SDD and the code's tests"),
        ("str", cmd_str, "run the tests and report a verdict for each requirement"),
    ):
        p = sub.add_parser(kind, help=helptext)
        p.add_argument("project", type=Path)
        p.add_argument("--store", type=Path, required=True)
        p.add_argument("--model", default=os.environ.get("S1ASD_MODEL", DEFAULT_MODEL))
        p.add_argument("--ollama", default=os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434"))
        p.add_argument(
            "--fake", action="store_true", help="a stand-in model, for tests and demos without Ollama"
        )
        p.add_argument("--template", type=Path)
        p.add_argument("--prompts", type=Path, default=ROOT / "prompts")
        p.add_argument("--prompt")
        if kind == "icd":
            p.add_argument(
                "--no-review", action="store_true", help="no model: the contract tables and checks only"
            )
        if kind == "stp":
            p.add_argument(
                "--review", type=Path, help="a filled-in plan review sheet: the next plan, no model"
            )
            p.add_argument("--reviewer", help="who reviewed it (default: git user.name)")
        if kind == "str":
            p.add_argument(
                "--results", type=Path, help="read `go test -json` output instead of running the tests"
            )
            p.add_argument(
                "--s2",
                action="store_true",
                help="read the plan's approval from S2 (S.1asd's account): under it, passing tests verify",
            )
            s2_args(p)
        p.set_defaults(func=func)

    p = sub.add_parser("file", help="file the latest SRS, and the documents drawn from it, into S2 as drafts")
    p.add_argument("project", type=Path)
    p.add_argument("--store", type=Path, required=True)
    s2_args(p)
    p.set_defaults(func=cmd_file)

    p = sub.add_parser("baseline", help="ask for a filed document's baseline, as a person")
    p.add_argument("project", type=Path)
    p.add_argument("--store", type=Path, required=True)
    p.add_argument("--kind", default="SRS", choices=("SRS", "SDD", "ICD", "STP", "STR"))
    s2_args(p)
    p.set_defaults(func=cmd_baseline)

    p = sub.add_parser("apply-pack", help="apply a pack to S2, as an ontology admin")
    p.add_argument("pack", type=Path)
    s2_args(p)
    p.set_defaults(func=cmd_apply_pack)

    def model_args(p: argparse.ArgumentParser) -> None:
        p.add_argument("--model", default=os.environ.get("S1ASD_MODEL", DEFAULT_MODEL))
        p.add_argument("--ollama", default=os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434"))
        p.add_argument("--prompts", type=Path, default=ROOT / "prompts")
        p.add_argument("--prompt", default="srs-derive", help="srs-derive (latest) or srs-derive@N")

    ev = sub.add_parser("eval", help="grade drafts against answer keys, and gate on the grades")
    evsub = ev.add_subparsers(dest="eval_command", required=True)
    p = evsub.add_parser("run", help="draft each suite's SRS and grade it")
    model_args(p)
    p.add_argument("--suite", action="append", help="only this suite (repeatable)")
    p.add_argument(
        "--fake", action="store_true", help="a stand-in model: its results never count in the gate"
    )
    p.add_argument("--template", type=Path, default=ROOT / "templates" / "srs.toml")
    p.add_argument("--results", type=Path, help="where results go (default evals/results)")
    p.set_defaults(func=cmd_eval_run)
    p = evsub.add_parser("gate", help="pass only if no suite scores below the accepted baseline")
    model_args(p)
    p.add_argument("--offline", action="store_true", help="any digest of the model (CI, with no Ollama)")
    p.set_defaults(func=cmd_eval_gate)
    p = evsub.add_parser("accept", help="make the current results the baseline: a person's decision")
    model_args(p)
    p.set_defaults(func=cmd_eval_accept)

    p = sub.add_parser("review", help="a review sheet (CSV) for the latest SRS, or test plan")
    p.add_argument("project", type=Path)
    p.add_argument("--store", type=Path, required=True)
    p.add_argument("--kind", default="SRS", choices=("SRS", "STP"))
    p.add_argument("--out", type=Path)
    p.set_defaults(func=cmd_review)
    p = sub.add_parser("review-score", help="score a filled-in review sheet")
    p.add_argument("sheet", type=Path)
    p.set_defaults(func=cmd_review_score)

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
    except (
        ProjectError,
        TemplateError,
        PromptError,
        StoreError,
        ModelError,
        FileError,
        ReviewError,
        evals.EvalError,
        CodeError,
        icd.ICDError,
        verification.RunError,
    ) as e:
        print(f"s1asd: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
