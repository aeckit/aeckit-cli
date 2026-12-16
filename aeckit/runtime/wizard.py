from __future__ import annotations

import os
import select
import sys
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from .engine import ModuleEngine

try:
    import termios
    import tty

    _HAS_TERMIOS = True
except ImportError:  # pragma: no cover - Windows fallback
    _HAS_TERMIOS = False

_SPINNER_FRAMES = ("⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏")
_BOX_WIDTH = 70


class _TuiStyle:
    """Zero-dependency ANSI styling helper (automatically disabled outside live TTYs or when NO_COLOR is set)."""

    def __init__(self, enabled: bool) -> None:
        self.enabled = enabled

    def _wrap(self, code: str, text: str) -> str:
        if not self.enabled:
            return text
        return f"\033[{code}m{text}\033[0m"

    def bold(self, text: str) -> str:
        return self._wrap("1", text)

    def dim(self, text: str) -> str:
        return self._wrap("2", text)

    def cyan(self, text: str) -> str:
        return self._wrap("36", text)

    def bold_cyan(self, text: str) -> str:
        return self._wrap("1;36", text)

    def green(self, text: str) -> str:
        return self._wrap("32", text)

    def bold_green(self, text: str) -> str:
        return self._wrap("1;32", text)

    def yellow(self, text: str) -> str:
        return self._wrap("33", text)

    def red(self, text: str) -> str:
        return self._wrap("31", text)


class _LiveSpinner:
    """Lightweight TTY-only Braille spinner for resolver/compute steps (labor-illusion feedback)."""

    def __init__(self, style: _TuiStyle, animate: bool, min_display_s: float = 0.22) -> None:
        self._style = style
        self._animate = animate
        self._min_display_s = min_display_s
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._label: str = ""
        self._started_at: float = 0.0

    def start(self, label: str) -> None:
        if not self._animate:
            return
        self.stop(success=True)
        self._label = label
        self._started_at = time.monotonic()
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._spin, daemon=True)
        self._thread.start()

    def _spin(self) -> None:
        idx = 0
        while not self._stop_event.is_set():
            frame = _SPINNER_FRAMES[idx % len(_SPINNER_FRAMES)]
            msg = f"\r  {self._style.cyan(frame)} {self._style.dim(self._label + '...')}"
            sys.stdout.write(msg)
            sys.stdout.flush()
            idx += 1
            self._stop_event.wait(0.08)

    def stop(self, success: bool = True) -> None:
        if not self._animate or self._thread is None:
            return
        elapsed = time.monotonic() - self._started_at
        if elapsed < self._min_display_s:
            time.sleep(self._min_display_s - elapsed)
        self._stop_event.set()
        self._thread.join(timeout=0.5)
        self._thread = None
        mark = self._style.green("✓") if success else self._style.red("✗")
        sys.stdout.write(f"\r\033[2K  {mark} {self._style.dim(self._label)}\n")
        sys.stdout.flush()


def _read_posix_key(fd: int) -> str:
    """Read a single logical keypress (including arrow keys) from a cbreak-mode POSIX fd."""
    ch = os.read(fd, 1)
    if not ch:
        return "QUIT"
    if ch == b"\x03":
        raise KeyboardInterrupt
    if ch in (b"\r", b"\n"):
        return "ENTER"
    if ch == b"\t":
        return "TAB"
    if ch == b"\x1b":
        # Check briefly for CSI/SS3 arrow sequence
        rlist, _, _ = select.select([fd], [], [], 0.05)
        if not rlist:
            return "ESC"
        nxt = os.read(fd, 1)
        if nxt in (b"[", b"O"):
            rlist2, _, _ = select.select([fd], [], [], 0.05)
            if not rlist2:
                return "ESC"
            code = os.read(fd, 1)
            mapping = {b"A": "UP", b"B": "DOWN", b"C": "RIGHT", b"D": "LEFT"}
            return mapping.get(code, "ESC")
        return "ESC"
    try:
        return ch.decode("utf-8", errors="ignore")
    except Exception:
        return ""


