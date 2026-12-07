# SPDX-License-Identifier: LGPL-2.1-or-later
"""FoamMesh hand-off sample corpus (FoamCADCmd): the files the FoamMesh side tests its reader against.

Writes into ``$FOAMCAD_SAMPLES_OUT`` (a new temporary folder when unset):

- ``periodic_sector.foamcad``   60-degree sector of a cylinder, cyclic pair per_a/per_b (rotational, 6 sectors)
- ``rotating_zone.foamcad``     box stator around a full cylindrical rotor (rotating_volume), slidingInterface
- ``fluid_solid.foamcad``       fluid box beside a solid box, mapped pair on the shared plane
- ``legacy_pk.foamcad``         a plain "PK" document from before the container (no FoamMesh/ section)
- ``blocking_finding.foamcad``  the periodic sector with a 45-degree transform on its 60-degree pair: the pair
                                fails its check, PAIR_CHECK_FAILED (blocking) in handoff.json, the geometry
                                still written (a pair is checked when it is made, so none is ever unchecked)

Each sealed sample gets its decrypted section record beside it as ``<name>.handoff.json``, and ``samples.json``
lists every file with its sha256, container flags and finding codes. Every file is reopened; each sealed one must
carry FoamMesh/handoff.json, geometry.brep, geometry.step and one STL per surface. The legacy file has no section
by definition: it must reopen and stay a plain zip. No key is written anywhere.

Judged by [PASS]/[FAIL] lines. Run:  FOAMCAD_SAMPLES_OUT=<dir> FoamCADCmd src/Mod/FoamCAD/Test/foammesh_samples_make.py
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import sys
import tempfile
from pathlib import Path

_HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_HERE))

import FoamApp  # noqa: E402
import Part  # noqa: E402

from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.naming import register_all as register_naming  # noqa: E402
from foamcad.publish import foammesh_container as container  # noqa: E402
from foamcad.publish import register_all as register_publish  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

_failures: list[str] = []
_counter = [0]
V = FoamApp.Vector
TOL = 1e-6


def check(condition, description):
    print(f"  [{'PASS' if condition else 'FAIL'}] {description}")
    if not condition:
        _failures.append(description)
    return bool(condition)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class Model:
    """A document with its own facade; surfaces, volumes and pairs are named through the facade ops."""

    def __init__(self, name: str):
        _counter[0] += 1
        self.doc = FoamApp.newDocument(f"{name}_{_counter[0]}")
        self.table = RegionTable()
        self.graph = RevisionGraph(root_actor="user")
        self.caps = CapabilityRegistry.from_csv()
        self.facade = Facade(graph=self.graph, regions=self.table, capabilities=self.caps,
                             journal=OperationJournal(), document=self.doc)
        register_naming(self.facade)
        register_publish(self.facade)   # installs the save observer and binds this facade to the document
        try:
            from foamcad import semantic  # noqa: PLC0415

            if hasattr(semantic, "register_all"):
                semantic.register_all(self.facade)
        except Exception:  # noqa: BLE001
            pass

    def run(self, cid, **params):
        _counter[0] += 1
        return self.facade.execute(Command(command_id=cid, actor=Actor.USER, source=Source.GUI,
                                           expected_revision=self.graph.head,
                                           idempotency_key=f"samples-{_counter[0]}", params=params))

    def add(self, name: str, shape):
        obj = self.doc.addObject("Part::Feature", name)
        obj.Shape = shape
        return obj

    def name_faces(self, obj, rules, members: dict[str, list[str]]) -> None:
        """Give every face of *obj* the first rule's name whose test holds (by geometry, never by index)."""
        for index, face in enumerate(obj.Shape.Faces, start=1):
            name = next((n for n, test in rules if test(face)), None)
            check(name is not None, f"{self.doc.Name}: {obj.Name}.Face{index} classified ({name})")
            if name:
                members.setdefault(name, []).append(f"{obj.Name}.Face{index}")

    def surfaces(self, roles: dict[str, str], members: dict[str, list[str]]) -> None:
        for name, role in roles.items():
            r = self.run("SEM.SURFACE.CREATE", name=name, role=role, members=members.get(name, []))
            check(r.succeeded, f"{self.doc.Name}: surface {name} ({role})")

    def volume(self, name: str, role: str, obj) -> str:
        check(self.run("SEM.VOLUME.CREATE", name=name, role=role, members=[obj.Name]).succeeded,
              f"{self.doc.Name}: volume {name} ({role})")
        return self.sid(name)

    def sid(self, name: str) -> str:
        return str(self.table.find_by_export_name(name).sem_id)

    def pair(self, passes: bool = True, **params) -> None:
        r = self.run("SEM.INTERFACE.CREATE", **params)
        check(r.succeeded, f"{self.doc.Name}: pair {params['name']} ({params['kind']})")
        r = self.run("SEM.INTERFACE.CHECK", pair=self.sid(params["name"]))
        results = next((a.payload["results"] for a in r.artifacts if a.kind == "interface_checks"), [])
        status = results[0]["status"] if results else None
        reason = results[0].get("reason") if results else getattr(r, "message", "")
        check(r.succeeded and status == ("passed" if passes else "failed"),
              f"{self.doc.Name}: pair {params['name']} check {status} ({reason})")


