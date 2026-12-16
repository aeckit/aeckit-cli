import argparse
import sys
import json
from pathlib import Path
from typing import List, Optional
from .core.orchestrator import Orchestrator
from .runtime import (
    PROVENANCE_SOURCES,
    SKILL_TARGETS,
    ModuleEngine,
    StateStore,
    discover_modules,
    format_next_payload,
    format_trace_payload,
    get_module,
    run_wizard,
    sync_skills,
)

def load_config():
    config_path = Path(".aeckit")
    if config_path.exists():
        try:
            with open(config_path, "r") as f:
                return json.load(f)
        except Exception:
            return {}
    return {}

def save_config(config):
    config_path = Path(".aeckit")
    with open(config_path, "w") as f:
        json.dump(config, f, indent=2)
    print(f"Saved configuration to {config_path.absolute()}")

def _emit_error(message: str, as_json: bool = False) -> None:
    if as_json:
        print(json.dumps({"error": message}, indent=2))
    else:
        print(f"Error: {message}")
    sys.exit(1)


def _extra_module_dirs(company: Optional[str], project: Optional[str], base_path: str) -> List[Path]:
    extra: List[Path] = []
    if company and project:
        project_modules = Path(base_path) / company / project / "modules"
        if project_modules.exists():
            extra.append(project_modules)
    return extra


def _handle_module_command(args: argparse.Namespace, config: dict) -> None:
    company = args.company or config.get("company")
    project = args.project or config.get("project")
    extra_dirs = _extra_module_dirs(company, project, args.base_path)
    as_json = bool(args.json)

    if args.target == "list" and args.action is None:
        discovered = discover_modules(modules_dir=args.modules_dir, extra_dirs=extra_dirs)
        items = [entry.to_metadata_dict() for _, entry in sorted(discovered.items())]
        if as_json:
            print(json.dumps({"modules": items}, indent=2))
            return
        if not items:
            print("No skill modules found.")
            return
        print("Skill Modules:")
        for item in items:
            std = f" ({item['standard']})" if item["standard"] else ""
            print(f"  - {item['name']} v{item['version']}{std} [{item['source']}]")
        return

    if not args.action:
        _emit_error(
            f"Missing action for module '{args.target}'. Expected one of: init, next, set, trace, wizard, skill.",
            as_json=as_json,
        )

    try:
        discovered_entry = get_module(args.target, modules_dir=args.modules_dir, extra_dirs=extra_dirs)
    except (KeyError, ValueError, TypeError) as exc:
        _emit_error(str(exc), as_json=as_json)

    mod = discovered_entry.module

    if args.action == "skill":
        skill_text = mod.read_skill_text()
        if skill_text is None:
            _emit_error(f"Module '{mod.name}' does not provide a SKILL.md file.", as_json=as_json)
        if as_json:
            print(json.dumps({"module": mod.name, "skill_path": str(mod.skill_path), "content": skill_text}, indent=2))
        else:
            print(skill_text)
        return

    store = StateStore(
        company_id=company,
        project_id=project,
        base_path=args.base_path,
        state_file=args.state,
    )
    try:
        _ = store.target_path
    except ValueError as exc:
        _emit_error(str(exc), as_json=as_json)

    engine = ModuleEngine(mod, store)

    try:
        if args.action == "init":
            payload = engine.init()
            print(json.dumps(payload, indent=2) if as_json else format_next_payload(payload))
        elif args.action == "next":
            payload = engine.next()
            print(json.dumps(payload, indent=2) if as_json else format_next_payload(payload))
        elif args.action == "set":
            if not args.patch:
                _emit_error("Must provide --patch '<json>' for 'set' action.", as_json=as_json)
            try:
                patch_data = json.loads(args.patch)
            except json.JSONDecodeError as exc:
                _emit_error(f"Invalid JSON in --patch: {exc}", as_json=as_json)
            payload = engine.set(patch_data, source=args.source, ref=args.ref, notes=args.notes)
            print(json.dumps(payload, indent=2) if as_json else format_next_payload(payload))
        elif args.action == "trace":
            payload = engine.trace()
            print(json.dumps(payload, indent=2) if as_json else format_trace_payload(payload))
        elif args.action == "wizard":
            run_wizard(engine, step_by_step=bool(args.step_by_step))
    except ValueError as exc:
        _emit_error(str(exc), as_json=as_json)


def _handle_skills_command(args: argparse.Namespace, config: dict) -> None:
    company = args.company or config.get("company")
    project = args.project or config.get("project")
    extra_dirs = _extra_module_dirs(company, project, args.base_path)
    as_json = bool(args.json)

    if args.action == "sync":
        if not args.target:
            _emit_error("Must provide --target for 'skills sync'.", as_json=as_json)
        discovered = discover_modules(modules_dir=args.modules_dir, extra_dirs=extra_dirs)
        try:
            installed = sync_skills(discovered, target=args.target, dest_root=args.dest)
        except ValueError as exc:
            _emit_error(str(exc), as_json=as_json)

        if as_json:
            print(json.dumps({"target": args.target, "installed": installed}, indent=2))
        else:
            if not installed:
                print("No module SKILL.md files found to sync.")
            else:
                print(f"Synced {len(installed)} skill(s) for '{args.target}':")
                for item in installed:
                    print(f"  - {item['module']} -> {item['installed_path']}")


