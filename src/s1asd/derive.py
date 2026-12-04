"""Ask the model for the software requirements one system requirement allocates, and check them.

The model writes only requirement statements. Each answer is checked before it is used:

  JSON in the asked-for form          one "shall" in each statement
  a verification method we know       sources it cites that exist, the parent among them
  every number in a statement appears in a source it cites (no invented values)
  "not software" answers each design decision on the requirement, by name

An answer that fails is sent back once with its problems. One that still fails is kept,
marked as needing a person, with the problems listed: it is never silently dropped or
silently accepted. Every call is written to the hash-chained trace log (S.1aip's), with
the model's digest and the prompt's hash.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field

from s1aip.models import Backend, ModelError
from s1aip.prompts import Prompt
from s1aip.trace import TraceLog, canonical

from .extract import _ID, Extraction, Requirement

METHODS = ("Test", "Analysis", "Inspection", "Demonstration")
OPTIONS = {"temperature": 0, "seed": 7}
ATTEMPTS = 2
_NUMBER = re.compile(r"(?<![\w.])\d+(?:\.\d+)?(?![\w])")
_SHALL = re.compile(r"\bshall\b", re.IGNORECASE)


@dataclass
class Statement:
    statement: str
    verification: str
    sources: list[str]


@dataclass
class Derived:
    parent: str
    allocated: bool
    reason: str
    statements: list[Statement] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)  # left after the last attempt: a person must look
    attempts: int = 0
    trace: list[str] = field(default_factory=list)  # trace ids, one per model call


def numbers(text: str) -> set[str]:
    """The numbers a text states (identifiers like SYS-TLM-001 are not numbers)."""
    return {n.rstrip("0").rstrip(".") if "." in n else n for n in _NUMBER.findall(_ID.sub(" ", text))}


def _json(text: str) -> dict:
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < start:
        raise ValueError("the answer holds no JSON object")
    return json.loads(text[start : end + 1])


def check(answer: dict, parent: Requirement, ex: Extraction) -> tuple[Derived, list[str]]:
    """The answer as a Derived, and what is wrong with it."""
    problems: list[str] = []
    allocated = answer.get("allocated_to_software")
    if not isinstance(allocated, bool):
        return Derived(parent.id, False, ""), ['"allocated_to_software" must be true or false']
    reason = answer.get("reason") if isinstance(answer.get("reason"), str) else ""
    out = Derived(parent.id, allocated, reason.strip())
    reqs = answer.get("requirements")
    if not isinstance(reqs, list):
        return out, ['"requirements" must be a list']
    if not allocated:
        if not out.reason:
            problems.append('not allocated to software, but "reason" does not say why')
        if reqs:
            problems.append("not allocated to software, yet it lists requirements")
        # A design decision on the requirement says how the design meets it. "Not software"
        # must then answer each one: either software carries it out, or the reason says why not.
        unanswered = [d for d in ex.decisions_on(parent.id) if d.id not in out.reason]
        if unanswered:
            problems.append(
                "not allocated to software, but decisions on it say how the design meets it: "
                + "; ".join(f"{d.id}: {d.text!r}" for d in unanswered)
                + ". If software carries out any of them, allocate it to software and cite the decision;"
                ' if not, name each decision in "reason" and say why none falls to software'
            )
        return out, problems
    if not reqs:
        return out, ["allocated to software, but it lists no requirements"]
    known = {r.id: r.text for r in ex.requirements.values()} | {d.id: d.text for d in ex.decisions}
    for i, r in enumerate(reqs, start=1):
        where = f"requirement {i}"
        if not isinstance(r, dict):
            problems.append(f"{where} is not an object")
            continue
        text = r.get("statement") if isinstance(r.get("statement"), str) else ""
        text = re.sub(r"\s+", " ", text).strip()
        method = r.get("verification")
        sources = [s for s in r.get("sources") or [] if isinstance(s, str)]
        if len(_SHALL.findall(text)) != 1:
            problems.append(f'{where} must have exactly one "shall": {text!r}')
        if method not in METHODS:
            problems.append(f"{where}: verification {method!r} is not one of {', '.join(METHODS)}")
        unknown = [s for s in sources if s not in known]
        if unknown:
            problems.append(f"{where} cites {', '.join(unknown)}, which no source defines")
        if parent.id not in sources:
            problems.append(f"{where} does not cite {parent.id}")
        cited = " ".join(known[s] for s in sources if s in known)
        invented = sorted(numbers(text) - numbers(cited))
        if invented:
            problems.append(f"{where} states {', '.join(invented)}, which no source it cites says: {text!r}")
        out.statements.append(
            Statement(text, method if method in METHODS else "", list(dict.fromkeys(sources)))
        )
    return out, problems


def ask(parent: Requirement, ex: Extraction) -> str:
    """What the model is shown for one system requirement."""
    return json.dumps(
        {
            "system_requirement": {"id": parent.id, "text": parent.text},
            "interface_requirements": [{"id": r.id, "text": r.text} for r in ex.of_kind("IRS")],
            "decisions": [{"id": d.id, "text": d.text} for d in ex.decisions_on(parent.id)],
        },
        indent=2,
    )


class Deriver:
    def __init__(self, backend: Backend, model: str, prompt: Prompt, log: TraceLog, project: str):
        self.backend = backend
        self.model = model
        self.info = backend.describe(model)
        self.prompt = prompt
        self.log = log
        self.project = project

    def derive(self, parent: Requirement, ex: Extraction) -> Derived:
        messages = [
            {"role": "system", "content": self.prompt.text},
            {"role": "user", "content": ask(parent, ex)},
        ]
        result = Derived(parent.id, False, "")
        trace: list[str] = []
        for attempt in range(1, ATTEMPTS + 1):
            try:
                completion = self.backend.chat(self.model, messages, dict(OPTIONS))
                text = completion.text
                try:
                    result, problems = check(_json(text), parent, ex)
                except ValueError as e:  # json.JSONDecodeError is a ValueError
                    result, problems = Derived(parent.id, False, ""), [f"the answer is not JSON: {e}"]
            except ModelError as e:
                text, problems = "", [f"the model failed: {e}"]
            trace.append(self._trace(parent, attempt, messages, text, problems))
            result.attempts, result.problems = attempt, problems
            if not problems or not text:
                break
            messages += [
                {"role": "assistant", "content": text},
                {
                    "role": "user",
                    "content": "Your answer has these problems:\n"
                    + "\n".join(f"- {p}" for p in problems)
                    + "\nAnswer again, with the corrected JSON only.",
                },
            ]
        result.trace = trace
        return result

    def _trace(
        self, parent: Requirement, attempt: int, messages: list[dict], text: str, problems: list[str]
    ) -> str:
        trace_id = hashlib.sha256(canonical([self.project, parent.id, attempt, messages, text])).hexdigest()[
            :16
        ]
        self.log.append(
            {
                "trace_id": trace_id,
                "kind": "srs-derive",
                "project": self.project,
                "parent": parent.id,
                "attempt": attempt,
                "model": {"backend": self.info.backend, "name": self.info.name, "digest": self.info.digest},
                "prompt": {"ref": self.prompt.ref, "sha256": self.prompt.sha256},
                "options": OPTIONS,
                "input_sha256": hashlib.sha256(canonical(messages)).hexdigest(),
                "output": text,
                "problems": problems,
            }
        )
        return trace_id
