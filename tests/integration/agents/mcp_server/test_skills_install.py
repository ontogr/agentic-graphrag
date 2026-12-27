"""Integration tests for installing the packaged skills into a project.

The command writes into both client folders and keeps files the user changed.
Every expected byte comes from the skill files on disk, not from the installer.
"""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

import agrag.mcp_server
from agrag.mcp_server.install_skills import INSTALL_TARGETS, RECORD_FILE, install_skills


_SKILLS = Path(agrag.mcp_server.__file__).parent / "skills"
_REPO = Path(agrag.mcp_server.__file__).parents[2]


def _packaged_files() -> dict[str, bytes]:
    """Return every shipped skill file by its destination-relative name."""
    return {
        f"{folder.name}/{path.relative_to(folder).as_posix()}": path.read_bytes()
        for folder in _SKILLS.iterdir()
        if folder.is_dir()
        for path in folder.rglob("*")
        if path.is_file()
    }


class TestInstallSkills:
    """The installer copies skills and preserves edits across repeated runs."""

    def test_writes_every_skill_into_both_folders(self, tmp_path: Path) -> None:
        """Every packaged file reaches both client folders with its bytes."""
        project = tmp_path / "project"
        changes = install_skills(project)

        packaged = _packaged_files()
        assert len(changes) == len(packaged) * len(INSTALL_TARGETS)
        for relative_path, file_bytes in packaged.items():
            for target in INSTALL_TARGETS:
                assert (project / target / relative_path).read_bytes() == file_bytes

    def test_second_run_reports_every_file_unchanged(self, tmp_path: Path) -> None:
        """A repeat install leaves every file alone."""
        project = tmp_path / "project"
        install_skills(project)

        changes = install_skills(project)

        assert changes
        assert {change.action for change in changes} == {"unchanged"}

    def test_user_edit_is_kept_and_reported(self, tmp_path: Path) -> None:
        """An edited packaged file stays as the user left it."""
        project = tmp_path / "project"
        install_skills(project)
        edited = project / ".claude" / "skills" / "agrag-mcp" / "SKILL.md"
        edited.write_text("my own instructions\n", encoding="utf-8")

        changes = install_skills(project)

        assert edited.read_text(encoding="utf-8") == "my own instructions\n"
        matching = [change for change in changes if change.path == edited]
        assert len(matching) == 1
        assert matching[0].action == "kept"

    def test_force_replaces_a_user_edit(self, tmp_path: Path) -> None:
        """Force overwrites an edited file with the packaged bytes."""
        project = tmp_path / "project"
        install_skills(project)
        edited = project / ".claude" / "skills" / "agrag-mcp" / "SKILL.md"
        edited.write_text("my own instructions\n", encoding="utf-8")

        changes = install_skills(project, force=True)

        assert edited.read_bytes() == (_SKILLS / "agrag-mcp" / "SKILL.md").read_bytes()
        matching = [change for change in changes if change.path == edited]
        assert len(matching) == 1
        assert matching[0].action == "replaced"

    def test_update_replaces_unedited_files_and_removes_old_ones(
        self, tmp_path: Path
    ) -> None:
        """A new source version updates untouched files and drops what is gone."""
        source = tmp_path / "source"
        skill = source / "agrag-mcp"
        references = skill / "references"
        references.mkdir(parents=True)
        (skill / "SKILL.md").write_text(
            "---\nname: agrag-mcp\ndescription: First version.\n---\n\nFirst.\n",
            encoding="utf-8",
        )
        (references / "old.md").write_text("Old note.\n", encoding="utf-8")
        retired = source / "agrag-retrieval"
        (retired / "references").mkdir(parents=True)
        (retired / "SKILL.md").write_text(
            "---\nname: agrag-retrieval\ndescription: Retired skill.\n---\n\nBody.\n",
            encoding="utf-8",
        )
        (retired / "references" / "x.md").write_text(
            "Retired note.\n", encoding="utf-8"
        )
        project = tmp_path / "project"
        install_skills(project, source_dir=source)
        edited = project / ".claude" / "skills" / "agrag-mcp" / "SKILL.md"
        edited.write_text("my own instructions\n", encoding="utf-8")
        retired_edited = project / ".claude" / "skills" / "agrag-retrieval" / "SKILL.md"
        retired_edited.write_text("my retired notes\n", encoding="utf-8")
        user_notes = project / ".claude" / "skills" / "my-notes" / "NOTES.md"
        user_notes.parent.mkdir(parents=True)
        user_notes.write_text("Not from agrag.\n", encoding="utf-8")

        (skill / "SKILL.md").write_text(
            "---\nname: agrag-mcp\ndescription: Second version.\n---\n\nSecond.\n",
            encoding="utf-8",
        )
        (references / "old.md").unlink()
        (references / "new.md").write_text("New note.\n", encoding="utf-8")
        shutil.rmtree(retired)
        changes = install_skills(project, source_dir=source)

        by_path = {change.path: change.action for change in changes}
        assert by_path[project / ".agents" / "skills" / "agrag-mcp" / "SKILL.md"] == (
            "updated"
        )
        assert by_path[edited] == "kept"
        assert (
            by_path[
                project / ".agents" / "skills" / "agrag-mcp" / "references" / "old.md"
            ]
            == "removed"
        )
        assert (
            project / ".agents" / "skills" / "agrag-mcp" / "references" / "new.md"
        ).read_text(encoding="utf-8") == "New note.\n"
        assert edited.read_text(encoding="utf-8") == "my own instructions\n"
        assert not (project / ".agents" / "skills" / "agrag-retrieval").exists()
        assert by_path[retired_edited] == "kept"
        assert retired_edited.read_text(encoding="utf-8") == "my retired notes\n"
        assert not (
            project / ".claude" / "skills" / "agrag-retrieval" / "references" / "x.md"
        ).exists()
        assert user_notes not in by_path
        assert user_notes.read_text(encoding="utf-8") == "Not from agrag.\n"

    def test_a_record_cannot_name_a_file_outside_the_skill_folder(
        self, tmp_path: Path
    ) -> None:
        """A crafted install record does not delete or report outside files."""
        project = tmp_path / "project"
        install_skills(project)
        record_path = project / ".claude" / "skills" / "agrag-mcp" / RECORD_FILE
        record: Any = json.loads(record_path.read_text(encoding="utf-8"))
        outside = project / "outside.txt"
        outside.write_text("leave me alone\n", encoding="utf-8")
        record["../../outside.txt"] = record["SKILL.md"]
        record_path.write_text(json.dumps(record), encoding="utf-8")

        changes = install_skills(project)

        assert outside.read_text(encoding="utf-8") == "leave me alone\n"
        assert outside not in [change.path for change in changes]

    def test_agents_folder_linked_to_claude_folder_removes_a_file_once(
        self, tmp_path: Path
    ) -> None:
        """Two client folders that share one directory install each file once."""
        source = tmp_path / "source"
        skill = source / "agrag-mcp"
        references = skill / "references"
        references.mkdir(parents=True)
        (skill / "SKILL.md").write_text(
            "---\nname: agrag-mcp\ndescription: Skill.\n---\n\nBody.\n",
            encoding="utf-8",
        )
        (references / "old.md").write_text("Old note.\n", encoding="utf-8")
        project = tmp_path / "project"
        shared = project / ".claude" / "skills"
        shared.mkdir(parents=True)
        (project / ".agents").mkdir()
        (project / ".agents" / "skills").symlink_to(shared, target_is_directory=True)
        install_skills(project, source_dir=source)
        (references / "old.md").unlink()

        changes = install_skills(project, source_dir=source)

        assert not (shared / "agrag-mcp" / "references" / "old.md").exists()
        removed = [change for change in changes if change.action == "removed"]
        assert [change.path.name for change in removed] == ["old.md"]

    @pytest.mark.parametrize("victim_is_packaged", [False, True])
    def test_a_symlinked_record_cannot_overwrite_its_target(
        self, tmp_path: Path, victim_is_packaged: bool
    ) -> None:
        """A symlinked install record is refused before any file is written."""
        source = tmp_path / "source"
        skill = source / "agrag-mcp"
        skill.mkdir(parents=True)
        (skill / "SKILL.md").write_text(
            "---\nname: agrag-mcp\n---\n\nBody.\n", encoding="utf-8"
        )
        project = tmp_path / "project"
        destination = project / ".claude" / "skills" / "agrag-mcp"
        destination.mkdir(parents=True)
        if victim_is_packaged:
            victim = destination / "SKILL.md"
        else:
            victim = tmp_path / "outside.txt"
        victim.write_text("leave me alone\n", encoding="utf-8")
        (destination / RECORD_FILE).symlink_to(victim)

        with pytest.raises(ValueError, match="record path"):
            install_skills(project, source_dir=source)

        assert victim.read_text(encoding="utf-8") == "leave me alone\n"
        assert not (project / ".agents" / "skills").exists()

    @pytest.mark.parametrize(
        "linked", [".claude", ".claude/skills", ".agents", ".agents/skills"]
    )
    def test_a_symlinked_client_folder_cannot_redirect_the_install(
        self, tmp_path: Path, linked: str
    ) -> None:
        """A client folder linked outside the project is refused before any write."""
        project = tmp_path / "project"
        project.mkdir()
        outside = tmp_path / "outside"
        outside.mkdir()
        link = project / linked
        link.parent.mkdir(parents=True, exist_ok=True)
        link.symlink_to(outside, target_is_directory=True)

        with pytest.raises(ValueError, match="escapes"):
            install_skills(project)

        assert list(outside.iterdir()) == []

    def test_an_unsafe_packaged_path_prevents_every_write(self, tmp_path: Path) -> None:
        """An escaping file in one skill stops all writes, including earlier skills."""
        source = tmp_path / "source"
        first = source / "agrag-mcp"
        first.mkdir(parents=True)
        (first / "SKILL.md").write_text(
            "---\nname: agrag-mcp\ndescription: First skill.\n---\n\nBody.\n",
            encoding="utf-8",
        )
        second = source / "agrag-review"
        second.mkdir()
        (second / "SKILL.md").write_text(
            "---\nname: agrag-review\ndescription: Second skill.\n---\n\nBody.\n",
            encoding="utf-8",
        )
        outside = tmp_path / "outside.md"
        outside.write_text("outside\n", encoding="utf-8")
        (second / "leak.md").symlink_to(outside)
        project = tmp_path / "project"

        with pytest.raises(ValueError, match="escapes"):
            install_skills(project, source_dir=source)

        assert not (project / ".claude" / "skills").exists()
        assert not (project / ".agents" / "skills").exists()
        assert outside.read_text(encoding="utf-8") == "outside\n"

    def test_a_record_cannot_name_its_own_manifest(self, tmp_path: Path) -> None:
        """A record entry for the manifest never selects it for removal."""
        project = tmp_path / "project"
        install_skills(project)
        record_path = project / ".claude" / "skills" / "agrag-mcp" / RECORD_FILE
        record: dict[str, Any] = json.loads(record_path.read_text(encoding="utf-8"))
        record[RECORD_FILE] = record["SKILL.md"]
        record_path.write_text(json.dumps(record), encoding="utf-8")

        changes = install_skills(project)

        assert record_path.is_file()
        assert record_path not in [change.path for change in changes]

    def test_install_does_not_import_mcp(self, tmp_path: Path) -> None:
        """The install path runs without importing the MCP server SDK."""
        project = tmp_path / "project"
        code = (
            "import sys; sys.modules['mcp'] = None; "
            "from agrag.mcp_server.__main__ import main; "
            "sys.argv = ['agrag-mcp', 'install-skills', "
            f"'--project-dir', {str(project)!r}]; "
            "main()"
        )
        environment = {
            **os.environ,
            "PYTHONPATH": str(_REPO),
            "MCP_SCOPE_DOCUMENT_KEYS": "*",
        }

        result = subprocess.run(
            [sys.executable, "-c", code],
            cwd=os.getcwd(),
            env=environment,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )

        assert result.returncode == 0, result.stderr
        assert (project / ".claude" / "skills" / "agrag-mcp" / "SKILL.md").is_file()