def prompt_select(
    title: str,
    options: Sequence[Tuple[Any, str]],
    default_value: Any = None,
    has_default: bool = False,
    style: Optional[_TuiStyle] = None,
    help_text: str = "",
    allow_back: bool = False,
    allow_batch: bool = False,
    key_reader: Optional[Callable[[], str]] = None,
    write_fn: Optional[Callable[[str], None]] = None,
) -> Tuple[str, Any]:
    """
    Pure-stdlib interactive arrow-key selector (↑/↓ + Enter).

    Returns a tuple of (action, value):
      - ("select", value)
      - ("back", None)
      - ("batch", None)
      - ("quit", None)
    """
    st = style or _TuiStyle(False)
    items = list(options)
    if not items:
        raise ValueError("prompt_select requires at least one option.")

    idx = 0
    if has_default:
        for i, (val, _) in enumerate(items):
            if val == default_value:
                idx = i
                break

    def _write(text: str) -> None:
        if write_fn is not None:
            write_fn(text)
        else:
            sys.stdout.write(text)
            sys.stdout.flush()

    hints = ["↑/↓ move", "Enter select"]
    if allow_back:
        hints.append("←/Esc back")
    if allow_batch:
        hints.append("Tab batch")
    hints.append("q quit")
    hint_str = st.dim(f"  [{' · '.join(hints)}]")

    header_lines = [f"  {st.bold(title)}{hint_str}"]
    if help_text:
        header_lines.append(f"  {st.dim(help_text)}")

    def _render_options(selected_idx: int) -> List[str]:
        rendered: List[str] = []
        for i, (val, label) in enumerate(items):
            def_tag = st.dim(" (default)") if (has_default and val == default_value) else ""
            if i == selected_idx:
                rendered.append(f"    {st.bold_cyan('❯ ' + label)}{def_tag}")
            else:
                rendered.append(f"      {st.dim(label)}{def_tag}")
        return rendered

    total_header = len(header_lines)
    total_opts = len(items)

    def _run_loop(read_key: Callable[[], str]) -> Tuple[str, Any]:
        nonlocal idx
        for line in header_lines:
            _write(line + "\n")
        for line in _render_options(idx):
            _write(line + "\n")

        action = "select"
        chosen_val: Any = items[idx][0]
        chosen_label: str = items[idx][1]

        while True:
            key = read_key()
            if key in ("UP", "k", "K"):
                idx = (idx - 1) % total_opts
            elif key in ("DOWN", "j", "J"):
                idx = (idx + 1) % total_opts
            elif key == "ENTER":
                action = "select"
                chosen_val, chosen_label = items[idx]
                break
            elif key.isdigit() and 1 <= int(key) <= total_opts:
                idx = int(key) - 1
                action = "select"
                chosen_val, chosen_label = items[idx]
                break
            elif key in ("LEFT", "ESC", "b", "B") and allow_back:
                action = "back"
                chosen_val = None
                break
            elif key == "TAB" and allow_batch:
                action = "batch"
                chosen_val = None
                break
            elif key in ("q", "Q", "QUIT"):
                action = "quit"
                chosen_val = None
                break
            else:
                continue

            # Redraw options in place
            _write(f"\033[{total_opts}A")
            for line in _render_options(idx):
                _write(f"\r\033[2K{line}\n")

        # Collapse menu into a single crisp summary line
        total_lines = total_header + total_opts
        _write(f"\033[{total_lines}A")
        for _ in range(total_lines):
            _write("\r\033[2K\n")
        _write(f"\033[{total_lines}A")
        if action == "select":
            _write(f"  {st.green('✓')} {st.dim(title + ':')} {st.bold(chosen_label)}\n")
        return action, chosen_val

    if key_reader is not None:
        return _run_loop(key_reader)

    fd = sys.stdin.fileno()
    old_settings = termios.tcgetattr(fd)
    try:
        tty.setcbreak(fd)
        _write("\033[?25l")  # hide cursor during menu selection
        return _run_loop(lambda: _read_posix_key(fd))
    finally:
        _write("\033[?25h")  # always restore cursor
        termios.tcsetattr(fd, termios.TCSADRAIN, old_settings)


