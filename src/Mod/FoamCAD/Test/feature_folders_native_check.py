"""BUG-1074 native check: CAD.BODY.FEATURE_FOLDER on the features of a real PartDesign Body.

Run: FoamCADCmd Test/feature_folders_native_check.py   (after locked_build.py FoamCAD). Prints [PASS]/[FAIL] lines.
Builds a Body with a pad and a pocket, files them into nested folders, checks the Body's Group (the Tip chain) and its
shape are unchanged, that the feature tree read model reports the folders, and that undo restores them.
"""

from __future__ import annotations

import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parents[1]
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

import FoamApp  # noqa: E402

from foamcad.cad import register_all  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

FAILS = []


def check(label, condition, detail=""):
    print(("[PASS] " if condition else "[FAIL] ") + label + (f"  ({detail})" if detail and not condition else ""))
    if not condition:
        FAILS.append(label)


def main():
    doc = FoamApp.newDocument("FeatureFolders")
    graph = RevisionGraph(root_actor="user")
    facade = Facade(graph=graph, regions=RegionTable(),
                    capabilities=CapabilityRegistry.from_csv(_HERE / "Resources" / "capability-assurance-matrix.csv"),
                    journal=OperationJournal(), document=doc)
    register_all(facade)
    serial = [0]

    def run(op, ok=True, **params):
        serial[0] += 1
        result = facade.execute(Command(command_id=op, actor=Actor.USER, source=Source.API,
                                        expected_revision=graph.head, idempotency_key=f"ff-{serial[0]}",
                                        params=params))
        check(f"{op} {'succeeds' if ok else 'is refused'}", result.succeeded == ok,
              f"{result.status.value}: {result.message}")
        return result

    try:
        body = doc.addObject("PartDesign::Body", "Body")
        sketch = body.newObject("Sketcher::SketchObject", "Sketch")
        if doc.getObject("XY_Plane"):
            sketch.AttachmentSupport = [(doc.getObject("XY_Plane"), "")]
            sketch.MapMode = "FlatFace"
        import Part  # noqa: PLC0415

        for a, b in (((0, 0), (20, 0)), ((20, 0), (20, 20)), ((20, 20), (0, 20)), ((0, 20), (0, 0))):
            sketch.addGeometry(Part.LineSegment(FoamApp.Vector(a[0], a[1], 0), FoamApp.Vector(b[0], b[1], 0)))
        pad = body.newObject("PartDesign::Pad", "Pad")
        pad.Profile = sketch
        pad.Length = 10
        doc.recompute()
        fillet_target = pad.Shape.Volume
        group_before = [o.Name for o in body.Group]

        run("CAD.BODY.FEATURE_FOLDER", features=[sketch.Name, pad.Name], folder="Base/Sketched", body=body.Name)
        check("the pad carries its folder", pad.FoamCADFeatureFolder == "Base/Sketched")
        check("the Body's Group (Tip chain) is unchanged", [o.Name for o in body.Group] == group_before)
        doc.recompute()
        check("the shape is unchanged", abs(pad.Shape.Volume - fillet_target) < 1e-6)
        tree = facade.feature_tree()
        folders = {n.name: n.folder for n in tree.nodes}
        check("the feature tree reports the folders", folders.get(pad.Name) == "Base/Sketched", str(folders))

        run("CAD.BODY.FEATURE_FOLDER", body=body.Name, folder="Base", rename_to="Core")
        check("rename carries the nested folder", pad.FoamCADFeatureFolder == "Core/Sketched", pad.FoamCADFeatureFolder)
        run("CAD.BODY.FEATURE_FOLDER", features=[pad.Name], folder="")
        check("a feature can be taken out", pad.FoamCADFeatureFolder == "")
        doc.undo()
        check("undo restores the folder", pad.FoamCADFeatureFolder == "Core/Sketched", pad.FoamCADFeatureFolder)
        run("CAD.BODY.FEATURE_FOLDER", ok=False, features=[body.Name], folder="X")
        run("CAD.BODY.FEATURE_FOLDER", ok=False, features=[pad.Name], folder="a/b/c/d/e")
    finally:
        FoamApp.closeDocument(doc.Name)
    print("RESULT: %s" % ("PASS" if not FAILS else "FAIL (%s)" % ", ".join(FAILS)))
    return 0 if not FAILS else 1


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    raise SystemExit(main())
