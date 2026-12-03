"""Filing an SRS into S2: created once, revised on change, never twice, approved left alone."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from s1asd import ontology as o
from s1asd.cli import ROOT, main
from s1asd.file import FileError, Filer, doc_id, latest, request_baseline

EXAMPLE = ROOT / "examples" / "telemetry-gateway"
T = "2026-12-03T10:00:00Z"


class FakeS2:
    """Objects, links and the sdlc-drafts actions, applied as S2 would (without its policy)."""

    def __init__(self) -> None:
        self.objects: dict[tuple[str, str], dict[str, Any]] = {}
        self.links: set[tuple[str, str, str]] = set()  # (link, source, target)
        self.actions: list[tuple[str, dict, str | None]] = []

    def _obj(self, kind: str, key: str) -> dict:
        return {
            "object_type": kind,
            "primary_key": key,
            "properties": {**self.objects[(kind, key)]},
            "version": 1,
            "created_at": T,
            "updated_at": T,
        }

    def put(self, object_type: str, primary_key: str, /, **props: Any) -> None:
        pk = "requirementId" if object_type == "Requirement" else "documentId"
        self.objects[(object_type, primary_key)] = {
            pk: primary_key,
            **{k: v for k, v in props.items() if v is not None},
        }

    def request(self, method: str, path: str, *, query=None, body=None, headers=None) -> Any:
        parts = path.strip("/").split("/")
        if method == "GET" and parts[1] == "objects":
            kind, key = parts[2], parts[3]
            if (kind, key) not in self.objects:
                raise o.S2Error(404, f"no {kind} {key}")
            if len(parts) == 4:
                return self._obj(kind, key)
            link = parts[5]
            if link == "derivedFrom":
                return [self._obj("Requirement", t) for (l, s, t) in self.links if l == link and s == key]
            if link == "requirements":
                return [
                    self._obj("Requirement", s) for (l, s, t) in self.links if l == "specifiedIn" and t == key
                ]
        if method == "POST" and parts[1] == "actions":
            name, params = parts[2], body["parameters"]
            self.actions.append((name, params, (headers or {}).get("Idempotency-Key")))
            status = self.apply(name, params)
            return {
                "id": f"ex-{len(self.actions)}",
                "action": name,
                "status": status,
                "parameters": params,
                "actor_type": "service",
                "actor_id": "svc",
                "created_at": T,
                "writebacks": [],
            }
        raise AssertionError(f"unexpected {method} {path}")

    def apply(self, name: str, p: dict) -> str:
        if name == "fileDocumentDraft":
            self.put(
                "EngineeringDocument",
                p["documentId"],
                title=p["title"],
                kind=p["kind"],
                author=p["author"],
                revision=p["revision"],
                gitRef=p.get("gitRef"),
                status="DRAFT",
            )
        elif name == "reviseDocumentDraft":
            d = self.objects[("EngineeringDocument", p["documentId"])]
            d.update(title=p["title"], revision=p["revision"], status="DRAFT")
        elif name == "fileRequirementDraft":
            self.put(
                "Requirement",
                p["requirementId"],
                title=p["title"],
                level=p["level"],
                statement=p["statement"],
                verificationMethod=p.get("verificationMethod"),
                status="DRAFT",
            )
            self.links.add(("specifiedIn", p["requirementId"], p["documentId"]))
        elif name == "reviseRequirementDraft":
            r = self.objects[("Requirement", p["requirementId"])]
            r.update(title=p["title"], statement=p["statement"])
            r.pop("verificationMethod", None)
            if p.get("verificationMethod"):
                r["verificationMethod"] = p["verificationMethod"]
        elif name == "supersedeRequirementDraft":
            self.objects[("Requirement", p["requirementId"])]["status"] = "SUPERSEDED"
        elif name == "linkDerivedRequirement":
            self.links.add(("derivedFrom", p["requirementId"], p["parentId"]))
        elif name == "baselineDocument":
            return "pending_approval"
        else:
            raise AssertionError(name)
        return "succeeded"


@pytest.fixture(autouse=True)
def git_identity(monkeypatch: pytest.MonkeyPatch) -> None:
    for who in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{who}_NAME", "Test")
        monkeypatch.setenv(f"GIT_{who}_EMAIL", "test@example.invalid")


@pytest.fixture
def store(tmp_path: Path) -> Path:
    s = tmp_path / "docs"
    assert main(["--trace", str(tmp_path / "t.jsonl"), "srs", str(EXAMPLE), "--fake", "--store", str(s)]) == 0
    return s


def filed(s2: FakeS2, store: Path):
    return Filer(o.Ontology(s2)).file(*latest(store, "telemetry-gateway"))


def test_doc_ids() -> None:
    assert doc_id("telemetry-gateway", "SRS") == "DOC-TELEMETRY-GATEWAY-SRS"
    assert doc_id("telemetry-gateway", "mom-2026-11-20.md") == "DOC-TELEMETRY-GATEWAY-MOM-2026-11-20"


def test_an_srs_is_filed_with_its_sources_and_derivations(store: Path) -> None:
    s2 = FakeS2()
    f = filed(s2, store)
    # 3 source documents, 15 system and interface requirements, the SRS, 10 software requirements
    assert len(f.created) == 29 and f.revised == [] and f.for_a_person == []
    srs = s2.objects[("EngineeringDocument", "DOC-TELEMETRY-GATEWAY-SRS")]
    assert (srs["author"], srs["revision"], srs["status"]) == ("AGENT", "v1", "DRAFT")
    assert srs["gitRef"].startswith("SRS-telemetry-gateway-v1@")
    sysrs = s2.objects[("EngineeringDocument", "DOC-TELEMETRY-GATEWAY-SYSRS")]
    assert sysrs["author"] == "HUMAN" and sysrs["kind"] == "SYSRS"
    assert s2.objects[("Requirement", "IRS-MAV-001")]["level"] == "INTERFACE"
    sw = s2.objects[("Requirement", "SW-TLM-004.1")]
    assert (sw["level"], sw["verificationMethod"]) == ("SOFTWARE", "TEST")
    assert ("derivedFrom", "SW-TLM-004.1", "SYS-TLM-004") in s2.links
    assert ("specifiedIn", "SW-TLM-004.1", "DOC-TELEMETRY-GATEWAY-SRS") in s2.links
    assert ("specifiedIn", "SYS-TLM-004", "DOC-TELEMETRY-GATEWAY-SYSRS") in s2.links
    # Every action carries an idempotency key of its own.
    keys = [k for _, _, k in s2.actions]
    assert all(keys) and len(set(keys)) == len(keys)


def test_filing_twice_changes_nothing(store: Path) -> None:
    s2 = FakeS2()
    filed(s2, store)
    count = len(s2.actions)
    f = filed(s2, store)
    assert len(s2.actions) == count and f.unchanged == 29


def test_a_new_version_revises_and_supersedes(store: Path, tmp_path: Path) -> None:
    s2 = FakeS2()
    filed(s2, store)
    record = json.loads((store / "telemetry-gateway" / "SRS.json").read_text())
    record["software_requirements"][0]["statement"] = "The software shall carry telemetry at 10 Hz or faster."
    gone = record["software_requirements"].pop()
    (store / "telemetry-gateway" / "SRS.json").write_text(
        json.dumps(record, indent=2, ensure_ascii=False) + "\n"
    )
    from s1asd.store import publish

    publish(
        store,
        "telemetry-gateway",
        "SRS",
        {"SRS.json": (store / "telemetry-gateway" / "SRS.json").read_text()},
        "v2",
    )
    f = filed(s2, store)
    assert f.revised == ["DOC-TELEMETRY-GATEWAY-SRS", "SW-TLM-001.1"]
    assert f.superseded == [gone["id"]]
    assert s2.objects[("EngineeringDocument", "DOC-TELEMETRY-GATEWAY-SRS")]["revision"] == "v2"


def test_an_approved_requirement_is_left_for_a_person(store: Path) -> None:
    s2 = FakeS2()
    filed(s2, store)
    s2.objects[("Requirement", "SYS-TLM-001")].update(
        status="APPROVED", statement="The system shall do less."
    )
    count = len(s2.actions)
    f = filed(s2, store)
    assert f.for_a_person == [
        "SYS-TLM-001 is APPROVED in S2, and the sources now say otherwise: a person must revise it"
    ]
    assert len(s2.actions) == count


def test_only_a_versioned_srs_is_filed(store: Path) -> None:
    path = store / "telemetry-gateway" / "SRS.json"
    path.write_text(path.read_text() + " ")
    with pytest.raises(FileError, match="differs from SRS-telemetry-gateway-v1"):
        latest(store, "telemetry-gateway")


def test_the_baseline_is_asked_for_the_filed_revision(store: Path) -> None:
    s2 = FakeS2()
    srs, tag, commit = latest(store, "telemetry-gateway")
    with pytest.raises(FileError, match="run `s1asd file` first"):
        request_baseline(o.Ontology(s2), srs, tag, commit)
    filed(s2, store)
    ex = request_baseline(o.Ontology(s2), srs, tag, commit)
    assert ex.status == "pending_approval"
    name, params, key = s2.actions[-1]
    assert (
        name == "baselineDocument"
        and params["revision"] == "v1"
        and key == "s1asd:baseline:DOC-TELEMETRY-GATEWAY-SRS:v1"
    )
    srs["checks"]["passed"] = False
    srs["checks"]["errors"] = ["x"]
    with pytest.raises(FileError, match="1 errors"):
        request_baseline(o.Ontology(s2), srs, tag, commit)
