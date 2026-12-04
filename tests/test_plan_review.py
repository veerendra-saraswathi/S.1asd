"""A person's review of a test plan: the sheet, the checks on it, and the plan it gives."""

from __future__ import annotations

import csv
import json
import shutil
from pathlib import Path

import pytest

from s1asd import plan_review
from s1asd.cli import main
from s1asd.file import latest
from s1asd.review import ReviewError

FIX = Path(__file__).parent / "fixtures"


@pytest.fixture(autouse=True)
def git_identity(monkeypatch: pytest.MonkeyPatch) -> None:
    for who in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{who}_NAME", "Test")
        monkeypatch.setenv(f"GIT_{who}_EMAIL", "test@example.invalid")


@pytest.fixture
def setup(tmp_path: Path):
    project = tmp_path / "fixtures"
    shutil.copytree(FIX, project)
    store, trace = tmp_path / "docs", ["--trace", str(tmp_path / "t.jsonl")]
    args = [str(project / "project"), "--store", str(store)]
    for command in ("srs", "sdd", "stp"):
        assert main([*trace, command, *args, "--fake"]) == 0
    return store, trace, args


def rows_of(text: str) -> list[dict]:
    return list(csv.DictReader(text.splitlines()))


def write(path: Path, rows: list[dict]) -> Path:
    with path.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=plan_review.COLUMNS, lineterminator="\n")
        w.writeheader()
        w.writerows(rows)
    return path


def test_the_sheet_has_a_row_for_each_test_choice(setup) -> None:
    store, _, _ = setup
    record, tag, _ = latest(store, "reader", "STP")
    rows = rows_of(plan_review.sheet(record, tag))
    planned = [(p["requirement"], t) for p in record["plan"] if p["by"] == "test" for t in p["tests"]]
    assert [(r["requirement"], r["test"]) for r in rows] == planned
    assert all(r["plan"] == tag and r["accept"] == "" for r in rows)


def test_a_review_keeps_what_was_accepted_and_says_why_the_rest_went(setup, tmp_path: Path) -> None:
    store, _, _ = setup
    record, tag, commit = latest(store, "reader", "STP")
    rows = rows_of(plan_review.sheet(record, tag))
    first, second = rows[0], rows[1]
    first["accept"] = "yes"
    second.update(accept="no", comment="it checks the format, not the rate")
    unused = next(t["id"] for t in record["tests"] if t["id"] not in {r["test"] for r in rows})
    extra = {
        **second,
        "test": unused,
        "covers": "",
        "evidence": "",
        "accept": "yes",
        "comment": "checks the rate",
    }
    out = plan_review.revise(record, tag, commit, [*rows, extra], "abc", "A Reviewer", "sheet.csv")
    by = {p["requirement"]: p for p in out["plan"]}
    a, b = by[first["requirement"]], by[second["requirement"]]
    assert a["coverage"][first["test"]]["review"] == "accepted"
    assert b["tests"] == [unused] and b["coverage"][unused]["review"] == "added"
    assert {
        "test": second["test"],
        "why": "the review rejected it: it checks the format, not the rate",
        "trace": [],
    } in b["dropped"]
    assert out["generated_by"]["review"] == {
        "reviewer": "A Reviewer",
        "sheet": "sheet.csv",
        "sheet_sha256": "abc",
        "of": {"tag": tag, "commit": commit},
        "accepted": 1,
        "rejected": 1,
        "added": 1,
    }
    # The record it was drawn from is untouched.
    assert record["plan"] != out["plan"] and "review" not in record["generated_by"]


def test_rejecting_every_test_leaves_the_requirement_untested(setup) -> None:
    store, _, _ = setup
    record, tag, commit = latest(store, "reader", "STP")
    rows = [r | {"accept": "no", "comment": "not enough"} for r in rows_of(plan_review.sheet(record, tag))]
    out = plan_review.revise(record, tag, commit, rows, "abc", "R", "s.csv")
    assert all(not p["tests"] for p in out["plan"] if p["by"] == "test")
    assert all(p["reason"] == "the review accepted no test for it: one must be written" for p in out["plan"])


def test_a_sheet_left_incomplete_or_for_another_plan_is_refused(setup) -> None:
    store, _, _ = setup
    record, tag, commit = latest(store, "reader", "STP")
    rows = rows_of(plan_review.sheet(record, tag))
    cases = [
        ([rows[0] | {"accept": "yes"}], "has no row: every test the plan names is answered"),
        ([r | {"accept": ""} for r in rows], "is not answered"),
        ([r | {"accept": "no"} for r in rows], "is rejected with no comment"),
        ([r | {"accept": "maybe"} for r in rows], "'maybe' is not yes or no"),
        ([r | {"accept": "yes", "plan": "STP-reader-v9"} for r in rows], "not STP-reader-v1"),
        (
            [*[r | {"accept": "yes"} for r in rows], rows[0] | {"accept": "yes", "test": "x.TestNone"}],
            "not a test in",
        ),
    ]
    for given, expected in cases:
        with pytest.raises(ReviewError, match=expected):
            plan_review.revise(record, tag, commit, given, "abc", "R", "s.csv")


def test_the_reviewed_plan_is_the_next_version_and_the_report_follows_it(
    setup, tmp_path: Path, capsys
) -> None:
    store, trace, args = setup
    assert (
        main(
            [
                *trace,
                "review",
                args[0],
                "--store",
                str(store),
                "--kind",
                "STP",
                "--out",
                str(tmp_path / "r.csv"),
            ]
        )
        == 0
    )
    rows = rows_of((tmp_path / "r.csv").read_text())
    rows[0].update(accept="no", comment="checks the wrong thing")
    for r in rows[1:]:
        r["accept"] = "yes"
    sheet = write(tmp_path / "r.csv", rows)
    assert main([*trace, "stp", *args, "--review", str(sheet), "--reviewer", "A Reviewer"]) == 0
    record, tag, _ = latest(store, "reader", "STP")
    assert tag == "STP-reader-v2" and record["generated_by"]["review"]["reviewer"] == "A Reviewer"
    md = (store / "reader" / "STP.md").read_text()
    assert (
        "**Status: DRAFT.** Reviewed by A Reviewer." in md
        and "the review rejected it: checks the wrong thing" in md
    )
    project_dir = Path(args[0]).parent
    main([*trace, "str", *args, "--results", str(project_dir / "go-test.json")])
    report = json.loads((store / "reader" / "STR.json").read_text())
    assert report["inputs"]["stp"]["tag"] == "STP-reader-v2"
    gone = next(v for v in report["verdicts"] if v["requirement"] == rows[0]["requirement"])
    assert rows[0]["test"] not in [t["test"] for t in gone["tests"]]


def test_a_test_the_reviewer_added_verifies_only_under_an_approved_plan() -> None:
    from s1asd import verification as v

    results = {"p.TestA": {"result": "pass"}}
    entry = {"by": "test", "tests": ["p.TestA"], "coverage": {"p.TestA": {"covers": "", "review": "added"}}}
    assert v.verdict(entry, results)[0] == "PARTLY_VERIFIED"
    assert v.verdict(entry, results, approved=True)[0] == "VERIFIED"
