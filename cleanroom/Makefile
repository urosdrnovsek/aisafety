.PHONY: check test lint typecheck precision sarif-schema benchmark screenshot demo

check: lint typecheck test precision

test: sarif-schema
	uv run pytest -q

lint:
	uv run ruff check src tests tools
	uv run ruff format --check src tests tools

typecheck:
	uv run mypy

# Run before every release. Any false positive on the demo corpus means: do not tag.
precision:
	uv run python tools/precision.py

# The SARIF 2.1.0 schema, for tests/test_cli.py::test_sarif_validates (not committed).
sarif-schema: tests/data/sarif-schema-2.1.0.json

tests/data/sarif-schema-2.1.0.json:
	mkdir -p tests/data
	curl -sSfL -o $@ https://raw.githubusercontent.com/oasis-tcs/sarif-spec/main/sarif-2.1/schema/sarif-schema-2.1.0.json

benchmark:
	uv run python tools/benchmark.py --files 10000

screenshot:
	uv run python tools/make_screenshot.py

demo:
	uv run cleanroom demo demo-corpus && uv run cleanroom scan demo-corpus -o demo-corpus-report.html
