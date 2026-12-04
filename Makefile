.PHONY: bench-lite bench bench-dry bench-clean bench-extraction test-cov-map test-cov-map-suites sync sync-docs-pins baml-gen lint-actions test test-integration test-isolation test-e2e test-all dev-services-up dev-services-down cov-report cov lint-typing lint-style lint-fmt lint-check lint-typos lint-all security-bandit security-audit security build wheel-test clean help changelog docs-api docs-install docs-dev docs-build docs-lint-links docs-check-version docs-version docs-test

export UV_LOCKED = 1

help:
	@echo "Available make targets:"
	@echo "  make sync             - Sync project and install dependencies"
	@echo "  make test             - Run unit tests with coverage"
	@echo "  make test-integration - Run the full integration suite set (requires network)"
	@echo "  make test-e2e         - Run the full E2E suite set (requires Neo4j)"
	@echo "  make test-all         - Run unit, integration, and e2e tests in order"
	@echo "  make bench-lite DOMAIN=<name> - Run a benchmark on its lite set (requires Docker, Neo4j and an LLM key)"
	@echo "  make bench DOMAIN=<name> - Run a benchmark on its full set; asks first (same requirements)"
	@echo "  make bench-dry DOMAIN=<name> MODE=lite|full - Bound calls and tokens without a model"
	@echo "  make bench-clean      - Delete the benchmark graphs and volumes"
	@echo "  make test-cov-map     - Run all suites with JUnit files and per-test coverage contexts"
	@echo "  make dev-services-up  - Start local Neo4j, FalkorDB and Weaviate for integration tests"
	@echo "  make dev-services-down - Stop and remove local backend services and their data"
	@echo "  make cov-report       - Generate coverage reports (xml, html)"
	@echo "  make cov              - Run tests and generate coverage reports"
	@echo "  make lint-typing      - Type check with ty"
	@echo "  make lint-style       - Lint with ruff (check only)"
	@echo "  make lint-fmt         - Format code and lint with auto-fixes"
	@echo "  make lint-check       - Check formatting and lint without modifying files"
	@echo "  make lint-typos       - Check for typos"
	@echo "  make lint-actions     - Audit GitHub Actions workflows with zizmor"
	@echo "  make lint-all         - Run formatting, linting, and type checking"
	@echo "  make security-bandit  - Run Bandit security scan"
	@echo "  make security-audit   - Audit the locked dependencies with uv audit"
	@echo "  make security         - Run all security scans"
	@echo "  make build            - Build sdist and wheel into dist/"
	@echo "  make wheel-test       - Install the built wheel in a clean env and import it"
	@echo "  make docs-api         - Regenerate the per-object API pages in docs/docs/api/ from docstrings"
	@echo "  make changelog        - Rebuild CHANGELOG.md from the git history"
	@echo "  make docs-install     - Install the Docusaurus site's npm dependencies"
	@echo "  make docs-dev         - Run the Docusaurus dev server"
	@echo "  make docs-build       - Regenerate the API reference and build the docs site"
	@echo "  make docs-version     - Freeze the docs of the version in pyproject.toml (run when bumping the version)"
	@echo "  make docs-test        - Run the Python code blocks in the docs"
	@echo "  make clean            - Clean build artifacts and cache"
	@echo "  make sync-docs-pins   - Sync docs-api hook pins from uv.lock"

baml-gen:
	uv run baml-cli generate --from agrag/llm/baml_src

sync:
	uv sync --locked --all-groups --all-extras

sync-docs-pins:
	uv run python .github/scripts/update_precommit_docs_pins.py

COV_ARGS ?=
COV_MAP_DIR ?= reports
# Each graph case starts its own store on first use. Worker counts bound the
# number of containers started at the same time.
AGRAG_TEST_BACKENDS ?= neo4j
export AGRAG_TEST_BACKENDS

test:
	uv run --no-sync python .github/scripts/run_unit_tests.py \
		--cov=agrag \
		--cov-report=term-missing \
		--cov-report=xml \
		--junitxml=pytest-results.xml

# Run every integration suite by default. Set SHARD=N/M to run one partition
# of a named suite, for example SUITE=neo4j-graphdb SHARD=1/3.
SUITE ?= integration
SHARD_ARGS = $(if $(SHARD),--shard $(SHARD),)

test-integration:
	uv run --no-sync python .github/scripts/test_suites.py $(SUITE_ARGS) $(SHARD_ARGS) $(SUITE) -- $(COV_ARGS)

test-isolation:
	uv run --no-sync python .github/scripts/test_suites.py neo4j-store-isolation -- $(COV_ARGS)

test-e2e:
	uv run --no-sync python .github/scripts/test_suites.py $(SUITE_ARGS) e2e -- $(COV_ARGS)

