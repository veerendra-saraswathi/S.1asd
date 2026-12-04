"""Filing an SRS into S2: created once, revised on change, never twice, approved left alone."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from s1asd import ontology as o
from s1asd.cli import ROOT, main
from s1asd.file import DownstreamFiler, FileError, Filer, doc_id, latest, request_baseline, versioned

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
        pk = {"Requirement": "requirementId", "TestRun": "testRunId"}.get(object_type, "documentId")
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
            if link == "basedOn":
                return [
                    self._obj("EngineeringDocument", t) for (l, s, t) in self.links if l == link and s == key
                ]
            if link == "verifies":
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
        elif name == "linkDocumentBasis":
            self.links.add(("basedOn", p["documentId"], p["basisId"]))
        elif name == "fileUnitTestRun":
            self.put(
                "TestRun",
                p["testRunId"],
                name=p["name"],
                kind="UNIT",
                status="COMPLETED",
                verdict=p["verdict"],
                startedAt=p["startedAt"],
                endedAt=p["endedAt"],
                logUri=p["logUri"],
                verdictNote=p.get("note"),
            )
        elif name == "linkVerifiedRequirement":
            plan = self.objects[("EngineeringDocument", p["planId"])]
            assert (plan["status"], plan["revision"]) == ("BASELINED", p["planRevision"]), (
                "the policy refuses it"
            )
            self.links.add(("verifies", p["testRunId"], p["requirementId"]))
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


# --- the documents drawn from the SRS ----------------------------------------------------

FIX = Path(__file__).parent / "fixtures"


@pytest.fixture
def reader(tmp_path: Path) -> Path:
    """The fixture project's SRS, SDD, ICD, STP and STR, with a stand-in model and recorded results."""
    import shutil

    project = tmp_path / "fixtures"
    shutil.copytree(FIX, project)
    store, trace = tmp_path / "rdocs", ["--trace", str(tmp_path / "t.jsonl")]
    args = [str(project / "project"), "--store", str(store)]
    for command in ("srs", "sdd", "icd", "stp"):
        assert main([*trace, command, *args, "--fake"]) == 0
    main([*trace, "str", *args, "--results", str(project / "go-test.json")])
    return store


def file_all(s2: FakeS2, store: Path, docs=None):
    onto = o.Ontology(s2)
    DownstreamFiler(onto).file(*latest(store, "reader"))
    return DownstreamFiler(onto).file_all("reader", "Reader", docs or versioned(store, "reader"))


def test_each_document_is_filed_with_what_it_was_drawn_from(reader: Path) -> None:
    s2 = FakeS2()
    d = file_all(s2, reader)
    assert [t.rsplit("-", 1)[0] for t in d.filed] == ["SDD-reader", "ICD-reader", "STP-reader", "STR-reader"]
    for kind in ("SDD", "ICD", "STP", "STR"):
        doc = s2.objects[("EngineeringDocument", f"DOC-READER-{kind}")]
        assert (doc["author"], doc["status"], doc["revision"]) == ("AGENT", "DRAFT", "v1")
    assert {(s, t) for (l, s, t) in s2.links if l == "basedOn"} == {
        ("DOC-READER-SDD", "DOC-READER-SRS"),
        ("DOC-READER-ICD", "DOC-READER-SDD"),
        ("DOC-READER-ICD", "DOC-READER-SRS"),
        ("DOC-READER-STP", "DOC-READER-SRS"),
        ("DOC-READER-STP", "DOC-READER-SDD"),
        ("DOC-READER-STR", "DOC-READER-STP"),
    }
    # Results read from a file carry no run times: the report is filed, its run is not.
    assert d.for_a_person == [
        "STR-reader-v1 read its results from a file, with no run times: its run is not filed"
    ]
    count = len(s2.actions)
    again = file_all(s2, reader)
    assert len(s2.actions) == count and again.unchanged == 4


def test_a_document_drawn_from_an_older_revision_is_not_filed(reader: Path) -> None:
    s2 = FakeS2()
    DownstreamFiler(o.Ontology(s2)).file(*latest(reader, "reader"))
    s2.objects[("EngineeringDocument", "DOC-READER-SRS")]["revision"] = "v2"
    d = DownstreamFiler(o.Ontology(s2)).file_all("reader", "Reader", versioned(reader, "reader"))
    assert d.filed == []
    assert d.for_a_person[0] == (
        "SDD-reader-v1 not filed: it is drawn from SRS-reader-v1, but S2 holds SRS at v2. Draw it again (s1asd sdd)"
    )
    # The STR is drawn from the STP, which was not filed either.
    assert "STP-reader-v1, but S2 holds STP at nothing" in d.for_a_person[-1]


def _run(docs, verdict: str = "VERIFIED"):
    """The fixture's STR as if its tests had run here, with its first planned requirement verified."""
    kind, record, tag, commit = docs[-1]
    record = json.loads(json.dumps(record))
    record["inputs"]["run"].update(
        source="run", started="2026-12-04T10:00:00+00:00", finished="2026-12-04T10:00:08+00:00"
    )
    record["verdicts"][0]["verdict"] = verdict
    return [*docs[:-1], (kind, record, tag, commit)], record["verdicts"][0]["requirement"]


def test_a_run_is_filed_and_verifies_only_under_a_baselined_plan(reader: Path) -> None:
    s2 = FakeS2()
    docs, rid = _run(versioned(reader, "reader"))
    d = file_all(s2, reader, docs)
    runs = [k for (t, k) in s2.objects if t == "TestRun"]
    assert len(runs) == 1 and runs[0].startswith("TR-READER-UNIT-")
    run = s2.objects[("TestRun", runs[0])]
    assert (run["kind"], run["verdict"]) == ("UNIT", "FAIL")  # a package of the fixture fails to build
    assert run["logUri"].startswith("STR-reader-v1@")
    # The plan is a draft: nothing is recorded as verified, and a person is told why.
    assert d.verified == [] and "until a person baselines the plan" in d.for_a_person[-1]
    # A person baselines the plan: the next filing records the verification, once.
    s2.objects[("EngineeringDocument", "DOC-READER-STP")]["status"] = "BASELINED"
    d = file_all(s2, reader, docs)
    assert d.verified == [rid] and ("verifies", runs[0], rid) in s2.links
    assert file_all(s2, reader, docs).verified == []


def test_a_plan_is_baselined_like_the_srs(reader: Path) -> None:
    s2 = FakeS2()
    file_all(s2, reader)
    record, tag, commit = latest(reader, "reader", "STP")
    ex = request_baseline(o.Ontology(s2), record, tag, commit, "STP")
    _, params, key = s2.actions[-1]
    assert ex.status == "pending_approval" and params["documentId"] == "DOC-READER-STP"
    assert params["note"].startswith(f"{tag} ({commit[:12]}): a plan for ")
    assert key == "s1asd:baseline:DOC-READER-STP:v1"
