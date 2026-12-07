# SPDX-License-Identifier: LGPL-2.1-or-later
"""CF-8 certification: PUB.CFD_GEOMETRY writes a per-region geometry set whose
areas match closed forms.

Fixture A, a 100 x 40 x 20 mm box duct (inlet x=0, outlet x=100, four walls):
  inlet = outlet = 40 * 20 = 800 mm2, walls = 2*(100*40) + 2*(100*20) = 12000 mm2.
Fixture B, a cylinder R = 10 mm, H = 50 mm (Part::Cylinder: Face1 lateral, Face2 top,
  Face3 bottom): ends = pi * 100 = 314.159 mm2, wall = 2 * pi * 10 * 50 = 3141.593 mm2.

The files are re-read here with an independent STL parser (ASCII and binary), so the
area of the *exported triangles* is measured from disk, not taken from the manifest.

Judged by [PASS]/[FAIL] lines. Run:  foamcadcmd src/Mod/FoamCAD/Test/cfd_geometry_check.py
"""

from __future__ import annotations

import json
import math
import os
import struct
import sys
import tempfile
from pathlib import Path

_HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_HERE))

import FoamApp  # noqa: E402
import Part  # noqa: E402

from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, LifecycleState, Source  # noqa: E402
from foamcad.facade.envelope import Quantity  # noqa: E402
from foamcad.naming import register_all as register_naming  # noqa: E402
from foamcad.publish import register_all as register_publish  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

_failures: list[str] = []
_counter = [0]


def check(condition, description):
    print(f"  [{'PASS' if condition else 'FAIL'}] {description}")
    if not condition:
        _failures.append(description)
    return condition


def close(a, b, rel=1e-9, absolute=1e-9):
    return abs(a - b) <= max(absolute, rel * abs(b))


def _tri_area(t):
    (ax, ay, az), (bx, by, bz), (cx, cy, cz) = t
    u, v = (bx - ax, by - ay, bz - az), (cx - ax, cy - ay, cz - az)
    c = (u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0])
    return 0.5 * math.sqrt(sum(x * x for x in c))


def read_ascii(path):
    out, name, verts = {}, None, []
    for line in Path(path).read_text(encoding="ascii").splitlines():
        w = line.split()
        if w[:1] == ["solid"]:
            name = w[1]
            out[name] = []
        elif w[:1] == ["vertex"]:
            verts.append(tuple(float(x) for x in w[1:4]))
            if len(verts) == 3:
                out[name].append(tuple(verts))
                verts = []
    return out


def read_binary(path):
    data = Path(path).read_bytes()
    count = struct.unpack_from("<I", data, 80)[0]
    tris, groups = [], []
    for i in range(count):
        v = struct.unpack_from("<12fH", data, 84 + 50 * i)
        tris.append(((v[3], v[4], v[5]), (v[6], v[7], v[8]), (v[9], v[10], v[11])))
        groups.append(v[12])
    return count, len(data), tris, groups


def build(kind, regions):
    """A fresh doc with a named partition; returns (doc, obj, run)."""
    _counter[0] += 1
    doc = FoamApp.newDocument(f"cfdgeo_{_counter[0]}")
    if kind == "box":
        obj = doc.addObject("Part::Box", "Duct")
        obj.Length, obj.Width, obj.Height = 100.0, 40.0, 20.0
    elif kind == "sph":
        obj = doc.addObject("Part::Sphere", "Ball")
        obj.Radius = 10.0
    elif kind == "cyl":
        obj = doc.addObject("Part::Cylinder", "Tube")
        obj.Radius, obj.Height = 10.0, 50.0
    else:  # "open": the box minus its Face6 -- a shell that does not close
        box = Part.makeBox(100.0, 40.0, 20.0)
        obj = doc.addObject("Part::Feature", "Duct")
        obj.Shape = Part.Shell(box.Faces[:5])
    doc.recompute()
    graph = RevisionGraph(root_actor="user")
    facade = Facade(graph=graph, regions=RegionTable(), capabilities=CapabilityRegistry.from_csv(),
                    journal=OperationJournal(), document=doc)
    register_naming(facade)
    register_publish(facade)

    def run(cid, **params):
        _counter[0] += 1
        return facade.execute(Command(command_id=cid, actor=Actor.USER, source=Source.GUI,
                                      expected_revision=graph.head,
                                      idempotency_key=f"cfdgeo-{_counter[0]}", params=params))

    for name, role, indices in regions:
        r = run("SEM.SURFACE.CREATE", name=name, role=role,
                members=[f"{obj.Name}.Face{i}" for i in indices])
        check(r.succeeded, f"fixture: surface {name} named")
    if kind != "open":
        r = run("SEM.VOLUME.CREATE", name="Air", role="fluid_volume", members=[obj.Name])
        check(r.succeeded, "fixture: fluid volume named")
    return doc, obj, run


