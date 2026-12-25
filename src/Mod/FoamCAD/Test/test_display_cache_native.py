"""Shared display data must retain per-occurrence world placement."""
import sys
import unittest
from pathlib import Path
MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MODULE))
sys.path.insert(0, str(MODULE/'Test'))
from _native import native_foamcad, native_reason
FoamApp = native_foamcad()
sys.path.insert(0, str(MODULE))
if __name__ == '__main__':
    for key in tuple(sys.modules):
        if key == 'foamcad' or key.startswith('foamcad.'):
            del sys.modules[key]
from foamcad.cad.display_cache import DisplayGeometryCache


@unittest.skipIf(FoamApp is None, native_reason())
class DisplayCacheTests(unittest.TestCase):
    def test_equal_instances_share_serialization_but_different_shape_does_not(self):
        import Part
        cache = DisplayGeometryCache()
        # Preview normalizes independent copies, so compare the same native
        # representation (raw freshly constructed shapes can carry different
        # OCCT bookkeeping flags even when their geometry is equivalent).
        source = Part.makeBox(10, 20, 30)
        first = source.copy()
        moved = source.copy()
        first.Placement = FoamApp.Placement()
        key, text = cache.encode(first)
        moved.Placement = FoamApp.Placement()  # Local display geometry only.
        other_key, other_text = cache.encode(moved)
        self.assertEqual(key, other_key)
        self.assertEqual(text, other_text)
        distinct_key, _ = cache.encode(Part.makeBox(20, 10, 30))
        self.assertNotEqual(key, distinct_key)
        self.assertEqual(cache.hits, 1)

    def test_preview_carries_distinct_world_transforms_and_valid_volume(self):
        from foamcad.facade import Facade, Command, Actor, Quantity, Source
        from foamcad.capability import CapabilityRegistry
        from foamcad.revision import RevisionGraph
        from foamcad.semantic import RegionTable
        from foamcad.cad import register_all
        from foamcad.facade.preview import geometry_preview
        doc = FoamApp.newDocument('InstancePreview')
        try:
            box = doc.addObject('Part::Box', 'Box')
            for index in range(3):
                link = doc.addObject('App::Link', 'Occurrence')
                link.LinkedObject = box
                link.Placement.Base = FoamApp.Vector(30*(index+1), 0, 0)
            doc.recompute()
            model = Facade(document=doc, graph=RevisionGraph(), regions=RegionTable(),
                           capabilities=CapabilityRegistry.from_csv())
            register_all(model)
            result = geometry_preview(model, Command('CAD.FEATURE.SET', Actor.USER,
                Source.GUI, model.head, 'test', {'object': 'Box', 'property': 'Length', 'value': Quantity(20.0, 'mm')}))
            instances = [a.payload for a in result.artifacts if a.payload['object'].startswith('Occurrence')]
            self.assertEqual(len(instances), 3)
            self.assertEqual({p['placement']['position'][0] for p in instances}, {30, 60, 90})
            self.assertEqual(len({p['geometry_key'] for p in instances}), 1)
            self.assertTrue(all(abs(p['volume']-2000)<1e-8 for p in instances))
            self.assertGreaterEqual(result.artifacts[0].payload['performance']['shared_instance_hits'], 2)
        finally:
            FoamApp.closeDocument(doc.Name)


if __name__ == '__main__':
    unittest.main()