def _plane_at(axis: str, value: float):
    def test(face):
        c = face.CenterOfMass
        return type(face.Surface).__name__ == "Plane" and abs(getattr(c, axis) - value) < TOL
    return test


def _cylinder(radius: float):
    def test(face):
        return type(face.Surface).__name__ == "Cylinder" and abs(face.Surface.Radius - radius) < TOL
    return test


def _on_ray(angle_deg: float):
    """A plane face through the Z axis at *angle_deg* (a sector side)."""
    dx, dy = math.cos(math.radians(angle_deg)), math.sin(math.radians(angle_deg))

    def test(face):
        c = face.CenterOfMass
        return (type(face.Surface).__name__ == "Plane" and abs(c.x * dy - c.y * dx) < TOL
                and c.x * dx + c.y * dy > 0)
    return test


def periodic_sector(wrong_transform: bool = False) -> Model:
    r_out, h, angle = 100.0, 50.0, 60.0
    m = Model("blocking_finding" if wrong_transform else "periodic_sector")
    body = m.add("Sector", Part.makeCylinder(r_out, h, V(0, 0, 0), V(0, 0, 1), angle))
    m.doc.recompute()
    roles = {"inlet": "inlet", "outlet": "outlet", "shroud": "wall", "per_a": "periodic_side",
             "per_b": "periodic_side"}
    members: dict[str, list[str]] = {}
    m.name_faces(body, [("inlet", _plane_at("z", 0.0)), ("outlet", _plane_at("z", h)), ("per_a", _on_ray(0.0)),
                        ("per_b", _on_ray(angle)), ("shroud", _cylinder(r_out))], members)
    m.surfaces(roles, members)
    m.volume("fluid", "fluid_volume", body)
    m.pair(passes=not wrong_transform, name="sector", side_a=m.sid("per_a"), side_b=m.sid("per_b"), kind="cyclic",
           transform={"type": "rotational", "rotationAxis": [0, 0, 1], "rotationCentre": [0, 0, 0],
                      "rotationAngleDegrees": 45.0 if wrong_transform else angle}, match_tolerance=0.01)
    return m


def rotating_zone() -> Model:
    half, h, r_rot = 100.0, 50.0, 40.0
    m = Model("rotating_zone")
    box = Part.makeBox(2 * half, 2 * half, h, V(-half, -half, 0))
    rotor_shape = Part.makeCylinder(r_rot, h, V(0, 0, 0), V(0, 0, 1))
    stator = m.add("Stator", box.cut(rotor_shape).Solids[0])
    rotor = m.add("Rotor", rotor_shape)
    m.doc.recompute()
    roles = {"inlet": "inlet", "outlet": "outlet", "side_walls": "wall", "end_walls": "wall",
             "rotor_ends": "wall", "stator_if": "interface_side", "rotor_if": "interface_side"}
    members: dict[str, list[str]] = {}
    m.name_faces(stator, [("inlet", _plane_at("x", -half)), ("outlet", _plane_at("x", half)),
                          ("side_walls", _plane_at("y", -half)), ("side_walls", _plane_at("y", half)),
                          ("end_walls", _plane_at("z", 0.0)), ("end_walls", _plane_at("z", h)),
                          ("stator_if", _cylinder(r_rot))], members)
    m.name_faces(rotor, [("rotor_ends", _plane_at("z", 0.0)), ("rotor_ends", _plane_at("z", h)),
                         ("rotor_if", _cylinder(r_rot))], members)
    m.surfaces(roles, members)
    m.volume("stator", "fluid_volume", stator)
    zone = m.volume("rotor", "rotating_volume", rotor)
    m.pair(name="rotor_interface", side_a=m.sid("stator_if"), side_b=m.sid("rotor_if"), kind="slidingInterface",
           zone=zone)
    return m


def fluid_solid() -> Model:
    m = Model("fluid_solid")
    fluid = m.add("Fluid", Part.makeBox(100.0, 50.0, 50.0, V(0, 0, 0)))
    solid = m.add("Solid", Part.makeBox(20.0, 50.0, 50.0, V(100.0, 0, 0)))
    m.doc.recompute()
    roles = {"inlet": "inlet", "fluid_walls": "wall", "fluid_if": "interface_side", "solid_if": "interface_side",
             "solid_walls": "wall"}
    members: dict[str, list[str]] = {}
    m.name_faces(fluid, [("inlet", _plane_at("x", 0.0)), ("fluid_if", _plane_at("x", 100.0)),
                         ("fluid_walls", lambda f: True)], members)
    m.name_faces(solid, [("solid_if", _plane_at("x", 100.0)), ("solid_walls", lambda f: True)], members)
    m.surfaces(roles, members)
    m.volume("fluid", "fluid_volume", fluid)
    m.volume("solid", "solid_volume", solid)
    m.pair(name="conjugate", side_a=m.sid("fluid_if"), side_b=m.sid("solid_if"), kind="mapped")
    return m


