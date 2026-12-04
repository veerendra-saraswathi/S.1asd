"""The Software Test Plan and the Software Test Report.

STP: for each software requirement verified by Test, the model is shown the requirement,
the components the SDD placed it in, and every test in the code (its name, package and
doc comment), and asked which tests verify it. Its answer is checked:

  every test it names exists in the code
  it names at least one, or says why none does (an untested requirement)
  its rationale states no number that the requirement or those tests do not

A requirement verified by Analysis, Inspection or Demonstration is not asked about: the
plan says a person verifies it, and records the result.

STR: no model. The tests are run (`go test -json`) or a run's output is read, and each
requirement's verdict follows from the plan and the results:

  VERIFIED     every test the plan names for it passed, and one checks all of it
  PARTLY_VERIFIED  they passed, but none is judged to check all of it (until a person approves the plan)
  FAILED       one of them failed
  NOT_RUN      one of them did not run (skipped, or missing from the run)
  NOT_TESTED   the plan names no test for it
  BY_PERSON    verified by Analysis, Inspection or Demonstration: a person records it

A plan a person has approved (baselined in S2, at the revision the report uses) settles
what the model could only suggest: its tests are the ones that verify each requirement.
Under an approved plan, passing tests give VERIFIED; the report says the plan's approval
is its basis.

The report names the code revision, the toolchain, when it ran and the hash of the
results, so the verdicts can be traced to the run that produced them.
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import subprocess
from datetime import UTC, datetime
from pathlib import Path

from . import __version__
from .asking import Asker
from .code import Code
from .derive import _SHALL, numbers
from .project import Project
from .srs import Template

STP_SCHEMA = "s1asd.stp/v1"
STR_SCHEMA = "s1asd.str/v1"
STP_CONTENTS = ("references", "inventory", "plan", "traceability", "checks")
STR_CONTENTS = ("references", "summary", "verdicts", "failures", "untraced", "checks")
VERDICTS = ("VERIFIED", "PARTLY_VERIFIED", "FAILED", "NOT_RUN", "NOT_TESTED", "BY_PERSON")
COVERS = ("all", "part", "none")


class RunError(Exception):
    pass


def _words(name: str) -> str:
    """TestFlushBuildsContractMessage -> 'flush builds contract message'."""
    return re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", name.removeprefix("Test")).lower()


# --- the plan ------------------------------------------------------------------------------


def plan_question(req: dict, components: list[str], code: Code) -> dict:
    return {
        "requirement_to_verify": {
            "id": req["id"],
            "statement": req["statement"],
            "verification": req["verification"],
            "implemented_in": components,
        },
        "tests": [
            {"id": t.id, "reads_as": _words(t.name), **({"doc": t.doc} if t.doc else {})} for t in code.tests
        ],
    }


def check_plan(answer: dict, req: dict, code: Code) -> tuple[dict, list[str]]:
    empty = {"tests": [], "rationale": "", "reason": ""}
    chosen = answer.get("tests")
    if not isinstance(chosen, list) or not all(isinstance(t, str) for t in chosen):
        return empty, ['"tests" must be a list of test ids']
    known = {t.id: t for t in code.tests}
    chosen = list(dict.fromkeys(t.strip() for t in chosen))
    rationale = re.sub(r"\s+", " ", str(answer.get("rationale") or "")).strip()
    reason = re.sub(r"\s+", " ", str(answer.get("reason") or "")).strip()
    problems = []
    unknown = [t for t in chosen if t not in known]
    if unknown:
        problems.append(f"{', '.join(unknown)} is not a test in the code: use the ids given")
    real = [t for t in chosen if t in known]
    if real and not rationale:
        problems.append('"rationale" must say what each test shows about the requirement')
    if not chosen and not reason:
        problems.append('no test is named, and "reason" does not say why')
    if _SHALL.search(rationale):
        problems.append('the rationale describes the tests: it must not say "shall"')
    facts = req["statement"] + " " + " ".join(f"{t} {_words(known[t].name)} {known[t].doc}" for t in real)
    invented = sorted(numbers(rationale) - numbers(facts))
    if invented:
        problems.append(
            f"the rationale states {', '.join(invented)}, which neither the requirement nor those tests say"
        )
    return {"tests": real, "rationale": rationale, "reason": reason}, problems


def confirm_question(req: dict, test) -> dict:
    return {
        "test_check": {
            "requirement": {"id": req["id"], "statement": req["statement"]},
            "test": {"id": test.id, "source": test.body},
        }
    }


def _code(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def check_confirm(answer: dict, body: str) -> tuple[dict, list[str]]:
    covers = answer.get("covers")
    evidence = _code(str(answer.get("evidence") or ""))
    why = re.sub(r"\s+", " ", str(answer.get("why") or "")).strip()
    problems = []
    if covers not in COVERS:
        problems.append(f'"covers" must be one of {", ".join(COVERS)}')
    elif covers != "none" and (not evidence or evidence not in _code(body)):
        problems.append(
            f'"evidence" must be a line of the test\'s source, copied exactly: {evidence!r} is not'
        )
    if not why:
        problems.append('"why" must say what the test checks, in one sentence')
    return {"covers": covers, "evidence": evidence, "why": why}, problems


def build_plan(
    project: Project,
    srs: dict,
    srs_ref: tuple[str, str],
    sdd: dict,
    sdd_ref: tuple[str, str],
    code: Code,
    asker: Asker,
    template: Template,
    confirmer: Asker | None = None,
) -> dict:
    by_id = {t.id: t for t in code.tests}
    placed = {a["requirement"]: a["components"] for a in sdd["allocations"]}
    plan = []
    for req in srs["software_requirements"]:
        entry = {
            "requirement": req["id"],
            "statement": req["statement"],
            "verification": req["verification"],
            "components": placed.get(req["id"], []),
        }
        if req["verification"] != "Test":
            plan.append(
                entry
                | {
                    "by": "person",
                    "tests": [],
                    "rationale": "",
                    "reason": f"verified by {req['verification'] or 'a method not given'}: a person records it",
                    "problems": [],
                    "attempts": 0,
                    "trace": [],
                }
            )
            continue
        a = asker.ask(
            req["id"],
            plan_question(req, entry["components"], code),
            lambda ans, r=req: check_plan(ans, r, code),
            {"tests": [], "rationale": "", "reason": ""},
        )
        chosen, dropped, coverage = a.value["tests"], [], {}
        if confirmer is not None and not a.problems:
            # A second look, at each test's source: a VERIFIED verdict must rest on a test that
            # checks the requirement. A test the second look cannot confirm is dropped.
            chosen = []
            for t in a.value["tests"]:
                c = confirmer.ask(
                    f"{req['id']}:{t}",
                    confirm_question(req, by_id[t]),
                    lambda ans, b=by_id[t].body: check_confirm(ans, b),
                    {},
                )
                if not c.problems and c.value.get("covers") in ("all", "part"):
                    chosen.append(t)
                    coverage[t] = {k: c.value[k] for k in ("covers", "evidence", "why")}
                else:
                    why = c.value.get("why") or "; ".join(c.problems)
                    dropped.append({"test": t, "why": why, "trace": c.trace})
        value = a.value | {"tests": chosen, "coverage": coverage}
        if dropped and not chosen:
            value["reason"] = "the tests first chosen do not check it, on reading their source"
        plan.append(
            entry
            | {
                "by": "test",
                **value,
                "dropped": dropped,
                "problems": a.problems,
                "attempts": a.attempts,
                "trace": a.trace,
            }
        )
    record = {
        "schema": STP_SCHEMA,
        "project": {"id": project.id, "name": project.name},
        "status": "DRAFT",
        "generated_by": {
            "tool": f"s1asd {__version__}",
            "model": {"backend": asker.info.backend, "name": asker.info.name, "digest": asker.info.digest},
            "prompt": {"ref": asker.prompt.ref, "sha256": asker.prompt.sha256},
            **(
                {"confirm_prompt": {"ref": confirmer.prompt.ref, "sha256": confirmer.prompt.sha256}}
                if confirmer
                else {}
            ),
            "template": {"name": template.path.name, "sha256": template.sha256},
        },
        "inputs": {
            "srs": {"tag": srs_ref[0], "commit": srs_ref[1]},
            "sdd": {"tag": sdd_ref[0], "commit": sdd_ref[1]},
            "code": {
                "module": code.module,
                "commit": code.commit,
                "dirty": code.dirty,
                "sha256": code.sha256,
                "tests_sha256": code.tests_sha256,
            },
        },
        "tests": [
            {"id": t.id, "name": t.name, "package": t.package, "file": t.file, "line": t.line, "doc": t.doc}
            for t in code.tests
        ],
        "plan": plan,
    }
    record["checks"] = plan_checks(record)
    return record


def plan_checks(record: dict) -> dict:
    errors, warnings = [], []
    by_id = {t["id"]: t for t in record["tests"]}
    planned = set()
    for p in record["plan"]:
        if p["problems"]:
            errors.append(
                f"{p['requirement']}: the model's answer still fails after {p['attempts']} attempts: "
                + "; ".join(p["problems"])
            )
        elif p["by"] == "test" and not p["tests"]:
            warnings.append(
                f"{p['requirement']}: no test verifies it ({p['reason']}): write one, or correct the plan"
            )
        for t in p["tests"]:
            planned.add(t)
            if p["components"] and by_id[t]["package"] not in p["components"]:
                warnings.append(
                    f"{p['requirement']}: its test {t} is in {by_id[t]['package']}, but the SDD places it in "
                    f"{', '.join(p['components'])}: one of the two may be wrong"
                )
    untraced = [t for t in by_id if t not in planned]
    if untraced:
        warnings.append(
            f"{len(untraced)} of {len(by_id)} tests verify no requirement in the plan: a requirement may be missing"
        )
    return {
        "software_requirements": len(record["plan"]),
        "by_test": sum(1 for p in record["plan"] if p["by"] == "test" and p["tests"] and not p["problems"]),
        "untested": sum(
            1 for p in record["plan"] if p["by"] == "test" and not p["tests"] and not p["problems"]
        ),
        "dropped": sum(len(p.get("dropped", [])) for p in record["plan"]),
        "by_person": sum(1 for p in record["plan"] if p["by"] == "person"),
        "needs_review": sum(1 for p in record["plan"] if p["problems"]),
        "tests": len(by_id),
        "untraced_tests": untraced,
        "errors": errors,
        "warnings": warnings,
        "passed": not errors,
    }


def fake_reply(question: dict) -> dict:
    """A stand-in: the test whose name shares most words with the requirement."""
    if "test_check" in question:
        first = question["test_check"]["test"]["source"].split("\n", 1)[0]
        return {"covers": "all", "evidence": first, "why": "A stand-in: it confirms every test."}
    words = set(re.findall(r"[a-z]{4,}", question["requirement_to_verify"]["statement"].lower()))
    best = max(question["tests"], key=lambda t: len(words & set(re.findall(r"[a-z]{4,}", t["reads_as"]))))
    return {"tests": [best["id"]], "rationale": f"Its name says what it checks: {best['id']}.", "reason": ""}


# --- running the tests ------------------------------------------------------------------------


def parse_go_test(text: str, module: str) -> tuple[dict[str, dict], list[str]]:
    """Top-level test results from `go test -json` output, by test id, and packages that
    failed without a test (a build failure)."""
    results: dict[str, dict] = {}
    output: dict[str, list[str]] = {}
    package_fail = []
    for line in text.splitlines():
        if not line.startswith("{"):
            continue
        e = json.loads(line)
        pkg = str(e.get("Package", "")).removeprefix(module + "/")
        test = e.get("Test")
        if test and "/" in test:
            continue  # subtests: their parent's result covers them
        key = f"{pkg}.{test}" if test else None
        if e.get("Action") == "output" and key:
            output.setdefault(key, []).append(e.get("Output", ""))
        elif e.get("Action") in ("pass", "fail", "skip"):
            if key:
                results[key] = {"result": e["Action"], "elapsed_s": e.get("Elapsed", 0)}
            elif e["Action"] == "fail" and not any(k.startswith(pkg + ".") for k in results):
                package_fail.append(pkg)
    for key, r in results.items():
        if r["result"] == "fail":
            r["output"] = "".join(output.get(key, [])[-20:])
    return results, package_fail


def run_go_test(code: Code, include: tuple[str, ...]) -> tuple[str, dict]:
    patterns = [f"./{p.rstrip('/')}/..." for p in include] or ["./..."]
    command = ["go", "test", "-json", "-count=1", *patterns]
    try:
        version = subprocess.run(["go", "version"], capture_output=True, text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError) as e:
        raise RunError(f"go is needed to run the tests: {e}") from e
    started = datetime.now(UTC)
    done = subprocess.run(command, cwd=code.root, capture_output=True, text=True, check=False, timeout=1800)
    finished = datetime.now(UTC)
    if not done.stdout.strip():
        raise RunError(f"{' '.join(command)} gave no results: {done.stderr.strip()[:500]}")
    return done.stdout, {
        "source": "run",
        "command": " ".join(command),
        "toolchain": version,
        "host": f"{platform.system()} {platform.machine()}",
        "started": started.isoformat(timespec="seconds"),
        "finished": finished.isoformat(timespec="seconds"),
    }


def read_results(path: Path) -> tuple[str, dict]:
    return path.read_text(encoding="utf-8"), {"source": "file", "file": path.name}


# --- the report ----------------------------------------------------------------------------


def verdict(entry: dict, results: dict[str, dict], approved: bool = False) -> tuple[str, list[dict]]:
    if entry["by"] == "person":
        return "BY_PERSON", []
    if not entry["tests"]:
        return "NOT_TESTED", []
    ran = [{"test": t, "result": results.get(t, {}).get("result", "missing")} for t in entry["tests"]]
    got = {r["result"] for r in ran}
    if "fail" in got:
        return "FAILED", ran
    if got - {"pass"}:
        return "NOT_RUN", ran
    coverage = entry.get("coverage") or {}
    # Unapproved, VERIFIED needs a test the second look says checks all of it. A test a
    # reviewer added carries no such look: it counts once the plan is approved.
    if (
        not approved
        and coverage
        and not any(coverage.get(t, {}).get("covers") == "all" for t in entry["tests"])
    ):
        return "PARTLY_VERIFIED", ran
    return "VERIFIED", ran


def _basis(v: str, entry: dict, approval: dict | None) -> str:
    """Why a VERIFIED is VERIFIED: the plan a person approved, or the model's second look."""
    if v != "VERIFIED":
        return ""
    if approval is not None:
        return (
            f"plan approved ({approval['document']} {approval['revision']} baselined in {approval['source']})"
        )
    return "the plan's second look: a test checks all of it"


