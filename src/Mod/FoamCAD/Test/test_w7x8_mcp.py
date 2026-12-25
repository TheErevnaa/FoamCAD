# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W7-X8: lane J MCP defects at unit level.

BUG-3452 (W7-R-J-001): DOC.SAVE_AS gave no reply within 120 s. A server started with ``--checkpoints <folder>``
writes every document's checkpoints into that folder; Save As copied (and hashed twice) all of them, 32,000 files
after the R/J sweep. Only the saved document's own checkpoints are copied now; the workflow bundle likewise.
BUG-3453 (W7-R-J-002): PUB.IFC_CLASSIFY leaked "TypeError: undefined curve type" for a document with a sphere: the
sphere's pole edges are degenerate and have no curve.
BUG-3454 (W7-R-J-003): CAD.BIM.ELEMENT.SET / IFC_ELEMENTS refused "IfcWall"; fixed by W7-X5 (BUG-3439, ifc_class),
pinned here for the schema spelling of the plain class.

P24-W7X8-001: CAD.ASSEMBLY.MATE.CREATE / MATEREF.APPLY with "P1Link.Face2" on an App::Part component met a null
shape (the native sub-path "Face2" of a link to a part resolves to nothing); the face is now named through the body
inside the part ("Box.Face2").

The live half is Test/w7x8_mcp_check.py (MCP journey).
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

_MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_MODULE))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _module_stubs import patch_modules  # noqa: E402
sys.path.insert(0, str(Path(__file__).resolve().parent))

from foamcad.agent import workflow  # noqa: E402
from foamcad.agent.persistence import PROPERTY  # noqa: E402
from foamcad.agent.workflow import WorkflowService, migrate_checkpoints  # noqa: E402
from test_recipe_store import Document, model  # noqa: E402


