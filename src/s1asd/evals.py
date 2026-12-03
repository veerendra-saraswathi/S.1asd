"""Evals: grade drafted SRSs against answer keys, and gate a prompt or model on the grades.

A suite is a project and its answer key (evals/suites/<name>/suite.toml). The key says,
for each system requirement, whether it falls to software, what its software
requirements must cite and what they must say. A run drafts the project's SRS and
grades it:

  allocation    system requirements allocated (or not) as the key says
  citations     identifiers the key requires, cited
  facts         facts the key requires, stated
  needs_review  answers that still failed the checks after their retry
  first_pass    answers that passed the checks on the first attempt

A result is named by its suite, prompt version, model and digest, and the hash of the
code that turns answers into an SRS (TOOLING), and holds the hash of the key it was graded
on. Change any of them and there is no result
until the evals run again.

The gate passes when, for the current prompt and the given model, every suite has a
result, and none scores below the accepted baseline (evals/baseline.json) by more than
TOLERANCE, nor needs review more often. Accepting a new baseline is a person's decision:
`s1asd eval accept`.
"""

from __future__ import annotations

import hashlib
import json
import re
import tomllib
from dataclasses import dataclass
from pathlib import Path

from s1aip.models import Backend
from s1aip.prompts import Prompt
from s1aip.trace import TraceLog

from .derive import Deriver
from .extract import extract
from .project import load
from .srs import build

ROOT = Path(__file__).resolve().parents[2]
TOOLING = ("derive.py", "extract.py", "sources.py", "project.py", "srs.py", "evals.py")
SCORES = ("allocation", "citations", "facts")
TOLERANCE = 0.05


class EvalError(Exception):
    pass


def tooling_sha256() -> str:
    h = hashlib.sha256()
    for name in TOOLING:
        h.update(name.encode() + b"\0" + (Path(__file__).parent / name).read_bytes() + b"\0")
    return h.hexdigest()


@dataclass(frozen=True)
class Expect:
    id: str
    allocated: bool
    cite: tuple[str, ...]
    facts: tuple[str, ...]


@dataclass(frozen=True)
class Suite:
    name: str
    project: Path
    purpose: str
    expects: tuple[Expect, ...]
    sha256: str = ""  # of the key: a result graded on another key does not count


