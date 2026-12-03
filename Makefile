# S.1asd: engineering documents from requirements, drafted by a local model and traced.
#
#   make test        unit tests (no model, no network)
#   make demo-fake   the example SRS, SDD, ICD, STP and STR with a stand-in model, into var/docs-fake
#                    (they read S1.a's gateway, from a checkout of S1.a beside this one; the STR
#                    runs its Go tests, so it needs Go)
#   make demo        the same on a local model (Ollama; MODEL=qwen2.5:7b by default)
#   make lint        ruff
#   make evals       grade the current prompt on a local model, on every suite (evals/results)
#   make gate        refuse a prompt, model or code that scores below the baseline
#   make gate-offline  the same against committed results only (CI)

MODEL ?= qwen2.5:7b
STORE ?= var/docs
EXAMPLE := examples/telemetry-gateway

.PHONY: help test demo-fake demo lint trace evals gate gate-offline

help:
	@grep -E '^#   make' Makefile | sed 's/^#   //'

test:
	uv run pytest -q

demo-fake:
	uv run s1asd srs $(EXAMPLE) --fake --store $(STORE)-fake
	uv run s1asd sdd $(EXAMPLE) --fake --store $(STORE)-fake
	uv run s1asd icd $(EXAMPLE) --fake --store $(STORE)-fake
	uv run s1asd stp $(EXAMPLE) --fake --store $(STORE)-fake
	uv run s1asd str $(EXAMPLE) --store $(STORE)-fake

demo:
	uv run s1asd srs $(EXAMPLE) --model $(MODEL) --store $(STORE)
	uv run s1asd sdd $(EXAMPLE) --model $(MODEL) --store $(STORE)
	uv run s1asd icd $(EXAMPLE) --model $(MODEL) --store $(STORE)
	uv run s1asd stp $(EXAMPLE) --model $(MODEL) --store $(STORE)
	uv run s1asd str $(EXAMPLE) --store $(STORE)

trace:
	uv run s1asd trace verify

evals:
	uv run s1asd eval run --model $(MODEL)

gate:
	uv run s1asd eval gate --model $(MODEL)

gate-offline:
	uv run s1asd eval gate --model $(MODEL) --offline

lint:
	uvx ruff check .
	uvx ruff format --check .

# --- S2: the sdlc-drafts pack and its policy (needs S2 and S1.a checkouts) -----------
#   make test-policy      the drafts policy's tests (opa, or Docker)
#   make install-policy   copy the policy into S2, then: cd $(S2_DIR) && make policy-reload
#   make apply-pack       apply the sdlc-drafts pack to a running S2 (after S1.a's drone-engineering)
#   make ontology-client  regenerate the typed S2 client (src/s1asd/ontology.py)

S2_DIR ?= ../S2
S1A_DIR ?= ../S1.a
OPA_IMAGE ?= openpolicyagent/opa:1.20.2
POLICY := policies/s2/sdlc

.PHONY: test-policy install-policy apply-pack ontology-client

test-policy:
	@test -f $(S2_DIR)/policies/s2/actions/common.rego || { echo "no S2 checkout at $(S2_DIR); set S2_DIR"; exit 1; }
	@if command -v opa >/dev/null; then opa test -v $(S2_DIR)/policies/s2/actions/common.rego $(POLICY); \
	else docker run --rm -v $(abspath $(S2_DIR))/policies/s2/actions/common.rego:/common.rego:ro \
		-v $(CURDIR)/$(POLICY):/sdlc:ro $(OPA_IMAGE) test -v /common.rego /sdlc; fi

install-policy:
	mkdir -p $(S2_DIR)/policies/s2/sdlc
	cp $(POLICY)/drafts.rego $(S2_DIR)/policies/s2/sdlc/
	@echo "installed. Now: cd $(S2_DIR) && make policy-reload"

apply-pack:
	uv run s1asd apply-pack ontologies/sdlc-drafts/pack.json

ontology-client:
	cd $(S2_DIR) && uv run s2-codegen python --pack ontologies/core-fleet/pack.yaml \
		--pack $(abspath $(S1A_DIR))/ontologies/drone-engineering/pack.yaml \
		--pack $(CURDIR)/ontologies/sdlc-drafts/pack.json \
		-o $(CURDIR)/src/s1asd/ontology.py
