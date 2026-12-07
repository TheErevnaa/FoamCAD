# SPDX-License-Identifier: LGPL-2.1-or-later
"""Export and tessellation fixes from the tool deep dive (TD-L3-002/003/004,
L7-006/007/012/013). Plain CPython: the kernel is doubled.
"""

from __future__ import annotations

import json
import os
import struct
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.cad.units import Quantity  # noqa: E402
from foamcad.publish import handlers  # noqa: E402
from foamcad.publish.handlers import HANDLERS, PublishError  # noqa: E402
from foamcad.publish.patches import MAX_DEFAULT_DEVIATION_MM, write_stl_binary  # noqa: E402
from Test.test_export_patches import DOWN, UP, _Doc, _FacedShape, _Obj  # noqa: E402
from Test.test_publication_contract import _ContextFixture  # noqa: E402


class _Box:
    def __init__(self, low, high):
        self.XMin, self.YMin, self.ZMin = low
        self.XMax, self.YMax, self.ZMax = high


class _Datum(_Obj):
    """An App::Plane: has a face, but is reference geometry."""

    def isDerivedFrom(self, kind):  # noqa: N802 - FoamCAD API
        return kind == "App::DatumElement"


class _Solid:
    def __init__(self, volume):
        self.Volume = volume


class _Solidish:
    """A shape whose Volume is not the sum of its solids' (a compound)."""

    def __init__(self, volumes, volume=None):
        self.Solids = [_Solid(v) for v in volumes]
        self.Volume = sum(volumes) if volume is None else volume

    def isNull(self):
        return False


def _check(command_id, source, back, written=None, text=""):
    """Run `_check_export` with *source* objects and a file reading back as *back*."""
    part = SimpleNamespace(read=lambda _p: back, getShape=lambda o: o.Shape)
    objects = [SimpleNamespace(Shape=s) for s in source]
    with mock.patch.object(handlers, "_part", return_value=part), \
            mock.patch("os.path.isfile", return_value=True), \
            mock.patch("os.path.getsize", return_value=1), \
            mock.patch("builtins.open", mock.mock_open(read_data=text)):
        return handlers._check_export(command_id, "x.pending.step", objects, written or {})


class TestDeviationScalesWithTheModel(unittest.TestCase):
    """TD-L3-003: 0.1 mm on a 64 m aircraft is 6.2 M triangles and 1.36 GB."""

    def test_small_models_keep_the_fixed_default(self):
        self.assertEqual(handlers.suggested_deviation_mm(0.0), handlers.DEFAULT_DEVIATION_MM)
        self.assertEqual(handlers.suggested_deviation_mm(500.0), 0.1)

    def test_large_models_get_a_proportional_clamped_deviation(self):
        self.assertAlmostEqual(handlers.suggested_deviation_mm(64212.4), 1.284, places=3)
        self.assertEqual(handlers.suggested_deviation_mm(1e9), MAX_DEFAULT_DEVIATION_MM)

    def test_diagonal_spans_every_object(self):
        a = SimpleNamespace(Shape=SimpleNamespace(BoundBox=_Box((0, 0, 0), (3, 0, 0))))
        b = SimpleNamespace(Shape=SimpleNamespace(BoundBox=_Box((0, 0, 0), (0, 4, 0))))
        self.assertEqual(handlers.model_diagonal_mm([a, b]), 5.0)
        self.assertEqual(handlers.model_diagonal_mm([]), 0.0)

    def test_default_export_deviation_uses_the_model_size(self):
        shape = _FacedShape([UP])
        shape.BoundBox = _Box((0, 0, 0), (64000.0, 0, 0))
        ctx = SimpleNamespace(command=SimpleNamespace(params={}, command_id="DOC.EXPORT.STL"))
        self.assertAlmostEqual(handlers._deviation_mm(ctx, [_Obj("Big", shape)]), 1.28)
        ctx.command.params["deviation_mm"] = Quantity(0.5, "mm")
        self.assertEqual(handlers._deviation_mm(ctx, [_Obj("Big", shape)]), 0.5)


