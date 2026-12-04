"""File a versioned SRS, and the documents drawn from it, into S2 as drafts, and ask for baselines.

`file` runs as S.1asd's own service account (document-drafter), through the sdlc-drafts
pack's actions, and S2's policy (policies/s2/sdlc/drafts.rego) decides each one:

  1. the source documents (SYSRS, IRS, MOM), registered as a person's, at the
     revision of their SHA-256;
  2. their system and interface requirements, each specified in its document;
  3. the SRS, as the agent's, at the store's version (v3), naming its git tag and commit;
  4. its software requirements, specified in it and derived from the system and
     interface requirements they cite;
  5. software requirements an earlier version held and this one does not, superseded;
  6. the SDD, ICD, STP and STR, each based on the documents it was drawn from, unless
     S2 now holds a different revision of one of them (then a person draws it again);
  7. the STR's unit-test run, and the requirements it verified, only under a test plan
     a person has baselined.

Each record is created when S2 lacks it, revised when it differs, and left alone when
it matches, so filing twice changes nothing. An approved requirement is never changed:
if its source now says otherwise, `file` reports it for a person.

`baseline` runs as a person (their own token) and requests drone-engineering's
baselineDocument for the filed revision. S2 holds it for a second person's approval.
"""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import ontology as o

METHOD = {
    "Test": "TEST",
    "Analysis": "ANALYSIS",
    "Inspection": "INSPECTION",
    "Demonstration": "DEMONSTRATION",
}


class FileError(Exception):
    pass


@dataclass
class Filed:
    srs: dict
    tag: str
    commit: str
    document_id: str
    created: list[str] = field(default_factory=list)
    revised: list[str] = field(default_factory=list)
    linked: list[str] = field(default_factory=list)
    superseded: list[str] = field(default_factory=list)
    unchanged: int = 0
    for_a_person: list[str] = field(default_factory=list)


def doc_id(project: str, name: str) -> str:
    """DOC-TELEMETRY-GATEWAY-SRS, DOC-TELEMETRY-GATEWAY-MOM-2026-11-20."""
    return "DOC-" + re.sub(r"[^A-Z0-9]+", "-", f"{project}-{Path(name).stem}".upper()).strip("-")


def title(statement: str) -> str:
    return statement if len(statement) <= 120 else statement[:117].rstrip() + "..."


def key(action: str, params: dict) -> str:
    digest = hashlib.sha256(json.dumps(params, sort_keys=True).encode()).hexdigest()[:16]
    return f"s1asd:{action}:{digest}"


