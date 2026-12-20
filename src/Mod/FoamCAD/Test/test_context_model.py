# SPDX-License-Identifier: LGPL-2.1-or-later
"""B8 / AS-10: in-context (top-down) editing, the pure half (plain CPython).

Reference rows, the hierarchical pick parser, face fingerprints and remapping, the
definition-level cycle search and the where-used grouping. The kernel half is
`context_edit_check.py`.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.cad import context_model as C  # noqa: E402


class Picks(unittest.TestCase):
    def test_face_through_occurrence_and_object(self):
        self.assertEqual(C.parse_pick("LB.BoxB.Face3"), ("LB", "BoxB", "Face3"))

    def test_trailing_dot_and_no_object(self):
        self.assertEqual(C.parse_pick("LB.Face1."), ("LB", "", "Face1"))

    def test_nested_object_path_keeps_last_object(self):
        self.assertEqual(C.parse_pick("LB.PartB.BoxB.Face2"), ("LB", "BoxB", "Face2"))

    def test_edges_are_accepted(self):
        self.assertEqual(C.parse_pick("LB.BoxB.Edge4")[2], "Edge4")

    def test_plain_object_pick_has_no_subelement(self):
        self.assertEqual(C.parse_pick("LB.PlaneB"), ("LB", "PlaneB", ""))

    def test_empty_refused(self):
        with self.assertRaises(C.ContextRefusal):
            C.parse_pick("")


class Kinds(unittest.TestCase):
    def test_kind_and_subelements(self):
        self.assertEqual(C.check_kind("Face_Plane"), "face_plane")
        with self.assertRaises(C.ContextRefusal) as why:
            C.check_kind("solid")
        self.assertIn("face_plane", str(why.exception))

    def test_face_plane_needs_one_face(self):
        self.assertEqual(C.check_subelements("face_plane", "Face2"), ["Face2"])
        with self.assertRaises(C.ContextRefusal):
            C.check_subelements("face_plane", ["Face1", "Face2"])
        with self.assertRaises(C.ContextRefusal):
            C.check_subelements("face_plane", "Edge1")

    def test_edge_set_needs_edges(self):
        self.assertEqual(C.check_subelements("edge_set", "Edge1,Edge3"), ["Edge1", "Edge3"])
        with self.assertRaises(C.ContextRefusal):
            C.check_subelements("edge_set", [])

    def test_datum_plane_takes_no_subelement(self):
        self.assertEqual(C.check_subelements("datum_plane", ""), [])
        with self.assertRaises(C.ContextRefusal):
            C.check_subelements("datum_plane", "Face1")


class Fingerprints(unittest.TestCase):
    FACE = {"surface": "Plane", "normal": [0.0, 0.0, 1.0], "area": 100.0}

    def test_same_face_matches(self):
        self.assertTrue(C.fingerprint_matches(self.FACE, dict(self.FACE)))

    def test_other_normal_does_not_match(self):
        other = dict(self.FACE, normal=[0.0, 1.0, 0.0])
        self.assertFalse(C.fingerprint_matches(self.FACE, other))

    def test_follow_same_index_when_only_area_changed(self):
        grown = dict(self.FACE, area=150.0)
        pick = C.choose_face(self.FACE, 3, {3: grown, 4: dict(self.FACE, normal=[1, 0, 0])})
        self.assertEqual(pick["index"], 3)
        self.assertFalse(pick["remapped"])
        self.assertIn("area", pick["note"])

    def test_remap_to_the_unique_exact_match(self):
        faces = {3: dict(self.FACE, normal=[1.0, 0.0, 0.0]), 5: dict(self.FACE)}
        pick = C.choose_face(self.FACE, 3, faces)
        self.assertEqual(pick["index"], 5)
        self.assertTrue(pick["remapped"])

    def test_ambiguous_remap_is_not_guessed(self):
        faces = {3: dict(self.FACE, normal=[1.0, 0.0, 0.0]), 5: dict(self.FACE), 6: dict(self.FACE)}
        pick = C.choose_face(self.FACE, 3, faces)
        self.assertIsNone(pick["index"])
        self.assertIn("more than one", pick["note"])

    def test_nothing_matches_is_missing(self):
        pick = C.choose_face(self.FACE, 3, {1: dict(self.FACE, normal=[1.0, 0.0, 0.0])})
        self.assertIsNone(pick["index"])
        self.assertIn("no longer", pick["note"])


class Cycles(unittest.TestCase):
    def test_direct_cycle_through_definitions(self):
        edges = {"PartB": ["PartA"]}                       # B already depends on A
        chain = C.cycle_between("PartA", "PartB", lambda n: edges.get(n, []))   # A would now depend on B
        self.assertEqual(chain, ["PartB", "PartA"])

    def test_two_step_cycle(self):
        edges = {"PartB": ["PartC"], "PartC": ["PartA"]}
        chain = C.cycle_between("PartA", "PartB", lambda n: edges.get(n, []))
        self.assertEqual(chain, ["PartB", "PartC", "PartA"])

    def test_no_cycle(self):
        edges = {"PartB": ["PartC"]}
        self.assertIsNone(C.cycle_between("PartA", "PartB", lambda n: edges.get(n, [])))

    def test_same_definition_is_a_cycle(self):
        self.assertEqual(C.cycle_between("PartA", "PartA", lambda n: []), ["PartA"])

    def test_message_names_the_chain(self):
        text = C.cycle_message("PartA", ["PartB", "PartA"])
        self.assertIn("PartA -> PartB -> PartA", text)
        self.assertIn("cycle", text)


class Store(unittest.TestCase):
    def test_round_trip(self):
        rows = {"Top": {"local": "Top", "mode": "automatic"}}
        self.assertEqual(C.loads_store(C.dumps_store(rows)), rows)

    def test_garbage_is_empty(self):
        self.assertEqual(C.loads_store("nonsense"), {})
        self.assertEqual(C.loads_store(""), {})


class WhereUsed(unittest.TestCase):
    def test_groups_hosts_by_sibling_occurrence(self):
        rows = {"PartA": {"R1": {"sibling": "LB", "local": "R1", "state": "current"}},
                "PartC": {"R2": {"sibling": "LB", "local": "R2", "state": "stale"},
                          "R3": {"sibling": "LD", "local": "R3", "state": "current"}}}
        used = C.used_by(rows)
        self.assertEqual([u["host_definition"] for u in used["LB"]], ["PartA", "PartC"])
        self.assertEqual([u["link"] for u in used["LD"]], ["R3"])


class ReferenceCardPick(unittest.TestCase):
    def test_the_picked_label_follows_the_selection(self):  # PLAN-021 A5-18
        source = (Path(__file__).resolve().parents[1] / "Gui" / "context_edit.py").read_text(encoding="utf-8")
        card = source[source.index("def reference_card("):]
        card = card.split(chr(10) + "def ")[0]
        for needle in ("Selection.addObserver(", "Selection.removeObserver(", "show_pick()"):
            self.assertIn(needle, card)


class W3EContextForms(unittest.TestCase):  # PLAN-024 BUG-2988: Update references form, reference card keys
    def test_update_form_and_reference_card_keys(self):
        source = (Path(__file__).resolve().parents[1] / "Gui" / "context_edit.py").read_text(encoding="utf-8")
        helper = source[source.index("def update_params(values):"):source.index("def update_form():")]
        scope = {"tr": str}
        exec(compile(helper, "update_params", "exec"), scope)  # noqa: S102 - the pure helper alone
        update_params = scope["update_params"]
        self.assertEqual(update_params({}), {})
        self.assertEqual(update_params({"names": "R1, R2;R1", "force": True}), {"names": ["R1", "R2"], "force": True})
        card = source[source.index("def reference_card("):].split(chr(10) + "def ")[0]
        self.assertIn('dialog._foamcad_fields = {"kind": kind, "mode": mode, "name": name}', card)
        self.assertIn("card_host.adopt(dialog, status", card)
        commands = (Path(__file__).resolve().parents[1] / "Gui" / "commands_context.py").read_text(encoding="utf-8")
        self.assertIn("_ui().update_form()", commands)


class LocalCopy(unittest.TestCase):  # PLAN-024 BUG-2983
    """The host's datum plane is unbounded: shown, it made the part's and the assembly's volume 9.6e152."""

    def _make(self, kind, body=False):
        from types import SimpleNamespace as NS
        from foamcad.cad import context_edit as E

        made = []

        def add(type_id, name):
            made.append(NS(TypeId=type_id, Name=name, Label="", MapMode="", Visibility=True))
            return made[-1]

        definition = NS(TypeId="PartDesign::Body" if body else "App::Part", addObject=lambda o: None,
                        newObject=add)
        obj = E._make_local(None, NS(addObject=add), definition, {"kind": kind, "object_local": "Ctx_LB_Face2"})
        return obj

    def test_datum_copies_are_hidden_edges_are_not(self):
        self.assertFalse(self._make("face_plane").Visibility)
        self.assertFalse(self._make("datum_plane", body=True).Visibility)
        self.assertTrue(self._make("edge_set").Visibility)


