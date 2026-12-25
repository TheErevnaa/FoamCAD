# SPDX-License-Identifier: LGPL-2.1-or-later
"""PM-1/2/3 (Q04): the hold / release machinery behind rollback, suppression and error states.

Plain CPython: a small fake document stands in for FoamCAD (the same graph the runtime check
Test/q04_rollback_check.py drives for real). The fake keeps link properties as live attributes, so
`hold` really detaches them and `release` really re-attaches them.
"""
import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


class _Shape:
    def __init__(self, volume=0.0):
        self.Volume = volume
        self.Solids = [1] if volume else []

    def isNull(self):
        return not self.Volume

    def isValid(self):
        return True


_STUBBED_PART = None


def setUpModule():
    """history imports Part lazily; give it a fake one only while this module runs (BUG-680:
    a module-level setdefault leaked the fake into every later test under discover)."""
    global _STUBBED_PART
    if "Part" not in sys.modules:
        _STUBBED_PART = types.ModuleType("Part")
        _STUBBED_PART.Shape = _Shape
        sys.modules["Part"] = _STUBBED_PART


def tearDownModule():
    if _STUBBED_PART is not None and sys.modules.get("Part") is _STUBBED_PART:
        del sys.modules["Part"]

from foamcad.cad import browser  # noqa: E402
from foamcad.cad import history  # noqa: E402

LINK, SUB, LIST = "App::PropertyLink", "App::PropertyLinkSub", "App::PropertyLinkList"


class Obj:
    def __init__(self, doc, name, type_id="Part::Feature", links=None, volume=10.0):
        object.__setattr__(self, "_types", {"Shape": "Part::PropertyPartShape", "Visibility": "App::PropertyBool"})
        object.__setattr__(self, "Name", name)
        self.Label = name
        self.TypeId = type_id
        self.State = []
        self.Visibility = True
        self.Shape = _Shape(volume)
        self.touched = False
        self.doc = doc
        for prop, (kind, value) in (links or {}).items():
            self._types[prop] = kind
            object.__setattr__(self, prop, value)
        doc.Objects.append(self)

    @property
    def PropertiesList(self):
        return list(self._types)

    def getTypeIdOfProperty(self, prop):
        return self._types[prop]

    def getPropertyStatus(self, _prop):
        return []

    def addProperty(self, kind, prop, group="", doc=""):
        self._types[prop] = kind
        object.__setattr__(self, prop, "")

    def setEditorMode(self, *_a):
        pass

    def purgeTouched(self):
        self.touched = False

    def touch(self):
        self.touched = True

    def isDerivedFrom(self, _type):
        return False

    @property
    def OutList(self):
        out = []
        for prop, kind in self._types.items():
            value = getattr(self, prop, None)
            if kind == LINK and value is not None:
                out.append(value)
            elif kind == SUB and value:
                out.append(value[0])
            elif kind == LIST:
                out.extend(value)
        return out

    @property
    def InList(self):
        return [user for user in self.doc.Objects if self in user.OutList]


class Doc:
    def __init__(self):
        self.Objects = []
        self.recomputed = 0
        self.Name = "d"

    def getObject(self, name):
        return next((o for o in self.Objects if o.Name == name), None)

    def recompute(self, *_a):
        self.recomputed += 1


def chain():
    """sketch <- pad <- hole <- fillet (hole also uses a tool object)."""
    doc = Doc()
    sketch = Obj(doc, "Sketch", "Sketcher::SketchObject")
    pad = Obj(doc, "Pad", links={"Base": (SUB, (sketch, []))})
    tool = Obj(doc, "HoleTool")
    hole = Obj(doc, "Hole", links={"Base": (LINK, pad), "Tool": (LINK, tool)})
    fillet = Obj(doc, "Fillet", links={"Base": (LINK, hole)})
    return doc, sketch, pad, tool, hole, fillet


