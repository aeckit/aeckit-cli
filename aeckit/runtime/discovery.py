from __future__ import annotations

import importlib.metadata
import importlib.util
import inspect
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Union

from .models import SkillModule

ENTRY_POINT_GROUP = "aeckit.modules"


@dataclass(frozen=True)
class DiscoveredModule:
    """Metadata and instantiated SkillModule returned by plugin discovery."""

    name: str
    module: SkillModule
    source: str

    def to_metadata_dict(self) -> Dict[str, object]:
        has_skill = bool(self.module.skill_path and Path(self.module.skill_path).exists())
        return {
            "name": self.name,
            "version": self.module.version,
            "standard": self.module.standard,
            "description": self.module.description,
            "ssot_key": self.module.get_ssot_key(),
            "source": self.source,
            "has_skill": has_skill,
        }


def _instantiate_module(obj: object) -> SkillModule:
    if isinstance(obj, SkillModule):
        return obj
    if inspect.isclass(obj) and issubclass(obj, SkillModule) and obj is not SkillModule:
        return obj()
    if callable(obj):
        result = obj()
        if isinstance(result, SkillModule):
            return result
    raise TypeError(f"Loaded object {obj!r} is not a SkillModule instance, subclass, or factory.")


def _iter_entry_points() -> Iterable[importlib.metadata.EntryPoint]:
    eps = importlib.metadata.entry_points()
    if hasattr(eps, "select"):
        return eps.select(group=ENTRY_POINT_GROUP)
    return eps.get(ENTRY_POINT_GROUP, ())


def _load_local_module_file(module_file: Path) -> Optional[SkillModule]:
    parent_dir = str(module_file.parent)
    added_to_path = False
    if parent_dir not in sys.path:
        sys.path.insert(0, parent_dir)
        added_to_path = True

    try:
        mod_name = f"aeckit_local_module_{module_file.parent.name}"
        spec = importlib.util.spec_from_file_location(mod_name, module_file)
        if spec is None or spec.loader is None:
            return None
        loaded = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(loaded)
    finally:
        if added_to_path and parent_dir in sys.path:
            sys.path.remove(parent_dir)

    if hasattr(loaded, "MODULE"):
        return _instantiate_module(getattr(loaded, "MODULE"))
    if hasattr(loaded, "get_module") and callable(getattr(loaded, "get_module")):
        return _instantiate_module(getattr(loaded, "get_module"))

    candidates: List[type] = []
    for _, attr in inspect.getmembers(loaded):
        if isinstance(attr, SkillModule):
            return attr
        if inspect.isclass(attr) and issubclass(attr, SkillModule) and attr is not SkillModule:
            if attr.__module__ == loaded.__name__:
                candidates.append(attr)

    if candidates:
        return candidates[0]()
    return None


def discover_modules(
    modules_dir: Optional[Union[str, Path]] = "modules",
    extra_dirs: Optional[Sequence[Union[str, Path]]] = None,
) -> Dict[str, DiscoveredModule]:
    """
    Discover installed Python entry-point modules and local directory modules.

    Local modules take precedence over installed entry points with the same name.
    """
    discovered: Dict[str, DiscoveredModule] = {}

    # 1. Installed Python entry points
    for ep in _iter_entry_points():
        instance = _instantiate_module(ep.load())
        mod_name = instance.name or ep.name
        dist_name = getattr(getattr(ep, "dist", None), "name", None) or ep.value.split(":")[0]
        discovered[mod_name] = DiscoveredModule(
            name=mod_name,
            module=instance,
            source=f"entrypoint:{dist_name}",
        )

    # 2. Local user-authored directories (higher precedence)
    search_dirs: List[Path] = []
    if modules_dir is not None:
        search_dirs.append(Path(modules_dir))
    if extra_dirs:
        for d in extra_dirs:
            path = Path(d)
            if path not in search_dirs:
                search_dirs.append(path)

    for directory in search_dirs:
        if not directory.exists() or not directory.is_dir():
            continue
        for child in sorted(directory.iterdir()):
            if not child.is_dir() or child.name.startswith(".") or child.name.startswith("_"):
                continue
            module_file = child / "module.py"
            if not module_file.exists():
                continue
            instance = _load_local_module_file(module_file)
            if instance is None:
                continue
            mod_name = instance.name or child.name.replace("_", "-")
            if instance.skill_path is None:
                default_skill = child / "SKILL.md"
                if default_skill.exists():
                    instance.skill_path = default_skill
            discovered[mod_name] = DiscoveredModule(
                name=mod_name,
                module=instance,
                source=f"local:{child}",
            )

    return discovered


def get_module(
    name: str,
    modules_dir: Optional[Union[str, Path]] = "modules",
    extra_dirs: Optional[Sequence[Union[str, Path]]] = None,
) -> DiscoveredModule:
    """Resolve a single skill module by name or raise KeyError."""
    discovered = discover_modules(modules_dir=modules_dir, extra_dirs=extra_dirs)
    if name in discovered:
        return discovered[name]
    available = ", ".join(sorted(discovered.keys())) or "(none)"
    raise KeyError(f"Skill module '{name}' not found. Available modules: {available}.")
