"""Install the packaged skills into client folders in a project.

An install writes to both folders and records the digest it wrote. A later run
updates a file only when its bytes still match the record. Files the user
changed are kept unless ``--force`` is given.
"""

import argparse
import hashlib
import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from agrag.mcp_server.packaged_skills import SKILLS_ROOT


INSTALL_TARGETS: tuple[str, ...] = (".claude/skills", ".agents/skills")
RECORD_FILE = ".agrag-skill.json"

_FileAction = Literal["created", "updated", "unchanged", "kept", "replaced", "removed"]


@dataclass(frozen=True)
class SkillFileChange:
    """One file action reported by an install.

    Attributes:
        path: Destination path of the file.
        action: What the install did with the file.
    """

    path: Path
    action: _FileAction


def install_skills(
    project_dir: Path,
    *,
    source_dir: Path = SKILLS_ROOT,
    force: bool = False,
) -> list[SkillFileChange]:
    """Write the packaged skills into both client folders of a project.

    Every packaged, recorded and destination path is checked before any file is
    written or removed. A file that matches the packaged bytes is left alone. A
    file whose digest matches the install record is replaced when the package
    changes. Any other file is a user edit and is kept, unless ``force`` is set.
    Files named by a record but no longer packaged are removed when their bytes
    still match the record. A client folder may also hold a skill from an earlier
    release. A child folder that is not packaged, is not a symlink, and has a
    non-empty install record gets the same treatment, so its unedited files are
    removed. When no recorded file is left, its record and empty folders are
    removed. Folders without a record are never touched. Client folders that
    resolve to the same directory are installed once.

    Args:
        project_dir: Project that receives the skill folders.
        source_dir: Directory whose child folders hold the packaged skills.
        force: Replace files the user edited.

    Returns:
        One change per packaged file in each target folder, plus one per file
        named in a previous install record.

    Raises:
        ValueError: A client folder resolves outside the project, a packaged path,
            a recorded path or a destination resolves outside its skill folder, or
            the install record is a symlink.
    """
    roots: dict[Path, Path] = {}
    for target in INSTALL_TARGETS:
        roots.setdefault(_require_inside(project_dir, target), project_dir / target)
    plans: list[tuple[Path, _FileAction, bytes | None]] = []
    records: dict[Path, dict[str, str]] = {}
    packaged_names = {folder.name for folder in source_dir.iterdir() if folder.is_dir()}
    for root in roots.values():
        names = packaged_names | set(_recorded_skill_names(root, packaged_names))
        for name in sorted(names):
            target_plans, target_records = _plan_target(
                source_dir / name, root, force=force
            )
            plans.extend(target_plans)
            records.update(target_records)
    return _apply(plans, records)


def main(argv: list[str]) -> int:
    """Install skills from the command line and report every file action.

    Args:
        argv: Arguments including the ``install-skills`` command.

    Returns:
        Zero after a complete install. Edited files stay in place and a final
        line says how many were kept and that ``--force`` replaces them.
    """
    parser = argparse.ArgumentParser(prog="agrag-mcp")
    parser.add_argument("command", choices=("install-skills",))
    parser.add_argument("--project-dir", type=Path, default=Path.cwd())
    parser.add_argument("--force", action="store_true")
    arguments = parser.parse_args(argv)

    changes = install_skills(arguments.project_dir, force=arguments.force)
    for change in changes:
        print(f"{change.action}: {change.path}")
    kept = sum(change.action == "kept" for change in changes)
    print(f"{kept} edited files kept; use --force to replace them")
    return 0


def _plan_target(
    folder: Path, root: Path, *, force: bool
) -> tuple[list[tuple[Path, _FileAction, bytes | None]], dict[Path, dict[str, str]]]:
    """Validate one destination and plan its file actions without writing."""
    packaged = _packaged_files(folder)
    _require_inside(root, folder.name)
    destination = root / folder.name
    for relative in packaged:
        _require_inside(destination, relative)
    if (destination / RECORD_FILE).is_symlink():
        raise ValueError(f"skill record path is a symlink: {RECORD_FILE}")
    record_path = _require_inside(destination, RECORD_FILE)
    record = _read_record(record_path)
    for relative in record:
        _require_inside(destination, relative)
    written: dict[str, str] = {}
    plans: list[tuple[Path, _FileAction, bytes | None]] = []
    for relative, data in packaged.items():
        path = _require_inside(destination, relative)
        action, write, recorded = _plan_file(path, relative, data, record, force=force)
        plans.append((path, action, data if write else None))
        if recorded is not None:
            written[relative] = recorded
    for relative, digest in record.items():
        if relative in packaged or relative == RECORD_FILE:
            continue
        path = _require_inside(destination, relative)
        if not path.is_file():
            continue
        if _digest(path.read_bytes()) == digest:
            plans.append((path, "removed", None))
        else:
            plans.append((path, "kept", None))
            written[relative] = digest
    return plans, {record_path: written}


