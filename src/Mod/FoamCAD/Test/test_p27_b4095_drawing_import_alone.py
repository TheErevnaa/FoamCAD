"""BUG-4095: every foamcad.drawing module imports first in a fresh interpreter.

foamcad.drawing -> drawing.bom -> cad.assembly_export loads the cad package, whose features module imports
foamcad.drawing back while it is half initialised: test_p27_titleblock_fill failed run on its own and passed only
when an earlier test had imported foamcad.cad first."""

import os
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MODULES = ["foamcad.drawing"] + sorted("foamcad.drawing." + path.stem for path in (ROOT / "foamcad" / "drawing").glob("*.py")
                                       if path.stem != "__init__")


class DrawingImportsAloneTests(unittest.TestCase):
    def test_each_drawing_module_imports_first(self):
        env = dict(os.environ, PYTHONPATH=str(ROOT))
        for name in MODULES:
            with self.subTest(module=name):
                done = subprocess.run([sys.executable, "-c", "import " + name], cwd=str(ROOT), env=env,
                                      capture_output=True, text=True, timeout=300)  # a hang guard, not a speed claim
                self.assertEqual(done.returncode, 0, done.stderr[-2000:])


if __name__ == "__main__":
    unittest.main()
