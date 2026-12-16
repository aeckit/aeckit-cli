from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List

import pytest

from aeckit.cli import main
from aeckit.runtime import (
    ComputeResult,
    FieldSpec,
    ModuleEngine,
    ProvenanceField,
    ResolverResult,
    SkillModule,
    StateStore,
    StepSpec,
    TraceEntry,
    discover_modules,
    format_next_payload,
    format_trace_payload,
    get_module,
    run_wizard,
    sync_skills,
)


class SampleCalcModule(SkillModule):
    """Domain-agnostic test module exercising blocking inputs, defaults, resolver, branching, and compute."""

    name = "sample-calc"
    version = "1.0.0"
    standard = "TEST-STD 1.0"
    description = "Generic test skill module."
    ssot_key = "sample_calc"

    def fields(self) -> List[FieldSpec]:
        return [
            FieldSpec("region", "string", "Target region"),
            FieldSpec("tier", "enum", "Service tier", choices=["A", "B"], default="A", ref="STD Table 1"),
            FieldSpec("base_rate", "float", "Custom base rate", exclusive_min=0.0),
            FieldSpec("mode", "enum", "Operating mode", choices=["low", "high"]),
            FieldSpec("apply_bonus", "bool", "Apply extra multiplier?", default=False),
            FieldSpec("bonus_factor", "float", "Bonus multiplier", min_value=1.0),
        ]

    def steps(self) -> List[StepSpec]:
        return [
            StepSpec(
                id="lookup",
                title="Region & Tier Lookup",
                inputs=["region", "tier"],
                resolver=self._resolve_region,
            ),
            StepSpec(
                id="custom_rate",
                title="Custom Base Rate",
                inputs=["base_rate"],
                depends_on=["lookup"],
                skip_if=lambda s: not s.get("needs_custom_rate") and s.get("base_rate") is not None,
            ),
            StepSpec(
                id="mode_step",
                title="Operating Mode",
                inputs=["mode"],
            ),
            StepSpec(
                id="bonus_flag",
                title="Bonus Flag",
                inputs=["apply_bonus"],
            ),
            StepSpec(
                id="bonus_value",
                title="Bonus Factor",
                inputs=["bonus_factor"],
                depends_on=["bonus_flag"],
                skip_if=lambda s: not s.get("apply_bonus"),
            ),
            StepSpec(
                id="finalize",
                title="Finalize Score",
                compute=self._compute,
            ),
        ]

    def _resolve_region(self, state: Dict[str, Any]) -> ResolverResult:
        region = state["region"].lower()
        tier = state["tier"]
        if region == "alpha":
            rate = 10.0 if tier == "A" else 20.0
            return ResolverResult(
                fields={
                    "base_rate": ProvenanceField(rate, "lookup_cached", ref="fixture:alpha"),
                    "needs_custom_rate": ProvenanceField(False, "lookup_cached", ref="fixture:alpha"),
                },
                trace=[TraceEntry("lookup", "base_rate", rate, code_ref="fixture:alpha", source="lookup_cached")],
            )
        return ResolverResult(
            fields={
                "needs_custom_rate": ProvenanceField(True, "lookup_cached", ref="fixture:custom"),
            },
            trace=[TraceEntry("lookup", "needs_custom_rate", True, code_ref="fixture:custom", source="lookup_cached")],
        )

    def _compute(self, state: Dict[str, Any]) -> ComputeResult:
        base = float(state["base_rate"])
        mode_mult = 1.0 if state["mode"] == "low" else 2.0
        bonus = float(state["bonus_factor"]) if state.get("apply_bonus") else 1.0
        total = round(base * mode_mult * bonus, 4)
        outputs = {
            "region": state["region"],
            "tier": state["tier"],
            "base_rate": base,
            "mode": state["mode"],
            "bonus_factor": bonus,
            "total": total,
        }
        return ComputeResult(
            outputs=outputs,
            fields={
                "bonus_factor": ProvenanceField(bonus, "derived", ref="STD Sec. 2"),
                "total": ProvenanceField(total, "derived", ref="STD Eq. 1"),
            },
            trace=[
                TraceEntry(
                    step="finalize",
                    parameter="total",
                    value=total,
                    equation="base_rate * mode_mult * bonus_factor",
                    code_ref="STD Eq. 1",
                )
            ],
        )


