# SPDX-License-Identifier: LGPL-2.1-or-later
"""A Pocket with Scope: Picked bodies previews and commits, also when it cuts a picked body away whole (FoamCADCmd).

The cut of a scoped pocket keeps its tool as a hidden link in a Boolean of the Body. With nothing left of the Body the
preview went on to that link, found the Body twice above it (its Group and its Tip) and refused with "Ambiguous
component ownership", which the panel showed as an internal error and Done then repeated. The preview of such a cut
draws the Body, empty, and none of its inputs.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import FoamApp  # noqa: E402
from foamcad.cad import register_all as register_cad  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, LifecycleState, Quantity, Source  # noqa: E402
from foamcad.facade import preview as P  # noqa: E402
from foamcad.revision import RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

failed = []


def check(ok, text):
    print("[%s] %s" % ("PASS" if ok else "FAIL", text), flush=True)
    if not ok:
        failed.append(text)


def scoped(size, left):
    """A 10 mm square pocket down through a 10 mm high box `size` mm wide; `left` is the volume that stays."""
    doc = FoamApp.newDocument("ScopedPocket")
    try:
        model = Facade(document=doc, graph=RevisionGraph(), regions=RegionTable(),
                       capabilities=CapabilityRegistry.from_csv())
        register_cad(model)
        other = doc.addObject("Part::Box", "Other")
        other.Length, other.Width, other.Height = size, size, 10
        other.Placement.Base = FoamApp.Vector(-size / 2, -size / 2, 10)
        doc.recompute()

        def command(op, **params):
            return Command(op, Actor.USER, Source.GUI, model.head, "%s-%s-%s" % (op, size, len(params)), params)

        made = model.execute(command("CAD.SKETCH.CONSTRAIN", name="CutSk", width=Quantity(10, "mm"),
                                     height=Quantity(10, "mm"), plane="XY",
                                     position=(Quantity(0, "mm"), Quantity(0, "mm"), Quantity(20, "mm"))))
        cut = dict(base="Other", profile=made.created[0].identifier, end_condition="through_all", scope=["Other"],
                   name="Pocket")
        shown = P.geometry_preview(model, command("CAD.POCKET", **cut))
        drawn = [a.payload["object"] for a in shown.artifacts if a.kind == "geometry-preview"]
        check(shown.status is LifecycleState.PLANNED, "box %d: the pocket previews (%s %s)" % (
            size, shown.status, shown.message))
        check(drawn == ["Body"], "box %d: only the cut Body is drawn (%s)" % (size, drawn))
        done = model.execute(command("CAD.POCKET", **cut))
        solids = [o.Shape for o in doc.Objects if o.TypeId == "PartDesign::Body" and o.Visibility and o.Shape.Solids]
        volume = sum(s.Volume for s in solids)
        check(done.succeeded and abs(volume - left) < 1e-3, "box %d: Done leaves %.1f mm3 (%.1f, %s)" % (
            size, left, volume, done.message))
    finally:
        FoamApp.closeDocument(doc.Name)


try:
    scoped(30, 9000 - 1000)
    scoped(10, 0)
except Exception as exc:  # noqa: BLE001 - a crash is a FAIL line
    import traceback
    traceback.print_exc()
    check(False, "check raised %r" % exc)
print("SCOPED POCKET PREVIEW: %s" % ("FAIL (%d)" % len(failed) if failed else "PASS"), flush=True)
if failed:
    raise SystemExit(1)
