.PHONY: all lint test eval eval-update serve
all: lint test eval

lint:
	uv run ruff check .
	uv run ruff format --check .

test:
	uv run pytest

eval:
	uv run python -m evals.run

eval-update:
	uv run python -m evals.run --write

serve:
	uv run python dev.py
