"""TD-L1-001: preview tessellation is bounded at any model scale, and a slow
GUI-thread preview sends that document's later previews to the background."""
try:  # BUG-2590: patch.dict(sys.modules) would drop compiled modules imported meanwhile
    from _module_stubs import patch_modules
except ImportError:  # imported as Test.<module>
    from Test._module_stubs import patch_modules
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MODULE))
sys.path.insert(0, str(MODULE/'Test'))
from _native import native_foamcad, native_reason
from foamcad.cad.display_cache import (DEFAULT_DEVIATION, MIN_DEVIATION,
                                       DisplayGeometryCache, display_deviation)


class DeviationTests(unittest.TestCase):
    def test_deviation_scales_with_the_box(self):
        self.assertAlmostEqual(display_deviation(2.29e6), 2290.0)  # F33b, km
        self.assertAlmostEqual(display_deviation(17.3), 0.0173)    # a 10 mm box
        self.assertAlmostEqual(display_deviation(0.0616), 6.16e-5)  # F33a, um

    def test_deviation_is_clamped(self):
        self.assertEqual(display_deviation(1e-9), MIN_DEVIATION)
        for unusable in (0.0, -1.0, float('inf'), float('nan'), None):
            self.assertEqual(display_deviation(unusable), DEFAULT_DEVIATION)


class _Prefs:
    def GetBool(self, _name, default):
        return default

    def GetInt(self, _name, default):
        return default


class _Doc:
    def __init__(self, name, faces):
        shape = types.SimpleNamespace(Faces=[None]*faces)
        self.Name = name
        self.Objects = [types.SimpleNamespace(Shape=shape)]


class SlowSynchronousPreviewTests(unittest.TestCase):
    def test_slow_sync_preview_moves_small_document_to_background(self):
        from Gui import preview_jobs
        stub = types.SimpleNamespace(ParamGet=lambda _path: _Prefs())
        with patch_modules({'FoamApp': stub}), patch.object(preview_jobs, '_SLOW', set()):
            small, other = _Doc('Km', 6), _Doc('Other', 6)
            self.assertFalse(preview_jobs._background(small))
            preview_jobs.note_synchronous(small, 0.05)  # a normal preview
            self.assertFalse(preview_jobs._background(small))
            preview_jobs.note_synchronous(small, 46.6)  # the TD-L1-001 freeze
            self.assertTrue(preview_jobs._background(small))
            self.assertFalse(preview_jobs._background(other))
            self.assertTrue(preview_jobs._background(_Doc('Big', 500)))


def _spline_doc(name, poles):
    """A 6-face body whose top is a ``poles`` x ``poles`` B-spline (fix2 S calibration)."""
    doc = _Doc(name, 0)
    top = types.SimpleNamespace(Surface=types.SimpleNamespace(NbUPoles=poles, NbVPoles=poles))
    doc.Objects[0].Shape.Faces = [top] + [types.SimpleNamespace(Surface=object())]*5
    return doc


class PredictedCostTests(unittest.TestCase):
    """ISSUE-26: a document likely to be slow previews in the background from the first call."""
    def _background(self, doc):
        from Gui import preview_jobs
        stub = types.SimpleNamespace(ParamGet=lambda _path: _Prefs())
        with patch_modules({'FoamApp': stub}), patch.object(preview_jobs, '_SLOW', set()):
            return preview_jobs._background(doc)

    def test_dense_spline_body_is_background_before_any_preview(self):
        # Measured synchronously: 160x160 poles 5.9 s, 80x80 0.66 s, 40x40 0.21 s.
        self.assertTrue(self._background(_spline_doc('Dense', 160)))
        self.assertTrue(self._background(_spline_doc('Wavy80', 80)))

    def test_small_models_stay_synchronous(self):
        self.assertFalse(self._background(_spline_doc('Light', 40)))
        self.assertFalse(self._background(_Doc('Box', 6)))

    def test_a_big_mesh_is_background_before_any_preview(self):
        # fix3 Y, synchronous Pull beside a mesh: 80k facets 0.19 s, 320k 0.65 s, 2M 3.4 s.
        def with_mesh(facets):
            doc = _Doc('Scan', 6)
            doc.Objects.append(types.SimpleNamespace(Mesh=types.SimpleNamespace(CountFacets=facets)))
            return doc
        self.assertFalse(self._background(with_mesh(80_000)))
        self.assertTrue(self._background(with_mesh(320_000)))

    def test_swept_surface_costs_its_profile(self):
        from Gui import preview_jobs
        swept = types.SimpleNamespace(Surface=types.SimpleNamespace(
            BasisCurve=types.SimpleNamespace(NbPoles=500)))
        self.assertEqual(preview_jobs._face_cost(swept), 11)

    def test_a_dense_swept_profile_costs_more_than_linearly(self):
        # fix4: an extruded 1000-pole spline 0.42 s, 2000 poles 4.0 s, 8000 183 s.
        def swept(poles):
            face = types.SimpleNamespace(Surface=types.SimpleNamespace(
                BasisCurve=types.SimpleNamespace(NbPoles=poles)))
            doc = _Doc('Swept', 2)
            doc.Objects[0].Shape.Faces.append(face)
            return doc
        self.assertFalse(self._background(swept(1000)))
        self.assertTrue(self._background(swept(2000)))

    def test_loose_edges_and_point_clouds_count(self):
        # fix4: 20000 loose edges 3.2 s; 1M cloud points 0.48 s.
        def with_object(obj):
            doc = _Doc('Mixed', 6)
            doc.Objects.append(obj)
            return doc
        wires = lambda n: types.SimpleNamespace(Shape=types.SimpleNamespace(Faces=[], Edges=[None] * n))
        cloud = lambda n: types.SimpleNamespace(Points=types.SimpleNamespace(CountPoints=n))
        self.assertFalse(self._background(with_object(wires(1000))))
        self.assertTrue(self._background(with_object(wires(20000))))
        self.assertFalse(self._background(with_object(cloud(100_000))))
        self.assertTrue(self._background(with_object(cloud(2_000_000))))

    def test_an_unwrappable_surface_costs_one_face(self):
        from Gui import preview_jobs

        class Face:
            @property
            def Surface(self):
                raise TypeError('undefined surface type')
        self.assertEqual(preview_jobs._face_cost(Face()), 1)


FoamApp = native_foamcad()


@unittest.skipIf(FoamApp is None, native_reason())
class NativeScaleTests(unittest.TestCase):
    def test_inventor_size_does_not_depend_on_scale(self):
        import Part
        sizes = {}
        for scale in (1e-3, 1.0, 1e5):
            # A drafted (conical) side like the one a Pull taper makes.
            shape = Part.makeCone(10*scale, 4*scale, 20*scale)
            _, text = DisplayGeometryCache().encode(shape)
            sizes[scale] = len(text)
        self.assertLess(max(sizes.values()), 256*1024, sizes)
        self.assertLess(max(sizes.values()), 3*min(sizes.values()), sizes)


if __name__ == '__main__':
    unittest.main()
