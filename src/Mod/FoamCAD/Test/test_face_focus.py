# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-016 §4.6.4/§4.6.5: the face-focus state machine (pure, fake backend)."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

_MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_MODULE))

from Gui import face_focus as ff  # noqa: E402


class FakeBackend:
    """Parts are {name: {"faces": n, "look": [per-face look], "sig": any}}."""

    def __init__(self, parts, unsupported=()):
        self.parts = parts
        self.unsupported = set(unsupported)
        self.saved_calls = 0

    def supports(self, mode):
        return (mode not in self.unsupported, "mode %s unavailable" % mode)

    def visible_parts(self, doc):
        return [n for n, p in self.parts.items() if p.get("visible", True)]

    def signature(self, doc, name):
        return (self.parts[name]["faces"], self.parts[name].get("sig", 0))

    def snapshot(self, doc, name):
        return list(self.parts[name]["look"])

    def apply(self, doc, name, mode, focus, snap):
        n = self.parts[name]["faces"]
        self.parts[name]["look"] = [snap[i] if (i + 1) in focus else "ghost:" + mode
                                    for i in range(n)]

    def restore(self, doc, name, snap, topology_changed=False):
        self.parts[name]["look"] = list(snap)


def two_parts():
    return {"Box": {"faces": 6, "look": ["red", "blue", "c", "d", "e", "f"]},
            "Cyl": {"faces": 3, "look": ["x", "y", "z"]}}


