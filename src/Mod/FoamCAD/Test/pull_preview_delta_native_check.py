"""Exact planar Pull preview partitions without altering the live document."""
import sys
from pathlib import Path

MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MODULE))
for name in tuple(sys.modules):
    if name == 'foamcad' or name.startswith('foamcad.'):
        del sys.modules[name]

import FoamApp
from foamcad.facade import Actor, Command, Facade, LifecycleState, Quantity, Source
from foamcad.facade.preview import geometry_preview
from foamcad.cad import register_all as register_cad
from foamcad.direct.handlers import register_all as register_direct
from foamcad.capability import CapabilityRegistry
from foamcad.revision import RevisionGraph
from foamcad.semantic import RegionTable


def main():
    doc = FoamApp.newDocument('PullPreviewDelta')
    try:
        model = Facade(document=doc, graph=RevisionGraph(), regions=RegionTable(),
                       capabilities=CapabilityRegistry.from_csv())
        register_cad(model)
        register_direct(model)
        box = doc.addObject('Part::Box', 'Box')
        box.Length = box.Width = box.Height = 10
        component = doc.addObject('App::Part', 'Component')
        component.addObject(box)
        component.Placement = FoamApp.Placement(
            FoamApp.Vector(30, 5, 7), FoamApp.Rotation(FoamApp.Vector(0, 1, 0), 34))
        doc.recompute()
        top = next(index + 1 for index, face in enumerate(box.Shape.Faces)
                   if face.CenterOfMass.z > 9.9)
        before = (len(doc.Objects), doc.UndoCount, box.Shape.Volume,
                  box.getGlobalPlacement().Base)

        def preview(distance, policy='modify', **extra):
            command = Command('DIRECT.PULL.PLANAR', Actor.USER, Source.GUI,
                              model.head, 'pull-preview-' + str(distance) + policy,
                              dict(base='Box', faces=[top],
                                   distance=Quantity(distance, 'mm'),
                                   result_policy=policy, **extra))
            result = geometry_preview(model, command)
            assert result.status is LifecycleState.PLANNED, result.message
            # BUG-3756 (PLAN-027 D2): a body the Pull did not touch is an `unchanged` artifact
            # (role 'original', volume None) whose own view stays on screen; it is not part of the
            # Pull's partition, so it is checked for shape here and left out of the role sums.
            for a in result.artifacts:
                if a.payload.get('unchanged') and a.payload.get('object') != 'Box':
                    assert a.payload.get('role') == 'original' and a.payload['volume'] is None, a.payload
                    assert a.payload.get('geometry_key') is None and not a.payload.get('inventor'), a.payload
            roles = {role: sum(abs(a.payload['volume']) for a in result.artifacts
                               if a.payload.get('role') == role
                               and not (a.payload.get('unchanged') and a.payload['volume'] is None))
                     for role in ('original', 'added', 'removed')}
            assert (len(doc.Objects), doc.UndoCount, box.Shape.Volume,
                    box.getGlobalPlacement().Base) == before
            return roles, result

        roles, result = preview(2)
        assert abs(roles['original'] - 1000) < 1e-7 and abs(roles['added'] - 200) < 1e-7
        assert roles['removed'] == 0
        assert all(a.payload.get('role') for a in result.artifacts)
        print('[PASS] rotated component positive Pull shows original and added exact solids')

        roles, _ = preview(-2)
        assert abs(roles['original'] - 800) < 1e-7 and abs(roles['removed'] - 200) < 1e-7
        assert roles['added'] == 0
        print('[PASS] negative Pull shows retained and removed exact solids')

        roles, _ = preview(2, 'new_body')
        assert abs(roles['original'] - 1000) < 1e-7 and abs(roles['added'] - 200) < 1e-7
        print('[PASS] separate-body Pull leaves neutral source and marks new body added')

        roles, response = preview(2, 'new_component')
        assert abs(roles['original'] - 1000) < 1e-7 and abs(roles['added'] - 200) < 1e-7
        assert len(response.artifacts) == 2, [a.payload['object'] for a in response.artifacts]
        print('[PASS] new-component Pull has no duplicate assembly geometry')

        other = doc.addObject('Part::Box', 'OldJoinTarget')
        other.Placement.Base = FoamApp.Vector(100, 0, 0)
        doc.recompute()
        before = (len(doc.Objects), doc.UndoCount, box.Shape.Volume,
                  box.getGlobalPlacement().Base)
        for policy in ('modify', 'new_body', 'new_component'):
            roles, response = preview(2, policy, target_body=other.Name)
            assert abs(roles['original'] - 1000) < 1e-7
            assert abs(roles['added'] - 200) < 1e-7
            # The stale target is shown neutral: uncoloured, or (BUG-3756) unchanged in its own view.
            assert any(a.payload.get('object') == other.Name
                       and (not a.payload.get('role') or a.payload.get('unchanged'))
                       for a in response.artifacts), policy
            assert not any(a.payload.get('object') == other.Name
                           and a.payload.get('role') in ('added', 'removed')
                           for a in response.artifacts), policy
        print('[PASS] stale Join target ignored for Modify/New body/New component')

        sibling = doc.addObject('Part::Box', 'Sibling')
        sibling.Placement.Base = FoamApp.Vector(40, 0, 0)
        component.addObject(sibling)
        doc.recompute()
        before = (len(doc.Objects), doc.UndoCount, box.Shape.Volume,
                  box.getGlobalPlacement().Base)
        roles, response = preview(2, 'new_component')
        names = [a.payload['object'] for a in response.artifacts]
        assert sibling.Name in names and component.Name not in names, names
        assert abs(roles['original'] - 1000) < 1e-7
        print('[PASS] assembly container is not duplicated; unrelated sibling stays visible')
    finally:
        FoamApp.closeDocument(doc.Name)


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    main()
