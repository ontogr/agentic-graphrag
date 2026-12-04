"""Exercise duration-based sharding through pytest and its JUnit report."""

import json
import os
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path


def test_shards_use_class_durations_without_losing_tests(tmp_path: Path) -> None:
    """A slow class gets its own shard and faster classes share the other."""
    scripts = Path(__file__).parents[2] / ".github" / "scripts"
    for script in ("pytest_shards.py", "shard_plan.py"):
        shutil.copyfile(scripts / script, tmp_path / script)
    (tmp_path / "test_sample.py").write_text(
        "\n".join(
            f"class Test{name}:\n    def test_{name.lower()}(self): pass\n"
            for name in ("Fast", "Medium", "Slow")
        ),
        encoding="utf-8",
    )
    (tmp_path / "test_durations.json").write_text(
        json.dumps(
            {
                "suites": {
                    "sample": {
                        "classes": {
                            "test_sample.TestFast": {"seconds": 10, "tests": 1},
                            "test_sample.TestMedium": {"seconds": 30, "tests": 1},
                            "test_sample.TestSlow": {"seconds": 40, "tests": 1},
                        }
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    env = {
        **os.environ,
        "PYTEST_ADDOPTS": "",
        "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
        "AGRAG_TEST_SUITE_ID": "sample",
    }
    results = []
    for shard in range(2):
        report = tmp_path / f"shard-{shard}.xml"
        subprocess.run(
            [
                sys.executable,
                "-m",
                "pytest",
                "-p",
                "pytest_shards",
                "test_sample.py",
                f"--junitxml={report}",
            ],
            cwd=tmp_path,
            env={**env, "AGRAG_TEST_SHARD": f"sample:{shard}/2"},
            check=True,
            capture_output=True,
            text=True,
        )
        results.append(
            sorted(case.attrib["name"] for case in ET.parse(report).iter("testcase"))
        )

    assert results == [["test_slow"], ["test_fast", "test_medium"]]
