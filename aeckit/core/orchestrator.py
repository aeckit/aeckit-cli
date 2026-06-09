import importlib.util
import json
from pathlib import Path
from .adapter import Project
from .report import Report

class Orchestrator:
    """
    The 'Host' for AEC scripts. 
    It loads 'pure' scripts, feeds them project data, 
    and captures their results as formal reports.
    """
    
    def __init__(self, scripts_dir: str = "scripts", base_path: str = "companies"):
        self.scripts_dir = Path(scripts_dir)
        self.base_path = base_path

    def _load_script_logic(self, script_name: str):
        """Loads a script without it needing to import anything."""
        import sys
        if str(self.scripts_dir) not in sys.path:
            sys.path.append(str(self.scripts_dir))
            
        script_path = self.scripts_dir / script_name
        spec = importlib.util.spec_from_file_location("aec_script", script_path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        
        # Look for the primary function (usually named after the file)
        func_name = script_path.stem
        return getattr(module, func_name, getattr(module, "main", None))

    def run_workflow(self, company_id: str, project_id: str, workflow_name: str, dry_run: bool = False, snapshot: bool = False):
        """Executes a chain of pure AEC scripts with dependency validation and optional snapshotting."""
        workflow_file = Path(self.base_path) / company_id / project_id / "workflow.json"
        
        with open(workflow_file, 'r') as f:
            workflow_data = json.load(f)

        script_names = workflow_data[workflow_name]

        # Use the Project adapter to load the data ONCE
        with Project(company_id, project_id, base_path=self.base_path, dry_run=dry_run) as p:
            if snapshot and not dry_run:
                p.snapshot()

            project_data = p.data

            for script_name in script_names:
                print(f"--- Executing: {script_name} ---")
                
                # 1. Pre-flight Dependency Check (Automatic)
                script_path = self.scripts_dir / script_name
                from .scanner import ScriptScanner
                required_keys = ScriptScanner.get_required_inputs(script_path)
                
                # Get available keys from top-level project data
                available_keys = set(project_data.keys())
                missing = required_keys - available_keys

                if missing:
                    print(f"MISSING DATA for {script_name}: {list(missing)}")
                    print(f"Update your project.json to include these fields.")
                    return # Stop the workflow

                # 2. Load and Execute
                logic_func = self._load_script_logic(script_name)
                result = logic_func(project_data)
                
                # 3. Handle Result (Generation of reports AND SSoT updates)
                if result and isinstance(result, dict):
                    # A. Permanent SSoT Update (if explicitly requested)
                    updates = result.get("project_updates") or result.get("building_updates") or result.get("updates")
                    if updates:
                        # Merging logic (top-level keys)
                        for key, value in updates.items():
                            p.data[key] = value
                        
                        # Refresh project_data for subsequent scripts
                        project_data = p.data

                    # B. Report Generation (standard analytical output)
                    analysis_name = result.get("analysis_type", script_name.split('.')[0])
                    report = Report(company_id, project_id, analysis_name, base_path=self.base_path)
                    
                    for key, value in result.items():
                        if key not in ["analysis_type", "project_updates", "building_updates", "updates"]:
                            report.add_result(key, value)
                    
                    report.save()

            if dry_run:
                print("DRY RUN: Project state not saved.")
