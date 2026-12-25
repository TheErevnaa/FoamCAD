# SPDX-License-Identifier: LGPL-2.1-or-later
"""Headless check: a suppressed component is absent everywhere (F-7-11).

Run with FoamCADCmd. Prints [PASS]/[FAIL] per row; rows marked "control" are right without the PLAN-038 cure.
"""

from __future__ import annotations

import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from p38_world import World, at, check, close_all, is_main, mm, rounded, run, watchdog  # noqa: E402

import FoamApp  # noqa: E402,F401 - before Part
import Part  # noqa: E402

from foamcad.facade.envelope import Quantity  # noqa: E402


def volumes(path):
    if path.endswith(".stl"):
        import Mesh  # noqa: PLC0415

        return round(Mesh.Mesh(path).Volume, 0)
    shape = Part.Shape()
    shape.read(path)
    return round(sum(s.Volume for s in shape.Solids), 0)


def target(ending):
    return os.path.join(tempfile.mkdtemp(prefix="p38_"), "out" + ending)


def facts(w, assembly):
    from foamcad.drawing import assembly_handlers  # noqa: PLC0415

    path = target(".step")
    asm = w.doc.getObject(assembly)
    done = w.do("CAD.ASSEMBLY.EXPORT", assembly=assembly, path=path).succeeded
    mass = w.payload("CAD.ASSEMBLY.MASS", assembly=assembly, density=Quantity(1000.0, "kg/m^3"))
    with open(path[:-5] + ".bom.csv", encoding="utf-8") as handle:
        rows = handle.read().splitlines()[1:]
    return {
        "clashes": w.payload("CAD.ASSEMBLY.INTERFERENCE", assembly=assembly).get("interference_count"),
        "parts list": w.payload("CAD.ASSEMBLY.BOM", assembly=assembly).get("total_parts"),
        "mass volume": round(mass.get("total_volume_mm3") or 0, 0),
        "STEP volume": volumes(path) if done else "refused",
        "parts list beside the STEP file": sum(int(row.split(",")[3]) for row in rows),
        "parts list on a drawing": sum(row["quantity"] for row in assembly_handlers.bom_for(asm)),
    }


def rows(label, got, wanted):
    for key, value in wanted.items():
        check("%s: %s" % (label, key), got[key], value)


BOTH = {"clashes": 1, "parts list": 2, "mass volume": 2000.0, "STEP volume": 2000.0,
        "parts list beside the STEP file": 2, "parts list on a drawing": 2}
ONE = {"clashes": 0, "parts list": 1, "mass volume": 1000.0, "STEP volume": 1000.0,
       "parts list beside the STEP file": 1, "parts list on a drawing": 1}


def assembly():
    """The assembly itself"""
    from foamcad.drawing import assembly_handlers  # noqa: PLC0415

    w = World().two(joined=False, place=(5, 0, 0))
    rows("control: both parts", facts(w, w.asm), BOTH)
    w.suppress("LB")
    rows("LB suppressed", facts(w, w.asm), ONE)
    check("LB suppressed: parts drawn", len(assembly_handlers.drawn_members(w.doc.getObject(w.asm))), 1)
    w.suppress("LB", False)
    rows("control: LB back", facts(w, w.asm), BOTH)


def instance():
    """The assembly as a sub-assembly of another"""
    w = World().two(joined=False, place=(5, 0, 0))
    top = w.new_assembly("Top")
    w.insert(w.asm, "L1", assembly=top)
    w.doc.recompute()
    rows("control: both parts in the sub-assembly", facts(w, top), BOTH)
    w.suppress("LB")
    w.doc.recompute()
    rows("LB suppressed in the sub-assembly", facts(w, top), ONE)
    check("shape of the instance", round(Part.getShape(w.doc.L1).Volume, 0), 1000.0)


