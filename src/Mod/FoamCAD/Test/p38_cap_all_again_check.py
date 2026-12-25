# SPDX-License-Identifier: LGPL-2.1-or-later
"""Cap All Openings run again keeps one fluid and its names; a cap turned the wrong way; a box beside a body.

- F-11-9: the fluid is replaced, also when it is current; the names, roles and user regions on its faces follow; an
  opening gets no second region; one undo step; what is built on the fluid is never removed.
- F-11-10: a cap whose normal points inward gives the same fluid, and says so.
- F-25-6: a refinement box as large as the body does not put the names of the body into review.
Run: Distribution/run_checks.py --filter p38_cap_all_again_check
"""
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from p38_l25_env import Model, V, check, finish, is_main, mm, watchdog  # noqa: E402

import Part  # noqa: E402


def tube(length, bore=15.0, at=V(0, 0, 0)):
    return Part.makeCylinder(20, length, at).cut(Part.makeCylinder(bore, length, at))


def fluids(model):
    return [o for o in model.doc.Objects if o.Name.startswith("Fluid") and getattr(o, "Shape", None) and o.Shape.Solids]


def regions(model):
    """{name: (role, sorted z of its faces)}, and a second entry of any face that two regions hold"""
    out, seen = {}, {}
    for region in model.table.regions.values():
        members = model.table.membership(region.sem_id, model.graph.head).members
        faces = [m for m in members if m.subelement]
        for m in faces:
            seen.setdefault(str(m), []).append(region.display_name)
        out[region.display_name] = (region.role.value, sorted(
            round(model.doc.getObject(m.object_name).Shape.getElement(m.subelement).CenterOfMass.z, 3) for m in faces))
    return out, {k: v for k, v in seen.items() if len(v) > 1}


def cap(model, **more):
    return model.run("CFD.CAP_ALL_OPENINGS", walls=["Src"], **more)


def named(model):
    """Openings renamed and given a role, the wall named."""
    for z, name, role in ((0, "Inlet", "inlet"), (100, "Outlet", "outlet")):
        old = next(n for n, (_r, at) in regions(model)[0].items() if at == [z])
        sem_id = str(next(r for r in model.table.regions.values() if r.display_name == old).sem_id)
        model.must("SEM.RENAME.DISPLAY", region=sem_id, name=name)
        model.must("SEM.SURFACE.CLASSIFY", region=sem_id, role=role)
    model.must("SEM.SURFACE.CREATE", name="Bore", role="wall", members=model.faces(
        "Fluid", lambda c, f: type(f.Surface).__name__ == "Cylinder"))


def length_of(obj):
    box = obj.Shape.optimalBoundingBox(False, False)
    return round(box.ZMin, 2) + 0.0, round(box.ZMax, 2) + 0.0


def kept_or_said(label, model, want, result):
    """Openings always keep their name; a name on another face stays, or the message says that it is dropped."""
    found, double = regions(model)
    lost = [n for n in want if n not in found]
    check("F-11-9 %s: names and roles are where they were" % label,
          not double and "Inlet" not in lost and "Outlet" not in lost and found == {n: v for n, v in want.items() if n not in lost},
          (found, double))
    check("F-11-9 %s: the message names what is dropped" % label, all(
        any("dropped" in w and n in w for w in result.warnings) for n in lost), (lost, result.warnings))
    if lost:
        print("note: %s drops %s" % (label, lost), flush=True)


