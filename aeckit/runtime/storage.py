from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, Optional, Union

from ..core.io import JSONHandler


class StateStore:
    """
    Manages reading and writing skill module state.

    Supports two backends transparently:
    1. Active project SSoT (`companies/<company>/<project>/project.json`).
    2. Standalone state file (`--state <file.json>`).
    """

    def __init__(
        self,
        company_id: Optional[str] = None,
        project_id: Optional[str] = None,
        base_path: Union[str, Path] = "companies",
        state_file: Optional[Union[str, Path]] = None,
    ) -> None:
        self.company_id = company_id
        self.project_id = project_id
        self.base_path = Path(base_path)
        self.state_file = Path(state_file) if state_file is not None else None
        self._handler = JSONHandler(base_path=self.base_path)

    @property
    def target_path(self) -> Path:
        if self.state_file is not None:
            return self.state_file
        if not self.company_id or not self.project_id:
            raise ValueError(
                "Missing project context. Set company/project via 'aeckit config set', "
                "pass --company/--project, or specify --state <file.json>."
            )
        return self._handler.get_project_path(self.company_id, self.project_id)

    def load_root(self) -> Dict[str, Any]:
        path = self.target_path
        if not path.exists():
            return {}
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        if not isinstance(data, dict):
            raise ValueError(f"State file '{path}' must contain a JSON object.")
        return data

    def save_root(self, data: Dict[str, Any]) -> Path:
        path = self.target_path
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(data, handle, indent=2)
        return path

    def load_module_state(self, module_name: str) -> Dict[str, Any]:
        root = self.load_root()
        modules_bucket = root.get("_modules", {})
        state = modules_bucket.get(module_name)
        if isinstance(state, dict):
            return state
        return {}

    def save_module_state(
        self,
        module_name: str,
        module_state: Dict[str, Any],
        ssot_key: Optional[str] = None,
        outputs: Optional[Dict[str, Any]] = None,
    ) -> Path:
        root = self.load_root()
        modules_bucket = root.setdefault("_modules", {})
        modules_bucket[module_name] = module_state

        if ssot_key:
            if outputs is not None:
                root[ssot_key] = outputs
            elif ssot_key in root and module_state.get("status") != "COMPLETE":
                # Avoid leaving stale top-level SSoT outputs if upstream edits invalidate completion
                del root[ssot_key]

        return self.save_root(root)