class TestBinaryStl(unittest.TestCase):
    def test_binary_stl_numbers_patches_in_file_order(self):
        path = os.path.join(self._tmp(), "b.stl")
        counts = write_stl_binary(path, [("inlet", [UP]), ("wall", [DOWN, UP])])
        self.assertEqual(counts, {"inlet": 1, "wall": 2})
        data = Path(path).read_bytes()
        self.assertEqual(len(data), 84 + 3 * 50)
        self.assertTrue(data[:80].startswith(b"FoamCAD patches: inlet wall"))
        self.assertEqual(struct.unpack("<I", data[80:84])[0], 3)
        facets = [struct.unpack("<12fH", data[84 + 50 * i:134 + 50 * i]) for i in range(3)]
        self.assertEqual([f[12] for f in facets], [0, 1, 1])
        self.assertEqual(facets[1][:3], (0.0, 0.0, -1.0))

    def _tmp(self):
        import tempfile

        return tempfile.mkdtemp(prefix="foamcad_binstl_")


class TestExportSet(_ContextFixture):
    """TD-L3-004: origin planes were exported (BREP rollback, empty STL patches)."""

    def test_datum_planes_are_not_exported(self):
        document = _Doc([_Obj("Duct", _FacedShape([UP, DOWN])), _Datum("XY_Plane", _FacedShape([UP]))])
        self.surface("Inlet", faces=("Face1",), object_name="Duct")
        path = os.path.join(self.tmp, "duct.stl")
        ctx = self.context("DOC.EXPORT.STL", document, path=path)
        HANDLERS["DOC.EXPORT.STL"](ctx)
        self.assertEqual(ctx.artifacts[-1].payload["objects"], ["Duct"])

    def test_binary_export_is_recorded_in_the_receipt(self):
        document = _Doc([_Obj("Duct", _FacedShape([UP, DOWN]))])
        self.surface("Inlet", faces=("Face1",), object_name="Duct")
        path = os.path.join(self.tmp, "duct.stl")
        ctx = self.context("DOC.EXPORT.STL", document, path=path, binary=True)
        HANDLERS["DOC.EXPORT.STL"](ctx)
        receipt = json.loads(Path(path + ".json").read_text(encoding="utf-8"))
        self.assertTrue(receipt["binary"])
        self.assertEqual(list(receipt["patches"]), ["Duct", "inlet"])
        self.assertEqual(os.path.getsize(path), 84 + 2 * 50)


class _Counted(_FacedShape):
    """A many-faced body whose faces count their reads (ISSUE-26)."""

    def __init__(self, n):
        super().__init__([UP] * n)
        self.read = 0
        for face in self.Faces:
            face.tessellate = self._reader(face.tessellate)

    def _reader(self, tessellate):
        def read(tolerance):
            self.read += 1
            return tessellate(tolerance)

        return read

    def cleaned(self):
        return self


class _Cancel:
    """A progress indicator the user cancels at the first step."""

    def next(self, _check):  # noqa: A003 - FoamCAD API
        raise RuntimeError("cancelled")

    def stop(self):
        pass


class TestStlCancelInsideABody(unittest.TestCase):
    """ISSUE-26: an STL cancel acted only between bodies."""

    def run_patches(self, shape, indicator=None, names=None):
        meshed = []
        part = SimpleNamespace(makeCompound=lambda chunk: SimpleNamespace(
            tessellate=lambda _tol: meshed.append(len(chunk))))
        ctx = SimpleNamespace(command=SimpleNamespace(command_id="DOC.EXPORT.STL"), warnings=[])
        with mock.patch.object(handlers, "_part", return_value=part), \
                mock.patch.object(handlers, "_progress_indicator", return_value=indicator):
            patches = handlers._surface_patches(
                ctx, [_Obj("Big", shape)], 0.1, {"Big": names or {}}, {})
        return patches, meshed

    def test_a_cancel_stops_inside_one_large_body(self):
        step = getattr(handlers, "_FACES_PER_STEP", 64)
        shape = _Counted(3 * step)
        with self.assertRaisesRegex(PublishError, "cancelled while tessellating"):
            self.run_patches(shape, _Cancel())
        self.assertEqual(shape.read, step)  # one chunk read, not the body

    def test_chunks_keep_every_face_and_its_region_name(self):
        step = getattr(handlers, "_FACES_PER_STEP", 64)
        shape = _Counted(2 * step + 1)
        patches, meshed = self.run_patches(shape, names={f"Face{step + 1}": "inlet"})
        self.assertEqual(meshed, [step, step, 1])
        self.assertEqual({name: len(t) for name, t in patches}, {"Big": 2 * step, "inlet": 1})


