from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Optional, Union

from ..core.io import JSONHandler


class StateStore:
    """
    Manages reading and writing skill module state while keeping the SSoT JSON human-readable.

    In all modes, the target SSoT JSON file stores ONLY clean, unwrapped module outputs under
    `<ssot_key>` (never internal `_modules` state), while full provenance, trace, and resumable
    module state are persisted in a sibling `reports/` directory:

    1. Active company/project mode (`companies/<company>/<project>/project.json`):
       - SSoT: `companies/<company>/<project>/project.json`
       - Report: `companies/<company>/<project>/reports/<ssot_key>.json`
    2. Direct path mode (`--state <file.json or dir>`):
       - Passing a directory resolves to `<dir>/project.json` with report `<dir>/reports/<ssot_key>.json`.
       - Passing `.../project.json` uses sibling `.../reports/<ssot_key>.json`.
       - Passing a custom filename `.../<name>.json` uses `.../reports/<name>/<ssot_key>.json`
         to prevent collisions when multiple standalone SSoT files share a folder.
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
        if state_file is not None:
            resolved = Path(state_file)
            if resolved.is_dir() or (not resolved.exists() and resolved.suffix == ""):
                resolved = resolved / "project.json"
            self.state_file: Optional[Path] = resolved
        else:
            self.state_file = None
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
                "pass --company/--project, or specify --state <path>."
            )
        return self._handler.get_project_path(self.company_id, self.project_id)

    def report_path(self, module_name: str, ssot_key: Optional[str] = None) -> Path:
        key = ssot_key or module_name.replace("-", "_")
        target = self.target_path
        if self.is_standalone and target.name != "project.json":
            return target.parent / "reports" / target.stem / f"{key}.json"
        return target.parent / "reports" / f"{key}.json"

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
        path = self.report_path(module_name, ssot_key=ssot_key)
        return self._read_json(path)

    def save_module_state(
        self,
        module_name: str,
        module_state: Dict[str, Any],
        ssot_key: Optional[str] = None,
        outputs: Optional[Dict[str, Any]] = None,
        write_ssot: bool = True,
    ) -> Path:
        report_file = self.report_path(module_name, ssot_key=ssot_key)
        report_payload: Dict[str, Any] = {
            "timestamp": datetime.now().isoformat(),
            "project_id": self.project_id or self.target_path.parent.name,
            "module": module_name,
            **module_state,
        }
        self._write_json(report_file, report_payload)

        # Keep SSoT JSON clean & human-readable: write ONLY unwrapped outputs under <ssot_key>
        if write_ssot and ssot_key:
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
