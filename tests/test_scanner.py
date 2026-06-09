import unittest
import tempfile
from pathlib import Path
from aeckit.core.scanner import ScriptScanner

class TestScriptScanner(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.base_path = Path(self.temp_dir.name)
        
    def tearDown(self):
        self.temp_dir.cleanup()
        
    def test_scanner_extracts_dependencies(self):
        script_content = """
def main(project_data):
    address = project_data.get("address")
    lat = project_data["latitude"]
    lng = building.get("longitude")
    x = data["height"]
    return {}
"""
        script_file = self.base_path / "test_rule.py"
        with open(script_file, "w") as f:
            f.write(script_content)
            
        dependencies = ScriptScanner.get_required_inputs(script_file)
        self.assertEqual(dependencies, {"address", "latitude", "longitude", "height"})

if __name__ == "__main__":
    unittest.main()
