# SPDX-License-Identifier: LGPL-2.1-or-later
"""FoamMesh hand-off F9 runtime check (FoamCADCmd): a periodic 60-degree sector with a rotating zone.

Fixture: an annular-free 60-degree cylinder sector R = 100 mm, H = 50 mm about +Z, split into a rotor zone
(R = 40 mm, role rotating_volume) and the stator around it (fluid_volume). Surfaces: inlet (stator bottom), outlet
(stator top), shroud (R = 100 wall), rotor_hub (rotor top and bottom), per_a / per_b (the planar sides at 0 and 60
degrees, both bodies), stator_if / rotor_if (the R = 40 faces). Pairs: per_a/per_b cyclic (rotational 60 degrees,
sectorCount 6) and stator_if/rotor_if slidingInterface with the rotor as its zone.

Checks: PUB.FOAMMESH_SECTION dry run leaves nothing and validates against foammesh_schema.json; a written section
has a version-1 BREP without triangles or trailer whose face map covers every face, a STEP in metres whose face
names are the export names, one ASCII STL per surface in metres, sha256 per file, no FaceN token; the setup block
has the rotating part and no solver value; PUB.FOAMMESH_MEASURE returns mm and m; a save to .foamcad carries
FoamMesh/ inside the container, a second save without a change keeps the geometry, a changed byte is refused.

Judged by [PASS]/[FAIL] lines. Run:  FoamCADCmd src/Mod/FoamCAD/Test/foammesh_handoff_check.py
"""

from __future__ import annotations

import json
import math
import os
import shutil
import sys
import tempfile
from pathlib import Path

_HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_HERE))

import FoamApp  # noqa: E402
import Part  # noqa: E402

from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, LifecycleState, Source  # noqa: E402
from foamcad.naming import register_all as register_naming  # noqa: E402
from foamcad.publish import foammesh_container as container  # noqa: E402
from foamcad.publish import foammesh_handoff as fh  # noqa: E402
from foamcad.publish import register_all as register_publish  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

_failures: list[str] = []
_counter = [0]
R_OUT, R_ROT, H, ANGLE = 100.0, 40.0, 50.0, 60.0


def check(condition, description):
    print(f"  [{'PASS' if condition else 'FAIL'}] {description}")
    if not condition:
        _failures.append(description)
    return bool(condition)


def _classify(obj, rotor: bool) -> dict[str, list[int]]:
    """Face indices of *obj* by surface name, found by geometry (not by index)."""
    out: dict[str, list[int]] = {}
    side_b = (math.cos(math.radians(ANGLE)), math.sin(math.radians(ANGLE)))
    for index, face in enumerate(obj.Shape.Faces, start=1):
        c = face.CenterOfMass
        kind = type(face.Surface).__name__
        if kind == "Plane" and abs(c.z) < 1e-6:
            name = "rotor_hub" if rotor else "inlet"
        elif kind == "Plane" and abs(c.z - H) < 1e-6:
            name = "rotor_hub" if rotor else "outlet"
        elif kind == "Plane" and abs(c.y) < 1e-6:
            name = "per_a"
        elif kind == "Plane" and abs(c.x * side_b[1] - c.y * side_b[0]) < 1e-6:
            name = "per_b"
        elif kind == "Cylinder" and abs(face.Surface.Radius - R_OUT) < 1e-6:
            name = "shroud"
        elif kind == "Cylinder" and abs(face.Surface.Radius - R_ROT) < 1e-6:
            name = "rotor_if" if rotor else "stator_if"
        else:
            name = "unknown"
        out.setdefault(name, []).append(index)
    return out