def _write_local_module(modules_dir: Path) -> Path:
    mod_dir = modules_dir / "sample_calc"
    mod_dir.mkdir(parents=True)
    (mod_dir / "SKILL.md").write_text("# Sample Calc Skill\nRun `aeckit module sample-calc next --json`.\n", encoding="utf-8")
    (mod_dir / "module.py").write_text(
        """from __future__ import annotations
from aeckit.runtime import ComputeResult, FieldSpec, ProvenanceField, SkillModule, StepSpec, TraceEntry

class LocalDemoModule(SkillModule):
    name = "local-demo"
    version = "0.2.0"
    standard = "DEMO 1.0"
    description = "Minimal local module"
    ssot_key = "local_demo"

    def fields(self):
        return [
            FieldSpec("label", "string", "Item label"),
            FieldSpec("factor", "float", "Scale factor", default=2.0, min_value=1.0),
        ]

    def steps(self):
        return [
            StepSpec("inputs", "Collect Inputs", inputs=["label", "factor"]),
            StepSpec("calc", "Compute", compute=self._compute),
        ]

    def _compute(self, state):
        val = float(state["factor"]) * 10.0
        return ComputeResult(
            outputs={"label": state["label"], "scaled": val},
            fields={"scaled": ProvenanceField(val, "derived", ref="DEMO Eq. 1")},
            trace=[TraceEntry("calc", "scaled", val, code_ref="DEMO Eq. 1")],
        )
""",
        encoding="utf-8",
    )
    return mod_dir


def test_field_spec_validation():
    assert FieldSpec("f", "string", "p").validate_value("  hello ") == "hello"
    assert FieldSpec("f", "bool", "p").validate_value("yes") is True
    assert FieldSpec("f", "bool", "p").validate_value("No") is False
    assert FieldSpec("f", "int", "p", min_value=1, max_value=5).validate_value("3") == 3
    assert FieldSpec("f", "float", "p", exclusive_min=0.0).validate_value("1.5") == 1.5
    assert FieldSpec("f", "enum", "p", choices=["partially_enclosed"]).validate_value("Partially-Enclosed") == "partially_enclosed"

    with pytest.raises(ValueError):
        FieldSpec("f", "int", "p").validate_value(True)
    with pytest.raises(ValueError):
        FieldSpec("f", "float", "p", exclusive_min=0.0).validate_value(0.0)
    with pytest.raises(ValueError):
        FieldSpec("f", "string", "p").validate_value("   ")
    with pytest.raises(ValueError):
        FieldSpec("f", "enum", "p", choices=["A", "B"]).validate_value("C")


