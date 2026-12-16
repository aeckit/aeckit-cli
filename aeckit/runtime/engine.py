from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from .models import (
    PROVENANCE_SOURCES,
    FieldSpec,
    ProvenanceField,
    SectionSpec,
    SkillModule,
    StepSpec,
)
from .storage import StateStore


def _lookup_dot_path(data: Dict[str, Any], dot_path: str) -> Any:
    """Traverse a dot-separated key path in a nested JSON object, returning None if absent."""
    cur: Any = data
    for part in dot_path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return None
        cur = cur[part]
    return cur


class ModuleEngine:
    """
    Domain-agnostic evaluator for SkillModule state machines.

    Handles init, next, set (with validation and downstream invalidation), SSoT prefill
    suggestions, section-scoped progression, section reopening (for backtracking/edits),
    deferred SSoT commit (for final review), and trace.
    """

    def __init__(
        self,
        module: SkillModule,
        store: StateStore,
        on_event: Optional[Callable[[str, str], None]] = None,
    ) -> None:
        self.module = module
        self.store = store
        self.on_event = on_event
        self._fields_by_name: Dict[str, FieldSpec] = module.field_map()
        self._steps: List[StepSpec] = module.steps()
        self._sections: List[SectionSpec] = module.sections()

    def _empty_state(self) -> Dict[str, Any]:
        return {
            "version": self.module.version,
            "status": "NEEDS_INPUT",
            "fields": {},
            "produced_by": {},
            "resolved_steps": [],
            "trace": [],
            "outputs": None,
            "previous_values": {},
        }

    def _load_or_init_state(self) -> Dict[str, Any]:
        state = self.store.load_module_state(self.module.name, ssot_key=self.module.get_ssot_key())
        if not state:
            return self._empty_state()
        state.setdefault("version", self.module.version)
        state.setdefault("fields", {})
        state.setdefault("produced_by", {})
        state.setdefault("resolved_steps", [])
        state.setdefault("trace", [])
        state.setdefault("outputs", None)
        state.setdefault("previous_values", {})
        return state

    def init(self, commit_ssot: bool = True) -> Dict[str, Any]:
        """Initialize (or load existing) module state, evaluate unblocked steps, and persist."""
        state = self._load_or_init_state()
        payload = self._evaluate(state)
        self._persist(state, commit_ssot=commit_ssot)
        return payload

    def next(self, commit_ssot: bool = True) -> Dict[str, Any]:
        """Evaluate current state and return the next questions or completed outputs."""
        state = self._load_or_init_state()
        payload = self._evaluate(state)
        self._persist(state, commit_ssot=commit_ssot)
        return payload

    def set(
        self,
        patch: Dict[str, Any],
        source: str = "user_input",
        ref: str = "",
        notes: str = "",
        commit_ssot: bool = True,
    ) -> Dict[str, Any]:
        """
        Validate and apply a patch to module state, invalidate downstream derived/cached fields,
        re-evaluate newly unblocked steps, save state, and return the next payload.
        """
        if not isinstance(patch, dict) or not patch:
            raise ValueError("Patch must be a non-empty JSON object.")
        if source not in PROVENANCE_SOURCES:
            allowed = ", ".join(PROVENANCE_SOURCES)
            raise ValueError(f"Invalid source '{source}'. Expected one of: {allowed}.")

        # Validate entire patch before mutating state
        validated: Dict[str, Any] = {}
        for key, raw_value in patch.items():
            if key not in self._fields_by_name:
                valid_fields = ", ".join(sorted(self._fields_by_name.keys()))
                raise ValueError(
                    f"Unknown field '{key}' for module '{self.module.name}'. Valid fields: {valid_fields}."
                )
            validated[key] = self._fields_by_name[key].validate_value(raw_value)

        state = self._load_or_init_state()
        fields_dict: Dict[str, Dict[str, Any]] = state["fields"]
        produced_by: Dict[str, str] = state["produced_by"]
        previous_values: Dict[str, Any] = state["previous_values"]

        # Determine earliest affected step for downstream invalidation
        earliest_idx: Optional[int] = None
        for idx, step in enumerate(self._steps):
            step_keys = set(step.inputs) | {k for k, s_id in produced_by.items() if s_id == step.id}
            if step_keys & set(validated.keys()):
                earliest_idx = idx
                break

        # Apply validated patch fields
        for key, val in validated.items():
            spec = self._fields_by_name[key]
            field_ref = ref or spec.ref
            fields_dict[key] = ProvenanceField(
                value=val,
                source=source,
                ref=field_ref,
                notes=notes,
            ).to_dict()
            previous_values.pop(key, None)
            # If user explicitly overrides a previously derived/cached field, detach ownership
            if key in produced_by:
                del produced_by[key]

        # Invalidate downstream resolver/compute outputs from earliest affected step onward
        if earliest_idx is not None:
            affected_step_ids: Set[str] = {step.id for step in self._steps[earliest_idx:]}
            for field_name in list(produced_by.keys()):
                if produced_by[field_name] in affected_step_ids and field_name not in validated:
                    fields_dict.pop(field_name, None)
                    del produced_by[field_name]

            state["resolved_steps"] = [
                step_id for step_id in state["resolved_steps"] if step_id not in affected_step_ids
            ]
            state["trace"] = [
                entry for entry in state["trace"] if entry.get("step") not in affected_step_ids
            ]
            state["outputs"] = None

        payload = self._evaluate(state, protected_fields=set(validated.keys()))
        self._persist(state, commit_ssot=commit_ssot)
        return payload

    def reopen_section(self, section_id: str, commit_ssot: bool = False) -> Dict[str, Any]:
        """
        Reopen a section for editing (used by `back` and post-completion review/edit).

        Clears user inputs belonging to `section_id` (saving their prior values as suggested
        defaults so the user only needs to change what they want) and invalidates downstream
        derived/cached steps from the section's earliest step onward.
        """
        section_ids = {s.id for s in self._sections}
        if section_id not in section_ids:
            valid = ", ".join(s.id for s in self._sections)
            raise ValueError(f"Unknown section '{section_id}' for module '{self.module.name}'. Valid: {valid}.")

        state = self._load_or_init_state()
        fields_dict: Dict[str, Dict[str, Any]] = state["fields"]
        produced_by: Dict[str, str] = state["produced_by"]
        previous_values: Dict[str, Any] = state["previous_values"]

        earliest_idx: Optional[int] = None
        section_input_keys: Set[str] = set()
        for idx, step in enumerate(self._steps):
            if step.section == section_id:
                if earliest_idx is None:
                    earliest_idx = idx
                section_input_keys.update(step.inputs)

        # Save previous user-entered values for this section so wizard can offer them as defaults
        for key in section_input_keys:
            if key in fields_dict:
                if key not in produced_by:
                    previous_values[key] = fields_dict[key].get("value")
                fields_dict.pop(key, None)
                produced_by.pop(key, None)

        if earliest_idx is not None:
            affected_step_ids: Set[str] = {step.id for step in self._steps[earliest_idx:]}
            for field_name in list(produced_by.keys()):
                if produced_by[field_name] in affected_step_ids:
                    fields_dict.pop(field_name, None)
                    del produced_by[field_name]

            state["resolved_steps"] = [
                step_id for step_id in state["resolved_steps"] if step_id not in affected_step_ids
            ]
            state["trace"] = [
                entry for entry in state["trace"] if entry.get("step") not in affected_step_ids
            ]
            state["outputs"] = None

        payload = self._evaluate(state)
        self._persist(state, commit_ssot=commit_ssot)
        return payload

    def commit(self) -> Dict[str, Any]:
        """Explicitly commit a completed module's outputs to the target SSoT JSON file."""
        state = self._load_or_init_state()
        payload = self._evaluate(state)
        if state.get("status") != "COMPLETE":
            raise ValueError(f"Cannot commit module '{self.module.name}': status is {state.get('status')}.")
        self._persist(state, commit_ssot=True)
        return payload

    def trace(self) -> Dict[str, Any]:
        """Return full provenance fields, equation/code trace, and current outputs."""
        state = self._load_or_init_state()
        ssot_key = self.module.get_ssot_key()
        return {
            "module": self.module.name,
            "version": self.module.version,
            "standard": self.module.standard,
            "status": state.get("status", "NEEDS_INPUT"),
            "ssot_key": ssot_key,
            "fields": state.get("fields", {}),
            "trace": state.get("trace", []),
            "outputs": state.get("outputs"),
            "state_path": str(self.store.report_path(self.module.name, ssot_key=ssot_key)),
            "ssot_path": str(self.store.target_path),
        }

    def _persist(self, state: Dict[str, Any], commit_ssot: bool = True) -> None:
        outputs = state.get("outputs") if state.get("status") == "COMPLETE" else None
        self.store.save_module_state(
            module_name=self.module.name,
            module_state=state,
            ssot_key=self.module.get_ssot_key(),
            outputs=outputs,
            write_ssot=commit_ssot,
        )

    def _unwrap_values(self, fields_dict: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
        return {key: entry.get("value") for key, entry in fields_dict.items()}

    def _find_ssot_suggestion(
        self, spec: FieldSpec, ssot_root: Dict[str, Any]
    ) -> Optional[Tuple[Any, str]]:
        """Look up and validate an existing value from project.json along spec.ssot_paths."""
        if not spec.ssot_paths or not ssot_root:
            return None
        target_name = self.store.target_path.name
        for path in spec.ssot_paths:
            raw = _lookup_dot_path(ssot_root, path)
            if raw is None or (isinstance(raw, str) and not raw.strip()):
                continue
            try:
                validated = spec.validate_value(raw)
                return validated, f"{target_name}#{path}"
            except ValueError:
                continue
        return None

    def _detect_ssot_prefills(self, ssot_root: Dict[str, Any]) -> List[Dict[str, Any]]:
        detected: List[Dict[str, Any]] = []
        if not ssot_root:
            return detected
        for spec in self._fields_by_name.values():
            match = self._find_ssot_suggestion(spec, ssot_root)
            if match is not None:
                val, origin = match
                detected.append({"field": spec.name, "value": val, "source_path": origin})
        return detected

    def _evaluate(
        self,
        state: Dict[str, Any],
        protected_fields: Optional[Set[str]] = None,
    ) -> Dict[str, Any]:
        fields_dict: Dict[str, Dict[str, Any]] = state["fields"]
        produced_by: Dict[str, str] = state["produced_by"]
        resolved_steps: List[str] = state["resolved_steps"]
        trace_list: List[Dict[str, Any]] = state["trace"]
        previous_values: Dict[str, Any] = state.get("previous_values") or {}
        protected = protected_fields or set()

        ssot_root = self.store.load_root()
        detected_from_ssot = self._detect_ssot_prefills(ssot_root)

        completed_steps: Set[str] = set()
        skipped_steps: Set[str] = set()
        newly_resolved: Dict[str, Any] = {}

        # Collect questions tagged with their step's section so we can scope to active_section
        raw_blocking: List[Tuple[str, Dict[str, Any]]] = []
        raw_defaults: List[Tuple[str, Dict[str, Any]]] = []
        seen_questions: Set[str] = set()
        current_step: Optional[str] = None
        any_incomplete = False

        for step in self._steps:
            values = self._unwrap_values(fields_dict)

            # Gate step if any declared dependency is neither completed nor skipped
            if any(dep not in completed_steps and dep not in skipped_steps for dep in step.depends_on):
                any_incomplete = True
                if current_step is None:
                    current_step = step.id
                continue

            if step.skip_if is not None and step.skip_if(values):
                skipped_steps.add(step.id)
                continue

            missing_inputs = [key for key in step.inputs if key not in fields_dict]
            if missing_inputs:
                any_incomplete = True
                if current_step is None:
                    current_step = step.id
                for key in missing_inputs:
                    if key in seen_questions:
                        continue
                    seen_questions.add(key)
                    spec = self._fields_by_name[key]
                    q_dict = spec.to_question_dict()
                    q_dict["step"] = step.id
                    if step.section:
                        q_dict["section"] = step.section

                    # Priority for suggested defaults:
                    # 1) previous value when reopening a section
                    # 2) matching value already in project.json (ssot_paths)
                    # 3) static FieldSpec.default
                    if key in previous_values:
                        q_dict["default"] = previous_values[key]
                        q_dict["suggested_from"] = "previous_input"
                        raw_defaults.append((step.section, q_dict))
                    else:
                        ssot_match = self._find_ssot_suggestion(spec, ssot_root)
                        if ssot_match is not None:
                            q_dict["default"] = ssot_match[0]
                            q_dict["suggested_from"] = ssot_match[1]
                            raw_defaults.append((step.section, q_dict))
                        elif spec.has_default:
                            raw_defaults.append((step.section, q_dict))
                        else:
                            raw_blocking.append((step.section, q_dict))
                continue

            # Inputs for this step are satisfied; run resolver if present and not yet resolved
            if step.resolver is not None and step.id not in resolved_steps:
                if self.on_event is not None:
                    self.on_event("resolver_start", step.title)
                try:
                    res = step.resolver(values)
                finally:
                    if self.on_event is not None:
                        self.on_event("resolver_done", step.title)
                for field_name, prov_field in res.fields.items():
                    if field_name not in protected:
                        fields_dict[field_name] = prov_field.to_dict()
                        produced_by[field_name] = step.id
                        newly_resolved[field_name] = prov_field.value
                trace_list[:] = [entry for entry in trace_list if entry.get("step") != step.id]
                for trace_entry in res.trace:
                    trace_list.append(trace_entry.to_dict())
                resolved_steps.append(step.id)

            # Run compute step only when all preceding non-skipped steps are satisfied
            if step.compute is not None:
                if any_incomplete:
                    continue
                values = self._unwrap_values(fields_dict)
                if self.on_event is not None:
                    self.on_event("compute_start", step.title)
                try:
                    comp = step.compute(values)
                finally:
                    if self.on_event is not None:
                        self.on_event("compute_done", step.title)
                for field_name, prov_field in comp.fields.items():
                    fields_dict[field_name] = prov_field.to_dict()
                    produced_by[field_name] = step.id
                trace_list[:] = [entry for entry in trace_list if entry.get("step") != step.id]
                for trace_entry in comp.trace:
                    trace_list.append(trace_entry.to_dict())
                state["outputs"] = comp.outputs

            completed_steps.add(step.id)

        # Build section progress & deliverables metadata when sections() are declared
        sections_payload: List[Dict[str, Any]] = []
        active_section: Optional[Dict[str, Any]] = None
        active_section_id: Optional[str] = None

        if self._sections:
            for idx, sec in enumerate(self._sections, start=1):
                sec_steps = [s.id for s in self._steps if s.section == sec.id]
                sec_done = all(sid in completed_steps or sid in skipped_steps for sid in sec_steps)
                if sec_done:
                    sec_status = "done"
                elif active_section_id is None:
                    sec_status = "active"
                    active_section_id = sec.id
                    active_section = {
                        "id": sec.id,
                        "title": sec.title,
                        "summary": sec.summary,
                        "defines": list(sec.defines),
                        "index": idx,
                        "total": len(self._sections),
                    }
                else:
                    sec_status = "pending"
                sections_payload.append(
                    {
                        "id": sec.id,
                        "title": sec.title,
                        "summary": sec.summary,
                        "defines": list(sec.defines),
                        "status": sec_status,
                    }
                )

        # Scope surfaced questions to the active section when sections are declared
        if active_section_id is not None:
            blocking_questions = [q for sec_id, q in raw_blocking if sec_id == active_section_id]
            confirmable_defaults = [q for sec_id, q in raw_defaults if sec_id == active_section_id]
        else:
            blocking_questions = [q for _, q in raw_blocking]
            confirmable_defaults = [q for _, q in raw_defaults]

        if any_incomplete or blocking_questions or confirmable_defaults:
            state["status"] = "NEEDS_INPUT"
            state["outputs"] = None
            payload: Dict[str, Any] = {
                "module": self.module.name,
                "version": self.module.version,
                "standard": self.module.standard,
                "ssot_key": self.module.get_ssot_key(),
                "status": "NEEDS_INPUT",
                "current_step": current_step,
                "completed_steps": sorted(completed_steps),
                "skipped_steps": sorted(skipped_steps),
                "blocking_questions": blocking_questions,
                "confirmable_defaults": confirmable_defaults,
            }
            if sections_payload:
                payload["sections"] = sections_payload
            if active_section is not None:
                payload["active_section"] = active_section
            if detected_from_ssot:
                payload["detected_from_ssot"] = detected_from_ssot
            if newly_resolved:
                payload["resolved"] = newly_resolved
            return payload

        state["status"] = "COMPLETE"
        ssot_key = self.module.get_ssot_key()
        ssot_target = f"{self.store.target_path}#{ssot_key}"
        report_target = str(self.store.report_path(self.module.name, ssot_key=ssot_key))
        payload = {
            "module": self.module.name,
            "version": self.module.version,
            "standard": self.module.standard,
            "ssot_key": ssot_key,
            "status": "COMPLETE",
            "completed_steps": sorted(completed_steps),
            "skipped_steps": sorted(skipped_steps),
            "outputs": state.get("outputs") or {},
            "ssot_updated": ssot_target,
            "report_saved": report_target,
        }
        if sections_payload:
            payload["sections"] = sections_payload
        if detected_from_ssot:
            payload["detected_from_ssot"] = detected_from_ssot
        if newly_resolved:
            payload["resolved"] = newly_resolved
        return payload