def again():
    """F-11-9 Cap All again keeps the names"""
    for label, shape, end in (("nothing changed", None, 100), ("tube longer", tube(160), 160)):
        model = Model("Again")
        source = model.feature("Src", tube(100))
        check("control: first time", cap(model).succeeded and len(fluids(model)) == 1)
        named(model)
        before = regions(model)
        check("control: named", {k: v for k, v in before[0].items() if k != "Fluid"} == {
            "Inlet": ("inlet", [0]), "Outlet": ("outlet", [100]), "Bore": ("wall", [50])}, before)
        if shape is not None:
            source.Shape = shape
            model.doc.recompute()
        result = cap(model)
        found, double = regions(model)
        check("F-11-9 %s: committed, one fluid of the right length" % label, result.succeeded and
              [length_of(o) for o in fluids(model)] == [(0, end)], (str(result.message)[:200], [o.Name for o in fluids(model)]))
        want = {"Inlet": ("inlet", [0]), "Outlet": ("outlet", [end]), "Bore": ("wall", [end / 2]), "Fluid": ("fluid_volume", [])}
        kept_or_said(label, model, want, result)
        check("F-11-9 %s: it says that the fluid was replaced" % label, any("replaced the" in w for w in result.warnings),
              result.warnings)
        model.doc.undo()
        model.doc.recompute()
        check("F-11-9 %s: one undo brings the first fluid back" % label,
              [length_of(o) for o in fluids(model)] == [(0, 100)], [length_of(o) for o in fluids(model)])
        model.close()


def extended():
    """F-11-9 with an extension"""
    model = Model("Extended")
    source = model.feature("Src", tube(100))
    cap(model)
    named(model)
    result = cap(model, extension=mm(20))
    found, double = regions(model)
    check("F-11-9 again with an extension of 20: one fluid from -20 to 120", result.succeeded and
          [length_of(o) for o in fluids(model)] == [(-20, 120)], (str(result.message)[:200], [length_of(o) for o in fluids(model)]))
    kept_or_said("extended", model, {"Inlet": ("inlet", [-20]), "Outlet": ("outlet", [120]), "Bore": ("wall", [50]),
                                     "Fluid": ("fluid_volume", [])}, result)
    source.Shape = tube(160)
    model.doc.recompute()
    result = cap(model, extension=mm(20))
    found, double = regions(model)
    check("F-11-9 longer, extended again: right and named", result.succeeded and
          [length_of(o) for o in fluids(model)] == [(-20, 180)] and not double and found.get("Outlet") == ("outlet", [180]),
          (str(result.message)[:200], found, double))
    model.close()


def other_bore():
    """F-11-9 a bore that nobody recognises"""
    model = Model("Bore")
    source = model.feature("Src", tube(100))
    cap(model)
    named(model)
    source.Shape = tube(130, 8)
    model.doc.recompute()
    result = cap(model)
    found, double = regions(model)
    ends = sorted(z for _role, at in found.values() for z in at if z in (0, 130))
    check("F-11-9 other bore: one fluid, each end one region", result.succeeded and len(fluids(model)) == 1
          and ends == [0, 130] and not double, (str(result.message)[:200], found, double))
    lost = [n for n in ("Inlet", "Outlet", "Bore") if n not in found]
    check("F-11-9 other bore: the message names what is dropped", all(
        any("dropped" in w and n in w for w in result.warnings) for n in lost), (lost, result.warnings))
    print("note: other bore keeps %s" % sorted(found), flush=True)
    model.close()


def two_tubes():
    """F-11-9 another tube is another fluid"""
    model = Model("Two")
    model.feature("Src", tube(100))
    model.feature("Other", tube(100, at=V(100, 0, 0)))
    cap(model)
    result = model.run("CFD.CAP_ALL_OPENINGS", walls=["Other"])
    check("control: a second tube gets its own fluid", result.succeeded and len(fluids(model)) == 2, result.message)
    result = cap(model)
    found, double = regions(model)
    check("F-11-9 the first again: the other fluid stays", result.succeeded and len(fluids(model)) == 2 and not double
          and len(found) == 6, (str(result.message)[:200], found, double))
    model.close()


def built_on():
    """F-11-9 a fluid that something is built on"""
    model = Model("Built")
    model.feature("Src", tube(100))
    cap(model)
    model.must("CFD.ROTATING_REGION", fluid="Fluid", radius=mm(10), height=mm(30), base=[mm(0), mm(0), mm(35)], axis=[0, 0, 1])
    before = sorted(o.Name for o in model.doc.Objects)
    result = cap(model)
    check("F-11-9 with a zone cut from it: refused with the reason, nothing changed", not result.succeeded and
          "would replace" in str(result.message) and sorted(o.Name for o in model.doc.Objects) == before, str(result.message)[:300])
    model.close()


