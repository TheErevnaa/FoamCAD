# SPDX-License-Identifier: LGPL-2.1-or-later
"""A7 FT-16 CAD.MEASURE / QUERY.GEOMETRY_PROPERTIES: deltas, min/max, projection, section, mass (headless).

Run:  foamcadcmd Test/a7_measure_check.py
"""
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import FoamApp  # noqa: E402
from a7_env import Env, V, check, close, deg, finish, mm  # noqa: E402
from foamcad.facade.envelope import Quantity  # noqa: E402


def payload(env, r):
    return r.artifacts[0].payload


print("[1] two entities: closest deltas, min/max distance, projection")
env = Env("A7Measure")
env.box("A", 10, 10, 10)
env.box("B", 10, 10, 10, at=(30, 5, 0))
r = env.run("CAD.MEASURE", entities=["A", "B"])
if check(r.succeeded, "measuring two boxes succeeds: " + r.message[:80]):
    p = payload(env, r)
    check(close(p["min_distance_mm"], 20, 1e-9), f"min distance {p['min_distance_mm']} == 20")
    check(close(p["closest_delta_mm"][0], 20, 1e-9) and abs(p["closest_delta_mm"][1]) < 1e-9 and abs(p["closest_delta_mm"][2]) < 1e-9,
          f"closest-point XYZ deltas {p['closest_delta_mm']}")
    want = math.sqrt(40 ** 2 + 15 ** 2 + 10 ** 2)
    check(close(p["max_distance_mm"], want, 1e-9) and p["max_distance_kind"] == "exact",
          f"max distance {p['max_distance_mm']:.4f} == {want:.4f} (exact: straight edges only)")
    check("projected" not in p, "no projection unless asked")
env.box("C", 10, 10, 10, at=(30, 0, 12))
r = env.run("CAD.MEASURE", entities=["A", "C"], project_on="XY")
if check(r.succeeded, "projecting on XY succeeds: " + r.message[:80]):
    pr = payload(env, r)["projected"]
    check(close(pr["distance_mm"], 20, 1e-6), f"projected distance {pr['distance_mm']} == 20 (the 2 mm height gap drops out)")
    check(close(pr["normal_offset_mm"], 2, 1e-6), f"offset along the plane normal {pr['normal_offset_mm']} == 2")
r = env.run("CAD.MEASURE", entities=["A", "C"], project_on="C.Face1")
check(r.succeeded and "projected" in payload(env, r), "projecting on a planar face reference works: " + r.message[:60])
r = env.run("CAD.MEASURE", entities=["A", "C"], project_on=[mm(0), mm(0), mm(0)], quiet=True)
check(not r.succeeded, "a zero normal is refused: " + r.message[:80])
env.run("CAD.PRIMITIVE.CREATE", kind="cylinder", name="Cyl", radius=mm(5), height=mm(10), position=(mm(40), mm(0), mm(0)))
r = env.run("CAD.MEASURE", entities=["A", "Cyl"])
if check(r.succeeded, "a box and a cylinder measure: " + r.message[:60]):
    pc = payload(env, r)
    # BUG-873: refined, not sampled. Farthest pair: box corner (0, 10, 0|10) to the cylinder's far rim.
    want = max(math.dist(c, (40 + 5 * math.cos(t), 5 * math.sin(t), z))
               for c in ((0, y, h) for y in (0, 10) for h in (0, 10)) for z in (0, 10)
               for t in (2 * math.pi * k / 100000 for k in range(100000)))
    check(pc["max_distance_kind"] == "refined" and close(pc["max_distance_mm"], want, 1e-8),
          f"curved geometry: max distance refined {pc['max_distance_mm']:.9f} == {want:.9f} (dense reference)")
env.run("CAD.PRIMITIVE.CREATE", kind="sphere", name="Ball", radius=mm(7), position=(mm(-30), mm(4), mm(2)))
r = env.run("CAD.MEASURE", entities=["A", "Ball"])
if check(r.succeeded, "a box and a sphere measure (BUG-1160: no 'undefined curve type'): " + r.message[:60]):
    pb = payload(env, r)
    want = max(math.dist(c, (-30, 4, 2)) for c in ((x, y, z) for x in (0, 10) for y in (0, 10) for z in (0, 10))) + 7
    check(close(pb["max_distance_mm"], want, 1e-8),
          f"box to sphere max distance {pb['max_distance_mm']:.9f} == farthest corner + r = {want:.9f}")

print("[2] mass override")
env = Env("A7MeasureMass")
env.box("Block", 10, 10, 10)
r = env.run("CAD.MEASURE", target="Block", mass=Quantity(2.5, "kg"))
if check(r.succeeded, "a mass of 2.5 kg succeeds: " + r.message[:80]):
    p = payload(env, r)
    check(close(p["mass_kg"], 2.5, 1e-9), f"mass {p['mass_kg']} == 2.5")
    check(close(p["inertia_kg_mm2"][0][0], 2.5 * 200 / 12, 1e-6), f"Ixx {p['inertia_kg_mm2'][0][0]:.4f} == m(a2+a2)/12")
    check(close(p["density_kg_m3"], 2.5 / 1e-6, 1e-9), "the implied density is reported (2500000 kg/m3 for 1000 mm3)")
