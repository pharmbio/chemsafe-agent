from __future__ import annotations

import sys
import types
from collections import Counter
from pathlib import Path

from app.config import REPO_ROOT, SKILLS_ROOT

SKILLS_DIR = SKILLS_ROOT

SCRIPTS_ALIAS = "scripts"
_ALIAS_MARKER = "__chemsafe_skill_scripts__"


def skill_dirs() -> list[Path]:
    """Every skill directory under ``skills/``, sorted by name."""
    if not SKILLS_DIR.is_dir():
        return []
    return sorted(
        path
        for path in SKILLS_DIR.iterdir()
        if path.is_dir() and not path.name.startswith((".", "_"))
    )


def skill_path(skill_name: str) -> Path:
    """Directory of a single skill (not checked for existence)."""
    return SKILLS_DIR / skill_name


def find_skill_files(relative_path: str | Path) -> list[Path]:
    """Resolve a skill-relative path to the files that match it.

    Accepts a skill-qualified path (``database_traversal/references/pubchem.md``)
    or a bare skill-relative path (``references/pubchem.md``), which is looked up
    in every skill directory. Returns all matches so callers can report an
    ambiguous short path instead of guessing which skill was meant.
    """
    relative = Path(relative_path)
    if relative.is_absolute() or ".." in relative.parts:
        return []
    # `skills/<skill>/SKILL.md`, as the repository lays it out, means the same as `<skill>/SKILL.md`
    if relative.parts and relative.parts[0] == SKILLS_DIR.name and len(relative.parts) > 1:
        relative = Path(*relative.parts[1:])

    qualified = SKILLS_DIR / relative
    if qualified.is_file():
        return [qualified]

    matches = []
    for skill_dir in skill_dirs():
        candidate = skill_dir / relative
        if candidate.is_file():
            matches.append(candidate)
    return matches


def _module_names(scripts_dir: Path) -> list[str]:
    names = []
    for entry in scripts_dir.iterdir():
        if entry.name.startswith((".", "_")):
            continue
        if entry.is_dir() or entry.suffix == ".py":
            names.append(entry.stem)
    return names


def register_skill_scripts() -> None:
    """Make ``skills/*/scripts/`` importable as the ``scripts`` package.

    Idempotent. Raises if two skills ship the same script module name, or if an
    unrelated ``scripts`` package is already imported — either case would make
    ``from scripts.x import ...`` resolve to the wrong module.
    """
    existing = sys.modules.get(SCRIPTS_ALIAS)
    if existing is not None:
        if getattr(existing, _ALIAS_MARKER, False):
            return
        raise RuntimeError(
            "Cannot register skill scripts: an unrelated 'scripts' module is already imported."
        )

    scripts_dirs = [skill / "scripts" for skill in skill_dirs() if (skill / "scripts").is_dir()]
    duplicates = sorted(
        name
        for name, count in Counter(
            name for scripts_dir in scripts_dirs for name in _module_names(scripts_dir)
        ).items()
        if count > 1
    )
    if duplicates:
        raise RuntimeError(
            "Skill script module names must be unique across skills because they share "
            f"the 'scripts' namespace. Duplicates: {', '.join(duplicates)}"
        )

    package = types.ModuleType(SCRIPTS_ALIAS)
    package.__doc__ = "Skill helper modules, merged from skills/*/scripts/."
    package.__path__ = [str(path) for path in scripts_dirs]
    setattr(package, _ALIAS_MARKER, True)
    sys.modules[SCRIPTS_ALIAS] = package
