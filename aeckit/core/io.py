import json
import os
from pathlib import Path
from typing import Union, Optional
from .models import Building

class JSONHandler:
    """Handles reading from and writing updates back to the building.json file."""
    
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

    def load_building(self, company_id: str, project_id: str) -> Building:
        """Loads a Building model from the JSON file."""
        file_path = self.get_project_path(company_id, project_id)
        if not file_path.exists():
            # If neither exists, raise an error with the expected paths
            raise FileNotFoundError(f"No building.json or project.json found in {file_path.parent}")
        
        with open(file_path, 'r') as f:
            data = json.load(f)
            return Building.model_validate(data)

    def save_building(self, building: Building, company_id: str, project_id: str):
        """Saves a Building model back to the JSON file."""
        file_path = self.get_project_path(company_id, project_id)
        
        # Ensure directory exists
        file_path.parent.mkdir(parents=True, exist_ok=True)
        
        with open(file_path, 'w') as f:
            # Use model_dump to convert Pydantic model to dict, then json.dump
            # exclude_none ensures that empty levels/metadata don't show up
            json.dump(building.model_dump(by_alias=True, exclude_none=True), f, indent=4)
            
    @staticmethod
    def load_from_file(file_path: Union[str, Path]) -> Building:
        """Directly loads a building from a given file path."""
        with open(file_path, 'r') as f:
            data = json.load(f)
            return Building.model_validate(data)

    @staticmethod
    def save_to_file(building: Building, file_path: Union[str, Path]):
        """Directly saves a building to a given file path."""
        file_path = Path(file_path)
        file_path.parent.mkdir(parents=True, exist_ok=True)
        with open(file_path, 'w') as f:
            json.dump(building.model_dump(by_alias=True, exclude_unset=True), f, indent=4)
