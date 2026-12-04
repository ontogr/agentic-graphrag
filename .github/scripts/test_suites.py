"""List and run the integration suites used by CI."""

import argparse
import json
import os
import shlex
import subprocess
import sys
from pathlib import Path


INVENTORY = Path(__file__).with_name("test_suites.json")


def main() -> None:
    """Run a named suite or print the CI matrix."""
    parser = argparse.ArgumentParser()
    parser.add_argument("suite", nargs="?", help="Suite ID, or 'all'")
    parser.add_argument("--matrix", choices=("integration", "e2e", "pr"))
    parser.add_argument("--junit-dir", type=Path)
    parser.add_argument("pytest_args", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    if args.pytest_args[:1] == ["--"]:
        args.pytest_args.pop(0)
    inventory = json.loads(INVENTORY.read_text())
    if args.matrix:
        group = inventory[args.matrix]
        ids = [suite["id"] for suite in group]
        if not ids or len(ids) != len(set(ids)):
            parser.error(f"Empty or duplicate suite IDs in {args.matrix}")
        print(
            json.dumps(
                {
                    "include": [
                        {
                            key: suite[key]
                            for key in ("id", "backend", "services", "timeout")
                        }
                        for suite in group
                    ]
                }
            )
        )
        return
    suites = [suite for group in inventory.values() for suite in group]
    if not args.suite:
        for suite in suites:
            print(suite["id"])
        return
    selected = (
        inventory[args.suite]
        if args.suite in inventory
        else [
            suite
            for suite in suites
            if (args.suite == "all" and not suite["id"].startswith("pr-"))
            or args.suite == suite["id"]
        ]
    )
    if not selected:
        parser.error(f"Unknown suite: {args.suite}")
    for suite in selected:
        env = os.environ.copy()
        prefixes = (
            "LLM_",
            "AGENT_LLM_",
            "EXTRACTION_LLM_",
            "EVAL_JUDGE_",
            "OPENAI_",
            "ANTHROPIC_",
            "AZURE_OPENAI_",
            "GEMINI_",
        )
        env = {key: value for key, value in env.items() if not key.startswith(prefixes)}
        env.pop("GOOGLE_API_KEY", None)
        env["DEEPEVAL_DISABLE_DOTENV"] = "1"
        env["PYTHON_DOTENV_DISABLED"] = "1"
        if env.get("COVERAGE_FILE"):
            env["COVERAGE_FILE"] = str(Path(env["COVERAGE_FILE"]).resolve())
        env["AGRAG_TEST_BACKENDS"] = suite["backend"]
        if suite.get("reuse_neo4j"):
            env["AGRAG_TEST_REUSE_NEO4J"] = "1"
        else:
            env.pop("AGRAG_TEST_REUSE_NEO4J", None)
        env["AGRAG_TEST_VECTOR_STORES"] = suite.get("vector_store", "fake")
        defaults = {
            "QDRANT_URL": "http://localhost:7961",
            "QDRANT_COLLECTION_PREFIX": "ci_qdrant",
            "MILVUS_URI": "http://localhost:7971",
            "MILVUS_COLLECTION_PREFIX": "ci_milvus",
            "WEAVIATE_MODE": "custom",
            "WEAVIATE_URL": "http://localhost:8080",
            "WEAVIATE_GRPC_PORT": "50051",
            "WEAVIATE_API_KEY": "ci-weaviate-key",
            "WEAVIATE_COLLECTION_PREFIX": "ci_weaviate",
        }
        env = {**defaults, **env}
        command = [
            sys.executable,
            "-m",
            "pytest",
            "-p",
            "no:deepeval",
            *shlex.split(suite["paths"]),
            "-v",
            "-n",
            str(suite["workers"]),
            "--dist",
            suite["dist"],
            "-o",
            "addopts=--strict-markers --strict-config --disable-socket "
            "--allow-unix-socket -ra",
            *args.pytest_args,
        ]
        if args.junit_dir:
            args.junit_dir.mkdir(parents=True, exist_ok=True)
            command.append(f"--junitxml={args.junit_dir / (suite['id'] + '.xml')}")
        print(f"Running {suite['id']}", flush=True)
        result = subprocess.run(command, env=env, check=False)
        if result.returncode:
            sys.exit(result.returncode)


if __name__ == "__main__":
    main()
