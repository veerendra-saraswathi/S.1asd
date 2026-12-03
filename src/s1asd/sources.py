"""Source documents: read Markdown, text or Word files into numbered lines.

A Word file (.docx) is read with the standard library: its paragraphs become lines and
each table row one line, cells joined by " | ". Nothing is fetched or converted outside
this process.
"""

from __future__ import annotations

import hashlib
import zipfile
from dataclasses import dataclass
from pathlib import Path
from xml.etree import ElementTree

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"

KINDS = ("SYSRS", "IRS", "MOM")


class SourceError(Exception):
    pass


@dataclass(frozen=True)
class Source:
    kind: str  # SYSRS, IRS or MOM
    path: Path
    name: str  # as the project names it
    sha256: str
    lines: tuple[str, ...]


def _docx_lines(path: Path) -> list[str]:
    try:
        with zipfile.ZipFile(path) as z:
            xml = z.read("word/document.xml")
    except (zipfile.BadZipFile, KeyError) as e:
        raise SourceError(f"{path}: not a Word document ({e})") from e
    body = ElementTree.fromstring(xml).find(f"{W}body")
    lines: list[str] = []

    def text(el) -> str:
        return "".join(t.text or "" for t in el.iter(f"{W}t"))

    for el in body if body is not None else []:
        if el.tag == f"{W}p":
            lines.append(text(el))
        elif el.tag == f"{W}tbl":
            for row in el.iter(f"{W}tr"):
                lines.append("| " + " | ".join(text(c).strip() for c in row.iter(f"{W}tc")) + " |")
    return lines


def read(kind: str, path: Path, name: str | None = None) -> Source:
    if kind not in KINDS:
        raise SourceError(f"unknown source kind {kind!r}: one of {', '.join(KINDS)}")
    if not path.is_file():
        raise SourceError(f"{path}: no such file")
    raw = path.read_bytes()
    if path.suffix.lower() == ".docx":
        lines = _docx_lines(path)
    elif path.suffix.lower() in (".md", ".txt"):
        try:
            lines = raw.decode("utf-8").splitlines()
        except UnicodeDecodeError as e:
            raise SourceError(f"{path}: not UTF-8") from e
    else:
        raise SourceError(f"{path}: read .md, .txt or .docx, not {path.suffix or 'no extension'}")
    return Source(kind, path, name or path.name, hashlib.sha256(raw).hexdigest(), tuple(lines))