# Runs every suite in the safe order with one coverage data file, a JUnit file per
# suite, and per-test coverage contexts. The JSON report maps each line to the
# tests that ran it. The JUnit files record the outcome of each test.
test-cov-map:
	mkdir -p $(COV_MAP_DIR)
	rm -f $(COV_MAP_DIR)/.coverage
	COVERAGE_FILE=$(COV_MAP_DIR)/.coverage $(MAKE) test-cov-map-suites COV_ARGS="--cov=agrag --cov-append --cov-context=test"
	COVERAGE_FILE=$(COV_MAP_DIR)/.coverage uv run coverage json --show-contexts -o $(COV_MAP_DIR)/coverage-contexts.json

test-cov-map-suites:
	uv run --no-sync python .github/scripts/run_unit_tests.py -o "addopts=--strict-markers --strict-config --disable-socket --allow-unix-socket -ra -n auto --dist loadscope" $(COV_ARGS) --junitxml=$(COV_MAP_DIR)/junit-unit.xml
	$(MAKE) test-integration SUITE=integration COV_ARGS="$(COV_ARGS)" SUITE_ARGS="--junit-dir $(COV_MAP_DIR)"
	$(MAKE) test-e2e COV_ARGS="$(COV_ARGS)" SUITE_ARGS="--junit-dir $(COV_MAP_DIR)"

test-all: test
	$(MAKE) test-integration SUITE=integration
	$(MAKE) test-e2e

# Benchmark runs are manual, cost real model calls, and never run in CI. See
# benchmarks/README.md.
MODE ?= lite
FIXTURE ?= benchmarks/fixtures/extraction/kpi_edgar
EXTRACTOR ?= llm
PLANTED_FIXTURE ?= benchmarks/fixtures/planted_error/financial
REPEATS ?= 1

bench-lite:
	uv run python -m benchmarks run $(DOMAIN) --mode lite

bench:
	uv run python -m benchmarks run $(DOMAIN) --mode full

bench-dry:
	uv run python -m benchmarks dry-run $(DOMAIN) --mode $(MODE)

bench-extraction:
	uv run python -m benchmarks extraction $(FIXTURE) --extractor $(EXTRACTOR)

bench-planted:
	uv run python -m benchmarks planted-error $(PLANTED_FIXTURE) --repeats $(REPEATS)

bench-clean:
	uv run python -m benchmarks clean

dev-services-up:
	docker compose -f docker/docker-compose.ci.yml up -d --wait --wait-timeout 420

dev-services-down:
	docker compose -f docker/docker-compose.ci.yml down -v

cov-report:
	uv run coverage html

cov: test cov-report

lint-typing:
	uv run ty check agrag/ benchmarks/ examples/ tests/ docs/conftest.py .github/scripts/

lint-style:
	uv run ruff check .

lint-fmt:
	uv run ruff format .
	uv run ruff check --fix --unsafe-fixes .

lint-check:
	uv run ruff format --check .
	uv run ruff check .

lint-typos:
	uv run typos

lint-actions:
	uvx zizmor .github/workflows/

lint-all: lint-fmt lint-typing lint-typos lint-actions

security-bandit:
	uv run bandit -c pyproject.toml -r agrag/ --severity-level high --confidence-level high

security-audit:
	uv audit --preview-features audit-command

security: security-bandit security-audit

build:
	rm -rf dist
	uv build