class TestGltfImport(unittest.TestCase):
    """ISSUE-26: glTF was export-only."""

    def test_gltf_is_an_import_format_read_as_a_mesh(self):
        from foamcad.facade.params import DECLARED
        from foamcad.prep.handlers import _IMPORT_FORMATS, _MESH_FORMATS
        from foamcad.prep.handlers import HANDLERS as PREP

        self.assertEqual(_IMPORT_FORMATS.get("DOC.IMPORT.GLTF"), (".glb", ".gltf"))
        self.assertIn("DOC.IMPORT.GLTF", _MESH_FORMATS)
        self.assertIn("DOC.IMPORT.GLTF", PREP)
        self.assertEqual(DECLARED.get("DOC.IMPORT.GLTF"), DECLARED["DOC.IMPORT.STL"])


class TestReadBack(unittest.TestCase):
    """TD-L3-002: a compound's Volume is not the sum of its solids'."""

    def test_volume_is_compared_solid_by_solid(self):
        source = [_Solidish([100.0, 50.0], volume=140.0)]  # compound: Volume lies
        back = _Solidish([100.0, 50.0], volume=135.0)
        evidence = _check("DOC.EXPORT.BREP", source, back)
        self.assertEqual(evidence["roundtrip_volume_error_mm3"], 0.0)

    def test_a_real_loss_is_refused_in_plain_words(self):
        source = [_Solidish([604062.0e6])]
        back = _Solidish([594942.0e6])
        with self.assertRaises(PublishError) as caught:
            _check("DOC.EXPORT.BREP", source, back)
        message = str(caught.exception)
        self.assertIn("1.5 % less volume", message)
        self.assertIn("5.949e+11 mm³ read back", message)
        self.assertNotIn("000000", message)

    def test_iges_body_names_it_cannot_carry_are_reported_not_refused(self):
        text = " " * 72 + "P\n"  # no 406 name entities at all
        evidence = _check("DOC.EXPORT.IGES", [_Solidish([1.0])], _Solidish([1.0]),
                          {"bodies": ["Fuselage"]}, text)
        self.assertEqual(evidence["names_not_carried"], ["Fuselage"])

    def test_iges_region_names_stay_required(self):
        with self.assertRaisesRegex(PublishError, "face names missing"):
            _check("DOC.EXPORT.IGES", [_Solidish([1.0])], _Solidish([1.0]),
                   {"bodies": [], "face_names": ["inlet"]}, " " * 72 + "P\n")


class TestPublishGuiHelpers(unittest.TestCase):
    """L7-006/007/012/013: pure helpers behind the Validate/Publish panel."""

    @classmethod
    def setUpClass(cls):
        # test_gui_publish stubs FoamApp/FoamGui when they are absent.
        from Test.test_gui_publish import publish

        cls.helpers = publish

    def test_no_fluid_volume_has_a_next_step(self):
        step = self.helpers.next_step("VOLUME.NO_FLUID_VOLUME")
        self.assertIn("Name Volume", step)

    def test_a_filter_never_hides_every_row(self):
        rows = [{"category": "Domain"}, {"category": "Naming"}]
        self.assertEqual(self.helpers.hidden_rows(rows, "Domain"), [False, True])
        self.assertEqual(self.helpers.hidden_rows(rows, "Geometry"), [False, False])
        self.assertEqual(self.helpers.hidden_rows([], "Geometry"), [])

    def test_unassigned_entities_become_face_selections(self):
        picks = self.helpers.face_selection(["Doc#Box.Face3", "Cyl.Face1", "Doc#Whole"])
        self.assertEqual(picks, [("Box", "Face3"), ("Cyl", "Face1")])

    def test_tessellation_options_reach_the_facade_as_quantities(self):
        params = self.helpers.tessellation_params(0.5, 30.0, True)
        self.assertEqual(params["deviation_mm"], Quantity(0.5, "mm"))
        self.assertEqual(params["feature_angle"], Quantity(30.0, "deg"))
        self.assertTrue(params["per_patch_files"])
        self.assertEqual(sorted(self.helpers.tessellation_params(0.5)), ["deviation_mm"])


if __name__ == "__main__":
    unittest.main()