class TestFocus(unittest.TestCase):
    def setUp(self):
        self.parts = two_parts()
        self.original = {n: list(p["look"]) for n, p in self.parts.items()}
        self.messages = []
        self.state = ff.FocusState(FakeBackend(self.parts), self.messages.append)

    def test_f2_ghosts_every_other_face_on_every_part_and_keeps_picks(self):
        ok, text = self.state.start("D", [("Box", 1), ("Box", 2), ("Cyl", 3)])
        self.assertTrue(ok)
        self.assertEqual(text, "Focus: 3 faces on 2 parts")
        self.assertEqual(self.parts["Box"]["look"][:2], ["red", "blue"])
        self.assertTrue(all(v == "ghost:hidden" for v in self.parts["Box"]["look"][2:]))
        self.assertEqual(self.parts["Cyl"]["look"][2], "z")
        self.assertEqual(self.parts["Cyl"]["look"][0], "ghost:hidden")

    def test_exit_restores_exactly(self):
        self.state.start("D", [("Box", 1)])
        self.assertTrue(self.state.exit_focus())
        self.assertEqual(self.parts, {n: {**p, "look": self.original[n]} for n, p in self.parts.items()})
        self.assertFalse(self.state.active())

    def test_f4_scope_part_leaves_other_parts_alone(self):
        self.state.start("D", [("Box", 1)], scope=ff.SCOPE_PART)
        self.assertEqual(self.parts["Cyl"]["look"], self.original["Cyl"])
        self.assertEqual(self.parts["Box"]["look"][1], "ghost:hidden")
        self.state.exit_focus()
        self.assertEqual(self.parts["Box"]["look"], self.original["Box"])

    def test_hidden_toggled_off_part_not_visible_is_untouched(self):
        self.parts["Cyl"]["visible"] = False
        self.state.start("D", [("Box", 1)])
        self.assertEqual(self.parts["Cyl"]["look"], self.original["Cyl"])

    def test_unavailable_mode_refuses_and_changes_nothing(self):
        self.state = ff.FocusState(FakeBackend(self.parts, unsupported=("wireframe",)))
        ok, why = self.state.start("D", [("Box", 1)], mode="wireframe")
        self.assertFalse(ok)
        self.assertIn("unavailable", why)
        self.assertFalse(self.state.active())
        self.assertEqual(self.parts["Box"]["look"], self.original["Box"])

    def test_no_faces_refuses(self):
        self.assertFalse(self.state.start("D", [])[0])
        self.assertFalse(self.state.active())

    def test_f5_add_and_remove(self):
        self.state.start("D", [("Box", 1)])
        self.assertTrue(self.state.add("D", "Box", "Face4"))
        self.assertEqual(self.parts["Box"]["look"][3], "d")
        self.assertFalse(self.state.is_ghosted("D", "Box", "Face4"))
        self.assertTrue(self.state.remove("D", "Box", "Face4"))
        self.assertEqual(self.parts["Box"]["look"][3], "ghost:hidden")
        self.assertTrue(self.state.is_ghosted("D", "Box", "Face4"))

    def test_removing_the_last_face_exits_focus(self):
        self.state.start("D", [("Box", 1)])
        self.state.remove("D", "Box", "Face1")
        self.assertFalse(self.state.active())
        self.assertEqual(self.parts["Box"]["look"], self.original["Box"])

    def test_is_ghosted_only_for_faces_of_focused_session(self):
        self.assertFalse(self.state.is_ghosted("D", "Box", "Face2"))     # inactive
        self.state.start("D", [("Box", 1)])
        self.assertFalse(self.state.is_ghosted("D", "Box", "Face1"))
        self.assertTrue(self.state.is_ghosted("D", "Box", "Face2"))
        self.assertFalse(self.state.is_ghosted("D", "Box", "Edge1"))     # not a face
        self.assertFalse(self.state.is_ghosted("Other", "Box", "Face2"))

    def test_topology_change_releases_only_that_part(self):
        self.state.start("D", [("Box", 1), ("Cyl", 1)])
        self.parts["Box"]["faces"] = 7
        self.parts["Box"]["look"] = ["new"] * 7
        self.assertTrue(self.state.revalidate("D", "Box"))
        self.assertTrue(self.state.active())
        self.assertIn("Box changed shape", self.messages[-1])
        self.assertFalse(self.state.is_ghosted("D", "Box", "Face3"))
        self.assertTrue(self.state.is_ghosted("D", "Cyl", "Face2"))

    def test_unchanged_topology_stays(self):
        self.state.start("D", [("Box", 1)])
        self.assertFalse(self.state.revalidate("D", "Box"))
        self.assertTrue(self.state.active())

    def test_last_part_changing_ends_focus(self):
        self.state.start("D", [("Box", 1)], scope=ff.SCOPE_PART)
        self.parts["Box"]["sig"] = 1
        self.state.revalidate("D", "Box")
        self.assertFalse(self.state.active())

    def test_the_other_bodies_come_back_with_the_last_part(self):
        """PLAN-038 F-10-18: they stayed see-through when the focused part was deleted or changed shape."""
        for call in ("forget", "revalidate"):
            self.state.start("D", [("Box", 1)])
            self.assertNotEqual(self.parts["Cyl"]["look"], self.original["Cyl"])
            self.parts["Box"]["sig"] = call
            getattr(self.state, call)("D", "Box")
            self.assertFalse(self.state.active())
            self.assertEqual(self.parts["Cyl"]["look"], self.original["Cyl"], call)

    def test_save_writes_the_real_look_then_reapplies(self):
        self.state.start("D", [("Box", 1)])
        self.state.prepare_save()
        self.assertEqual(self.parts["Box"]["look"], self.original["Box"])
        self.state.finish_save()
        self.assertEqual(self.parts["Box"]["look"][1], "ghost:hidden")

    def test_restart_replaces_old_focus_cleanly(self):
        self.state.start("D", [("Box", 1)])
        self.state.start("D", [("Cyl", 2)], mode="wireframe")
        self.assertEqual(self.parts["Box"]["look"][0], "ghost:wireframe")
        self.state.exit_focus()
        self.assertEqual(self.parts["Box"]["look"], self.original["Box"])

    def test_listeners_hear_start_edit_and_exit(self):
        seen = []
        self.state.on_change(lambda s: seen.append(s.active()))
        self.state.start("D", [("Box", 1)])
        self.state.add("D", "Box", "Face2")
        self.state.exit_focus()
        self.assertEqual(seen, [True, True, False])

    def test_deleted_part_is_forgotten_without_restore(self):
        self.state.start("D", [("Box", 1), ("Cyl", 1)])
        self.state.forget("D", "Box")
        self.assertTrue(self.state.active())
        self.assertFalse(self.state.is_ghosted("D", "Box", "Face2"))
        self.state.forget("D", "Cyl")
        self.assertFalse(self.state.active())

    def test_module_api_names(self):
        for name in ("active", "is_ghosted", "add", "remove"):
            self.assertTrue(callable(getattr(ff, name)))


class _Shape:
    def __init__(self, null=False):
        self._null = null

    def isNull(self):
        return self._null


