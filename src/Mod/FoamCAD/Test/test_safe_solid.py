"""BUG-345: no unguarded `Part.Solid(...)` in foamcad/.

`Part.Solid(x)` with no shell in x throws a raw C++ exception that `except Exception` cannot catch and that
corrupts the interpreter (see foamcad/cad/safe_solid.py).  A call is accepted when its argument is taken straight
from `.Shells[i]` (a shell by construction; an empty list is a plain IndexError) or when it is `solid_from_shell`
itself; any other `Part.Solid(...)` must go through `solid_from_shell`.  Plain CPython: reads the sources only.
"""
import ast
import unittest
from pathlib import Path

MODULE = Path(__file__).resolve().parents[1]
ROOT = MODULE / "foamcad"
#: BUG-413: the lint also covers the GUI and worker-host code, not only foamcad/.
SCAN = (ROOT, MODULE / "Gui", MODULE / "Host")


def _is_shells_item(node):
    """A shell by construction: `x.Shells[i]` or a direct `Part.Shell(...)` call (which raises a Python error
    of its own, catchable, on a bad face list)."""
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "Shell":
        return True
    return (isinstance(node, ast.Subscript) and isinstance(node.value, ast.Attribute) and node.value.attr == "Shells")


def _part_aliases(tree):
    """Names bound to the Part module (`import Part as P`) and to Part.Solid (`from Part import Solid as S`)."""
    modules, solids = set(), set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update((a.asname or a.name) for a in node.names if a.name == "Part")
        elif isinstance(node, ast.ImportFrom) and node.module == "Part":
            solids.update((a.asname or a.name) for a in node.names if a.name == "Solid")
        elif isinstance(node, ast.Assign) and isinstance(node.value, ast.Name) and node.value.id == "Part":
            modules.update(t.id for t in node.targets if isinstance(t, ast.Name))
    return modules, solids


def _is_solid_constructor(call, modules, solids):
    func = call.func
    if isinstance(func, ast.Name):
        return func.id in solids
    if isinstance(func, ast.Attribute) and func.attr == "Solid":
        # Part.Solid, _Part.Solid, an alias, or any receiver expression such as `_part().Solid`.
        return True
    return False


def unguarded_solid_calls(extra_roots=(), only=None):
    found = []
    paths = []
    for root in (*SCAN, *extra_roots):
        paths.extend(sorted(Path(root).rglob("*.py")) if Path(root).is_dir() else [Path(root)])
    for path in paths:
        if path.name == "safe_solid.py" or "__pycache__" in path.parts:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        modules, solids = _part_aliases(tree)
        for node in ast.walk(tree):
            if (isinstance(node, ast.Call) and _is_solid_constructor(node, modules, solids)
                    and not (len(node.args) == 1 and _is_shells_item(node.args[0]))):
                try:
                    shown = path.relative_to(MODULE)
                except ValueError:
                    shown = path
                found.append(f"{shown}:{node.lineno}")
    return found


class SafeSolidTests(unittest.TestCase):
    def test_every_part_solid_call_is_guarded(self):
        self.assertEqual(unguarded_solid_calls(), [],
                         "Part.Solid() on a shape that may hold no shell corrupts the interpreter: "
                         "use foamcad.cad.safe_solid.solid_from_shell")

    def test_the_lint_sees_receivers_and_aliases_it_used_to_miss(self):
        import tempfile
        with tempfile.TemporaryDirectory() as directory:
            sample = Path(directory) / "sample.py"
            sample.write_text(chr(10).join([
                "import Part as P", "from Part import Solid as S", "def f(x, y, z):",
                "    a = P.Solid(x)", "    b = S(y)", "    c = _part().Solid(z)",
                "    d = Part.Solid(x.Shells[0])", "    return a, b, c, d"]), encoding="utf-8")
            found = unguarded_solid_calls(extra_roots=(sample,))
        mine = [f for f in found if f.endswith("sample.py:4") or f.endswith("sample.py:5") or f.endswith("sample.py:6")]
        self.assertEqual(len(mine), 3, found)
        self.assertFalse([f for f in found if f.endswith("sample.py:7")], found)


if __name__ == "__main__":
    unittest.main()
