"""Preview material roles stay scoped to each exact geometry instance."""
try:  # BUG-2590: patch.dict(sys.modules) would drop compiled modules imported meanwhile
    from _module_stubs import patch_modules
except ImportError:  # imported as Test.<module>
    from Test._module_stubs import patch_modules
import importlib
import sys
import types
import unittest


class Node:
    def __init__(self):
        self.children = []

    def addChild(self, child):
        self.children.append(child)

    def removeChild(self, child):
        self.children.remove(child)

    def getNumChildren(self):
        return len(self.children)


class Material:
    def setOverride(self, value):
        self.override = value


class Input:
    def setBuffer(self, text):
        self.text = text


class Pick:
    UNPICKABLE = 0


class PreviewRoleTests(unittest.TestCase):
    def test_pull_roles_and_generic_material_are_independent(self):
        root = Node()
        view = types.SimpleNamespace(getSceneGraph=lambda: root)
        gui = types.ModuleType('FoamGui')
        gui.activeDocument = lambda: types.SimpleNamespace(activeView=lambda: view)
        coin = types.SimpleNamespace(
            SoSeparator=Node, SoPickStyle=Pick, SoMaterial=Material, SoPolygonOffset=types.SimpleNamespace,  # M7 D-B043-6
            SoInput=Input, SoDB=types.SimpleNamespace(readAll=lambda _: Node()))
        pivy = types.ModuleType('pivy')
        pivy.coin = coin
        jobs = types.ModuleType('Gui.preview_jobs')
        jobs.cancel = lambda: None
        document = types.SimpleNamespace(Objects=[types.SimpleNamespace(
            Shape=types.SimpleNamespace(isNull=lambda: False), InList=[], ViewObject=None)])

        def artifact(role=None):
            payload = {'inventor': 'shape'}
            if role is not None:
                payload['role'] = role
            return types.SimpleNamespace(kind='geometry-preview', payload=payload)

        with patch_modules({'FoamGui': gui, 'pivy': pivy,
                                      'Gui.preview_jobs': jobs}):
            preview = importlib.import_module('Gui.preview')
            preview._OVERLAY[0] = None
            preview.display(document, types.SimpleNamespace(artifacts=[
                artifact('original'), artifact('added'), artifact('removed'), artifact()]))
            overlay = root.children[0]
            materials = [instance.children[0] for instance in overlay.children[2:]]  # after pick style, offset
            self.assertEqual([m.diffuseColor for m in materials], [
                (0.67, 0.70, 0.73), (0.10, 0.82, 1.0),
                (1.0, 0.35, 0.20), (0.15, 0.8, 1.0)])
            self.assertEqual([m.transparency for m in materials],
                             [0.06, 0.16, 0.30, 0.25])
            self.assertTrue(all(m.override for m in materials))
            preview.clear()
            self.assertFalse(root.children)


if __name__ == '__main__':
    unittest.main()
