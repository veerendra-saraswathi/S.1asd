"""What the code holds: its packages, their documentation, dependencies, flags and types.

Read from the source with the standard library, without building it or running a
toolchain, so it works on any machine with a checkout. Go is read today. A package is a
directory of .go files (tests and testdata left out); for each it records:

  its doc comment            written by the people who wrote the package
  the files and lines        how big it is
  the packages it imports    within the module: the architecture's dependencies
  its exported names         what it offers the rest of the program
  its command-line flags     name, default, environment variable and help text
  its structs' fields        with their JSON names, to hold a type to its contract

Nothing here is inferred: a fact is in the code or it is not recorded. The SDD's
architecture, component and configuration sections are assembled from these facts; the
model only says which components implement which requirement.
"""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
from dataclasses import asdict, dataclass, field
from pathlib import Path


class CodeError(Exception):
    pass


@dataclass
class Flag:
    name: str
    default: str
    env: str
    usage: str
    package: str


@dataclass
class Field:
    name: str
    type: str
    json: str  # "" when the field has no json tag
    omitempty: bool


@dataclass
class Struct:
    name: str
    fields: list[Field]


@dataclass
class Package:
    path: str  # relative to the code root, "." for the root itself
    name: str
    doc: str
    files: list[str]
    lines: int
    imports: list[str]  # other packages of this module, by path
    exported: list[str]
    flags: list[Flag] = field(default_factory=list)
    structs: list[Struct] = field(default_factory=list)

    @property
    def command(self) -> bool:
        return self.name == "main"

    @property
    def summary(self) -> str:
        """The doc comment's first paragraph, on one line."""
        para = self.doc.split("\n\n", 1)[0]
        return re.sub(r"\s+", " ", para).strip()


@dataclass
class Test:
    name: str  # TestSomething
    package: str  # the package directory, as in Code.packages
    file: str
    line: int
    doc: str  # the comment above it, if any
    body: str = ""  # its source, up to BODY_LINES lines: what it really checks

    @property
    def id(self) -> str:
        return f"{self.package}.{self.name}"


@dataclass
class Code:
    root: Path
    language: str
    module: str
    commit: str  # "" when the root is not in a git repository
    dirty: bool
    sha256: str  # of every file read, with its path
    packages: dict[str, Package]
    tests: list[Test] = field(default_factory=list)
    tests_sha256: str = ""  # of every test file read

    def to_dict(self) -> dict:
        d = asdict(self)
        d["root"] = self.root.name
        return d

    def text_of(self, path: str) -> str:
        """Everything a package's facts say, for checking what a model claims about it."""
        p = self.packages[path]
        flags = " ".join(f"-{f.name} {f.default} {f.env} {f.usage}" for f in p.flags)
        return f"{p.path} {p.name} {p.doc} {' '.join(p.exported)} {flags}"


# --- Go --------------------------------------------------------------------------------

_PACKAGE = re.compile(r"^package\s+(\w+)", re.MULTILINE)
_IMPORT_ONE = re.compile(r'^import\s+(?:\w+\s+|\.\s+|_\s+)?"([^"]+)"', re.MULTILINE)
_IMPORT_BLOCK = re.compile(r"^import\s*\((.*?)^\)", re.MULTILINE | re.DOTALL)
_EXPORTED = re.compile(
    r"^(?:func\s+(?:\(\s*\w*\s*\*?(\w+)(?:\[[^\]]*\])?\s*\)\s*)?([A-Z]\w*)|type\s+([A-Z]\w*)"
    r"|(?:const|var)\s+([A-Z]\w*))",
    re.MULTILINE,
)
_STRUCT = re.compile(r"^type\s+(\w+)\s+struct\s*\{(.*?)^\}", re.MULTILINE | re.DOTALL)
_FIELD = re.compile(r"^\s*([A-Z]\w*)\s+([^\s`/]+)\s*(`[^`]*`)?")
_JSON_TAG = re.compile(r'json:"([^"]*)"')
_FLAG_CALL = re.compile(r"\b\w+\.(String|Bool|Int|Int64|Uint|Uint64|Float64|Duration)(Var)?\(")
_STRING = re.compile(r'"(?:[^"\\]|\\.)*"|`[^`]*`')


