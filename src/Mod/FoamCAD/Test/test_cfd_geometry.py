# SPDX-License-Identifier: LGPL-2.1-or-later
"""PUB.CFD_GEOMETRY (CF-8): per-region export / one-step CFD geometry set.

Plain CPython: the kernel is doubled with a 100 x 40 x 20 mm box duct whose
areas are closed-form (inlet and outlet 800 mm2 each, walls 12000 mm2). The
FoamCADCmd round trip on a real solid is Test/cfd_geometry_check.py.
"""

from __future__ import annotations

import json
import os
import struct
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.cad.units import Quantity  # noqa: E402
from foamcad.publish import cfd_geometry, handlers  # noqa: E402
from foamcad.publish.handlers import HANDLERS, PublishError  # noqa: E402
from Test.test_export_patches import _Doc, _Obj  # noqa: E402
from Test.test_publication_contract import (  # noqa: E402
    _ContextFixture,
    _passed_categories,
    _Report,
    _Vec,
)

L, W, H = 100.0, 40.0, 20.0


def _quad(a, b, c, d):
    return [a, b, c, d]


class _Surface:
    def __init__(self, name, radius=None):
        self.__class__ = type(name, (), {})
        if radius is not None:
            self.Radius = radius


class _QuadFace:
    """A planar quadrilateral face, tessellated into two triangles."""

    def __init__(self, corners, area=None, surface="Plane"):
        self.corners = corners
        a, b, c, d = corners
        side1 = (b[0] - a[0], b[1] - a[1], b[2] - a[2])
        side2 = (d[0] - a[0], d[1] - a[1], d[2] - a[2])
        cross = (side1[1] * side2[2] - side1[2] * side2[1],
                 side1[2] * side2[0] - side1[0] * side2[2],
                 side1[0] * side2[1] - side1[1] * side2[0])
        self.Area = area if area is not None else sum(v * v for v in cross) ** 0.5
        self.Surface = _Surface(surface)

    def tessellate(self, tolerance):  # noqa: ARG002
        points = [_Vec(*p) for p in self.corners]
        return points, [(0, 1, 2), (0, 2, 3)]


def _duct_faces():
    """Outward-wound faces: Face1 inlet (x=0), Face2 outlet (x=L), Face3..6 walls."""
    p = lambda x, y, z: (x, y, z)  # noqa: E731
    return [
        _QuadFace(_quad(p(0, 0, 0), p(0, 0, H), p(0, W, H), p(0, W, 0))),
        _QuadFace(_quad(p(L, 0, 0), p(L, W, 0), p(L, W, H), p(L, 0, H))),
        _QuadFace(_quad(p(0, 0, 0), p(L, 0, 0), p(L, 0, H), p(0, 0, H))),
        _QuadFace(_quad(p(0, W, 0), p(0, W, H), p(L, W, H), p(L, W, 0))),
        _QuadFace(_quad(p(0, 0, 0), p(0, W, 0), p(L, W, 0), p(L, 0, 0))),
        _QuadFace(_quad(p(0, 0, H), p(L, 0, H), p(L, W, H), p(0, W, H))),
    ]


class _Shell:
    def __init__(self, closed):
        self._closed = closed

    def isClosed(self):
        return self._closed


class _DuctShape:
    def __init__(self, faces=None, closed=True):
        self.Faces = faces or _duct_faces()
        self.Shells = [_Shell(closed)]
        self.Solids = [object()] if closed else []
        self.Volume = L * W * H
        self.calls = []

    def tessellate(self, tolerance, clean=False):
        self.calls.append((tolerance, bool(clean)))
        return [], []

    def cleaned(self):
        return self

    def exportBrepToString(self):
        return "duct-brep"

    def isNull(self):
        return False


def _first_solid(path):
    return Path(path).read_text(encoding="ascii")


def _read_ascii(path):
    """{solid name: [triangle, ...]} from an ASCII STL."""
    out, current, verts = {}, None, []
    for line in Path(path).read_text(encoding="ascii").splitlines():
        words = line.split()
        if words[:1] == ["solid"]:
            current = words[1]
            out[current] = []
        elif words[:1] == ["vertex"]:
            verts.append(tuple(float(v) for v in words[1:4]))
            if len(verts) == 3:
                out[current].append(tuple(verts))
                verts = []
    return out


