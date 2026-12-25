# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3286: every Test/*_check.py main guard fires under FoamCADCmd.

FoamCADCmd runs a script as a module named after its file, with a module spec, and argv
``[FoamCADCmd.exe, <script path>]``. A guard of ``__name__ == "__main__" or __spec__ is None`` never fires
there, so the check printed nothing and exited 0. The checks now also fire when argv names their own file;
a sibling check that imports one by its stem (argv names the sibling) still does not run it.

Each file's top-level ``__name__`` guard (with its ``elif`` chain) is evaluated from its own source.
"""

import ast
import types
import unittest
from pathlib import Path

TEST = Path(__file__).resolve().parent
EXE = r"F:\runtime\bin\FoamCADCmd.exe"
# Plain CPython tool reading a GUI run's output folder (see its docstring); FoamCADCmd has nothing for it.
NOT_FOR_FOAMCADCMD = {"commit_redo_gate_check.py"}


def _guards(path: Path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return [node for node in tree.body if isinstance(node, ast.If)
            and any(isinstance(n, ast.Name) and n.id == "__name__" for n in ast.walk(node.test))]


def _fires(node: ast.If, path: Path, name: str, spec, argv) -> bool:
    fake_sys = types.SimpleNamespace(argv=list(argv))

    def is_main(module, *_spec):  # the guard the p38 checks share
        return module == "__main__" or any(Path(a).name == module + ".py" for a in argv)

    scope = {"__name__": name, "__spec__": spec, "__file__": str(path), "Path": Path,
             "FoamApp": object(), "App": object(), "sys": fake_sys,
             "is_main": is_main, "cases": types.SimpleNamespace(wanted_to_run=is_main)}
    builtins = {"__import__": lambda mod, *a, **k: fake_sys if mod == "sys" else __import__(mod, *a, **k),
                "any": any, "str": str, "globals": lambda: scope}
    while True:
        code = compile(ast.Expression(body=node.test), "<guard>", "eval")
        if eval(code, {"__builtins__": builtins, **scope}):  # noqa: S307 - the file's own guard expression
            return True
        if len(node.orelse) == 1 and isinstance(node.orelse[0], ast.If):
            node = node.orelse[0]
            continue
        return False


def _checks():
    # a test_*.py file is a unit test (unittest discover), even one named after the check it tests
    return [p for p in sorted(TEST.glob("*_check.py"))
            if p.name not in NOT_FOR_FOAMCADCMD and not p.name.startswith("test_")]


class CmdGuardTest(unittest.TestCase):
    def test_every_guard_fires_under_foamcadcmd(self):
        blind = []
        for path in _checks():
            for node in _guards(path):
                for argv in ([EXE, str(path)], [EXE, "Test/" + path.name], [EXE, path.name, r"C:\out"]):
                    if not _fires(node, path, path.stem, object(), argv):
                        blind.append(f"{path.name}:{node.lineno} argv={argv[1:]}")
        self.assertEqual(blind, [], "main guards that never fire under FoamCADCmd")

    def test_every_guard_still_fires_as_a_script_and_under_run_checks(self):
        silent = []
        for path in _checks():
            for node in _guards(path):
                if not (_fires(node, path, "__main__", object(), ["python", str(path)])
                        and _fires(node, path, path.stem, None, [str(path), r"C:\out"])):
                    silent.append(f"{path.name}:{node.lineno}")
        self.assertEqual(silent, [])

    def test_a_check_imported_by_a_sibling_does_not_run(self):
        ran = []
        sibling = str(TEST / "some_other_check.py")
        for path in _checks():
            for node in _guards(path):
                if "argv" not in ast.unparse(node.test):
                    continue  # guards of another form (run_unittests_as_check chains, stem lists) are not this row's
                if (_fires(node, path, path.stem, object(), [EXE, sibling])
                        or _fires(node, path, "Test." + path.stem, object(), [EXE, str(path)])):
                    ran.append(f"{path.name}:{node.lineno}")
        self.assertEqual(ran, [])

    def test_the_scan_sees_the_check_files(self):
        self.assertGreater(len(_checks()), 600)


if __name__ == "__main__":
    unittest.main()
