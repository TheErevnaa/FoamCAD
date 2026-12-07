# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-027 lane GAP: the open code parts of partly coded rows (plain CPython, no FreeCAD)."""
import unittest
from pathlib import Path
from types import SimpleNamespace

from foamcad.facade.dispatch import Facade

ROOT = Path(__file__).resolve().parents[1]


def _block(text, start, end):
    head = text.index(start)
    return text[head:text.index(end, head + len(start))]


class PullCylindricalKeepRelations(unittest.TestCase):
    """BUG-3736: the Pull card on a cylinder has the Keep relations switch the relation refusal names."""

    def test_cylindrical_mode_offers_and_sends_the_switch(self):
        body = _block((ROOT / "Gui" / "commands.py").read_text(encoding="utf-8"), "class Pull(", "\nclass ")
        self.assertIn('if "Cylindrical radius" in modes:', body)
        self.assertIn('fields += relation_fields(keep_group="")', body)  # BUG-4224: shown with the main options
        cylindrical = _block(body, 'if mode == "Cylindrical radius":', 'if mode == "Round radius":')
        self.assertIn("**direct_extras(values)", cylindrical)
        rounds = _block(body, 'if mode == "Round radius":', 'if mode == "Sketch region":')
        self.assertIn("refuse_extras(values", rounds)  # an unticked switch is never dropped silently


class _Obj:
    def __init__(self, name, state=("Up-to-date",)):
        self.Name, self.State = name, list(state)


class _Doc:
    """Recomputing an object makes it Up-to-date and touches the objects that depend on it."""

    def __init__(self, objects, dependents):
        self.Objects, self.dependents, self.calls = objects, dependents, []

    def recompute(self, objects, force=False):
        self.calls.append(sorted(o.Name for o in objects))
        for obj in objects:
            obj.State = ["Up-to-date"]
            for name in self.dependents.get(obj.Name, ()):
                other = next(o for o in self.Objects if o.Name == name)
                if "Touched" not in other.State:
                    other.State = ["Touched"]


class SettleAfterAbort(unittest.TestCase):
    """BUG-3872: the rollback's rebuild also rebuilds the dependents it touched (Chamfer after Fillet)."""

    def test_dependent_touched_by_the_rebuild_is_rebuilt(self):
        fillet, chamfer = _Obj("Fillet", ("Touched", "Invalid")), _Obj("Chamfer")
        held = _Obj("Held", ("Touched",))
        doc = _Doc([fillet, chamfer, held], {"Fillet": ["Chamfer"]})
        facade = SimpleNamespace(_document=doc, _stale_before={"Held"})
        Facade._settle_after_abort(facade)
        self.assertEqual(doc.calls, [["Fillet"], ["Chamfer"]])
        self.assertEqual(chamfer.State, ["Up-to-date"])
        self.assertEqual(held.State, ["Touched"])  # stale before the command: left as it was


class PullRadiusRefineRule(unittest.TestCase):
    """BUG-3792 (+3.4): the radius change refines under the shared rule, which keeps the unrefined result when
    refine unites faces across a seam (M8 tube: 7.18 mm needed, refused by the tolerance guard)."""

    def test_compute_pull_cylindrical_uses_the_shared_refine(self):
        text = (ROOT / "foamcad" / "direct" / "stack.py").read_text(encoding="utf-8")
        body = _block(text, "def compute_pull_cylindrical(", "\ndef ")
        self.assertIn("result = _tight_refined(result)", body)
        self.assertNotIn("removeSplitter()", body)


class _Face:
    """A unit-square face; valueAt gives (u, v)."""
    ParameterRange = (0.0, 1.0, 0.0, 1.0)

    def valueAt(self, u, v):
        return (u, v)

    def isInside(self, point, tolerance, on_face):
        return True


class _Bounds:
    """The result's faces: the strip u < 0.2 of the old face is covered (off the result)."""

    def __init__(self, faces):
        pass

    def distToShape(self, vertex):
        return (5.0 if vertex[0] < 0.2 else 0.0,)


class ConsumedInPart(unittest.TestCase):
    """BUG-3792 (+1): M8's tube +1 covers only part of the branch bore's saddle end; the centre point was still on
    the result, so the coaxial relation read as lost and the pull was refused."""

    def test_face_covered_in_part_counts_as_consumed(self):
        import sys
        from foamcad.direct import handlers
        part = SimpleNamespace(Compound=_Bounds, Vertex=lambda point: point)
        saved = sys.modules.get("Part")
        sys.modules["Part"] = part
        self.addCleanup(lambda: sys.modules.__setitem__("Part", saved) if saved else sys.modules.pop("Part"))
        before = SimpleNamespace(Faces=[_Face()], BoundBox=SimpleNamespace(DiagonalLength=10.0))
        after = SimpleNamespace(Faces=[])
        self.assertTrue(handlers._consumed_test(before, after)(1))
        self.assertFalse(handlers._consumed_test(before, after, edited=["Face1"])(1))

if __name__ == "__main__":
    unittest.main()
