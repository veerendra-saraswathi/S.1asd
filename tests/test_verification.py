"""The STP and STR: tests read from code, the model's plan checked, verdicts from a run."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from s1asd import verification as v
from s1asd.cli import main
from s1asd.code import read_go

FIX = Path(__file__).parent / "fixtures"
RESULTS = (FIX / "go-test.json").read_text()


@pytest.fixture(autouse=True)
def git_identity(monkeypatch: pytest.MonkeyPatch) -> None:
    for who in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{who}_NAME", "Test")
        monkeypatch.setenv(f"GIT_{who}_EMAIL", "test@example.invalid")


@pytest.fixture(scope="module")
def code():
    return read_go(FIX / "goapp")


def test_tests_are_read_with_their_comments(code) -> None:
    tests = {t.id: t for t in code.tests}
    assert set(tests) == {
        "cmd/app.TestRateIsAtMost20",
        "internal/wire.TestEncodeKeepsTheTimestamp",
        "internal/wire.TestValueIsOptional",
    }  # helperNotATest takes *testing.T but is not a test
    assert tests["internal/wire.TestEncodeKeepsTheTimestamp"].doc == "A reading's timestamp is kept as given."
    assert tests["internal/wire.TestEncodeKeepsTheTimestamp"].line == 6
    assert code.tests_sha256 and code.tests_sha256 != code.sha256
    assert v._words("TestRateIsAtMost20") == "rate is at most20"


REQ = {"id": "SW-RD-001.1", "statement": "The software shall send at most 20 readings a second."}


def test_a_plan_must_name_real_tests_and_invent_no_numbers(code) -> None:
    ok, problems = v.check_plan(
        {"tests": ["cmd/app.TestRateIsAtMost20"], "rationale": "It checks the rate is at most 20."}, REQ, code
    )
    assert problems == [] and ok["tests"] == ["cmd/app.TestRateIsAtMost20"]
    _, problems = v.check_plan({"tests": ["cmd/app.TestNope"], "rationale": "x"}, REQ, code)
    assert "is not a test in the code" in problems[0]
    _, problems = v.check_plan(
        {"tests": ["internal/wire.TestValueIsOptional"], "rationale": "It sends 50."}, REQ, code
    )
    assert "states 50" in problems[0]
    _, problems = v.check_plan({"tests": [], "reason": ""}, REQ, code)
    assert "does not say why" in problems[0]


def test_go_test_output_becomes_top_level_results() -> None:
    results, broken = v.parse_go_test(RESULTS, "example.com/goapp")
    assert {k: r["result"] for k, r in results.items()} == {
        "cmd/app.TestRateIsAtMost20": "skip",
        "internal/wire.TestEncodeKeepsTheTimestamp": "pass",
        "internal/wire.TestValueIsOptional": "fail",
    }  # the subtest is covered by its parent
    assert "value lost" in results["internal/wire.TestValueIsOptional"]["output"]
    assert broken == ["internal/broken"]


@pytest.mark.parametrize(
    ("entry", "want"),
    [
        ({"by": "person", "tests": []}, "BY_PERSON"),
        ({"by": "test", "tests": []}, "NOT_TESTED"),
        ({"by": "test", "tests": ["internal/wire.TestEncodeKeepsTheTimestamp"]}, "VERIFIED"),
        (
            {
                "by": "test",
                "tests": ["internal/wire.TestEncodeKeepsTheTimestamp"],
                "coverage": {"internal/wire.TestEncodeKeepsTheTimestamp": {"covers": "part"}},
            },
            "PARTLY_VERIFIED",
        ),
        (
            {
                "by": "test",
                "tests": ["internal/wire.TestEncodeKeepsTheTimestamp", "internal/wire.TestValueIsOptional"],
            },
            "FAILED",
        ),
        ({"by": "test", "tests": ["cmd/app.TestRateIsAtMost20"]}, "NOT_RUN"),
        ({"by": "test", "tests": ["cmd/app.TestGone"]}, "NOT_RUN"),
    ],
)
def test_a_requirements_verdict_follows_from_its_tests(entry: dict, want: str) -> None:
    results, _ = v.parse_go_test(RESULTS, "example.com/goapp")
    assert v.verdict(entry, results)[0] == want


def test_plan_and_report_end_to_end(tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    project = tmp_path / "fixtures"
    shutil.copytree(FIX, project)
    store, trace = tmp_path / "docs", ["--trace", str(tmp_path / "t.jsonl")]
    args = [str(project / "project"), "--store", str(store)]
    for command in ("srs", "sdd", "stp"):
        assert main([*trace, command, *args, "--fake"]) == 0
    stp = json.loads((store / "reader" / "STP.json").read_text())
    assert len(stp["tests"]) == 3 and all(p["tests"] for p in stp["plan"])
    code = main([*trace, "str", *args, "--results", str(project / "go-test.json")])
    report = json.loads((store / "reader" / "STR.json").read_text())
    verdicts = report["checks"]["verdicts"]
    assert sum(verdicts.values()) == len(stp["plan"])
    assert report["checks"]["errors"] == [
        "package internal/broken failed with no test result: it may not build"
    ]
    assert code == 2  # the report is written, and says something failed
    md = (store / "reader" / "STR.md").read_text()
    assert "No model was used" in md and "Results read from `go-test.json`" in md
    capsys.readouterr()
    # Tests that changed since the plan was drawn: the report waits for a new plan.
    test_file = project / "goapp" / "internal" / "wire" / "wire_test.go"
    test_file.write_text(test_file.read_text() + "\nfunc TestNew(t *testing.T) {}\n")
    assert main([*trace, "str", *args, "--results", str(project / "go-test.json")]) == 1
    assert "draw it again first" in capsys.readouterr().err


@pytest.mark.skipif(not v.env_go(), reason="go is not installed")
def test_a_real_run_of_the_fixtures_tests(code) -> None:
    output, run = v.run_go_test(code, ())
    results, broken = v.parse_go_test(output, code.module)
    assert broken == [] and run["toolchain"].startswith("go version")
    assert {k: r["result"] for k, r in results.items()} == {
        "cmd/app.TestRateIsAtMost20": "pass",
        "internal/wire.TestEncodeKeepsTheTimestamp": "pass",
        "internal/wire.TestValueIsOptional": "pass",
    }


def test_a_test_the_second_look_cannot_confirm_is_dropped(code, tmp_path: Path) -> None:
    from s1aip.models import FakeBackend
    from s1aip.prompts import PromptStore
    from s1aip.trace import TraceLog

    from s1asd.asking import Asker
    from s1asd.cli import ROOT
    from s1asd.project import load
    from s1asd.srs import load_template

    body = next(t for t in code.tests if t.name == "TestEncodeKeepsTheTimestamp").body
    assert body.startswith("func TestEncodeKeepsTheTimestamp") and body.rstrip().endswith("}")

    def reply(confirm: bool):
        def fn(messages):
            q = json.loads(messages[1]["content"])
            if "test_check" in q:
                return json.dumps(
                    {
                        "covers": confirm,
                        "evidence": 'if Encode(Reading{TS: "x"}) != "x" {',
                        "why": "It checks the timestamp only.",
                    }
                )
            return json.dumps(
                {
                    "tests": ["internal/wire.TestEncodeKeepsTheTimestamp"],
                    "rationale": "It encodes.",
                    "reason": "",
                }
            )

        return fn

    project = load(FIX / "project")
    template = load_template(ROOT / "templates" / "stp.toml", project, "STP", v.STP_CONTENTS)
    srs = {"software_requirements": [REQ | {"verification": "Test"}]}
    sdd = {"allocations": []}
    prompts, log = PromptStore(ROOT / "prompts"), TraceLog(tmp_path / "t.jsonl")
    t = "internal/wire.TestEncodeKeepsTheTimestamp"
    results = {t: {"result": "pass"}}
    for confirm, tests, want in (
        ("all", [t], "VERIFIED"),
        ("part", [t], "PARTLY_VERIFIED"),
        ("none", [], "NOT_TESTED"),
    ):
        backend = FakeBackend(reply_fn=reply(confirm))
        asker = Asker(backend, "m", prompts.resolve("stp-plan"), log, "reader")
        confirmer = Asker(backend, "m", prompts.resolve("stp-confirm"), log, "reader")
        rec = v.build_plan(
            project,
            srs,
            ("SRS-reader-v1", "a" * 40),
            sdd,
            ("SDD-reader-v1", "b" * 40),
            code,
            asker,
            template,
            confirmer,
        )
        (p,) = rec["plan"]
        assert p["tests"] == tests
        assert v.verdict(p, results)[0] == want
    assert p["dropped"][0]["why"] == "It checks the timestamp only."
    assert rec["checks"]["untested"] == 1 and rec["checks"]["dropped"] == 1
    _, problems = v.check_confirm(
        {"covers": "all", "evidence": 't.Fatal("made up")', "why": "x"}, "func T() {}"
    )
    assert "copied exactly" in problems[0]
    assert "dropped on reading the test's source" in v.render_plan(rec, project, template)


def test_an_approved_plan_settles_what_the_second_look_left_partial() -> None:
    results, _ = v.parse_go_test(RESULTS, "example.com/goapp")
    part = {
        "by": "test",
        "tests": ["internal/wire.TestEncodeKeepsTheTimestamp"],
        "coverage": {"internal/wire.TestEncodeKeepsTheTimestamp": {"covers": "part"}},
    }
    assert v.verdict(part, results)[0] == "PARTLY_VERIFIED"
    assert v.verdict(part, results, approved=True)[0] == "VERIFIED"
    # Approval changes what passing tests mean, not whether they passed.
    failing = {**part, "tests": [*part["tests"], "internal/wire.TestValueIsOptional"]}
    assert v.verdict(failing, results, approved=True)[0] == "FAILED"
    approval = {"source": "S2", "document": "DOC-X-STP", "revision": "v4"}
    assert v._basis("VERIFIED", part, approval) == "plan approved (DOC-X-STP v4 baselined in S2)"
    assert v._basis("PARTLY_VERIFIED", part, approval) == ""