def _area(tri):
    (ax, ay, az), (bx, by, bz), (cx, cy, cz) = tri
    ux, uy, uz = bx - ax, by - ay, bz - az
    vx, vy, vz = cx - ax, cy - ay, cz - az
    cross = (uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx)
    return 0.5 * sum(c * c for c in cross) ** 0.5


class TestCfdGeometry(_ContextFixture):
    def setUp(self):
        super().setUp()
        self.shape = _DuctShape()
        self.obj = _Obj("Duct", self.shape, "Duct")
        self.document = _Doc([self.obj])
        self.surface("Inlet", faces=("Face1",), object_name="Duct")
        self.surface("Outlet", faces=("Face2",), object_name="Duct")
        self.surface("Walls", faces=("Face3", "Face4", "Face5", "Face6"), object_name="Duct")
        self.out = os.path.join(self.tmp, "set")

    def run_op(self, **params):
        ctx = self.context("PUB.CFD_GEOMETRY", self.document, output_dir=self.out, **params)
        with mock.patch.object(handlers, "_validate",
                               return_value=(_Report(), ["f"], _passed_categories())), \
                mock.patch.object(handlers, "_refuse_if_unpublishable"):
            HANDLERS["PUB.CFD_GEOMETRY"](ctx)
        return ctx, next(a for a in ctx.artifacts if a.kind == "cfd_geometry")

    def test_op_is_bound(self):
        self.assertIs(HANDLERS["PUB.CFD_GEOMETRY"], cfd_geometry.cfd_geometry)

    def test_openfoam_preset_writes_the_triSurface_set_and_manifest(self):
        _ctx, artifact = self.run_op(preset="openfoam_snappy")
        tri = os.path.join(self.out, "constant", "triSurface")
        self.assertEqual(sorted(os.listdir(tri)),
                         ["geometry.stl", "inlet.stl", "outlet.stl", "walls.stl"])
        manifest = json.loads(Path(artifact.path).read_text(encoding="utf-8"))
        self.assertEqual(Path(artifact.path).parent, Path(self.out))
        self.assertEqual(manifest["preset"], "openfoam_snappy")
        self.assertEqual(manifest["units"], "m")
        self.assertEqual(manifest["format"], "ascii")
        regions = manifest["regions"]
        self.assertEqual(sorted(regions), ["inlet", "outlet", "walls"])
        self.assertEqual(regions["inlet"]["file"], "constant/triSurface/inlet.stl")
        self.assertEqual(regions["inlet"]["face_count"], 1)
        self.assertEqual(regions["walls"]["face_count"], 4)
        self.assertEqual(regions["inlet"]["triangle_count"], 2)
        self.assertEqual(regions["walls"]["triangle_count"], 8)
        self.assertAlmostEqual(regions["inlet"]["brep_area_mm2"], W * H, places=9)
        self.assertAlmostEqual(regions["walls"]["brep_area_mm2"], 2 * L * W + 2 * L * H, places=9)
        self.assertAlmostEqual(regions["walls"]["mesh_area_mm2"], 12000.0, places=6)
        self.assertEqual(regions["inlet"]["area_check"], "exact")
        self.assertEqual(regions["inlet"]["source_bodies"], ["Duct"])
        self.assertEqual(manifest["combined"]["file"], "constant/triSurface/geometry.stl")
        self.assertEqual(manifest["combined"]["triangle_count"], 12)
        self.assertEqual(len(manifest["bodies"][0]["hash"]), 64)
        self.assertEqual(manifest["revision"], str(self.rev))
        self.assertEqual(len(regions["inlet"]["sha256"]), 64)
        self.assertEqual(manifest["deviation_mm"], artifact.payload["deviation_mm"])

    def test_units_scale_the_written_coordinates(self):
        self.run_op(preset="openfoam_snappy")
        solids = _read_ascii(os.path.join(self.out, "constant", "triSurface", "inlet.stl"))
        xs = {v[0] for tri in solids["inlet"] for v in tri}
        ys = {v[1] for tri in solids["inlet"] for v in tri}
        self.assertEqual(xs, {0.0})
        self.assertEqual(ys, {0.0, 0.04})
        # exported triangle area, in m2, is the closed form 40 x 20 mm
        self.assertAlmostEqual(sum(_area(t) for t in solids["inlet"]), 800e-6, places=12)

    def test_per_patch_binary_is_flat_and_sized_by_triangle_count(self):
        _ctx, artifact = self.run_op(preset="per_patch", format="binary", units="mm")
        self.assertEqual(sorted(os.listdir(self.out)),
                         ["cfd_geometry.json", "combined.stl", "inlet.stl", "outlet.stl", "walls.stl"])
        size = os.path.getsize(os.path.join(self.out, "inlet.stl"))
        self.assertEqual(size, 84 + 50 * 2)
        with open(os.path.join(self.out, "combined.stl"), "rb") as handle:
            handle.read(80)
            self.assertEqual(struct.unpack("<I", handle.read(4))[0], 12)
        self.assertEqual(artifact.payload["format"], "binary")

    def test_region_checklist_limits_the_set(self):
        _ctx, artifact = self.run_op(preset="per_patch", regions=["inlet", "walls"])
        self.assertEqual(sorted(artifact.payload["regions"]), ["inlet", "walls"])
        self.assertFalse(os.path.exists(os.path.join(self.out, "outlet.stl")))
        self.assertEqual(artifact.payload["combined"]["triangle_count"], 10)
        self.assertEqual(artifact.payload["excluded_regions"], ["outlet"])

    def test_no_combined_file_when_not_wanted(self):
        _ctx, artifact = self.run_op(preset="per_patch", combined=False)
        self.assertIsNone(artifact.payload["combined"])
        self.assertFalse(os.path.exists(os.path.join(self.out, "combined.stl")))

    def test_unknown_region_is_refused_with_the_available_names(self):
        with self.assertRaisesRegex(PublishError, "nozzle.*available.*inlet"):
            self.run_op(regions=["nozzle"])

    def test_unnamed_face_is_refused_and_located(self):
        self.table.regions.pop(next(
            r.sem_id for r in self.table.regions.values() if r.export_name == "outlet"))
        with self.assertRaisesRegex(PublishError, r"Duct\.Face2"):
            self.run_op()
        self.assertFalse(os.path.exists(self.out) and os.listdir(self.out))

    def test_open_shell_is_refused_and_located(self):
        self.shape.Shells = [_Shell(False)]
        with self.assertRaisesRegex(PublishError, r"Duct.*open"):
            self.run_op()
        self.assertFalse(os.path.exists(self.out) and os.listdir(self.out))

    def test_duplicate_export_names_are_refused(self):
        first = self.table.published_regions(self.rev)[0]
        with mock.patch.object(self.table, "published_regions",
                               return_value=[first, first]):
            with self.assertRaisesRegex(PublishError, "duplicate.*" + first.export_name):
                self.run_op()

    def test_region_named_like_the_combined_file_is_refused(self):
        self.surface("Geometry", faces=("Face6",), object_name="Duct")
        with self.assertRaisesRegex(PublishError, "geometry.stl"):
            self.run_op(preset="openfoam_snappy")

    def test_tessellation_that_misses_the_brep_area_is_refused(self):
        self.shape.Faces[0].Area = 900.0  # the B-Rep says 900, the triangles cover 800
        with self.assertRaisesRegex(PublishError, r"inlet.*area"):
            self.run_op()
        self.assertFalse(os.path.exists(self.out) and os.listdir(self.out))

    def test_curved_face_area_is_bounded_by_deviation_over_radius(self):
        self.shape.Faces[2].Surface = _Surface("Cylinder", radius=10.0)
        self.shape.Faces[2].Area = 2000.0 * (1 + 0.005)  # mesh is 2000 short by 0.5 %
        # deviation 0.1 mm, R 10 mm -> allowed 1 % of the area
        _ctx, artifact = self.run_op(deviation_mm=Quantity(0.1, "mm"))
        walls = artifact.payload["regions"]["walls"]
        self.assertEqual(walls["area_check"], "bounded")
        self.assertGreater(walls["area_bound_mm2"], walls["area_error_mm2"])
        self.shape.Faces[2].Area = 2000.0 * (1 + 0.05)
        with self.assertRaisesRegex(PublishError, "walls"):
            self.run_op(deviation_mm=Quantity(0.1, "mm"))

    def test_unbounded_surface_kinds_are_reported_not_refused(self):
        self.shape.Faces[2].Surface = _Surface("BSplineSurface")
        self.shape.Faces[2].Area = 2100.0
        _ctx, artifact = self.run_op()
        walls = artifact.payload["regions"]["walls"]
        self.assertEqual(walls["area_check"], "measured")
        self.assertIsNone(walls["area_bound_mm2"])

    def test_deviation_must_be_a_length_and_choices_are_checked(self):
        # BUG-2741 (PLAN-024 1-G): deviation_mm names its unit, so a plain number is mm; text is still refused.
        with self.assertRaisesRegex(PublishError, "deviation_mm is a length"):
            self.run_op(deviation_mm="0.5")
        with self.assertRaisesRegex(PublishError, "positive finite"):
            self.run_op(deviation_mm=0.0)
        with self.assertRaisesRegex(PublishError, "preset"):
            self.run_op(preset="fluent")
        with self.assertRaisesRegex(PublishError, "units"):
            self.run_op(units="furlong")
        with self.assertRaisesRegex(PublishError, "format"):
            self.run_op(format="obj")

    def test_missing_output_dir_is_refused(self):
        ctx = self.context("PUB.CFD_GEOMETRY", self.document)
        ctx.command.params.pop("output_dir")
        with self.assertRaisesRegex(PublishError, "output_dir"):
            HANDLERS["PUB.CFD_GEOMETRY"](ctx)


