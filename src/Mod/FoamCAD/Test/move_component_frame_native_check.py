# SPDX-License-Identifier: LGPL-2.1-or-later
"""Local/world exact placement on an occurrence under a rotated assembly."""
import sys
from pathlib import Path

import FoamApp
import Part

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from foamcad.capability import CapabilityRegistry
from foamcad.direct import register_all
from foamcad.facade import Actor, Command, Facade, Quantity, Source
from foamcad.revision import OperationJournal, RevisionGraph
from foamcad.semantic import RegionTable


def main():
    doc = FoamApp.newDocument("MoveFrameNative")
    failures = []

    def check(ok, label):
        print("  [%s] %s" % ("PASS" if ok else "FAIL", label))
        if not ok:
            failures.append(label)

    try:
        root = doc.addObject("Assembly::AssemblyObject", "Root")
        nested = root.newObject("Assembly::AssemblyObject", "Nested")
        nested.Placement = FoamApp.Placement(
            FoamApp.Vector(10, 0, 0),
            FoamApp.Rotation(FoamApp.Vector(0, 0, 1), 90))
        source = doc.addObject("Part::Feature", "Part")
        source.Shape = Part.makeBox(1, 1, 1)
        occurrence = nested.newObject("App::Link", "PartLink")
        occurrence.LinkedObject = source
        occurrence.Placement.Base = FoamApp.Vector(3, 0, 0)
        doc.recompute()

        facade = Facade(graph=RevisionGraph(), regions=RegionTable(),
                        capabilities=CapabilityRegistry.from_csv(),
                        journal=OperationJournal(), document=doc)
        register_all(facade)

        def move(key, frame, point, rotation=None, axis="Z"):
            params = {"base": occurrence.Name, "frame": frame,
                      "position": [Quantity(value, "mm") for value in point]}
            if rotation is not None:
                params.update(rotation=Quantity(rotation, "deg"), axis=axis,
                              relative_rotation=True)
            return facade.execute(Command(
                command_id="DIRECT.MOVE.COMPONENT", actor=Actor.USER,
                source=Source.GUI, expected_revision=facade.head,
                idempotency_key=key, params=params))

        world = move("world-move", "World", [15, 5, 0])
        check(world.succeeded or world.needs_review, "World frame move commits")
        base = (nested.Placement * occurrence.Placement).Base
        check(abs(base.x - 15) < 1e-7 and abs(base.y - 5) < 1e-7,
              "World XYZ survives rotated parent conversion")
        rotated = move("world-rotate", "World", [15, 5, 0], 90)
        check(rotated.succeeded or rotated.needs_review, "World axis rotation commits")
        vector = (nested.Placement * occurrence.Placement).Rotation.multVec(
            FoamApp.Vector(1, 0, 0))
        check(abs(vector.x + 1) < 1e-7 and abs(vector.y) < 1e-7,
              "World rotation composes with parent rotation")
        local = move("local-move", "Local", [2, 0, 0])
        check(local.succeeded or local.needs_review, "Local frame move commits")
        base = (nested.Placement * occurrence.Placement).Base
        check(abs(base.x - 10) < 1e-7 and abs(base.y - 2) < 1e-7,
              "Local XYZ follows the rotated parent")
        # Any direction is accepted as an axis (list or "x, y, z" text).
        before = (nested.Placement * occurrence.Placement).Rotation
        turned = move("vector-axis", "World", [15, 5, 0], 90, [0, 1, 1])
        after = (nested.Placement * occurrence.Placement).Rotation
        expected = FoamApp.Rotation(FoamApp.Vector(0, 1, 1), 90) * before
        check((turned.succeeded or turned.needs_review) and after.isSame(expected, 1e-7),
              "A vector axis turns the part about that world direction")
        for key, axis in (("zero-axis", [0, 0, 0]), ("bad-axis", "W")):
            refused = move(key, "World", [15, 5, 0], 10, axis)
            check(not (refused.succeeded or refused.needs_review) and "axis" in refused.message,
                  "An invalid axis %r is refused" % (axis,))
        text = move("text-axis", "World", [15, 5, 0], -90, "0, 1, 1")
        after = (nested.Placement * occurrence.Placement).Rotation
        check((text.succeeded or text.needs_review) and after.isSame(before, 1e-7),
              "A typed x, y, z axis (the Place panel) is accepted")
    finally:
        FoamApp.closeDocument(doc.Name)
    print("MOVE COMPONENT FRAME: %d failure(s)" % len(failures))
    return 1 if failures else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    sys.exit(main())
