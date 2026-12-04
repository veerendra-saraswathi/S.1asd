# Run with:  make test-policy
package s2.sdlc.drafts_test

import rego.v1

import data.s2.sdlc.drafts

drafter := {"id": "svc-s1asd", "type": "service", "roles": ["viewer", "marking:internal", "document-drafter"], "tenant_id": "t1"}

operator := {"id": "u-operator", "type": "user", "roles": ["operator", "viewer"], "tenant_id": "t1"}

request(action, params, target, context) := {
	"stage": "request",
	"actor": drafter,
	"requested_by": drafter.id,
	"requested_on_behalf_of": null,
	"action": {"api_name": action, "version": 1, "requires_approval": false, "agent_access": "none"},
	"parameters": params,
	"target": target,
	"context": context,
}

refused(i) := {r | some r in drafts.deny with input as i}

srs_doc := {"object_type": "EngineeringDocument", "primary_key": "DOC-SRS-TG", "properties": {"kind": "SRS", "author": "AGENT", "status": "DRAFT", "revision": "v1"}}

sysrs_doc := {"object_type": "EngineeringDocument", "primary_key": "DOC-SYSRS-TG", "properties": {"kind": "SYSRS", "author": "HUMAN", "status": "DRAFT", "revision": "abc"}}

req(level, status) := {"object_type": "Requirement", "primary_key": "R-1", "properties": {"level": level, "status": status}}

file_doc(kind, author) := request("fileDocumentDraft", {"documentId": "D", "title": "Doc", "kind": kind, "author": author, "revision": "v1"}, null, {})

file_req(level, doc) := request("fileRequirementDraft", {"requirementId": "R-1", "title": "R", "level": level, "statement": "The software shall go.", "documentId": "D"}, null, {"document": doc})

# --- documents ---------------------------------------------------------------------

test_a_generated_document_is_the_agents if {
	drafts.allow with input as file_doc("SRS", "AGENT")
	"a SRS is written by AGENT, not HUMAN" in refused(file_doc("SRS", "HUMAN"))
}

test_a_source_document_is_a_persons if {
	drafts.allow with input as file_doc("SYSRS", "HUMAN")
	"a SYSRS is written by HUMAN, not AGENT" in refused(file_doc("SYSRS", "AGENT"))
}

test_a_new_revision_must_be_new if {
	drafts.allow with input as request("reviseDocumentDraft", {"documentId": "DOC-SRS-TG", "title": "SRS", "revision": "v2"}, srs_doc, {})
	"DOC-SRS-TG already has revision v1" in refused(request("reviseDocumentDraft", {"documentId": "DOC-SRS-TG", "title": "SRS", "revision": "v1"}, srs_doc, {}))
	"DOC-X is not on record: file it first" in refused(request("reviseDocumentDraft", {"documentId": "DOC-X", "title": "SRS", "revision": "v2"}, null, {}))
}

# --- requirements --------------------------------------------------------------------

test_a_requirement_goes_in_a_document_of_its_level if {
	drafts.allow with input as file_req("SOFTWARE", srs_doc)
	drafts.allow with input as file_req("SYSTEM", sysrs_doc)
	"a SOFTWARE requirement is specified in a SRS, not in D (a SYSRS)" in refused(file_req("SOFTWARE", sysrs_doc))
	"a SYSTEM requirement is specified in a SYSRS, not in D (a SRS)" in refused(file_req("SYSTEM", srs_doc))
	"D is not on record: file it first" in refused(file_req("SOFTWARE", null))
}

test_only_a_draft_is_changed if {
	revise := {"requirementId": "R-1", "title": "R", "statement": "The software shall go."}
	drafts.allow with input as request("reviseRequirementDraft", revise, req("SOFTWARE", "DRAFT"), {})
	"R-1 is APPROVED: only a draft is changed by the drafter" in refused(request("reviseRequirementDraft", revise, req("SOFTWARE", "APPROVED"), {}))
	"R-1 is APPROVED: only a draft is changed by the drafter" in refused(request("supersedeRequirementDraft", {"requirementId": "R-1", "reason": "gone"}, req("SOFTWARE", "APPROVED"), {}))
	"R-1 is not on record" in refused(request("reviseRequirementDraft", revise, null, {}))
}

test_only_a_software_requirement_is_superseded if {
	"only a software requirement is superseded or linked by the drafter" in refused(request("supersedeRequirementDraft", {"requirementId": "R-1", "reason": "gone"}, req("SYSTEM", "DRAFT"), {}))
}

link(parent) := request("linkDerivedRequirement", {"requirementId": "R-1", "parentId": "P-1"}, req("SOFTWARE", "DRAFT"), {"parent": parent})

test_software_derives_from_system_or_interface if {
	drafts.allow with input as link({"properties": {"level": "SYSTEM"}})
	drafts.allow with input as link({"properties": {"level": "INTERFACE"}})
	"a software requirement derives from a system or interface requirement, not a SOFTWARE one" in refused(link({"properties": {"level": "SOFTWARE"}}))
	"P-1 is not on record" in refused(link(null))
}

