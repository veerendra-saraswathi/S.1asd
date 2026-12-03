"""Requirements and decisions are found by rule, with nothing guessed."""

from __future__ import annotations

import zipfile
from pathlib import Path

import pytest

from s1asd.extract import extract
from s1asd.project import ProjectError, load
from s1asd.sources import SourceError, read

EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "telemetry-gateway"


def write(tmp: Path, name: str, text: str) -> Path:
    path = tmp / name
    path.write_text(text, encoding="utf-8")
    return path


def test_the_example_holds_what_it_says() -> None:
    ex = extract(load(EXAMPLE).sources)
    assert len(ex.of_kind("SYSRS")) == 10 and len(ex.of_kind("IRS")) == 5
    assert ex.errors == [] and ex.warnings == []
    assert ex.requirements["SYS-TLM-002"].text.endswith("with up to 100 drones connected.")
    assert ex.requirements["SYS-TLM-002"].line == 10
    d2 = ex.decisions[1]
    assert d2.id == "MOM-2026-11-20-D2" and d2.refs == ("SYS-TLM-004",)
    assert d2.text.endswith("counts what it dropped.")
    assert [d.id for d in ex.decisions_on("SYS-SEC-003")] == ["MOM-2026-11-20-D3"]


def test_the_forms_a_requirement_takes(tmp_path: Path) -> None:
    src = write(
        tmp_path,
        "s.md",
        "SYS-1: The system shall do one thing.\n"
        "- **SYS-2** The system shall do\n  a second thing.\n"
        "1. SYS-3 - The system shall do a third.\n"
        "| SYS-4 | The system shall do a fourth. | Test |\n",
    )
    ex = extract([read("SYSRS", src)])
    assert {r.id: r.text for r in ex.requirements.values()} == {
        "SYS-1": "The system shall do one thing.",
        "SYS-2": "The system shall do a second thing.",
        "SYS-3": "The system shall do a third.",
        "SYS-4": "The system shall do a fourth.",
    }


def test_what_is_not_a_requirement_is_reported(tmp_path: Path) -> None:
    src = write(
        tmp_path, "s.md", "The system shall do it, but has no number.\n\nSYS-9: A note with no obligation.\n"
    )
    ex = extract([read("SYSRS", src)])
    assert ex.requirements == {}
    assert ex.warnings == [
        "s.md:1: a 'shall' with no identifier is not taken as a requirement",
        "s.md:3: SYS-9 states no 'shall': not taken as a requirement",
    ]


def test_a_requirement_defined_twice_is_an_error(tmp_path: Path) -> None:
    a = write(tmp_path, "a.md", "SYS-1: The system shall go.\n")
    b = write(tmp_path, "b.md", "SYS-1: The system shall stop.\n")
    ex = extract([read("SYSRS", a), read("IRS", b)])
    assert ex.errors == ["b.md:1: SYS-1 is already defined at a.md:1"]
    assert ex.requirements["SYS-1"].text == "The system shall go."


def test_decisions_name_what_they_apply_to(tmp_path: Path) -> None:
    sysrs = write(tmp_path, "s.md", "SYS-1: The system shall go.\n")
    mom = write(
        tmp_path,
        "mom-review-2.md",
        "# Decisions\n- SYS-1 goes at noon.\n- Nothing named here.\n\n# Actions\n- Not a decision.\n"
        "Decision: SYS-7 is dropped.\n",
    )
    ex = extract([read("SYSRS", sysrs), read("MOM", mom)])
    assert [(d.id, d.refs) for d in ex.decisions] == [
        ("MOM-REVIEW-2-D1", ("SYS-1",)),
        ("MOM-REVIEW-2-D2", ()),
        ("MOM-REVIEW-2-D3", ("SYS-7",)),
    ]
    assert "mom-review-2.md:7: MOM-REVIEW-2-D3 names SYS-7, which no source defines" in ex.warnings
    assert "mom-review-2.md:3: MOM-REVIEW-2-D2 names no requirement, so it is applied to none" in ex.warnings


def test_a_word_document_is_read(tmp_path: Path) -> None:
    w = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'

    def p(text: str) -> str:
        return f"<w:p><w:r><w:t>{text}</w:t></w:r></w:p>"

    cell = "<w:tc>{}</w:tc>"
    xml = (
        f"<w:document {w}><w:body>{p('Requirements')}{p('SYS-1: The system shall go.')}"
        f"<w:tbl><w:tr>{cell.format(p('SYS-2'))}{cell.format(p('The system shall stop.'))}</w:tr></w:tbl>"
        "</w:body></w:document>"
    )
    path = tmp_path / "sysrs.docx"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml", xml)
    ex = extract([read("SYSRS", path)])
    assert {r.id: (r.text, r.line) for r in ex.requirements.values()} == {
        "SYS-1": ("The system shall go.", 2),
        "SYS-2": ("The system shall stop.", 3),
    }


def test_unreadable_sources_are_refused(tmp_path: Path) -> None:
    with pytest.raises(SourceError, match="not a Word document"):
        read("SYSRS", write(tmp_path, "x.docx", "not a zip"))
    with pytest.raises(SourceError, match="read .md, .txt or .docx"):
        read("SYSRS", write(tmp_path, "x.pdf", "%PDF"))
    with pytest.raises(ProjectError, match="needs at least one sysrs"):
        load(write(tmp_path, "project.toml", '[project]\nid = "p1"\nname = "P"\nscope = "S"\n'))
