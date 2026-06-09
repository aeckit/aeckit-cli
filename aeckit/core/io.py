import json
from pathlib import Path
from typing import Union

class JSONHandler:
    """Handles reading from and writing updates back to the project configuration file."""
    
    def __init__(self, base_path: Union[str, Path] = "companies"):
        self.base_path = Path(base_path)

    def get_project_path(self, company_id: str, project_id: str) -> Path:
        """Resolves the path for a specific company and project. 
        Checks for building.json first, then project.json.
        """
        dir_path = self.base_path / company_id / project_id
        b_path = dir_path / "building.json"
        p_path = dir_path / "project.json"
        
        if b_path.exists():
            return b_path
        if p_path.exists():
            return p_path
        return b_path # Default to building.json for new projects

    def load_data(self, company_id: str, project_id: str) -> dict:
        """Loads project data from the JSON file."""
        file_path = self.get_project_path(company_id, project_id)
        if not file_path.exists():
            # If neither exists, raise an error with the expected paths
            raise FileNotFoundError(f"No building.json or project.json found in {file_path.parent}")
        
        with open(file_path, 'r') as f:
            return json.load(f)

    def save_data(self, data: dict, company_id: str, project_id: str):
        """Saves project data back to the JSON file."""
        file_path = self.get_project_path(company_id, project_id)
        
        # Ensure directory exists
        file_path.parent.mkdir(parents=True, exist_ok=True)
        
        with open(file_path, 'w') as f:
            json.dump(data, f, indent=4)
            
    @staticmethod
    def load_from_file(file_path: Union[str, Path]) -> dict:
        """Directly loads project data from a given file path."""
        with open(file_path, 'r') as f:
            return json.load(f)

    @staticmethod
    def save_to_file(data: dict, file_path: Union[str, Path]):
        """Directly saves project data to a given file path."""
        file_path = Path(file_path)
        file_path.parent.mkdir(parents=True, exist_ok=True)
        with open(file_path, 'w') as f:
            json.dump(data, f, indent=4)