def test_engine_ssot_lifecycle_and_projection(tmp_path):
    proj_dir = tmp_path / "companies" / "acme" / "house-1"
    proj_dir.mkdir(parents=True)
    proj_file = proj_dir / "project.json"
    proj_file.write_text(json.dumps({"id": "house-1", "name": "House 1", "owner": "Existing"}), encoding="utf-8")

    store = StateStore(company_id="acme", project_id="house-1", base_path=tmp_path / "companies")
    engine = ModuleEngine(SampleCalcModule(), store)

    init_payload = engine.init()
    assert init_payload["status"] == "NEEDS_INPUT"
    blocking_names = [q["field"] for q in init_payload["blocking_questions"]]
    default_names = [q["field"] for q in init_payload["confirmable_defaults"]]
    # Dependent conditional fields (base_rate, bonus_factor) must stay gated until prerequisites finish
    assert blocking_names == ["region", "mode"]
    assert default_names == ["tier", "apply_bonus"]

    done = engine.set(
        {"region": "alpha", "tier": "A", "mode": "high", "apply_bonus": False},
        source="user_confirmed",
    )
    assert done["status"] == "COMPLETE"
    assert done["resolved"]["base_rate"] == 10.0
    assert done["outputs"]["total"] == 20.0

    # Verify project.json SSoT stays concise: keeps existing keys + clean outputs, NO _modules bloat
    saved = json.loads(proj_file.read_text(encoding="utf-8"))
    assert saved["owner"] == "Existing"
    assert saved["sample_calc"]["total"] == 20.0
    assert "_modules" not in saved

    # Verify full provenance, trace, and resumable state live in reports/sample_calc.json
    report_file = proj_dir / "reports" / "sample_calc.json"
    assert report_file.exists()
    report = json.loads(report_file.read_text(encoding="utf-8"))
    assert report["project_id"] == "house-1"
    assert report["module"] == "sample-calc"
    assert "timestamp" in report
    assert report["fields"]["base_rate"]["source"] == "lookup_cached"
    assert report["fields"]["total"]["source"] == "derived"

    # Verify editing an upstream field in SSoT mode resumes from reports/ and updates project.json
    updated = engine.set({"tier": "B"})
    assert updated["status"] == "COMPLETE"
    assert json.loads(proj_file.read_text(encoding="utf-8"))["sample_calc"]["total"] == 40.0


def test_engine_branching_and_downstream_invalidation(tmp_path):
    state_file = tmp_path / "standalone.json"
    store = StateStore(state_file=state_file)
    engine = ModuleEngine(SampleCalcModule(), store)

    # Complete on alpha/tier A (base_rate=10, total=10)
    res1 = engine.set({"region": "alpha", "tier": "A", "mode": "low", "apply_bonus": False})
    assert res1["status"] == "COMPLETE"
    assert res1["outputs"]["total"] == 10.0

    # Edit upstream tier A -> B: resolver and compute must re-run automatically (base_rate=20, total=20)
    res2 = engine.set({"tier": "B"})
    assert res2["status"] == "COMPLETE"
    assert res2["outputs"]["base_rate"] == 20.0
    assert res2["outputs"]["total"] == 20.0

    # Edit upstream region -> unknown city: resolver unlocks custom_rate branch and clears stale top-level SSoT output
    res3 = engine.set({"region": "custom-zone"})
    assert res3["status"] == "NEEDS_INPUT"
    assert [q["field"] for q in res3["blocking_questions"]] == ["base_rate"]
    disk = json.loads(state_file.read_text(encoding="utf-8"))
    assert "sample_calc" not in disk
    assert "_modules" not in disk

    # Unlock bonus branch too
    res4 = engine.set({"base_rate": 15.0, "apply_bonus": True})
    assert res4["status"] == "NEEDS_INPUT"
    assert [q["field"] for q in res4["blocking_questions"]] == ["bonus_factor"]

    res5 = engine.set({"bonus_factor": 1.5})
    assert res5["status"] == "COMPLETE"
    assert res5["outputs"]["total"] == 22.5
    final_disk = json.loads(state_file.read_text(encoding="utf-8"))
    assert final_disk["sample_calc"]["total"] == 22.5
    assert "_modules" not in final_disk
    assert (tmp_path / "reports" / "standalone" / "sample_calc.json").exists()


def test_engine_atomic_validation_error(tmp_path):
    store = StateStore(state_file=tmp_path / "state.json")
    engine = ModuleEngine(SampleCalcModule(), store)
    engine.init()

    with pytest.raises(ValueError):
        engine.set({"region": "alpha", "tier": "INVALID"})

    # Region must NOT have been partially saved
    trace = engine.trace()
    assert trace["fields"] == {}


