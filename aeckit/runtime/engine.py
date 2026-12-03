from __future__ import annotations

from typing import Any, Dict, List, Optional, Set

from .models import (
    PROVENANCE_SOURCES,
    FieldSpec,
    ProvenanceField,
    SkillModule,
    StepSpec,
)
from .storage import StateStore


class ModuleEngine:
    """
    Domain-agnostic evaluator for SkillModule state machines.

    Handles init, next, set (with validation and downstream invalidation), and trace.
    """

    def __init__(self, module: SkillModule, store: StateStore) -> None:
        self.module = module
        self.store = store
        self._fields_by_name: Dict[str, FieldSpec] = module.field_map()
        self._steps: List[StepSpec] = module.steps()

    def _empty_state(self) -> Dict[str, Any]:
        return {
            "version": self.module.version,
            "status": "NEEDS_INPUT",
            "fields": {},
            "produced_by": {},
            "resolved_steps": [],
            "trace": [],
            "outputs": None,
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
        return state

    def init(self) -> Dict[str, Any]:
        """Initialize (or load existing) module state, evaluate unblocked steps, and persist."""
        state = self._load_or_init_state()
        payload = self._evaluate(state)
        self._persist(state)
        return payload

    def next(self) -> Dict[str, Any]:
        """Evaluate current state and return the next questions or completed outputs."""
        state = self._load_or_init_state()
        payload = self._evaluate(state)
        self._persist(state)
        return payload

    def set(
        self,
        patch: Dict[str, Any],
        source: str = "user_input",
        ref: str = "",
        notes: str = "",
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
        self._persist(state)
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

    def _persist(self, state: Dict[str, Any]) -> None:
        outputs = state.get("outputs") if state.get("status") == "COMPLETE" else None
        self.store.save_module_state(
            module_name=self.module.name,
            module_state=state,
            ssot_key=self.module.get_ssot_key(),
            outputs=outputs,
        )

    def _unwrap_values(self, fields_dict: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
        return {key: entry.get("value") for key, entry in fields_dict.items()}

    def _evaluate(
        self,
        state: Dict[str, Any],
        protected_fields: Optional[Set[str]] = None,
    ) -> Dict[str, Any]:
        fields_dict: Dict[str, Dict[str, Any]] = state["fields"]
        produced_by: Dict[str, str] = state["produced_by"]
        resolved_steps: List[str] = state["resolved_steps"]
        trace_list: List[Dict[str, Any]] = state["trace"]
        protected = protected_fields or set()

        completed_steps: Set[str] = set()
        skipped_steps: Set[str] = set()
        newly_resolved: Dict[str, Any] = {}

        blocking_questions: List[Dict[str, Any]] = []
        confirmable_defaults: List[Dict[str, Any]] = []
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
                    if spec.has_default:
                        confirmable_defaults.append(q_dict)
                    else:
                        blocking_questions.append(q_dict)
                continue

            # Inputs for this step are satisfied; run resolver if present and not yet resolved
            if step.resolver is not None and step.id not in resolved_steps:
                res = step.resolver(values)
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
                comp = step.compute(values)
                for field_name, prov_field in comp.fields.items():
                    fields_dict[field_name] = prov_field.to_dict()
                    produced_by[field_name] = step.id
                trace_list[:] = [entry for entry in trace_list if entry.get("step") != step.id]
                for trace_entry in comp.trace:
                    trace_list.append(trace_entry.to_dict())
                state["outputs"] = comp.outputs

            completed_steps.add(step.id)

        if any_incomplete or blocking_questions or confirmable_defaults:
            state["status"] = "NEEDS_INPUT"
            state["outputs"] = None
            payload: Dict[str, Any] = {
                "module": self.module.name,
                "version": self.module.version,
                "standard": self.module.standard,
                "status": "NEEDS_INPUT",
                "current_step": current_step,
                "completed_steps": sorted(completed_steps),
                "skipped_steps": sorted(skipped_steps),
                "blocking_questions": blocking_questions,
                "confirmable_defaults": confirmable_defaults,
            }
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
            "status": "COMPLETE",
            "completed_steps": sorted(completed_steps),
            "skipped_steps": sorted(skipped_steps),
            "outputs": state.get("outputs") or {},
            "ssot_updated": ssot_target,
            "report_saved": report_target,
        }
        if newly_resolved:
            payload["resolved"] = newly_resolved
        return payload