def build_report(
    project: Project,
    stp: dict,
    stp_ref: tuple[str, str],
    code: Code,
    output: str,
    run: dict,
    template: Template,
    approval: dict | None = None,
) -> dict:
    """approval: where a person's approval of the plan was found (S2's record), or None."""
    results, package_fail = parse_go_test(output, code.module)
    known = {t["id"] for t in stp["tests"]}
    results = {k: v for k, v in results.items() if k in known or k.rsplit(".", 1)[0] in code.packages}
    verdicts = []
    for p in stp["plan"]:
        v, ran = verdict(p, results, approval is not None)
        verdicts.append(
            {
                "requirement": p["requirement"],
                "statement": p["statement"],
                "verification": p["verification"],
                "verdict": v,
                "basis": _basis(v, p, approval),
                "tests": ran,
            }
        )
    record = {
        "schema": STR_SCHEMA,
        "project": {"id": project.id, "name": project.name},
        "status": "DRAFT",
        "generated_by": {
            "tool": f"s1asd {__version__}",
            "template": {"name": template.path.name, "sha256": template.sha256},
        },
        "inputs": {
            "stp": {"tag": stp_ref[0], "commit": stp_ref[1], "approval": approval},
            "code": stp["inputs"]["code"],
            "run": run | {"results_sha256": hashlib.sha256(output.encode()).hexdigest()},
        },
        "results": [{"test": k, **v} for k, v in sorted(results.items())],
        "verdicts": verdicts,
    }
    errors = [f"package {p} failed with no test result: it may not build" for p in package_fail]
    missing = sorted(known - set(results))
    warnings = [f"{t} is in the plan's code but not in the run" for t in missing]
    untraced = [
        r["test"] for r in record["results"] if r["test"] not in {t for p in stp["plan"] for t in p["tests"]}
    ]
    counts = {v: sum(1 for x in verdicts if x["verdict"] == v) for v in VERDICTS}
    record["checks"] = {
        "tests_run": len(results),
        "passed_tests": sum(1 for r in results.values() if r["result"] == "pass"),
        "failed_tests": sum(1 for r in results.values() if r["result"] == "fail"),
        "skipped_tests": sum(1 for r in results.values() if r["result"] == "skip"),
        "verdicts": counts,
        "untraced_tests": untraced,
        "errors": errors,
        "warnings": warnings,
        "passed": not errors,
    }
    return record