class SharedCheckpointFolderTests(unittest.TestCase):
    """BUG-3452: Save As and the bundle copy the document's own checkpoints, not the shared folder."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.temp = Path(temp.name)
        patcher = mock.patch.object(workflow, "_app_data_checkpoints", lambda: self.temp / "appdata")
        patcher.start()
        self.addCleanup(patcher.stop)
        self.shared = self.temp / "server-checkpoints"
        # Two other documents (other sessions of the same server) wrote into the shared folder first.
        for name in ("Other1", "Other2"):
            other = WorkflowService(model(Document(name)))
            other.checkpoint_directory = self.shared
            for k in range(3):
                other.checkpoint(f"{name} {k}")
        self.document = Document("Saved")
        self.service = WorkflowService(model(self.document))
        self.service.checkpoint_directory = self.shared
        self.own = [self.service.checkpoint("own 1")["id"], self.service.checkpoint("own 2")["id"]]
        self.assertEqual(len(list(self.shared.glob("*.foamcad"))), 8)

    def test_save_as_copies_only_the_documents_checkpoints(self):
        self.document.FileName = str(self.temp / "work" / "saved.foamcad")
        (self.temp / "work").mkdir()
        moved = migrate_checkpoints(self.document, self.document.FileName)
        target = self.temp / "work" / "saved.workflow" / "checkpoints"
        self.assertEqual((Path(moved["to"]), moved["copied"]), (target, 4))
        self.assertEqual(sorted(p.stem for p in target.glob("*.foamcad")), sorted(self.own))
        for identifier in self.own:  # each copy is the verified checkpoint
            record = json.loads((target / (identifier + ".json")).read_text(encoding="utf-8"))
            self.assertEqual(workflow._sha256(target / (identifier + ".foamcad")), record["sha256"])

    def test_a_checkpoint_without_a_record_is_still_copied(self):
        orphan = self.shared / "0f0f0f0f-0000-4000-8000-000000000000.foamcad"
        orphan.write_bytes(b"no record")
        self.document.FileName = str(self.temp / "saved.foamcad")
        moved = migrate_checkpoints(self.document, self.document.FileName)
        self.assertEqual(moved["copied"], 5)

    def test_a_document_without_a_graph_copies_as_before(self):
        payload = json.loads(getattr(self.document, PROPERTY))
        payload.pop("graph")
        setattr(self.document, PROPERTY, json.dumps(payload))
        self.document.FileName = str(self.temp / "saved.foamcad")
        self.assertEqual(migrate_checkpoints(self.document, self.document.FileName)["copied"], 16)

    def test_bundle_copies_only_the_documents_checkpoints(self):
        self.document.saveCopy = lambda path, _whole=False: Path(path).write_bytes(b"model")
        with mock.patch.object(workflow, "write_view_state", lambda *a: False):
            self.service.export_bundle(self.temp / "bundle")
        names = sorted(p.stem for p in (self.temp / "bundle" / "checkpoints").glob("*.foamcad"))
        self.assertEqual(names, sorted(self.own))


class _Edge:
    def __init__(self, degenerated, curve=None, points=()):
        self.Degenerated, self._curve, self._points = degenerated, curve, points

    @property
    def Curve(self):
        if self._curve is None:
            raise TypeError("undefined curve type")
        return self._curve

    def discretize(self, _n):
        return [SimpleNamespace(x=x, y=y) for x, y in self._points]


class Circle:
    pass


class IfcClassifySphereTests(unittest.TestCase):
    """BUG-3453: a degenerate edge (a sphere's pole) is skipped, not a TypeError."""

    def test_degenerate_edges_are_skipped(self):
        from foamcad.publish.ifc_classify import shape_plan_extents
        ring = [(8.0, 0.0), (0.0, 8.0), (-8.0, 0.0), (0.0, -8.0)]
        shape = SimpleNamespace(Vertexes=[SimpleNamespace(X=0.0, Y=0.0)] * 2,
                                Edges=[_Edge(True), _Edge(False, Circle(), ring), _Edge(True)],
                                BoundBox=SimpleNamespace(ZLength=16.0))
        dx, dy, dz, _angle = shape_plan_extents(shape)
        self.assertEqual((round(dx, 6), round(dy, 6), dz), (16.0, 16.0, 16.0))


class IfcWallSpellingTests(unittest.TestCase):
    """BUG-3454: the schema spelling of a plain class names the listed entry (W7-X5 ifc_class)."""

    def test_ifcwall_names_wall(self):
        from foamcad.cad.bim_ops import ifc_class
        listed = ["Undefined", "Wall", "Wall Standard Case", "Wall Elemented Case"]
        self.assertEqual(ifc_class("IfcWall", listed, "Wall"), "Wall")
        self.assertEqual(ifc_class("IfcWallStandardCase", listed, "Wall"), "Wall Standard Case")



class _Vec(SimpleNamespace):
    pass


def _face(x, area):
    return SimpleNamespace(CenterOfMass=_Vec(x=x, y=0.0, z=0.0), Area=area)


class _Null:
    def isNull(self):
        return True


class _FakePart:
    """Part.getShape over a part P1 holding a hidden operand Cut0 and the body Box (faces shared by position)."""

    def __init__(self):
        self.box = [_face(0.0, 200.0), _face(30.0, 200.0), _face(15.0, 600.0)]
        self.part_shape = SimpleNamespace(getElement=lambda name: self.box[int(name[4:]) - 1])

    def getShape(self, obj, sub="", needSubElement=False):
        if needSubElement:
            if sub.startswith("Box."):
                return SimpleNamespace(isNull=lambda: False)
            return _Null()
        if sub == "":
            return self.part_shape
        if sub == "Cut0.":
            return SimpleNamespace(Faces=[_face(30.0, 200.0)])
        if sub == "Box.":
            return SimpleNamespace(Faces=list(self.box))
        raise ValueError(sub)


def _child(name, visible):
    return SimpleNamespace(Name=name, Shape=object(), Visibility=visible, isDerivedFrom=lambda t: False)


class GroupElementTests(unittest.TestCase):
    """P24-W7X8-001: an element of a component's own shape is named through the visible body carrying it."""

    def setUp(self):
        self.fake = _FakePart()
        part = SimpleNamespace(Group=[_child("Cut0", False), _child("Box", True)])
        part.getLinkedObject = lambda deep=True: part
        self.component = part
        mod = SimpleNamespace(getShape=self.fake.getShape)
        patcher = patch_modules({"Part": mod})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_face_of_part_named_through_visible_body(self):
        from foamcad.cad.assembly_operations import _group_element
        self.assertEqual(_group_element(self.component, "", "Face2"), ("Box.", "Face2"))
        self.assertEqual(_group_element(self.component, "", "Face3"), ("Box.", "Face3"))

    def test_resolvable_reference_unchanged(self):
        from foamcad.cad.assembly_operations import _group_element
        self.assertEqual(_group_element(self.component, "Box.", "Face1"), ("Box.", "Face1"))

    def test_unknown_element_kept_as_given(self):
        from foamcad.cad.assembly_operations import _group_element
        self.assertEqual(_group_element(self.component, "", "Face9"), ("", "Face9"))


class BSplineSurface:
    """A net whose ends are unclamped (multiplicity 1, as a periodic net made non-periodic) until segmented."""

    UDegree = VDegree = 3

    def __init__(self):
        self.mults = [1, 1, 2, 1, 1]
        self.segmented = None

    def copy(self):
        return self

    def isUPeriodic(self):
        return False

    isVPeriodic = isUPeriodic

    def bounds(self):
        return (0.0, 1.0, 0.0, 1.0)

    def segment(self, *box):
        self.segmented = box
        self.mults = [4, 2, 4]

    def getUMultiplicities(self):
        return list(self.mults)

    getVMultiplicities = getUMultiplicities

    def scaleKnotsToBounds(self, *box):
        pass


class SurfaceBoundClampTests(unittest.TestCase):
    """P24-W7X8-003: Replace NURBS on a closed loft leaked "Geom_BSplineSurface::InsertUKnots" (an unclamped net
    took knots at its ends); the net is clamped first, and any kernel refusal is a BoundUnavailable."""

    def face(self):
        return SimpleNamespace(Surface=BSplineSurface(), Wires=[object()], ParameterRange=(0.0, 1.0, 0.0, 1.0))

    def test_unclamped_net_is_segmented_to_clamp_it(self):
        from foamcad.cad import surface_bound as sb
        with mock.patch.object(sb, "_covers_rectangle", lambda f: True):
            surface = sb.unit_square(self.face(), "original")
        self.assertEqual(surface.segmented, (0.0, 1.0, 0.0, 1.0))
        self.assertEqual(surface.getUMultiplicities(), [4, 2, 4])

    def test_kernel_refusal_is_no_bound(self):
        from foamcad.cad import surface_bound as sb

        def refuse(a, b):
            raise RuntimeError("Geom_BSplineSurface::InsertUKnots")
        with mock.patch.object(sb, "unit_square", lambda f, role: f), \
                mock.patch.object(sb, "_orient", lambda a, b: (b, (False, False, False))), \
                mock.patch.object(sb, "_compatible", refuse):
            with self.assertRaises(sb.BoundUnavailable) as caught:
                sb.certified_bound(object(), object())
        self.assertIn("could not be made compatible", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