class _Part:
    def __init__(self, shape=None, linked=None):
        if shape is not None:
            self.Shape = shape
        self._linked = linked

    def getLinkedObject(self, recursive=True):
        return self._linked if self._linked is not None else self


class TestTransparentAndLinks(unittest.TestCase):
    """BUG-1303 (ghost faces stay on screen) and BUG-1300 (parts reached through an App::Link)."""

    def test_transparent_is_a_mode_and_ghosts_like_the_others(self):
        parts = two_parts()
        state = ff.FocusState(FakeBackend(parts))
        ok, _ = state.start("D", [("Box", 1)], mode="transparent")
        self.assertTrue(ok)
        self.assertEqual(parts["Box"]["look"][1], "ghost:transparent")
        self.assertEqual(parts["Box"]["look"][0], "red")
        state.exit_focus()
        self.assertEqual(parts["Box"]["look"], two_parts()["Box"]["look"])

    def test_ghosted_transparent_face_is_still_addable(self):
        parts = two_parts()
        state = ff.FocusState(FakeBackend(parts))
        state.start("D", [("Box", 1)], mode="transparent")
        self.assertTrue(state.is_ghosted("D", "Box", "Face3"))
        self.assertTrue(state.add("D", "Box", "Face3"))
        self.assertFalse(state.is_ghosted("D", "Box", "Face3"))

    def test_link_uses_the_linked_objects_shape(self):
        source = _Part(_Shape())
        link = _Part(linked=source)
        self.assertIs(ff.ViewBackend.shape_of(link), source.Shape)
        self.assertIs(ff.ViewBackend.shape_of(source), source.Shape)

    def test_a_link_is_a_link_even_when_it_answers_shape(self):
        """BUG-2602: App::Link.Shape is the linked object's (non-null) shape; the type decides, not the shape."""
        source = _Part(_Shape())
        link = _Part(_Shape(), linked=source)
        link.TypeId = "App::Link"
        element = _Part(_Shape())
        element.TypeId = "App::LinkElement"
        plain = _Part(_Shape())
        plain.TypeId = "Part::Feature"
        self.assertTrue(ff.ViewBackend.is_link(link))
        self.assertTrue(ff.ViewBackend.is_link(element))
        self.assertFalse(ff.ViewBackend.is_link(plain))
        self.assertFalse(ff.ViewBackend.is_link(source))

    def test_part_without_any_shape_gives_none(self):
        self.assertIsNone(ff.ViewBackend.shape_of(_Part()))


def _check_function(name):
    """One top-level function of doc_reuse_effects_gui_check, compiled alone (the module imports the GUI)."""
    import ast
    path = _MODULE / "Test" / "doc_reuse_effects_gui_check.py"
    tree = ast.parse(path.read_text(encoding="utf-8"))
    node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == name)
    return ast.Module(body=[node], type_ignores=[])


class TestDocReuseCheckCountsNodes(unittest.TestCase):
    """BUG-2602: the check counted search paths; Part reaches its flat group from two display modes."""

    def test_one_node_on_two_paths_counts_once(self):
        class Node:
            def __init__(self, this):
                self.this = this

        class Path:
            def __init__(self, tail):
                self.tail = tail

            def getTail(self):
                return self.tail

        class Paths(list):
            def getLength(self):
                return len(self)

        shared, other = Node(101), Node(202)
        found = {"paths": Paths()}

        class Search:
            ALL = 1

            def setName(self, _name):
                pass

            def setInterest(self, _interest):
                pass

            def setSearchingAll(self, _flag):
                pass

            def apply(self, _root):
                pass

            def getPaths(self):
                return found["paths"]

        class Coin:
            SoSearchAction = Search

        ns = {"coin": Coin}
        exec(compile(_check_function("named"), "named", "exec"), ns)
        obj = type("Obj", (), {"ViewObject": type("VO", (), {"RootNode": None})()})()
        found["paths"] = Paths([Path(shared), Path(shared)])  # Flat Lines and Shaded
        self.assertEqual(ns["named"](obj, "FoamCADDeviationMap"), 1)
        found["paths"] = Paths([Path(shared), Path(shared), Path(other)])
        self.assertEqual(ns["named"](obj, "FoamCADDeviationMap"), 2)
        found["paths"] = Paths()
        self.assertEqual(ns["named"](obj, "FoamCADDeviationMap"), 0)


if __name__ == "__main__":
    unittest.main()
