"""Does a saved Fillet reopen executed, inside a real GUI session? (LIVE-009)

The narrow FoamCADCmd repro came back clean twice, which ruled out "Part::Fillet
does not persist its executed state" but left the live session untested. A GUI
document is the thing FoamCADCmd cannot supply: view providers attach on load,
`Gui.ActiveDocument` runs its own restore pass, and a touch raised there is
exactly what the status bar reports. So drive the same round trip here, and
report the App-side state rather than a screenshot of it.

Run under Distribution/gui_evidence.py.
"""
import os
import sys
import tempfile
import traceback

PASS = 0
FAIL = 0

OUT = (os.environ.get('FOAMCAD_LIVE009_OUT')
       or tempfile.mkdtemp(prefix='foamcad-live009-'))


def check(condition, label, detail=""):
    global PASS, FAIL
    if condition:
        PASS += 1
        print("[PASS] %s %s" % (label, detail))
    else:
        FAIL += 1
        print("[FAIL] %s %s" % (label, detail))
    sys.stdout.flush()


def states(document):
    """Every feature's State, as the status bar would report it."""
    return dict((obj.Name, list(obj.State)) for obj in document.Objects)


def main():
    import FoamApp
    import FoamGui

    path = os.path.join(OUT, 'live009.FCStd')
    document = FoamApp.newDocument('Live009')

    box = document.addObject('Part::Box', 'Box')
    box.Length = 20
    box.Width = 10
    box.Height = 10
    document.recompute()

    fillet = document.addObject('Part::Fillet', 'Fillet')
    fillet.Base = box
    edges = []
    for index in range(1, len(box.Shape.Edges) + 1):
        edges.append((index, 1.0, 1.0))
    fillet.Edges = edges
    # Hide the base the way the GUI does, so the view providers differ from the
    # headless run in the same way a real user's document would.
    FoamGui.ActiveDocument.getObject(box.Name).Visibility = False
    document.recompute()
    FoamGui.updateGui()

    before = states(document)
    print("before save: %s" % before)
    check(before.get('Fillet') == [] or 'Touched' not in before.get('Fillet', []),
          "fillet is executed before the save", "%s" % before.get('Fillet'))
    volume_before = fillet.Shape.Volume

    document.saveAs(path)
    FoamGui.updateGui()
    FoamApp.closeDocument(document.Name)
    FoamGui.updateGui()

    reopened = FoamApp.openDocument(path)
    FoamGui.updateGui()
    after = states(reopened)
    print("after reopen: %s" % after)

    fillet_state = after.get('Fillet', ['<missing>'])
    check('Touched' not in fillet_state,
          "reopened fillet is not Touched (LIVE-009)", "%s" % fillet_state)
    touched = [name for name, state in after.items() if 'Touched' in state]
    check(not touched,
          "no feature reopens Touched", "touched=%s" % touched)
    check(not reopened.mustExecute(),
          "document does not ask to be recomputed on load (Recompute disabled)")
    check(abs(reopened.getObject('Fillet').Shape.Volume - volume_before) < 1e-6,
          "geometry round-trips exactly",
          "%.6f" % reopened.getObject('Fillet').Shape.Volume)

    FoamApp.closeDocument(reopened.Name)


def up_to():
    """The path that actually produced the LIVE-009 signature.

    The sweep traced it to an `addProperty` landing after the recompute, and
    `DIRECT.PULL.UP_TO` is the one handler in the product that does that. The
    assertion belongs here rather than only in `test_gp7.py`, because the unit
    lane runs under an interpreter with no FoamCAD and skips every kernel test
    in that module - so a regression there would be silent in the campaign.
    """
    import FoamApp
    import FoamGui
    import Part
    from foamcad.direct import register_all as register_direct
    from foamcad.direct.stack import outward_normal
    from foamcad.facade import Actor, Command, Facade, LifecycleState, Source
    from foamcad.capability import CapabilityRegistry
    from foamcad.revision import OperationJournal, RevisionGraph
    from foamcad.semantic import RegionTable

    document = FoamApp.newDocument('Live009UpTo')
    graph = RevisionGraph(root_actor='user')
    facade = Facade(
        document=document,
        graph=graph,
        regions=RegionTable(),
        capabilities=CapabilityRegistry.from_csv(),
        journal=OperationJournal(),
    )
    register_direct(facade)

    def feature(name, shape):
        obj = document.addObject('Part::Feature', name)
        obj.Shape = shape
        document.recompute()
        return obj

    base = feature('PullBase', Part.makeBox(10, 10, 10))
    index = next(i for i, face in enumerate(base.Shape.Faces, 1)
                 if type(face.Surface).__name__ == 'Plane'
                 and abs(face.CenterOfMass.z - 10.0) < 1e-7
                 and abs(outward_normal(face).z - 1.0) < 1e-7)
    target = feature('PullLimit', Part.makePlane(
        10, 10, FoamApp.Vector(0, 0, 15), FoamApp.Vector(0, 0, 1)))

    result = facade.execute(Command(
        command_id='DIRECT.PULL.UP_TO', actor=Actor.USER, source=Source.GUI,
        expected_revision=graph.head, idempotency_key='live009-up-to',
        params={'base': base.Name, 'faces': [index],
                'target': target.Name, 'target_face': 1},
    ))
    check(result.status is LifecycleState.COMMITTED,
          "DIRECT.PULL.UP_TO commits", "%s" % result.message)
    if result.status is not LifecycleState.COMMITTED:
        FoamApp.closeDocument(document.Name)
        return

    pulled = document.getObject(result.created[0].identifier)
    FoamGui.updateGui()
    check('Touched' not in pulled.State,
          "a committed PULL.UP_TO is not left Touched (LIVE-009)",
          "%s" % list(pulled.State))
    check(not document.mustExecute(),
          "a committed PULL.UP_TO does not leave the document dirty (LIVE-009)")
    check(abs(pulled.Shape.Volume - 1500.0) < 1e-6,
          "and the geometry is the one the operation promised",
          "%.6f" % pulled.Shape.Volume)
    FoamApp.closeDocument(document.Name)


try:
    main()
    up_to()
except Exception:
    FAIL += 1
    print("[FAIL] check raised")
    traceback.print_exc()

print("gui_fillet_roundtrip_check.py: %d pass / %d fail" % (PASS, FAIL))
sys.stdout.flush()

if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    sys.exit(1 if FAIL else 0)
