"""Load the workflow skills shipped inside the package.

The loader reads raw bytes and keeps them unchanged. The guide tool, the Skills
extension and the installer all serve these same files.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

import yaml


SKILLS_ROOT: Path = Path(__file__).parent / "skills"
UNLISTED_SKILL_NAMES: frozenset[str] = frozenset()

_FRONTMATTER_KEY = "---"


@dataclass(frozen=True)
class PackagedSkill:
    """One skill folder and the files it contains.

    Attributes:
        name: Folder name, equal to the ``name`` in the frontmatter.
        description: Frontmatter description of the skill.
        files: Files by their path relative to the skill folder. Keys use
            forward slashes even on Windows.
        listed: Whether the skill appears in ``skills/list``. An unlisted skill
            is still served by ``skills/get`` and by direct resource reads.
    """

    name: str
    description: str
    files: Mapping[str, bytes]
    listed: bool = True

    @property
    def uri(self) -> str:
        """Return the resource URI of the skill's entry file."""
        return f"skill://{self.name}/SKILL.md"


def load_packaged_skills(
    root: Path = SKILLS_ROOT,
    *,
    unlisted: frozenset[str] = UNLISTED_SKILL_NAMES,
) -> tuple[PackagedSkill, ...]:
    """Read every skill folder under a root as raw bytes.

    Args:
        root: Directory whose immediate child folders are skills.
        unlisted: Skill names to leave out of ``skills/list``.

    Returns:
        The loaded skills in folder-name order.

    Raises:
        ValueError: A skill folder has no ``SKILL.md``, its frontmatter is
            invalid, or its declared name differs from the folder name.
    """
    skills: list[PackagedSkill] = []
    for folder in sorted(root.iterdir()):
        if not folder.is_dir():
            continue
        files = {
            path.relative_to(folder).as_posix(): path.read_bytes()
            for path in sorted(folder.rglob("*"))
            if path.is_file()
        }
        frontmatter = _frontmatter(files.get("SKILL.md"))
        name = frontmatter.get("name")
        description = frontmatter.get("description")
        if not isinstance(name, str) or name != folder.name:
            raise ValueError(f"skill name does not match folder: {folder.name}")
        if not isinstance(description, str) or not description:
            raise ValueError(f"skill has no usable description: {folder.name}")
        skills.append(
            PackagedSkill(
                name=name,
                description=description,
                files=files,
                listed=name not in unlisted,
            )
        )
    return tuple(skills)


def _frontmatter(skill_bytes: bytes | None) -> dict[str, object]:
    """Parse the YAML frontmatter of a skill's entry file."""
    if skill_bytes is None:
        raise ValueError("skill folder has no SKILL.md")
    text = skill_bytes.decode("utf-8")
    lines = text.splitlines()
    if not lines or lines[0] != _FRONTMATTER_KEY:
        raise ValueError("SKILL.md has no frontmatter")
    try:
        end = lines.index(_FRONTMATTER_KEY, 1)
    except ValueError:
        raise ValueError("SKILL.md frontmatter is not closed") from None
    parsed = yaml.safe_load("\n".join(lines[1:end]))
    if not isinstance(parsed, dict):
        raise ValueError("SKILL.md frontmatter is not a mapping")
    if set(parsed) != {"name", "description"}:
        raise ValueError("SKILL.md frontmatter must name only name and description")
    return parsed
