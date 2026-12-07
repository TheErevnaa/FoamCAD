# SPDX-License-Identifier: LGPL-2.1-or-later
"""The Structure dock's Views list follows a saved view (BUG-2889 under BUG-3070).

Since BUG-3070 the named views live in the hidden FoamCADCameras object, not the document's Meta; the list
followed only Meta, and Save view refreshed it on the next event-loop turn, before the routed CAD.CAMERA.SET had
landed, so the saved view was not listed (p24_w4j_docks live, W6-C). Plain CPython with stand-in modules.
"""
from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from _module_stubs import ModuleStubs  # noqa: E402

_APP = types.ModuleType("FoamApp")
_STUBS = ModuleStubs({"FoamGui": types.ModuleType("FoamGui"), "FoamApp": _APP})
with _STUBS:
    from Gui import structure  # noqa: E402
    from foamcad.cad.camera_ops import STORE_OBJECT, STORE_PROPERTY  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


class _Timer:
    def __init__(self, *_args):
        self.started = 0

    def setSingleShot(self, _flag):  # noqa: N802 - Qt API
        pass

    def setInterval(self, _ms):  # noqa: N802 - Qt API
        pass

    def start(self):
        self.started += 1

    @property
    def timeout(self):
        return types.SimpleNamespace(connect=lambda _fn: None)


class ViewsFollowTheStore(unittest.TestCase):
    def follower(self):
        observers = []
        _APP.addDocumentObserver = observers.append
        _APP.removeDocumentObserver = lambda _obs: None
        qt = types.SimpleNamespace(QTimer=_Timer)
        dock = types.SimpleNamespace()
        structure._DOC_FOLLOWER[0] = None
        original = structure._qt
        structure._qt = lambda: (qt, types.SimpleNamespace())
        try:
            timer = structure._follow_document(dock, tabs=None, QtCore=qt)
        finally:
            structure._qt = original
        return observers[-1], timer

    def test_a_saved_view_starts_the_refresh(self):
        follower, timer = self.follower()
        store = types.SimpleNamespace(Name=STORE_OBJECT, TypeId="App::FeaturePython")
        follower.slotCreatedObject(store)
        self.assertEqual(timer.started, 1)
        follower.slotChangedObject(store, STORE_PROPERTY)
        self.assertEqual(timer.started, 2)

    def test_another_object_does_not(self):
        follower, timer = self.follower()
        other = types.SimpleNamespace(Name="Box", TypeId="Part::Box")
        follower.slotChangedObject(other, "Placement")
        self.assertEqual(timer.started, 0)


if __name__ == "__main__":
    unittest.main()
