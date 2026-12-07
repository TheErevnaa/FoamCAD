"""Headless native check: Refinement Volume per-side margins and flow extension.

Run with build/release/bin/FoamCADCmd.exe on this file. CFD.REFINEMENT_VOLUME
must keep its flow-named `margins` behaviour, take a uniform `margin`
overridden per face by `padding`, extend the upstream/downstream faces along
a flow axis or a picked face normal / edge (`flow_ref`, snapped to the nearest
axis), stay editable by its margin properties through CAD.FEATURE.SET (one
undo step, also after save and reopen), and refuse contradictory input.
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import FoamApp  # noqa: E402
import Part  # noqa: E402

from foamcad.cad import browser  # noqa: E402
from foamcad.cad import register_all as register_cad  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.cfd import register_all as register_cfd  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.facade.envelope import Quantity  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

passed = failed = 0
OP = "CFD.REFINEMENT_VOLUME"


def check(label, condition):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)


def mm(value):
    return Quantity(value, "mm")


def bounds(obj):
    box = obj.Shape.BoundBox
    return tuple(round(v, 6) for v in (box.XMin, box.YMin, box.ZMin, box.XMax, box.YMax, box.ZMax))


def main():
    doc = FoamApp.newDocument("RefinementNative")
    doc.UndoMode = 1
    try:
        body = doc.addObject("Part::Box", "Body")
        body.Length, body.Width, body.Height = 10, 4, 2
        pipe = doc.addObject("Part::Cylinder", "Pipe")
        pipe.Radius, pipe.Height = 1, 3
        pipe.Placement.Base = FoamApp.Vector(30, 0, 0)
        slant = doc.addObject("Part::Feature", "Slant")
        slant.Shape = Part.makeLine(FoamApp.Vector(0, 0, 0), FoamApp.Vector(10, 2, 0))
        doc.recompute()

        graph = RevisionGraph(root_actor="user")
        facade = Facade(graph=graph, regions=RegionTable(),
                        capabilities=CapabilityRegistry.from_csv(),
                        journal=OperationJournal(), document=doc)
        register_cad(facade)
        register_cfd(facade)
        counter = [0]

        def run(operation, **params):
            counter[0] += 1
            return facade.execute(Command(
                command_id=operation, actor=Actor.USER, source=Source.API,
                expected_revision=graph.head, idempotency_key="k%d" % counter[0],
                params=params))

        def make(label, expected, **params):
            result = run(OP, around=["Body"], **params)
            obj = doc.getObject(result.created[-1].identifier) if result.succeeded and result.created else None
            got = bounds(obj) if obj is not None else None
            print("[INFO] %s: %s %s%s" % (label, result.message, got,
                                          "".join("; warning: " + w for w in result.warnings)),
                  flush=True)
            check("%s -> %s" % (label, expected), got == expected)
            return obj, result

        # Backwards compatible: the flow-named margins size the box as before.
        legacy, _ = make("legacy margins", (-1.0, -0.5, -0.5, 12.0, 4.5, 2.5),
                         margins={"upstream": mm(1), "downstream": mm(2), "side": mm(0.5),
                                  "top": mm(0.5), "bottom": mm(0.5)},
                         flow_axis="+x", up_axis="+z", level=2)
        check("legacy box carries per-side margin properties",
              legacy is not None and abs(legacy.MarginXMax.Value - 2.0) < 1e-9
              and not hasattr(legacy, "FlowDirection"))
        make("legacy empty margins", (0.0, 0.0, 0.0, 10.0, 4.0, 2.0), margins={})

        make("uniform margin", (-2.0, -2.0, -2.0, 12.0, 6.0, 4.0), margin=mm(2))
        per_side, _ = make("per-side padding over a uniform margin",
                           (-1.0, -1.0, 0.0, 15.0, 5.0, 3.0),
                           margin=mm(1), padding={"+x": mm(5), "-Z": mm(0)})
        wake, _ = make("flow -y with upstream 2 / downstream 8",
                       (-1.0, -9.0, -1.0, 11.0, 7.0, 3.0), margin=mm(1), flow_axis="-y",
                       extend={"upstream": mm(2), "downstream": mm(8)})
        check("flow box records FlowDirection and both extensions",
              wake is not None and wake.FlowDirection == "-y"
              and abs(wake.UpstreamExtension.Value - 2.0) < 1e-9
              and abs(wake.DownstreamExtension.Value - 8.0) < 1e-9)
        make("flow from a picked face normal (Body.Face2 = +X)",
             (-1.0, -1.0, -1.0, 21.0, 5.0, 3.0), margin=mm(1), flow_ref="Body.Face2",
             extend={"downstream": mm(10)})
        make("reversed face reference (-Body.Face2)",
             (-11.0, -1.0, -1.0, 11.0, 5.0, 3.0), margin=mm(1), flow_ref="-Body.Face2",
             extend={"downstream": mm(10)})
        _, slanted = make("slanted edge reference snaps to +x",
                          (-1.0, -1.0, -1.0, 16.0, 5.0, 3.0), margin=mm(1), flow_ref="Slant",
                          extend={"downstream": mm(5)})
        check("snapping a slanted reference is disclosed as a warning",
              any("11.3 deg off +x" in w for w in slanted.warnings))

        # Feature Browser / CAD.FEATURE.SET: each margin is an editable parameter.
        tree = browser.build(doc)
        node = tree.get(per_side.Name)
        names = {p.name for p in node.parameters} if node is not None else set()
        print("[INFO] browser parameters: %s" % sorted(n for n in names if n.startswith("Margin")),
              flush=True)
        check("Feature Browser lists the six margins",
              {"MarginXMin", "MarginXMax", "MarginYMin", "MarginYMax", "MarginZMin",
               "MarginZMax"} <= names)
        revisions, undos = len(graph), doc.UndoCount
        edit = run("CAD.FEATURE.SET", object=per_side.Name, property="MarginXMax", value=mm(7))
        print("[INFO] FEATURE.SET MarginXMax=7: %s -> %s (revisions +%d, undo +%d)"
              % (edit.message, bounds(per_side), len(graph) - revisions, doc.UndoCount - undos),
              flush=True)
        check("editing MarginXMax moves only the +X face, as one undo step",
              edit.succeeded and bounds(per_side) == (-1.0, -1.0, 0.0, 17.0, 5.0, 3.0)
              and len(graph) == revisions + 1 and doc.UndoCount == undos + 1)
        doc.undo()
        doc.recompute()
        check("undo restores the +X face", bounds(per_side) == (-1.0, -1.0, 0.0, 15.0, 5.0, 3.0))
        edit = run("CAD.FEATURE.SET", object=wake.Name, property="DownstreamExtension",
                   value=mm(20))
        check("editing the wake extension moves the downstream (-Y) face",
              edit.succeeded and bounds(wake) == (-1.0, -21.0, -1.0, 11.0, 7.0, 3.0))
        refused = run("CAD.FEATURE.SET", object=per_side.Name, property="Length", value=mm(3))
        print("[INFO] FEATURE.SET Length: %s" % refused.message, flush=True)
        check("Length is driven by the margins and refused", not refused.succeeded)

        path = os.path.join(tempfile.mkdtemp(prefix="foamcad-refine-"), "refine.FCStd")
        doc.saveAs(path)
        name = per_side.Name
        FoamApp.closeDocument(doc.Name)
        doc = FoamApp.openDocument(path)
        facade = Facade(graph=graph, regions=RegionTable(),
                        capabilities=CapabilityRegistry.from_csv(),
                        journal=OperationJournal(), document=doc)
        register_cad(facade)
        register_cfd(facade)
        reopened = doc.getObject(name)
        edit = run("CAD.FEATURE.SET", object=name, property="MarginYMin", value=mm(3))
        check("after save and reopen the margins still drive the box",
              edit.succeeded and bounds(reopened) == (-1.0, -3.0, 0.0, 15.0, 5.0, 3.0))

        refusals = {
            "margins with margin": dict(margins={"upstream": mm(1)}, margin=mm(1)),
            "up_axis with per-side margins": dict(margin=mm(1), up_axis="+z"),
            "extension without a flow": dict(margin=mm(1), extend={"downstream": mm(5)}),
            "negative margin": dict(margin=mm(1), padding={"-x": mm(-1)}),
            "unknown face": dict(margin=mm(1), padding={"+w": mm(1)}),
            "unknown extension key": dict(margin=mm(1), flow_axis="+x", extend={"wake": mm(1)}),
            "flow_axis and flow_ref": dict(margin=mm(1), flow_axis="+x", flow_ref="Body.Face2"),
            "curved face reference": dict(margin=mm(1), flow_ref="Pipe.Face1"),
            "bad flow axis": dict(margin=mm(1), flow_axis="+w"),
            "mesh size is not ours": dict(margin=mm(1), cell_size=mm(1)),
        }
        before = len(doc.Objects)
        for label, params in refusals.items():
            result = run(OP, around=["Body"], **params)
            print("[INFO] refuse %s: %s" % (label, result.message), flush=True)
            check("refused: %s" % label, not result.succeeded)
        check("no refusal left an object behind", len(doc.Objects) == before)
    finally:
        FoamApp.closeDocument(doc.Name)
    print("REFINEMENT VOLUME NATIVE: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    raise SystemExit(main())
