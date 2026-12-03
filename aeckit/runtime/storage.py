from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Optional, Union

from ..core.io import JSONHandler


class StateStore:
    """
    Manages reading and writing skill module state.

    Supports two backends transparently:
    1. Active project SSoT mode (`companies/<company>/<project>/`):
       - Writes concise, unwrapped outputs to `project.json` under `<ssot_key>`.
       - Stores full provenance, trace, and resumable state in `reports/<ssot_key>.json`.
    2. Standalone state file mode (`--state <file.json>`):
       - Stores both module state (`_modules`) and outputs (`<ssot_key>`) in the single file.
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
    def is_standalone(self) -> bool:
        return self.state_file is not None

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

    def report_path(self, module_name: str, ssot_key: Optional[str] = None) -> Path:
        if self.state_file is not None:
            return self.state_file
        key = ssot_key or module_name.replace("-", "_")
        return self.target_path.parent / "reports" / f"{key}.json"

    def _read_json(self, path: Path) -> Dict[str, Any]:
        if not path.exists():
            return {}
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        if not isinstance(data, dict):
            raise ValueError(f"JSON file '{path}' must contain a JSON object.")
        return data

    def _write_json(self, path: Path, data: Dict[str, Any]) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(data, handle, indent=2)
        return path

    def load_root(self) -> Dict[str, Any]:
        return self._read_json(self.target_path)

    def save_root(self, data: Dict[str, Any]) -> Path:
        return self._write_json(self.target_path, data)

    def load_module_state(self, module_name: str, ssot_key: Optional[str] = None) -> Dict[str, Any]:
        if self.is_standalone:
            root = self.load_root()
            modules_bucket = root.get("_modules", {})
            state = modules_bucket.get(module_name)
            return state if isinstance(state, dict) else {}

        path = self.report_path(module_name, ssot_key=ssot_key)
        return self._read_json(path)

    def save_module_state(
        self,
        module_name: str,
        module_state: Dict[str, Any],
        ssot_key: Optional[str] = None,
        outputs: Optional[Dict[str, Any]] = None,
    ) -> Path:
        if self.is_standalone:
            root = self.load_root()
            modules_bucket = root.setdefault("_modules", {})
            modules_bucket[module_name] = module_state

            if ssot_key:
                if outputs is not None:
                    root[ssot_key] = outputs
                elif ssot_key in root and module_state.get("status") != "COMPLETE":
                    del root[ssot_key]

            return self.save_root(root)

        # Project SSoT mode: write full provenance/trace report under reports/<ssot_key>.json
        report_file = self.report_path(module_name, ssot_key=ssot_key)
        report_payload: Dict[str, Any] = {
            "timestamp": datetime.now().isoformat(),
            "project_id": self.project_id,
            "module": module_name,
            **module_state,
        }
        self._write_json(report_file, report_payload)

        # Keep project.json concise: write ONLY unwrapped outputs under <ssot_key>
        if ssot_key:
            root = self.load_root()
            changed = False
            if outputs is not None:
                root[ssot_key] = outputs
                changed = True
            elif ssot_key in root and module_state.get("status") != "COMPLETE":
                del root[ssot_key]
                changed = True
            if changed:
                self.save_root(root)

        return report_file
