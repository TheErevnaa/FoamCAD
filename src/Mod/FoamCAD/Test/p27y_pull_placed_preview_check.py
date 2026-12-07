"""BUG-4075: the exact Pull preview of a body off the identity draws the added slab on the body.

K02_cyl (bodies fixture) is a Part::Cylinder at x = 100. Pull planar is computed in the body's own frame
(BUG-2497) and the result placed afterwards; the slab record stayed in the body's frame, so the preview drew the
added slab at the origin, far from the cylinder. Headless: FoamCADCmd, a new document, no fixture file.

BUG-3546 (replay R742): the same on a chain. Battery (Part::Box at (-108, -42, 82)) pulled +10 and +40 on its top
face (one merged Pull node), then the Pull node's top face pulled -39 / -10 / +10 (Modify): the preview's removed
or added slab must sit on the Pull node's top face, not displaced by the Battery placement.
"""
import sys
from pathlib import Path

MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MODULE))
for name in tuple(sys.modules):
    if name == 'foamcad' or name.startswith('foamcad.'):
        del sys.modules[name]

import FoamApp
from foamcad.facade import Actor, Command, Facade, LifecycleState, Quantity, Source
from foamcad.facade import preview as P
from foamcad.cad import register_all as register_cad
from foamcad.direct.handlers import register_all as register_direct
from foamcad.capability import CapabilityRegistry
from foamcad.revision import RevisionGraph
from foamcad.semantic import RegionTable


def main():
    doc = FoamApp.newDocument('PullPlacedPreview')
    try:
        model = Facade(document=doc, graph=RevisionGraph(), regions=RegionTable(),
                       capabilities=CapabilityRegistry.from_csv())
        register_cad(model)
        register_direct(model)
        cyl = doc.addObject('Part::Cylinder', 'K02_cyl')
        cyl.Radius, cyl.Height = 15, 40
        cyl.Placement = FoamApp.Placement(FoamApp.Vector(100, 0, 0), FoamApp.Rotation(FoamApp.Vector(0, 0, 1), 30))
        doc.recompute()
        top = next(i + 1 for i, f in enumerate(cyl.Shape.Faces) if abs(f.CenterOfMass.z - 40) < 1e-6)
        shapes = []
        original = P._geometry_artifact

        def spy(name, shape, cache, **kw):
            shapes.append((kw.get('role'), shape.BoundBox))
            return original(name, shape, cache, **kw)

        P._geometry_artifact = spy
        try:
            command = Command('DIRECT.PULL.PLANAR', Actor.USER, Source.GUI, model.head, 'p27y-4075',
                              dict(base=cyl.Name, faces=[top], distance=Quantity(7, 'mm'), result_policy='modify'))
            result = P.geometry_preview(model, command)
        finally:
            P._geometry_artifact = original
        assert result.status is LifecycleState.PLANNED, result.message
        added = [box for role, box in shapes if role == 'added']
        assert len(added) == 1, shapes
        box = added[0]
        ok = (84.9 < box.XMin and box.XMax < 115.1 and -15.1 < box.YMin and box.YMax < 15.1
              and abs(box.ZMin - 40) < 1e-6 and abs(box.ZMax - 47) < 1e-6)
        print('[%s] BUG-4075 added slab of a placed cylinder sits on it: %s' % ('PASS' if ok else 'FAIL', box))
        assert ok, box

        battery = doc.addObject('Part::Box', 'Battery')
        battery.Length, battery.Width, battery.Height = 30, 20, 12
        battery.Placement = FoamApp.Placement(FoamApp.Vector(-108, -42, 82), FoamApp.Rotation())
        doc.recompute()

        def top_face(obj):
            return next(i + 1 for i, f in enumerate(obj.Shape.Faces)
                        if abs(f.CenterOfMass.z - obj.Shape.BoundBox.ZMax) < 1e-6
                        and abs(f.normalAt(0, 0).z - 1) < 1e-6)

        def pull(base, distance, tag, execute):
            params = dict(base=base.Name, faces=[top_face(base)], distance=Quantity(distance, 'mm'),
                          result_policy='modify')
            command = Command('DIRECT.PULL.PLANAR', Actor.USER, Source.GUI, model.head, tag, params)
            return model.execute(command) if execute else P.geometry_preview(model, command)

        for step, distance in (('a', 10), ('b', 40)):
            base = battery if step == 'a' else node
            done = pull(base, distance, 'p27y-3546-' + step, True)
            assert done.succeeded, done.message
            node = doc.getObject(done.created[-1].identifier) if done.created else node
        doc.recompute()
        top_z = node.Shape.BoundBox.ZMax
        for distance in (-39, -10, 10):
            shapes[:] = []
            P._geometry_artifact = spy
            try:
                result = pull(node, distance, 'p27y-3546-preview%d' % distance, False)
            finally:
                P._geometry_artifact = original
            assert result.status is LifecycleState.PLANNED, result.message
            role = 'added' if distance > 0 else 'removed'
            boxes = [box for r, box in shapes if r == role]
            low, high = sorted((top_z, top_z + distance))
            ok = (len(boxes) == 1 and abs(boxes[0].XMin + 108) < 1e-6 and abs(boxes[0].XMax + 78) < 1e-6
                  and abs(boxes[0].YMin + 42) < 1e-6 and abs(boxes[0].YMax + 22) < 1e-6
                  and abs(boxes[0].ZMin - low) < 1e-6 and abs(boxes[0].ZMax - high) < 1e-6)
            print('[%s] BUG-3546 chained Pull %+d on %s (top z %.1f): %s slab %s' % (
                'PASS' if ok else 'FAIL', distance, node.Name, top_z, role, boxes if ok else (shapes, result.message, [(a.payload.get('object'), a.payload.get('role')) for a in result.artifacts if not a.payload.get('unchanged')])))
            assert ok, (shapes, node.Shape.BoundBox)
    finally:
        FoamApp.closeDocument(doc.Name)


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    main()