def instance_members():
    """The members of a sub-assembly's instance follow the suppression in the sub-assembly"""
    w = World().two(joined=False, place=(5, 0, 0))
    top = w.new_assembly("Top")
    w.insert(w.asm, "L1", assembly=top)
    w.doc.recompute()

    def shown(name):
        return sorted(round(m.Placement.Base.x, 1) for m in w.doc.getObject(name).Group
                      if m.TypeId == "App::Link" and m.Visibility)

    check("control: both shown", shown("L1"), [0.0, 5.0])
    w.suppress("LB")
    check("hidden with it", shown("L1"), [0.0])
    w.doc.undo()
    w.doc.recompute()
    check("Undo", shown("L1"), [0.0, 5.0])
    w.doc.redo()
    w.doc.recompute()
    check("Redo", shown("L1"), [0.0])
    w.insert(w.asm, "L2", assembly=top)
    w.doc.recompute()
    check("an instance inserted afterwards", shown("L2"), [0.0])
    member = next(m for m in w.doc.L1.Group if m.TypeId == "App::Link" and not m.Visibility)
    result = w.do("CAD.ASSEMBLY.SUPPRESS.COMPONENT", refused_ok=True, assembly=top, targets=[member.Name],
                  suppressed=False)
    check("restoring it in the instance is refused with the reason",
          (result.succeeded, "in its own sub-assembly" in str(result.message)), (False, True))
    w = w.reopen()
    w.doc.recompute()
    check("saved and reopened", (shown("L1"), shown("L2")), ([0.0], [0.0]))
    w.suppress("LB", False)
    check("restored in the sub-assembly", (shown("L1"), shown("L2")), ([0.0, 5.0], [0.0, 5.0]))


def lightweight_configuration():
    """F-7-14: a configuration for a component shown as a lightweight box"""
    w = World().two(joined=False, place=(5, 0, 0))
    w.do("CAD.ASSEMBLY.LIGHTWEIGHT", assembly=w.asm, targets=["LB"])
    result = w.do("CAD.ASSEMBLY.OCCURRENCE.CONFIGURE", refused_ok=True, assembly=w.asm, targets=["LB"],
                  configuration="")
    check("the component is exact again",
          (result.succeeded, "lightweight box" in w.doc.getObject("LB").getLinkedObject(True).Label), (True, False))


def file_exports():
    """Export of the document's objects to STEP, BREP and STL"""
    for nested in (False, True):
        w = World().two(joined=False, place=(50, 0, 0))
        top = w.asm
        if nested:
            top = w.new_assembly("Top")
            w.insert(w.asm, "L1", assembly=top)
        for wanted in (2000.0, 1000.0):
            if wanted == 1000.0:
                w.suppress("LB")
                w.doc.recompute()
            for kind in ("STEP", "BREP", "STL"):
                path = target("." + kind.lower())
                done = w.do("DOC.EXPORT." + kind, path=path, objects=[top], refused_ok=True).succeeded
                check("%s%s, %s: volume" % ("control: " if wanted == 2000.0 else "", kind,
                                            "sub-assembly" if nested else "assembly"),
                      volumes(path) if done else "refused", wanted)
        close_all()


def agent_export():
    """The STEP export of the agent interface"""
    from foamcad.agent import handoff  # noqa: PLC0415

    def written():
        try:
            handoff.export_step([w.doc.getObject(w.asm)], tempfile.mkdtemp(prefix="p38_"), document=w.doc)
            return "written"
        except Exception as error:  # noqa: BLE001 - the refusal is the finding
            return str(error)[:120]

    w = World().two(joined=False, place=(50, 0, 0))
    check("control: both parts", written(), "written")
    w.suppress("LB")
    check("LB suppressed", written(), "written")


def radial():
    """A radial explode does not count a suppressed part in its centre"""
    for off, wanted in ((False, (-50.0, 50.0)), (True, (-25.0, 75.0))):
        w = World().two(joined=False, place=(50, 0, 0))
        w.box("Q")
        w.insert("Q", "LC", (100, 0, 0))
        if off:
            w.suppress("LC")
        w.do("CAD.ASSEMBLY.EXPLODE", assembly=w.asm, name="radial", factor=1.0, apply=True)
        check("third part suppressed" if off else "control: three parts", (w.place("LA")[0], w.place("LB")[0]), wanted)
        close_all()


def plain_link():
    """Agreed with lane 22: a plain link to a suppressed component is not suppressed itself"""
    from foamcad.cad import assembly_scale  # noqa: PLC0415

    w = World().two(joined=False, place=(50, 0, 0))
    link = w.doc.addObject("App::Link", "Plain")
    link.LinkedObject = w.doc.LB
    w.suppress("LB")
    test = getattr(assembly_scale, "is_suppressed", None)
    check("the test exists", callable(test), True)
    if test is not None:
        check("the component / a plain link to it", (bool(test(w.doc.LB)), bool(test(link))), (True, False))


if is_main(__name__, globals().get("__spec__")):
    watchdog()
    raise SystemExit(run(assembly, instance, instance_members, lightweight_configuration, file_exports, agent_export,
                         radial, plain_link))