# --- who files ------------------------------------------------------------------------

test_a_person_may_not_file_drafts if {
	i := object.union(file_doc("SRS", "AGENT"), {"actor": operator, "requested_by": operator.id})
	not drafts.allow with input as i
	"only S.1asd's service account may run fileDocumentDraft: drafts are filed by the drafter, not by hand" in refused(i)
}

test_an_agent_holding_the_role_still_only_proposes if {
	agent := {"id": "svc-agent", "type": "agent", "roles": ["document-drafter"], "tenant_id": "t1"}
	i := object.union(file_doc("SRS", "AGENT"), {"actor": agent, "requested_by": agent.id})
	not drafts.allow with input as i
}

# --- basis -----------------------------------------------------------------------------

doc(kind, status, revision) := {"object_type": "EngineeringDocument", "primary_key": "DOC-X", "properties": {"kind": kind, "status": status, "revision": revision}}

basis_of(target, basis) := request("linkDocumentBasis", {"documentId": "DOC-SDD-TG", "basisId": "DOC-SRS-TG"}, target, {"basis": basis})

test_a_draft_generated_document_is_linked_to_its_basis if {
	drafts.allow with input as basis_of(doc("SDD", "DRAFT", "v1"), srs_doc)
	"DOC-SDD-TG is BASELINED: only a draft is changed by the drafter" in refused(basis_of(doc("SDD", "BASELINED", "v1"), srs_doc))
	"DOC-SDD-TG is a SYSRS: only a generated document is linked to its basis" in refused(basis_of(doc("SYSRS", "DRAFT", "a"), srs_doc))
	"DOC-SRS-TG is not on record" in refused(basis_of(doc("SDD", "DRAFT", "v1"), null))
	"DOC-SDD-TG is not on record: file it first" in refused(basis_of(null, srs_doc))
	"a document is not its own basis" in refused(request("linkDocumentBasis", {"documentId": "D", "basisId": "D"}, doc("SDD", "DRAFT", "v1"), {"basis": srs_doc}))
}

# --- test runs -------------------------------------------------------------------------

run_params := {"testRunId": "TR-1", "name": "Unit tests", "verdict": "PASS", "startedAt": "2026-12-04T10:00:00Z", "endedAt": "2026-12-04T10:00:08Z", "logUri": "STR-tg-v6@abc"}

test_a_run_is_recorded_once if {
	drafts.allow with input as request("fileUnitTestRun", run_params, null, {})
	"TR-1 is already on record: a run is recorded once" in refused(request("fileUnitTestRun", run_params, {"properties": {"kind": "UNIT"}}, {}))
}

unit_run := {"object_type": "TestRun", "primary_key": "TR-1", "properties": {"kind": "UNIT", "verdict": "PASS"}}

verified(run, requirement, plan, revision) := request("linkVerifiedRequirement", {"testRunId": "TR-1", "requirementId": "R-1", "planId": "DOC-STP-TG", "planRevision": revision}, run, {"requirement": requirement, "plan": plan})

test_verified_only_under_a_baselined_plan if {
	drafts.allow with input as verified(unit_run, req("SOFTWARE", "DRAFT"), doc("STP", "BASELINED", "v4"), "v4")
	"the plan DOC-STP-TG is DRAFT at v4: a requirement counts as verified only under a plan a person baselined, at v4" in refused(verified(unit_run, req("SOFTWARE", "DRAFT"), doc("STP", "DRAFT", "v4"), "v4"))
	"the plan DOC-STP-TG is BASELINED at v3: a requirement counts as verified only under a plan a person baselined, at v4" in refused(verified(unit_run, req("SOFTWARE", "DRAFT"), doc("STP", "BASELINED", "v3"), "v4"))
	"DOC-STP-TG is a SRS, not a test plan" in refused(verified(unit_run, req("SOFTWARE", "DRAFT"), doc("SRS", "BASELINED", "v4"), "v4"))
}

test_verified_needs_a_unit_run_and_a_software_requirement if {
	plan := doc("STP", "BASELINED", "v4")
	"R-1 is a SYSTEM requirement: a unit-test run verifies software requirements" in refused(verified(unit_run, req("SYSTEM", "DRAFT"), plan, "v4"))
	"TR-1 is a HILS run: the drafter links unit-test runs only" in refused(verified({"properties": {"kind": "HILS"}}, req("SOFTWARE", "DRAFT"), plan, "v4"))
	"TR-1 is not on record: file it first" in refused(verified(null, req("SOFTWARE", "DRAFT"), plan, "v4"))
	"R-1 is not on record" in refused(verified(unit_run, null, plan, "v4"))
}

test_another_action_is_refused if {
	"this policy does not govern that action" in refused(request("baselineDocument", {"documentId": "D", "revision": "v1"}, srs_doc, {}))
}
