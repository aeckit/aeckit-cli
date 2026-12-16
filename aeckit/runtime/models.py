from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

PROVENANCE_SOURCES: Tuple[str, ...] = (
    "user_input",
    "user_confirmed",
    "doc_extracted",
    "lookup_cached",
    "derived",
)


class _UnsetType:
    """Sentinel representing an omitted default value."""

    def __repr__(self) -> str:
        return "UNSET"


UNSET = _UnsetType()


@dataclass
class ProvenanceField:
    """A single state value wrapped with provenance metadata."""

    value: Any
    source: str
    ref: str = ""
    notes: str = ""

    def __post_init__(self) -> None:
        if self.source not in PROVENANCE_SOURCES:
            allowed = ", ".join(PROVENANCE_SOURCES)
            raise ValueError(f"Invalid provenance source '{self.source}'. Expected one of: {allowed}.")

    def to_dict(self) -> Dict[str, Any]:
        return {
            "value": self.value,
            "source": self.source,
            "ref": self.ref,
            "notes": self.notes,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> ProvenanceField:
        return cls(
            value=data.get("value"),
            source=data["source"],
            ref=data.get("ref", ""),
            notes=data.get("notes", ""),
        )


@dataclass
class FieldSpec:
    """Declarative schema and validation rule for a single skill module field."""

    name: str
    field_type: str  # "string", "float", "int", "bool", "enum"
    prompt: str
    choices: Optional[Sequence[Any]] = None
    default: Any = UNSET
    min_value: Optional[float] = None
    max_value: Optional[float] = None
    exclusive_min: Optional[float] = None
    validator: Optional[Callable[[Any], Any]] = None
    ref: str = ""
    unit: str = ""
    ssot_paths: Sequence[str] = ()
    help_text: str = ""

    @property
    def has_default(self) -> bool:
        return not isinstance(self.default, _UnsetType)

    def validate_value(self, raw: Any) -> Any:
        """Validate and coerce a raw input value according to this field spec."""
        if raw is None:
            raise ValueError(f"Field '{self.name}' cannot be null.")

        value: Any = raw
        ft = self.field_type

        if ft == "string":
            if not isinstance(raw, str) or not raw.strip():
                raise ValueError(f"Field '{self.name}' must be a non-empty string.")
            value = raw.strip()
        elif ft == "bool":
            if isinstance(raw, bool):
                value = raw
            elif isinstance(raw, str):
                lowered = raw.strip().lower()
                if lowered in {"true", "yes", "y", "1"}:
                    value = True
                elif lowered in {"false", "no", "n", "0"}:
                    value = False
                else:
                    raise ValueError(f"Field '{self.name}' must be a boolean (true/false), got '{raw}'.")
            else:
                raise ValueError(f"Field '{self.name}' must be a boolean, got {type(raw).__name__}.")
        elif ft == "int":
            if isinstance(raw, bool):
                raise ValueError(f"Field '{self.name}' must be an integer, got bool.")
            try:
                value = int(raw)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"Field '{self.name}' must be an integer, got '{raw}'.") from exc
        elif ft == "float":
            if isinstance(raw, bool):
                raise ValueError(f"Field '{self.name}' must be a number, got bool.")
            try:
                value = float(raw)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"Field '{self.name}' must be a number, got '{raw}'.") from exc
        elif ft == "enum":
            if not self.choices:
                raise ValueError(f"Enum field '{self.name}' has no configured choices.")
            matched = self._match_choice(raw)
            if matched is None:
                choices_str = ", ".join(str(c) for c in self.choices)
                raise ValueError(f"Field '{self.name}' must be one of [{choices_str}], got '{raw}'.")
            value = matched
        else:
            raise ValueError(f"Unsupported field_type '{ft}' for field '{self.name}'.")

        if self.choices and ft != "enum":
            matched = self._match_choice(value)
            if matched is None:
                choices_str = ", ".join(str(c) for c in self.choices)
                raise ValueError(f"Field '{self.name}' must be one of [{choices_str}], got '{value}'.")
            value = matched

        if ft in {"int", "float"}:
            if self.exclusive_min is not None and value <= self.exclusive_min:
                raise ValueError(f"Field '{self.name}' must be > {self.exclusive_min}, got {value}.")
            if self.min_value is not None and value < self.min_value:
                raise ValueError(f"Field '{self.name}' must be >= {self.min_value}, got {value}.")
            if self.max_value is not None and value > self.max_value:
                raise ValueError(f"Field '{self.name}' must be <= {self.max_value}, got {value}.")

        if self.validator is not None:
            value = self.validator(value)

        return value

    def _match_choice(self, raw: Any) -> Any:
        assert self.choices is not None
        for choice in self.choices:
            if raw == choice:
                return choice
            if isinstance(raw, str) and isinstance(choice, str):
                norm_raw = raw.strip().lower().replace(" ", "_").replace("-", "_")
                norm_choice = choice.strip().lower().replace(" ", "_").replace("-", "_")
                if norm_raw == norm_choice:
                    return choice
        return None

    def to_question_dict(self) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "field": self.name,
            "prompt": self.prompt,
            "type": self.field_type,
        }
        if self.has_default:
            payload["default"] = self.default
        if self.choices is not None:
            payload["choices"] = list(self.choices)
        if self.unit:
            payload["unit"] = self.unit
        if self.ref:
            payload["ref"] = self.ref
        if self.help_text:
            payload["help"] = self.help_text
        return payload


