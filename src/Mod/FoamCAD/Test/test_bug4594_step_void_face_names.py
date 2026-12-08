# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4594: a hollow solid's inner-shell face names survive the STEP read-back (Import/App/ReaderStep.cpp).

A 26,000 mm³ fluid solid with six outer faces named fluid_all and six cavity faces named cavity was written with
six ADVANCED_FACE names of each, but `Import.insert(faceNames=True)` (`step_compare.read_xde`) returned only the
outer six: OCCT's STEPCAFControl_Reader names the faces of a solid's outer shell only (ExpandManifoldSolidBrep
reads Outer()), never those of a BREP_WITH_VOIDS' inner shells. `ReaderStep::read` now names the void faces from
their representation items when sub-shape names are read. Under plain CPython this file checks the reader source;
with FoamCAD's Python (FoamApp, Part, Import) it writes the split and all-one-name fixtures and reads them back.
"""

import importlib.util
import os
import sys
import tempfile
import unittest
from pathlib import Path

_MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_MODULE))
ROOT = _MODULE.parents[2]
READER = ROOT / "src" / "Mod" / "Import" / "App" / "ReaderStep.cpp"


@unittest.skipUnless(READER.is_file(), "needs the source tree")
class VoidFacesAreNamed(unittest.TestCase):
    def test_the_reader_names_the_faces_of_every_void(self):
        source = READER.read_text("utf-8")
        self.assertIn("Handle(StepShape_BrepWithVoids)::DownCast(model->Value(i))", source)
        self.assertIn("solid->VoidsValue(v)", source)
        self.assertIn("oriented->ClosedShellElement()", source)
        self.assertIn("TransferBRep::ShapeResult(tp, face)", source)
        self.assertIn("TDataStd_Name::Set(sub, it->second);", source)

    def test_only_when_sub_shape_names_are_read(self):
        source = READER.read_text("utf-8")
        body = source[source.index("void ReaderStep::read("):]
        self.assertIn('if (Interface_Static::IVal("read.stepcaf.subshapes.name") != 0) {\n'
                      "        nameVoidFaces(aReader, hDoc);", body)
        self.assertLess(body.index("aReader.Transfer(hDoc);"), body.index("nameVoidFaces(aReader, hDoc);"))


def _runtime() -> bool:
    return all(importlib.util.find_spec(name) for name in ("FoamApp", "Part", "Import"))


@unittest.skipUnless(_runtime(), "needs FoamCAD's Python (FoamApp, Part, Import)")
class HollowSolidReadBack(unittest.TestCase):
    """The register's fixture: a 40 x 30 x 20 mm box with a closed 20 x 10 x 10 mm cavity (24,000 - 2,000)."""

    def setUp(self):
        import FoamApp
        import Part

        self.doc = FoamApp.newDocument("Bug4594", hidden=True, temp=True)
        self.addCleanup(FoamApp.closeDocument, self.doc.Name)
        shape = Part.makeBox(40, 30, 20).cut(Part.makeBox(20, 10, 10, FoamApp.Vector(10, 10, 5)))
        self.assertEqual(len(shape.Solids), 1)
        self.assertEqual(len(shape.Solids[0].Shells), 2, "one solid with an inner shell")
        self.body = self.doc.addObject("Part::Feature", "Fluid")
        self.body.Shape = shape
        self.doc.recompute()
        self.folder = tempfile.mkdtemp(prefix="bug4594-")

    def _inner(self, face) -> bool:
        box = face.BoundBox
        return box.XMin >= 9.999 and box.XMax <= 30.001 and box.YMin >= 9.999 and box.YMax <= 20.001 \
            and box.ZMin >= 4.999 and box.ZMax <= 15.001

    def _read_back(self, outer, inner):
        from foamcad.cad import step_compare
        from foamcad.publish.handlers import write_xcaf

        names = {f"Face{i}": inner if self._inner(face) else outer
                 for i, face in enumerate(self.body.Shape.Faces, 1)}
        self.assertEqual(sorted(names.values()).count(inner), 6 if inner != outer else 12)
        path = os.path.join(self.folder, f"{outer}-{inner}.step")
        write_xcaf([self.body], path, face_names={self.body.Name: names}, schema="AP242", unit="M")
        counts: dict = {}
        for occ in step_compare.read_xde(path)["occurrences"]:
            for name in occ.get("face_names") or []:
                counts[name] = counts.get(name, 0) + 1
        return counts

    def test_split_names_read_back_six_each(self):
        self.assertEqual(self._read_back("fluid_all", "cavity"), {"fluid_all": 6, "cavity": 6})

    def test_one_name_reads_back_all_twelve(self):
        self.assertEqual(self._read_back("fluid_all", "fluid_all"), {"fluid_all": 12})


if __name__ == "__main__":
    unittest.main()
