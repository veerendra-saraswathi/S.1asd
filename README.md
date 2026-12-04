# S.1asd

S.1asd drafts engineering documents from the documents and code a project already has,
on a local model, with every statement traced to where it came from and every version
kept. It starts with the Software Requirements Specification. The aim is the whole
software life cycle, run offline by governed agents: requirements, design, code, tests
and test reports.

Any organisation that builds software under a documented process meets the same
problems:

- the documents are rewritten by hand from earlier ones;
- the traceability between them is kept by hand;
- reviews cannot tell what a generator invented.

The first users are a civilian drone company's flight and ground software. Nothing here
is specific to drones.

It is part of Samanvaya:

- [S2](https://github.com/veerendra-saraswathi/S2) holds the record: requirements and
  documents as ontology objects, versions, approvals and audit.
- [S.1aip](https://github.com/veerendra-saraswathi/S.1aip) is the governed AI layer.
  S.1asd uses its model backends, prompt store and hash-chained trace log, and gates
  prompts the way S.1aip does.
- [S.1apo](https://github.com/veerendra-saraswathi/S.1apo) delivers its releases and
  models to sites with no internet.

## Rules it is built on

1. **The model writes statements, code writes documents.** The model drafts requirement
   statements and nothing else. A document's scope is written by a person. Its
   references, qualification table, traceability matrix and notes are assembled by
   code from the sources.
2. **Every statement names its sources.** A software requirement cites the system
   requirement it comes from, and any interface requirement or review decision it uses.
3. **Checked before it is used.** Each answer from the model is checked:
   - exactly one "shall";
   - a known verification method;
   - every source it cites exists, and its parent is among them;
   - every number it states appears in a source it cites.

   An answer that fails goes back to the model once, with its problems listed. If it
   fails again, it is kept and marked for review. It is never silently dropped.
4. **Drafts until a person approves.** A generated document is a DRAFT. It becomes a
   baseline only through S2's approval, by a second person.
5. **Versioned and reproducible.** Documents are committed to a git repository of their
   own and tagged `SRS-<project>-v<N>`. Each commit names the hash of every input, the
   model's digest, the prompt version and the template's hash. The same inputs a second
   time make no new version. Every model call is written to a hash-chained trace log.
6. **Offline.** Models run locally (Ollama). Nothing is fetched at run time.
7. **Civilian use only,** under the rules in S1.a's
   [Civilian use](https://github.com/veerendra-saraswathi/S1.a#civilian-use) section.

## Try it

```bash
make test        # unit tests: no model, no network
make demo-fake   # the example SRS, SDD and ICD with a stand-in model, into var/docs-fake
make demo        # the same on a local model (ollama pull qwen2.5:7b)
make evals       # grade the current prompt on every eval suite, on the local model
make gate        # refuse a prompt, model or code that scores below the baseline
```

```bash
uv run s1asd extract examples/telemetry-gateway
uv run s1asd srs examples/telemetry-gateway --store var/docs
uv run s1asd trace verify
```

The SDD and ICD of the example describe S1.a's gateway, so they need a checkout of
[S1.a](https://github.com/veerendra-saraswathi/S1.a) beside this one.

`examples/telemetry-gateway` is a worked example: the system requirements, interface
requirements and design-review minutes for a drone's telemetry gateway. They follow
those S1.a's MAVLink gateway was built and tested against.

## A project

A project is a folder with `project.toml` and its sources: Markdown, text or Word
(.docx), read with the standard library.

```toml
[project]
id = "telemetry-gateway"
name = "Telemetry Gateway"
scope = "..."             # written by a person
software_prefix = "SW"    # SYS-TLM-001 becomes SW-TLM-001.1, .2, ...

[sources]
sysrs = ["sysrs.md"]      # system requirements
irs = ["irs.md"]          # interface requirements
mom = ["mom-2026-11-20.md"]   # minutes of design reviews

[groups]                  # the requirement sections, in order
TLM = "Telemetry"
```

A requirement in the sources is a statement with an identifier and "shall". It can be
written on a line (`SYS-TLM-001: The system shall ...`), as a list item, in bold or as
a table row.

A "shall" with no identifier is reported, not used: nothing could trace to it.

A decision is an item under a "Decisions" heading in the minutes. It applies to the
requirements it names, and the model is shown it with them.

The document's layout is a template (`templates/srs.toml`): its sections, in order, and
what fills each one. An organisation replaces it with its own.

## Milestones

| | Milestone | Done when |
|---|---|---|
| G0 ✅ | Sources and extraction: Markdown, text and Word; requirements, decisions, warnings | The example's 10 system and 5 interface requirements and 4 decisions are found, with nothing guessed |
| G1 ✅ | SRS from SysRS, IRS and minutes, on a local model; checked, traced and versioned | The example's SRS is drafted on qwen2.5:7b: 13 requirements, each tracing to its sources, none with an invented value |
| G2 ✅ | File the SRS in S2 as drafts, under S.1asd's own identity; a person asks for the baseline and a second approves | The example's SRS filed live: 32 records and 20 derivations, a second filing changes nothing, the baseline waits for a second person |
| G3 ✅ | Evals: graded example projects, a human-review form and a release gate | A prompt change that loses coverage or invents a value is refused: two prompt versions refused live on qwen2.5:7b |
| G4 ✅ | SDD and ICD, from the SRS, the interface requirements and the code | The SDD for S1.a's gateway names its 7 real packages, flags and dependencies; the ICD's tables come from its contract and its types are held to it |
| G5 ✅ | STP and STR, from the SRS and real test results | A test report names each requirement's verdict from a real test run |
| G6 | Agents through the cycle: implement from the design, build, test and fix in an offline CI loop | A requirement change flows to code, tests and an STR, with each step proposed for approval |

## First run on a local model

The example on qwen2.5:7b (2026-12-03, 6.5 minutes on a laptop that was swapping):

- 10 system requirements in, 13 software requirements out. 7 were allocated to software
  and 3 declared not.
- Every answer passed the checks first time: no invented values, and every source cited
  exists.
- The scope, traceability matrix, qualification table and notes were assembled by code.

A reviewer still has work to do, and the generated document says where:

- **SYS-SEC-003 (never command a drone) was declared not software.** That is wrong: a
  design decision says the software opens serial ports read-only. The checks warn that
  no requirement cites that decision.
- **SYS-OPS-002 (no internet) was declared not software.** Debatable; flagged for
  confirmation like every "not allocated".
- **SW-OPS-001.2 gives the "no update while airborne" check to the gateway.** That check
  belongs to the delivery layer, and the requirement misses the status interface. The
  checks warn that IRS-STS-001 is cited by nothing.

That is the intended split: the model drafts, the checks point a person at what to look
at, and the person decides. The [evals](#evals) measure how often the draft is right.

## Evals

How often is the draft right? Two ways to measure it.

**Graded suites.** A suite is an example project and an answer key written by a person,
in `evals/suites/<name>/suite.toml`. For each system requirement the key says:

- whether it falls to software;
- what its software requirements must cite (the interface requirement it depends on,
  the decision that changed it);
- what they must say (facts, with alternatives: `"refuse|reject"`, any case).

```toml
[[expect]]
id = "SYS-RPT-001"
allocated = true
cite = ["SYS-RPT-001", "IRS-API-001", "MOM-2026-11-27-D1"]
facts = ["200", "25 MB"]
```

There are two suites: the drone telemetry gateway, and an inspection-report web portal
with nothing to do with drones. `s1asd eval run` drafts each suite's SRS and grades it:

| Score | What it counts |
|---|---|
| allocation | system requirements allocated, or not, as the key says (an answer needing review counts as wrong) |
| citations | identifiers the key requires, cited |
| facts | facts the key requires, stated |
| needs review | answers that still fail the checks after their retry |
| first pass | answers that pass the checks first time |

A result is saved in `evals/results/`, named by its suite, prompt version, model digest
and the hash of the code that turns answers into an SRS.

**The gate.** `s1asd eval gate` passes only when, for the current prompt and model, every
suite has a result made with the current code, and none:

- scores more than 0.05 below the accepted baseline (`evals/baseline.json`) in
  allocation, citations or facts;
- needs review more often than the baseline.

A new prompt version, a new model, or a change to the code means the evals must run again
before the gate passes. CI checks the committed results (`make gate-offline`). Making new
results the baseline is a person's decision: `s1asd eval accept`, committed like any
other change.

**Human review.** A key is written in advance; a review reads the document itself.

```bash
uv run s1asd review examples/telemetry-gateway --store var/docs   # review-SRS-...-vN.csv
uv run s1asd review-score review-SRS-telemetry-gateway-v1.csv
```

The sheet has a row per software requirement and per requirement declared "not
software". A reviewer fills in `correct` and `traced` (yes or no) and a comment.
`review-score` reports the share correct and traced, and lists each "no" with its
comment.

### First results, qwen2.5:7b, 2026-12-03

| Prompt | Suite | Allocation | Citations | Facts | Gate |
|---|---|---|---|---|---|
| srs-derive v1 | inspection portal | 0.75 | 0.75 | 0.78 | baseline |
| | telemetry gateway | 0.80 | 0.67 | 0.88 | baseline |
| v2 | inspection portal | **1.00** | **1.00** | 0.67 | refused |
| | telemetry gateway | 0.90 | 0.83 | **0.69** | refused |
| v3 | inspection portal | 0.88 | **1.00** | 0.78 | passes |
| | telemetry gateway | 0.90 | **1.00** | **0.62** | refused |

No answer needed review, and none stated a number its sources did not.

v2 and v3 were written to fix v1's failures:

- a requirement declared "not software" that a design decision says software meets
  (never command a drone; keep no session state);
- interfaces relied on but not cited.

Both fixed most of those. Both also lost what the system requirements themselves say:

- the position and attitude a sample carries;
- the 95% of samples;
- "only its own sites";
- TLS.

On a 7B model, the longer prompt traded content for citations. The gate refused both, so
v1 stays. v2 and v3, and their results, are kept in `evals/experiments/` for the next
attempt (a larger model, or one call to allocate and a second to write).

v1 is the starting baseline, accepted when the evals were built. Whether to keep it is
the reviewer's decision.

### A check instead of a prompt, 2026-12-04

The reviewer rejected SRS v1's baseline, so the "not software" miss was fixed in code, not
in the prompt. An answer that declares a requirement not software must now name each
design decision on it, or it is sent back once with the decisions quoted. The prompt is
unchanged, so every other answer is the same as before:

| Prompt | Suite | Allocation | Citations | Facts | Gate |
|---|---|---|---|---|---|
| srs-derive v1 + decision check | inspection portal | 0.75 | 0.75 | 0.78 | passes |
| | telemetry gateway | **0.90** | **0.83** | **0.94** | passes |

On the telemetry gateway the model, sent back, allocated SYS-SEC-003 and cited D3
(serial ports read-only). On the inspection portal it named D2 in its first reason and
still said "not software" for keeping no session state. The check makes a "not
software" answer face its decisions, but it cannot judge the reason. A person still
reviews every "not software". The baseline is still v1's; accepting these results is a
person's decision.

## Design documents: SDD and ICD

```bash
uv run s1asd code examples/telemetry-gateway                 # what the code holds, no model
uv run s1asd sdd examples/telemetry-gateway --store var/docs # from the latest SRS and the code
uv run s1asd icd examples/telemetry-gateway --store var/docs # from the contracts, the SDD and the code
```

A project names its code and its interfaces in `project.toml`:

```toml
[code]
root = "../../../S1.a/gateways"        # a Go module, read as source: nothing is built or run
include = ["mavlink-gateway", "internal"]

[[interface]]
id = "telemetry-out"
irs = ["IRS-PLT-001", "IRS-PLT-002"]
contract = "../../../S1.a/contracts/telemetry/v1"   # JSON Schemas and conformance cases
[interface.types]
"internal/s2.Message" = "message.schema.json"      # the code type that carries it
```

**The code is read, not guessed.** `s1asd code` reads Go source with the standard library.
For each package it records:

- its doc comment, the files and lines, and the packages it imports;
- its exported names;
- every command-line flag, with its default and environment variable;
- its structs' JSON fields.

Nothing is inferred. The SDD's architecture, component descriptions (each package's own
doc comment), configuration table and dependencies all come from these facts.

**The SDD.** The model is asked one question per software requirement: which components
implement it, and how, from their documentation. Its answer is checked:

- every component it names exists;
- it names at least one, or says why none does;
- its rationale states no number the requirement or those components do not.

A requirement placed in no component, and a component that implements no requirement,
are both reported.

**The ICD is assembled by code.** For each interface:

- its requirements;
- the software requirements and components that realise it, through the SRS and the
  SDD;
- every JSON Schema in its contract, as a table of fields, types and rules;
- the conformance cases, counted;
- every contract file's SHA-256.

Each code type named for the contract is held to its schema field by field. A field the
schema refuses, a field the type cannot carry, or a required field the type may leave
out is an error.

Two checks look for a requirement that disagrees with what was built:

- **By code.** A topic or path a requirement names must appear in the contract or the
  code.
- **By the model.** It lists contradictions between requirements, contract and code.
  Each finding must quote both sides word for word and name the two values that clash
  ("QoS 1", "QoS 0"), each inside its quote. A finding whose values are one inside the
  other ("MAVLink" and "MAVLink 1 and MAVLink 2") is a source that says less, and is
  refused. Each finding that passes gets a second, narrow question, "can both be true at
  once?"; one where both can is set aside and listed, not dropped silently.

A finding is a warning for a person: the requirement may be wrong, or the code.

The ICD is drawn from an SDD of the same code. If the code changed since the SDD, `icd`
refuses until the SDD is drawn again.

### First run on S1.a's gateway (qwen2.5:7b, 2026-12-03)

**SDD.** 13 software requirements, 7 components (1,762 lines), all 13 flags. Every answer
passed its checks first time.

- Most placements are right: the clock for timestamps, telemetry for buffering, mqtt for
  TLS, s2 for the contract.
- Some need a reviewer. The input package, which reads MAVLink over UDP, TCP and serial,
  was given no requirement; the checks report it. The clock was given some operations
  requirements it has nothing to do with.

**ICD.** The contract's message and topic schemas came out as tables, with 13 topic and
55 message conformance cases counted. The gateway's `Message` and `Position` types match
their schemas field for field.

The example's interface requirements were written by hand, and they disagree with the
gateway in two places. Both were found:

- **The topic.** IRS-PLT-001 names `telemetry/v1/{tenant}/{vehicle}`; the gateway
  publishes on `s2/v1/{tenant_id}/{ObjectType}/{object_pk}/telemetry`. Found by the code
  check.
- **The QoS.** IRS-PLT-001 says QoS 1; the mqtt package says "It publishes at QoS 0
  only". Found by the model, with both quotes.

With review prompt v1, the model also reported three conflicts that are not conflicts:

- two where the code's documentation merely does not mention something (MAVLink 1 and
  2; SYSTEM_TIME);
- one it misread (it said the status goes over MQTT, quoting a flag that serves
  `GET /vehicles`).

Review prompt v2 asks for the clashing values and says what is not a conflict; the code
checks the values. On the same SDD:

| Review | Real conflicts found | False conflicts reported | Time |
|---|---|---|---|
| v1 | 1 of 1 (QoS) | 3 | 8 min |
| v2, with the second look | 1 of 1 (QoS) | 0 | 14 min |

v2's false findings did not get past the value checks: values that were not in their
quotes, even after a retry. The ICD still says so in a warning for each interface. The
second look kept the QoS conflict, and had nothing else to set aside on this run.

On a laptop the design questions are slow. Each shows the model every component's
documentation, so it runs with an 8,192-token context: about 2 minutes a question on the
CPU, and 30 minutes for the SDD.

## Test plan and test report: STP and STR

```bash
uv run s1asd stp examples/telemetry-gateway --store var/docs   # which tests verify each requirement
uv run s1asd str examples/telemetry-gateway --store var/docs   # run them: a verdict for each requirement
uv run s1asd str ... --results go-test.json                      # or read a run's `go test -json` output
```

**The plan.** The code reader also reads the tests: each `TestXxx` function, with its
package, file, line, doc comment and source.

For each software requirement verified by Test, the model is shown the requirement, the
components the SDD placed it in, and every test by name and comment. It names the tests
that verify it, and its answer is checked: the tests exist, and the rationale states no
invented number.

Then comes a second look. For each test it chose, the model reads the test's **source**
and says how much of the requirement its assertions check: all, part or none. For "all"
or "part" it must quote the assertion that does the checking, and code checks that the
line is in the test. A test it judges to check none of it is dropped, and the plan lists
it with the reason. A requirement left with no test is reported as untested.

A requirement verified by Analysis, Inspection or Demonstration is left to a person.

**The report** uses no model. It runs `go test -json` (or reads a run's output) and gives
each requirement a verdict:

| Verdict | When |
|---|---|
| VERIFIED | every test the plan names for it passed, and one checks all of it |
| PARTLY_VERIFIED | they passed, but each checks only part of it |
| FAILED | one of them failed |
| NOT_RUN | one of them was skipped, or missing from the run |
| NOT_TESTED | the plan names no test for it |
| BY_PERSON | verified by Analysis, Inspection or Demonstration |

The report names:

- the plan;
- the code revision;
- the Go toolchain and host;
- when the run started and finished;
- the hash of the results.

Each failed test's output is quoted, and tests that verify no requirement are listed.
The report refuses to run when the code or its tests changed since the plan was drawn.
`str` exits non-zero when a requirement failed, so CI can use it.

### First run on S1.a's gateway (qwen2.5:7b, 2026-12-03)

The gateway has 37 tests, and all 37 passed in a real run (8 seconds). Of the SRS's 13
software requirements, 7 are verified by Analysis, Inspection or Demonstration, so a
person verifies them. The other 6 went to the plan, which was tried three ways:

| Second look | VERIFIED | PARTLY_VERIFIED | NOT_TESTED | What went wrong |
|---|---|---|---|---|
| none: test names only | 6 | — | 0 | two VERIFIED that no test checks (the 500 ms latency; dropping the oldest sample) |
| yes or no, reading the source | 0 | — | 6 | dropped a test that plainly checks the clock source |
| all, part or none, quoting the assertion | 0 | 6 | 0 | "part" for every test, the two above included |

Every quoted assertion was a real line of its test, such as
`m.Metrics["clock_source"] != "gnss"`. But a 7B model cannot reliably judge whether a
test is enough to verify a requirement.

The third way is the one kept, because it is the safe one:

- it never says VERIFIED on the model's word;
- every PARTLY_VERIFIED verdict shows its evidence, for a person to judge.

That is where the judgement belongs anyway. A test plan is reviewed and approved before
its verdicts count. Once a person approves the plan, the report's verdicts follow from it
mechanically.

The run also shows what the gateway does not test: no test checks the 500 ms latency or
the 60-second buffer, and 31 of its 37 tests trace to no software requirement.

### A person's review of the plan

```bash
uv run s1asd review examples/telemetry-gateway --store var/docs --kind STP   # review-STP-...-vN.csv
uv run s1asd stp examples/telemetry-gateway --store var/docs --review review-STP-telemetry-gateway-v4.csv
```

The sheet has a row for each test the plan chose for a requirement. The reviewer answers
`accept` (yes or no, with a comment for no) on every row, and may add rows naming tests
the model missed. `stp --review` draws the next plan from it with no model: accepted tests
kept, rejected ones dropped with the comment as the reason, added ones marked as the
reviewer's. A requirement left with no test is untested, so a test must be written. The
plan records who reviewed it and the sheet's hash. A sheet with an unanswered row, a
rejection with no comment, a row for another version, or a test the code lacks is refused.

Until a second person baselines the plan, a test the reviewer added gives
PARTLY_VERIFIED, not VERIFIED: one person's word is not the gate.

On 2026-12-04 the review of STP v4 on qwen2.5:7b kept 3 of its 7 test choices, rejected 4
and added 1:

- **Rejected:** the 500 ms latency and the 60-second buffer were mapped to tests that
  check neither; QoS 1 to a test of the message's form, while the code publishes at QoS
  0; the drone's own clock to a test of the fallback clock.
- **Kept:** the clock source (two tests) and TLS trusting only the given CA.
- **Added:** the test that asserts a sample carries the vehicle's time.

STP v5 leaves three requirements untested: latency, the buffer, and the MQTT topic and
QoS. Tests for them belong in S1.a.

## Filing in S2

```bash
uv run s1asd file examples/telemetry-gateway --store var/docs        # as S.1asd's service account
S2_TOKEN=... uv run s1asd baseline examples/telemetry-gateway --store var/docs   # as a person
S2_TOKEN=... uv run s1asd baseline examples/telemetry-gateway --store var/docs --kind STP
uv run s1asd str examples/telemetry-gateway --store var/docs --s2    # under the plan's approval
```

`file` signs in as S.1asd's own service account (Keycloak client `s1asd`). It holds
`document-drafter` and no operator role. It uses the `sdlc-drafts` pack's actions on
S1.a's drone-engineering types, and files:

- the source documents (SYSRS, IRS, MOM), registered as a person's, at the revision of
  their SHA-256;
- their system and interface requirements;
- the SRS, as the agent's, at its store version, with its git tag and commit;
- its software requirements, each `specifiedIn` the SRS and `derivedFrom` the system and
  interface requirements it cites;
- software requirements a new version dropped, superseded;
- the SDD, ICD, STP and STR, as the agent's, each `basedOn` the documents it was drawn
  from (the SDD on the SRS, the ICD on the SDD and the SRS, the STP on the SRS and the SDD,
  the STR on the STP);
- the STR's test run, as a unit-test `TestRun` with its verdict and times;
- the requirements that run verified, linked `verifies`, but only under a plan a person
  has baselined.

A document drawn from a revision S2 no longer holds is not filed: an SDD drawn from SRS
v1, once S2 holds v2, is reported for a person to draw again. Each record is created, revised or left alone, so filing twice changes nothing. An
approved requirement is never changed by the drafter: if its source now differs, `file`
reports it for a person.

S2's policy (`policies/s2/sdlc/drafts.rego`) checks every action:

- only the drafter may file;
- a generated document is the agent's, a source document a person's;
- a requirement goes in a document of its level;
- only a draft is changed;
- software derives from system or interface requirements;
- a generated draft is based on a document on record;
- the drafter records unit-test runs only, each once;
- a run verifies a software requirement only under an STP that is BASELINED at the
  revision the report used.

**The plan's approval.** A 7B model cannot judge whether a test is enough to verify a
requirement (see the STR's first run). A person can, by reviewing the STP and approving
its baseline. `str --s2` reads that approval from S2: under a plan baselined at the
revision it uses, passing tests give VERIFIED, and the report names the approval as the
basis. Without it, a requirement its tests check only in part stays PARTLY_VERIFIED, and
S2's policy refuses to record it as verified. Approval needs S2 today; a standalone
record of a person's approval is still to come.

The drafter cannot baseline. `baseline` runs with a person's own token and requests
drone-engineering's `baselineDocument`, which S2 holds for a second person.

Setting up a running S2, once:

```bash
cd ../S2 && make dev-s1asd-client                       # the drafter's identity
cd ../S.1asd && make install-policy && (cd ../S2 && make policy-reload)
S2_TOKEN=$(cd ../S2 && make -s token AS=admin) make apply-pack
```

Live, 2026-12-03, filing the qwen2.5:7b SRS:

- 32 records created and 20 derivations linked. A second filing changed nothing.
- A person filing a draft by hand was refused, and so was the drafter asking for a
  baseline.
- An operator's baseline request is pending a second person's approval.

## Limits today

- **Small projects only.** The model is shown every interface requirement with each
  system requirement. That suits tens of requirements, not thousands; larger projects
  need retrieval.
- **The number check is not a check of meaning.** It catches invented values, not
  statements that misread their sources. That is what review, and the evals, are for.
- **Fact matching is by words.** The evals' keys match facts as text, with alternatives.
  A correct statement in other words can be scored as a miss; read a result's items
  before trusting a score.
- **Drone types.** Filing uses S1.a's drone-engineering `Requirement` and
  `EngineeringDocument`. Nothing in them is drone-specific, but an organisation without
  that pack needs them; they belong in a generic pack.
- **Go only.** The code reader reads Go. Another language needs its own reader of the
  same facts.
- **The SDD, ICD, STP and STR are not filed in S2 yet,** and have no evals. The SRS has
  both.
- **A test's name is not its purpose.** The plan's second look reads each test's source,
  but a small model can still be wrong. A VERIFIED verdict is only as good as the plan
  behind it, and the plan is a draft for a person to review.
- **Small actions, many calls.** S2 has no action that files a set of records at once,
  so a document of N requirements takes about 2N calls.
