"""Qualified identical references must rebuild native measurement on rebind."""
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from foamcad.drawing import handlers as H


class CachedDimension(SimpleNamespace):
    """Native onChanged rebuilds cache; recompute alone deliberately does not."""
    def __init__(self, source, status, multi):
        records = [dict(source='Raw', name='Edge10', mapped='', sig='circle', ends='', geom='Circle')]
        super().__init__(Name='D', FcSource='Raw', FcEdge='Edge10', FcStatus=status,
                         FcArbitrary='', FcFormat='%.2f', FcLabel='Diameter', Label='D [dangling]',
                         FormatSpec='DANGLING', Arbitrary=True, FcReason='missing', FcCandidates='[]',
                         FcIdentity='same', FcRefs=json.dumps(records) if multi else '', PropertiesList=[])
        self._refs = [(source, ['Edge10'])]
        self.assignments = []
        self.cache = 0.0 if status != H.M.STATUS_OK else 6.0
        self.recomputes = 0

    def addProperty(self, _kind, name, *_args):
        self.PropertiesList.append(name)
        setattr(self, name, '')

    @property
    def References3D(self):
        return self._refs

    @References3D.setter
    def References3D(self, value):
        self.assignments.append(value)
        self._refs = [(obj, [subs] if isinstance(subs, str) else list(subs)) for obj, subs in value]
        self.cache = 6.0

    def recompute(self):
        self.recomputes += 1

    def getRawValue(self):
        return self.cache


class DrawingRebindCache(unittest.TestCase):
    def exercise(self, multi, status, resolution='ok'):
        source = SimpleNamespace(Name='Raw')
        doc = SimpleNamespace(getObject=lambda name: source if name == 'Raw' else None)
        dim = CachedDimension(source, status, multi)
        info = dict(state=resolution, edge='Edge10', reason='', identity='same', candidates=[], follow=False)
        records = json.loads(dim.FcRefs) if multi else []
        with patch.object(H, 'resolve_identity', return_value=info), patch.object(H, '_records', return_value=records), patch.object(H, '_resolve_record', return_value=info), patch.object(H, '_unpark_flag'), patch.object(H, '_flag', return_value=False):
            row = H._refresh_multi(doc, dim) if multi else H.refresh_dimension(doc, dim)
        return source, dim, row

    def test_single_same_name_dangling_rebind_rebuilds_measurement(self):
        source, dim, row = self.exercise(False, H.M.STATUS_DANGLING)
        self.assertEqual(row['value_mm'], 6.0)
        self.assertEqual(dim.assignments, [[(source, 'Edge10')]])
        self.assertEqual(dim.FcStatus, H.M.STATUS_OK)
        self.assertFalse(dim.Arbitrary)
        self.assertEqual(dim.FormatSpec, '%.2f')

    def test_multi_same_name_dangling_rebind_rebuilds_measurement(self):
        source, dim, row = self.exercise(True, H.M.STATUS_DANGLING)
        self.assertEqual(row['value_mm'], 6.0)
        self.assertEqual(dim.assignments, [[(source, 'Edge10')]])
        self.assertEqual(dim.FcStatus, H.M.STATUS_OK)
        self.assertFalse(dim.Arbitrary)

    def test_single_review_rebind_rebuilds_measurement(self):
        _, dim, row = self.exercise(False, H.M.STATUS_REVIEW)
        self.assertEqual(row['value_mm'], 6.0)
        self.assertEqual(len(dim.assignments), 1)

    def test_multi_review_rebind_rebuilds_measurement(self):
        _, dim, row = self.exercise(True, H.M.STATUS_REVIEW)
        self.assertEqual(row['value_mm'], 6.0)
        self.assertEqual(len(dim.assignments), 1)

    def test_ordinary_ok_refresh_does_not_reassign_single_or_multi(self):
        for multi in (False, True):
            with self.subTest(multi=multi):
                _, dim, row = self.exercise(multi, H.M.STATUS_OK)
                self.assertEqual(row['value_mm'], 6.0)
                self.assertEqual(dim.assignments, [])
                self.assertEqual(dim.recomputes, 0)

    def test_unresolved_reference_is_never_reassigned_single_or_multi(self):
        for multi in (False, True):
            with self.subTest(multi=multi):
                _, dim, row = self.exercise(multi, H.M.STATUS_DANGLING, resolution='dangling')
                self.assertEqual(dim.assignments, [])
                self.assertIsNone(row['value_mm'])

if __name__ == '__main__':
    unittest.main()
