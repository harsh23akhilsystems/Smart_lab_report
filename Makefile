.PHONY: api-key openapi mongo-sync install css ui ui-watch css-watch dev stop ai-check ai-usage design-lock design-lock-update test e2e lint format typecheck seed sample-pdf check

# The Python package `app` lives in src/ (src layout): every command below imports it from there.
export PYTHONPATH := $(CURDIR)/src

install:
	uv sync
	uv run playwright install chromium

css:
	uv run tailwindcss -i src/app/static/css/input.css -o src/app/static/css/app.css --minify

# React screens (frontend/ → src/app/static/react/). Needs Node; without it the plain HTML screen is used.
ui:
	cd frontend && npm ci && npm run build

ui-watch:
	cd frontend && npm run watch

css-watch:
	uv run tailwindcss -i src/app/static/css/input.css -o src/app/static/css/app.css --watch

# MongoDB (MONGODB_URL / MONGODB_DB) is the only database; indexes are created on start-up.
# Closes an older copy of this server first, so the port is free.
PORT ?= 8000
dev: css
	@sh scripts/free_port.sh $(PORT)
	uv run uvicorn app.main:app --app-dir src --reload --port $(PORT) --no-server-header

test:
	uv run pytest tests/unit

e2e:
	uv run pytest tests/e2e -m e2e

lint:
	uv run ruff check .
	uv run ruff format --check .

format:
	uv run ruff format .
	uv run ruff check --fix .

typecheck:
	uv run mypy

seed:
	uv run python -m app.cli.seed

sample-pdf: css
	uv run python -m app.cli.test_report --fixture tests/fixtures/sample-report.json

check: lint typecheck test

# Stop a dev server still running on port 8000 (fixes "Address already in use").
stop:
	@pids=$$(lsof -t -iTCP:8000 -sTCP:LISTEN 2>/dev/null); \
	if [ -n "$$pids" ]; then kill $$pids && echo "Stopped server on port 8000"; else echo "Nothing running on port 8000"; fi

# Check that the AI key + model in .env.local work (prints OK or the provider's error).
ai-check:
	uv run python -m app.cli.ai_check

# API key for a machine client of /api/v1: make api-key EMAIL=user@example.com
api-key:
	uv run python -m app.cli.api_key $(EMAIL)

# docs/openapi.yaml from the code (a test fails when it is out of date).
openapi:
	uv run python scripts/openapi_spec.py

# Tokens the AI key has used (ai_usage table): all time + last 7 days. `make ai-usage DAYS=30`
ai-usage:
	uv run python -m app.cli.ai_usage $(or $(DAYS),7)

# Report design lock (see .claude/skills/report-design-lock/SKILL.md)
design-lock:
	uv run python scripts/design_lock.py check

# Approve the current report design — only after the owner asked for the design change.
design-lock-update:
	uv run python scripts/design_lock.py update

# Copy the app database into MongoDB (MONGODB_URL in .env.local) to browse it in MongoDB Compass.
mongo-sync:
	uv run python scripts/mongo_sync.py