def test_wizard_interactive_loop_and_formatters(tmp_path):
    store = StateStore(state_file=tmp_path / "wizard_state.json")
    engine = ModuleEngine(SampleCalcModule(), store)

    # Invalid mode first to test retry loop, then valid mode, then accept defaults, then Final Review Y
    answers = iter(["alpha", "invalid_mode", "low", "Y", "Y"])
    transcript: List[str] = []

    final = run_wizard(engine, input_fn=lambda _: next(answers), output_fn=transcript.append)
    assert final["status"] == "COMPLETE"
    assert final["outputs"]["total"] == 10.0
    assert any("Invalid input" in line for line in transcript)

    formatted_next = format_next_payload(final)
    assert "COMPLETE" in formatted_next
    formatted_trace = format_trace_payload(engine.trace())
    assert "Trace Summary: sample-calc" in formatted_trace
    assert "STD Eq. 1" in formatted_trace


def test_local_discovery_and_skills_sync(tmp_path):
    modules_dir = tmp_path / "modules"
    _write_local_module(modules_dir)

    discovered = discover_modules(modules_dir=modules_dir)
    assert "local-demo" in discovered
    entry = get_module("local-demo", modules_dir=modules_dir)
    assert entry.module.read_skill_text() is not None

    installed = sync_skills(discovered, target="gemini", dest_root=tmp_path)
    assert any(item["module"] == "local-demo" for item in installed)
    installed_file = tmp_path / ".gemini" / "skills" / "local-demo" / "SKILL.md"
    assert installed_file.exists()
    assert "Sample Calc Skill" in installed_file.read_text(encoding="utf-8")

    with pytest.raises(KeyError):
        get_module("nonexistent-mod", modules_dir=modules_dir)
    with pytest.raises(ValueError):
        sync_skills(discovered, target="unknown-agent", dest_root=tmp_path)


def test_cli_module_and_skills_commands(tmp_path, capsys):
    modules_dir = tmp_path / "modules"
    _write_local_module(modules_dir)
    state_file = tmp_path / "cli_state.json"

    # 1. list
    main(["module", "list", "--modules-dir", str(modules_dir), "--json"])
    listed = json.loads(capsys.readouterr().out)
    assert any(m["name"] == "local-demo" for m in listed["modules"])

    # 2. init
    main(["module", "local-demo", "init", "--modules-dir", str(modules_dir), "--state", str(state_file), "--json"])
    init_out = json.loads(capsys.readouterr().out)
    assert init_out["status"] == "NEEDS_INPUT"
    assert init_out["blocking_questions"][0]["field"] == "label"

    # 3. set
    main(
        [
            "module",
            "local-demo",
            "set",
            "--modules-dir",
            str(modules_dir),
            "--state",
            str(state_file),
            "--patch",
            '{"label": "Beam-1", "factor": 3.0}',
            "--source",
            "doc_extracted",
            "--json",
        ]
    )
    set_out = json.loads(capsys.readouterr().out)
    assert set_out["status"] == "COMPLETE"
    assert set_out["outputs"] == {"label": "Beam-1", "scaled": 30.0}

    # 4. trace
    main(["module", "local-demo", "trace", "--modules-dir", str(modules_dir), "--state", str(state_file), "--json"])
    trace_out = json.loads(capsys.readouterr().out)
    assert trace_out["fields"]["label"]["source"] == "doc_extracted"

    # 5. skill
    main(["module", "local-demo", "skill", "--modules-dir", str(modules_dir)])
    assert "Sample Calc Skill" in capsys.readouterr().out

    # 6. skills sync
    main(["skills", "sync", "--target", "claude", "--dest", str(tmp_path), "--modules-dir", str(modules_dir), "--json"])
    sync_out = json.loads(capsys.readouterr().out)
    assert any(item["module"] == "local-demo" for item in sync_out["installed"])
    assert (tmp_path / ".claude" / "skills" / "local-demo" / "SKILL.md").exists()

    # 7. invalid patch JSON returns structured error and exit code 1
    with pytest.raises(SystemExit) as exc_info:
        main(
            [
                "module",
                "local-demo",
                "set",
                "--modules-dir",
                str(modules_dir),
                "--state",
                str(state_file),
                "--patch",
                "{bad json",
                "--json",
            ]
        )
    assert exc_info.value.code == 1
    err_out = json.loads(capsys.readouterr().out)
    assert "Invalid JSON" in err_out["error"]

    # Standalone JSON must remain human-readable with no _modules key
    saved_cli = json.loads(state_file.read_text(encoding="utf-8"))
    assert saved_cli == {"local_demo": {"label": "Beam-1", "scaled": 30.0}}
    assert (tmp_path / "reports" / "cli_state" / "local_demo.json").exists()


