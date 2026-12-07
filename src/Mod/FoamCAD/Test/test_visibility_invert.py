# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-016 §5.3 / §4.3 / §3.5 / §5.2 (V4): Invert visibility, Show hidden..., honest Hide tooltip,
tree menu without the stock second Appearance (plain CPython, FoamCAD faked).

The live half (real undo, redo, rollback and QTest) is Test/viewport_visibility_gui_check.py.
"""

from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

MODULE = Path(__file__).resolve().parents[1]
if str(MODULE) not in sys.path:
    sys.path.insert(0, str(MODULE))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

# BUG-2453: the stand-ins below are in sys.modules only while this module imports and runs
_STUBS = ModuleStubs({})

for _name in ("FoamApp", "FoamGui"):
    if _name not in sys.modules:
        _STUBS.stubs[_name] = types.ModuleType(_name)

with _STUBS:
    from Gui import commands_display as display  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


class _Shape:
    def __init__(self, faces=6):
        self.Faces = list(range(faces))

    def isNull(self):  # noqa: N802 - FoamCAD API
        return False

    def countElement(self, kind):  # noqa: N802 - FoamCAD API; _invertible reads the count (BUG-2224)
        return len(self.Faces) if kind == "Face" else 0


class _Obj:
    def __init__(self, name, visible=True, type_id="Part::Feature", *, container=None, faces=6,
                 members=(), consumed_by=None, owner=None):
        self.Name = self.Label = name
        self.TypeId = type_id
        self.Visibility = visible
        self.Shape = _Shape(faces) if container is None else None
        self.Group = list(members)
        self.InList = []
        self._container = container
        self._owner = owner
        if consumed_by is not None:
            self.InList.append(consumed_by)
        for member in members:
            member.InList.append(self)

    def isDerivedFrom(self, kind):  # noqa: N802 - FoamCAD API
        return kind == self._container

    def getParentGeoFeatureGroup(self):  # noqa: N802 - FoamCAD API
        return self._owner


class _Doc:
    Name = "Doc"

    def __init__(self, *objects):
        self.Objects = list(objects)

    def getObject(self, name):  # noqa: N802 - FoamCAD API
        return next((o for o in self.Objects if o.Name == name), None)


def _cut(name="Cut"):
    """A Part::Cut: `_consumes` counts any link of a non-container parent as consumption."""
    return _Obj(name, type_id="Part::Cut")


def _scene():
    a, b, c = _Obj("A", True), _Obj("B", False), _Obj("C", True)
    cut = _cut()
    base = _Obj("Base", False, consumed_by=cut)
    tool = _Obj("Tool", False, consumed_by=cut)
    folder = _Obj("Folder", True, container="App::DocumentObjectGroup")
    sketch = _Obj("Sketch", True, "Sketcher::SketchObject", faces=0)
    plane = _Obj("XY_Plane", True, "App::Plane")
    return _Doc(a, b, c, cut, base, tool, folder, sketch, plane)


class VisibilityGroupsTests(unittest.TestCase):
    def test_groups_cover_shaped_leaf_bodies_only(self):
        shown, hidden = display.visibility_groups(_scene())
        self.assertEqual(sorted(shown), ["A", "C", "Cut"])
        self.assertEqual(hidden, ["B"])  # Base/Tool are consumed, Folder/Sketch/Plane are not bodies

    def test_a_body_in_a_hidden_component_counts_as_hidden(self):
        inside = _Obj("Inside", True)
        comp = _Obj("Comp", False, "App::Part", container="App::Part", members=[inside])
        shown, hidden = display.visibility_groups(_Doc(inside, comp))
        self.assertEqual((shown, hidden), ([], ["Inside"]))

    def test_a_link_source_is_not_swapped_or_offered(self):
        # W7-X27: BUG-3462 made a link's source a body of the model for regions; Invert and Show hidden still
        # leave it alone (V4 §5.3: links and their sources do not change), as before that change.
        link = _Obj("Lnk", True, "App::Link")
        link._container = "App::Link"  # isDerivedFrom("App::Link"): the dispatch rule of BUG-3462 applies
        source = _Obj("Src", False)
        source.InList.append(link)
        doc = _Doc(_Obj("A", True), _Obj("B", False), source, link)
        self.assertEqual(display.visibility_groups(doc), (["A"], ["B"]))
        self.assertFalse(display.has_visibility_group(_Doc(source, link), hidden_only=True))

    def test_a_body_feature_is_not_a_part(self):
        body = _Obj("Body", True, "PartDesign::Body")
        pad = _Obj("Pad", True, "PartDesign::Pad", owner=body)
        self.assertEqual(display.visibility_groups(_Doc(body, pad)), (["Body"], []))


class InvertStepsTests(unittest.TestCase):
    def test_two_steps_hide_the_shown_and_show_the_hidden(self):
        steps = display.invert_steps(["A", "C"], ["B"])
        self.assertEqual([s["params"] for s in steps], [
            {"objects": ["A", "C"], "visible": False}, {"objects": ["B"], "visible": True}])
        self.assertTrue(all(s["operation"] == "CAD.VISIBILITY.SET" for s in steps))
        self.assertEqual(len({s["id"] for s in steps}), 2)

    def test_an_empty_group_is_skipped_and_two_empty_do_nothing(self):
        self.assertEqual([s["params"]["visible"] for s in display.invert_steps(["A"], [])], [False])
        self.assertEqual([s["params"]["visible"] for s in display.invert_steps([], ["B"])], [True])
        self.assertEqual(display.invert_steps([], []), [])


class _Env:
    def __init__(self, doc):
        self.invoked = []
        self.doc = doc
        self._patches = [patch.object(display, "FoamApp", types.SimpleNamespace(ActiveDocument=doc)),
                         patch.object(display, "_invoke", lambda cid, **kw: self.invoked.append((cid, kw)))]

    def __enter__(self):
        for p in self._patches:
            p.start()
        return self

    def __exit__(self, *exc):
        for p in self._patches:
            p.stop()


class InvertCommandTests(unittest.TestCase):
    def test_one_batch_with_both_steps(self):
        with _Env(_scene()) as env:
            display.InvertVisibility().Activated()
        self.assertEqual(len(env.invoked), 1)
        command, params = env.invoked[0]
        self.assertEqual(command, "CAD.BATCH")
        self.assertEqual([s["params"]["visible"] for s in params["steps"]], [False, True])
        names = {n for s in params["steps"] for n in s["params"]["objects"]}
        self.assertFalse(names & {"Base", "Tool", "Folder", "Sketch", "XY_Plane"}, names)

    def test_nothing_to_invert_commits_nothing_and_is_inactive(self):
        empty = _Doc(_Obj("Folder", True, container="App::DocumentObjectGroup"))
        with _Env(empty) as env:
            command = display.InvertVisibility()
            self.assertFalse(command.IsActive())
            command.Activated()
        self.assertEqual(env.invoked, [])

    def test_inverting_twice_in_the_model_returns_to_the_start(self):
        doc = _scene()
        before = {o.Name: o.Visibility for o in doc.Objects}
        for _ in range(2):
            shown, hidden = display.visibility_groups(doc)
            for name in shown:
                doc.getObject(name).Visibility = False
            for name in hidden:
                doc.getObject(name).Visibility = True
        self.assertEqual({o.Name: o.Visibility for o in doc.Objects}, before)


class ShowHiddenTests(unittest.TestCase):
    def test_the_picker_lists_hidden_bodies_and_shows_the_chosen(self):
        asked = []
        with _Env(_scene()) as env, patch.object(
                display, "_ask_hidden", lambda items: asked.append(items) or ["B"]):
            self.assertTrue(display.ShowHidden().IsActive())
            display.ShowHidden().Activated()
        self.assertEqual(asked, [[("B", "B")]])
        self.assertEqual(env.invoked, [("CAD.VISIBILITY.SET", {"objects": ["B"], "visible": True})])

    def test_cancel_and_empty_choice_change_nothing(self):
        for answer in (None, []):
            with _Env(_scene()) as env, patch.object(display, "_ask_hidden", lambda items: answer):
                display.ShowHidden().Activated()
            self.assertEqual(env.invoked, [])

    def test_inactive_when_nothing_is_hidden(self):
        with _Env(_Doc(_Obj("A", True))):
            self.assertFalse(display.ShowHidden().IsActive())

    def test_both_are_registered(self):
        self.assertIs(display.COMMANDS["FoamCAD_InvertVisibility"], display.InvertVisibility)
        self.assertIs(display.COMMANDS["FoamCAD_ShowHidden"], display.ShowHidden)


class HonestHideTests(unittest.TestCase):
    def test_tooltips_say_the_whole_body_is_affected(self):
        for cls in (display.HideSelection, display.ShowSelection):
            tip = cls.tool_tip
            self.assertIn("whole body", tip, cls.__name__)
            self.assertIn("faces are not hidden or shown one at a time", tip)


class BatchAdmitsVisibilityTests(unittest.TestCase):
    """CAD.BATCH refused CAD.VISIBILITY.SET (PLAN-016 R6 assumed it did not): Invert needs one undo step."""

    def test_a_batch_may_carry_visibility_steps_but_history_may_not_offer_them(self):
        from foamcad.facade import batch

        capability = types.SimpleNamespace(requires_human_review=False)
        facade = types.SimpleNamespace(
            _handlers={"CAD.VISIBILITY.SET": None, "SKETCH.EXPORT.DXF": None},
            _capabilities=types.SimpleNamespace(get=lambda op: capability,
                                                is_permitted=lambda op, actor: (True, "")))

        def command(steps):
            return types.SimpleNamespace(params={"steps": steps}, actor=types.SimpleNamespace(value="user"))

        steps = display.invert_steps(["A"], ["B"])
        self.assertEqual(batch.check_steps(facade, command(steps)), steps)
        self.assertNotIn("CAD.VISIBILITY.SET", batch.admitted())  # "Insert Feature Here" stays modelling-only
        with self.assertRaises(ValueError):
            batch.check_steps(facade, command([{"id": "x", "operation": "SKETCH.EXPORT.DXF", "params": {}}]))


class TreeMenuTests(unittest.TestCase):
    def test_the_stock_second_appearance_is_removed(self):
        entries = display._TreeMenu().modifyContextMenu("Tree")
        self.assertIn({"remove": "Std_SetAppearance"}, entries)
        self.assertIn({"insert": "FoamCAD_Appearance", "menuItem": "Std_RandomColor"}, entries)


class _Action:
    def __init__(self, name):
        self._name = name

    def objectName(self):  # noqa: N802 - Qt API
        return self._name


class _Menu:
    def __init__(self, *names):
        self.items = [_Action(n) for n in names]

    def actions(self):
        return list(self.items)

    def removeAction(self, action):  # noqa: N802 - Qt API
        self.items.remove(action)


class StockAppearanceTests(unittest.TestCase):
    """BUG-1236: manipulator order is by pointer, so the duplicate is dropped when the popup shows."""

    def test_either_order_ends_with_only_ours(self):
        for names in (("Std_SetMaterial", "FoamCAD_Appearance", "Std_SetAppearance", "Std_RandomColor"),
                      ("Std_SetMaterial", "Std_SetAppearance", "FoamCAD_Appearance", "Std_RandomColor")):
            menu = _Menu(*names)
            self.assertTrue(display.drop_stock_appearance(menu))
            self.assertEqual([a.objectName() for a in menu.actions()],
                             ["Std_SetMaterial", "FoamCAD_Appearance", "Std_RandomColor"])

    def test_a_menu_without_ours_keeps_the_stock_entry(self):
        menu = _Menu("Std_SetMaterial", "Std_SetAppearance")
        self.assertFalse(display.drop_stock_appearance(menu))
        self.assertEqual(len(menu.actions()), 2)


if __name__ == "__main__":
    unittest.main()
