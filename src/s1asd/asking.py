"""One question to the model, checked, retried once, and traced.

The SDD and ICD ask the model narrow questions (which components implement this
requirement; what does this contract contradict). Each answer goes through the same
loop as the SRS's: parse it, check it, send it back once with its problems, and keep
what is left with its problems listed for a person. Every call goes to the trace log.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from s1aip.models import Backend, ModelError
from s1aip.prompts import Prompt
from s1aip.trace import TraceLog, canonical

from .derive import ATTEMPTS, OPTIONS, _json

# The design questions show the model every component's documentation, or a contract:
# more than a small model's default context holds, which Ollama would cut silently.
DESIGN_OPTIONS = OPTIONS | {"num_ctx": 8192}


@dataclass
class Answer:
    value: Any
    problems: list[str] = field(default_factory=list)
    attempts: int = 0
    trace: list[str] = field(default_factory=list)


class Asker:
    def __init__(self, backend: Backend, model: str, prompt: Prompt, log: TraceLog, project: str):
        self.backend = backend
        self.model = model
        self.info = backend.describe(model)
        self.prompt = prompt
        self.log = log
        self.project = project

    def ask(
        self, subject: str, question: dict, check: Callable[[dict], tuple[Any, list[str]]], empty: Any
    ) -> Answer:
        """check(parsed JSON) returns (value, problems); `empty` stands in for no usable answer."""
        messages = [
            {"role": "system", "content": self.prompt.text},
            {"role": "user", "content": json.dumps(question, indent=2, ensure_ascii=False)},
        ]
        out = Answer(empty)
        for attempt in range(1, ATTEMPTS + 1):
            try:
                text = self.backend.chat(self.model, messages, dict(DESIGN_OPTIONS)).text
                try:
                    value, problems = check(_json(text))
                except (ValueError, TypeError, AttributeError) as e:
                    value, problems = empty, [f"the answer is not the JSON asked for: {e}"]
            except ModelError as e:
                text, value, problems = "", empty, [f"the model failed: {e}"]
            out.trace.append(self._trace(subject, attempt, messages, text, problems))
            out.value, out.problems, out.attempts = value, problems, attempt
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
        return out

    def _trace(self, subject: str, attempt: int, messages: list[dict], text: str, problems: list[str]) -> str:
        trace_id = hashlib.sha256(canonical([self.project, subject, attempt, messages, text])).hexdigest()[
            :16
        ]
        self.log.append(
            {
                "trace_id": trace_id,
                "kind": self.prompt.id,
                "project": self.project,
                "subject": subject,
                "attempt": attempt,
                "model": {"backend": self.info.backend, "name": self.info.name, "digest": self.info.digest},
                "prompt": {"ref": self.prompt.ref, "sha256": self.prompt.sha256},
                "options": DESIGN_OPTIONS,
                "input_sha256": hashlib.sha256(canonical(messages)).hexdigest(),
                "output": text,
                "problems": problems,
            }
        )
        return trace_id