# --- rendering -------------------------------------------------------------------------


def _head(record: dict, project: Project, template: Template, by: str) -> list[str]:
    review = record["generated_by"].get("review")
    state = f"Reviewed by {review['reviewer']}" if review else "Generated, not reviewed"
    return [
        f"# {template.title}: {project.name}",
        "",
        f"**Status: DRAFT.** {state}. It is not a baseline until a person approves it.",
        "",
        f"Generated by {record['generated_by']['tool']} with template {template.path.name}. {by}",
        "",
    ]


def render_plan(record: dict, project: Project, template: Template) -> str:
    g = record["generated_by"]
    out = _head(
        record,
        project,
        template,
        f"The model ({g['model']['name']}, digest {g['model']['digest'][:12]}, prompt {g['prompt']['ref']}) "
        "chose the tests for each requirement and wrote the rationale beside each choice; the test "
        "inventory, traceability and checks come from the code, the SRS and the SDD.",
    )
    return _sections(out, record, project, template, _PLAN)


def render_report(record: dict, project: Project, template: Template) -> str:
    out = _head(
        record,
        project,
        template,
        "No model was used: every verdict follows from the test plan and the results of the run.",
    )
    return _sections(out, record, project, template, _REPORT)


def _sections(out, record, project, template, table) -> str:
    for number, (title, content) in enumerate(template.sections, start=1):
        out += [f"## {number} {title}", ""]
        if content.startswith("project."):
            out += [project.text[content.removeprefix("project.")], ""]
        else:
            out += table[content](record, number)
    return "\n".join(out).rstrip() + "\n"


