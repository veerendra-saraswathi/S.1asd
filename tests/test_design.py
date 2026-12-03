"""The SDD and ICD: facts read from code, the model's answers checked, contracts held to the code."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from s1asd import icd, sdd
from s1asd.cli import main
from s1asd.code import CodeError, read_go

FIX = Path(__file__).parent / "fixtures"


@pytest.fixture(autouse=True)
def git_identity(monkeypatch: pytest.MonkeyPatch) -> None:
    for who in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{who}_NAME", "Test")
        monkeypatch.setenv(f"GIT_{who}_EMAIL", "test@example.invalid")


@pytest.fixture(scope="module")
def code():
    return read_go(FIX / "goapp")


def test_the_code_reader_finds_packages_docs_dependencies_and_flags(code) -> None:
    assert code.module == "example.com/goapp"
    assert list(code.packages) == ["cmd/app", "internal/undoc", "internal/wire"]  # no tests, no testdata
    app, wire = code.packages["cmd/app"], code.packages["internal/wire"]
    assert app.command and not wire.command
    assert app.summary == "app reads readings and sends them on, at most 20 a second."
    assert app.imports == ["internal/wire"]
    assert wire.files == ["wire.go"]
    assert {"Reading", "Encode", "Bad"} <= set(wire.exported)
    assert code.packages["internal/undoc"].doc == ""
    flags = {f.name: f for f in app.flags}
    assert (flags["addr"].default, flags["addr"].env) == (":9000", "APP_ADDR")
    assert flags["rate-hz"].usage == "readings sent per second, up to 20"
    assert (flags["token-file"].default, flags["token-file"].env) == ("", "APP_TOKEN_FILE")
    reading = next(s for s in wire.structs if s.name == "Reading")
    assert [(f.json, f.omitempty) for f in reading.fields] == [("ts", False), ("value", True), ("unit", True)]


def test_the_code_reader_honours_include_and_exclude(code) -> None:
    assert list(read_go(FIX / "goapp", include=["internal"], exclude=["internal/undoc"]).packages) == [
        "internal/wire"
    ]
    with pytest.raises(CodeError, match="no Go packages"):
        read_go(FIX / "goapp", include=["nothing"])
    with pytest.raises(CodeError, match="no go.mod"):
        read_go(FIX)


REQ = {"id": "SW-RD-001.1", "statement": "The software shall send at most 20 readings a second."}


def test_an_allocation_must_name_real_components_and_invent_no_numbers(code) -> None:
    ok, problems = sdd.check(
        {"components": ["cmd/app"], "rationale": "It sends readings, at most 20 a second."}, REQ, code
    )
    assert problems == [] and ok["components"] == ["cmd/app"]
    _, problems = sdd.check({"components": ["cmd/nope"], "rationale": "x"}, REQ, code)
    assert "is not a component of the code" in problems[0]
    _, problems = sdd.check(
        {"components": ["internal/wire"], "rationale": "It buffers 64 readings."}, REQ, code
    )
    assert "states 64" in problems[0]
    _, problems = sdd.check({"components": [], "rationale": "", "reason": ""}, REQ, code)
    assert "does not say why" in problems[0]
    _, problems = sdd.check({"components": ["cmd/app"], "rationale": "It shall send them."}, REQ, code)
    assert 'must not say "shall"' in problems[0]


def test_a_contract_becomes_field_tables_and_case_counts() -> None:
    c = icd.read_contract(FIX / "contract")
    assert c["directory"] == "fixtures/contract"
    assert [f["name"] for f in c["files"]] == ["README.md", "cases.json", "msg.schema.json"]
    (schema,) = c["schemas"]
    assert schema["closed"]
    assert {f["field"]: (f["type"], f["required"], f["rule"]) for f in schema["fields"]} == {
        "ts": ("string", True, "format date-time"),
        "value": ("number or null", False, "≥ 0"),
        "unit": ("string", False, "pattern `^[a-z]+$`"),
    }
    assert c["cases"] == [{"file": "cases.json", "of": "messages", "valid": 1, "invalid": 1}]


def test_a_code_type_is_held_to_its_schema(code) -> None:
    assert icd.check_type("internal/wire.Reading", "msg.schema.json", code, FIX / "contract") == []
    errors = icd.check_type("internal/wire.Bad", "msg.schema.json", code, FIX / "contract")
    assert "carries 'extra', which msg.schema.json does not allow" in errors[0]
    assert any("cannot carry 'unit'" in e for e in errors)
    assert any("may leave out 'ts' (omitempty)" in e for e in errors)
    assert (
        "no such struct" in icd.check_type("internal/wire.Nope", "msg.schema.json", code, FIX / "contract")[0]
    )


IRS = {"IRS-OUT-001": "The reader shall send each reading as JSON on topic data/{device} at QoS 1."}
SOURCES = {"contract/README.md": "A reading is sent on topic readings/{device} at QoS 0."}


def test_a_conflict_is_kept_only_when_both_quotes_are_word_for_word() -> None:
    good = {
        "requirement": "IRS-OUT-001",
        "requirement_says": "at QoS 1",
        "source": "contract/README.md",
        "source_says": "at QoS 0.",
        "requirement_value": "QoS 1",
        "source_value": "QoS 0",
        "explanation": "One reading cannot be sent at two qualities of service.",
    }
    kept, problems = icd.check_review({"conflicts": [good]}, IRS, SOURCES)
    assert problems == [] and kept[0]["requirement"] == "IRS-OUT-001"
    made_up = good | {"source_says": "at QoS 2"}
    kept, problems = icd.check_review({"conflicts": [made_up]}, IRS, SOURCES)
    assert kept == [] and "not in contract/README.md word for word" in problems[0]
    kept, problems = icd.check_review({"conflicts": [good | {"source": "elsewhere"}]}, IRS, SOURCES)
    assert kept == [] and "is not one of" in problems[0]
    assert icd.check_review({"conflicts": []}, IRS, SOURCES) == ([], [])
    kept, problems = icd.check_review({"conflicts": [good | {"source_value": "QoS 7"}]}, IRS, SOURCES)
    assert kept == [] and "source_value 'QoS 7' is not in source_says" in problems[0]


def test_a_source_that_says_less_is_not_a_conflict() -> None:
    irs = {"IRS-MAV-001": "The gateway shall read MAVLink 1 and MAVLink 2 frames."}
    sources = {"cmd": "link to read MAVLink from"}
    says_less = {
        "requirement": "IRS-MAV-001",
        "requirement_says": "read MAVLink 1 and MAVLink 2 frames",
        "requirement_value": "MAVLink 1 and MAVLink 2",
        "source": "cmd",
        "source_says": "read MAVLink from",
        "source_value": "MAVLink",
        "explanation": "The source does not say which versions.",
    }
    kept, problems = icd.check_review({"conflicts": [says_less]}, irs, sources)
    assert kept == [] and "the source says less" in problems[0]


def test_a_finding_both_statements_can_satisfy_is_set_aside(code, tmp_path: Path) -> None:
    from s1aip.models import FakeBackend
    from s1aip.prompts import PromptStore
    from s1aip.trace import TraceLog

    from s1asd.asking import Asker
    from s1asd.cli import ROOT
    from s1asd.design import Interface

    finding = {
        "requirement": "IRS-OUT-001",
        "requirement_says": "at QoS 1",
        "requirement_value": "QoS 1",
        "source": "contract/README.md",
        "source_says": "at QoS 0.",
        "source_value": "QoS 0",
        "explanation": "Two qualities of service.",
    }

    def reply(both: bool):
        def fn(messages):
            q = json.loads(messages[1]["content"])
            if "pair" in q:
                return json.dumps({"both_can_be_true": both, "why": "Because."})
            return json.dumps({"conflicts": [finding]})

        return fn

    prompts, log = PromptStore(ROOT / "prompts"), TraceLog(tmp_path / "t.jsonl")
    from s1asd.design import Design

    design = Design(FIX / "goapp", (), (), (Interface("out", "Out", ("IRS-OUT-001",), FIX / "contract", {}),))
    srs = {
        "system_requirements": [{"id": "IRS-OUT-001", "kind": "IRS", "text": IRS["IRS-OUT-001"]}],
        "software_requirements": [],
    }
    sdd_rec = {
        "allocations": [],
        "inputs": {
            "srs": {"tag": "SRS-reader-v1", "commit": "a" * 40},
            "code": {"module": "example.com/goapp", "commit": "", "sha256": code.sha256},
        },
    }
    from s1asd.project import load
    from s1asd.srs import load_template

    project = load(FIX / "project")
    template = load_template(ROOT / "templates" / "icd.toml", project, "ICD", icd.CONTENTS)
    for both, kept, aside in ((False, 1, 0), (True, 0, 1)):
        backend = FakeBackend(reply_fn=reply(both))
        asker = Asker(backend, "m", prompts.resolve("icd-review"), log, "reader")
        verifier = Asker(backend, "m", prompts.resolve("icd-verify"), log, "reader")
        rec = icd.build(
            project, design, srs, sdd_rec, "SDD-reader-v1", "c" * 40, code, asker, template, verifier
        )
        review = rec["interfaces"][0]["review"]
        assert (len(review["conflicts"]), len(review["set_aside"])) == (kept, aside)
    assert "Findings set aside on a second look" in icd.render(rec, project, template)


def test_srs_sdd_and_icd_end_to_end_with_a_stand_in(tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    project = tmp_path / "fixtures"
    shutil.copytree(FIX, project)
    store, trace = tmp_path / "docs", ["--trace", str(tmp_path / "t.jsonl")]
    args = [str(project / "project"), "--store", str(store), "--fake"]
    assert main([*trace, "srs", *args]) == 0
    assert main([*trace, "sdd", *args]) == 0
    sdd_rec = json.loads((store / "reader" / "SDD.json").read_text())
    assert [c["path"] for c in sdd_rec["components"]] == ["cmd/app", "internal/wire"]
    assert all(a["components"] for a in sdd_rec["allocations"])
    assert main([*trace, "icd", *args]) == 0
    out = capsys.readouterr().out
    assert "IRS-OUT-001 names data/{device}, which neither the contract nor the code mentions" in out
    assert "IRS-STS-001 names /status" in out
    md = (store / "reader" / "ICD.md").read_text()
    assert "Code type `internal/wire.Reading` matches `msg.schema.json`." in md
    assert "| `value` | number or null | no | ≥ 0 |" in md
    # The same inputs again: no new versions.
    assert main([*trace, "sdd", *args]) == 0 and main([*trace, "icd", *args]) == 0
    assert "unchanged" in capsys.readouterr().out
    # Code that changed since the SDD was drawn: the ICD waits for a new SDD.
    (project / "goapp" / "internal" / "wire" / "wire.go").write_text(
        (project / "goapp" / "internal" / "wire" / "wire.go").read_text() + "\n// changed\n"
    )
    assert main([*trace, "icd", *args]) == 1
    assert "run `s1asd sdd` first" in capsys.readouterr().err