def main(argv: Optional[List[str]] = None):
    parser = argparse.ArgumentParser(
        prog="aeckit",
        description="aeckit CLI: The Operating System for AEC",
        epilog="For full documentation, visit: https://github.com/aeckit/aeckit-cli/blob/main/DOCUMENTATION.md"
    )
    
    subparsers = parser.add_subparsers(dest="command", required=True)
    
    # "flow" subcommand
    flow_parser = subparsers.add_parser("flow", help="Run an engineering workflow")
    flow_parser.add_argument("workflow", help="Name of the workflow to run")
    flow_parser.add_argument("--company", help="Company ID (overrides config)")
    flow_parser.add_argument("--project", help="Project ID (overrides config)")
    flow_parser.add_argument("--dry-run", action="store_true", help="Run workflow without saving SSoT updates")
    flow_parser.add_argument("--snapshot", action="store_true", help="Create a snapshot before running")
    flow_parser.add_argument("--base-path", default="companies", help="Base path for data")
    flow_parser.add_argument("--scripts-dir", default="scripts", help="Path to global scripts directory")

    # "config" subcommand
    config_parser = subparsers.add_parser("config", help="Manage default configuration")
    config_parser.add_argument("action", choices=["set", "show"], help="Config action to perform")
    config_parser.add_argument("--company", help="Set default company ID (for 'set' action)")
    config_parser.add_argument("--project", help="Set default project ID (for 'set' action)")
    
    # "company" subcommand
    company_parser = subparsers.add_parser("company", help="Manage companies")
    company_parser.add_argument("action", choices=["list", "create"], help="Action to perform")
    company_parser.add_argument("--name", help="Company name (required for create)")
    company_parser.add_argument("--base-path", default="companies", help="Base path for data")

    # "project" subcommand
    project_parser = subparsers.add_parser("project", help="Manage projects")
    project_parser.add_argument("action", choices=["list", "show", "create"], help="Action to perform")
    project_parser.add_argument("--name", help="Project name (required for create)")
    project_parser.add_argument("--company", help="Company ID (overrides config)")
    project_parser.add_argument("--project", help="Project ID (required for show, overrides config)")
    project_parser.add_argument("--base-path", default="companies", help="Base path for data")

    # "workflow" subcommand
    workflow_parser = subparsers.add_parser("workflow", help="Manage workflows")
    workflow_parser.add_argument("action", choices=["list", "show"], help="Action to perform")
    workflow_parser.add_argument("--company", help="Company ID (overrides config)")
    workflow_parser.add_argument("--project", help="Project ID (overrides config)")
    workflow_parser.add_argument("--workflow", help="Workflow name (required for show)")
    workflow_parser.add_argument("--base-path", default="companies", help="Base path for data")

    # "module" subcommand
    module_parser = subparsers.add_parser("module", help="Discover and run skill modules")
    module_parser.add_argument("target", help="'list' or the skill module name")
    module_parser.add_argument(
        "action",
        nargs="?",
        choices=["init", "next", "set", "trace", "wizard", "skill"],
        help="Module action to perform",
    )
    module_parser.add_argument("--company", help="Company ID (overrides config)")
    module_parser.add_argument("--project", help="Project ID (overrides config)")
    module_parser.add_argument("--base-path", default="companies", help="Base path for data")
    module_parser.add_argument("--modules-dir", default="modules", help="Path to local skill modules directory")
    module_parser.add_argument(
        "--state",
        help="Path to a standalone project JSON file or project directory (bypasses company/project config)",
    )
    module_parser.add_argument("--patch", help="JSON patch string for 'set' action")
    module_parser.add_argument(
        "--source",
        default="user_input",
        choices=list(PROVENANCE_SOURCES),
        help="Provenance source tag for 'set' action",
    )
    module_parser.add_argument("--ref", default="", help="Optional reference note for 'set' action")
    module_parser.add_argument("--notes", default="", help="Optional notes for 'set' action")
    module_parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON output")
    module_parser.add_argument(
        "--step-by-step",
        action="store_true",
        help="Prompt one question at a time during 'wizard' instead of section-batch confirmation",
    )

    # "skills" subcommand
    skills_parser = subparsers.add_parser("skills", help="Manage agent SKILL.md files from skill modules")
    skills_parser.add_argument("action", choices=["sync"], help="Action to perform")
    skills_parser.add_argument(
        "--target",
        choices=sorted(SKILL_TARGETS.keys()),
        help="Target agent directory (claude, gemini, cursor)",
    )
    skills_parser.add_argument("--dest", help="Destination workspace root (defaults to current directory)")
    skills_parser.add_argument("--company", help="Company ID (overrides config)")
    skills_parser.add_argument("--project", help="Project ID (overrides config)")
    skills_parser.add_argument("--base-path", default="companies", help="Base path for data")
    skills_parser.add_argument("--modules-dir", default="modules", help="Path to local skill modules directory")
    skills_parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON output")

    args = parser.parse_args(argv)

    config = load_config()

    if args.command == "config":
        if args.action == "set":
            if args.company:
                config["company"] = args.company
            if args.project:
                config["project"] = args.project
            save_config(config)
        elif args.action == "show":
            if not config:
                print("No configuration found. Use 'aeckit config set' to create one.")
            else:
                print(json.dumps(config, indent=2))
                
    elif args.command == "company":
        if args.action == "list":
            base = Path(args.base_path)
            if base.exists():
                companies = [d.name for d in base.iterdir() if d.is_dir() and not d.name.startswith(".")]
                print("Companies:\n" + "\n".join(f"  - {c}" for c in companies))
            else:
                print(f"Directory {base} does not exist.")
        elif args.action == "create":
            if not args.name:
                print("Error: Must provide --name to create a company.")
                sys.exit(1)
            comp_path = Path(args.base_path) / args.name
            if comp_path.exists():
                print(f"Error: Company '{args.name}' already exists.")
                sys.exit(1)
            comp_path.mkdir(parents=True)
            print(f"Successfully created company '{args.name}'.")
                
    elif args.command == "project":
        company = args.company or config.get("company")
        if not company:
            print("Error: Missing company. Set via config or --company.")
            sys.exit(1)
            
        if args.action == "list":
            comp_path = Path(args.base_path) / company
            if comp_path.exists():
                projects = [d.name for d in comp_path.iterdir() if d.is_dir() and not d.name.startswith(".")]
                print(f"Projects in {company}:\n" + "\n".join(f"  - {p}" for p in projects))
            else:
                print(f"Company {company} not found.")
        elif args.action == "show":
            project = args.project or config.get("project")
            if not project:
                print("Error: Missing project.")
                sys.exit(1)
            from .core.adapter import Project
            with Project(company_id=company, project_id=project, base_path=args.base_path, dry_run=True) as p:
                if p.data:
                    print(json.dumps(p.data, indent=2))
                else:
                    print("No project data found.")
        elif args.action == "create":
            if not args.name:
                print("Error: Must provide --name to create a project.")
                sys.exit(1)
                
            comp_path = Path(args.base_path) / company
            if not comp_path.exists():
                print(f"Error: Company '{company}' does not exist. Use 'aeckit company create --name {company}' first.")
                sys.exit(1)
                
            proj_path = comp_path / args.name
            if proj_path.exists():
                print(f"Error: Project '{args.name}' already exists in company '{company}'.")
                sys.exit(1)
            
            proj_path.mkdir(parents=True)
            (proj_path / "reports").mkdir()
            (proj_path / "history").mkdir()
            
            project_data = {"id": args.name, "name": args.name, "address": ""}
            with open(proj_path / "project.json", "w") as f:
                json.dump(project_data, f, indent=4)
                
            with open(proj_path / "workflow.json", "w") as f:
                json.dump({}, f, indent=4)
                
            print(f"Successfully created project '{args.name}' with project.json and workflow.json.")
                    
    elif args.command == "workflow":
        company = args.company or config.get("company")
        project = args.project or config.get("project")
        if not company or not project:
            print("Error: Missing company or project. Set via config or flags.")
            sys.exit(1)
            
        workflow_file = Path(args.base_path) / company / project / "workflow.json"
        if not workflow_file.exists():
            print("No workflow.json found for this project.")
            sys.exit(1)
            
        with open(workflow_file, 'r') as f:
            wf_data = json.load(f)
            
        if args.action == "list":
            print(f"Workflows in {project}:\n" + "\n".join(f"  - {w}" for w in wf_data.keys()))
        elif args.action == "show":
            wf = args.workflow
            if not wf:
                print("Error: Must provide --workflow to show.")
                sys.exit(1)
            if wf in wf_data:
                print(f"Steps for {wf}:\n" + "\n".join(f"  {i+1}. {step}" for i, step in enumerate(wf_data[wf])))
            else:
                print(f"Workflow '{wf}' not found.")
                
    elif args.command == "flow":
        company = args.company or config.get("company")
        project = args.project or config.get("project")
        
        if not company or not project:
            print("Error: Missing company or project. Use --company and --project flags, or set them via 'aeckit config set'")
            sys.exit(1)
            
        orchestrator = Orchestrator(scripts_dir=args.scripts_dir, base_path=args.base_path)
        orchestrator.run_workflow(
            company_id=company,
            project_id=project,
            workflow_name=args.workflow,
            dry_run=args.dry_run,
            snapshot=args.snapshot
        )

    elif args.command == "module":
        _handle_module_command(args, config)

    elif args.command == "skills":
        _handle_skills_command(args, config)

if __name__ == "__main__":
    main()
