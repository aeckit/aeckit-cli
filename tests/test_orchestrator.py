import unittest
import tempfile
import json
from pathlib import Path
from aeckit.core.orchestrator import Orchestrator

class TestOrchestrator(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.base_path = Path(self.temp_dir.name)
        
        # Create a mock company & project directory
        self.proj_dir = self.base_path / "demo" / "creston"
        self.proj_dir.mkdir(parents=True)
        
        # Create project.json
        self.project_json = self.proj_dir / "project.json"
        self.initial_data = {"id": "C-1", "name": "Creston", "address": "123 Main St"}
        with open(self.project_json, "w") as f:
            json.dump(self.initial_data, f)
            
        # Create workflow.json
        self.workflow_json = self.proj_dir / "workflow.json"
        self.workflow_data = {"test_flow": ["step1.py", "step2.py"]}
        with open(self.workflow_json, "w") as f:
            json.dump(self.workflow_data, f)
            
        # Create a scripts directory
        self.scripts_dir = self.base_path / "scripts"
        self.scripts_dir.mkdir()
        
        # Create rule step 1: needs address, outputs latitude
        self.step1_content = """
def step1(project_data):
    address = project_data.get("address")
    return {
        "analysis_type": "step1",
        "latitude": 45.0,
        "project_updates": {
            "latitude": 45.0
        }
    }
"""
        with open(self.scripts_dir / "step1.py", "w") as f:
            f.write(self.step1_content)
            
        # Create rule step 2: needs latitude, outputs longitude
        self.step2_content = """
def step2(project_data):
    lat = project_data.get("latitude")
    return {
        "analysis_type": "step2",
        "longitude": -120.0,
        "building_updates": {
            "longitude": -120.0
        }
    }
"""
        with open(self.scripts_dir / "step2.py", "w") as f:
            f.write(self.step2_content)
            
        self.orchestrator = Orchestrator(scripts_dir=str(self.scripts_dir), base_path=str(self.base_path))
        
    def tearDown(self):
        self.temp_dir.cleanup()
        
    def test_run_workflow_successful(self):
        self.orchestrator.run_workflow("demo", "creston", "test_flow")
        
        # Verify that project.json was updated with step1 and step2 outputs
        with open(self.project_json, "r") as f:
            updated_data = json.load(f)
        self.assertEqual(updated_data["latitude"], 45.0)
        self.assertEqual(updated_data["longitude"], -120.0)
        
        # Verify reports were saved
        reports_dir = self.proj_dir / "reports"
        self.assertTrue((reports_dir / "step1.json").exists())
        self.assertTrue((reports_dir / "step2.json").exists())
        
    def test_run_workflow_missing_dependency(self):
        # Remove address so step1 dependencies fail
        with open(self.project_json, "w") as f:
            json.dump({"id": "C-1", "name": "Creston"}, f)
            
        # Run workflow, it should halt immediately
        self.orchestrator.run_workflow("demo", "creston", "test_flow")
        
        # Verify no changes or reports were saved
        with open(self.project_json, "r") as f:
            final_data = json.load(f)
        self.assertNotIn("latitude", final_data)
        
        reports_dir = self.proj_dir / "reports"
        self.assertFalse(reports_dir.exists())

if __name__ == "__main__":
    unittest.main()