def _apply(
    plans: list[tuple[Path, _FileAction, bytes | None]],
    records: dict[Path, dict[str, str]],
) -> list[SkillFileChange]:
    """Apply validated file actions and write the updated records."""
    changes: list[SkillFileChange] = []
    for path, action, data in plans:
        if action == "removed":
            path.unlink()
        elif data is not None:
            _write(path, data)
        changes.append(SkillFileChange(path, action))
    for record_path, content in records.items():
        if not content:
            _forget_skill(record_path)
            continue
        record_path.parent.mkdir(parents=True, exist_ok=True)
        record_path.write_text(
            json.dumps(content, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
    return changes


def _forget_skill(record_path: Path) -> None:
    """Delete an install record that tracks no files, and its empty folders.

    A folder without a record is a user folder, so nothing happens to it.
    """
    if not record_path.is_file():
        return
    record_path.unlink()
    for directory, _, _ in os.walk(record_path.parent, topdown=False):
        if not any(Path(directory).iterdir()):
            Path(directory).rmdir()


def _plan_file(
    path: Path,
    relative: str,
    data: bytes,
    record: dict[str, str],
    *,
    force: bool,
) -> tuple[_FileAction, bool, str | None]:
    """Decide one file action without changing the destination."""
    digest = _digest(data)
    if not path.is_file():
        return "created", True, digest
    current = path.read_bytes()
    if current == data:
        return "unchanged", False, digest
    if record.get(relative) == _digest(current):
        return "updated", True, digest
    if force:
        return "replaced", True, digest
    return "kept", False, record.get(relative)


def _recorded_skill_names(root: Path, packaged_names: set[str]) -> list[str]:
    """Return the unpackaged skill folders under a client folder that have a record."""
    if not root.is_dir():
        return []
    return [
        child.name
        for child in sorted(root.iterdir())
        if child.name not in packaged_names
        and child.is_dir()
        and not child.is_symlink()
        and _read_record(child / RECORD_FILE)
    ]


def _packaged_files(folder: Path) -> dict[str, bytes]:
    """Return the files to install, rejecting paths outside the skill folder."""
    packaged: dict[str, bytes] = {}
    for path in sorted(folder.rglob("*")):
        if not path.is_file() or path.name == RECORD_FILE:
            continue
        relative = path.relative_to(folder).as_posix()
        if _inside(folder, relative) is None:
            raise ValueError(f"packaged skill file escapes its folder: {relative}")
        packaged[relative] = path.read_bytes()
    return packaged


def _inside(base: Path, relative: str) -> Path | None:
    """Resolve a relative path inside a base folder, or return None."""
    candidate = Path(relative)
    if not relative or candidate.is_absolute() or "\\" in relative:
        return None
    if ".." in candidate.parts:
        return None
    resolved = (base / candidate).resolve()
    root = base.resolve()
    return resolved if resolved == root or root in resolved.parents else None


def _require_inside(base: Path, relative: str) -> Path:
    """Return a resolved path inside a base folder, or raise for an unsafe path."""
    path = _inside(base, relative)
    if path is None:
        raise ValueError(f"skill path escapes its folder: {relative}")
    return path


def _read_record(path: Path) -> dict[str, str]:
    """Read an install record, ignoring entries that are not usable paths."""
    if not path.is_file():
        return {}
    try:
        parsed = json.loads(path.read_text(encoding="utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return {}
    if not isinstance(parsed, dict):
        return {}
    return {
        key: value
        for key, value in parsed.items()
        if isinstance(key, str) and isinstance(value, str) and _inside(path.parent, key)
    }


def _digest(data: bytes) -> str:
    """Return the digest stored in a manifest."""
    return f"sha256:{hashlib.sha256(data).hexdigest()}"


def _write(path: Path, data: bytes) -> None:
    """Write a skill file, creating its parent folders."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
