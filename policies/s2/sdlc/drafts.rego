# Policy for sdlc-drafts: drafts filed by S.1asd's service account, and nothing more.
#
# Only S.1asd may run these actions: the caller must hold document-drafter, a role only
# its service account (Keycloak client s1asd) has. It holds no operator role, so it can
# request nothing else (common.deny_for_own_requester), and it cannot baseline: that is
# drone-engineering's baselineDocument, which a person requests and a second approves.
#
# What a draft may be:
#
#   documents      a generated kind (SRS, SDD, ICD, STP, STR) is the agent's; a source
#                  kind (SYSRS, IRS, MOM) is a person's, which S.1asd only registers
#   requirements   a SOFTWARE requirement goes in a generated SRS; a SYSTEM one in a
#                  SYSRS and an INTERFACE one in an IRS, as written by a person
#   changes        only a DRAFT requirement is revised, superseded or linked; an
#                  approved one changes only by a person's hand
#   derivation     a software requirement derives from a system or interface one
#   revisions      a document's new revision must differ from the one it has
#   basis          a draft generated document is drawn from another document on record
#   test runs      the drafter records unit-test runs only, as a test report found them
#   verified       a software requirement is linked as verified by a run only under a
#                  test plan (STP) that a person baselined, at the revision baselined
#
# Served by S2's OPA as s2/sdlc/drafts. `make install-policy` in S.1asd copies it.
package s2.sdlc.drafts

import rego.v1

import data.s2.actions.common

actions := {
	"fileDocumentDraft", "reviseDocumentDraft", "fileRequirementDraft",
	"reviseRequirementDraft", "supersedeRequirementDraft", "linkDerivedRequirement",
	"linkDocumentBasis", "fileUnitTestRun", "linkVerifiedRequirement",
}

generated_kinds := {"SRS", "SDD", "ICD", "STP", "STR"}

source_kinds := {"SYSRS", "IRS", "MOM"}

# The document kind each requirement level is specified in.
level_kinds := {"SOFTWARE": {"SRS"}, "SYSTEM": {"SYSRS"}, "INTERFACE": {"IRS"}}

name := input.action.api_name

governs if name in actions

p := object.get(input, "parameters", {})

target := object.get(input, ["target", "properties"], null)

document := object.get(input, ["context", "document", "properties"], null)

parent := object.get(input, ["context", "parent", "properties"], null)

# --- the decision ------------------------------------------------------------------

deny contains reason if some reason in common.deny_for_own_requester

deny contains "this policy does not govern that action" if not governs

deny contains sprintf("only S.1asd's service account may run %v: drafts are filed by the drafter, not by hand", [name]) if {
	governs
	not common.has_role("document-drafter")
}

deny contains sprintf("a %v is written by %v, not %v", [p.kind, want, p.author]) if {
	name == "fileDocumentDraft"
	want := author_of(p.kind)
	p.author != want
}

author_of(kind) := "AGENT" if kind in generated_kinds

author_of(kind) := "HUMAN" if kind in source_kinds

deny contains sprintf("%v is not on record: file it first", [p.documentId]) if {
	name in {"reviseDocumentDraft", "fileRequirementDraft"}
	no_document
}

no_document if {
	name == "reviseDocumentDraft"
	target == null
}

no_document if {
	name == "fileRequirementDraft"
	document == null
}

deny contains sprintf("%v already has revision %v", [p.documentId, p.revision]) if {
	name == "reviseDocumentDraft"
	target.revision == p.revision
}

deny contains sprintf("a %v requirement is specified in a %v, not in %v (a %v)", [p.level, concat(" or ", level_kinds[p.level]), p.documentId, document.kind]) if {
	name == "fileRequirementDraft"
	document != null
	not document.kind in level_kinds[p.level]
}

deny contains sprintf("%v is %v: only a draft is changed by the drafter", [object.get(input, ["target", "primary_key"], "the requirement"), target.status]) if {
	name in {"reviseRequirementDraft", "supersedeRequirementDraft", "linkDerivedRequirement"}
	target != null
	target.status != "DRAFT"
}

deny contains sprintf("%v is not on record", [object.get(p, "requirementId", "the requirement")]) if {
	name in {"reviseRequirementDraft", "supersedeRequirementDraft", "linkDerivedRequirement"}
	target == null
}

deny contains "only a software requirement is superseded or linked by the drafter" if {
	name in {"supersedeRequirementDraft", "linkDerivedRequirement"}
	target != null
	target.level != "SOFTWARE"
}

deny contains sprintf("%v is not on record", [object.get(p, "parentId", "the parent")]) if {
	name == "linkDerivedRequirement"
	parent == null
}

deny contains sprintf("a software requirement derives from a system or interface requirement, not a %v one", [parent.level]) if {
	name == "linkDerivedRequirement"
	parent != null
	not parent.level in {"SYSTEM", "INTERFACE"}
}

# --- what a generated document was drawn from ------------------------------------------

basis := object.get(input, ["context", "basis", "properties"], null)

deny contains sprintf("%v is not on record: file it first", [p.documentId]) if {
	name == "linkDocumentBasis"
	target == null
}

deny contains sprintf("%v is a %v: only a generated document is linked to its basis", [p.documentId, target.kind]) if {
	name == "linkDocumentBasis"
	target != null
	not target.kind in generated_kinds
}

deny contains sprintf("%v is %v: only a draft is changed by the drafter", [p.documentId, target.status]) if {
	name == "linkDocumentBasis"
	target != null
	target.status != "DRAFT"
}

deny contains sprintf("%v is not on record", [p.basisId]) if {
	name == "linkDocumentBasis"
	basis == null
}

deny contains "a document is not its own basis" if {
	name == "linkDocumentBasis"
	p.documentId == p.basisId
}

# --- test runs and what they verified ----------------------------------------------------

deny contains sprintf("%v is already on record: a run is recorded once", [p.testRunId]) if {
	name == "fileUnitTestRun"
	target != null
}

requirement := object.get(input, ["context", "requirement", "properties"], null)

plan := object.get(input, ["context", "plan", "properties"], null)

deny contains sprintf("%v is not on record: file it first", [p.testRunId]) if {
	name == "linkVerifiedRequirement"
	target == null
}

deny contains sprintf("%v is a %v run: the drafter links unit-test runs only", [p.testRunId, target.kind]) if {
	name == "linkVerifiedRequirement"
	target != null
	target.kind != "UNIT"
}

deny contains sprintf("%v is not on record", [p.requirementId]) if {
	name == "linkVerifiedRequirement"
	requirement == null
}

deny contains sprintf("%v is a %v requirement: a unit-test run verifies software requirements", [p.requirementId, requirement.level]) if {
	name == "linkVerifiedRequirement"
	requirement != null
	requirement.level != "SOFTWARE"
}

deny contains sprintf("%v is not on record", [p.planId]) if {
	name == "linkVerifiedRequirement"
	plan == null
}

deny contains sprintf("%v is a %v, not a test plan", [p.planId, plan.kind]) if {
	name == "linkVerifiedRequirement"
	plan != null
	plan.kind != "STP"
}

deny contains sprintf("the plan %v is %v at %v: a requirement counts as verified only under a plan a person baselined, at %v", [p.planId, plan.status, plan.revision, p.planRevision]) if {
	name == "linkVerifiedRequirement"
	plan != null
	plan.kind == "STP"
	not baselined_at(plan, p.planRevision)
}

baselined_at(doc, revision) if {
	doc.status == "BASELINED"
	doc.revision == revision
}

default allow := false

allow if {
	common.well_formed
	governs
	count(deny) == 0
}
