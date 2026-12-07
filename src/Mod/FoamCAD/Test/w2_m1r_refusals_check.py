# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-015 N9-M1R: refusals are typed and located.

BUG-1461: a refusal that tells the caller what is wrong with the input it was given carries
error_code INVALID_INPUT, not an empty code. A refusal that is the kernel's own (OCCT could not build the
blend) keeps a non-input code.
BUG-1462: a plain CAD.FILLET kernel refusal names the failing edges in its message AND returns them as a
`rollback_diagnostics` finding (kind `blend_failed_edges`) so the GUI can select them.

Native (FoamCADCmd), API route: facade commands.  Run: run.sh N9-M1R checks w2_m1r_refusals <out>
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from a7_env import Env, V, check, finish, mm  # noqa: E402

import FoamApp  # noqa: E402
import Part  # noqa: E402

INVALID_INPUT = "INVALID_INPUT"
_n = [0]


def fresh(label):
    _n[0] += 1
    env = Env(f"M1RRef{_n[0]}")
    obj = env.doc.addObject("Part::Feature", "Block")
    obj.Shape = Part.makeBox(40, 40, 20)
    env.doc.recompute()
    return env


def refusal(env, command, label, expect_input, **params):
    before = sorted(o.Name for o in env.doc.Objects)
    r = env.run(command, quiet=True, **params)
    code = getattr(r, "error_code", None)
    check(not r.succeeded, f"{label}: refused ({(r.message or '')[:90]})")
    check(sorted(o.Name for o in env.doc.Objects) == before, f"{label}: model unchanged")
    if expect_input:
        check(code == INVALID_INPUT, f"{label}: error_code is INVALID_INPUT (got {code!r})")
    else:
        check(code != INVALID_INPUT, f"{label}: a kernel refusal is not typed as the caller's input (got {code!r})")
    return r


print("[1] BUG-1461: input refusals carry INVALID_INPUT")
env = fresh("a")
refusal(env, "CAD.FILLET", "fillet with no edges", True, base="Block", edges=[], radius=mm(2))
refusal(env, "CAD.FILLET", "full round whose sides do not touch the face", True,
        base="Block", full_round={"face": 1, "sides": [1, 2]})
refusal(env, "CAD.FILLET.VARIABLE", "variable fillet, stations out of order", True, base="Block", edges=[1],
        radius_start=mm(1), radius_end=mm(3),
        stations=[{"at": 0.7, "radius": mm(2)}, {"at": 0.3, "radius": mm(2)}])
refusal(env, "DIRECT.FILL.ROUND", "fill round on a planar face", True, base="Block", seed=1, intent="tangent_chain")
cone = env.doc.addObject("Part::Cone", "Cone")
cone.Radius1, cone.Radius2, cone.Height = 10, 0, 20
env.doc.recompute()
refusal(env, "CAD.FILLET", "fillet of a closed face's seam edge", True,
        base="Cone", edges=list(range(1, len(cone.Shape.Edges) + 1)), radius=mm(1))
env2 = Env("M1RRefSurf")
for name, (a, b) in {"E1": ((0, 0, 0), (10, 0, 0)), "E2": ((10, 0, 0), (10, 10, 0)),
                     "E3": ((10, 10, 0), (0, 10, 0)), "E4": ((0, 10, 0), (0, 0, 0))}.items():
    f = env2.doc.addObject("Part::Feature", name)
    f.Shape = Part.makeLine(V(*a), V(*b))
env2.doc.recompute()
refusal(env2, "CAD.SURFACE.FILL", "surface fill on an open chain", True, method="filling", name="F",
        boundaries=["E1.Edge1", "E2.Edge1", "E3.Edge1"])
refusal(env, "CAD.FILLET", "radius 1000 (OCCT cannot build it)", False, base="Block", edges=[1], radius=mm(1000))

print("[2] BUG-1462: a plain Fillet refusal names the failing edges")


def finding(result):
    for art in result.artifacts or ():
        if art.kind == "rollback_diagnostics":
            for item in art.payload.get("findings", ()):
                if item.get("kind") == "blend_failed_edges":
                    return item
    return None


env = fresh("b")
r = env.run("CAD.FILLET", quiet=True, base="Block", edges=[1, 2], radius=mm(1000))
check(not r.succeeded, "radius 1000 on Edge1+Edge2 is refused")
check("Edge1" in r.message and "Edge2" in r.message, f"message names Edge1 and Edge2 ({r.message[-230:]!r})")
item = finding(r)
check(item is not None, "a blend_failed_edges finding is returned")
if item:
    check(set(item["edges"]) <= {"Edge1", "Edge2"} and item["edges"], f"finding lists the failing edges ({item['edges']})")
    check(item["object"] == "Block" and item.get("scope") in ("alone", "pairs", "selection"),
          f"finding names the object and the scope ({item.get('object')}, {item.get('scope')})")

env = fresh("c")
r = env.run("CAD.FILLET", quiet=True, base="Block", edges=list(range(1, 13)), radius=mm(10))
check(not r.succeeded, "radius 10 on all 12 edges of a 40x40x20 box is refused")
item = finding(r)
check(item is not None and item["edges"], "the 'only the full set fails' case still returns the edges")
if item:
    check(all(f"Edge{i}" in r.message for i in range(1, 13)) or "all 12" in r.message or "whole selection" in r.message,
          f"message names the edges, or says the whole selection ({r.message[-260:]!r})")

env = fresh("d")
r = env.run("CAD.FILLET", quiet=True, base="Block", edges=[1], radius=mm(2))
check(r.succeeded, "control: a feasible fillet commits")

for e in list(FoamApp.listDocuments().values()):
    FoamApp.closeDocument(e.Name)
finish("W2 M1R REFUSALS CHECK")