def _plan_references(record: dict, number: int) -> list[str]:
    i = record["inputs"]
    c = i["code"]
    return [
        "| Kind | What | Revision |",
        "|---|---|---|",
        f"| SRS | {i['srs']['tag']} | `{i['srs']['commit'][:12]}` |",
        f"| SDD | {i['sdd']['tag']} | `{i['sdd']['commit'][:12]}` |",
        (
            f"| Code | `{c['module']}` | `{c['commit'][:12] or 'none'}` (source `{c['sha256'][:12]}`, "
            f"tests `{c['tests_sha256'][:12]}`) |"
        ),
        "",
    ]


def _inventory(record: dict, number: int) -> list[str]:
    by_pkg: dict[str, list[dict]] = {}
    for t in record["tests"]:
        by_pkg.setdefault(t["package"], []).append(t)
    out = [f"{len(record['tests'])} tests in {len(by_pkg)} packages.", "", "| Package | Tests |", "|---|---|"]
    out += [f"| `{p}` | {len(ts)} |" for p, ts in by_pkg.items()]
    return out + [""]


def _plan(record: dict, number: int) -> list[str]:
    out: list[str] = []
    r = record["generated_by"].get("review")
    if r:
        line = (
            f"Reviewed by {r['reviewer']} ({r['of']['tag']}, sheet `{r['sheet_sha256'][:12]}`): "
            f"{r['accepted']} test choices accepted, {r['rejected']} rejected, {r['added']} added. "
            "The tests below are the reviewer's."
        )
        out += [line, ""]
    for p in record["plan"]:
        out += [f"**{p['requirement']}** {p['statement']}", ""]
        if p["by"] == "person":
            out += [
                f"*Verified by {p['verification'] or 'a method not given'}: a person records the result.*",
                "",
            ]
        elif p["problems"]:
            out += ["> **Needs review.** The checks found problems in this requirement's plan.", ""]
        elif not p["tests"]:
            out += [f"*No test verifies it: {p['reason']}*", ""]
        else:
            cov = p.get("coverage") or {}
            for t in p["tests"]:
                c = cov.get(t)
                if c and c.get("review") == "added":
                    note = f" added by the reviewer. {c['why']}".rstrip()
                elif c:
                    note = f" checks {'all' if c['covers'] == 'all' else 'part'} of it: `{c['evidence']}`. {c['why']}"
                else:
                    note = ""
                out.append(f"- `{t}`{note}")
            out += ["", p["rationale"], ""]
        if p.get("dropped"):
            out += ["Chosen at first, then dropped:", ""]
            out += [f"- `{d['test']}`: {d['why']}" for d in p["dropped"]] + [""]
    return out


