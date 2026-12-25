# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4560: what a routed Boolean's commit turn measures on the owner thread.

offload_heal_pavilion_check on ERE-3 (sampled owner stacks): the routed Fuse's commit spent 2.8 s of its 3.1 s turn in
two `Shape.Volume` reads of the pavilion that only a Cut's "removed nothing" rule uses, and the routed Common ~1 s
placing every face edge with `findSubShape` for the H-1 seam check. The volumes are now asked for only when the rule
needs them, and `_seam_indices` places edges by hashCode bucket + `isSame`. Plain stand-ins; runs without FoamCAD.
"""

from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path
from types import SimpleNamespace

_MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_MODULE))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

_APP = types.ModuleType("FoamApp")
_APP.Console = types.SimpleNamespace(PrintLog=lambda *_: None, PrintWarning=lambda *_: None,
                                     PrintMessage=lambda *_: None, PrintError=lambda *_: None)
_APP.addDocumentObserver = lambda *_: None
_STUBS = ModuleStubs({"FoamApp": _APP, "FoamGui": types.ModuleType("FoamGui")})
with _STUBS:
    from foamcad.cad import handlers as cad_handlers  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


def _topology(faces, edges):
    return SimpleNamespace(Faces=[1] * faces, Edges=[1] * edges)


class _Never:
    def __call__(self):
        raise AssertionError("the volume was measured although the rule did not need it")


class LazyVolumes(unittest.TestCase):
    def test_fuse_and_common_measure_nothing(self):
        for command, type_id in (("CAD.BOOLEAN.FUSE", "Part::MultiFuse"), ("CAD.BOOLEAN.COMMON", "Part::Common")):
            self.assertEqual(cad_handlers.cut_removed_nothing(command, type_id, _Never(), _Never(),
                                                              _topology(10, 20), _topology(10, 20)), "")

    def test_a_cut_that_changed_the_topology_measures_nothing(self):
        self.assertEqual(cad_handlers.cut_removed_nothing("CAD.BOOLEAN.CUT", "Part::Cut", _Never(), _Never(),
                                                          _topology(2000, 5000), _topology(2004, 5012)), "")

    def test_a_real_shape_is_counted_by_the_core_not_listed(self):
        """BUG-5056: `len(shape.Faces)` built a Python object per face, on both shapes, in every commit."""
        class Real:
            Volume = 5.0

            def __init__(self, faces, edges):
                self.counts = {"Face": faces, "Edge": edges}

            def countElement(self, kind):
                return self.counts[kind]

            @property
            def Faces(self):
                raise AssertionError("the face list was built to count it")
            Edges = Faces

            @property
            def Solids(self):
                return [self]

        self.assertEqual(cad_handlers.cut_removed_nothing("CAD.BOOLEAN.CUT", "Part::Cut", _Never(), _Never(),
                                                          Real(2336, 7000), Real(2353, 7072)), "")
        self.assertEqual(cad_handlers._solid_volumes(Real(2336, 7000)), [5.0])
        self.assertFalse(cad_handlers._inverted(Real(2336, 7000)))

    def test_a_cut_with_the_same_topology_is_judged_by_volume(self):
        calls = []

        def volume(value):
            def measure():
                calls.append(value)
                return value
            return measure

        self.assertEqual(cad_handlers.cut_removed_nothing("CAD.BOOLEAN.CUT", "Part::Cut", volume(24000.0),
                                                          volume(24000.0), _topology(6, 12), _topology(6, 12)),
                         "does not overlap")
        self.assertEqual(calls, [24000.0, 24000.0])
        self.assertEqual(cad_handlers.cut_removed_nothing("CAD.BOOLEAN.CUT", "Part::Cut", volume(24000.0),
                                                          volume(18000.0), _topology(6, 12), _topology(6, 12)), "")

    def test_an_unmeasurable_base_is_not_judged_and_the_result_is_not_measured(self):
        self.assertEqual(cad_handlers.cut_removed_nothing("CAD.BOOLEAN.CUT", "Part::Cut", lambda: None, _Never(),
                                                          _topology(6, 12), _topology(6, 12)), "")

    def test_plain_numbers_still_work(self):
        self.assertEqual(cad_handlers.cut_removed_nothing("DIRECT.COMBINE.SUBTRACT", "Part::Cut", 24000.0, 24000.0),
                         "does not overlap")
        self.assertEqual(cad_handlers.cut_removed_nothing("DIRECT.COMBINE.SUBTRACT", "Part::Cut", None, 1.0), "")


class _Edge:
    """An edge handle: `tshape` stands for TShape + Location (what isSame and hashCode see)."""

    def __init__(self, tshape, seam_on=(), degenerated=False, hash_override=None):
        self.tshape, self.seam_on, self.Degenerated = tshape, set(seam_on), degenerated
        self._hash = hash_override

    def hashCode(self):
        return self._hash if self._hash is not None else hash(self.tshape) % 1000

    def isSame(self, other):
        return self.tshape == other.tshape

    def isSeam(self, face):
        return face.name in self.seam_on


class _Shape:
    def __init__(self, edges, faces):
        self.Edges, self.Faces = edges, faces

    def findSubShape(self, _edge):
        raise AssertionError("findSubShape is no longer used to place face edges")


class SeamIndices(unittest.TestCase):
    def test_seams_found_by_bucket_without_find_sub_shape(self):
        # a cylinder-like body: edge 2 is the side face's seam; edge 4 degenerate (a cone apex) is never a seam
        e = [_Edge("a"), _Edge("seam", seam_on={"side"}), _Edge("b"), _Edge("apex", seam_on={"side"}, degenerated=True)]
        side = SimpleNamespace(name="side", Edges=[_Edge("a"), _Edge("seam", seam_on={"side"}),
                                                   _Edge("seam", seam_on={"side"}), _Edge("apex", degenerated=True)])
        cap = SimpleNamespace(name="cap", Edges=[_Edge("a"), _Edge("b")])
        self.assertEqual(cad_handlers._seam_indices(_Shape(e, [side, cap])), {2})  # noqa: SLF001

    def test_colliding_hashes_are_told_apart_by_is_same(self):
        e = [_Edge("x", hash_override=7), _Edge("y", seam_on={"f"}, hash_override=7)]
        face = SimpleNamespace(name="f", Edges=[_Edge("x", hash_override=7), _Edge("y", seam_on={"f"}, hash_override=7)])
        self.assertEqual(cad_handlers._seam_indices(_Shape(e, [face])), {2})  # noqa: SLF001

    def test_a_face_edge_not_in_the_shape_is_skipped(self):
        e = [_Edge("a")]
        face = SimpleNamespace(name="f", Edges=[_Edge("ghost", seam_on={"f"})])
        self.assertEqual(cad_handlers._seam_indices(_Shape(e, [face])), set())  # noqa: SLF001


if __name__ == "__main__":
    unittest.main()