def _render_box(lines: List[str], style: _TuiStyle, width: int = _BOX_WIDTH) -> List[str]:
    inner = max(width, max((len(line) for line in lines), default=0) + 2)
    top = style.cyan("╭" + "─" * inner + "╮")
    bot = style.cyan("╰" + "─" * inner + "╯")
    out = [top]
    for idx, line in enumerate(lines):
        pad = " " * max(0, inner - len(line) - 2)
        styled_line = style.bold(line) if idx == 0 else style.dim(line)
        out.append(f"{style.cyan('│')} {styled_line}{pad} {style.cyan('│')}")
    out.append(bot)
    return out


def format_progress_bar(
    sections: List[Dict[str, Any]],
    style: Optional[_TuiStyle] = None,
    bar_width: int = 24,
) -> str:
    """Render a TUI progress bar and section breadcrumb stepper."""
    st = style or _TuiStyle(False)
    total = len(sections)
    if total == 0:
        return ""
    done_count = sum(1 for s in sections if s.get("status") == "done")
    pct = int(round((done_count / total) * 100))
    filled = int(round((done_count / total) * bar_width))
    bar = st.green("█" * filled) + st.dim("░" * (bar_width - filled))

    crumbs: List[str] = []
    for sec in sections:
        status = sec.get("status")
        title = sec.get("title", sec.get("id", ""))
        if status == "done":
            crumbs.append(st.green(f"✓ {title}"))
        elif status == "active":
            crumbs.append(st.bold_cyan(f"● {title}"))
        else:
            crumbs.append(st.dim(f"○ {title}"))

    sep = st.dim(" · ")
    return f"Progress: [{bar}] {pct:3d}% ({done_count}/{total})  {sep.join(crumbs)}"


def _format_outputs_lines(
    outputs: Dict[str, Any],
    indent: str = "  ",
    style: Optional[_TuiStyle] = None,
) -> List[str]:
    """Render nested module outputs cleanly for terminal review."""
    st = style or _TuiStyle(False)
    lines: List[str] = []
    for key, value in outputs.items():
        if isinstance(value, dict):
            lines.append(f"{indent}{st.bold_cyan(key + ':')}")
            for sub_k, sub_v in value.items():
                if sub_k == "advisories":
                    if sub_v:
                        lines.append(f"{indent}  {st.dim('advisories:')}")
                        for adv in sub_v:
                            sev = str(adv.get("severity", "info")).upper()
                            badge = st.yellow(f"[{sev}]") if sev == "WARNING" else st.cyan(f"[{sev}]")
                            lines.append(f"{indent}    {badge} {adv.get('message', '')}")
                else:
                    lines.append(f"{indent}  {st.dim(sub_k + ':')} {sub_v}")
        else:
            lines.append(f"{indent}{st.dim(key + ':')} {value}")
    return lines


def format_next_payload(payload: Dict[str, Any]) -> str:
    """Format an init/next/set engine payload as human-readable terminal output."""
    lines: List[str] = []
    header = f"{payload.get('module', '')}"
    if payload.get("standard"):
        header = f"{payload['standard']} — {header}"
    lines.append(header)
    lines.append(f"Status: {payload.get('status')}")

    sections = payload.get("sections") or []
    active = payload.get("active_section")
    if sections:
        lines.append(format_progress_bar(sections))
    if active:
        lines.append(f"Section [{active['index']}/{active['total']}]: {active['title']}")

    detected = payload.get("detected_from_ssot") or []
    if detected:
        lines.append("Detected from project state:")
        for item in detected:
            lines.append(f"  * {item['field']} = {item['value']} [{item['source_path']}]")

    resolved = payload.get("resolved")
    if resolved:
        resolved_str = ", ".join(f"{k}={v}" for k, v in resolved.items())
        lines.append(f"Resolved: {resolved_str}")

    if payload.get("status") == "COMPLETE":
        lines.append("Outputs:")
        lines.extend(_format_outputs_lines(payload.get("outputs") or {}))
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
            origin = f" [from {q['suggested_from']}]" if q.get("suggested_from") else ""
            lines.append(f"  * {q['field']} = {q['default']}{origin} — {q['prompt']}")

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


def _prev_section_id(sections: List[Dict[str, Any]], active_id: Optional[str]) -> Optional[str]:
    if not sections or not active_id:
        return None
    for idx, sec in enumerate(sections):
        if sec["id"] == active_id:
            return sections[idx - 1]["id"] if idx > 0 else None
    return None