class GraphTests(unittest.TestCase):
    def test_descendants_are_topological_and_cover_held_links(self):
        doc, sketch, pad, tool, hole, fillet = chain()
        self.assertEqual(history.descendants(doc, "Sketch"), ["Pad", "Hole", "Fillet"])
        self.assertEqual(history.descendants(doc, "Hole"), ["Fillet"])
        history.hold(doc, ["Fillet"], {"kind": history.SUPPRESS, "root": "Fillet"})
        self.assertEqual(history.descendants(doc, "Hole"), ["Fillet"], "a held feature is still a dependent")
        self.assertEqual(history.inputs_of(fillet), ["Hole"])

    def test_hold_detaches_and_release_reattaches(self):
        doc, sketch, pad, tool, hole, fillet = chain()
        history.hold(doc, ["Hole", "Fillet"], {"kind": history.ROLLBACK, "root": "Pad", "position": "after"})
        self.assertIsNone(hole.Base)
        self.assertIsNone(hole.Tool)
        self.assertTrue(fillet.Shape.isNull())
        self.assertFalse(hole.Visibility)
        self.assertFalse(hole.touched, "a held feature must not be left touched (it would recompute)")
        self.assertEqual(history.state_of(fillet)["kind"], "rollback")
        restored = history.release(doc, lambda _o, r: r["kind"] == history.ROLLBACK)
        self.assertEqual(restored, ["Hole", "Fillet"], "restored one dependency layer at a time")
        self.assertIs(hole.Base, pad)
        self.assertIs(hole.Tool, tool)
        self.assertIs(fillet.Base, hole)
        self.assertTrue(hole.Visibility)
        self.assertEqual(history.state_of(fillet)["kind"], "ok")
        self.assertGreaterEqual(doc.recomputed, 2, "a recompute between layers")

    def test_a_feature_stays_held_until_its_last_reason_goes(self):
        doc, sketch, pad, tool, hole, fillet = chain()
        history.hold(doc, ["Fillet"], {"kind": history.ROLLBACK, "root": "Hole"})
        history.hold(doc, ["Fillet"], {"kind": history.ERROR, "root": "Fillet", "detail": "too big",
                                       "cause": "Fillet.Radius 4 -> 16 mm"})
        self.assertEqual(history.state_of(fillet)["kind"], "error")
        self.assertEqual(history.state_of(fillet)["cause"], "Fillet.Radius 4 -> 16 mm")
        history.release(doc, lambda _o, r: r["kind"] == history.ROLLBACK)
        self.assertIsNone(fillet.Base, "the error reason still holds it")
        history.release(doc, lambda _o, r: r["kind"] == history.ERROR)
        self.assertIs(fillet.Base, hole)

    def test_profiles_are_held_by_flag_and_keep_their_geometry(self):
        doc, sketch, pad, tool, hole, fillet = chain()
        history.hold(doc, ["Sketch"], {"kind": history.SUPPRESS, "root": "Sketch"})
        self.assertFalse(sketch.Visibility)
        self.assertFalse(sketch.Shape.isNull(), "a sketch keeps its geometry")
        history.release(doc, lambda _o, r: True)
        self.assertTrue(sketch.Visibility)

    def test_replace_input_rewires_live_and_held_links(self):
        doc, sketch, pad, tool, hole, fillet = chain()
        new = Obj(doc, "Chamfer", links={"Base": (LINK, hole)})
        self.assertTrue(history.replace_input(doc, fillet, "Hole", "Chamfer"))
        self.assertIs(fillet.Base, new)
        history.hold(doc, ["Fillet"], {"kind": history.ROLLBACK, "root": "Chamfer"})
        other = Obj(doc, "Other", links={"Base": (LINK, new)})
        history.hold(doc, ["Other"], {"kind": history.ROLLBACK, "root": "Chamfer"})
        self.assertTrue(history.replace_input(doc, other, "Chamfer", "Pad"))
        self.assertEqual(history.inputs_of(other), ["Pad"])
        history.release(doc, lambda _o, r: True)
        self.assertIs(other.Base, pad, "the stored link, not the old one, is restored")

    def test_bar_moves_and_holds_everything_behind_it(self):
        doc, sketch, pad, tool, hole, fillet = chain()
        held = history.set_bar(doc, "Pad", "after")
        self.assertEqual(sorted(held), ["Fillet", "Hole"])
        self.assertEqual(history.bar(doc), {"root": "Pad", "position": "after"})
        history.set_bar(doc, "Hole", "after")  # a later bar position releases the hole
        self.assertEqual(history.state_of(hole)["kind"], "ok")
        self.assertIs(hole.Base, pad)
        self.assertEqual(history.state_of(fillet)["kind"], "rollback")
        history.set_bar(doc, "Hole", "before")
        self.assertEqual(history.state_of(hole)["kind"], "rollback")
        self.assertEqual(history.bar(doc), {"root": "Hole", "position": "before"})

    def test_a_profile_used_only_by_held_features_goes_behind_the_bar_with_them(self):
        doc, sketch, pad, tool, hole, fillet = chain()
        late = Obj(doc, "Sketch2", "Sketcher::SketchObject")
        Obj(doc, "Pocket", links={"Base": (LINK, hole), "Profile": (LINK, late)})
        held = history.set_bar(doc, "Hole", "after")
        self.assertIn("Sketch2", held)
        self.assertNotIn("Sketch", held, "the pad's sketch is before the bar")

    def test_sync_held_drops_the_touched_flag_undo_leaves(self):
        doc, sketch, pad, tool, hole, fillet = chain()
        history.hold(doc, ["Fillet"], {"kind": history.SUPPRESS, "root": "Fillet"})
        fillet.touched = True
        history.sync_held(doc)
        self.assertFalse(fillet.touched)