def test_cli_state_directory_mode_keeps_project_json_clean(tmp_path, capsys):
    modules_dir = tmp_path / "modules"
    _write_local_module(modules_dir)
    proj_dir = tmp_path / "my-house"
    proj_dir.mkdir()
    proj_file = proj_dir / "project.json"
    proj_file.write_text(json.dumps({"address": "123 Main St"}), encoding="utf-8")

    # Passing --state <dir> resolves to <dir>/project.json + <dir>/reports/<ssot_key>.json
    main(
        [
            "module",
            "local-demo",
            "set",
            "--modules-dir",
            str(modules_dir),
            "--state",
            str(proj_dir),
            "--patch",
            '{"label": "Header-1", "factor": 2.5}',
            "--json",
        ]
    )
    out = json.loads(capsys.readouterr().out)
    assert out["status"] == "COMPLETE"
    assert out["outputs"] == {"label": "Header-1", "scaled": 25.0}

    saved = json.loads(proj_file.read_text(encoding="utf-8"))
    assert saved == {"address": "123 Main St", "local_demo": {"label": "Header-1", "scaled": 25.0}}
    assert "_modules" not in saved
    assert (proj_dir / "reports" / "local_demo.json").exists()


def test_ssot_prefill_sectioned_wizard_back_step_and_review_edit(tmp_path):
    from aeckit.runtime import SectionSpec

    class SectionedDemoModule(SkillModule):
        name = "sectioned-demo"
        version = "1.0.0"
        standard = "DEMO-2026"
        description = "Sectioned TurboTax test module."
        ssot_key = "sectioned_demo"

        def sections(self) -> List[SectionSpec]:
            return [
                SectionSpec("site", "Site Info", "Confirm site address.", defines=("location",)),
                SectionSpec("params", "Design Params", "Confirm factors.", defines=("factor", "total")),
            ]

        def fields(self) -> List[FieldSpec]:
            return [
                FieldSpec("location", "string", "Site address", ssot_paths=("address", "location")),
                FieldSpec("factor", "float", "Design factor", default=2.0, min_value=1.0),
            ]

        def steps(self) -> List[StepSpec]:
            return [
                StepSpec("site_step", "Site", inputs=["location"], section="site"),
                StepSpec("param_step", "Params", inputs=["factor"], depends_on=["site_step"], section="params"),
                StepSpec("calc", "Calc", compute=self._compute),
            ]

        def _compute(self, state: Dict[str, Any]) -> ComputeResult:
            total = round(float(state["factor"]) * 10.0, 2)
            return ComputeResult(
                outputs={"location": state["location"], "factor": float(state["factor"]), "total": total},
                fields={"total": ProvenanceField(total, "derived", ref="DEMO Eq. 1")},
                trace=[TraceEntry("calc", "total", total, code_ref="DEMO Eq. 1")],
            )

    state_file = tmp_path / "project.json"
    state_file.write_text(json.dumps({"address": "5066 Kilauea Ave"}), encoding="utf-8")

    store = StateStore(state_file=state_file)
    engine = ModuleEngine(SectionedDemoModule(), store)

    # 1. init() detects address from project.json and promotes location to confirmable_defaults
    init_out = engine.init(commit_ssot=False)
    assert init_out["blocking_questions"] == []
    assert init_out["active_section"]["id"] == "site"
    assert init_out["confirmable_defaults"][0]["field"] == "location"
    assert init_out["confirmable_defaults"][0]["default"] == "5066 Kilauea Ave"
    assert init_out["confirmable_defaults"][0]["suggested_from"] == "project.json#address"

    # 2. Wizard flow:
    #    - Sec 1: accept suggested address (Y)
    #    - Sec 2: type 'back' -> returns to Sec 1 (accepts previous_input Y)
    #    - Sec 2: type 'step' -> enter 3.0
    #    - Final Review: edit section '2' -> accept step-by-step default (3.0 -> override to 4.0)
    #    - Final Review: 'Y' to commit to project.json
    answers = iter(["Y", "back", "Y", "step", "3.0", "2", "4.0", "Y"])
    transcript: List[str] = []
    final = run_wizard(engine, input_fn=lambda _: next(answers), output_fn=transcript.append)

    assert final["status"] == "COMPLETE"
    assert final["outputs"] == {"location": "5066 Kilauea Ave", "factor": 4.0, "total": 40.0}
    full_text = "\n".join(transcript)
    assert "This module will help you define `sectioned_demo`" in full_text
    assert "project.json#address" in full_text
    assert "FINAL REVIEW" in full_text

    # Verify clean project.json updated only after Final Review Y
    disk = json.loads(state_file.read_text(encoding="utf-8"))
    assert disk["address"] == "5066 Kilauea Ave"
    assert disk["sectioned_demo"]["total"] == 40.0
    assert "_modules" not in disk

    # 3. Re-running wizard on COMPLETE opens Review & Edit menu (Enter exits cleanly)
    re_transcript: List[str] = []
    re_answers = iter([""])
    re_out = run_wizard(engine, input_fn=lambda _: next(re_answers), output_fn=re_transcript.append)
    assert re_out["status"] == "COMPLETE"
    assert any("already COMPLETE" in line for line in re_transcript)