def _print_intro(
    engine: ModuleEngine,
    payload: Dict[str, Any],
    output_fn: Callable[[str], None],
    style: _TuiStyle,
) -> None:
    header = engine.module.name
    if engine.module.standard:
        header = f"{engine.module.standard} — {header}"
    for line in _render_box([header, f"State: {engine.store.target_path}"], style):
        output_fn(line)

    ssot_key = engine.module.get_ssot_key()
    sections = payload.get("sections") or []
    if sections:
        output_fn(f"\n{style.bold(f'This module will help you define `{ssot_key}` in your project state:')}")
        for idx, sec in enumerate(sections, start=1):
            defines = ", ".join(sec.get("defines") or [])
            suffix = f" -> {defines}" if defines else (f" — {sec['summary']}" if sec.get("summary") else "")
            output_fn(f"  {style.cyan(f'{idx}.')} {style.bold(sec['title'])}{style.dim(suffix)}")
    elif engine.module.description:
        output_fn(f"\nThis module will define `{ssot_key}`: {engine.module.description}")

    detected = payload.get("detected_from_ssot") or []
    if detected:
        output_fn(f"\n{style.bold(f'Detected from {engine.store.target_path.name}:')}")
        for item in detected:
            output_fn(
                f"  {style.green('✓')} {item['field']} = {style.bold(str(item['value']))}  "
                f"{style.dim('[' + item['source_path'] + ']')}"
            )


def _print_resolved(
    payload: Dict[str, Any],
    output_fn: Callable[[str], None],
    style: _TuiStyle,
) -> None:
    resolved = payload.get("resolved")
    if not resolved:
        return
    visible = {k: v for k, v in resolved.items() if not k.startswith(("has_oahu_", "in_oahu_", "grid_"))}
    if visible:
        resolved_str = ", ".join(f"{k}={v}" for k, v in visible.items())
        output_fn(f"  {style.green('-> Resolved:')} {resolved_str}")


def _print_section_header(
    active: Dict[str, Any],
    sections: List[Dict[str, Any]],
    output_fn: Callable[[str], None],
    style: _TuiStyle,
) -> None:
    output_fn("")
    if sections:
        output_fn(format_progress_bar(sections, style=style))
    title_label = f"[{active['index']}/{active['total']}] {active['title']}"
    rule_len = max(4, _BOX_WIDTH - len(title_label) - 4)
    output_fn(f"{style.cyan('──')} {style.bold_cyan(title_label)} {style.cyan('─' * rule_len)}")
    if active.get("summary"):
        output_fn(f"  {style.dim(active['summary'])}")


def _question_select_options(q: Dict[str, Any]) -> Optional[List[Tuple[Any, str]]]:
    """Return (value, label) selector choices for enum/bool questions, or None for free-text/numeric."""
    if q.get("choices"):
        return [(c, str(c)) for c in q["choices"]]
    if q.get("type") == "bool":
        return [(True, "Yes"), (False, "No")]
    return None


