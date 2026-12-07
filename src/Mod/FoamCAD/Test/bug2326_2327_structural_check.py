# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2326 / BUG-2327 native check (FoamCADCmd), the FoamScan structural handoff in small: a Part::Cut body,
one candidate region, then SEM.SURFACE.CREATE remainder_of=[Body] takes every other face (no empty region),
and QUERY.GEOMETRY_PROPERTIES returns the centre of mass of the Cut (a Compound) that CAD.MEASURE gives.
Run:  FoamCADCmd Test/bug2326_2327_structural_check.py
"""
import FoamApp
from _bugfix_env import Env, check, finish, mm  # noqa: E402,I001

env = Env("bug2326_2327")
check(env.run("PARAM.REGISTER", name="Thickness", value=mm(8.0), minimum=mm(1.0)).succeeded, "register Thickness")
check(env.run("CAD.PRIMITIVE.CREATE", kind="box", name="Block", length=mm(40), width=mm(30), height=mm(8)).succeeded,
      "box")
check(env.run("CAD.PRIMITIVE.CREATE", kind="cylinder", name="Pin", radius=mm(3), height=mm(40)).succeeded, "pin")
env.obj("Pin").Placement.Base = FoamApp.Vector(10, 15, -10)
body = env.doc.addObject("Part::Cut", "Body")
body.Base, body.Tool = env.obj("Block"), env.obj("Pin")
env.doc.recompute()
check(env.run("PARAM.BIND.PROPERTY", parameter="thickness", object="Block", property="Height").succeeded, "bind Height")
shape = env.obj("Body").Shape
faces = len(shape.Faces)
print(f"  Body: {shape.ShapeType}, {faces} faces", flush=True)
base = [f"Body.Face{i}" for i, f in enumerate(shape.Faces, 1) if abs(f.CenterOfMass.z) < 1e-6]
check(len(base) == 1, f"one base face {base}")

# BUG-2326
check(env.run("SEM.SURFACE.CREATE", name="Support base", role="analysis_group", members=base).succeeded, "base region")
r = env.run("SEM.SURFACE.CREATE", name="Body surface", role="external_boundary", remainder_of=["Body"])
check(r.succeeded, f"remainder region: {r.message}")
payload = next((a.payload for a in r.artifacts if a.kind == "semantic_region"), {})
check(len(payload.get("members", [])) == faces - 1, f"remainder region has {len(payload.get('members', []))} members "
      f"(expected {faces - 1})")
check(not any(f.finding_id == "NAME.EMPTY_REGION" for f in r.findings), "no NAME.EMPTY_REGION finding")
check(not set(base) & {m.split("#")[-1] for m in payload.get("members", [])}, "the base face is not in it")
# the next geometry edit keeps the partition (the rule re-derives, same face count)
r = env.run("PARAM.SET", parameter="Thickness", value=mm(10.0), rebuild=True)
check(r.succeeded, f"thickness 8 -> 10: {r.message}")
rest = next(x for x in env.regions.regions.values() if x.display_name == "Body surface")
count = env.regions.membership(rest.sem_id, env.graph.head).member_count
check(count == faces - 1, f"after the edit the remainder region still has {count} members")

# BUG-2327
from foamcad.query.read_models import ReadModels  # noqa: E402

props = ReadModels(env.doc, env.graph).geometry_properties("Body", density=7850)
centre = props["shape"]["center_of_mass"]
check(centre is not None, f"QUERY.GEOMETRY_PROPERTIES center_of_mass of a {shape.ShapeType}: {centre}")
measure = env.run("CAD.MEASURE", target="Body")
expected = next((a.payload for a in measure.artifacts if a.kind == "measurement"), {}).get("center_of_mass_mm")
check(centre is not None and expected is not None and max(abs(a - b) for a, b in zip(centre, expected)) < 1e-6,
      f"it equals CAD.MEASURE's {expected}")
finish("BUG2326_2327")
