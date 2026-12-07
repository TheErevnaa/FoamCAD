# SPDX-License-Identifier: LGPL-2.1-or-later
"""Native placement qualification for rotated reference frames and relocated anchors."""
import sys
import tempfile
from pathlib import Path

import FoamApp
import Part

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
for _name in tuple(sys.modules):
    if _name == "foamcad" or _name.startswith("foamcad."):
        del sys.modules[_name]
from foamcad.capability import CapabilityRegistry
from foamcad.direct import register_all
from foamcad.facade import Actor, Command, Facade, Quantity, Source
from foamcad.revision import OperationJournal, RevisionGraph
from foamcad.semantic import RegionTable
from foamcad.cad.reference_frames import (anchor_in_frame, frame_placement,
                                          placed_at_anchor, world_placement)


def close(a, b, tol=1e-7):
    return (a - b).Length < tol


def main():
    failures = []

    def check(ok, label):
        print("  [%s] %s" % ("PASS" if ok else "FAIL", label))
        if not ok:
            failures.append(label)

    doc = FoamApp.newDocument("ReferenceFrameNative")
    try:
        root = doc.addObject("Assembly::AssemblyObject", "Root")
        nested = root.newObject("Assembly::AssemblyObject", "Nested")
        nested.Placement = FoamApp.Placement(FoamApp.Vector(10, 20, 0),
                                              FoamApp.Rotation(FoamApp.Vector(0, 0, 1), 75))
        source = doc.addObject("Part::Feature", "Source")
        source.Shape = Part.makeBox(2, 2, 2)
        link = nested.newObject("App::Link", "Occurrence")
        link.LinkedObject = source
        link.Placement = FoamApp.Placement(FoamApp.Vector(3, 4, 0),
                                           FoamApp.Rotation(FoamApp.Vector(0, 1, 0), 30))
        datum = root.newObject("Part::Feature", "ReferenceDatum")
        datum.Placement = FoamApp.Placement(FoamApp.Vector(-2, 8, 1),
                                            FoamApp.Rotation(FoamApp.Vector(1, 0, 0), 35))
        doc.recompute()
        facade = Facade(graph=RevisionGraph(), regions=RegionTable(),
                        capabilities=CapabilityRegistry.from_csv(),
                        journal=OperationJournal(), document=doc)
        register_all(facade)
        anchor = FoamApp.Vector(1, -0.5, 0.25)
        frame = frame_placement(link, "Reference", datum, FoamApp.Placement,
                                FoamApp.Vector, FoamApp.Rotation)
        original = world_placement(link)
        original_anchor = original.multVec(anchor)
        coordinates = anchor_in_frame(original, frame, anchor)
        check(close(frame.multVec(coordinates), original_anchor),
              "reference XYZ preserves selected anchor before editing")
        desired = FoamApp.Vector(7, -3, 2)
        preview_local = placed_at_anchor(
            link, frame, desired, anchor, angle=42,
            axis=FoamApp.Vector(0, 0, 1), relative=True,
            placement_type=FoamApp.Placement, rotation_type=FoamApp.Rotation)
        params = {"base": link.Name, "frame": "Reference", "reference": datum.Name,
                  "position": [Quantity(v, "mm") for v in (7, -3, 2)],
                  "anchor": [Quantity(v, "mm") for v in (1, -.5, .25)],
                  "rotation": Quantity(42, "deg"), "axis": "Z",
                  "relative_rotation": True}
        result = facade.execute(Command(
            command_id="DIRECT.MOVE.COMPONENT", actor=Actor.USER, source=Source.GUI,
            expected_revision=facade.head, idempotency_key="reference-anchor", params=params))
        check(result.succeeded or result.needs_review, "reference placement commits")
        check(close(link.Placement.Base, preview_local.Base),
              "committed local base equals precomputed preview under rotated parents")
        check(close(link.Placement.Rotation.multVec(FoamApp.Vector(1, 0, 0)),
                    preview_local.Rotation.multVec(FoamApp.Vector(1, 0, 0))),
              "committed local orientation equals precomputed preview")
        check(close(world_placement(link).multVec(anchor), frame.multVec(desired)),
              "relocated anchor reaches requested reference XYZ")
        check(close(world_placement(link).Rotation.multVec(FoamApp.Vector(1, 0, 0)),
                    (frame.Rotation * FoamApp.Rotation(FoamApp.Vector(0, 0, 1), 42)
                     * frame.Rotation.inverted() * original.Rotation).multVec(
                         FoamApp.Vector(1, 0, 0))),
              "rotation axis follows reference orientation")
        doc.undo()
        check(close(world_placement(link).Base, original.Base),
              "native undo restores original occurrence pose")
        doc.redo()
        check(close(world_placement(link).multVec(anchor), frame.multVec(desired)),
              "native redo restores reference placement")
        params["relative_rotation"] = False
        params["rotation"] = Quantity(0, "deg")
        result = facade.execute(Command(
            command_id="DIRECT.MOVE.COMPONENT", actor=Actor.USER, source=Source.GUI,
            expected_revision=facade.head, idempotency_key="reference-absolute-zero",
            params=params))
        check(result.succeeded or result.needs_review,
              "absolute zero rotation in Reference frame commits")
        check(close(world_placement(link).Rotation.multVec(FoamApp.Vector(0, 0, 1)),
                    frame.Rotation.multVec(FoamApp.Vector(0, 0, 1))),
              "absolute zero aligns occurrence with reference axes")
        params["rotation"] = Quantity(25, "deg")
        result = facade.execute(Command(
            command_id="DIRECT.MOVE.COMPONENT", actor=Actor.USER, source=Source.GUI,
            expected_revision=facade.head, idempotency_key="reference-absolute-angle",
            params=params))
        check(result.succeeded or result.needs_review,
              "absolute nonzero rotation in Reference frame commits")
        expected_absolute = frame.Rotation * FoamApp.Rotation(FoamApp.Vector(0, 0, 1), 25)
        check(close(world_placement(link).Rotation.multVec(FoamApp.Vector(1, 0, 0)),
                    expected_absolute.multVec(FoamApp.Vector(1, 0, 0))),
              "absolute nonzero orientation composes with reference frame")
        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp) / "reference.FCStd")
            doc.saveAs(path)
            expected = world_placement(link).multVec(anchor)
            FoamApp.closeDocument(doc.Name)
            doc = FoamApp.openDocument(path)
            link = doc.getObject("Occurrence")
            check(close(world_placement(link).multVec(anchor), expected),
                  "reference placement survives native save/reopen")
    finally:
        if FoamApp.getDocument(doc.Name):
            FoamApp.closeDocument(doc.Name)
    print("REFERENCE FRAME NATIVE: %d failure(s)" % len(failures))
    return 1 if failures else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    sys.exit(main())
