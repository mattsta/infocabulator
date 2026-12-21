# Infocabulator task runner. `make help` lists targets.
SERVER := uv run --project server
WEB_EXT := npx --yes web-ext@8

.PHONY: help setup serve token test lint fmt schema e2e e2e-real e2e-pages e2e-firefox scale ext-run ext-lint ext-test check

help:  ## list targets
	@grep -E '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  %-10s %s\n", $$1, $$2}'

setup:  ## install server dependencies
	cd server && uv sync

serve:  ## run the local server (http://127.0.0.1:8737)
	$(SERVER) infocab serve

token:  ## print auth token + dashboard login link
	$(SERVER) infocab token

test:  ## run server tests
	cd server && uv run pytest -q

lint:  ## ruff lint + format check
	cd server && uv run ruff check . && uv run ruff format --check .

fmt:  ## auto-format server code
	cd server && uv run ruff format . && uv run ruff check --fix .

schema:  ## regenerate docs/schemas/archive-v1.schema.json
	$(SERVER) infocab schema --out docs/schemas/archive-v1.schema.json

e2e:  ## real server + simulated browser: every page and endpoint answers (offline)
	cd server && uv run python -m devtools sweep

e2e-real:  ## real pages (headless Chrome) + real model: meaning search, topics, screenshots
	cd server && uv run python -m devtools sweep real-pages idle live palette screenshots

scale:  ## load test: 800 tabs / 2 000 items, every page timed against its budget
	cd server && uv run python -m devtools.scale

e2e-pages:  ## every dashboard page, full length, in all six eva-ui themes (screenshots)
	cd server && uv run python -m devtools pages

e2e-firefox:  ## the real extension in a real headless Firefox (throwaway profile, updates off)
	cd server && uv run python -m devtools firefox

ext-run:  ## launch a throwaway Firefox profile with the extension loaded
	$(WEB_EXT) run --source-dir extension --browser-console

ext-lint:  ## validate the extension with Mozilla's linter
	$(WEB_EXT) lint --source-dir extension --self-hosted

ext-test:  ## extension unit tests (Node, no browser)
	node --test extension/tests/*.test.mjs

check: lint test ext-test ext-lint  ## everything CI would run
