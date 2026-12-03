"""A human review of a drafted SRS: a sheet a reviewer fills in, and its score.

The evals grade against an answer key someone wrote in advance. A review grades the
document itself: a reviewer reads each software requirement and says whether it is
correct and whether its sources really support it. Each system requirement the draft
did not allocate to software gets a row too, so "not software" is reviewed as well.

The sheet is CSV, so it opens in any spreadsheet. The reviewer fills in `correct` and
`traced` with yes or no, and a comment where the answer is no.
"""

from __future__ import annotations

import csv
import io
from dataclasses import dataclass, field
from pathlib import Path

COLUMNS = ("id", "parent", "statement", "sources", "verification", "correct", "traced", "comment")
YES = {"yes", "y"}
NO = {"no", "n"}


class ReviewError(Exception):
    pass


def sheet(record: dict) -> str:
    out = io.StringIO()
    w = csv.writer(out, lineterminator="\n")
    w.writerow(COLUMNS)
    statements: dict[str, list[dict]] = {}
    for r in record["software_requirements"]:
        statements.setdefault(r["parent"], []).append(r)
    for a in record["allocations"]:
        for r in statements.get(a["parent"], []):
            w.writerow(
                [r["id"], r["parent"], r["statement"], " ".join(r["sources"]), r["verification"], "", "", ""]
            )
        if not a["allocated"]:
            w.writerow(["(not allocated)", a["parent"], f"Not software: {a['reason']}", "", "", "", "", ""])
    return out.getvalue()


@dataclass
class Score:
    rows: int = 0
    correct: int = 0
    traced: int = 0
    unanswered: list[str] = field(default_factory=list)
    wrong: list[str] = field(default_factory=list)

    @property
    def reviewed(self) -> int:
        return self.rows - len(self.unanswered)


def _answer(value: str, where: str) -> bool | None:
    v = value.strip().lower()
    if not v:
        return None
    if v in YES:
        return True
    if v in NO:
        return False
    raise ReviewError(f"{where}: {value!r} is not yes or no")


def score(path: Path) -> Score:
    try:
        rows = list(csv.DictReader(path.read_text(encoding="utf-8").splitlines()))
    except OSError as e:
        raise ReviewError(str(e)) from e
    if not rows or set(COLUMNS) - set(rows[0]):
        raise ReviewError(f"{path}: not a review sheet (columns {', '.join(COLUMNS)})")
    s = Score()
    for n, row in enumerate(rows, start=2):
        s.rows += 1
        name = f"{row['id']} ({row['parent']})"
        correct = _answer(row["correct"], f"{path}:{n} correct")
        # A "not allocated" row has nothing to trace: correct is the whole answer.
        traced = True if row["id"] == "(not allocated)" else _answer(row["traced"], f"{path}:{n} traced")
        if correct is None or traced is None:
            s.unanswered.append(name)
            continue
        s.correct += correct
        s.traced += traced
        if not (correct and traced):
            comment = row["comment"].strip()
            s.wrong.append(f"{name}: {comment or 'no comment'}")
    return s
