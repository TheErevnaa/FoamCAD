# SPDX-License-Identifier: LGPL-2.1-or-later
"""First-preview framing ignores generated origin geometry."""

try:  # BUG-2590: patch.dict(sys.modules) would drop compiled modules imported meanwhile
    from _module_stubs import patch_modules
except ImportError:  # imported as Test.<module>
    from Test._module_stubs import patch_modules
from contextlib import contextmanager
import importlib
import sys
import types
import unittest


class _Node:
    def __init__(self):
        self.children = []

    def addChild(self, child):
        self.children.append(child)

    def getNumChildren(self):
        return len(self.children)


class _PickStyle:
    UNPICKABLE = 0


class _Material:
    def setOverride(self, _value):
        pass


class _Input:
    def setBuffer(self, _value):
        pass


class _Shape:
    def isNull(self):
        return False


class _View:
    def __init__(self):
        self.root = _Node()
        self.fit_count = 0

    def getSceneGraph(self):
        return self.root

    def fitAll(self):
        self.fit_count += 1


class PreviewFramingTests(unittest.TestCase):
    def run_preview(self, objects):
        document = types.SimpleNamespace(Objects=objects, Name='Doc')
        view = _View()
        foamcad = types.ModuleType('FoamApp')
        foamcad.ActiveDocument = document
        foamcad.listDocuments = lambda: {'Doc': document}  # native_calls.fit_all (BUG-1536) checks it is open
        foamcad_gui = types.ModuleType('FoamGui')
        gui_document = types.SimpleNamespace(activeView=lambda: view)
        foamcad_gui.activeDocument = lambda: gui_document
        foamcad_gui.getDocument = lambda name: gui_document if name == 'Doc' else None
        foamcad_gui.Selection = types.SimpleNamespace(getSelectionEx=lambda: [])
        coin = types.SimpleNamespace(
            SoSeparator=_Node,
            SoPickStyle=_PickStyle,
            SoPolygonOffset=types.SimpleNamespace,  # M7 D-B043-6: the overlay's depth offset
            SoMaterial=_Material,
            SoInput=_Input,
            SoDB=types.SimpleNamespace(readAll=lambda _source: object()),
        )
        pivy = types.ModuleType('pivy')
        pivy.coin = coin
        facade = types.ModuleType('foamcad.facade')
        facade.Actor = types.SimpleNamespace(USER='user')
        facade.Source = types.SimpleNamespace(GUI='gui')
        facade.Command = lambda **values: values
        facade_preview = types.ModuleType('foamcad.facade.preview')
        artifact = types.SimpleNamespace(kind='geometry-preview', payload={'inventor': 'shape'})
        facade_preview.geometry_preview = lambda *_: types.SimpleNamespace(artifacts=[artifact])
        facade_preview.GEOMETRY_COMMANDS = frozenset({'CAD.PRIMITIVE.CREATE'})
        facade_preview.PLAN_COMMANDS = frozenset()  # BUG-2629: enabled_for admits plan commands too
        commands = types.ModuleType('Gui.commands')
        commands.session = lambda _document: types.SimpleNamespace(
            head='head', _policy=types.SimpleNamespace(extensions=()))
        history = types.ModuleType('Gui.history_observer')
        history.install = lambda: types.SimpleNamespace(reconcile=lambda *_: None)

        @contextmanager
        def suspended():
            yield

        history.suspend_all = suspended
        modules = {
            'FoamApp': foamcad,
            'FoamGui': foamcad_gui,
            'pivy': pivy,
            'foamcad.facade': facade,
            'foamcad.facade.preview': facade_preview,
            'Gui.commands': commands,
            'Gui.history_observer': history,
        }
        with patch_modules(modules):
            preview = importlib.import_module('Gui.preview')
            preview._OVERLAY[0] = None
            preview.show('CAD.PRIMITIVE.CREATE', {'kind': 'box'})
        return view.fit_count

    def test_origin_only_document_frames_first_preview(self):
        origin = types.SimpleNamespace(TypeId='App::Origin')
        axis = types.SimpleNamespace(Shape=_Shape(), InList=[origin], ViewObject=None)
        self.assertEqual(self.run_preview([axis]), 1)

    def test_real_shape_prevents_first_preview_auto_frame(self):
        solid = types.SimpleNamespace(Shape=_Shape(), InList=[], ViewObject=None)
        self.assertEqual(self.run_preview([solid]), 0)


if __name__ == '__main__':
    unittest.main()