def build():
    _counter[0] += 1
    doc = FoamApp.newDocument(f"fmh_b_{_counter[0]}")
    outer = Part.makeCylinder(R_OUT, H, FoamApp.Vector(0, 0, 0), FoamApp.Vector(0, 0, 1), ANGLE)
    rotor_shape = Part.makeCylinder(R_ROT, H, FoamApp.Vector(0, 0, 0), FoamApp.Vector(0, 0, 1), ANGLE)
    stator = doc.addObject("Part::Feature", "Stator")
    stator.Shape = outer.cut(rotor_shape).Solids[0]
    rotor = doc.addObject("Part::Feature", "Rotor")
    rotor.Shape = rotor_shape
    doc.recompute()
    table = RegionTable()
    graph = RevisionGraph(root_actor="user")
    caps = CapabilityRegistry.from_csv()
    facade = Facade(graph=graph, regions=table, capabilities=caps, journal=OperationJournal(), document=doc)
    register_naming(facade)
    bound = register_publish(facade)
    try:  # lane A's ops, when merged
        from foamcad import semantic  # noqa: PLC0415

        if hasattr(semantic, "register_all"):
            semantic.register_all(facade)
    except Exception:  # noqa: BLE001
        pass

    def run(cid, **params):
        _counter[0] += 1
        return facade.execute(Command(command_id=cid, actor=Actor.USER, source=Source.GUI,
                                      expected_revision=graph.head, idempotency_key=f"fmhb-{_counter[0]}",
                                      params=params))

    names: dict[str, list[str]] = {}
    for obj, is_rotor in ((stator, False), (rotor, True)):
        for name, indices in _classify(obj, is_rotor).items():
            names.setdefault(name, []).extend(f"{obj.Name}.Face{i}" for i in indices)
    check("unknown" not in names, f"fixture: every face classified ({sorted(names)})")
    roles = {"inlet": "inlet", "outlet": "outlet", "shroud": "wall", "rotor_hub": "wall", "per_a": "periodic_side",
             "per_b": "periodic_side", "stator_if": "interface_side", "rotor_if": "interface_side"}
    for name, role in roles.items():
        r = run("SEM.SURFACE.CREATE", name=name, role=role, members=names.get(name, []))
        check(r.succeeded, f"fixture: surface {name} named")
    check(run("SEM.VOLUME.CREATE", name="stator", role="fluid_volume", members=["Stator"]).succeeded,
          "fixture: stator volume")
    check(run("SEM.VOLUME.CREATE", name="rotor", role="rotating_volume", members=["Rotor"]).succeeded,
          "fixture: rotor volume")
    sid = {n: str(table.find_by_export_name(n).sem_id) for n in list(roles) + ["stator", "rotor"]}
    cyclic = {"name": "sector", "side_a": sid["per_a"], "side_b": sid["per_b"], "kind": "cyclic",
              "transform": {"type": "rotational", "rotationAxis": [0, 0, 1], "rotationCentre": [0, 0, 0],
                            "rotationAngleDegrees": ANGLE}, "match_tolerance": 0.01}
    sliding = {"name": "rotor_interface", "side_a": sid["stator_if"], "side_b": sid["rotor_if"],
               "kind": "slidingInterface", "zone": sid["rotor"]}
    for params in (cyclic, sliding):
        r = run("SEM.INTERFACE.CREATE", **params)
        if not r.succeeded:   # before lane A, transform/zone are not parameters
            r = run("SEM.INTERFACE.CREATE", **{k: v for k, v in params.items()
                                               if k in ("name", "side_a", "side_b", "kind")})
        check(r.succeeded, f"fixture: pair {params['name']} ({params['kind']})")
    if "SEM.INTERFACE.CHECK" in caps:   # lane A
        for name in ("sector", "rotor_interface"):
            run("SEM.INTERFACE.CHECK", pair=str(table.find_by_export_name(name).sem_id))
    return doc, facade, table, graph, run, bound, sid


def section_artifact(result):
    return next((a for a in result.artifacts if a.kind == "foammesh_section"), None)


def read_stl(path):
    solids, verts, tris, name = [], [], [], None
    for line in Path(path).read_text(encoding="ascii").splitlines():
        w = line.split()
        if w[:1] == ["solid"]:
            name = w[1]
            solids.append(name)
        elif w[:1] == ["vertex"]:
            verts.append(tuple(float(x) for x in w[1:4]))
            if len(verts) == 3:
                tris.append(tuple(verts))
                verts = []
    return solids, tris


