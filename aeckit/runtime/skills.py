from __future__ import annotations

import shutil
from pathlib import Path
from typing import Dict, List, Optional, Union

from .discovery import DiscoveredModule

SKILL_TARGETS: Dict[str, Path] = {
    "claude": Path(".claude/skills"),
    "gemini": Path(".gemini/skills"),
    "cursor": Path(".cursor/skills"),
}


def sync_skills(
    discovered: Dict[str, DiscoveredModule],
    target: str,
    dest_root: Optional[Union[str, Path]] = None,
) -> List[Dict[str, str]]:
    """
    Copy discovered module SKILL.md files into the selected agent's skill directory.

    Args:
        discovered: Mapping of discovered skill modules.
        target: Target agent key ("claude", "gemini", or "cursor").
        dest_root: Base directory under which the target skill directory is created (defaults to cwd).

    Returns:
        List of dictionaries describing each installed skill file.
    """
    target_key = target.strip().lower()
    if target_key not in SKILL_TARGETS:
        allowed = ", ".join(sorted(SKILL_TARGETS.keys()))
        raise ValueError(f"Unsupported skills target '{target}'. Expected one of: {allowed}.")

    root = Path(dest_root) if dest_root is not None else Path.cwd()
    target_base = root / SKILL_TARGETS[target_key]

    installed: List[Dict[str, str]] = []
    for mod_name, entry in sorted(discovered.items()):
        skill_path = entry.module.skill_path
        if skill_path is None:
            continue
        src = Path(skill_path)
        if not src.exists():
            continue

        dest_dir = target_base / mod_name
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest_file = dest_dir / "SKILL.md"
        shutil.copy2(src, dest_file)
        installed.append(
            {
                "module": mod_name,
                "source_path": str(src),
                "installed_path": str(dest_file),
            }
        )

    return installed