r = env.run("CAD.MEASURE", target="Block", mass="500 g", density="7.85 g/cm3")
check(r.succeeded and close(payload(env, r)["mass_kg"], 0.5, 1e-9), "mass overrides a given density")
r = env.run("CAD.MEASURE", target="Block", mass=-1, quiet=True)
check(not r.succeeded and "positive" in r.message, "a non-positive mass is refused: " + r.message[:80])
r = env.run("CAD.MEASURE", target="Block", mass="2 stone", quiet=True)
check(not r.succeeded and "unit" in r.message, "an unknown mass unit is refused: " + r.message[:80])

print("[3] section properties")
env = Env("A7MeasureSection")
env.box("Slab", 20, 30, 40)
r = env.run("CAD.MEASURE", target="Slab", section_plane="XY", section_offset=mm(10))
if check(r.succeeded, "an XY section succeeds: " + r.message[:80]):
    s = payload(env, r)["section"]
    check(close(s["area_mm2"], 600, 1e-9) and close(s["perimeter_mm"], 100, 1e-9), f"area {s['area_mm2']} / perimeter {s['perimeter_mm']}")
    check(all(close(a, b, 1e-6) for a, b in zip(s["centroid_mm"], (10, 15, 10))), f"centroid {s['centroid_mm']}")
    check(close(s["i_u_mm4"], 20 * 30 ** 3 / 12, 1e-6) and close(s["i_v_mm4"], 30 * 20 ** 3 / 12, 1e-6),
          f"i_u {s['i_u_mm4']:.1f} == 45000, i_v {s['i_v_mm4']:.1f} == 20000")
    check(close(s["polar_j_mm4"], 65000, 1e-6) and abs(s["i_uv_mm4"]) < 1e-6, f"J {s['polar_j_mm4']:.1f}, product {s['i_uv_mm4']:.3g}")
r = env.run("CAD.MEASURE", target="Slab", section_plane="YZ", section_offset=mm(5))
check(r.succeeded and close(payload(env, r)["section"]["area_mm2"], 1200, 1e-9), "a YZ section is 30 x 40 = 1200")
r = env.run("CAD.MEASURE", target="Slab", section_plane="XY", section_offset=mm(100), quiet=True)
check(not r.succeeded and "misses the part" in r.message, "a plane that misses the part is refused: " + r.message[:90])
env.run("CAD.PRIMITIVE.CREATE", kind="cylinder", name="Bore", radius=mm(5), height=mm(40), position=(mm(10), mm(15), mm(0)))
env.run("CAD.BOOLEAN.CUT", base="Slab", tool="Bore", name="Holed")
r = env.run("CAD.MEASURE", target="Holed", section_plane="XY", section_offset=mm(20))
if check(r.succeeded, "a section through a bore succeeds: " + r.message[:80]):
    s = payload(env, r)["section"]
    check(close(s["area_mm2"], 600 - 25 * math.pi, 1e-6), f"area {s['area_mm2']:.3f} == 600 - 25 pi")
    check(close(s["i_u_mm4"], 45000 - math.pi * 5 ** 4 / 4, 1e-4), f"i_u {s['i_u_mm4']:.2f} drops by the hole's pi r4/4")
    check(close(s["perimeter_mm"], 100 + 10 * math.pi, 1e-6), "the hole's circumference adds to the perimeter")
top = next(i for i, f in enumerate(env.doc.Slab.Shape.Faces, 1) if abs(f.normalAt(0, 0).z - 1) < 1e-9)
r = env.run("CAD.MEASURE", target="Slab", section_plane=f"Slab.Face{top}", section_offset=mm(-10))
check(r.succeeded and close(payload(env, r)["section"]["area_mm2"], 600, 1e-9), "a face-defined plane offset 10 mm into the part: " + r.message[:60])

print("[4] QUERY.GEOMETRY_PROPERTIES")
from foamcad.query.read_models import ReadModels  # noqa: E402

models = ReadModels(env.doc, env.graph)
res = models.geometry_properties("Slab", mass="2 kg", section_plane="XZ", section_offset=mm(15))
check(close(res["mass_properties"]["mass_kg"], 2.0, 1e-9) and res["mass_properties"]["mass_override_kg"] == 2.0,
      "the query carries the mass override")
check(close(res["section"]["area_mm2"], 800, 1e-9), f"and the XZ section ({res['section']['area_mm2']} == 20 x 40)")

finish("A7 MEASURE CHECK")