class ReattachListTests(unittest.TestCase):
    """BUG-2269: CAD.FEATURE.EDIT reattach swaps one member of a list link."""

    def _loft(self):
        doc = Doc()
        s = [Obj(doc, f"S{i}") for i in range(3)]
        e = Obj(doc, "SE")
        loft = Obj(doc, "Loft", "Part::Loft", links={"Sections": (LIST, list(s))})
        fuse = Obj(doc, "Fuse", "Part::MultiFuse", links={"Shapes": ("App::PropertyLinkList", list(s))})
        return doc, s, e, loft, fuse

    def test_live_list_member_is_swapped_in_place(self):
        doc, s, e, loft, fuse = self._loft()
        text = history._reattach(doc, loft, "Sections", "SE", "S1")
        self.assertEqual([o.Name for o in loft.Sections], ["S0", "SE", "S2"])
        self.assertEqual(text, "Sections S1 -> SE")

    def test_the_hidden_path_of_the_loft_takes_the_swap_too(self):
        doc, s, e, loft, fuse = self._loft()
        path = Obj(doc, "Path", links={"Sections": (LIST, list(s))})
        path.Proxy = type("PathSpanFeature", (), {})()
        loft._types["Spine"], loft.Spine = LINK, path
        history._reattach(doc, loft, "Sections", "SE", "S1")
        self.assertEqual([[o.Name for o in user.Sections] for user in (loft, path)], [["S0", "SE", "S2"]] * 2)
        self.assertEqual([o.Name for o in fuse.Shapes], ["S0", "S1", "S2"])

    def test_list_needs_the_member_when_there_are_several(self):
        doc, s, e, loft, fuse = self._loft()
        with self.assertRaises(Exception) as ctx:
            history._reattach(doc, loft, "Sections", "SE")
        self.assertIn("reattach_replace", str(ctx.exception))
        with self.assertRaises(Exception):
            history._reattach(doc, loft, "Sections", "SE", "Nope")
        self.assertEqual([o.Name for o in loft.Sections], ["S0", "S1", "S2"])

    def test_held_list_member_is_swapped_in_the_stored_record(self):
        doc, s, e, loft, fuse = self._loft()
        history.hold(doc, ["Fuse"], {"kind": history.SUPPRESS, "root": "Fuse"})
        self.assertEqual(history._reattach(doc, fuse, "Shapes", "SE", "S0"), "Shapes S0 -> SE")
        self.assertEqual(history.inputs_of(fuse), ["SE", "S1", "S2"])
        history.release(doc, lambda _o, r: True)
        self.assertEqual([o.Name for o in fuse.Shapes], ["SE", "S1", "S2"])


class TreeTests(unittest.TestCase):
    def test_nodes_carry_the_state_and_the_stored_inputs(self):
        doc, sketch, pad, tool, hole, fillet = chain()
        history.hold(doc, ["Fillet"], {"kind": history.ERROR, "root": "Fillet", "detail": "Edge1 fails at radius 16 mm",
                                       "cause": "Fillet.Radius 4 -> 16 mm"})
        history.set_bar(doc, "Pad", "after")
        tree = browser.build(doc)
        node = tree.get("Fillet")
        self.assertEqual((node.state, node.is_valid), ("error", False))
        self.assertEqual(node.state_cause, "Fillet.Radius 4 -> 16 mm")
        self.assertEqual(node.children, ["Hole"], "a held feature still shows what it is built from")
        self.assertEqual(tree.get("Hole").state, "rollback")
        self.assertEqual(tree.bar, {"root": "Pad", "position": "after"})
        self.assertEqual([n.name for n in tree.in_error], ["Fillet"])
        self.assertEqual(tree.to_dict()["nodes"][-1]["state"], "error")


class RegistrationTests(unittest.TestCase):
    def test_the_four_operations_have_matrix_rows_and_parameter_specs(self):
        from foamcad.capability import CapabilityRegistry
        from foamcad.facade import params

        registry = CapabilityRegistry.from_csv()
        for op in history.HISTORY_OPS:
            self.assertIn(op, registry, op)
            self.assertTrue(registry.get(op).has_facade_command, op)
            self.assertIn(op, params.DECLARED, op)
        self.assertEqual(sorted(params.DECLARED["CAD.HISTORY.ROLLBACK"]),
                         ["on_failure", "position", "roll_forward", "to"])

    def test_register_history_binds_every_operation(self):
        bound = {}

        class Facade:
            def register(self, op, handler):
                bound[op] = handler

        self.assertEqual(sorted(history.register_history(Facade())), sorted(history.HISTORY_OPS))
        self.assertEqual(sorted(bound), sorted(history.HISTORY_OPS))


if __name__ == "__main__":
    unittest.main()
