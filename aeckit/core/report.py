import json
from pathlib import Path
from datetime import datetime
from typing import Dict, Any

class Report:
    """
    Standardizes the output of an analysis process.
    Writes results to a separate 'reports/' directory within the project folder.
    """
    
    def __init__(self, company_id: str, project_id: str, analysis_type: str, base_path: str = "companies"):
        self.company_id = company_id
        self.project_id = project_id
        self.analysis_type = analysis_type
        # Finds the project folder (companies/kobayashi/masuda-residence)
        self.project_dir = Path(base_path) / company_id / project_id
        self.report_dir = self.project_dir / "reports"
        self.report_dir.mkdir(parents=True, exist_ok=True)
        
        self.timestamp = datetime.now().isoformat()
        self.data: Dict[str, Any] = {
            "timestamp": self.timestamp,
            "project_id": self.project_id,
            "analysis_type": self.analysis_type,
            "results": {}
        }

    def add_result(self, key: str, value: Any):
        """Adds a finding to the report."""
        self.data["results"][key] = value

    def save(self):
        """Saves the report as a JSON file named by its analysis type."""
        file_path = self.report_dir / f"{self.analysis_type}.json"
        with open(file_path, 'w') as f:
            json.dump(self.data, f, indent=4)
        print(f"REPORT GENERATED: {file_path}")
