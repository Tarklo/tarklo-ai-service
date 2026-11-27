.PHONY: install dev test lint fmt openapi

install:
	uv sync

dev:
	uv run uvicorn app.main:app --reload --port 8090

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
