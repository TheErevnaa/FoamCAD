# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4269 (and the Move-a-copy refusal BUG-4223): an old file's PullRadius node stored a result an older build
made; rebuilt by today's code its edges came back in another order, and Chamfer001's Edge36 named a groove circle
instead of the end it was made on (same volume, no word), while a copy of the Body was refused. A dress-up that still
builds but whose edges now name other geometry is put back on its edges, found by geometry, and the edit says so;
a Move copy follows the copied dress-ups against the original's base shape. Fakes stand in for FoamCAD.
"""
import sys
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

_STUBS = ModuleStubs({'FoamApp': types.ModuleType('FoamApp')})

with _STUBS:
    from foamcad.direct import handlers as direct_handlers  # noqa: E402
    from foamcad.param import handlers as param  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


class _V:
    def __init__(self, x):
        self.x = x

    def __sub__(self, other):
        return SimpleNamespace(Length=abs(self.x - other.x))


class Circle:
    pass


def _edge(x, length=10.0):
    return SimpleNamespace(Curve=Circle(), Length=length, CenterOfMass=_V(x))


class _Shape:
    def __init__(self, edges):
        self.edges = edges

    def isNull(self):
        return False

    def getElement(self, name):
        return self.edges[name]


class _Doc:
    def __init__(self, objects):
        self.objects = {o.Name: o for o in objects}
        self.recomputes = 0

    def getObject(self, name):
        return self.objects.get(name)

    def recompute(self):
        self.recomputes += 1


def _setup(current_edge36_x):
    old = _Shape({"Edge36": _edge(0.0)})  # the end circle at x 0
    new = _Shape({"Edge36": _edge(current_edge36_x), "Edge40": _edge(0.0)})
    base = SimpleNamespace(Name="PullRadius003", Shape=new, State=[])
    chamfer = SimpleNamespace(Name="Chamfer001", State=[], Base=(base, ["Edge36"]), Shape=None)
    return _Doc([base, chamfer]), chamfer, old


class HealthyDressupRetarget(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(param, "_bad_state", lambda obj: "Invalid" in (getattr(obj, "State", []) or []))
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_retargeted_chamfer_goes_back_on_its_edge(self):
        doc, chamfer, old = _setup(145.0)  # Edge36 now names the groove circle at x 145
        refind = SimpleNamespace(chosen=["Edge40"])
        with mock.patch.object(param, "_edge_memory", return_value=[]), \
                mock.patch.object(param, "_refind", return_value=refind):
            followed = param._follow_dressup_edges(doc, {"Chamfer001": ("PullRadius003", ["Edge36"], old)}, healthy=True)
        self.assertEqual(followed, ["Chamfer001"])
        self.assertEqual(chamfer.Base[1], ["Edge40"])

    def test_same_edge_is_left_alone(self):
        doc, chamfer, old = _setup(0.0)
        with mock.patch.object(param, "_refind", side_effect=AssertionError("no refind for the same edge")):
            followed = param._follow_dressup_edges(doc, {"Chamfer001": ("PullRadius003", ["Edge36"], old)}, healthy=True)
        self.assertEqual(followed, [])
        self.assertEqual(chamfer.Base[1], ["Edge36"])

    def test_not_found_again_is_left_as_it_is(self):
        doc, chamfer, old = _setup(145.0)
        with mock.patch.object(param, "_edge_memory", return_value=[]), \
                mock.patch.object(param, "_refind", return_value=SimpleNamespace(chosen=None)):
            self.assertEqual(param._follow_dressup_edges(doc, {"Chamfer001": ("PullRadius003", ["Edge36"], old)}, healthy=True), [])
        self.assertEqual(chamfer.Base[1], ["Edge36"])

    def test_parameter_edit_leaves_a_healthy_dressup(self):
        doc, chamfer, old = _setup(145.0)  # a parameter edit moves edges by design: nothing is guessed
        with mock.patch.object(param, "_refind", side_effect=AssertionError("no refind after a parameter edit")):
            self.assertEqual(param._follow_dressup_edges(doc, {"Chamfer001": ("PullRadius003", ["Edge36"], old)}), [])
        self.assertEqual(chamfer.Base[1], ["Edge36"])


class CopiedHistoryPairs(unittest.TestCase):
    def test_copied_dressup_pairs_by_type_edges_and_base(self):
        pull, pull2 = (SimpleNamespace(Name=n, TypeId="PartDesign::FeaturePython") for n in ("PullRadius003",
                                                                                             "PullRadius007"))
        a = [pull, SimpleNamespace(Name="Chamfer", TypeId="PartDesign::Chamfer", Base=(pull, ["Edge38", "Edge36"]))]
        b = [SimpleNamespace(Name="Chamfer001", TypeId="PartDesign::Chamfer", Base=(pull2, ["Edge38", "Edge36"])),
             pull2]  # the copies come in another order (seen on W3d-M7-ch3)
        self.assertEqual([(x.Name, y.Name) for x, y in direct_handlers.copied_dressups(a, b)],
                         [("Chamfer", "Chamfer001")])
        twin = SimpleNamespace(Name="Chamfer009", TypeId="PartDesign::Chamfer", Base=(pull, ["Edge38", "Edge36"]))
        self.assertEqual(direct_handlers.copied_dressups(a + [twin], b), [])  # two would fit: none guessed
        other = SimpleNamespace(Name="Chamfer001", TypeId="PartDesign::Chamfer", Base=(pull2, ["Edge1"]))
        self.assertEqual(direct_handlers.copied_dressups(a, [other]), [])

    def test_copy_follows_its_dressups(self):
        source = (Path(__file__).resolve().parents[1] / "foamcad" / "direct" / "handlers.py").read_text(
            encoding="utf-8").replace("\r\n", "\n")
        body = source[source.index("def _copy_placed("):source.index("def move_body(")]
        self.assertIn("copy = _rebuilt_or_plain_copy(ctx, doc, target, copy,", body)
        self.assertIn("else:\n            _follow_copied_dressups(ctx, doc, target, copy)", body)
        helper = source[source.index("def _rebuilt_or_plain_copy("):source.index("def _copy_placed(")]
        self.assertIn("if _follow_copied_dressups(ctx, doc, target, copy):", helper)


class _Placement:
    """A translation along x, enough for `_copy_placed`'s step arithmetic."""

    def __init__(self, x=0.0):
        self.x = x.x if isinstance(x, _Placement) else x  # Placement(other) copies it

    def __mul__(self, other):
        return _Placement(self.x + other.x)

    def inverse(self):
        return _Placement(-self.x)


