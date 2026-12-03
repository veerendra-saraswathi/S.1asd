"""File a versioned SRS into S2 as drafts, and ask for its baseline.

`file` runs as S.1asd's own service account (document-drafter), through the sdlc-drafts
pack's actions, and S2's policy (policies/s2/sdlc/drafts.rego) decides each one:

  1. the source documents (SYSRS, IRS, MOM), registered as a person's, at the
     revision of their SHA-256;
  2. their system and interface requirements, each specified in its document;
  3. the SRS, as the agent's, at the store's version (v3), naming its git tag and commit;
  4. its software requirements, specified in it and derived from the system and
     interface requirements they cite;
  5. software requirements an earlier version held and this one does not, superseded.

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
        f: Filed,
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


def request_baseline(onto: o.Ontology, srs: dict, tag: str, commit: str) -> o.ActionExecution:
    """A person asks for the filed revision to become the baseline; a second person decides."""
    checks = srs["checks"]
    if not checks["passed"]:
        raise FileError(
            f"{tag} has {len(checks['errors'])} errors in its checks: resolve them before a baseline"
        )
    srs_id = doc_id(srs["project"]["id"], "SRS")
    version = tag.rsplit("-", 1)[1]
    have = _get(onto.engineering_document.get, srs_id)
    if have is None or have.revision != version:
        raise FileError(
            f"S2 holds {srs_id} at {have.revision if have else 'no revision'}, not {version}: run `s1asd file` first"
        )
    note = (
        f"{tag} ({commit[:12]}): {checks['software_requirements']} software requirements from "
        f"{checks['system_requirements']} system requirements; {len(checks['warnings'])} warnings for the approver to read."
    )
    return onto.actions.baseline_document(
        document_id=srs_id, revision=version, note=note, idempotency_key=f"s1asd:baseline:{srs_id}:{version}"
    )