@dataclass
class TraceEntry:
    """Single auditable calculation or lookup trace entry."""

    step: str
    parameter: str
    value: Any
    code_ref: str = ""
    equation: str = ""
    unit: str = ""
    source: str = "derived"
    note: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "step": self.step,
            "parameter": self.parameter,
            "value": self.value,
            "code_ref": self.code_ref,
            "equation": self.equation,
            "unit": self.unit,
            "source": self.source,
            "note": self.note,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> TraceEntry:
        return cls(
            step=data["step"],
            parameter=data["parameter"],
            value=data.get("value"),
            code_ref=data.get("code_ref", ""),
            equation=data.get("equation", ""),
            unit=data.get("unit", ""),
            source=data.get("source", "derived"),
            note=data.get("note", ""),
        )


@dataclass
class ResolverResult:
    """Return payload from a StepSpec resolver hook."""

    fields: Dict[str, ProvenanceField] = field(default_factory=dict)
    trace: List[TraceEntry] = field(default_factory=list)


@dataclass
class ComputeResult:
    """Return payload from a StepSpec compute hook."""

    outputs: Dict[str, Any] = field(default_factory=dict)
    fields: Dict[str, ProvenanceField] = field(default_factory=dict)
    trace: List[TraceEntry] = field(default_factory=list)


@dataclass
class SectionSpec:
    """Declarative TurboTax section grouping related workflow steps and outputs."""

    id: str
    title: str
    summary: str = ""
    defines: Sequence[str] = ()


@dataclass
class StepSpec:
    """Declarative node in a skill module's ordered workflow graph."""

    id: str
    title: str
    inputs: Sequence[str] = ()
    depends_on: Sequence[str] = ()
    skip_if: Optional[Callable[[Dict[str, Any]], bool]] = None
    resolver: Optional[Callable[[Dict[str, Any]], ResolverResult]] = None
    compute: Optional[Callable[[Dict[str, Any]], ComputeResult]] = None
    section: str = ""


class SkillModule:
    """Base protocol/class for domain-agnostic aeckit skill modules."""

    name: str = ""
    version: str = "0.1.0"
    standard: str = ""
    description: str = ""
    ssot_key: Optional[str] = None
    skill_path: Optional[Path] = None

    def fields(self) -> List[FieldSpec]:
        raise NotImplementedError("SkillModule subclasses must implement fields().")

    def steps(self) -> List[StepSpec]:
        raise NotImplementedError("SkillModule subclasses must implement steps().")

    def sections(self) -> List[SectionSpec]:
        """Optional ordered list of TurboTax sections & deliverables defined by this module."""
        return []

    def field_map(self) -> Dict[str, FieldSpec]:
        return {spec.name: spec for spec in self.fields()}

    def get_ssot_key(self) -> str:
        return self.ssot_key or self.name.replace("-", "_")

    def read_skill_text(self) -> Optional[str]:
        if self.skill_path is None:
            return None
        path = Path(self.skill_path)
        if not path.exists():
            return None
        return path.read_text(encoding="utf-8")
