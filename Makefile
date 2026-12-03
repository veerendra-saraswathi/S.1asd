# S.1asd: engineering documents from requirements, drafted by a local model and traced.
#
#   make test        unit tests (no model, no network)
#   make demo-fake   the example SRS with a stand-in model, into var/docs
#   make demo        the example SRS on a local model (Ollama; MODEL=qwen2.5:7b by default)
#   make lint        ruff

MODEL ?= qwen2.5:7b
STORE ?= var/docs
EXAMPLE := examples/telemetry-gateway

.PHONY: help test demo-fake demo lint trace

help:
	@grep -E '^#   make' Makefile | sed 's/^#   //'

test:
	uv run pytest -q

demo-fake:
	uv run s1asd srs $(EXAMPLE) --fake --store $(STORE)-fake

demo:
	uv run s1asd srs $(EXAMPLE) --model $(MODEL) --store $(STORE)

trace:
	uv run s1asd trace verify

lint:
	uvx ruff check .
	uvx ruff format --check .
