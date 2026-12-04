"""The SRS: a model's answers checked, the document assembled by code, and versioned."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
from s1aip.models import FakeBackend
from s1aip.prompts import PromptStore
from s1aip.trace import TraceLog

from s1asd.cli import ROOT, main
from s1asd.derive import Deriver, check, numbers
from s1asd.extract import extract
from s1asd.project import load
from s1asd.srs import build, load_template, render

EXAMPLE = ROOT / "examples" / "telemetry-gateway"


@pytest.fixture(autouse=True)
def git_identity(monkeypatch: pytest.MonkeyPatch) -> None:
    for who in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{who}_NAME", "Test")
        monkeypatch.setenv(f"GIT_{who}_EMAIL", "test@example.invalid")


def answer(allocated: bool = True, reason: str = "", *reqs: dict) -> dict:
    return {"allocated_to_software": allocated, "reason": reason, "requirements": list(reqs)}


def req(statement: str, sources: list[str], verification: str = "Test") -> dict:
    return {"statement": statement, "verification": verification, "sources": sources}


@pytest.fixture(scope="module")
def ex():
    return extract(load(EXAMPLE).sources)


def test_a_good_answer_passes(ex) -> None:
    parent = ex.requirements["SYS-TLM-004"]
    d, problems = check(
        answer(
            True,
            "",
            req(
                "The software shall buffer up to 60 s of samples in memory while the broker is unreachable.",
                ["SYS-TLM-004", "MOM-2026-11-20-D2"],
            ),
        ),
        parent,
        ex,
    )
    assert problems == [] and len(d.statements) == 1


def test_an_invented_number_is_caught(ex) -> None:
    # 600 samples (60 s at 10 Hz) is arithmetic no source states: a person must decide it.
    _, problems = check(
        answer(True, "", req("The software shall buffer 600 samples.", ["SYS-TLM-004"])),
        ex.requirements["SYS-TLM-004"],
        ex,
    )
    assert problems == [
        "requirement 1 states 600, which no source it cites says: 'The software shall buffer 600 samples.'"
    ]


def test_the_number_must_be_in_a_source_it_cites(ex) -> None:
    # 500 ms is in SYS-TLM-002, but this requirement cites only SYS-TLM-001.
    _, problems = check(
        answer(True, "", req("The software shall forward each sample within 500 ms.", ["SYS-TLM-001"])),
        ex.requirements["SYS-TLM-001"],
        ex,
    )
    assert problems and "states 500" in problems[0]


def test_malformed_answers_are_caught(ex) -> None:
    parent = ex.requirements["SYS-TLM-001"]
    cases = [
        (req("The software shall read and shall write.", ["SYS-TLM-001"]), 'exactly one "shall"'),
        (req("The software shall read.", ["SYS-TLM-001"], "Hope"), "verification 'Hope'"),
        (
            req("The software shall read.", ["SYS-TLM-001", "SYS-X-9"]),
            "cites SYS-X-9, which no source defines",
        ),
        (req("The software shall read.", ["IRS-MAV-001"]), "does not cite SYS-TLM-001"),
    ]
    for r, expected in cases:
        _, problems = check(answer(True, "", r), parent, ex)
        assert any(expected in p for p in problems), (expected, problems)
    assert check(answer(False, ""), parent, ex)[1] == [
        'not allocated to software, but "reason" does not say why'
    ]
    assert check({"allocated_to_software": "yes"}, parent, ex)[1] == [
        '"allocated_to_software" must be true or false'
    ]


def test_not_software_must_answer_the_decisions_on_it(ex) -> None:
    # v1's live miss: SYS-SEC-003 (never command a drone) declared hardware, though D3 says
    # software opens the serial ports read-only.
    parent = ex.requirements["SYS-SEC-003"]
    _, problems = check(answer(False, "Met by hardware (serial port configuration)."), parent, ex)
    assert len(problems) == 1 and "MOM-2026-11-20-D3: 'Serial ports are opened read-only" in problems[0]
    # Naming the decision and saying why is an answer; a person still reviews every "not software".
    assert check(answer(False, "MOM-2026-11-20-D3 is met by the port's wiring."), parent, ex)[1] == []
    # A requirement with no decisions on it needs only a reason.
    assert check(answer(False, "A procedure."), ex.requirements["SYS-TLM-001"], ex)[1] == []


def test_numbers_ignore_identifiers() -> None:
    assert numbers("SYS-TLM-001 at 10 Hz, 0.50 s, TLS 1.2") == {"10", "0.5", "1.2"}


def deriver(tmp_path: Path, replies: list[str]) -> Deriver:
    backend = FakeBackend(reply_fn=lambda messages: replies.pop(0) if replies else "{}")
    prompt = PromptStore(ROOT / "prompts").resolve("srs-derive")
    return Deriver(backend, "fake-model", prompt, TraceLog(tmp_path / "trace.jsonl"), "telemetry-gateway")


def test_a_failing_answer_is_sent_back_once_then_kept_for_review(tmp_path: Path, ex) -> None:
    bad = json.dumps(answer(True, "", req("The software shall buffer 600 samples.", ["SYS-TLM-004"])))
    good = json.dumps(
        answer(True, "", req("The software shall buffer up to 60 s of samples.", ["SYS-TLM-004"]))
    )
    d = deriver(tmp_path, [bad, good]).derive(ex.requirements["SYS-TLM-004"], ex)
    assert (d.attempts, d.problems) == (2, [])
    second = deriver(tmp_path, [bad, bad])
    d = second.derive(ex.requirements["SYS-TLM-004"], ex)
    assert d.attempts == 2 and "states 600" in d.problems[0]
    # The model was told what was wrong.
    assert "states 600" in second.backend.calls[1][1][-1]["content"]
    assert TraceLog(tmp_path / "trace.jsonl").verify().count == 4


def run(store: Path, tmp_path: Path, *extra: str) -> int:
    return main(
        [
            "--trace",
            str(tmp_path / "trace.jsonl"),
            "srs",
            str(EXAMPLE),
            "--fake",
            "--store",
            str(store),
            *extra,
        ]
    )


def test_the_srs_is_built_versioned_and_not_versioned_twice(tmp_path: Path, capsys) -> None:
    store = tmp_path / "docs"
    assert run(store, tmp_path) == 0
    record = json.loads((store / "telemetry-gateway" / "SRS.json").read_text())
    assert record["checks"]["software_requirements"] == 10 and record["checks"]["passed"]
    assert {i["kind"] for i in record["inputs"]} == {"SYSRS", "IRS", "MOM"}
    first = record["software_requirements"][0]
    assert first["id"] == "SW-TLM-001.1" and first["parent"] == "SYS-TLM-001"
    md = (store / "telemetry-gateway" / "SRS.md").read_text()
    assert md.startswith("# Software Requirements Specification: Telemetry Gateway")
    assert (
        "## 1 Scope" in md
        and "### 3.1 Telemetry" in md
        and "| SYS-OPS-003 | sysrs.md:36 | SW-OPS-003.1 |" in md
    )
    assert "SRS-telemetry-gateway-v1 (new version)" in capsys.readouterr().out

    assert run(store, tmp_path) == 0
    assert "SRS-telemetry-gateway-v1 (unchanged)" in capsys.readouterr().out
    tags = subprocess.run(
        ["git", "-C", str(store), "tag"], check=False, capture_output=True, text=True
    ).stdout.split()
    assert tags == ["SRS-telemetry-gateway-v1"]
    log = subprocess.run(
        ["git", "-C", str(store), "log", "-1", "--format=%B"], check=False, capture_output=True, text=True
    ).stdout
    assert (
        "Model qwen2.5:7b" in log
        and f"prompt {PromptStore(ROOT / 'prompts').resolve('srs-derive').ref}" in log
    )


def test_a_template_lays_out_the_document(tmp_path: Path, ex) -> None:
    project = load(EXAMPLE)
    template_file = tmp_path / "t.toml"
    template_file.write_text(
        '[document]\nkind = "SRS"\ntitle = "SRS"\n'
        '[[section]]\ntitle = "Trace"\ncontent = "traceability"\n'
        '[[section]]\ntitle = "Purpose"\ncontent = "project.name"\n'
    )
    template = load_template(template_file, project)
    from s1asd.cli import fake_reply

    d = Deriver(
        FakeBackend(reply_fn=fake_reply),
        "m",
        PromptStore(ROOT / "prompts").resolve("srs-derive"),
        TraceLog(tmp_path / "t.jsonl"),
        project.id,
    )
    md = render(build(project, ex, d, template), project, template)
    assert "## 1 Trace" in md and "## 2 Purpose\n\nTelemetry Gateway" in md and "## 3" not in md
