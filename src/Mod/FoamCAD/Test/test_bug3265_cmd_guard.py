# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3265: prop_root_fillet_native_check runs its main() under FoamCADCmd.

FoamCADCmd runs a script as a module named after its file, with a module spec, so a guard of
``__name__ == "__main__" or __spec__ is None`` never fires there and the check printed only the banner and
exited 0. The guard is evaluated here (from the file's own source) in the three ways the check is run.
"""

import ast
import unittest
from pathlib import Path

CHECK = Path(__file__).resolve().parent / "prop_root_fillet_native_check.py"


def _guard(path: Path) -> ast.expr:
    """The test of the file's last top-level ``if`` that names ``__name__``."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    guards = [node.test for node in tree.body if isinstance(node, ast.If)
              and any(isinstance(n, ast.Name) and n.id == "__name__" for n in ast.walk(node.test))]
    if not guards:
        raise AssertionError(f"{path.name} has no __name__ guard")
    return guards[-1]


def _fires(test: ast.expr, name: str, spec) -> bool:
    code = compile(ast.Expression(body=test), "<guard>", "eval")
    scope = {"__name__": name, "__spec__": spec}
    return bool(eval(code, {"globals": lambda: scope, **scope}))  # noqa: S307 - the file's own guard expression


class CmdGuardTest(unittest.TestCase):
    def test_the_guard_fires_under_foamcadcmd(self):
        self.assertTrue(_fires(_guard(CHECK), CHECK.stem, object()))

    def test_the_guard_still_fires_as_a_script_and_under_run_checks(self):
        test = _guard(CHECK)
        self.assertTrue(_fires(test, "__main__", object()))
        self.assertTrue(_fires(test, "anything", None))

    def test_the_guard_does_not_fire_when_imported_under_another_name(self):
        self.assertFalse(_fires(_guard(CHECK), "Test.prop_root_fillet_native_check", object()))


if __name__ == "__main__":
    unittest.main()
