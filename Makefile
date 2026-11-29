.PHONY: install dev dev-offline test lint fmt openapi graphs

install:
	uv sync

dev:
	uv run uvicorn app.main:app --reload --port 8090

# No keys needed: every model is the scripted fake, which echoes messages back.
dev-offline:
	TEXT_PROVIDER=fake uv run uvicorn app.main:app --reload --port 8090

test:
	uv run pytest

lint:
	uv run ruff check .
	uv run ruff format --check .

fmt:
	uv run ruff check --fix .
	uv run ruff format .

openapi:
	uv run python -m scripts.export_openapi

# docs/graphs/*.dot always; *.svg and *.png need Graphviz (sudo apt install graphviz).
graphs:
	uv run python -m scripts.export_graphs