BOX = [("Inlet", "inlet", [1]), ("Outlet", "outlet", [2]), ("Walls", "wall", [3, 4, 5, 6])]
CYL = [("Walls", "wall", [1]), ("Inlet", "inlet", [3]), ("Outlet", "outlet", [2])]


def artifact(result):
    return next((a for a in result.artifacts if a.kind == "cfd_geometry"), None)


def box_openfoam():
    print("\n[1] box duct, openfoam_snappy preset (ASCII, metres)")
    _doc, _obj, run = build("box", BOX)
    out = Path(tempfile.mkdtemp(prefix="foamcad_cfdgeo_"))
    r = run("PUB.CFD_GEOMETRY", output_dir=str(out), preset="openfoam_snappy")
    check(r.status is LifecycleState.COMMITTED, f"committed ({r.status}) {getattr(r, 'message', '')}")
    art = artifact(r)
    if not check(art is not None, "cfd_geometry artifact present"):
        return
    tri = out / "constant" / "triSurface"
    check(sorted(p.name for p in tri.iterdir()) == ["geometry.stl", "inlet.stl", "outlet.stl", "walls.stl"],
          "constant/triSurface holds inlet, outlet, walls and the combined geometry.stl")
    check(not list(out.rglob("*.part")), "no staging files left behind")
    manifest = json.loads((out / "cfd_geometry.json").read_text(encoding="utf-8"))
    regions = manifest["regions"]
    check(manifest["units"] == "m" and manifest["format"] == "ascii", "manifest records m / ascii")
    expected = {"inlet": (800.0, 1, 2), "outlet": (800.0, 1, 2), "walls": (12000.0, 4, 8)}
    for name, (area, faces, tris) in expected.items():
        row = regions[name]
        check(row["file"] == f"constant/triSurface/{name}.stl", f"{name}: file {row['file']}")
        check(close(row["brep_area_mm2"], area, 1e-9), f"{name}: B-Rep area {row['brep_area_mm2']:.6f} = {area}")
        check(row["face_count"] == faces, f"{name}: {row['face_count']} face(s) = {faces}")
        check(row["triangle_count"] == tris, f"{name}: {row['triangle_count']} triangles = {tris}")
        check(row["area_check"] == "exact", f"{name}: planar faces checked exactly")
        solids = read_ascii(tri / f"{name}.stl")
        disk_m2 = sum(_tri_area(t) for t in solids[name])
        check(close(disk_m2 * 1e6, area, 1e-6), f"{name}: area read back from disk {disk_m2 * 1e6:.6f} mm2 = {area}")
        check(len(solids[name]) == tris, f"{name}: {len(solids[name])} triangles on disk")
    combined = read_ascii(tri / "geometry.stl")
    check(sorted(combined) == ["inlet", "outlet", "walls"], "combined file has one solid per region")
    check(close(sum(_tri_area(t) for ts in combined.values() for t in ts) * 1e6, 13600.0, 1e-6),
          "combined area = 13600 mm2 (the whole boundary)")
    xs = [v[0] for ts in combined.values() for t in ts for v in t]
    check(close(max(xs), 0.1, 1e-9), f"coordinates are in metres (max x {max(xs)})")
    check(manifest["combined"]["triangle_count"] == 12, "combined triangle count 12")
    check(len(manifest["bodies"][0]["hash"] or "") == 64, "source body hash recorded")
    check(manifest["revision"], "revision recorded")
    check(manifest["deviation_mm"] > 0, f"deviation recorded ({manifest['deviation_mm']} mm)")


