"""Run unit tests without inherited model credentials or dotenv loading."""

import os
import sys


prefixes = (
    "OPENAI_",
    "ANTHROPIC_",
    "AZURE_OPENAI_",
    "GEMINI_",
    "LLM_",
    "AGENT_LLM_",
    "EXTRACTION_LLM_",
    "EVAL_JUDGE_",
)
env = {
    key: value
    for key, value in os.environ.items()
    if not key.startswith(prefixes) and key != "GOOGLE_API_KEY"
}
env["DEEPEVAL_DISABLE_DOTENV"] = "1"
env["PYTHON_DOTENV_DISABLED"] = "1"
os.execvpe(
    sys.executable,
    [sys.executable, "-m", "pytest", "-p", "no:deepeval", "tests/unit", *sys.argv[1:]],
    env,
)