def _unquote(lit: str) -> str:
    return lit[1:-1] if lit.startswith("`") else json.loads(lit)


def _args(src: str, start: int) -> list[str] | None:
    """The top-level arguments of the call whose "(" is at src[start - 1]."""
    depth, args, cur, i = 0, [], [], start
    while i < len(src):
        c = src[i]
        if c in '"`':
            m = _STRING.match(src, i)
            if not m:
                return None
            cur.append(m.group())
            i = m.end()
            continue
        if c in "([{":
            depth += 1
        elif c in ")]}":
            if depth == 0:
                args.append("".join(cur).strip())
                return args
            depth -= 1
        elif c == "," and depth == 0:
            args.append("".join(cur).strip())
            cur = []
            i += 1
            continue
        cur.append(c)
        i += 1
    return None


def _literal(expr: str) -> str | None:
    """A string literal, or literals joined with +; None for anything else."""
    parts = [p.strip() for p in re.split(r"\s*\+\s*(?=[\"`])", expr.strip())]
    if parts and all(_STRING.fullmatch(p) for p in parts):
        return "".join(_unquote(p) for p in parts)
    return None


def _default(expr: str) -> tuple[str, str]:
    """(default, environment variable) of a flag's default expression."""
    m = re.fullmatch(r'\w+\(\s*("[^"]*")\s*,\s*(.+)\)', expr.strip(), re.DOTALL)  # env("VAR", default)
    if m:
        inner = _literal(m.group(2))
        return (inner if inner is not None else m.group(2).strip()), _unquote(m.group(1))
    m = re.fullmatch(r'os\.Getenv\(\s*("[^"]*")\s*\)', expr.strip())
    if m:
        return "", _unquote(m.group(1))
    lit = _literal(expr)
    return (lit if lit is not None else expr.strip()), ""


def _flags(src: str, package: str) -> list[Flag]:
    out = []
    for m in _FLAG_CALL.finditer(src):
        args = _args(src, m.end())
        if not args:
            continue
        if m.group(2):  # fs.StringVar(&x, "name", default, "usage")
            args = args[1:]
        if len(args) != 3:
            continue
        name, usage = _literal(args[0]), _literal(args[2])
        if name is None or usage is None:
            continue
        default, env = _default(args[1])
        out.append(Flag(name, default, env, re.sub(r"\s+", " ", usage), package))
    return out


def _doc(src: str) -> str:
    """The comment directly above the package clause."""
    m = _PACKAGE.search(src)
    if not m:
        return ""
    lines = src[: m.start()].rstrip("\n").split("\n")
    doc: list[str] = []
    for line in reversed(lines):
        s = line.strip()
        if not s.startswith("//") or s.startswith(("//go:", "// +build")):
            break
        doc.append(s[2:].removeprefix(" "))
    return "\n".join(reversed(doc)).strip()


def _imports(src: str) -> list[str]:
    found = _IMPORT_ONE.findall(src)
    for block in _IMPORT_BLOCK.findall(src):
        found += re.findall(r'"([^"]+)"', block)
    return found


def _structs(src: str) -> list[Struct]:
    out = []
    for m in _STRUCT.finditer(src):
        fields = []
        for line in m.group(2).split("\n"):
            f = _FIELD.match(line)
            if not f:
                continue
            tag = _JSON_TAG.search(f.group(3) or "")
            parts = tag.group(1).split(",") if tag else [""]
            fields.append(Field(f.group(1), f.group(2), parts[0], "omitempty" in parts[1:]))
        out.append(Struct(m.group(1), fields))
    return out


_TEST_FUNC = re.compile(r"^func\s+(Test[A-Z0-9_]\w*)\s*\(\s*\w+\s+\*testing\.T\s*\)", re.MULTILINE)


BODY_LINES = 60


def _body(src: str, start: int) -> str:
    end = src.find("\n}", start)
    lines = src[start : end + 2 if end >= 0 else len(src)].split("\n")
    if len(lines) > BODY_LINES:
        lines = [*lines[:BODY_LINES], f"\t// ... {len(lines) - BODY_LINES} more lines"]
    return "\n".join(lines)