def box_per_patch_binary_and_subset():
    print("\n[2] box duct, per_patch preset, binary, mm, subset of regions")
    _doc, _obj, run = build("box", BOX)
    out = Path(tempfile.mkdtemp(prefix="foamcad_cfdgeo_"))
    r = run("PUB.CFD_GEOMETRY", output_dir=str(out), preset="per_patch", format="binary", units="mm",
            regions=["inlet", "walls"], deviation_mm=Quantity(0.05, "mm"))
    check(r.status is LifecycleState.COMMITTED, f"committed ({r.status}) {getattr(r, 'message', '')}")
    art = artifact(r)
    if not art:
        return
    check(sorted(p.name for p in out.iterdir()) == ["cfd_geometry.json", "combined.stl", "inlet.stl", "walls.stl"],
          "flat folder: inlet, walls, combined, manifest (outlet left out)")
    count, size, tris, _g = read_binary(out / "inlet.stl")
    check(size == 84 + 50 * count, f"binary size {size} = 84 + 50 * {count}")
    check(close(sum(_tri_area(t) for t in tris), 800.0, 1e-5), "inlet area from disk = 800 mm2 (float32)")
    count, size, tris, groups = read_binary(out / "combined.stl")
    check(count == 10 and sorted(set(groups)) == [0, 1], "combined: 10 triangles carrying 2 patch indices")
    check(close(sum(_tri_area(t) for t in tris), 12800.0, 1e-5), "combined area = 12800 mm2")
    manifest = json.loads((out / "cfd_geometry.json").read_text(encoding="utf-8"))
    check(manifest["excluded_regions"] == ["outlet"], "manifest lists the excluded region")
    check(manifest["deviation_mm"] == 0.05, "stated deviation 0.05 mm recorded")


def cylinder_bounded_area():
    print("\n[3] cylinder duct: curved wall, area within the stated deviation")
    _doc, _obj, run = build("cyl", CYL)
    out = Path(tempfile.mkdtemp(prefix="foamcad_cfdgeo_"))
    deviation = 0.05
    r = run("PUB.CFD_GEOMETRY", output_dir=str(out), preset="per_patch", units="mm",
            deviation_mm=Quantity(deviation, "mm"))
    check(r.status is LifecycleState.COMMITTED, f"committed ({r.status}) {getattr(r, 'message', '')}")
    if not artifact(r):
        return
    manifest = json.loads((out / "cfd_geometry.json").read_text(encoding="utf-8"))
    wall_cf = 2 * math.pi * 10.0 * 50.0
    end_cf = math.pi * 100.0
    walls = manifest["regions"]["walls"]
    check(close(walls["brep_area_mm2"], wall_cf, 1e-9), f"walls B-Rep area {walls['brep_area_mm2']:.6f} = 2*pi*R*H")
    disk = sum(_tri_area(t) for t in read_ascii(out / "walls.stl")["walls"])
    deficit = wall_cf - disk
    bound = wall_cf * deviation / 10.0
    check(0.0 <= deficit <= bound, f"walls: exported area {disk:.6f} is {deficit:.6f} mm2 under the closed form, "
                                    f"within deviation/R bound {bound:.6f}")
    check(walls["area_check"] == "bounded" and close(walls["area_bound_mm2"], bound, 1e-9),
          "manifest states the bound and calls the check 'bounded'")
    check(close(walls["area_error_mm2"], wall_cf - walls["mesh_area_mm2"], 1e-9), "manifest error = B-Rep - mesh")
    for name in ("inlet", "outlet"):
        row = manifest["regions"][name]
        disk_end = sum(_tri_area(t) for t in read_ascii(out / f"{name}.stl")[name])
        check(close(row["brep_area_mm2"], end_cf, 1e-9), f"{name}: B-Rep area = pi*R2")
        bound = deviation * 2 * math.pi * 10.0
        check(0.0 <= end_cf - disk_end <= bound,
              f"{name}: disc area from disk {disk_end:.6f} is {end_cf - disk_end:.6f} mm2 under pi*R2, "
              f"within deviation * circumference = {bound:.6f}")
        check(row["area_check"] == "bounded", f"{name}: planar face with a circular edge is 'bounded', not 'exact'")


