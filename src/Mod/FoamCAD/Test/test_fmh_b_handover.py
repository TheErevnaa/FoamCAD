# SPDX-License-Identifier: LGPL-2.1-or-later
"""PUB.FOAMMESH_HANDOVER: finding FoamMesh.exe and the not-found message (F1), plain CPython. Nothing is launched."""

import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
MOD = os.path.dirname(HERE)
sys.path.insert(0, MOD)

from foamcad.publish import foammesh_handover as ho  # noqa: E402


class Find(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="fmh-b-")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _exe(self, *parts):
        folder = os.path.join(self.tmp, *parts)
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, ho.EXE)
        with open(path, "wb") as handle:
            handle.write(b"MZ")
        return path

    def test_registry_first(self):
        reg = self._exe("reg")
        self._exe("Programs", "FoamMesh")
        env = {"PATH": "", "LOCALAPPDATA": self.tmp}
        self.assertEqual(ho.find_foammesh(env, registry=[reg]), os.path.abspath(reg))

    def test_path_then_known_dir(self):
        on_path = self._exe("onpath")
        known = self._exe("Programs", "FoamMesh")
        self.assertEqual(ho.find_foammesh({"PATH": os.path.dirname(on_path), "LOCALAPPDATA": self.tmp},
                                          registry=[]), os.path.abspath(on_path))
        self.assertEqual(ho.find_foammesh({"PATH": "", "LOCALAPPDATA": self.tmp}, registry=[]),
                         os.path.abspath(known))

    def test_missing_registry_entry_is_skipped(self):
        self.assertIsNone(ho.find_foammesh({"PATH": ""}, registry=[os.path.join(self.tmp, "gone", ho.EXE)]))


class Launch(unittest.TestCase):
    def test_not_found(self):
        result = ho.launch("C:/work/fan.foamcad", exe=None) if ho.find_foammesh() is None else None
        if result is None:
            self.skipTest("FoamMesh is installed on this machine")
        self.assertFalse(result["launched"])
        self.assertEqual(result["message"], "Saved. Open fan.foamcad in FoamMesh with File \u2192 Import.")

    def test_launches_detached_with_import(self):
        calls = []

        def launcher(args, cwd):
            calls.append((args, cwd))

        result = ho.launch("C:/work/fan.foamcad", exe="C:/Apps/FoamMesh/FoamMesh.exe", launcher=launcher)
        self.assertTrue(result["launched"])
        args, cwd = calls[0]
        self.assertEqual(args[:2], ["C:/Apps/FoamMesh/FoamMesh.exe", "--import"])
        self.assertTrue(args[2].endswith("fan.foamcad"))
        self.assertEqual(cwd, "C:/Apps/FoamMesh")

    def test_no_launcher_gives_the_import_message(self):
        """r46 security review: the App side starts no process; without the GUI's launcher the file is saved and
        the message says to import it."""
        with mock.patch.object(ho, "LAUNCHER", None):
            result = ho.launch("C:/work/fan.foamcad", exe="C:/Apps/FoamMesh/FoamMesh.exe")
        self.assertFalse(result["launched"])
        self.assertEqual(result["message"], "Saved. Open fan.foamcad in FoamMesh with File \u2192 Import.")

    def test_start_failure_falls_back_to_the_message(self):
        def launcher(args, cwd):
            raise OSError(2, "not found")

        result = ho.launch("C:/work/fan.foamcad", exe="C:/Apps/FoamMesh.exe", launcher=launcher)
        self.assertFalse(result["launched"])
        self.assertTrue(result["message"].startswith("Saved. Open fan.foamcad in FoamMesh with File"))


class RelayServerHasNoKernel(unittest.TestCase):
    """mcp-live-check: the MCP server .mcp.json starts (--session, so --metadata-only) loaded FoamApp.pyd and
    FoamCADApp.dll because publish.register_all installed the save observer, which imports FoamApp, on a facade
    with no document. The observer is installed only where the facade holds a document."""

    class _Facade:
        def __init__(self, document):
            self.document, self.bound = document, []

        def register(self, operation_id, handler):
            self.bound.append(operation_id)

    def _installs(self, document):
        from foamcad.publish import foammesh_handoff, handlers  # noqa: PLC0415

        with mock.patch.object(foammesh_handoff, "install_observer") as install:
            facade = self._Facade(document)
            handlers.register_all(facade)
        self.assertIn("PUB.FOAMMESH_HANDOVER", facade.bound)
        return install.called

    def test_no_document_installs_no_observer(self):
        self.assertFalse(self._installs(None))

    def test_a_bound_document_installs_it(self):
        self.assertTrue(self._installs(mock.Mock(Name="Doc")))


class HandoverRunsInTheGuiProcess(unittest.TestCase):
    """mcp-live-fix1 (r49): PUB.FOAMMESH_HANDOVER was routed to a headless scheduler worker, where LAUNCHER is None
    (and PATH is the worker's), so from the ribbon and over MCP it answered launched:false and FoamMesh never
    started. Only the GUI process holds the Qt launcher, so the op is pinned there like CAD.DISPLAY.SET."""

    def test_handover_is_pinned_to_the_gui_process(self):
        from types import SimpleNamespace  # noqa: PLC0415

        from foamcad.facade.envelope import ExecutionMode  # noqa: PLC0415
        from foamcad.sched.scheduler import GUI_PROCESS, Scheduler  # noqa: PLC0415

        self.assertIn("PUB.FOAMMESH_HANDOVER", GUI_PROCESS)
        command = SimpleNamespace(command_id="PUB.FOAMMESH_HANDOVER", mode=ExecutionMode.EXECUTE,
                                  params={"path": "C:/work/fan.foamcad"})
        self.assertEqual(Scheduler.classify(SimpleNamespace(facade=None), command), "pinned")


if __name__ == "__main__":
    unittest.main()
