import shutil
from datetime import datetime
from pathlib import Path
from typing import Union, Optional
from .io import JSONHandler
from .models import Building

class Project:
    """
    The primary adapter for Architects/Engineers to interact with a project.
    Acts as a context manager to handle loading and optional saving.
    """
    
    def __init__(self, company_id: str, project_id: str, base_path: Union[str, Path] = "companies", dry_run: bool = False):
        self.company_id = company_id
        self.project_id = project_id
        self.base_path = Path(base_path)
        self.handler = JSONHandler(base_path=self.base_path)
        self.building: Optional[Building] = None
        self.dry_run = dry_run

    def __enter__(self):
        """Loads the project when entering the 'with' block."""
        self.building = self.handler.load_building(self.company_id, self.project_id)
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        """Automatically saves the project when exiting (if no error and NOT in dry-run)."""
        if exc_type is None and self.building and not self.dry_run:
            self.save()

    def snapshot(self):
        """Creates a timestamped copy of project.json in the history/ directory."""
        project_file = self.handler.get_project_path(self.company_id, self.project_id)
        if not project_file.exists():
            return
            
        history_dir = project_file.parent / "history"
        history_dir.mkdir(parents=True, exist_ok=True)
        
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        snapshot_file = history_dir / f"project_{timestamp}.json"
        
        shutil.copy2(project_file, snapshot_file)
        print(f"Snapshot created: history/project_{timestamp}.json")

    def save(self):
        """Manually trigger a save of the current building state."""
        if self.building:
            if self.dry_run:
                print(f"DRY RUN: Skipping save for {self.project_id}")
                return
            self.handler.save_building(self.building, self.company_id, self.project_id)
            print(f"Successfully saved {self.project_id} for {self.company_id}")