def main() -> int:
    doc, facade, table, graph, run, bound, sid = build()
    if not check("PUB.FOAMMESH_SECTION" in bound, "PUB.FOAMMESH_SECTION is registered (capability row present)"):
        print("RESULT: FAIL (the capability-matrix rows for the PUB.FOAMMESH_* ops are not merged)")
        return 1

    print("\n[1] dry run")
    before = set(os.listdir(tempfile.gettempdir()))
    r = run("PUB.FOAMMESH_SECTION", dry_run=True)
    art = section_artifact(r)
    check(art is not None, f"dry run returns the section ({r.status})")
    if art:
        handoff = art.payload["handoff"]
        check(art.payload["validation"] == handoff["validation"], "dry run returns {handoff, validation}")
        errors = fh.schema_errors(handoff)
        check(not errors, f"dry-run handoff validates against the schema {errors[:3]}")
        check(not fh.token_findings(handoff), "no FaceN token in the dry-run handoff")
    left = {n for n in set(os.listdir(tempfile.gettempdir())) - before if n.startswith("foammesh-section-")}
    check(not left, "the dry run leaves nothing behind")

    print("\n[2] written section")
    out = Path(tempfile.mkdtemp(prefix="fmh_b_section_"))
    r = run("PUB.FOAMMESH_SECTION", output_dir=str(out))
    check(r.status is LifecycleState.COMMITTED, f"section written ({r.status}) {getattr(r, 'message', '')}")
    handoff = json.loads((out / "handoff.json").read_text(encoding="utf-8"))
    check(not fh.schema_errors(handoff), f"handoff.json validates {fh.schema_errors(handoff)[:3]}")
    check(handoff["units"]["length"] == "m", "units: metres")
    flags = handoff["validation"]
    for flag in ("allFacesNamed", "namesUnique", "noTopologyTokens", "brepReadBack", "brepFaceMapComplete",
                 "stepNamesReadBack", "stlAreaChecked"):
        check(flags.get(flag) is True, f"validation.{flag}")
    codes = [f["code"] for f in flags["findings"]]
    print(f"    findings: {codes}")
    brep_text = (out / "geometry.brep").read_text(encoding="ascii")
    check(fh.check_brep_text(brep_text) == [], "BREP: version 1, no triangulation, no FoamCAD trailer")
    back = Part.Shape()
    back.importBrep(str(out / "geometry.brep"))
    total = len(doc.getObject("Stator").Shape.Faces) + len(doc.getObject("Rotor").Shape.Faces)
    check(len(back.Faces) == total, f"BREP reads back with {len(back.Faces)} faces = {total}")
    check(back.BoundBox.XMax < 0.2, f"BREP in metres (x max {back.BoundBox.XMax:.6f})")
    indices = sorted(f["index"] for s in handoff["surfaces"] for f in s["in"].get("brep", {}).get("faces", []))
    check(indices == list(range(1, total + 1)), "the BREP face map names every face once, 1-based")
    from foamcad.cad import step_compare  # noqa: PLC0415

    check(str(step_compare.step_length_unit(str(out / "geometry.step"))).lower() in ("m", "metre", "meter"),
          "STEP declares metres")
    reread = step_compare.read_xde(str(out / "geometry.step"))
    names = {n for o in reread["occurrences"] for n in o["face_names"] if n}
    check(names == {s["name"] for s in handoff["surfaces"]}, f"STEP face names = export names ({sorted(names)})")
    stls = sorted(p.stem for p in (out / "surfaces").glob("*.stl"))
    check(stls == sorted(s["name"] for s in handoff["surfaces"]), f"one STL per surface ({stls})")
    for stem in stls:
        solids, tris = read_stl(out / "surfaces" / f"{stem}.stl")
        check(solids == [stem], f"{stem}.stl: one solid named {stem}")
        check(max(abs(c) for t in tris for v in t for c in v) <= 0.1 + 1e-9, f"{stem}.stl in metres")
    for geo in handoff["geometry"]:
        files = [geo["file"]] if "file" in geo else [f"surfaces/{n}" for n in geo.get("sha256ByFile", {})]
        for rel in files:
            want = geo.get("sha256") or geo["sha256ByFile"][os.path.basename(rel)]
            check(fh.file_sha256(str(out / rel)) == want, f"sha256 of {rel}")
    pairs = {p["name"]: p for p in handoff["pairs"]}
    check(pairs.get("sector", {}).get("kind") == "cyclic", "pair sector: cyclic")
    if pairs.get("sector", {}).get("transform"):
        check(pairs["sector"].get("sectorCount") == 6, "pair sector: sectorCount 6")
    setup = handoff["setup"]
    check(setup.get("version") == 1, "setup block present")
    from foamcad.publish.foammesh_measure import forbidden_keys  # noqa: PLC0415

    check(forbidden_keys(setup) == [], "no solver value in the setup block")
    rot = setup.get("rotatingParts") or []
    check(len(rot) == 1 and rot[0]["zone"] == sid["rotor"], f"one rotating part for the rotor ({len(rot)})")
    if rot:
        axis = rot[0].get("axis") or [0, 0, 0]
        check(abs(abs(axis[2]) - 1.0) < 1e-6, f"rotor axis is Z ({axis})")
    text = json.dumps(handoff)
    check(not fh.has_token(text), "no FaceN token anywhere in handoff.json")

    print("\n[3] measure")
    r = run("PUB.FOAMMESH_MEASURE", remeasure=True)
    art = next((a for a in r.artifacts if a.kind == "foammesh_measure"), None)
    check(art is not None and "setup_mm" in art.payload and "setup_m" in art.payload,
          f"PUB.FOAMMESH_MEASURE returns mm and m ({r.status})")

    print("\n[4] save, container, cache")
    folder = Path(tempfile.mkdtemp(prefix="fmh_b_save_"))
    path = folder / "sector.foamcad"
    doc.saveAs(str(path))
    check(container.kind_of_file(str(path)) == "container", "the saved .foamcad is a container")
    with container.open_document_zip(str(path)) as archive:
        entries = archive.namelist()
        check("FoamMesh/handoff.json" in entries, "FoamMesh/handoff.json is inside the file")
        check("FoamMesh/geometry.brep" in entries, "FoamMesh/geometry.brep is inside the file")
        first = archive.read("FoamMesh/geometry.brep")
    cache = Path(doc.TransientDir) / fh.CACHE_FILE
    stamp = cache.stat().st_mtime_ns if cache.exists() else None
    brep_stamp = (Path(doc.TransientDir) / fh.SECTION_DIR / fh.BREP_FILE).stat().st_mtime_ns
    doc.save()
    check((Path(doc.TransientDir) / fh.SECTION_DIR / fh.BREP_FILE).stat().st_mtime_ns == brep_stamp,
          "a save without a change keeps the geometry files")
    with container.open_document_zip(str(path)) as archive:
        check(archive.read("FoamMesh/geometry.brep") == first, "the second save carries the same BREP")
    check(stamp is not None, "the geometry cache is kept beside the staged section")
    data = bytearray(path.read_bytes())
    data[len(data) // 2] ^= 0x01
    bad = folder / "changed.foamcad"
    bad.write_bytes(bytes(data))
    try:
        FoamApp.openDocument(str(bad))
        opened = True
    except Exception as exc:  # noqa: BLE001
        opened = False
        check("damaged" in str(exc) or "changed" in str(exc), f"the refusal says why: {str(exc)[:80]}")
    check(not opened, "a changed .foamcad is refused whole")

    FoamApp.closeDocument(doc.Name)
    shutil.rmtree(out, ignore_errors=True)
    shutil.rmtree(folder, ignore_errors=True)
    print(f"\nRESULT: {'PASS' if not _failures else 'FAIL'} ({len(_failures)} failed)")
    for item in _failures:
        print(f"  failed: {item}")
    return 0 if not _failures else 1


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    sys.exit(main())
