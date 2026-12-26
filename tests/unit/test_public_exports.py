"""Verify package imports while optional dependencies are unavailable.

One subprocess imports each entry with no ``agrag`` module loaded, so a circular
import between subpackages fails here instead of depending on which module a caller
imports first. Third-party modules stay loaded between entries, which spares each one
from importing the model and LLM client libraries again.
Optional dependencies are blocked with an import hook that raises
``ModuleNotFoundError``, which is what a base install without extras does.
The lazy agent builder is tested separately because it requires an optional extra.
"""

import json
import subprocess
import sys
import textwrap

import pytest


PACKAGES = [
    "agrag.agents",
    "agrag.chunking",
    "agrag.common.data_models",
    "agrag.embedding",
    "agrag.graphdb",
    "agrag.ingestion",
    "agrag.loaders",
    "agrag.retrieval",
    "agrag.schema",
    "agrag.schema.formats",
    "agrag.vectordb",
]

OPTIONAL_MODULES = [
    # baml-py is a base dependency, so a base install always has it.
    "deepagents",
    "deepeval",
    "docling",
    "fastembed",
    "gliner2",
    "graspologic_native",
    "langchain",
    "langchain_core",
    "langchain_openai",
    "langgraph",
    "neo4j",
    "openinference.instrumentation",
    "rdflib",
    "sentence_transformers",
]

OPTIONAL_EXPORTS = {
    "agrag.agents": {"build_agent"},
}

# Modules without ``__all__`` that must still import before anything else in agrag.
MODULES = ["agrag.common.schema_fingerprint"]

_CHECK = textwrap.dedent(
    """
    import importlib
    import importlib.abc
    import json
    import sys
    import traceback

    BLOCKED = {blocked!r}
    OPTIONAL_EXPORTS = {optional_exports!r}


    class BlockOptional(importlib.abc.MetaPathFinder):
        def find_spec(self, fullname, path, target=None):
            for name in BLOCKED:
                if fullname == name or fullname.startswith(name + "."):
                    message = f"No module named {{fullname!r}}"
                    raise ModuleNotFoundError(message, name=fullname)
            return None


    def import_first(name):
        for loaded in list(sys.modules):
            if loaded == "agrag" or loaded.startswith("agrag."):
                del sys.modules[loaded]
        return importlib.import_module(name)


    def check_exports(package):
        module = import_first(package)
        names = getattr(module, "__all__", None)
        assert names, f"{{package}} defines no __all__"
        optional = OPTIONAL_EXPORTS.get(package, set())
        missing = [n for n in names if n not in optional and not hasattr(module, n)]
        assert not missing, f"names in __all__ that do not resolve: {{missing}}"


    def check_builder():
        import_first("agrag.agents")
        try:
            from agrag.agents import build_agent
        except ModuleNotFoundError as error:
            assert error.name in BLOCKED, error.name
        else:
            raise AssertionError("builder imported without the agents extra")


    def outcome(check, *args):
        try:
            check(*args)
        except BaseException:
            return traceback.format_exc()[-2000:]
        return ""


    sys.meta_path.insert(0, BlockOptional())
    results = {{name: outcome(check_exports, name) for name in {packages!r}}}
    results.update({{name: outcome(import_first, name) for name in {modules!r}}})
    results["build_agent"] = outcome(check_builder)
    print(json.dumps(results))
    """
)


@pytest.fixture(scope="module")
def failures() -> dict[str, str]:
    """Return the traceback of each check, or an empty string when it passed."""
    script = _CHECK.format(
        blocked=OPTIONAL_MODULES,
        optional_exports=OPTIONAL_EXPORTS,
        packages=PACKAGES,
        modules=MODULES,
    )
    result = subprocess.run(
        [sys.executable, "-c", script], capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stderr[-2000:]
    return json.loads(result.stdout.splitlines()[-1])


@pytest.mark.parametrize("package", PACKAGES)
def test_every_required_export_resolves_on_a_base_install(
    failures: dict[str, str], package: str
) -> None:
    """Every non-optional name in ``__all__`` resolves with the extras missing."""
    assert failures[package] == ""


@pytest.mark.parametrize("module", MODULES)
def test_module_imports_first(failures: dict[str, str], module: str) -> None:
    """The module imports without any other ``agrag`` package imported before it."""
    assert failures[module] == ""


def test_the_agent_builder_needs_the_agents_extra(failures: dict[str, str]) -> None:
    """The lazy package-level builder import requires the optional extra."""
    assert failures["build_agent"] == ""