def sphere_bounded_area():
    print("\n[3b] sphere: curved face, area within deviation/R")
    _doc, _obj, run = build("sph", [("Shell", "wall", [1])])
    out = Path(tempfile.mkdtemp(prefix="foamcad_cfdgeo_"))
    deviation = 0.05
    r = run("PUB.CFD_GEOMETRY", output_dir=str(out), preset="per_patch", units="mm",
            deviation_mm=Quantity(deviation, "mm"))
    check(r.status is LifecycleState.COMMITTED, f"committed ({r.status}) {getattr(r, 'message', '')}")
    if not artifact(r):
        return
    closed = 4 * math.pi * 100.0
    manifest = json.loads((out / "cfd_geometry.json").read_text(encoding="utf-8"))
    row = manifest["regions"]["shell"]
    check(close(row["brep_area_mm2"], closed, 1e-9), f"sphere B-Rep area {row['brep_area_mm2']:.6f} = 4*pi*R2")
    disk = sum(_tri_area(t) for t in read_ascii(out / "shell.stl")["shell"])
    check(0.0 <= closed - disk <= closed * deviation / 10.0,
          f"exported area {disk:.6f} is {closed - disk:.6f} mm2 under 4*pi*R2, within deviation/R bound "
          f"{closed * deviation / 10.0:.6f}")


def refusals():
    print("\n[4] refusals are located and write nothing")
    _doc, _obj, run = build("box", [("Inlet", "inlet", [1]), ("Walls", "wall", [3, 4, 5, 6])])
    out = Path(tempfile.mkdtemp(prefix="foamcad_cfdgeo_"))
    r = run("PUB.CFD_GEOMETRY", output_dir=str(out))
    check(r.status is not LifecycleState.COMMITTED, "unnamed face: refused")
    check("Duct.Face2" in str(getattr(r, "message", "")), f"unnamed face located: {getattr(r, 'message', '')[:160]}")
    check(not any(out.iterdir()), "unnamed face: nothing written")

    _doc, _obj, run = build("open", [("Inlet", "inlet", [1]), ("Walls", "wall", [2, 3, 4, 5])])
    out = Path(tempfile.mkdtemp(prefix="foamcad_cfdgeo_"))
    r = run("PUB.CFD_GEOMETRY", output_dir=str(out))
    check(r.status is not LifecycleState.COMMITTED, "open shell: refused")
    check("Duct" in str(getattr(r, "message", "")) and "open shell" in str(getattr(r, "message", "")),
          f"open shell located: {getattr(r, 'message', '')[:160]}")
    check(not any(out.iterdir()), "open shell: nothing written")

    _doc, _obj, run = build("box", BOX)
    out = Path(tempfile.mkdtemp(prefix="foamcad_cfdgeo_"))
    r = run("PUB.CFD_GEOMETRY", output_dir=str(out), regions=["nozzle"])
    check(r.status is not LifecycleState.COMMITTED and "available" in str(getattr(r, "message", "")),
          "unknown region: refused, lists the available names")
    check(not any(out.iterdir()), "unknown region: nothing written")


def main() -> int:
    print("=" * 72)
    print("FoamCAD CFD geometry set (CF-8) certification")
    print("=" * 72)
    for step in (box_openfoam, box_per_patch_binary_and_subset, cylinder_bounded_area, sphere_bounded_area, refusals):
        try:
            step()
        except Exception as exc:  # noqa: BLE001 - reported, never fatal
            import traceback  # noqa: PLC0415

            traceback.print_exc()
            check(False, f"{step.__name__}: aborted with {type(exc).__name__}: {exc}")
    print("\n" + "=" * 72)
    if _failures:
        print(f"CFD GEOMETRY CHECK: FAILED ({len(_failures)} checks)")
        for f in _failures:
            print(f"  - {f}")
        return 1
    print("CFD GEOMETRY CHECK: ALL CHECKS PASSED")
    return 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    sys.exit(main())