class _CopyShape:
    def isNull(self):
        return False

    def copy(self):
        return self


class _CopyDoc:
    def __init__(self, target):
        self.objects = {target.Name: target}
        self.removed = []

    @property
    def Objects(self):
        return list(self.objects.values())

    def getObject(self, name):
        return self.objects.get(name)

    def removeObject(self, name):
        self.removed.append(name)
        del self.objects[name]

    def _add(self, name, type_id):
        obj = SimpleNamespace(Name=name, TypeId=type_id, Label=name, Placement=None, InList=[], OutList=[])
        self.objects[name] = obj
        return obj

    def copyObject(self, target, with_dependencies):
        made = [self._add("Sketch001", "Sketcher::SketchObject"), self._add("Chamfer001", "PartDesign::Chamfer")]
        copy = self._add("Body001", target.TypeId)
        copy.OutListRecursive = made + list(target.OutListRecursive)  # a shared input is not the copy's
        return copy

    def addObject(self, type_id, name):
        return self._add(name, type_id)


class MoveCopyNeverRefused(unittest.TestCase):
    """BUG-4223: Move a copy of W3d-M7-ch3's Body was refused, "Body001 broke 1 dependent object(s): Chamfer001": the
    copy's history rebuilt by today's code no longer built the chamfer. When finding its edges again does not save
    it either, the copy is a plain solid of the source's shape and the move commits; the source is untouched."""

    def test_unrebuildable_copy_becomes_a_plain_solid(self):
        target = SimpleNamespace(Name="Body", Label="Body", TypeId="PartDesign::Body", Placement=_Placement(0.0),
                                 Shape=_CopyShape(), InList=[], OutList=["Sketch"])
        doc = _CopyDoc(target)
        target.OutListRecursive = [doc._add("Spreadsheet", "Spreadsheet::Sheet")]
        ctx = SimpleNamespace(warnings=[], modified=[])
        recomputed = []

        def recompute(_ctx, obj, *args, **kwargs):
            recomputed.append(obj.Name)
            if obj.Name == "Body001":
                raise direct_handlers.GeometryError("DIRECT.MOVE.BODY: Body001 broke 1 dependent object(s): Chamfer001")

        recorded = []
        with mock.patch.object(direct_handlers, "_foamcad", return_value=SimpleNamespace(Placement=_Placement)),                 mock.patch.object(direct_handlers, "_doc", return_value=doc),                 mock.patch.object(direct_handlers, "_recompute", side_effect=recompute),                 mock.patch.object(direct_handlers, "_follow_copied_dressups", return_value=[]),                 mock.patch.object(direct_handlers, "next_label", return_value="Body001"),                 mock.patch.object(direct_handlers, "_record", side_effect=lambda c, o, *a, **k: recorded.append(o)),                 mock.patch.object(direct_handlers, "_warn_coincident"):
            direct_handlers._copy_placed(ctx, target, _Placement(0.0), 1, _Placement(50.0))
        self.assertEqual(sorted(doc.removed), ["Body001", "Chamfer001", "Sketch001"])
        plain = recorded[-1]
        self.assertEqual((plain.TypeId, plain.Label, plain.Placement.x), ("Part::Feature", "Body001", 50.0))
        self.assertIs(plain.Shape, target.Shape)
        self.assertEqual(target.Placement.x, 0.0)  # the source stays where it is
        self.assertIn("plain solid of Body's shape", " ".join(ctx.warnings))
        self.assertEqual(recomputed, ["Body001", "Copy", "Body"])


if __name__ == "__main__":
    unittest.main()
