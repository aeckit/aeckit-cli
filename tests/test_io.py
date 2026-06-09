import unittest
import tempfile
import json
from pathlib import Path
from aeckit.core.io import JSONHandler

class TestJSONHandler(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.base_path = Path(self.temp_dir.name)
        self.handler = JSONHandler(base_path=self.base_path)
        
    def tearDown(self):
        self.temp_dir.cleanup()
        
    def test_get_project_path_fallback(self):
        # Default to building.json for new projects
        path = self.handler.get_project_path("co1", "proj1")
        self.assertEqual(path.name, "building.json")
        
    def test_get_project_path_existing(self):
        proj_dir = self.base_path / "co1" / "proj1"
        proj_dir.mkdir(parents=True)
        
        # If project.json exists, it should resolve to project.json
        project_json = proj_dir / "project.json"
        project_json.touch()
        path = self.handler.get_project_path("co1", "proj1")
        self.assertEqual(path, project_json)
        
    def test_load_and_save_data(self):
        data = {"id": "123", "name": "Test project"}
        self.handler.save_data(data, "co1", "proj1")
        
        loaded = self.handler.load_data("co1", "proj1")
        self.assertEqual(loaded, data)

    def test_load_missing_raises_error(self):
        with self.assertRaises(FileNotFoundError):
            self.handler.load_data("co1", "nonexistent")

    def test_load_and_save_to_file(self):
        file_path = self.base_path / "custom.json"
        data = {"x": 1, "y": 2}
        
        JSONHandler.save_to_file(data, file_path)
        loaded = JSONHandler.load_from_file(file_path)
        self.assertEqual(loaded, data)

if __name__ == "__main__":
    unittest.main()
