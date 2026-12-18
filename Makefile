.DEFAULT_GOAL := test

.PHONY: test-unit test-cov test-ingestion test-retrieval bench-lite bench bench-dry bench-clean bench-extraction test-cov-map test-cov-map-suites sync sync-docs-pins baml-gen lint-actions test test-changed test-resolution test-integration test-isolation test-e2e test-all dev-services-up dev-services-down cov-report cov lint-typing lint-style lint-fmt lint-check lint-typos lint-all security-bandit security-audit security build wheel-test clean help changelog docs-api docs-install docs-dev docs-build docs-lint-links docs-check-version docs-version docs-test

export UV_LOCKED = 1

help:
	@echo "Available make targets:"
	@echo "  make sync             - Sync project and install dependencies"
	@echo "  make test             - Run the fast local checks (also plain make)"
	@echo "  make test-changed     - Run the fast checks plus tests for files changed since BASE (default origin/main)"
	@echo "  make test-unit        - Run all unit tests without coverage"
	@echo "  make test-cov         - Run all unit tests with coverage (used by CI)"
	@echo "  make test-resolution  - Run focused resolution tests on Relate (AGRAG_TEST_BACKENDS=neo4j for Neo4j)"
	@echo "  make test-ingestion   - Run ingestion tests on Relate"
	@echo "  make test-retrieval   - Run retrieval and evidence tests on Relate"
	@echo "  make test-integration - Run the Relate integration suite (SUITE=integration for all backends)"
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
	@echo "  make cov              - Run all unit tests and generate coverage reports"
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

test-resolution: AGRAG_TEST_BACKENDS = relate
test-resolution:
	AGRAG_TEST_REUSE_NEO4J=1 uv run --no-sync pytest -n 0 \
		tests/unit/ingestion/resolve tests/unit/ingestion/test_resolved_entities.py \
		tests/unit/ingestion/test_resolved_embeddings.py \
		tests/integration/ingestion/test_resolution_questions.py

# The fast local set: resolution, merge, storage, retrieval, evidence and schema
# unit tests, and one Relate scenario for each main write and read path.
FAST_TESTS = \
	tests/unit/ingestion/resolve \
	tests/unit/ingestion/test_merge.py \
	tests/unit/ingestion/test_storage.py \
	tests/unit/retrieval/methods \
	tests/unit/evidence \
	tests/unit/schema/test_canonical.py \
	tests/unit/chunking/test_edge_orders.py \
	tests/integration/e2e/test_document_lifecycle_e2e.py::TestDocumentLifecycleE2E::test_add_update_delete_keeps_retrieval_current \
	tests/integration/e2e/test_document_lifecycle_e2e.py::TestDocumentLifecycleE2E::test_open_rolls_back_pending_job_before_commit \
	tests/integration/ingestion/test_resolution_questions.py::TestResolutionQuestions::test_third_form_after_none_is_asked_and_can_match \
	tests/integration/retrieval/evidence/test_citations.py::TestCitationVerdicts::test_wider_range_than_a_fetched_span_is_not_fetched \
	tests/integration/graphdb/test_store_contract.py::TestStoreContract::test_a_failing_transaction_rolls_back_on_transactional_backends \
	tests/integration/graphdb/test_store_contract.py::TestStoreContract::test_vector_search_returns_closest_first_on_one_scale

test: AGRAG_TEST_BACKENDS = relate
test:
	uv run --no-sync pytest -n 0 $(FAST_TESTS)

# The fast set plus the tests for what differs from BASE. Tests mirror the package,
# so a change in agrag/<name>/ runs tests/unit/<name>. A change that does not map to
# one folder runs every unit test.
BASE ?= origin/main

test-changed: AGRAG_TEST_BACKENDS = relate
test-changed:
	@changed=$$(git diff --name-only $(BASE)...HEAD && git diff --name-only HEAD && git ls-files --others --exclude-standard) || exit 1; \
	paths="$(FAST_TESTS)"; sel=; whole=; \
	for f in $$(echo "$$changed" | sort -u); do \
	  case $$f in \
	    tests/*/test_*.py) [ -f "$$f" ] && sel="$$sel $$f" ;; \
	    agrag/common/*|pyproject.toml|uv.lock|tests/conftest.py|tests/unit/*|.github/scripts/*) whole=1 ;; \
	    agrag/*/*) p=$${f#agrag/}; p=$${p%%/*}; if [ -d tests/unit/$$p ]; then sel="$$sel tests/unit/$$p"; else whole=1; fi ;; \
	    agrag/*) whole=1 ;; \
	  esac; \
	done; \
	if [ -n "$$whole" ]; then paths="$$paths tests/unit"; jobs=4; else paths="$$paths $$sel"; jobs=0; fi; \
	echo uv run --no-sync pytest -n $$jobs $$paths; \
	uv run --no-sync pytest -n $$jobs $$paths

test-unit:
	uv run --no-sync python .github/scripts/run_unit_tests.py

test-cov:
	uv run --no-sync python .github/scripts/run_unit_tests.py \
		--cov=agrag \
		--cov-report=term-missing \
		--cov-report=xml \
		--junitxml=pytest-results.xml

test-ingestion test-retrieval: AGRAG_TEST_BACKENDS = relate
test-ingestion:
	uv run --no-sync pytest -n 4 tests/unit/ingestion tests/integration/ingestion

test-retrieval:
	uv run --no-sync pytest -n 4 tests/unit/retrieval tests/unit/evidence tests/integration/retrieval

# The default suite needs no Docker. SUITE=integration runs every suite. Set
# SHARD=N/M to run one partition of a named suite, for example
# SUITE=neo4j-graphdb SHARD=1/3.
SUITE ?= relate-graphdb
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

test-all: test-unit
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

cov: test-cov cov-report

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
DOCS_API_PKGS ?= agents chunking common embedding eval graphdb ingestion loaders observability retrieval evidence history decisions schema vectordb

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
# Pages run whole and in file order, because a block can read what an earlier one wrote.
DOCS_TEST_PATHS ?= docs/docs/get-started docs/docs/guides

docs-test: export PYTHONPATH := $(CURDIR)$(if $(PYTHONPATH),:$(PYTHONPATH))
docs-test:
	DEEPEVAL_DISABLE_DOTENV=1 PYTHON_DOTENV_DISABLED=1 uv run --group docs pytest --markdown-docs $(DOCS_TEST_PATHS) \
		--ignore=docs/docs/api -p no:deepeval -p no:cacheprovider -o addopts="" --forked -q -rs