class SourcePath(unittest.TestCase):  # PLAN-024 W4-F: CONTEXT.REFERENCE object had no effect
    """The sub-path that reads the sibling's chosen object: the object itself ends in a dot, or the kernel
    reads the name as an element and hands back the whole part (so object= picked nothing)."""

    def test_the_object_path_ends_in_a_dot_and_its_elements_follow_it(self):
        from types import SimpleNamespace as NS
        from foamcad.cad import context_edit as E

        part, shape = NS(Name="PartT"), NS(Name="ShapePartT1")
        self.assertEqual(E._path(shape, part, ""), "ShapePartT1.")
        self.assertEqual(E._path(shape, part, "Edge3"), "ShapePartT1.Edge3")
        self.assertEqual(E._path(part, part, ""), "")
        self.assertEqual(E._path(part, part, "Edge3"), "Edge3")



class ContextBarStays(unittest.TestCase):  # M7 D-B056-3: Standard mode's toolbar hiding took the bar away
    def test_the_ribbon_keeps_the_context_bar(self):
        gui = Path(__file__).resolve().parents[1] / "Gui"
        bar = next(line for line in (gui / "context_edit.py").read_text(encoding="utf-8").splitlines()
                   if line.startswith("BAR_NAME = "))
        ribbon = (gui / "ribbon.py").read_text(encoding="utf-8")
        self.assertIn(bar.split("=", 1)[1].strip(), ribbon[ribbon.index("KEPT_TOOLBARS = "):][:120])
        self.assertIn("toolbar.objectName() in KEPT_TOOLBARS", ribbon)


class PanelFollowsDocument(unittest.TestCase):  # M7 D-B056-5: rows of the document used before stayed
    def test_the_panel_re_reads_on_activation(self):
        source = (Path(__file__).resolve().parents[1] / "Gui" / "context_edit.py").read_text(encoding="utf-8")
        body = source[source.index("class _PanelFollowsDocument"):source.index("def _follow_active_document")]
        self.assertIn("def slotActivateDocument", body)
        self.assertIn("singleShot(0, refresh)", body)
        self.assertIn("_follow_active_document()", source[source.index("def show_panel"):])


if __name__ == "__main__":
    unittest.main()
