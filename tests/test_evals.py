"""Evals: grading against a key, the gate against a baseline, and the human review sheet."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from s1aip.models import FakeBackend
from s1aip.prompts import PromptStore
from s1aip.trace import TraceLog

from s1asd import evals
from s1asd.cli import ROOT, fake_reply, main
from s1asd.review import ReviewError, score, sheet
from s1asd.srs import load_template

PROMPT = PromptStore(ROOT / "prompts").resolve("srs-derive")


def test_every_suite_keys_every_system_requirement_of_its_project(tmp_path: Path) -> None:
    """A stand-in run over each suite: the key and the project agree, item for item."""
    found = evals.suites()
    assert {s.name for s in found} == {"telemetry-gateway", "inspection-portal"}
    for suite in found:
        path, r = evals.run(
            suite,
            FakeBackend(reply_fn=fake_reply),
            "qwen2.5:7b",
            PROMPT,
            TraceLog(tmp_path / "trace.jsonl"),
            tmp_path / "results",
            lambda p: load_template(ROOT / "templates" / "srs.toml", p),
        )
        assert path.is_file()
        assert r["model"]["backend"] == "fake"
        assert len(r["items"]) == len(suite.expects)
        # The stand-in restates each requirement: it cites nothing but the parent,
        # so it cannot meet a key that asks for interfaces and decisions.
        assert r["scores"]["citations"] == 0.0
        assert r["scores"]["needs_review"] == 0


def record(*allocs: tuple[str, bool, list[tuple[str, list[str]]]], problems: str | None = None) -> dict:
    allocations, software = [], []
    for parent, allocated, stmts in allocs:
        allocations.append(
            {
                "parent": parent,
                "allocated": allocated,
                "reason": "" if allocated else "hardware",
                "problems": [problems] if problems and parent == allocs[0][0] else [],
                "attempts": 2 if problems and parent == allocs[0][0] else 1,
                "software": [f"SW-{parent}.{n}" for n in range(1, len(stmts) + 1)],
            }
        )
        for n, (text, sources) in enumerate(stmts, start=1):
            software.append(
                {
                    "id": f"SW-{parent}.{n}",
                    "parent": parent,
                    "statement": text,
                    "sources": sources,
                    "verification": "Test",
                }
            )
    return {"allocations": allocations, "software_requirements": software}


SUITE = evals.Suite(
    "s",
    Path("."),
    "",
    (
        evals.Expect("SYS-A-001", True, ("SYS-A-001", "IRS-X-001"), ("25 MB", "refuse|reject")),
        evals.Expect("SYS-A-002", False, (), ()),
    ),
)


def test_grading_counts_allocations_citations_and_facts() -> None:
    r = evals.grade(
        SUITE,
        record(
            ("SYS-A-001", True, [("The software shall REJECT uploads over 25 MB.", ["SYS-A-001"])]),
            ("SYS-A-002", False, []),
        ),
    )
    assert r["scores"] == {
        "allocation": 1.0,
        "citations": 0.5,  # IRS-X-001 is not cited
        "facts": 1.0,  # "25 MB", and "reject" as an alternative, any case
        "needs_review": 0,
        "first_pass": 1.0,
    }
    assert r["items"][0]["missing_citations"] == ["IRS-X-001"]


def test_an_answer_needing_review_is_not_a_correct_allocation() -> None:
    r = evals.grade(
        SUITE,
        record(("SYS-A-001", True, []), ("SYS-A-002", True, [("x", ["SYS-A-002"])]), problems="two shalls"),
    )
    assert r["scores"]["allocation"] == 0.0
    assert r["scores"]["needs_review"] == 1
    assert r["scores"]["first_pass"] == 0.5  # SYS-A-002 passed first time, wrongly allocated


def test_a_key_and_a_project_that_disagree_are_an_error() -> None:
    with pytest.raises(evals.EvalError, match="no entry for SYS-A-003"):
        evals.grade(
            SUITE,
            record(("SYS-A-001", True, []), ("SYS-A-002", False, []), ("SYS-A-003", False, [])),
        )
    with pytest.raises(evals.EvalError, match="does not hold"):
        evals.grade(SUITE, record(("SYS-A-001", True, [])))


@pytest.fixture
def root(tmp_path: Path) -> Path:
    shutil.copytree(ROOT / "evals" / "suites", tmp_path / "evals" / "suites")
    (tmp_path / "evals" / "results").mkdir()
    return tmp_path


def put(root: Path, suite: str, digest: str = "d" * 64, **scores: float) -> None:
    base = {"allocation": 0.9, "citations": 0.8, "facts": 0.8, "needs_review": 1, "first_pass": 0.9}
    tooling = evals.tooling_sha256()
    r = {
        "suite": suite,
        "suite_sha256": evals.load_suite(root / "evals" / "suites" / suite / "suite.toml", root).sha256,
        "model": {"backend": "fake", "name": "m", "digest": digest},
        "prompt": {"ref": PROMPT.ref, "sha256": PROMPT.sha256},
        "tooling_sha256": tooling,
        "scores": base | scores,
    }
    name = evals.result_name(suite, PROMPT, "m", digest, tooling)
    (root / "evals" / "results" / name).write_text(json.dumps(r))


def test_the_gate_needs_a_result_and_a_baseline(root: Path) -> None:
    v = evals.gate(root, PROMPT, "m", backend="fake")
    assert not any(x.passed for x in v)
    assert "run the evals" in v[0].reasons[0]
    for s in ("telemetry-gateway", "inspection-portal"):
        put(root, s)
    v = evals.gate(root, PROMPT, "m", backend="fake")
    assert "eval accept" in v[0].reasons[0]
    evals.accept(root, PROMPT, "m", backend="fake")
    assert all(x.passed for x in evals.gate(root, PROMPT, "m", backend="fake"))
    # A stand-in's results never count for the real model.
    assert not any(x.passed for x in evals.gate(root, PROMPT, "m"))
    with pytest.raises(evals.EvalError):
        evals.accept(root, PROMPT, "m")


def test_the_gate_refuses_lost_coverage_and_more_review(root: Path) -> None:
    for s in ("telemetry-gateway", "inspection-portal"):
        put(root, s)
    evals.accept(root, PROMPT, "m", backend="fake")
    # Another digest of the model, slightly worse but within tolerance: passes.
    put(root, "telemetry-gateway", digest="e" * 64, facts=0.76)
    v = {x.suite: x for x in evals.gate(root, PROMPT, "m", "e" * 64, backend="fake")}
    assert v["telemetry-gateway"].passed
    assert not v["inspection-portal"].passed  # no result for that digest
    put(root, "telemetry-gateway", digest="f" * 64, citations=0.5, needs_review=2)
    v = {x.suite: x for x in evals.gate(root, PROMPT, "m", "f" * 64, backend="fake")}
    reasons = " ".join(v["telemetry-gateway"].reasons)
    assert "citations 0.50 is below the baseline's 0.80" in reasons
    assert "2 answers need review" in reasons


def test_a_result_for_other_code_or_another_key_does_not_count(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for s in ("telemetry-gateway", "inspection-portal"):
        put(root, s)
    evals.accept(root, PROMPT, "m", backend="fake")
    key = root / "evals" / "suites" / "inspection-portal" / "suite.toml"
    key.write_text(key.read_text() + "\n# edited\n")
    v = {x.suite: x for x in evals.gate(root, PROMPT, "m", backend="fake")}
    assert v["telemetry-gateway"].passed and not v["inspection-portal"].passed
    monkeypatch.setattr(evals, "tooling_sha256", lambda: "0" * 64)
    assert not any(x.passed for x in evals.gate(root, PROMPT, "m", backend="fake"))


REC = record(
    ("SYS-A-001", True, [("The software shall a.", ["SYS-A-001"]), ("The software shall b.", ["SYS-A-001"])]),
    ("SYS-A-002", False, []),
)


def test_a_review_sheet_has_a_row_per_requirement_and_per_exclusion(tmp_path: Path) -> None:
    rows = sheet(REC).splitlines()
    assert rows[0] == "id,parent,statement,sources,verification,correct,traced,comment"
    assert rows[1].startswith("SW-SYS-A-001.1,SYS-A-001,The software shall a.")
    assert rows[3].startswith("(not allocated),SYS-A-002,Not software: hardware")


def test_a_filled_review_scores(tmp_path: Path) -> None:
    filled = sheet(REC).splitlines()
    filled[1] = filled[1].rstrip(",") + ",yes,yes,"
    filled[2] = filled[2].rstrip(",") + ",yes,no,cites the wrong decision"
    path = tmp_path / "r.csv"
    path.write_text("\n".join(filled) + "\n")
    s = score(path)
    assert (s.rows, s.reviewed, s.correct, s.traced) == (3, 2, 2, 1)
    assert s.wrong == ["SW-SYS-A-001.2 (SYS-A-001): cites the wrong decision"]
    assert s.unanswered == ["(not allocated) (SYS-A-002)"]
    filled[3] = "(not allocated),SYS-A-002,Not software: hardware,,,maybe,,"
    path.write_text("\n".join(filled) + "\n")
    with pytest.raises(ReviewError, match="not yes or no"):
        score(path)


def test_eval_run_with_a_stand_in_writes_outside_the_committed_results(
    tmp_path: Path, capsys: pytest.CaptureFixture
) -> None:
    out = tmp_path / "results"
    code = main(
        [
            "--trace",
            str(tmp_path / "t.jsonl"),
            "eval",
            "run",
            "--fake",
            "--suite",
            "inspection-portal",
            "--results",
            str(out),
        ]
    )
    assert code == 0
    assert "SYS-OPS-002: allocated" in capsys.readouterr().out
    assert len(list(out.glob("inspection-portal--srs-derive@*.json"))) == 1
