# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-1761: Measure's view labels must take the scene-graph reference that clearing them gives back.

`analysis_overlay.Overlay.remove` releases (Coin ``unref``) the parent of every node it lists. Measure's
labels were listed without a matching ``ref``, so each two-pick reading cleared took one reference too many
off the view's root separator; the root was freed while the view still drew it, and the session died with
heap corruption (0xC0000374) a few documents later (a7_options_gui_check, second Measure). Stubbed Coin,
counted references: plain CPython.
"""

import os
import sys
import types
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


class _Node:
    def __init__(self, *_args):
        self.refs, self.children = 0, []

    def ref(self):
        self.refs += 1

    def unref(self):
        self.refs -= 1

    def setName(self, _name):  # noqa: N802 - Coin API
        pass

    def addChild(self, child):  # noqa: N802
        self.children.append(child)

    def findChild(self, child):  # noqa: N802
        return self.children.index(child) if child in self.children else -1

    def removeChild(self, at):  # noqa: N802
        del self.children[at]

    def __getattr__(self, name):  # fields: point, numVertices, rgb, string...
        value = types.SimpleNamespace(setValues=lambda *_a: None)
        setattr(self, name, value)
        return value


def _coin():
    coin = types.ModuleType("pivy.coin")
    for name in ("SoAnnotation", "SoPickStyle", "SoBaseColor", "SoTranslation", "SoText2", "SoLightModel",
                 "SoDrawStyle", "SoMaterialBinding", "SoCoordinate3", "SoLineSet"):
        setattr(coin, name, type(name, (_Node,), {"UNPICKABLE": 2, "BASE_COLOR": 0, "OVERALL": 0}))
    coin.SbColor = coin.SbVec3f = lambda *a: a
    return coin


class MeasureLabelsHoldTheirParent(unittest.TestCase):
    def setUp(self):
        self.root = _Node()
        view = types.SimpleNamespace(getSceneGraph=lambda: self.root)
        gui = types.SimpleNamespace(ActiveView=view)
        stubs = {
            "pivy": types.ModuleType("pivy"), "pivy.coin": _coin(),
            "FoamGui": types.SimpleNamespace(getDocument=lambda _name: gui),
            "FoamApp": types.SimpleNamespace(Vector=lambda *a: types.SimpleNamespace(x=a[0], y=a[1], z=a[2]),
                                             listDocuments=lambda: {"M": object()},
                                             addDocumentObserver=lambda _o: None),
        }
        stubs["pivy"].coin = stubs["pivy.coin"]
        self.saved = {name: sys.modules.get(name) for name in stubs}
        sys.modules.update(stubs)
        from Gui import analysis_overlay, face_hide, measure_overlay
        self.ao, self.mo = analysis_overlay, measure_overlay
        self.watch = face_hide.watch_mesh_objects, face_hide.unwatch_mesh
        face_hide.watch_mesh_objects = face_hide.unwatch_mesh = lambda *_a, **_k: None
        self.fh = face_hide

    def tearDown(self):
        self.fh.watch_mesh_objects, self.fh.unwatch_mesh = self.watch
        self.ao._ACTIVE.pop(("M", self.mo.CHANNEL), None)
        for name, module in self.saved.items():
            if module is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = module

    def test_show_then_clear_leaves_the_root_reference_count_as_it_was(self):
        segments = ((((0, 0, 0), (10, 0, 0)), "10 mm"), (((0, 0, 0), (0, 5, 0)), "centres 5 mm"))
        self.assertTrue(self.mo.show("M", segments))
        self.assertEqual(self.root.refs, 3)  # the line set and both labels each hold the root
        self.mo.clear("M")
        self.assertEqual((self.root.refs, self.root.children), (0, []))

    def test_a_new_reading_replaces_the_last_without_draining_the_root(self):
        for _ in range(5):
            self.mo.show("M", ((((0, 0, 0), (1, 1, 1)), "1.7 mm"),))
        self.mo.clear("M")
        self.assertEqual(self.root.refs, 0)


if __name__ == "__main__":
    unittest.main()