def load_suite(path: Path, root: Path = ROOT) -> Suite:
    try:
        raw = path.read_bytes()
        data = tomllib.loads(raw.decode("utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as e:
        raise EvalError(f"{path}: {e}") from e
    s = data.get("suite") or {}
    if not s.get("project"):
        raise EvalError(f"{path}: [suite] needs project")
    expects = tuple(
        Expect(e["id"], bool(e["allocated"]), tuple(e.get("cite", ())), tuple(e.get("facts", ())))
        for e in data.get("expect") or []
    )
    if not expects:
        raise EvalError(f"{path}: no [[expect]] entries")
    return Suite(
        path.parent.name, root / s["project"], s.get("purpose", ""), expects, hashlib.sha256(raw).hexdigest()
    )


def suites(root: Path = ROOT) -> list[Suite]:
    return [load_suite(p, root) for p in sorted((root / "evals" / "suites").glob("*/suite.toml"))]


def _has(texts: str, fact: str) -> bool:
    return any(alt.strip().lower() in texts for alt in fact.split("|"))


def grade(suite: Suite, record: dict) -> dict:
    """Score an SRS record against the suite's key, item by item."""
    allocations = {a["parent"]: a for a in record["allocations"]}
    statements: dict[str, list[dict]] = {}
    for r in record["software_requirements"]:
        statements.setdefault(r["parent"], []).append(r)
    items = []
    totals = {"allocation": [0, 0], "citations": [0, 0], "facts": [0, 0]}
    keyed = {e.id for e in suite.expects}
    for e in suite.expects:
        a = allocations.get(e.id)
        if a is None:
            raise EvalError(f"{suite.name}: the key names {e.id}, which the project does not hold")
        reqs = statements.get(e.id, [])
        text = " ".join(r["statement"] for r in reqs).lower()
        cited = {s for r in reqs for s in r["sources"]}
        allocated_ok = a["allocated"] == e.allocated and not a["problems"]
        missing_cites = [c for c in e.cite if c not in cited]
        missing_facts = [f for f in e.facts if not _has(text, f)]
        for name, got, of in (
            ("allocation", int(allocated_ok), 1),
            ("citations", len(e.cite) - len(missing_cites), len(e.cite)),
            ("facts", len(e.facts) - len(missing_facts), len(e.facts)),
        ):
            totals[name][0] += got
            totals[name][1] += of
        items.append(
            {
                "id": e.id,
                "expected_allocated": e.allocated,
                "allocated": a["allocated"],
                "reason": a["reason"],
                "statements": [r["statement"] for r in reqs],
                "missing_citations": missing_cites,
                "missing_facts": missing_facts,
                "problems": a["problems"],
                "attempts": a["attempts"],
            }
        )
    unkeyed = sorted(set(allocations) - keyed)
    if unkeyed:
        raise EvalError(f"{suite.name}: the key has no entry for {', '.join(unkeyed)}")
    n = len(suite.expects)
    scores = {k: round(got / of, 4) if of else 1.0 for k, (got, of) in totals.items()}
    scores["needs_review"] = sum(1 for i in items if i["problems"])
    scores["first_pass"] = round(sum(1 for i in items if i["attempts"] == 1 and not i["problems"]) / n, 4)
    return {"scores": scores, "items": items}


def result_name(suite: str, prompt: Prompt, model: str, digest: str, tooling: str) -> str:
    safe = re.sub(r"[^A-Za-z0-9.]+", "_", model)
    return f"{suite}--{prompt.id}@{prompt.version}--{safe}--{digest[:12]}--{tooling[:12]}.json"


def run(
    suite: Suite, backend: Backend, model: str, prompt: Prompt, log: TraceLog, results: Path, template
) -> tuple[Path, dict]:
    project = load(suite.project)
    ex = extract(project.sources)
    if ex.errors:
        raise EvalError(f"{suite.name}: the project's sources have errors: {ex.errors}")
    deriver = Deriver(backend, model, prompt, log, project.id)
    record = build(project, ex, deriver, template(project))
    graded = grade(suite, record)
    tooling = tooling_sha256()
    result = {
        "schema": "s1asd.eval-result/v1",
        "suite": suite.name,
        "suite_sha256": suite.sha256,
        "model": {"backend": deriver.info.backend, "name": deriver.info.name, "digest": deriver.info.digest},
        "prompt": {"ref": prompt.ref, "sha256": prompt.sha256},
        "tooling_sha256": tooling,
        "inputs": record["inputs"],
        **graded,
    }
    results.mkdir(parents=True, exist_ok=True)
    path = results / result_name(suite.name, prompt, deriver.info.name, deriver.info.digest, tooling)
    path.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return path, result


# --- the gate ----------------------------------------------------------------------------


@dataclass
class Verdict:
    suite: str
    passed: bool
    reasons: list[str]
    result: dict | None


def _current(
    results: Path, suite: Suite, prompt: Prompt, model: str, digest: str | None, tooling: str, backend: str
) -> dict | None:
    """The result for this suite, prompt, model and tooling: the given digest, or (offline)
    whichever digest of the model has one. A stand-in model's results never count."""
    found = []
    for path in sorted(results.glob(f"{suite.name}--{prompt.id}@{prompt.version}--*.json")):
        r = json.loads(path.read_text(encoding="utf-8"))
        if (
            r["prompt"]["sha256"] == prompt.sha256
            and r.get("suite_sha256") == suite.sha256
            and r["tooling_sha256"] == tooling
            and r["model"]["name"] == model
            and r["model"]["backend"] == backend
            and (digest is None or r["model"]["digest"] == digest)
        ):
            found.append(r)
    return found[-1] if found else None


def gate(
    root: Path, prompt: Prompt, model: str, digest: str | None = None, backend: str = "ollama"
) -> list[Verdict]:
    results = root / "evals" / "results"
    baseline = load_baseline(root)
    tooling = tooling_sha256()
    verdicts = []
    for s in suites(root):
        r = _current(results, s, prompt, model, digest, tooling, backend)
        if r is None:
            why = f"no result for {prompt.ref} on {model} with this code: run the evals"
            verdicts.append(Verdict(s.name, False, [why], None))
            continue
        base = baseline.get("suites", {}).get(s.name)
        if base is None:
            why = "no accepted baseline for this suite: a person runs `s1asd eval accept`"
            verdicts.append(Verdict(s.name, False, [why], r))
            continue
        reasons = []
        for k in SCORES:
            if r["scores"][k] < base["scores"][k] - TOLERANCE:
                reasons.append(f"{k} {r['scores'][k]:.2f} is below the baseline's {base['scores'][k]:.2f}")
        if r["scores"]["needs_review"] > base["scores"]["needs_review"]:
            reasons.append(
                f"{r['scores']['needs_review']} answers need review, "
                f"against the baseline's {base['scores']['needs_review']}"
            )
        verdicts.append(Verdict(s.name, not reasons, reasons, r))
    return verdicts


def load_baseline(root: Path) -> dict:
    path = root / "evals" / "baseline.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def accept(root: Path, prompt: Prompt, model: str, backend: str = "ollama") -> dict:
    """Make the current results the baseline. Every suite must have one."""
    tooling = tooling_sha256()
    results = root / "evals" / "results"
    accepted = {}
    for s in suites(root):
        r = _current(results, s, prompt, model, None, tooling, backend)
        if r is None:
            raise EvalError(
                f"no result for {s.name} with {prompt.ref} on {model} and this code: run the evals first"
            )
        accepted[s.name] = {
            "scores": r["scores"],
            "prompt": r["prompt"],
            "model": r["model"],
            "tooling_sha256": r["tooling_sha256"],
        }
    baseline = {"schema": "s1asd.eval-baseline/v1", "suites": accepted}
    (root / "evals" / "baseline.json").write_text(json.dumps(baseline, indent=2) + "\n", encoding="utf-8")
    return baseline