def latest(store: Path, project: str, kind: str = "SRS") -> tuple[dict, str, str]:
    """A document's record in the store, with the tag and commit of its latest version."""
    path = store / project / f"{kind}.json"
    if not path.is_file():
        raise FileError(f"no {kind} for {project} in {store}: run `s1asd {kind.lower()}` first")
    tags = subprocess.run(
        ["git", "-C", str(store), "tag", "--list", f"{kind}-{project}-v*", "--sort=-version:refname"],
        check=False,
        capture_output=True,
        text=True,
    ).stdout.split()
    if not tags:
        raise FileError(f"{store} holds no {kind}-{project}-v* tag")
    commit = subprocess.run(
        ["git", "-C", str(store), "rev-list", "-n", "1", tags[0]], check=True, capture_output=True, text=True
    ).stdout.strip()
    committed = subprocess.run(
        ["git", "-C", str(store), "show", f"{tags[0]}:{project}/{kind}.json"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    if committed != path.read_text(encoding="utf-8"):
        raise FileError(f"{path} differs from {tags[0]}: file only what is versioned")
    return json.loads(committed), tags[0], commit


def _get(read, key_: str) -> Any | None:
    try:
        return read(key_)
    except o.S2Error as e:
        if e.status == 404:
            return None
        raise


class Filer:
    def __init__(self, onto: o.Ontology):
        self.onto = onto
        self.a = onto.actions

    def document(
        self,
        f: Filed | Downstream,
        document_id: str,
        name: str,
        kind: str,
        author: str,
        revision: str,
        git_ref: str | None,
    ):
        have = _get(self.onto.engineering_document.get, document_id)
        if have is None:
            params = {
                "document_id": document_id,
                "title": name,
                "kind": kind,
                "author": author,
                "revision": revision,
                "git_ref": git_ref,
            }
            self.a.file_document_draft(**params, idempotency_key=key("fileDocumentDraft", params))
            f.created.append(document_id)
        elif have.revision != revision:
            params = {"document_id": document_id, "title": name, "revision": revision, "git_ref": git_ref}
            self.a.revise_document_draft(**params, idempotency_key=key("reviseDocumentDraft", params))
            f.revised.append(document_id)
        else:
            f.unchanged += 1

    def requirement(
        self, f: Filed, rid: str, level: str, statement: str, method: str | None, document_id: str
    ) -> bool:
        """Create or revise it; False when it is approved and its source now differs."""
        have = _get(self.onto.requirement.get, rid)
        if have is None:
            params = {
                "requirement_id": rid,
                "title": title(statement),
                "level": level,
                "statement": statement,
                "verification_method": method,
                "document_id": document_id,
            }
            self.a.file_requirement_draft(**params, idempotency_key=key("fileRequirementDraft", params))
            f.created.append(rid)
        elif (
            have.statement == statement and have.verification_method == method and have.status != "SUPERSEDED"
        ):
            f.unchanged += 1
        elif have.status != "DRAFT":
            f.for_a_person.append(
                f"{rid} is {have.status} in S2, and the sources now say otherwise: a person must revise it"
            )
            return False
        else:
            params = {
                "requirement_id": rid,
                "title": title(statement),
                "statement": statement,
                "verification_method": method,
            }
            self.a.revise_requirement_draft(**params, idempotency_key=key("reviseRequirementDraft", params))
            f.revised.append(rid)
        return True

    def file(self, srs: dict, tag: str, commit: str) -> Filed:
        project = srs["project"]["id"]
        name = srs["project"]["name"]
        srs_id = doc_id(project, "SRS")
        f = Filed(srs, tag, commit, srs_id)

        # 1-2: the sources, a person's, and their requirements.
        source_doc = {}
        for i in srs["inputs"]:
            did = doc_id(project, i["name"])
            source_doc[i["name"]] = did
            self.document(
                f, did, f"{i['kind']}: {name} ({i['name']})", i["kind"], "HUMAN", i["sha256"][:12], None
            )
        for r in srs["system_requirements"]:
            level = "SYSTEM" if r["kind"] == "SYSRS" else "INTERFACE"
            self.requirement(f, r["id"], level, r["text"], None, source_doc[r["source"].rsplit(":", 1)[0]])

        # 3-4: the SRS, the agent's, and its requirements.
        version = tag.rsplit("-", 1)[1]
        self.document(f, srs_id, f"SRS: {name}", "SRS", "AGENT", version, f"{tag}@{commit}")
        requirement_ids = {r["id"] for r in srs["system_requirements"]}
        for r in srs["software_requirements"]:
            if not self.requirement(
                f, r["id"], "SOFTWARE", r["statement"], METHOD.get(r["verification"]), srs_id
            ):
                continue
            linked = {p.requirement_id for p in self.onto.requirement.derived_from(r["id"])}
            for parent in r["sources"]:
                if parent in requirement_ids and parent not in linked:
                    params = {"requirement_id": r["id"], "parent_id": parent}
                    self.a.link_derived_requirement(
                        **params, idempotency_key=key("linkDerivedRequirement", params)
                    )
                    f.linked.append(f"{r['id']} -> {parent}")

        # 5: what this version no longer holds.
        now = {r["id"] for r in srs["software_requirements"]}
        for old in self.onto.engineering_document.requirements(srs_id):
            if old.requirement_id not in now and old.status == "DRAFT" and old.level == "SOFTWARE":
                params = {"requirement_id": old.requirement_id, "reason": f"{tag} no longer holds it"}
                self.a.supersede_requirement_draft(
                    **params, idempotency_key=key("supersedeRequirementDraft", params)
                )
                f.superseded.append(old.requirement_id)
        return f


def version_of(tag: str) -> str:
    """SRS-telemetry-gateway-v2 -> v2."""
    return tag.rsplit("-", 1)[1]


def _summary(kind: str, record: dict) -> str:
    """What the approver is told a document holds."""
    c = record["checks"]
    if kind == "SRS":
        return f"{c['software_requirements']} software requirements from {c['system_requirements']} system requirements"
    if kind == "STR":
        return ", ".join(f"{k} {n}" for k, n in c["verdicts"].items() if n)
    if kind == "STP":
        return f"a plan for {len(record['plan'])} software requirements"
    return f"drawn from {', '.join(i['tag'] for i in _bases(record))}"


def request_baseline(
    onto: o.Ontology, record: dict, tag: str, commit: str, kind: str = "SRS"
) -> o.ActionExecution:
    """A person asks for the filed revision to become the baseline; a second person decides."""
    checks = record["checks"]
    if not checks["passed"]:
        raise FileError(
            f"{tag} has {len(checks['errors'])} errors in its checks: resolve them before a baseline"
        )
    document_id = doc_id(record["project"]["id"], kind)
    version = version_of(tag)
    have = _get(onto.engineering_document.get, document_id)
    if have is None or have.revision != version:
        raise FileError(
            f"S2 holds {document_id} at {have.revision if have else 'no revision'}, not {version}: run `s1asd file` first"
        )
    note = (
        f"{tag} ({commit[:12]}): {_summary(kind, record)}; "
        f"{len(checks['warnings'])} warnings for the approver to read."
    )
    return onto.actions.baseline_document(
        document_id=document_id,
        revision=version,
        note=note,
        idempotency_key=f"s1asd:baseline:{document_id}:{version}",
    )


# --- the documents drawn from the SRS ----------------------------------------------------

DOWNSTREAM = ("SDD", "ICD", "STP", "STR")


def _bases(record: dict) -> list[dict]:
    """The documents a record was drawn from, as its inputs name them: [{"kind", "tag"}]."""
    inputs = record.get("inputs") or {}
    return [
        {"kind": k.upper(), "tag": inputs[k]["tag"]}
        for k in ("srs", "sdd", "stp")
        if isinstance(inputs.get(k), dict) and "tag" in inputs[k]
    ]


def versioned(store: Path, project: str) -> list[tuple[str, dict, str, str]]:
    """Each downstream document the store holds a version of: (kind, record, tag, commit)."""
    out = []
    for kind in DOWNSTREAM:
        if (store / project / f"{kind}.json").is_file():
            out.append((kind, *latest(store, project, kind)))
    return out


def unit_run_id(project: str, record: dict) -> str:
    """A test report's run, named by its results: the same run is the same record."""
    return f"TR-{project.upper()}-UNIT-{record['inputs']['run']['results_sha256'][:12]}"


@dataclass
class Downstream:
    filed: list[str] = field(default_factory=list)  # tags filed now or found already filed
    created: list[str] = field(default_factory=list)
    revised: list[str] = field(default_factory=list)
    linked: list[str] = field(default_factory=list)
    unchanged: int = 0
    verified: list[str] = field(default_factory=list)
    for_a_person: list[str] = field(default_factory=list)


class DownstreamFiler(Filer):
    def file_all(self, project: str, name: str, docs: list[tuple[str, dict, str, str]]) -> Downstream:
        """File each document after its bases; a document drawn from a revision S2 no longer
        holds is not filed, and a person is told to draw it again."""
        out = Downstream()
        for kind, record, tag, commit in docs:
            document_id = doc_id(project, kind)
            stale = []
            for b in _bases(record):
                basis = _get(self.onto.engineering_document.get, doc_id(project, b["kind"]))
                if basis is None or basis.revision != version_of(b["tag"]):
                    held = basis.revision if basis else "nothing"
                    stale.append(f"{b['tag']}, but S2 holds {b['kind']} at {held}")
            if stale:
                out.for_a_person.append(
                    f"{tag} not filed: it is drawn from {'; '.join(stale)}. Draw it again (s1asd {kind.lower()})"
                )
                continue
            self.document(
                out, document_id, f"{kind}: {name}", kind, "AGENT", version_of(tag), f"{tag}@{commit}"
            )
            linked = {d.document_id for d in self.onto.engineering_document.based_on(document_id)}
            for b in _bases(record):
                basis_id = doc_id(project, b["kind"])
                if basis_id not in linked:
                    params = {"document_id": document_id, "basis_id": basis_id}
                    self.a.link_document_basis(**params, idempotency_key=key("linkDocumentBasis", params))
                    out.linked.append(f"{document_id} -> {basis_id}")
            out.filed.append(tag)
            if kind == "STR":
                self._run(out, project, name, record, tag, commit)
        return out

    def _run(self, out: Downstream, project: str, name: str, record: dict, tag: str, commit: str) -> None:
        """The report's test run, and the requirements it verified under a baselined plan."""
        run = record["inputs"]["run"]
        if not (run.get("started") and run.get("finished")):
            out.for_a_person.append(
                f"{tag} read its results from a file, with no run times: its run is not filed"
            )
            return
        run_id = unit_run_id(project, record)
        c = record["checks"]
        if _get(self.onto.test_run.get, run_id) is None:
            failed = c["failed_tests"] or not c["passed"]
            params = {
                "test_run_id": run_id,
                "name": f"Unit tests: {name} ({record['inputs']['code']['commit'][:12]})",
                "verdict": "FAIL" if failed else "PASS",
                "started_at": run["started"],
                "ended_at": run["finished"],
                "log_uri": f"{tag}@{commit}",
                "note": f"{c['tests_run']} tests: {c['passed_tests']} passed, {c['failed_tests']} failed, "
                f"{c['skipped_tests']} skipped. {run.get('command', '')}".strip(),
            }
            self.a.file_unit_test_run(**params, idempotency_key=key("fileUnitTestRun", params))
            out.created.append(run_id)
        verified = [v["requirement"] for v in record["verdicts"] if v["verdict"] == "VERIFIED"]
        if not verified:
            return
        plan_tag = record["inputs"]["stp"]["tag"]
        plan_id = doc_id(project, "STP")
        plan = _get(self.onto.engineering_document.get, plan_id)
        if plan is None or plan.status != "BASELINED" or plan.revision != version_of(plan_tag):
            out.for_a_person.append(
                f"{tag} reports {len(verified)} requirements VERIFIED, but S2 holds the plan {plan_id} "
                f"{'not at all' if plan is None else f'{plan.status} at {plan.revision}'}, not baselined at "
                f"{version_of(plan_tag)}: they are not recorded as verified until a person baselines the plan"
            )
            return
        have = {r.requirement_id for r in self.onto.test_run.verifies(run_id)}
        for rid in verified:
            if rid in have:
                continue
            params = {
                "test_run_id": run_id,
                "requirement_id": rid,
                "plan_id": plan_id,
                "plan_revision": plan.revision,
            }
            self.a.link_verified_requirement(**params, idempotency_key=key("linkVerifiedRequirement", params))
            out.verified.append(rid)