wheel-test: build
	rm -rf .wheelenv
	uv venv .wheelenv
	uv pip install --python .wheelenv/bin/python dist/*.whl
	cd /tmp && "$(CURDIR)/.wheelenv/bin/python" -c "import agrag, agrag.agents, agrag.chunking, agrag.common.data_models, agrag.embedding, agrag.graphdb, agrag.ingestion, agrag.loaders, agrag.retrieval; print(agrag.__version__)"

clean:
	rm -rf .coverage coverage.xml htmlcov dist build .wheelenv *.egg-info pytest-results.xml pytest-integration-results*.xml
	find . -type d -name __pycache__ -exec rm -rf {} +
	find . -type d -name .pytest_cache -exec rm -rf {} +
	find . -type d -name .ruff_cache -exec rm -rf {} +
	find . -type d -name .ty_cache -exec rm -rf {} +

# Overridable so the pre-commit hook can use its isolated docs environment.
DOCS_GRIPPE2MD ?= uv run --group docs griffe2md
DOCS_PYTHON ?= uv run python
# Community APIs live in agrag.ingestion.community, not agrag.communities.
DOCS_API_PKGS ?= agents chunking common embedding eval graphdb ingestion loaders observability retrieval candidates evidence history decisions schema vectordb

docs-api:
	mkdir -p docs/docs/api
	for f in docs/docs/api/*; do [ "$$f" = docs/docs/api/index.md ] || rm -rf "$$f"; done
	i=2; for p in $(DOCS_API_PKGS); do \
	  { printf '%s\n' '---' "title: agrag.$$p" "sidebar_position: $$i" '---' ''; \
	    PYTHONPATH=. $(DOCS_GRIPPE2MD) agrag.$$p -f; } > docs/docs/api/$$p.md.tmp \
	    && mv docs/docs/api/$$p.md.tmp docs/docs/api/$$p.md || exit 1; \
	  i=$$((i+1)); done
	$(DOCS_PYTHON) .github/scripts/docs_api_links.py docs/docs/api

changelog:
	@# git-cliff groups commits into releases by tag, so a shallow or tagless clone gives a wrong file.
	@test "$$(git rev-parse --is-shallow-repository)" = false && git describe --tags --abbrev=0 >/dev/null 2>&1 \
	  || { echo "Fetch the full history and tags first: git fetch --unshallow --tags"; exit 1; }
	uvx git-cliff@2.14.2 --output CHANGELOG.md
	@# git-cliff ends the file with a blank line, which the end-of-file hook removes.
	@printf '%s\n' "$$(cat CHANGELOG.md)" > CHANGELOG.md.tmp && mv CHANGELOG.md.tmp CHANGELOG.md

docs-install:
	cd docs && npm ci

docs-dev: docs-api
	cd docs && npm start

# Absolute links like /guides/x always open the latest version. Relative file links stay in the version.
docs-lint-links:
	@grep -rEn --include='*.md' --include='*.mdx' '(\]\(|href=")/[A-Za-z0-9]' docs/docs --exclude-dir=api; \
	status=$$?; \
	if [ $$status -eq 0 ]; then echo "Link to docs pages with relative file paths such as ../concepts/chunking.mdx."; exit 1; fi; \
	if [ $$status -ne 1 ]; then exit $$status; fi

# The version of the package. The docs version of a release has the same name.
DOCS_VERSION = $(shell $(DOCS_PYTHON) -c "import tomllib; print(tomllib.load(open('pyproject.toml', 'rb'))['project']['version'])")

# A pull request that raises the version in pyproject.toml must also freeze its docs.
docs-check-version:
	@grep -qF '"$(DOCS_VERSION)"' docs/versions.json \
	  || { echo "docs/versions.json has no $(DOCS_VERSION). Run 'make docs-version' in the pull request that bumps the version."; exit 1; }

# Freeze the docs of the version in pyproject.toml. Run it in the pull request that raises the
# version, before the release is tagged. Then commit docs/versioned_docs, docs/versioned_sidebars
# and docs/versions.json.
docs-version: docs-api
	cd docs && npx docusaurus docs:version $(DOCS_VERSION)

docs-build: docs-api docs-lint-links docs-check-version
	cd docs && { npm run build > build.log 2>&1; status=$$?; cat build.log; exit $$status; }
	@# Docusaurus reports many problems as warnings and still exits with success.
	@sed -E 's/\x1B\[[0-9;]*m//g' docs/build.log | grep -q '^\[SUCCESS\]' \
	  && ! sed -E 's/\x1B\[[0-9;]*m//g' docs/build.log | grep -qE '^\[(WARNING|ERROR)\]' \
	  || { echo "The docs build did not finish cleanly. Read docs/build.log."; exit 1; }

# The docs tests need a Neo4j reachable through NEO4J_* (see docker/docker-compose.ci.yml).
# Some blocks empty that database. They run only when DOCS_TEST_ALLOW_NEO4J_RESET=1,
# so point NEO4J_URI at a throwaway database before you set it.
# The generated API pages hold docstring examples that are not self-contained, so they never run.
#
# CI runs the pages in three shards, each on its own runner with its own Neo4j and
# Set DOCS_SHARD=1, 2 or 3 to run one shard. Shards hold whole pages, because
# blocks of one page run in file order and can read what an earlier block wrote.
# Shards 1 and 2 list their pages. Shard 3 runs both docs folders except those pages,
# so a new page always runs somewhere. The lists balance measured run time (about 45
# seconds each) and spread the pages that need an LLM key.
DOCS_SHARD_1 := docs/docs/guides/ingest-documents.mdx \
	docs/docs/guides/update-and-delete-documents.mdx \
	docs/docs/guides/retrieve-and-answer.mdx
DOCS_SHARD_2 := docs/docs/guides/configure-chunking.mdx \
	docs/docs/guides/configure-storage-backends.mdx \
	docs/docs/get-started/quickstart.mdx
DOCS_SHARD_3 := docs/docs/get-started docs/docs/guides \
	$(addprefix --ignore=,$(DOCS_SHARD_1) $(DOCS_SHARD_2))
DOCS_TEST_PATHS ?= $(if $(DOCS_SHARD),$(DOCS_SHARD_$(DOCS_SHARD)),docs/docs/get-started docs/docs/guides)

docs-test: export PYTHONPATH := $(CURDIR)$(if $(PYTHONPATH),:$(PYTHONPATH))
docs-test:
	@test -n "$(strip $(DOCS_TEST_PATHS))" || { echo "No docs pages selected. DOCS_SHARD must be 1, 2 or 3."; exit 1; }
	DEEPEVAL_DISABLE_DOTENV=1 PYTHON_DOTENV_DISABLED=1 uv run --group docs pytest --markdown-docs $(DOCS_TEST_PATHS) \
		--ignore=docs/docs/api -p no:deepeval -p no:cacheprovider -o addopts="" --forked -q -rs
