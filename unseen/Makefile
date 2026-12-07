.PHONY: check test lint typecheck precision fixtures producer-fixtures screenshot

check: lint typecheck test precision

test:
	uv run pytest -q

lint:
	uv run ruff check src tests tools
	uv run ruff format --check src tests tools

typecheck:
	uv run mypy

# Run before every release. Any alarm on the negative corpus means: do not tag.
precision:
	uv run python tools/precision.py

fixtures:
	uv run python tools/make_fixtures.py

producer-fixtures:
	tools/make_producer_fixtures.sh

screenshot:
	uv run python tools/make_screenshot.py
