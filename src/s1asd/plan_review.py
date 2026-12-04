"""A person's review of a test plan: a sheet of the plan's test choices, and the plan it gives.

The model proposes which tests verify each requirement, but a 7B model cannot judge
whether a test is enough. A person can. The sheet has a row for each test the plan names
for a requirement, and a row for each requirement verified by Test that has none. The
reviewer answers `accept` (yes or no) on every row, with a comment where the answer is
no, and may add rows naming any test in the plan's inventory that the model missed.

From a filled-in sheet, the next version of the plan is drawn by code, with no model:

  accepted       kept, with the model's evidence
  rejected       dropped, with the reviewer's comment as the reason
  added          kept, as the reviewer's choice
  none accepted  the requirement is left untested: a test must be written

The plan records the review (who, the sheet's hash, the counts), and its basis is still
the SRS and SDD it was drawn from. Baselining it is still a second person's decision.
"""

from __future__ import annotations

import copy
import csv
import hashlib
import io
from pathlib import Path

from .review import ReviewError, _answer

COLUMNS = ("plan", "requirement", "statement", "test", "covers", "evidence", "accept", "comment")


def sheet(record: dict, tag: str) -> str:
    out = io.StringIO()
    w = csv.writer(out, lineterminator="\n")
    w.writerow(COLUMNS)
    for p in record["plan"]:
        if p["by"] != "test":
            continue
        cov = p.get("coverage") or {}
        if not p["tests"]:
            w.writerow([tag, p["requirement"], p["statement"], "", "", f"no test: {p['reason']}", "", ""])
        for t in p["tests"]:
            c = cov.get(t) or {}
            w.writerow(
                [tag, p["requirement"], p["statement"], t, c.get("covers", ""), c.get("evidence", ""), "", ""]
            )
    return out.getvalue()


def read(path: Path) -> tuple[list[dict], str]:
    """The sheet's rows and its SHA-256."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as e:
        raise ReviewError(str(e)) from e
    rows = list(csv.DictReader(text.splitlines()))
    if not rows or set(COLUMNS) - set(rows[0]):
        raise ReviewError(f"{path}: not a test plan review sheet (columns {', '.join(COLUMNS)})")
    return rows, hashlib.sha256(text.encode()).hexdigest()


def revise(record: dict, tag: str, commit: str, rows: list[dict], sha: str, reviewer: str, name: str) -> dict:
    """The plan as the review leaves it. Refuses a sheet for another plan, or one left unanswered."""
    by_req = {p["requirement"]: p for p in record["plan"]}
    known = {t["id"] for t in record["tests"]}
    decided: dict[str, dict[str, tuple[bool, str]]] = {}
    problems = []
    for n, row in enumerate(rows, start=2):
        where = f"{name}:{n}"
        if row["plan"].strip() != tag:
            problems.append(f"{where}: the row is for {row['plan']!r}, not {tag}")
            continue
        rid, test = row["requirement"].strip(), row["test"].strip()
        p = by_req.get(rid)
        if p is None or p["by"] != "test":
            problems.append(f"{where}: {rid} is not a requirement the plan verifies by test")
            continue
        try:
            accept = _answer(row["accept"], f"{where} accept")
        except ReviewError as e:
            problems.append(str(e))
            continue
        if not test:  # a "no test" row: nothing to accept, only a comment to keep
            if accept:
                problems.append(f"{where}: accept names no test; add a row with the test instead")
            continue
        if test not in known:
            problems.append(f"{where}: {test} is not a test in the plan's inventory")
            continue
        if accept is None:
            problems.append(f"{where}: {rid} / {test} is not answered (accept yes or no)")
            continue
        if not accept and not row["comment"].strip():
            problems.append(f"{where}: {rid} / {test} is rejected with no comment: say why")
            continue
        decided.setdefault(rid, {})[test] = (accept, row["comment"].strip())
    for p in record["plan"]:
        for t in p["tests"] if p["by"] == "test" else []:
            if t not in decided.get(p["requirement"], {}):
                problems.append(
                    f"{name}: {p['requirement']} / {t} has no row: every test the plan names is answered"
                )
    if problems:
        raise ReviewError("\n".join(problems))

    out = copy.deepcopy(record)
    accepted = rejected = added = 0
    for p in out["plan"]:
        if p["by"] != "test":
            continue
        answers = decided.get(p["requirement"], {})
        cov = p.get("coverage") or {}
        kept, coverage, dropped, mine = [], {}, list(p.get("dropped", [])), 0
        for t, (ok, comment) in answers.items():
            if ok:
                kept.append(t)
                if t in p["tests"]:
                    accepted += 1
                    coverage[t] = (cov.get(t) or {}) | {"review": "accepted"}
                else:
                    added, mine = added + 1, mine + 1
                    coverage[t] = {"covers": "", "evidence": "", "why": comment, "review": "added"}
            else:
                rejected += 1
                dropped.append({"test": t, "why": f"the review rejected it: {comment}", "trace": []})
        p["tests"], p["coverage"], p["dropped"] = kept, coverage, dropped
        if not kept:
            p["reason"] = "the review accepted no test for it: one must be written"
            p["rationale"] = ""
        elif mine:
            p["rationale"] = (p.get("rationale") or "") + " The reviewer added tests the model did not name."
    out["generated_by"]["review"] = {
        "reviewer": reviewer,
        "sheet": name,
        "sheet_sha256": sha,
        "of": {"tag": tag, "commit": commit},
        "accepted": accepted,
        "rejected": rejected,
        "added": added,
    }
    return out
