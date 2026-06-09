import unittest
import tempfile
import json
from pathlib import Path
from aeckit.core.adapter import Project

class TestProjectAdapter(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.base_path = Path(self.temp_dir.name)
        
        # Setup pre-existing project data
        self.proj_dir = self.base_path / "demo" / "deck"
        self.proj_dir.mkdir(parents=True)
        self.project_json = self.proj_dir / "project.json"
        self.initial_data = {"id": "D-1", "name": "Deck Project", "value": 10}
        with open(self.project_json, "w") as f:
            json.dump(self.initial_data, f)
            
    def tearDown(self):
        self.temp_dir.cleanup()
        
    def test_context_manager_loads_and_saves(self):
        with Project("demo", "deck", base_path=self.base_path) as p:
            self.assertEqual(p.data, self.initial_data)
            p.data["value"] = 20
            
        # Verify it automatically saved on exit
        with open(self.project_json, "r") as f:
            saved_data = json.load(f)
        self.assertEqual(saved_data["value"], 20)
        
    def test_context_manager_dry_run_skips_save(self):
        with Project("demo", "deck", base_path=self.base_path, dry_run=True) as p:
            p.data["value"] = 99
            
        # Verify it did NOT save on exit because of dry run
        with open(self.project_json, "r") as f:
            saved_data = json.load(f)
        self.assertEqual(saved_data["value"], 10)
        
    def test_snapshot_creation(self):
        p = Project("demo", "deck", base_path=self.base_path)
        p.snapshot()
        
        # Verify that a snapshot was created in history directory
        history_dir = self.proj_dir / "history"
        self.assertTrue(history_dir.exists())
        snapshots = list(history_dir.glob("project_*.json"))
        self.assertEqual(len(snapshots), 1)
        
        with open(snapshots[0], "r") as f:
            snapshot_data = json.load(f)
        self.assertEqual(snapshot_data, self.initial_data)

if __name__ == "__main__":
    unittest.main()