def run_wizard(
    engine: ModuleEngine,
    input_fn: Callable[[str], str] = input,
    output_fn: Callable[[str], None] = print,
    step_by_step: bool = False,
    confirm_before_save: bool = True,
    animate: Optional[bool] = None,
) -> Dict[str, Any]:
    """
    TurboTax-style interactive TUI loop driving any SkillModule via init/next/set.

    Supports:
    - Upfront scope/deliverables box and SSoT prefill detection
    - Visual progress bar + section breadcrumb stepper
    - Live Braille spinner narration during resolver/compute steps (TTY-only)
    - Pure-stdlib arrow-key (↑/↓ + Enter) option selectors for enum, bool, section, and review menus
    - Section-by-section pacing with switchable batch vs. step-by-step questioning
    - Backtracking (`back`) to reopen the previous section
    - Final Review & Save confirmation before committing to project.json
    - Review & Edit menu when re-running on an already-COMPLETE module
    """
    is_live_tty = (
        output_fn is print and input_fn is input and sys.stdin.isatty() and sys.stdout.isatty()
    )
    use_color = is_live_tty and not os.environ.get("NO_COLOR")
    use_animate = is_live_tty if animate is None else bool(animate)
    use_selector = is_live_tty and _HAS_TERMIOS

    style = _TuiStyle(enabled=use_color)
    spinner = _LiveSpinner(style=style, animate=use_animate)
    prev_on_event = engine.on_event

    def _on_event(event: str, label: str) -> None:
        if event in {"resolver_start", "compute_start"}:
            spinner.start(label)
        elif event in {"resolver_done", "compute_done"}:
            spinner.stop(success=True)
        if prev_on_event is not None:
            prev_on_event(event, label)

    engine.on_event = _on_event
    try:
        payload = engine.init(commit_ssot=False)
        _print_intro(engine, payload, output_fn, style)

        use_step_mode = bool(step_by_step)
        sections = payload.get("sections") or []

        # If already COMPLETE on entry, open the Review & Edit menu
        if payload.get("status") == "COMPLETE":
            if sections:
                output_fn("")
                output_fn(format_progress_bar(sections, style=style))
            output_fn(f"\n`{engine.module.get_ssot_key()}` is already COMPLETE. Current values:")
            for line in _format_outputs_lines(payload.get("outputs") or {}, style=style):
                output_fn(line)
            if not sections:
                return payload
            if use_selector:
                menu_opts: List[Tuple[Any, str]] = [("exit", "Exit (keep current values)")]
                for idx, sec in enumerate(sections, start=1):
                    menu_opts.append((sec["id"], f"Edit [{idx}] {sec['title']}"))
                output_fn("")
                act, val = prompt_select("What would you like to do?", menu_opts, default_value="exit", has_default=True, style=style)
                if act == "select" and val != "exit":
                    payload = engine.reopen_section(str(val), commit_ssot=False)
                else:
                    return payload
            else:
                choice = input_fn(
                    f"\nEnter a section [1-{len(sections)}] to revise, or press Enter to exit: "
                ).strip().lower()
                if choice.isdigit() and 1 <= int(choice) <= len(sections):
                    sec_id = sections[int(choice) - 1]["id"]
                    payload = engine.reopen_section(sec_id, commit_ssot=False)
                else:
                    return payload

        last_section_id: Optional[str] = None

        while True:
            while payload.get("status") == "NEEDS_INPUT":
                sections = payload.get("sections") or sections
                active = payload.get("active_section")
                active_id = active["id"] if active else None
                prev_id = _prev_section_id(sections, active_id)

                _print_resolved(payload, output_fn, style)

                if active and active_id != last_section_id:
                    if use_animate and last_section_id is not None:
                        time.sleep(0.18)
                    _print_section_header(active, sections, output_fn, style)
                    last_section_id = active_id

                blocking = payload.get("blocking_questions") or []
                defaults = payload.get("confirmable_defaults") or []

                if blocking:
                    jumped_back = False
                    for q in blocking:
                        select_opts = _question_select_options(q) if use_selector else None
                        if select_opts is not None:
                            act, val = prompt_select(
                                title=q["prompt"],
                                options=select_opts,
                                style=style,
                                help_text=q.get("help", ""),
                                allow_back=bool(prev_id),
                            )
                            if act == "quit":
                                output_fn("\nPaused — progress saved in reports/ (project state not modified).")
                                return payload
                            if act == "back" and prev_id:
                                payload = engine.reopen_section(prev_id, commit_ssot=False)
                                last_section_id = None
                                jumped_back = True
                                break
                            payload = engine.set({q["field"]: val}, source="user_input", commit_ssot=False)
                            if payload.get("status") == "COMPLETE":
                                break
                            continue

                        choices = f" [{'/'.join(str(c) for c in q['choices'])}]" if q.get("choices") else ""
                        unit = f" ({q['unit']})" if q.get("unit") else ""
                        if q.get("help"):
                            output_fn(f"  {style.dim(q['help'])}")
                        back_hint = " (or 'back')" if prev_id else ""
                        prompt_text = f"  {q['prompt']}{choices}{unit}{back_hint}: "
                        while True:
                            raw = input_fn(prompt_text).strip()
                            if raw.lower() in {"q", "quit"}:
                                output_fn("\nPaused — progress saved in reports/ (project state not modified).")
                                return payload
                            if raw.lower() == "back" and prev_id:
                                payload = engine.reopen_section(prev_id, commit_ssot=False)
                                last_section_id = None
                                jumped_back = True
                                break
                            try:
                                payload = engine.set({q["field"]: raw}, source="user_input", commit_ssot=False)
                                break
                            except ValueError as exc:
                                output_fn(f"  {style.red('Invalid input:')} {exc}")
                        if jumped_back or payload.get("status") == "COMPLETE":
                            break
                    continue

                if defaults:
                    if not use_step_mode:
                        output_fn(f"\n{style.bold('Confirmable defaults:')}")
                        for q in defaults:
                            origin = (
                                f" {style.cyan('[from ' + q['suggested_from'] + ']')}"
                                if q.get("suggested_from")
                                else ""
                            )
                            output_fn(
                                f"  * {style.bold(q['field'])} = {q['default']}{origin} "
                                f"{style.dim('(' + q['prompt'] + ')')}"
                            )

                        if use_selector:
                            sec_actions: List[Tuple[Any, str]] = [
                                ("accept", "Accept section defaults"),
                                ("override", "Step through & edit this section"),
                                ("step_all", "Switch to step-by-step mode"),
                            ]
                            if prev_id:
                                sec_actions.append(("back", "Go back to previous section"))
                            act, val = prompt_select(
                                title="Section action",
                                options=sec_actions,
                                default_value="accept",
                                has_default=True,
                                style=style,
                                allow_back=bool(prev_id),
                            )
                            if act == "quit":
                                output_fn("\nPaused — progress saved in reports/ (project state not modified).")
                                return payload
                            if act == "back" or val == "back":
                                if prev_id:
                                    payload = engine.reopen_section(prev_id, commit_ssot=False)
                                    last_section_id = None
                                    continue
                            if val == "accept":
                                batch_patch = {q["field"]: q["default"] for q in defaults}
                                payload = engine.set(batch_patch, source="user_confirmed", commit_ssot=False)
                                continue
                            if val == "step_all":
                                use_step_mode = True
                            # Fall through to step-by-step for 'override' or 'step_all'
                        else:
                            opts = "Y/n/step/back" if prev_id else "Y/n/step"
                            answer = input_fn(f"  Accept defaults? [{opts}]: ").strip().lower()
                            if answer in {"q", "quit"}:
                                output_fn("\nPaused — progress saved in reports/ (project state not modified).")
                                return payload
                            if answer == "back" and prev_id:
                                payload = engine.reopen_section(prev_id, commit_ssot=False)
                                last_section_id = None
                                continue
                            if answer in {"", "y", "yes"}:
                                batch_patch = {q["field"]: q["default"] for q in defaults}
                                payload = engine.set(batch_patch, source="user_confirmed", commit_ssot=False)
                                continue
                            if answer == "step":
                                use_step_mode = True

                    jumped_back = False
                    switched_to_batch = False
                    for q in defaults:
                        select_opts = _question_select_options(q) if use_selector else None
                        if select_opts is not None:
                            origin = f" [from {q['suggested_from']}]" if q.get("suggested_from") else ""
                            act, val = prompt_select(
                                title=f"{q['prompt']}{origin}",
                                options=select_opts,
                                default_value=q["default"],
                                has_default=True,
                                style=style,
                                help_text=q.get("help", ""),
                                allow_back=bool(prev_id),
                                allow_batch=use_step_mode,
                            )
                            if act == "quit":
                                output_fn("\nPaused — progress saved in reports/ (project state not modified).")
                                return payload
                            if act == "back" and prev_id:
                                payload = engine.reopen_section(prev_id, commit_ssot=False)
                                last_section_id = None
                                jumped_back = True
                                break
                            if act == "batch":
                                use_step_mode = False
                                switched_to_batch = True
                                break
                            src = "user_confirmed" if val == q["default"] else "user_input"
                            payload = engine.set({q["field"]: val}, source=src, commit_ssot=False)
                            if payload.get("status") == "COMPLETE":
                                break
                            continue

                        choices = f" [{'/'.join(str(c) for c in q['choices'])}]" if q.get("choices") else ""
                        origin = f", from {q['suggested_from']}" if q.get("suggested_from") else ""
                        if q.get("help"):
                            output_fn(f"  {style.dim(q['help'])}")
                        prompt_text = f"  {q['prompt']}{choices} (default: {q['default']}{origin}): "
                        while True:
                            raw = input_fn(prompt_text).strip()
                            lowered = raw.lower()
                            if lowered in {"q", "quit"}:
                                output_fn("\nPaused — progress saved in reports/ (project state not modified).")
                                return payload
                            if lowered == "back" and prev_id:
                                payload = engine.reopen_section(prev_id, commit_ssot=False)
                                last_section_id = None
                                jumped_back = True
                                break
                            if lowered == "batch":
                                use_step_mode = False
                                switched_to_batch = True
                                break
                            if raw == "":
                                val = q["default"]
                                src = "user_confirmed"
                            else:
                                val = raw
                                src = "user_input"
                            try:
                                payload = engine.set({q["field"]: val}, source=src, commit_ssot=False)
                                break
                            except ValueError as exc:
                                output_fn(f"  {style.red('Invalid input:')} {exc}")
                        if jumped_back or switched_to_batch or payload.get("status") == "COMPLETE":
                            break
                    continue

                break

            _print_resolved(payload, output_fn, style)

            if payload.get("status") != "COMPLETE":
                return payload

            if not confirm_before_save:
                payload = engine.commit()
                output_fn(
                    f"\n{style.bold_green('COMPLETE')} — Saved to "
                    f"{payload.get('ssot_updated', engine.store.target_path)}"
                )
                output_fn(f"Run 'aeckit module {engine.module.name} trace' to inspect full provenance & citations.")
                return payload

            # Final Review & Save screen with 100% progress bar
            sections = payload.get("sections") or sections
            output_fn("")
            if sections:
                output_fn(format_progress_bar(sections, style=style))
            for line in _render_box(
                [f"FINAL REVIEW — {engine.module.name}", f"Target: {engine.store.target_path}"],
                style,
            ):
                output_fn(line)
            for line in _format_outputs_lines(payload.get("outputs") or {}, style=style):
                output_fn(line)

            if use_selector:
                review_opts: List[Tuple[Any, str]] = [("save", f"Save to {engine.store.target_path}")]
                for idx, sec in enumerate(sections, start=1):
                    review_opts.append((f"edit:{sec['id']}", f"Edit [{idx}] {sec['title']}"))
                review_opts.append(("quit", "Exit without saving (keep draft in reports/)"))
                output_fn("")
                act, val = prompt_select(
                    title="Final review",
                    options=review_opts,
                    default_value="save",
                    has_default=True,
                    style=style,
                )
                if act == "select" and val == "save":
                    payload = engine.commit()
                    output_fn(
                        f"\n{style.bold_green('✓ COMPLETE')} — Saved to "
                        f"{payload.get('ssot_updated', engine.store.target_path)}"
                    )
                    output_fn(f"Run 'aeckit module {engine.module.name} trace' to inspect full provenance & citations.")
                    return payload
                if act == "select" and isinstance(val, str) and val.startswith("edit:"):
                    sec_id = val.split(":", 1)[1]
                    payload = engine.reopen_section(sec_id, commit_ssot=False)
                    last_section_id = None
                    continue
                output_fn("\nExited without modifying project state (draft saved in reports/).")
                return payload

            if sections:
                sec_menu = ", ".join(f"{i}={s['title']}" for i, s in enumerate(sections, start=1))
                output_fn(f"\n{style.dim('Sections: ' + sec_menu)}")
                prompt_save = f"Save to {engine.store.target_path}? [Y / 1-{len(sections)} to edit / q]: "
            else:
                prompt_save = f"\nSave to {engine.store.target_path}? [Y/n]: "

            decision = input_fn(prompt_save).strip().lower()
            if decision in {"", "y", "yes"}:
                payload = engine.commit()
                output_fn(
                    f"\n{style.bold_green('✓ COMPLETE')} — Saved to "
                    f"{payload.get('ssot_updated', engine.store.target_path)}"
                )
                output_fn(f"Run 'aeckit module {engine.module.name} trace' to inspect full provenance & citations.")
                return payload
            if sections and decision.isdigit() and 1 <= int(decision) <= len(sections):
                sec_id = sections[int(decision) - 1]["id"]
                payload = engine.reopen_section(sec_id, commit_ssot=False)
                last_section_id = None
                continue

            output_fn("\nExited without modifying project state (draft saved in reports/).")
            return payload
    finally:
        spinner.stop(success=False)
        engine.on_event = prev_on_event