def _plan_traceability(record: dict, number: int) -> list[str]:
    out = ["| Software requirement | Method | Tests |", "|---|---|---|"]
    for p in record["plan"]:
        tests = ", ".join(f"`{t.rsplit('.', 1)[1]}`" for t in p["tests"]) or (
            "a person" if p["by"] == "person" else "none"
        )
        out.append(f"| {p['requirement']} | {p['verification'] or '—'} | {tests} |")
    return out + [""]


def _plan_checks(record: dict, number: int) -> list[str]:
    c = record["checks"]
    out = [
        (
            f"{c['software_requirements']} software requirements: {c['by_test']} with tests, {c['untested']} "
            f"with none, {c['by_person']} verified by a person, {c['needs_review']} needing review. "
            f"{c['dropped']} tests first chosen were dropped on reading their source. "
            f"{c['tests']} tests, {len(c['untraced_tests'])} of them tracing to no requirement."
        ),
        "",
    ]
    return out + _messages(c)


def _messages(c: dict) -> list[str]:
    out = []
    if c["errors"]:
        out += ["Errors, to resolve before a baseline:", ""] + [f"- {e}" for e in c["errors"]] + [""]
    if c["warnings"]:
        out += ["Warnings, for the reviewer:", ""] + [f"- {w}" for w in c["warnings"]] + [""]
    return out


