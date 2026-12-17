.PHONY: setup app install-app build-helper test-swift test lint typecheck typegen typegen-check typecheck-ui test-ui build-ui check demo demo-steward eval-fast eval-full eval-steward

PYTHON_VERSION ?= 3.12
SIGN_FLAGS ?=
DAHRI_HELPER_BIN ?= $(CURDIR)/packages/dahri-mac-helper/.build/debug/DahriHelperCLI

setup:
	uv sync --python $(PYTHON_VERSION)
	uv run dahri setup
	uv run dahri doctor --fast

app:
	./packages/dahri-mac-helper/scripts/build-app.sh $(SIGN_FLAGS)

install-app: app
	mkdir -p ~/Applications
	rm -rf ~/Applications/Dahri.app
	cp -R dist/Dahri.app ~/Applications/Dahri.app
	@echo "Installed ~/Applications/Dahri.app"

build-helper:
	swift build --package-path packages/dahri-mac-helper

test-swift:
	swift test --package-path packages/dahri-mac-helper

test: build-helper
	DAHRI_HELPER_BIN="$(DAHRI_HELPER_BIN)" OLLAMA_NO_CLOUD=1 uv run pytest tests/unit/ tests/security/ tests/integration/ tests/e2e/

lint:
	uv run ruff check packages/dahri-core evals tests scripts

typecheck:
	uv run mypy packages/dahri-core/src evals/

typegen:
	@if [ -d packages/dahri-ui ] && [ -f packages/dahri-core/src/dahri_core/api/app.py ]; then \
		tmp=$$(mktemp -d); \
		trap 'rm -rf "$$tmp"' EXIT; \
		DAHRI_DATA_DIR="$$tmp" uv run python -c "import json; from dahri_core.api.app import create_app; print(json.dumps(create_app().openapi()))" > "$$tmp/dahri-openapi.json" && \
		pnpm --dir packages/dahri-ui exec openapi-typescript "$$tmp/dahri-openapi.json" -o src/lib/api.generated.ts; \
	else \
		echo "typegen skipped: API or packages/dahri-ui not yet present in current wave"; \
	fi

typegen-check:
	@if [ -d packages/dahri-ui ] && [ -f packages/dahri-core/src/dahri_core/api/app.py ]; then \
		tmp=$$(mktemp -d); \
		trap 'rm -rf "$$tmp"' EXIT; \
		DAHRI_DATA_DIR="$$tmp" uv run python -c "import json; from dahri_core.api.app import create_app; print(json.dumps(create_app().openapi()))" > "$$tmp/dahri-openapi.json" && \
		pnpm --dir packages/dahri-ui exec openapi-typescript "$$tmp/dahri-openapi.json" -o "$$tmp/api.generated.ts" && \
		if ! diff -u packages/dahri-ui/src/lib/api.generated.ts "$$tmp/api.generated.ts"; then \
			echo "ERROR: packages/dahri-ui/src/lib/api.generated.ts is out of date. Run 'make typegen'." >&2; \
			exit 1; \
		fi; \
	else \
		echo "typegen-check skipped: API or packages/dahri-ui not yet present in current wave"; \
	fi

typecheck-ui:
	pnpm --dir packages/dahri-ui exec tsc --noEmit

test-ui:
	pnpm --dir packages/dahri-ui test

build-ui:
	pnpm --dir packages/dahri-ui build

check: lint typecheck build-helper test-swift test typecheck-ui test-ui build-ui typegen-check
	uv run python -m evals.ci_gate --results evals/results/latest_eval.json

demo:
	uv run dahri demo seed

demo-steward:
	uv run dahri steward simulate --demo

eval-fast:
	uv run dahri eval --slice dev-20 --k 1

eval-full:
	uv run dahri eval --slice holdout-40 --k 3

eval-steward:
	uv run python -m evals.steward.runner --markdown