def _tests(src: str, package: str, file: str) -> list[Test]:
    out = []
    for m in _TEST_FUNC.finditer(src):
        before = src[: m.start()].rstrip("\n").split("\n")
        doc: list[str] = []
        for line in reversed(before):
            if not line.startswith("//"):
                break
            doc.append(line[2:].removeprefix(" "))
        out.append(
            Test(
                m.group(1),
                package,
                file,
                src[: m.start()].count("\n") + 1,
                " ".join(reversed(doc)).strip(),
                _body(src, m.start()),
            )
        )
    return out


def _git(root: Path, *args: str) -> str | None:
    done = subprocess.run(["git", "-C", str(root), *args], check=False, capture_output=True, text=True)
    return done.stdout.strip() if done.returncode == 0 else None


def _wanted(rel: str, include: list[str], exclude: list[str]) -> bool:
    def under(prefix: str) -> bool:
        return rel == prefix or rel.startswith(prefix.rstrip("/") + "/")

    return (not include or any(under(p) for p in include)) and not any(under(p) for p in exclude)


def read_go(root: Path, include: list[str] | None = None, exclude: list[str] | None = None) -> Code:
    root = Path(root).resolve()
    gomod = root / "go.mod"
    if not gomod.is_file():
        raise CodeError(f"{root}: no go.mod (the code root is a Go module's directory)")
    m = re.search(r"^module\s+(\S+)", gomod.read_text(encoding="utf-8"), re.MULTILINE)
    if not m:
        raise CodeError(f"{gomod}: no module line")
    module = m.group(1)
    include, exclude = include or [], exclude or []
    by_dir: dict[str, list[Path]] = {}
    test_files: list[Path] = []
    for f in sorted(root.rglob("*.go")):
        rel = f.relative_to(root)
        if {"testdata", "vendor"} & set(rel.parts[:-1]) or not _wanted(
            rel.parent.as_posix(), include, exclude
        ):
            continue
        if f.name.endswith("_test.go"):
            test_files.append(f)
        else:
            by_dir.setdefault(rel.parent.as_posix(), []).append(f)
    if not by_dir:
        raise CodeError(f"{root}: no Go packages match include {include} and exclude {exclude}")
    h = hashlib.sha256()
    packages: dict[str, Package] = {}
    for d, files in sorted(by_dir.items()):
        name, docs, imports, exported, flags, structs, lines = "", [], set(), [], [], [], 0
        for f in files:
            raw = f.read_bytes()
            h.update(f.relative_to(root).as_posix().encode() + b"\0" + raw + b"\0")
            src = raw.decode("utf-8", errors="replace")
            lines += src.count("\n")
            pm = _PACKAGE.search(src)
            name = name or (pm.group(1) if pm else "")
            docs.append(_doc(src))
            for imp in _imports(src):
                if imp.startswith(module + "/"):
                    imports.add(imp.removeprefix(module + "/"))
            for e in _EXPORTED.finditer(src):
                recv, fn, typ, val = e.groups()
                exported.append(f"{recv}.{fn}" if recv else (fn or typ or val))
            flags += _flags(src, d)
            structs += _structs(src)
        packages[d] = Package(
            path=d,
            name=name,
            doc=max(docs, key=len),
            files=[f.name for f in files],
            lines=lines,
            imports=sorted(imports),
            exported=list(dict.fromkeys(exported)),
            flags=flags,
            structs=structs,
        )
    th = hashlib.sha256()
    tests: list[Test] = []
    for f in test_files:
        raw = f.read_bytes()
        rel = f.relative_to(root)
        th.update(rel.as_posix().encode() + b"\0" + raw + b"\0")
        tests += _tests(raw.decode("utf-8", errors="replace"), rel.parent.as_posix(), f.name)
    commit = _git(root, "rev-parse", "HEAD") or ""
    dirty = bool(commit and _git(root, "status", "--porcelain", "--", "."))
    return Code(root, "go", module, commit, dirty, h.hexdigest(), packages, tests, th.hexdigest())
