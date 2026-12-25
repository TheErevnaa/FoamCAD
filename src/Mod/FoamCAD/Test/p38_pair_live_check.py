# SPDX-License-Identifier: LGPL-2.1-or-later
"""The hand-over, Validate and the check of a pair see where the faces are now (PLAN-038).

- F-11-11: a checked pair whose body was moved or resized is no longer "passed", for region interfaces and periodic
  sides; a cyclic pair hands over the shift of today.
- F-11-4: two equal bodies in two moved parts can be named one after the other without a review.
Run: Distribution/run_checks.py --filter p38_pair_live_check
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from p38_l25_env import Model, V, check, finish, handoff, is_main, mm, payloads, watchdog  # noqa: E402

import FoamApp  # noqa: E402
import Part  # noqa: E402


def pair_of(kind):
    model = Model("Pair")
    cyclic = kind == "cyclic"
    for name, x in (("A", 0), ("B", 250 if cyclic else 50)):
        box = model.doc.addObject("Part::Box", name)
        box.Length = box.Width = box.Height = 50
        box.Placement.Base = V(x, 0, 0)
        model.doc.recompute()
        at = 50 if not cyclic else 0 if name == "A" else 300

        def on(centre, _face, at=at):
            return abs(centre.x - at) < 1e-6

        model.must("SEM.SURFACE.CREATE", name="side_" + name.lower(),
                   role="periodic_side" if cyclic else "interface_side", members=model.faces(name, on))
        model.must("SEM.SURFACE.CREATE", name="wall_" + name.lower(), role="wall",
                   members=model.faces(name, lambda c, f, on=on: not on(c, f)))
        model.must("SEM.VOLUME.CREATE", name="vol_" + name.lower(), role="fluid_volume", members=[name])
    model.must("SEM.INTERFACE.CREATE", name="mid", side_a=model.region("side_a"), side_b=model.region("side_b"), kind=kind)
    model.must("SEM.INTERFACE.CHECK", pair=model.region("mid"))
    return model


def moved(model):
    box = model.doc.B
    box.Placement = FoamApp.Placement(box.Placement.Base + V(5, 0, 0), FoamApp.Rotation())


CHANGES = {
    "control: nothing changed": None,
    "F-11-11 placed 5 mm further": moved,
    "F-11-11 Move Body by 5 mm": lambda m: m.must("DIRECT.MOVE.BODY", base="B", position=[mm(0), mm(5), mm(0)]),
    "F-11-11 width 50 to 60": lambda m: setattr(m.doc.B, "Width", 60),
}


def pairs():
    """F-11-11 a pair after a move or a resize of one body"""
    for kind in ("regionInterface", "cyclic"):
        for name, change in CHANGES.items():
            label = "%s, %s" % (name, kind)
            model = pair_of(kind)
            if change:
                change(model)
                model.doc.recompute()
            _result, data = handoff(model)
            row = next((p for key in data if key.lower().endswith("pairs") for p in data[key]), {})
            status = (row.get("check") or {}).get("status")
            codes = [f["code"] for f in data.get("validation", {}).get("findings", ())]
            told = status != "passed" or any("PAIR" in code for code in codes)
            check(label + ": the section", told == bool(change), "check %s, findings %s" % (status, codes))
            named = "PAIR_CHECK_STALE" in payloads(model.run("PUB.VALIDATE_PACKAGE"))
            check(label + ": Validate", named == bool(change), "names it: %s" % named)
            result = model.run("SEM.INTERFACE.CHECK", pair=model.region("mid"))
            got = [a.payload["results"][0] for a in result.artifacts if a.kind == "interface_checks"]
            if kind == "regionInterface":
                check(label + ": the check itself", bool(got) and (got[0]["status"] == "passed") == (not change),
                      got and (got[0]["status"], got[0].get("maxDeviation")))
            else:
                shift = str((row.get("transform") or {}).get("separationVector"))
                want = {"F-11-11 placed 5 mm further": "0.305", "F-11-11 Move Body by 5 mm": "0.005"}.get(name)
                check(label + ": the shift handed over is today's or named", want is None or want in shift or told, shift)
            model.close()


def twins():
    """F-11-4 equal bodies in two moved parts"""
    for label, in_parts, distance in (("control: placed directly", False, 300), ("F-11-4 in two moved parts", True, 300),
                                      ("F-11-4 in two parts at one place", True, 0)):
        model = Model("Twins")
        for name, x in (("A", 0), ("B", distance)):
            body = model.feature(name, Part.makeBox(50, 50, 50, V(0 if in_parts else x, 0, 0)))
            if in_parts:
                part = model.doc.addObject("App::Part", "P" + name)
                part.addObject(body)
                part.Placement.Base = V(x, 0, 0)
        model.doc.recompute()
        results = []
        for name in "AB":
            results.append(model.run("SEM.SURFACE.CREATE", name="skin_" + name.lower(), role="wall", members=model.faces(name)))
            results.append(model.run("SEM.VOLUME.CREATE", name="vol_" + name.lower(), role="solid_volume", members=[name]))
        check(label + ": all four names are committed", all(r.succeeded for r in results), [r.status.value for r in results])
        model.doc.B.Shape = Part.makeBox(50, 50, 60, V(distance if not in_parts else 0, 0, 0))
        model.doc.recompute()
        result = model.run("SEM.VALIDATE")
        check(label + ": and after B grew", result.succeeded, str(result.message)[:200])
        model.close()


if is_main(__name__):
    watchdog(170)
    raise SystemExit(finish(pairs, twins))
