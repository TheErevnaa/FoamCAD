"""Coordinate entry must honor units and compose local reference placement."""
import math
import sys
import unittest
from pathlib import Path
from uuid import uuid4
from pathlib import Path as _P
import sys as _sys
_sys.path.insert(0, str(_P(__file__).resolve().parent))
# Not a bare `import FoamApp`: a stub left in sys.modules by another test
# module satisfies that and defeats the skip below. See _native.py.
from _native import native_foamcad, native_reason
FoamApp = native_foamcad()
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
if __name__ == '__main__':
    for name in tuple(sys.modules):
        if name == 'foamcad' or name.startswith('foamcad.'):
            del sys.modules[name]
from foamcad.facade import Facade, Command, Actor, Source, Quantity
from foamcad.capability import CapabilityRegistry
from foamcad.revision import RevisionGraph
from foamcad.semantic import RegionTable
from foamcad.cad.handlers import register_all
from foamcad.facade.preview import geometry_preview


@unittest.skipIf(FoamApp is None, native_reason())
class NativePrimitivePlacementTests(unittest.TestCase):
    def setUp(self):
        self.doc = FoamApp.newDocument('PlacementTest')
        self.doc_name = self.doc.Name
        self.doc.UndoMode = 1
        self.facade = Facade(document=self.doc, graph=RevisionGraph(), regions=RegionTable(),
                             capabilities=CapabilityRegistry.from_csv())
        register_all(self.facade)

    def tearDown(self):
        try:
            if FoamApp.getDocument(self.doc_name) is not None:
                FoamApp.closeDocument(self.doc_name)
        except (NameError, ReferenceError):
            pass

    def command(self, **params):
        return Command('CAD.PRIMITIVE.CREATE', Actor.USER, Source.GUI, self.facade.head,
                       uuid4().hex, params)

    def create(self, **params):
        result = self.facade.execute(self.command(**params))
        self.assertTrue(result.succeeded, result.message)
        return self.doc.getObject(result.created[0].identifier)

    def vector_close(self, vector, expected):
        for actual, value in zip((vector.x, vector.y, vector.z), expected):
            self.assertAlmostEqual(actual, value)

    def test_world_position_and_radian_rotation(self):
        box = self.create(kind='box', position=[Quantity(1, 'in'), Quantity(2, 'cm'), Quantity(3, 'mm')],
                          rotation=Quantity(math.pi / 2, 'rad'), axis='Z')
        self.vector_close(box.Placement.Base, (25.4, 20, 3))
        self.vector_close(box.Placement.Rotation.multVec(FoamApp.Vector(1, 0, 0)), (0, 1, 0))

    def test_datum_orientation_and_normal_offset(self):
        for plane, expected in (("XY", (0, 0, 20)), ("XZ", (0, -20, 0)),
                                ("YZ", (20, 0, 0))):
            result = self.facade.execute(Command('CAD.DATUM.CREATE', Actor.USER, Source.GUI,
                self.facade.head, uuid4().hex,
                {'plane': plane, 'offset': Quantity(2, 'cm')}))
            self.assertTrue(result.succeeded, result.message)
            obj = self.doc.getObject(result.created[0].identifier)
            self.vector_close(obj.Placement.Base, expected)
            self.vector_close(obj.Shape.Faces[0].normalAt(0, 0), tuple(v / 20 for v in expected))

    def test_datum_position_places_the_plane(self):
        """position= was accepted and silently ignored: the plane stayed at the origin."""
        mm = lambda *v: [Quantity(x, 'mm') for x in v]
        for plane, position in (("XY", (-30, -30, 450)), ("XZ", (5, 7, 9))):
            result = self.facade.execute(Command('CAD.DATUM.CREATE', Actor.USER, Source.GUI,
                self.facade.head, uuid4().hex, {'plane': plane, 'position': mm(*position)}))
            self.assertTrue(result.succeeded, result.message)
            obj = self.doc.getObject(result.created[0].identifier)
            self.vector_close(obj.Placement.Base, position)
        # BUG-3440: position with offset is a World plane shifted along its normal (the Datum panel's Offset)
        result = self.facade.execute(Command('CAD.DATUM.CREATE', Actor.USER, Source.GUI, self.facade.head,
            uuid4().hex, {'plane': 'XY', 'position': mm(1, 2, 3), 'offset': Quantity(1, 'mm')}))
        self.assertTrue(result.succeeded, result.message)
        self.vector_close(self.doc.getObject(result.created[0].identifier).Placement.Base, (1, 2, 4))
        for params in ({'position': mm(1, 2, 3), 'support': 'Plane', 'support_face': 1},):
            result = self.facade.execute(Command('CAD.DATUM.CREATE', Actor.USER, Source.GUI,
                self.facade.head, uuid4().hex, params))
            self.assertFalse(result.succeeded, params)

    def test_datum_face_attachment_follows_support_and_survives_reopen(self):
        import tempfile
        box = self.create(kind='box', name='Support')
        params = dict(support=box.Name, support_face=6, offset=Quantity(2, 'mm'),
                      rotation=Quantity(30, 'deg'), axis='X')
        result = self.facade.execute(Command('CAD.DATUM.CREATE', Actor.USER, Source.GUI,
            self.facade.head, uuid4().hex, params))
        self.assertTrue(result.succeeded, result.message)
        datum = self.doc.getObject(result.created[0].identifier)
        self.assertEqual(datum.MapMode, 'FlatFace')
        before = FoamApp.Vector(datum.Placement.Base)
        box.Placement.Base += FoamApp.Vector(10, 0, 0)
        self.doc.recompute()
        self.vector_close(datum.Placement.Base - before, (10, 0, 0))
        with tempfile.TemporaryDirectory() as directory:
            path = str(Path(directory) / 'datum.FCStd')
            self.doc.saveAs(path)
            reopened = FoamApp.openDocument(path)
            try:
                restored = reopened.getObject(datum.Name)
                self.assertEqual(restored.MapMode, 'FlatFace')
                self.assertAlmostEqual(restored.AttachmentOffset.Rotation.Angle, math.pi / 6)
                self.assertEqual(restored.AttachmentSupport[0][0].Name, box.Name)
            finally:
                FoamApp.closeDocument(reopened.Name)

    def test_datum_invalid_input_creates_nothing(self):
        for params in ({'size': Quantity(0, 'mm')}, {'axis': 'bad'},
                       {'support': 'Missing', 'support_face': 1}):
            result = self.facade.execute(Command('CAD.DATUM.CREATE', Actor.USER, Source.GUI,
                self.facade.head, uuid4().hex, params))
            self.assertFalse(result.succeeded)
            self.assertFalse(self.doc.Objects)

    def test_reference_frame_composes_translation_and_rotation(self):
        frame = self.create(kind='box', name='Reference',
                            position=[Quantity(100, 'mm'), Quantity(20, 'mm'), Quantity(5, 'mm')],
                            rotation=Quantity(90, 'deg'), axis='Z')
        cylinder = self.create(kind='cylinder', reference=frame.Name,
            position=[Quantity(2, 'cm'), Quantity(3, 'cm'), Quantity(4, 'cm')],
            rotation=Quantity(90, 'deg'), axis='X')
        self.vector_close(cylinder.Placement.Base, (70, 40, 45))
        self.vector_close(cylinder.Placement.Rotation.multVec(FoamApp.Vector(0, 0, 1)), (1, 0, 0))

    def test_invalid_axis_reference_or_bare_units_rollback(self):
        for params in ({'axis': 'bad', 'rotation': Quantity(90, 'deg')},
                       {'reference': 'Missing'}, {'position': [1, 2, 3]}):
            with self.subTest(params=params):
                head = self.facade.head
                result = self.facade.execute(self.command(kind='box', **params))
                self.assertFalse(result.succeeded)
                self.assertEqual(self.facade.head, head)
                self.assertFalse(self.doc.Objects)

    def test_preview_preserves_source_and_matches_rotated_commit(self):
        params = dict(kind='box', length=Quantity(20, 'mm'), width=Quantity(10, 'mm'),
                      height=Quantity(5, 'mm'), rotation=Quantity(90, 'deg'), axis='Y',
                      position=[Quantity(1, 'cm'), Quantity(2, 'cm'), Quantity(3, 'cm')])
        preview = geometry_preview(self.facade, self.command(**params))
        self.assertTrue(preview.artifacts, preview.message)
        self.assertFalse(self.doc.Objects)
        obj = self.create(**params)
        self.assertAlmostEqual(obj.Shape.Volume, preview.artifacts[0].payload['volume'])
        self.assertAlmostEqual(obj.Shape.BoundBox.XLength, 5)
        self.assertAlmostEqual(obj.Shape.BoundBox.YLength, 10)
        self.assertAlmostEqual(obj.Shape.BoundBox.ZLength, 20)


if __name__ == '__main__':
    unittest.main()
