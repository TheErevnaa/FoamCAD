# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 lane 3-E: the payloads the assembly forms and cards now build are accepted by the facade.

Rows: BUG-2988 (assembly panels lack facade keys), BUG-2866 (DUPLICATE joint_references, EXPLODE metadata),
BUG-2991 (Explode steps step / assembly), BUG-2794 (Joint card name and view-pick references).

The form builders are pure and unit tested (test_assembly_gui_contract, test_display_commands, test_context_model);
this check takes their source from the Gui files (they live beside Qt code that FoamCADCmd cannot load), sends
what they build through the facade on a fresh document, and asserts the model shows each key took effect.

Run (FoamCADCmd does not fire __main__ by itself): python Distribution/run_checks.py --filter bug2988
"""

from __future__ import annotations

import sys
from pathlib import Path
from uuid import uuid4

HERE = Path(__file__).resolve().parents[1]
for extra in (HERE, Path(__file__).resolve().parent):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

import FoamApp  # noqa: E402

from foamcad.agent.discovery import register_families  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Quantity, Source  # noqa: E402
from foamcad.revision import RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

passed = failed = 0


def check(label, condition, detail=""):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    line = "[%s] %s%s" % ("PASS" if condition else "FAIL", label, (" -- %s" % detail) if detail else "")
    print(line.encode("ascii", "backslashreplace").decode("ascii"), flush=True)
    return bool(condition)


def pure(file, start, end):
    """The pure helpers of Gui/<file> between the source lines starting *start* and *end*, executed alone."""
    source = (HERE / "Gui" / file).read_text(encoding="utf-8")
    first = source.index(start)
    scope = {"tr": str}
    exec(compile(source[first:source.index(end, first)], file, "exec"), scope)  # noqa: S102 - pure helpers only
    return scope


F = pure("commands_assembly.py", "def parse_joint_references(", "class _AssemblyCommand(")
F.update(pure("commands_assembly_mates.py", "def step_request(", "\ndef "))
F.update(pure("commands_display.py", "def component_params(", "\ndef "))
F.update(pure("assembly_ui.py", "def insert_options(", "def _quiet_selection("))

doc = FoamApp.newDocument("Bug2988" + uuid4().hex[:6])
doc.UndoMode = 1
facade = Facade(document=doc, graph=RevisionGraph(), regions=RegionTable(),
                capabilities=CapabilityRegistry.from_csv())
register_families(facade)


def run(operation, **params):
    result = facade.execute(Command(operation, Actor.USER, Source.API, facade.head, uuid4().hex, params))
    return result


def mm(value):
    return Quantity(value, "mm")


def names():
    return {o.Name for o in doc.Objects}


try:
    for name, z in (("PartA", 10), ("PartB", 10), ("PartC", 5), ("PartD", 4), ("PartE", 6)):
        run("CAD.PRIMITIVE.CREATE", kind="box", name=name, length=mm(10), width=mm(10), height=mm(z))
    setup = [("CAD.ASSEMBLY.CREATE", dict(name="Asm")),
             ("CAD.ASSEMBLY.INSERT", dict(fix_first=False, assembly="Asm", source="PartA", name="LA")),
             ("CAD.ASSEMBLY.INSERT", dict(fix_first=False, assembly="Asm", source="PartB", name="LB", position=[mm(30), mm(0), mm(0)])),
             ("CAD.ASSEMBLY.INSERT", dict(fix_first=False, assembly="Asm", source="PartC", name="LC", position=[mm(60), mm(0), mm(0)])),
             ("CAD.ASSEMBLY.INSERT", dict(fix_first=False, assembly="Asm", source="PartE", name="LE", position=[mm(0), mm(40), mm(0)])),
             ("CAD.ASSEMBLY.GROUND", dict(assembly="Asm", target="LA", mode="fix")),
             ("CAD.ASSEMBLY.JOINT.CREATE", dict(assembly="Asm", joint_type="Revolute", reference1="LA",
                                                reference2="LB.Face1", name="J1", keep_position=True)),
             ("CAD.ASSEMBLY.CREATE", dict(name="Sub", parent="Asm")),
             ("CAD.ASSEMBLY.EXPLODE", dict(assembly="Asm", name="Ex1", moves=[
                 {"objects": ["LB"], "offset": [mm(0), mm(0), mm(40)]}]))]
    bad = [op for op, params in setup if not run(op, **params).succeeded]
    check("fixture: Asm with LA (fixed), LB, LC, LE, joint J1, Sub, exploded view Ex1", not bad, bad)

    # BUG-2988 New Assembly: name and parent from the form
    params = F["create_params"]({"name": "Asm2", "parent": "Asm"})
    result = run("CAD.ASSEMBLY.CREATE", **params)
    asm2 = doc.getObject("Asm2")
    check("New Assembly: the form's name and parent (nested in Asm)",
          result.succeeded and asm2 is not None and "Asm" in [p.Name for p in asm2.InList],
          "%s %s" % (params, (result.message or "")[:160]))

    # BUG-2988 Make Component: label and internal name
    params = F["component_params"]({"label": "Fan unit", "name": "Fan_1"}, ["PartD"])
    result = run("CAD.COMPONENT.CREATE", **params)
    fan = doc.getObject("Fan_1")
    check("Make Component: the form's label and internal name",
          result.succeeded and fan is not None and fan.Label == "Fan unit", "%s %s" % (
              params, (result.message or "")[:160]))

    # BUG-2988 Make independent copy: a typed name
    params = F["name_params"]({"name": "LBInd"})
    result = run("CAD.ASSEMBLY.COPY.INDEPENDENT", assembly="Asm", target="LB", **params)
    check("Make independent copy: the form's name", result.succeeded and doc.getObject("LBInd") is not None,
          "%s %s" % (params, (result.message or "")[:160]))

    # BUG-2866 Duplicate: Copy with mates and the copied mate moved to LC.Face2
    before = names()
    params = F["duplicate_params"]({"with_joints": True, "joint_references": "J1=LC.Face2"})
    result = run("CAD.ASSEMBLY.DUPLICATE", assembly="Asm", target="LB", **params)
    new = sorted(names() - before)
    joints = [doc.getObject(n) for n in new if hasattr(doc.getObject(n), "Reference1")]
    def ref_text(ref):  # a joint reference is (link, [sub, sub]): name the occurrence
        try:
            return "%s.%s" % (ref[0].Name, ref[1][0])
        except (TypeError, IndexError, AttributeError):
            return str(ref)

    refs = [ref_text(getattr(j, "Reference1", None)) + " " + ref_text(getattr(j, "Reference2", None)) for j in joints]
    check("Duplicate: Copy with mates copies the part and its mate", result.succeeded and len(new) >= 2 and joints,
          "%s new %s; %s" % (params, new, (result.message or "")[:160]))
    check("Duplicate: joint_references moves the copied mate onto LC", any("LC" in r for r in refs), refs)

    # BUG-2866 Explode: Notes -> metadata
    result = run("CAD.ASSEMBLY.EXPLODE", assembly="Asm", name="Ex2", factor=Quantity(0.5, "ratio"),
                 metadata={"revision": "B", "sheet": "3"})
    stored = str([getattr(o, "Metadata", None) or getattr(o, "FoamCADMetadata", None) for o in doc.Objects
                  if "Ex2" in (o.Name, o.Label)] + [result.message])
    check("Explode: metadata (the form's Notes) is accepted with the view", result.succeeded,
          "%s; %s" % ((result.message or "")[:160], stored[:200]))

    # BUG-2991 Explode steps: assembly and step (not progress)
    params = {"assembly": "Asm", **F["step_request"]("Ex1", 0.25, 1)}
    placement = doc.getObject("LB").Placement.Base.z
    result = run("CAD.ASSEMBLY.EXPLODE.STEP", **params)
    moved = doc.getObject("LB").Placement.Base.z
    check("Explode steps: assembly + step 1 applies the step (LB moves up 40 mm)",
          result.succeeded and abs(moved - placement - 40.0) < 1e-3 and "progress" not in params,
          "%s z %s -> %s; %s" % (params, placement, moved, (result.message or "")[:160]))
    run("CAD.ASSEMBLY.EXPLODE.STEP", assembly="Asm", name="Ex1", progress=0.0)

    # BUG-2988 Move to assembly: destination and preserve_world off
    params = F["reparent_params"]({"destination": "Sub", "preserve_world": False})
    result = run("CAD.ASSEMBLY.REPARENT", assembly="Asm", target="LE", **params)
    sub = doc.getObject("Sub")
    inside = sub is not None and any(o.Name == "LE" or getattr(o, "LinkedObject", None) is not None
                                     and "LE" in o.Name for o in sub.Group)
    check("Move to assembly: destination Sub and preserve_world False are accepted",
          result.succeeded and inside, "%s %s" % (params, (result.message or "")[:160]))

    # BUG-2988 Insert: fix_first off, a name and the position
    params = {**F["insert_options"](False, False, ""), "name": "LD", "position": [mm(0), mm(80), mm(0)]}
    result = run("CAD.ASSEMBLY.INSERT", assembly="Asm2", source="PartA", **params)
    ld = doc.getObject("LD")
    check("Insert: fix_first False leaves the first part of an empty assembly floating",
          result.succeeded and ld is not None and not any(
              getattr(getattr(o, "ObjectToGround", None), "Name", "") == "LD" for o in doc.Objects),
          "%s %s" % (params, (result.message or "")[:160]))

    # BUG-2794 Joint card: a view pick as the connector text and a typed name
    ref1, ref2 = F["joint_pick_reference"]("LA", "Face6."), F["joint_pick_reference"]("LC", "Face5")
    result = run("CAD.ASSEMBLY.JOINT.CREATE", assembly="Asm", joint_type="Fixed", reference1=ref1,
                 reference2=ref2, name="J_pick")
    check("Joint: picked references (%s, %s) and the typed name" % (ref1, ref2),
          result.succeeded and doc.getObject("J_pick") is not None, (result.message or "")[:200])

    # BUG-2988 Place: relative_rotation False (absolute rotation), on LD (no mate: the solver leaves its pose)
    replies = []
    for relative in (True, False):
        result = run("CAD.ASSEMBLY.PLACE", target="LD", rotation=Quantity(30.0, "deg"), axis="Z",
                     relative_rotation=relative)
        replies.append("%s: %s" % (relative, (result.message or "")[:160]))
    angle = doc.getObject("LD").Placement.Rotation.Angle * 180.0 / 3.141592653589793
    check("Place: relative_rotation False sets the rotation (30 deg), not 30 more", abs(angle - 30.0) < 1e-3,
          "%s deg; %s" % (round(angle, 4), replies))
except Exception as exc:  # noqa: BLE001 - a crash is a failure, reported as one
    import traceback
    traceback.print_exc()
    check("fixture completes", False, repr(exc)[:300])
finally:
    FoamApp.closeDocument(doc.Name)

print("RESULT: %d passed, %d failed" % (passed, failed), flush=True)
if failed:
    raise SystemExit(1)