def _close(doc) -> None:
    try:
        FoamApp.closeDocument(doc.Name)
    except Exception:  # noqa: BLE001
        pass


def _reopens(path: Path, objects: int) -> bool:
    try:
        doc = FoamApp.openDocument(str(path))
    except Exception as exc:  # noqa: BLE001
        print(f"    reopen failed: {str(exc)[:120]}")
        return False
    count = len(doc.Objects)
    _close(doc)
    return count == objects


def sealed_sample(out: Path, name: str, model: Model, expect_blocking: str | None) -> dict:
    print(f"\n[{name}]")
    path = out / f"{name}.foamcad"
    objects = len(model.doc.Objects)
    model.doc.saveAs(str(path))
    _close(model.doc)
    entry = {"file": path.name, "sha256": _sha256(path), "kind": container.kind_of_file(str(path))}
    check(entry["kind"] == "container", f"{name}: saved as the encrypted container")
    with path.open("rb") as handle:
        flags = container.parse_header(handle.read(container.HEADER_BYTES))["flags"]
    entry["flags"] = flags
    check(flags & container.FLAG_HAS_FOAMMESH, f"{name}: the header says a FoamMesh/ section is inside")
    with container.open_document_zip(str(path)) as archive:
        names = set(archive.namelist())
        record = json.loads(archive.read("FoamMesh/handoff.json")) if "FoamMesh/handoff.json" in names else {}
    check(bool(record), f"{name}: FoamMesh/handoff.json")
    for rel in ("geometry.brep", "geometry.step"):
        check(f"FoamMesh/{rel}" in names, f"{name}: FoamMesh/{rel}")
    surfaces = sorted(s["name"] for s in record.get("surfaces", []))
    stls = sorted(n[len("FoamMesh/surfaces/"):-4] for n in names
                  if n.startswith("FoamMesh/surfaces/") and n.endswith(".stl"))
    check(bool(stls) and stls == surfaces, f"{name}: one STL per surface ({stls})")
    beside = out / f"{name}.handoff.json"
    beside.write_text(json.dumps(record, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    findings = record.get("validation", {}).get("findings", [])
    entry["handoff"] = beside.name
    entry["findings"] = sorted({f["code"] for f in findings})
    blocking = sorted({f["code"] for f in findings if f.get("severity") == "blocking"})
    print(f"    findings: {entry['findings']}")
    if expect_blocking:
        check(expect_blocking in blocking, f"{name}: blocking finding {expect_blocking} ({blocking})")
    else:
        check(not blocking, f"{name}: no blocking finding ({blocking})")
    check(_reopens(path, objects), f"{name}: reopens with its {objects} objects")
    return entry


def legacy_sample(out: Path) -> dict:
    print("\n[legacy_pk]")
    _counter[0] += 1
    doc = FoamApp.newDocument(f"legacy_pk_{_counter[0]}")
    doc.addObject("Part::Feature", "Box").Shape = Part.makeBox(10.0, 10.0, 10.0)
    doc.recompute()
    plain = out / "legacy_pk.FCStd"   # only a .foamcad name is sealed: this is the archive as it was before F10
    doc.saveAs(str(plain))
    _close(doc)
    path = out / "legacy_pk.foamcad"
    if path.exists():
        path.unlink()
    plain.rename(path)
    entry = {"file": path.name, "sha256": _sha256(path), "kind": container.kind_of_file(str(path)),
             "flags": None, "handoff": None, "findings": []}
    check(entry["kind"] == "legacy_zip", "legacy_pk: a plain PK document")
    with container.open_document_zip(str(path)) as archive:
        names = archive.namelist()
    check("Document.xml" in names and not any(n.startswith("FoamMesh/") for n in names),
          "legacy_pk: Document.xml, no FoamMesh/ section")
    check(_reopens(path, 1), "legacy_pk: reopens with its 1 object")
    check(container.kind_of_file(str(path)) == "legacy_zip", "legacy_pk: opening leaves it as it was")
    return entry


def main() -> int:
    out = Path(os.environ.get("FOAMCAD_SAMPLES_OUT") or tempfile.mkdtemp(prefix="foammesh_samples_"))
    out.mkdir(parents=True, exist_ok=True)
    print(f"samples -> {out}")
    entries = [
        sealed_sample(out, "periodic_sector", periodic_sector(), None),
        sealed_sample(out, "rotating_zone", rotating_zone(), None),
        sealed_sample(out, "fluid_solid", fluid_solid(), None),
        legacy_sample(out),
        sealed_sample(out, "blocking_finding", periodic_sector(wrong_transform=True), "PAIR_CHECK_FAILED"),
    ]
    (out / "samples.json").write_text(json.dumps({"samples": entries}, indent=2) + "\n", encoding="utf-8")
    print(f"\nRESULT: {'PASS' if not _failures else 'FAIL'} ({len(_failures)} failed)")
    for item in _failures:
        print(f"  failed: {item}")
    return 0 if not _failures else 1


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    sys.exit(main())
