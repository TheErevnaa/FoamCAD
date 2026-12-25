# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2653: the modules ribbon commands import on a first click are read off the GUI thread at GUI start.

On b8 `commands_context._ui` (Edit in Context, box) took 2007 ms on its first click, its GUI stack in
FileLoader.get_data with the disk 99.9 % busy; QueryCapabilities 935 ms on its first click only. GUI start
(`Gui/job_host.install_workers`) now starts `Gui/import_prefetch`, a daemon thread that reads every .pyc once.
Plain CPython.
"""
from __future__ import annotations

import ast
import builtins
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from Gui import import_prefetch as ip  # noqa: E402

_ROOT = Path(__file__).resolve().parents[1]


def _tree(base):
    """Gui/a.py with a .pyc, Gui/sub/b.py without, foamcad/c.py with, Test/t.py (not prefetched)."""
    tag = sys.implementation.cache_tag
    for rel, compiled in (("Gui/a.py", True), ("Gui/sub/b.py", False), ("foamcad/c.py", True),
                          ("Test/t.py", True)):
        path = Path(base, rel)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x = 1\n")
        if compiled:
            pyc = path.parent / "__pycache__" / ("%s.%s.pyc" % (path.stem, tag))
            pyc.parent.mkdir(exist_ok=True)
            pyc.write_bytes(b"\0" * 3000)


class PrefetchTests(unittest.TestCase):
    def test_reads_each_module_once_and_skips_test(self):
        with tempfile.TemporaryDirectory() as base:
            _tree(base)
            opened = []
            real = builtins.open

            def spy(path, *a, **k):
                opened.append(os.path.relpath(path, base).replace(os.sep, "/"))
                return real(path, *a, **k)
            with mock.patch.object(builtins, "open", spy):
                files, size, _s = ip.prefetch(base)
        tag = sys.implementation.cache_tag
        # the .pyc and the source (PySide6's import hook reads the source of each new module, G1 r11)
        self.assertEqual(sorted(opened), sorted(["Gui/__pycache__/a.%s.pyc" % tag, "Gui/a.py", "Gui/sub/b.py",
                                                 "foamcad/__pycache__/c.%s.pyc" % tag, "foamcad/c.py"]))
        self.assertEqual(files, 5)
        self.assertEqual(size, 3000 + 6 + 6 + 3000 + 6)

    def test_the_lazily_imported_command_modules_are_covered(self):
        sources = {os.path.relpath(s, _ROOT).replace(os.sep, "/") for s, _c in ip.module_files(str(_ROOT))}
        for module in ("Gui/context_edit.py", "Gui/panel_query.py", "foamcad/cad/context_edit.py",
                       "foamcad/cad/context_model.py", "Gui/assembly_ui.py"):
            self.assertIn(module, sources)
        self.assertFalse(any(s.startswith(("Test/", "Distribution/")) for s in sources))

    def test_start_runs_once_on_a_daemon_thread(self):
        with tempfile.TemporaryDirectory() as base, mock.patch.object(ip, "_STARTED", [None]):
            _tree(base)
            ran = []
            with mock.patch.object(ip, "prefetch", lambda root: ran.append(threading.current_thread())):
                first = ip.start(base)
                first.join(5)
                self.assertIs(ip.start(base), first)
        self.assertTrue(first.daemon)
        self.assertEqual(ran, [first])
        self.assertIsNot(first, threading.main_thread())


class GuiStartTests(unittest.TestCase):
    def test_install_workers_starts_the_prefetch(self):
        # the old GUI start (BUG-2648 warm-up only) did not: the first click read its modules on the GUI thread
        tree = ast.parse((_ROOT / "Gui" / "job_host.py").read_text(encoding="utf-8"))
        install = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "_start_workers")  # BUG-4908: install_workers queues it
        text = ast.unparse(install)
        self.assertIn("import_prefetch.start()", text)
        # before the scheduled-mode branch: it runs whatever the job mode
        self.assertIsInstance(install.body[1], ast.Expr)
        self.assertIn("import_prefetch.start()", ast.unparse(install.body[1]))


if __name__ == "__main__":
    unittest.main()
