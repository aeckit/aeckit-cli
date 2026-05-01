import ast
from pathlib import Path
from typing import Set

class ScriptScanner:
    """
    Statically analyzes a 'Pure Python' AEC script to detect which 
    project data fields it requires.
    """
    
    @staticmethod
    def get_required_inputs(script_path: Path) -> Set[str]:
        """
        Parses the script AST to find building['key'] or building.get('key') calls.
        """
        with open(script_path, "r") as f:
            tree = ast.parse(f.read())

        dependencies = set()

        for node in ast.walk(tree):
            # Pattern 1: building['key'] (Subscript)
            if isinstance(node, ast.Subscript):
                if isinstance(node.value, ast.Name) and node.value.id == "building":
                    if isinstance(node.slice, ast.Constant): # Python 3.9+
                        dependencies.add(node.slice.value)
                    elif isinstance(node.slice, ast.Index) and isinstance(node.slice.value, ast.Constant):
                        dependencies.add(node.slice.value.value)

            # Pattern 2: building.get('key') (Call)
            if isinstance(node, ast.Call):
                if isinstance(node.func, ast.Attribute):
                    if isinstance(node.func.value, ast.Name) and node.func.value.id == "building":
                        if node.func.attr == "get" and node.args:
                            arg = node.args[0]
                            if isinstance(arg, ast.Constant):
                                dependencies.add(arg.value)

        return dependencies