def _report_references(record: dict, number: int) -> list[str]:
    i = record["inputs"]
    c, r = i["code"], i["run"]
    rev = (
        f"`{c['commit'][:12]}`" + (" with uncommitted changes" if c["dirty"] else "")
        if c["commit"]
        else "none"
    )
    out = [
        "| Kind | What | Revision |",
        "|---|---|---|",
        f"| STP | {i['stp']['tag']} | `{i['stp']['commit'][:12]}` |",
        f"| Code | `{c['module']}` | {rev} (tests `{c['tests_sha256'][:12]}`) |",
        f"| Results | {r.get('command') or r.get('file')} | `{r['results_sha256'][:12]}` |",
        "",
    ]
    if r["source"] == "run":
        out += [f"Run with {r['toolchain']} on {r['host']}, from {r['started']} to {r['finished']}.", ""]
    else:
        out += [f"Results read from `{r['file']}`, not run by s1asd.", ""]
    approval = i["stp"].get("approval")
    if approval:
        line = (
            f"The plan is approved: {approval['document']} {approval['revision']} is baselined in "
            f"{approval['source']}, so passing tests verify what it names them for."
        )
        out += [line, ""]
    else:
        out += [
            "The plan is not approved: a requirement its tests check only in part stays PARTLY_VERIFIED.",
            "",
        ]
    return out


def _summary(record: dict, number: int) -> list[str]:
    c = record["checks"]
    v = c["verdicts"]
    return [
        (
            f"{c['tests_run']} tests run: {c['passed_tests']} passed, {c['failed_tests']} failed, "
            f"{c['skipped_tests']} skipped."
        ),
        "",
        "| Verdict | Requirements |",
        "|---|---|",
        *[f"| {k} | {v[k]} |" for k in VERDICTS],
        "",
    ]


def _verdicts(record: dict, number: int) -> list[str]:
    out = ["| Software requirement | Verdict | Tests | Basis |", "|---|---|---|---|"]
    for v in record["verdicts"]:
        tests = ", ".join(f"`{t['test'].rsplit('.', 1)[1]}` {t['result']}" for t in v["tests"]) or "—"
        out.append(f"| {v['requirement']} | **{v['verdict']}** | {tests} | {v.get('basis') or '—'} |")
    return out + [""]


def _failures(record: dict, number: int) -> list[str]:
    failed = [r for r in record["results"] if r["result"] == "fail"]
    if not failed:
        return ["No test failed.", ""]
    out = []
    for r in failed:
        out += [f"**{r['test']}**", "", "```", r.get("output", "").rstrip(), "```", ""]
    return out


def _untraced(record: dict, number: int) -> list[str]:
    u = record["checks"]["untraced_tests"]
    if not u:
        return ["Every test that ran verifies a requirement in the plan.", ""]
    return ["These tests ran but verify no requirement in the plan:", ""] + [f"- `{t}`" for t in u] + [""]


def _report_checks(record: dict, number: int) -> list[str]:
    return _messages(record["checks"]) or ["Nothing for the reviewer beyond the verdicts.", ""]


_PLAN = {
    "references": _plan_references,
    "inventory": _inventory,
    "plan": _plan,
    "traceability": _plan_traceability,
    "checks": _plan_checks,
}
_REPORT = {
    "references": _report_references,
    "summary": _summary,
    "verdicts": _verdicts,
    "failures": _failures,
    "untraced": _untraced,
    "checks": _report_checks,
}


def env_go() -> bool:
    return any((Path(p) / "go").exists() for p in os.environ.get("PATH", "").split(os.pathsep))
