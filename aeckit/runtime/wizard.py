from __future__ import annotations

from typing import Any, Callable, Dict, List

from .engine import ModuleEngine


def format_next_payload(payload: Dict[str, Any]) -> str:
    """Format an init/next/set engine payload as human-readable terminal output."""
    lines: List[str] = []
    header = f"{payload.get('module', '')}"
    if payload.get("standard"):
        header = f"{payload['standard']} — {header}"
    lines.append(header)
    lines.append(f"Status: {payload.get('status')}")

    resolved = payload.get("resolved")
    if resolved:
        resolved_str = ", ".join(f"{k}={v}" for k, v in resolved.items())
        lines.append(f"Resolved: {resolved_str}")

    if payload.get("status") == "COMPLETE":
        lines.append("Outputs:")
        for key, value in (payload.get("outputs") or {}).items():
            lines.append(f"  {key}: {value}")
        if payload.get("ssot_updated"):
            lines.append(f"Saved: {payload['ssot_updated']}")
        return "\n".join(lines)

    if payload.get("current_step"):
        lines.append(f"Current step: {payload['current_step']}")

    blocking = payload.get("blocking_questions") or []
    if blocking:
        lines.append("Required inputs:")
        for q in blocking:
            choices = f" [{' | '.join(str(c) for c in q['choices'])}]" if q.get("choices") else ""
            unit = f" ({q['unit']})" if q.get("unit") else ""
            lines.append(f"  * {q['field']}{choices}{unit}: {q['prompt']}")

    defaults = payload.get("confirmable_defaults") or []
    if defaults:
        lines.append("Confirmable defaults:")
        for q in defaults:
            lines.append(f"  * {q['field']} = {q['default']} — {q['prompt']}")

    return "\n".join(lines)


def format_trace_payload(payload: Dict[str, Any]) -> str:
    """Format a trace engine payload as a readable provenance and equation table."""
    lines: List[str] = []
    title = f"Trace Summary: {payload.get('module', '')}"
    if payload.get("standard"):
        title += f" ({payload['standard']})"
    lines.append(title)
    lines.append(f"Status: {payload.get('status')} | State: {payload.get('state_path', '')}")
    lines.append("-" * 78)
    lines.append(f"{'Parameter':<26} {'Value':<14} {'Source':<16} {'Reference'}")
    lines.append("-" * 78)

    fields = payload.get("fields") or {}
    if not fields:
        lines.append("(no fields recorded)")
    else:
        for key, meta in fields.items():
            val_str = str(meta.get("value", ""))
            src_str = str(meta.get("source", ""))
            ref_str = str(meta.get("ref", "")) or "-"
            lines.append(f"{key:<26} {val_str:<14} {src_str:<16} {ref_str}")

    trace_entries = payload.get("trace") or []
    if trace_entries:
        lines.append("-" * 78)
        lines.append("Derivation & Lookup Trace:")
        for entry in trace_entries:
            param = entry.get("parameter", "")
            val = entry.get("value", "")
            unit = f" {entry['unit']}" if entry.get("unit") else ""
            ref = f" [{entry['code_ref']}]" if entry.get("code_ref") else ""
            eq = f" ({entry['equation']})" if entry.get("equation") else ""
            note = f" — {entry['note']}" if entry.get("note") else ""
            lines.append(f"  - {param} = {val}{unit}{eq}{ref}{note}")

    return "\n".join(lines)


def run_wizard(
    engine: ModuleEngine,
    input_fn: Callable[[str], str] = input,
    output_fn: Callable[[str], None] = print,
) -> Dict[str, Any]:
    """
    Domain-agnostic interactive terminal loop driving any SkillModule via init/next/set.
    """
    payload = engine.init()
    header = engine.module.name
    if engine.module.standard:
        header = f"{engine.module.standard} — {header}"
    output_fn(f"{header} ({engine.store.target_path})")

    while payload.get("status") == "NEEDS_INPUT":
        if payload.get("resolved"):
            resolved_str = ", ".join(f"{k}={v}" for k, v in payload["resolved"].items())
            output_fn(f"  -> Resolved: {resolved_str}")

        blocking = payload.get("blocking_questions") or []
        defaults = payload.get("confirmable_defaults") or []

        if blocking:
            for q in blocking:
                choices = f" [{'/'.join(str(c) for c in q['choices'])}]" if q.get("choices") else ""
                unit = f" ({q['unit']})" if q.get("unit") else ""
                prompt_text = f"  {q['prompt']}{choices}{unit}: "
                while True:
                    raw = input_fn(prompt_text)
                    try:
                        payload = engine.set({q["field"]: raw}, source="user_input")
                        break
                    except ValueError as exc:
                        output_fn(f"  Invalid input: {exc}")
                if payload.get("status") == "COMPLETE":
                    break
            continue

        if defaults:
            output_fn("\nConfirmable defaults:")
            for q in defaults:
                output_fn(f"  * {q['field']} = {q['default']} ({q['prompt']})")
            answer = input_fn("  Accept all defaults? [Y/n]: ").strip().lower()
            if answer in {"", "y", "yes"}:
                batch_patch = {q["field"]: q["default"] for q in defaults}
                payload = engine.set(batch_patch, source="user_confirmed")
            else:
                for q in defaults:
                    choices = f" [{'/'.join(str(c) for c in q['choices'])}]" if q.get("choices") else ""
                    prompt_text = f"  {q['prompt']}{choices} (default: {q['default']}): "
                    while True:
                        raw = input_fn(prompt_text).strip()
                        if raw == "":
                            val: Any = q["default"]
                            src = "user_confirmed"
                        else:
                            val = raw
                            src = "user_input"
                        try:
                            payload = engine.set({q["field"]: val}, source=src)
                            break
                        except ValueError as exc:
                            output_fn(f"  Invalid input: {exc}")
                    if payload.get("status") == "COMPLETE":
                        break
            continue

        break

    if payload.get("resolved"):
        resolved_str = ", ".join(f"{k}={v}" for k, v in payload["resolved"].items())
        output_fn(f"  -> Resolved: {resolved_str}")

    output_fn(f"\nCOMPLETE — Saved to {payload.get('ssot_updated', engine.store.target_path)}")
    output_fn(f"Run 'aeckit module {engine.module.name} trace' to inspect full provenance & citations.")
    return payload