def test_prompt_select_arrow_navigation_and_actions():
    from aeckit.runtime import format_progress_bar, prompt_select

    options = [
        ("standing_seam_metal", "standing_seam_metal"),
        ("asphalt_shingle", "asphalt_shingle"),
        ("membrane_flat", "membrane_flat"),
        ("clay_or_concrete_tile", "clay_or_concrete_tile"),
    ]

    # Start at default (asphalt_shingle, idx 1), press DOWN -> membrane_flat, ENTER -> select
    keys = iter(["DOWN", "ENTER"])
    buf: List[str] = []
    act, val = prompt_select(
        "Roof covering",
        options,
        default_value="asphalt_shingle",
        has_default=True,
        key_reader=lambda: next(keys),
        write_fn=buf.append,
    )
    assert (act, val) == ("select", "membrane_flat")
    assert any("membrane_flat" in chunk for chunk in buf)

    # Wrap around UP from idx 0 -> last option (clay_or_concrete_tile)
    keys2 = iter(["UP", "ENTER"])
    assert prompt_select("Roof covering", options, key_reader=lambda: next(keys2), write_fn=lambda _: None) == (
        "select",
        "clay_or_concrete_tile",
    )

    # Numeric shortcut '2' -> asphalt_shingle
    keys3 = iter(["2"])
    assert prompt_select("Roof covering", options, key_reader=lambda: next(keys3), write_fn=lambda _: None) == (
        "select",
        "asphalt_shingle",
    )

    # Back, Tab (batch), and Quit actions
    assert prompt_select("Roof", options, allow_back=True, key_reader=lambda: "LEFT", write_fn=lambda _: None) == (
        "back",
        None,
    )
    assert prompt_select("Roof", options, allow_batch=True, key_reader=lambda: "TAB", write_fn=lambda _: None) == (
        "batch",
        None,
    )
    assert prompt_select("Roof", options, key_reader=lambda: "q", write_fn=lambda _: None) == ("quit", None)

    # Progress bar renders percentage and status glyphs
    bar = format_progress_bar(
        [
            {"id": "a", "title": "Site", "status": "done"},
            {"id": "b", "title": "Wind", "status": "active"},
            {"id": "c", "title": "Gravity", "status": "pending"},
            {"id": "d", "title": "Seismic", "status": "pending"},
        ]
    )
    assert "25% (1/4)" in bar
    assert "✓ Site" in bar and "● Wind" in bar and "○ Gravity" in bar
