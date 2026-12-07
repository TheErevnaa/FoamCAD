# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-1591 (plain CPython): FoamCAD's interpreter must give Python objects the mimalloc allocator.

With pymalloc, a 1 MiB arena goes back to the system only when every block in it is free. The few
objects that outlive each document (notices, caches, interned names) pinned the arenas of the
document's peak, so private bytes climbed with every open/close: ERE-3 q19 airliner cycle, 14 cycles,
+12.9 MiB/cycle with pymalloc against +0.7 with mimalloc (lane G run 4, b9_full0 vs b14_mi). The
interpreter starts from an isolated config that ignores PYTHONMALLOC, so the choice has to be made
in initInterpreter's PyPreConfig before Python initializes."""
import re
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parents[3]
INTERPRETER = SRC / "Base" / "Interpreter.cpp"


def init_interpreter_body():
    """The body of the initInterpreter that the supported Python (3.11 or later) compiles."""
    text = INTERPRETER.read_text(encoding="utf-8")
    newer = text[text.index("#if PY_VERSION_HEX < 0x030b0000"):]
    newer = newer[newer.index("#else"):]
    start = newer.index("void initInterpreter(int argc, char* argv[])")
    return newer[start:newer.index("Py_InitializeFromConfig(&config)", start) + 40]


class MimallocByDefault(unittest.TestCase):
    def setUp(self):
        self.body = init_interpreter_body()

    def test_mimalloc_is_set_before_python_starts(self):
        default = self.body.index("preconfig.allocator = PYMEM_ALLOCATOR_MIMALLOC;")
        preinit = self.body.index("Py_PreInitialize(&preconfig)")
        init = self.body.index("Py_InitializeFromConfig(&config)")
        self.assertLess(default, preinit)
        self.assertLess(preinit, init)

    def test_the_default_does_not_depend_on_the_environment(self):
        # set outside the PYTHONMALLOC branch: an unset variable must still give mimalloc
        default = self.body.index("preconfig.allocator = PYMEM_ALLOCATOR_MIMALLOC;")
        env = self.body.index('getenv("PYTHONMALLOC")')
        self.assertLess(default, env)
        self.assertIsNone(re.search(r'getenv\("PYTHONMALLOC"\)\)\s*\{\s*PyPreConfig', self.body))

    def test_pymalloc_and_malloc_stay_selectable_for_ab_runs(self):
        self.assertIn('std::strcmp(allocator, "pymalloc") == 0', self.body)
        self.assertIn("PYMEM_ALLOCATOR_PYMALLOC", self.body)
        self.assertIn('std::strcmp(allocator, "malloc") == 0', self.body)
        self.assertIn("PYMEM_ALLOCATOR_MALLOC", self.body)


if __name__ == "__main__":
    unittest.main()