class TestPanelHelpers(unittest.TestCase):
    """The panel's pure helpers (Gui/commands_publish_cfd.py); no Qt."""

    @classmethod
    def setUpClass(cls):
        from Test.test_gui_publish import _STUBS  # noqa: PLC0415

        _STUBS.install()  # BUG-2453: its FoamApp / FoamGui stand-ins, for this class only
        cls.addClassCleanup(_STUBS.remove)
        from Gui import commands_publish_cfd as panel  # noqa: PLC0415

        cls.panel = panel

    values = {"preset": "per_patch", "format": "binary", "units": "mm",
              "deviation_mm": Quantity(0.5, "mm"), "combined": True}

    def test_all_ticked_omits_regions(self):
        params = self.panel.export_params(self.values, "C:/out", ["a", "b"], ["b", "a"])
        self.assertNotIn("regions", params)
        self.assertEqual(params["format"], "binary")
        self.assertEqual(params["deviation_mm"], Quantity(0.5, "mm"))

    def test_subset_is_passed_by_name(self):
        params = self.panel.export_params(self.values, "C:/out", ["a"], ["a", "b"])
        self.assertEqual(params["regions"], ["a"])

    def test_folder_and_ticks_are_required(self):
        with self.assertRaisesRegex(ValueError, "folder"):
            self.panel.export_params(self.values, " ", ["a"], ["a"])
        with self.assertRaisesRegex(ValueError, "tick"):
            self.panel.export_params(self.values, "C:/out", [], ["a"])

    def test_preset_defaults_match_the_kernel_presets(self):
        for name, (fmt, units) in self.panel.PRESET_DEFAULTS.items():
            self.assertEqual((fmt, units), (cfd_geometry.PRESETS[name]["format"],
                                            cfd_geometry.PRESETS[name]["units"]))
        self.assertEqual(self.panel.PRESETS, tuple(cfd_geometry.PRESETS))
        self.assertEqual(self.panel.UNITS, tuple(cfd_geometry.UNITS))
        self.assertEqual(self.panel.FORMATS, cfd_geometry.FORMATS)


class TestAllowance(unittest.TestCase):
    def test_planar_is_exact(self):
        mode, bound = cfd_geometry.area_allowance("Plane", None, 800.0, 0.1)
        self.assertEqual(mode, "exact")
        self.assertLess(bound, 1e-5)

    def test_planar_face_with_curved_edges_is_bounded_by_deviation_times_arc_length(self):
        mode, bound = cfd_geometry.area_allowance("Plane", None, 314.159, 0.05, curved_edge_mm=62.83)
        self.assertEqual(mode, "bounded")
        self.assertAlmostEqual(bound, 0.05 * 62.83, places=6)

    def test_round_surfaces_scale_with_deviation_over_radius(self):
        for kind in ("Cylinder", "Sphere"):
            mode, bound = cfd_geometry.area_allowance(kind, 10.0, 1000.0, 0.1)
            self.assertEqual(mode, "bounded")
            self.assertAlmostEqual(bound, 10.0)

    def test_other_surfaces_have_no_analytic_bound(self):
        self.assertEqual(cfd_geometry.area_allowance("BSplineSurface", None, 5.0, 0.1), ("measured", None))


if __name__ == "__main__":
    unittest.main()