def inward():
    """F-11-10 a cap that points inward"""
    whole = math.pi * 225 * 160
    for label, place in (("straight", None), ("in a thick block", Part.makeBox(60, 60, 160, V(-30, -30, 0)).cut(Part.makeCylinder(15, 160)))):
        for low, high in ((-1, 1), (1, 1), (1, -1)):
            model = Model("Inward")
            model.feature("Src", place or tube(160))
            result = model.run("CFD.EXTRACT_INTERNAL", walls=["Src"], caps=[
                {"centre": [mm(0), mm(0), mm(0)], "normal": [0, 0, low], "radius": mm(15)},
                {"centre": [mm(0), mm(0), mm(160)], "normal": [0, 0, high], "radius": mm(15)}])
            turned = [n for n, wrong in ((1, low > 0), (2, high < 0)) if wrong]
            said = [n for n in (1, 2) if any("cap %d pointed into the body" % n in w for w in result.warnings)]
            volume = fluids(model)[0].Shape.Volume if fluids(model) else 0
            check("%s %s, normals %+d %+d: the whole bore" % ("F-11-10" if turned else "control:", label, low, high),
                  abs(volume - whole) < 1, (round(volume), str(result.message)[:200]))
            check("%s %s, normals %+d %+d: says which cap was turned" % ("F-11-10" if turned else "control:", label, low, high),
                  said == turned, result.warnings)
            model.close()
    model = Model("Midway")
    model.feature("Src", tube(160))
    result = model.run("CFD.EXTRACT_INTERNAL", walls=["Src"], caps=[
        {"centre": [mm(0), mm(0), mm(0)], "normal": [0, 0, -1], "radius": mm(15)},
        {"centre": [mm(0), mm(0), mm(80)], "normal": [0, 0, 1], "radius": mm(15)}])
    volume = fluids(model)[0].Shape.Volume if fluids(model) else 0
    check("control: a cap put midway into the bore stays as it was given", abs(volume - whole / 2) < 1
          and not any("pointed into" in w for w in result.warnings), (round(volume), result.warnings))
    model.close()


def refinement_box():
    """F-25-6 a refinement box as large as the body"""
    after = {}
    for with_box in (False, True):
        model = Model("Box")
        model.feature("Duct", Part.makeBox(100, 50, 40))
        results = [model.run("SEM.SURFACE.CREATE", name="inlet", role="inlet", members=["Duct.Face1"])]
        if with_box:
            results.append(model.run("CFD.REFINEMENT_VOLUME", around=["Duct"], level=3, name="Wake"))
        results.append(model.run("SEM.SURFACE.CREATE", name="wall", role="wall", members=["Duct.Face2"]))
        check("%s need no review" % ("F-25-6 the names beside the box" if with_box else "control: names without a box"),
              all(r.succeeded and not r.needs_review for r in results), [r.status.value for r in results])
        for name in ("Duct", "Pull"):  # a tool that makes a new body, and one on top of it
            result = model.run("DIRECT.PULL.PLANAR", base=name, distance=mm(10), faces=[
                i for i, f in enumerate(model.doc.getObject(name).Shape.Faces, 1) if f.CenterOfMass.y > 49])
            after.setdefault(name, []).append((result.status.value, str(result.message), {
                r.display_name: [str(m).partition("#")[2] for m in model.table.membership(r.sem_id, model.graph.head).members]
                for r in model.table.regions.values()}))
        model.close()
    for name, (without, beside) in after.items():
        check("F-25-6 a Pull of %s gives the names the same places with the box as without" % name, without == beside,
              (without, beside))


if is_main(__name__):
    watchdog(280)
    raise SystemExit(finish(again, extended, other_bore, two_tubes, built_on, inward, refinement_box))
