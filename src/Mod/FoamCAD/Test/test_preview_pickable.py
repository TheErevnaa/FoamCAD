# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-021 A1-06: a body under a preview is not drawn but stays pickable, and a save keeps such a preview."""
try:  # BUG-2590: patch.dict(sys.modules) would drop compiled modules imported meanwhile
    from _module_stubs import patch_modules
except ImportError:  # imported as Test.<module>
    from Test._module_stubs import patch_modules
import sys
import types
import unittest

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

# BUG-2453: the stand-ins are in sys.modules only while this module imports and runs
_STUBS = ModuleStubs({'FoamApp': types.ModuleType('FoamApp'), 'FoamGui': types.ModuleType('FoamGui')})

with _STUBS:
    from Gui import preview  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


class Node:
    def __init__(self):
        self.children = []

    def addChild(self, child):
        self.children.append(child)

    def insertChild(self, child, index):
        self.children.insert(index, child)

    def removeChild(self, child):
        self.children.remove(child)

    def getNumChildren(self):
        return len(self.children)


class Style:
    INVISIBLE = 'invisible'

    def setOverride(self, value):
        self.override = value


class Field:
    def __init__(self, value):
        self.value = value

    def getValue(self):
        return self.value


class Switch:
    def __init__(self, value):
        self._which = Field(value)

    @property
    def whichChild(self):
        return self._which

    @whichChild.setter
    def whichChild(self, value):
        self._which = Field(value)


class Material:
    def setOverride(self, value):
        self.override = value


class Input:
    def setBuffer(self, text):
        self.text = text


class Pick:
    UNPICKABLE = 0


class PickableHideTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(lambda: preview._OVERLAY.__setitem__(0, None))

    def display(self, objects, artifacts=None):
        root = Node()
        view = types.SimpleNamespace(getSceneGraph=lambda: root)
        gui = types.ModuleType('FoamGui')
        gui.activeDocument = lambda: types.SimpleNamespace(activeView=lambda: view)
        coin = types.SimpleNamespace(SoSeparator=Node, SoPickStyle=Pick, SoMaterial=Material, SoInput=Input,
                                     SoPolygonOffset=types.SimpleNamespace,  # M7 D-B043-6
                                     SoDrawStyle=Style, SoDB=types.SimpleNamespace(readAll=lambda _: Node()))
        pivy = types.ModuleType('pivy')
        pivy.coin = coin
        jobs = types.ModuleType('Gui.preview_jobs')
        jobs.cancel = lambda: None
        jobs.busy = lambda: False
        result = types.SimpleNamespace(artifacts=artifacts or [types.SimpleNamespace(
            kind='geometry-preview', payload={'inventor': 'shape'})])
        document = types.SimpleNamespace(Objects=objects)
        self.modules = patch_modules({'FoamGui': gui, 'pivy': pivy, 'Gui.preview_jobs': jobs})
        self.modules.start()
        self.addCleanup(self.modules.stop)
        preview.display(document, result)

    def test_a_covered_body_keeps_its_switch_and_is_drawn_invisible(self):
        shape = types.SimpleNamespace(isNull=lambda: False)
        body_root, body_switch = Node(), Switch(0)
        body = types.SimpleNamespace(Name='Box', Shape=shape, InList=[], ViewObject=types.SimpleNamespace(
            RootNode=body_root, SwitchNode=body_switch))
        group_switch = Switch(0)
        group = types.SimpleNamespace(Name='Part', InList=[], ViewObject=types.SimpleNamespace(SwitchNode=group_switch))
        hidden_switch = Switch(-1)
        hidden = types.SimpleNamespace(Name='Old', Shape=shape, InList=[], ViewObject=types.SimpleNamespace(
            RootNode=Node(), SwitchNode=hidden_switch))
        self.display([body, group, hidden])
        self.assertEqual(body_switch.whichChild.getValue(), 0)  # still pickable
        style = body_root.children[0]
        self.assertEqual((style.style, style.override), (Style.INVISIBLE, True))
        self.assertEqual(group_switch.whichChild.getValue(), -1)  # no shape: hidden as before
        self.assertEqual(hidden.ViewObject.RootNode.children, [])  # already hidden: untouched
        self.assertTrue(preview.save_must_clear(preview._OVERLAY[0]))  # the group's switch must not be saved off
        preview._remove_overlay()
        self.assertEqual(body_root.children, [])
        self.assertEqual(group_switch.whichChild.getValue(), 0)

    def test_r116_a_refused_result_installs_no_overlay(self):
        # the pick style and the M7 D-B043-6 polygon offset are not geometry: a refusal (no geometry-preview
        # artifact) put an empty overlay on screen that hid the model (Thicken at offsets 0)
        shape = types.SimpleNamespace(isNull=lambda: False)
        body_root = Node()
        body = types.SimpleNamespace(Name='Box', Shape=shape, InList=[], ViewObject=types.SimpleNamespace(
            RootNode=body_root, SwitchNode=Switch(0)))
        self.display([body], [types.SimpleNamespace(kind='report', payload={})])
        self.assertIsNone(preview._OVERLAY[0])
        self.assertEqual(body_root.children, [])  # the body is drawn as before

    def test_bug5132_the_preview_stays_after_done_until_the_result_is_drawn(self):
        shape = types.SimpleNamespace(isNull=lambda: False)

        def body(name):
            return types.SimpleNamespace(Name=name, Shape=shape, InList=[], ViewObject=types.SimpleNamespace(
                RootNode=Node(), SwitchNode=Switch(0), Visibility=True, MeshStale=False))
        old, new = body('Old'), body('New')
        self.display([old])
        document = types.SimpleNamespace(Objects=[old], getObject=lambda name: None)
        preview.hold_picture(document)
        preview.clear()
        self.assertIsNone(preview._OVERLAY[0])
        self.assertEqual(len(old.ViewObject.RootNode.children), 1)  # the preview is still in its place
        preview.settle_picture(document, False)  # refused: the body shows again at once
        self.assertEqual(old.ViewObject.RootNode.children, [])

        self.display([old])
        preview.hold_picture(document)
        old.ViewObject.Visibility, new.ViewObject.MeshStale = False, True
        document.Objects.append(new)
        later = []
        pyside = types.ModuleType('PySide')
        pyside.QtCore = types.SimpleNamespace(QTimer=types.SimpleNamespace(singleShot=lambda _ms, call: later.append(call)))
        modules = patch_modules({'PySide': pyside})
        modules.start()
        self.addCleanup(modules.stop)
        preview.settle_picture(document, True)
        later.pop()()
        self.assertIsNotNone(preview._HELD[0])
        new.ViewObject.MeshStale = False
        later.pop()()
        self.assertIsNone(preview._HELD[0])
        self.assertEqual(old.ViewObject.RootNode.children, [])

    def test_a_save_keeps_a_preview_that_turned_no_switch_off(self):
        shape = types.SimpleNamespace(isNull=lambda: False)
        body = types.SimpleNamespace(Name='Box', Shape=shape, InList=[], ViewObject=types.SimpleNamespace(
            RootNode=Node(), SwitchNode=Switch(0)))
        self.display([body])
        overlay = preview._OVERLAY[0]
        self.assertFalse(preview.save_must_clear(overlay))
        preview.clear_for_save()
        self.assertIs(preview._OVERLAY[0], overlay)
        self.assertTrue(preview.save_must_clear(None))


    def _member(self, name):
        shape = types.SimpleNamespace(isNull=lambda: False)
        return types.SimpleNamespace(Name=name, Shape=shape, InList=[], ViewObject=types.SimpleNamespace(
            RootNode=Node(), SwitchNode=Switch(0)))

    def _group(self, name, members):
        group = self._member(name)
        group.Group = members
        group.hasExtension = lambda kind: kind == 'App::GroupExtension'
        return group

    @staticmethod
    def _artifact(name, unchanged=False, role=None):
        payload = {'object': name, 'inventor': '' if unchanged else 'shape', 'unchanged': unchanged}
        if role:
            payload['role'] = role
        return types.SimpleNamespace(kind='geometry-preview', payload=payload)

    def test_bug4277_a_pull_out_keeps_the_body_drawn(self):
        # m3w (PLAN-026 w3-M3) Pull +2 on Hole004, the tip of a PartDesign Body: the preview draws the added slab
        # (a new node) and marks Hole004 unchanged; the Body has no drawing. Hiding the Body hid Hole004 under it.
        tip, sketch = self._member('Hole004'), self._member('Sketch')
        body = self._group('Body', [sketch, tip])
        self.display([body, sketch, tip], [self._artifact('Hole004', unchanged=True),
                                           self._artifact('Pull007', role='added')])
        self.assertEqual(body.ViewObject.RootNode.children, [])  # the Body is still drawn
        self.assertEqual(body.ViewObject.SwitchNode.whichChild.getValue(), 0)
        self.assertEqual(tip.ViewObject.RootNode.children, [])   # the unchanged tip too

    def test_bug4277_a_pull_in_hides_only_the_redrawn_member(self):
        # Pull -1: the overlay redraws Hole004 (the result) and its removed slab; a neighbour in the same App::Part
        # stays drawn, the pulled feature alone is hidden under the overlay.
        tip, neighbour = self._member('Hole004'), self._member('Bracket')
        body = self._group('Body', [tip])
        part = self._group('Part', [body, neighbour])
        self.display([part, body, tip, neighbour], [self._artifact('Bracket', unchanged=True),
                                                    self._artifact('Hole004', role='original'),
                                                    self._artifact('Hole004', role='removed')])
        self.assertEqual(part.ViewObject.RootNode.children, [])
        self.assertEqual(body.ViewObject.RootNode.children, [])
        self.assertEqual(neighbour.ViewObject.RootNode.children, [])
        self.assertEqual(tip.ViewObject.RootNode.children[0].style, Style.INVISIBLE)

    def test_bug4277_pd_box_chamfer_pull_out_then_esc_leaves_nothing_hidden(self):
        # REPRO-4277-4278 case1/case7esc (build 81597b957c): PD_box (Body: Box, Chamfer as tip), the chamfer face,
        # P, +2 then +3: the old display hid the Body, so only the slab showed. Each preview keeps the Body and
        # its tip drawn; Esc (clear) leaves no style or switch behind.
        box, tip = self._member('Box'), self._member('Chamfer')
        box.ViewObject.SwitchNode = Switch(-1)  # a PartDesign Body shows its tip only
        body = self._group('PD_box', [box, tip])
        objects = [body, box, tip]
        for value in (2, 3):
            self.display(objects, [self._artifact('Chamfer', unchanged=True),
                                   self._artifact('Pull%d' % value, role='added')])
            for obj in (body, tip):
                self.assertEqual(obj.ViewObject.RootNode.children, [], obj.Name)
                self.assertEqual(obj.ViewObject.SwitchNode.whichChild.getValue(), 0, obj.Name)
        preview.clear()
        self.assertIsNone(preview._OVERLAY[0])
        for obj in objects:
            self.assertEqual(obj.ViewObject.RootNode.children, [], obj.Name)
        self.assertEqual([o.ViewObject.SwitchNode.whichChild.getValue() for o in objects], [0, -1, 0])

    def test_bug4277_a_consumed_body_is_still_hidden(self):
        # Combine of two Bodies: the result is a new object; nothing in either Body is kept, so both are hidden.
        pad = self._member('Pad')
        body = self._group('Body', [pad])
        self.display([body, pad], [self._artifact('Fusion')])
        self.assertEqual(body.ViewObject.RootNode.children[0].style, Style.INVISIBLE)


if __name__ == '__main__':
    unittest.main()
