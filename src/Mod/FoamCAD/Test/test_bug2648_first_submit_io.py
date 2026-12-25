# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2648: once `warm_first_submit` has run, the first routed submit reads nothing from disk.

On b8 the first routed command of a session loaded the capability matrix (`footprint._capabilities`) on the GUI
thread and sat 15.4 s in `Path.resolve` behind a filesystem stall. The GUI now calls `warm_first_submit` from an idle
timer at start (`Gui/job_host.install_workers`). Here every file entry point is recorded and raises during the
submit (the scheduler swallows a footprint error, so the record is what counts): cold, the submit reads; warmed, it
does not. Plain CPython with fakes.
"""
from __future__ import annotations

import ast
import builtins
import contextlib
import io
import os
import pathlib
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from foamcad.facade import footprint as fp  # noqa: E402
from foamcad.sched import scheduler as sched_mod  # noqa: E402
from test_sched_preview import _Executor, _Journal, _command  # noqa: E402

_JOB_HOST = Path(__file__).resolve().parents[1] / "Gui" / "job_host.py"
_BUDGET = "foamcad.compute.budget"


class FileIO(Exception):
    pass


@contextlib.contextmanager
def no_file_io():
    seen = []

    def refuse(*a, **_k):
        seen.append(a[:1])
        raise FileIO("file I/O during the submit")
    with contextlib.ExitStack() as stack:
        for target, name in ((builtins, "open"), (io, "open"), (io, "open_code"), (os, "stat"),
                             (pathlib.Path, "resolve"), (pathlib.Path, "open"), (pathlib.Path, "read_text"),
                             (pathlib.Path, "read_bytes"), (pathlib.Path, "exists")):
            stack.enter_context(mock.patch.object(target, name, refuse))
        yield seen


class _Facade:
    """The real footprint over no document, as `Facade.footprint` computes it."""

    def __init__(self):
        self.journal, self.head, self.document, self.scheduler = _Journal(), "r1", None, None

    def footprint(self, command):
        return fp.footprint(command.command_id, command.params, None)


def _cold():
    fp._capabilities.cache_clear()
    sched_mod._INSTANT[0] = None
    # BUG-2648 r11: the first dispatch imports compute.budget (`Scheduler._threads`). The guard below cannot see a
    # plain import (importlib reads through `_io`, not `io`); it saw this one only when PySide6 was loaded by an
    # earlier test in the process, whose import hook reads each new module's source (inspect.getsource ->
    # linecache -> os.stat). So the module is unloaded here and its presence after the warm-up is asserted.
    sys.modules.pop(_BUDGET, None)
    package = sys.modules.get("foamcad.compute")
    if package is not None and "budget" in vars(package):
        delattr(package, "budget")


class FirstSubmitTests(unittest.TestCase):
    def setUp(self):
        _cold()
        self.addCleanup(_cold)

    def _submit(self):
        # the default `instant` reads instant-ops.json; a region seed is routed, so the footprint is computed
        sched = sched_mod.Scheduler(_Facade(), _Executor())
        return sched.submit(_command("SEM.SELECT_ADJACENT", region="sem-1"))

    def test_cold_first_submit_reads_the_tables(self):
        # the guard sees the I/O: without the warm-up the submit reads the instant table from disk
        with no_file_io() as seen, contextlib.suppress(FileIO):
            self._submit()
        self.assertTrue(seen)

    def test_cold_matrix_alone_is_read_on_the_submit(self):
        sched_mod.instant_ops()   # the instant table warm, the capability matrix not: the footprint reads it
        # The scheduler serialises on a footprint error, so the submit goes on; but with PySide6's import hook in the
        # process the guard also fires inside the fallback's own import and leaves the submit (r11).
        with no_file_io() as seen, contextlib.suppress(FileIO):
            self._submit()
        self.assertTrue(seen)

    def test_warmed_first_submit_does_no_file_io(self):
        seconds = sched_mod.warm_first_submit()
        self.assertGreaterEqual(seconds, 0.0)
        with no_file_io() as seen:
            receipt = self._submit()
        self.assertEqual(seen, [])
        self.assertEqual(receipt.state, "running")   # routed and handed to the executor

    def test_warm_up_fills_both_caches(self):
        sched_mod.warm_first_submit()
        self.assertEqual(fp._capabilities.cache_info().currsize, 1)
        self.assertIsNotNone(sched_mod._INSTANT[0])
        self.assertIn("SEM.SELECT_ADJACENT", sched_mod._INSTANT[0])

    def test_warm_up_loads_what_the_first_dispatch_imports(self):
        self.assertNotIn(_BUDGET, sys.modules)
        self._submit()            # cold: the routed submit's dispatch imports it (Scheduler._threads)
        self.assertIn(_BUDGET, sys.modules)
        _cold()
        sched_mod.warm_first_submit()
        self.assertIn(_BUDGET, sys.modules)


class GuiStartTests(unittest.TestCase):
    def test_install_workers_warms_on_an_idle_timer(self):
        tree = ast.parse(_JOB_HOST.read_text(encoding="utf-8"))
        install = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "_start_workers")  # BUG-4908: install_workers queues it
        text = ast.unparse(install)
        self.assertIn("QtCore.QTimer.singleShot(0, _warm_first_submit)", text)
        warm = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "_warm_first_submit")
        self.assertIn("warm_first_submit()", ast.unparse(warm))


if __name__ == "__main__":
    unittest.main()
