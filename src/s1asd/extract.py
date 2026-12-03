"""Find the requirements and decisions in the source documents, without a model.

A requirement is a statement with an identifier and the word "shall":

    SYS-TLM-001: The system shall carry ...          (a line or a list item)
    **SYS-TLM-001** The system shall carry ...       (bold identifier)
    | SYS-TLM-001 | The system shall carry ... |     (a table row)

Its text runs on over the following lines until a blank line, a heading or the next
item. A "shall" with no identifier is not taken as a requirement, since nothing could
trace to it: it is reported, so a person can number it.

A decision is an item under a "Decisions" heading in minutes of meeting, or a line that
starts "Decision:". Its identifier is the minutes' file name and its number there
(MOM-2026-11-20-D2), and it applies to the requirements it names.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from .sources import Source

ID = r"[A-Z][A-Z0-9]*(?:-[A-Z0-9]+)*-\d{1,4}"
_ID = re.compile(rf"\b{ID}\b")
_LINE = re.compile(
    rf"^\s*(?:[-*+]\s+|\d+[.)]\s+)?(?:\*\*)?(?P<id>{ID})(?:\*\*)?\s*[:.–—-]?\s+(?P<text>\S.*)$"
)
_SHALL = re.compile(r"\bshall\b", re.IGNORECASE)
_HEADING = re.compile(r"^\s*(#{1,6}\s+|[A-Z][A-Za-z ]{2,40}:\s*$)")
_ITEM = re.compile(r"^\s*(?:[-*+]\s+|\d+[.)]\s+)(?P<text>.+)$")
_DECISION_HEAD = re.compile(r"^\s*(?:#{1,6}\s*)?decisions?\s*:?\s*$", re.IGNORECASE)
_DECISION_LINE = re.compile(r"^\s*(?:[-*+]\s+)?decision\s*:\s*(?P<text>.+)$", re.IGNORECASE)
_DECISION_NUMBER = re.compile(r"^(?:\*\*)?(?P<n>D\d{1,3})(?:\*\*)?\s*[:.–—-]\s*(?P<text>.+)$")


@dataclass(frozen=True)
class Requirement:
    id: str
    kind: str  # SYSRS or IRS
    text: str
    source: str
    line: int


@dataclass(frozen=True)
class Decision:
    id: str
    text: str
    refs: tuple[str, ...]  # the requirement identifiers it names
    source: str
    line: int


@dataclass
class Extraction:
    requirements: dict[str, Requirement] = field(default_factory=dict)
    decisions: list[Decision] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    def of_kind(self, kind: str) -> list[Requirement]:
        return [r for r in self.requirements.values() if r.kind == kind]

    def decisions_on(self, req_id: str) -> list[Decision]:
        return [d for d in self.decisions if req_id in d.refs]


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", text.replace("**", "")).strip()


def _requirements(src: Source, out: Extraction) -> None:
    lines = src.lines
    i = 0
    while i < len(lines):
        line = lines[i]
        n = i + 1
        i += 1
        if line.lstrip().startswith("|"):
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            ids = [c.replace("*", "") for c in cells if re.fullmatch(rf"\**{ID}\**", c)]
            texts = [c for c in cells if _SHALL.search(c)]
            if ids and texts:
                _add(out, Requirement(ids[0], src.kind, _clean(texts[0]), src.name, n))
            elif texts:
                out.warnings.append(
                    f"{src.name}:{n}: a 'shall' with no identifier is not taken as a requirement"
                )
            continue
        m = _LINE.match(line)
        if not m:
            if _SHALL.search(line) and not _HEADING.match(line):
                out.warnings.append(
                    f"{src.name}:{n}: a 'shall' with no identifier is not taken as a requirement"
                )
            continue
        text = [m.group("text")]
        while (
            i < len(lines)
            and lines[i].strip()
            and not (
                _LINE.match(lines[i])
                or _HEADING.match(lines[i])
                or _ITEM.match(lines[i])
                or lines[i].lstrip().startswith("|")
            )
        ):
            text.append(lines[i])
            i += 1
        statement = _clean(" ".join(text))
        if not _SHALL.search(statement):
            out.warnings.append(
                f"{src.name}:{n}: {m.group('id')} states no 'shall': not taken as a requirement"
            )
            continue
        _add(out, Requirement(m.group("id"), src.kind, statement, src.name, n))


def _add(out: Extraction, req: Requirement) -> None:
    if req.id in out.requirements:
        first = out.requirements[req.id]
        out.errors.append(
            f"{req.source}:{req.line}: {req.id} is already defined at {first.source}:{first.line}"
        )
        return
    out.requirements[req.id] = req


def _decisions(src: Source, out: Extraction) -> None:
    stem = re.sub(r"[^A-Z0-9]+", "-", Path(src.name).stem.upper()).strip("-")
    prefix = stem if stem.startswith("MOM") else f"MOM-{stem}"
    under = False
    count = 0
    lines = src.lines
    i = 0
    while i < len(lines):
        line, n = lines[i], i + 1
        i += 1
        if _DECISION_HEAD.match(line):
            under = True
            continue
        if under and _HEADING.match(line):
            under = False
        text = None
        m = _DECISION_LINE.match(line)
        if m:
            text = m.group("text")
        elif under:
            item = _ITEM.match(line)
            if item:
                text = item.group("text")
        if text is None:
            continue
        # The item runs on over indented or plain lines until a blank line or the next item.
        while (
            i < len(lines)
            and lines[i].strip()
            and not (_ITEM.match(lines[i]) or _HEADING.match(lines[i]) or _DECISION_LINE.match(lines[i]))
        ):
            text += " " + lines[i]
            i += 1
        count += 1
        number = f"D{count}"
        numbered = _DECISION_NUMBER.match(text.strip())
        if numbered:
            number, text = numbered.group("n"), numbered.group("text")
        text = _clean(text)
        out.decisions.append(
            Decision(f"{prefix}-{number}", text, tuple(dict.fromkeys(_ID.findall(text))), src.name, n)
        )


def extract(sources: list[Source]) -> Extraction:
    out = Extraction()
    for src in sources:
        if src.kind in ("SYSRS", "IRS"):
            _requirements(src, out)
        else:
            _decisions(src, out)
    for d in out.decisions:
        unknown = [r for r in d.refs if r not in out.requirements]
        if unknown:
            out.warnings.append(
                f"{d.source}:{d.line}: {d.id} names {', '.join(unknown)}, which no source defines"
            )
        if not d.refs:
            out.warnings.append(f"{d.source}:{d.line}: {d.id} names no requirement, so it is applied to none")
    return out
