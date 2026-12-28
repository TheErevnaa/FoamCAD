# SPDX-License-Identifier: LGPL-2.1-or-later
"""The FoamMesh/ section of a ``.foamcad`` (FoamMesh hand-off F1, F6; spec section 4).

Every save of a ``.foamcad`` carries, inside the encrypted container (``src/App/Document.cpp``,
``foammesh_container.py``), the section FoamMesh reads:

    FoamMesh/handoff.json          the metadata: schema ``foamcad-handoff``, ``schemaVersion`` 1 (foammesh_schema.json)
    FoamMesh/geometry.brep         Gmsh route, primary: BREP format version 1, no triangulation, no FoamCAD trailer
    FoamMesh/geometry.step         Gmsh route, backup: AP242, face names = surface export names
    FoamMesh/surfaces/<name>.stl   snappy route: ASCII, one solid per surface, file stem = solid name = surface name
    FoamMesh/features/edges.obj    feature edges as a line set

All lengths in the section are metres (Q2); FoamCAD's model is in mm and degrees.

How it gets into the file: at StartSave the observer (`install_observer`) builds the section into
``<TransientDir>/FoamMeshSection`` and writes the marker ``<TransientDir>/FoamMeshSection.ready``; the core adds the
staged files to the archive before it seals it. The geometry files are rewritten only when the shape or the face
names changed since the last save (the key is kept in ``<TransientDir>/FoamMeshCache.json``); a change to roles,
patch types or pairs rewrites only ``handoff.json``. A failing check never stops the save: its result is written into
``handoff["validation"]`` and the "Publish to FoamMesh" button reads it. The observer never raises.

`PUB.FOAMMESH_SECTION` runs the same writer through the facade: ``{dry_run: true}`` returns ``{handoff,
validation}`` and leaves nothing behind; otherwise the section is staged for the next save (or written to
``output_dir`` when given), and a model with unnamed faces is refused (F6).

The pure helpers (role mapping, BREP text checks, validation) are at the top and are tested in plain CPython.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shutil
import tempfile
import weakref
from collections import Counter
from datetime import datetime, timezone
from typing import Any

SCHEMA_ID = "foamcad-handoff"
SCHEMA_VERSION = 1
SCALE_TO_M = 0.001  # model mm -> metres (Q2)
LENGTH_DIGITS = 9   # decimals of a coordinate in metres (1 nm)

SECTION_DIR = "FoamMeshSection"
READY_MARKER = "FoamMeshSection.ready"
CACHE_FILE = "FoamMeshCache.json"
HANDOFF_FILE = "handoff.json"
BREP_FILE = "geometry.brep"
STEP_FILE = "geometry.step"
STL_DIR = "surfaces"
FEATURES_FILE = "features/edges.obj"
FEATURE_ANGLE_DEG = 30.0

PATCH_TYPES = ("patch", "wall", "symmetry", "symmetryPlane", "empty", "wedge")

#: FoamCAD role -> (surfaceRole, boundaryCategory, meshPatchType) (spec table 4.4; Q4: symmetry -> symmetryPlane).
#: None as the patch type means "from the pair".
ROLE_MAP: dict[str, tuple[str, str, str | None]] = {
    "wall": ("externalBoundary", "wall", "wall"),
    "ground": ("externalBoundary", "wall", "wall"),
    "inlet": ("externalBoundary", "inlet", "patch"),
    "outlet": ("externalBoundary", "outlet", "patch"),
    "symmetry": ("externalBoundary", "symmetry", "symmetryPlane"),
    "farfield": ("externalBoundary", "far_field", "patch"),
    "external_boundary": ("externalBoundary", "unclassified", "patch"),
    "periodic_side": ("externalBoundary", "interface", None),
    "interface_side": ("regionInterfaceConformal", "interface", None),
    "baffle": ("blockingBaffle", "wall", "wall"),
    "thin_wall": ("blockingBaffle", "wall", "wall"),
    "porous_jump": ("jumpSurface", "interface", None),
    "fan_disk": ("jumpSurface", "interface", None),
    "unclassified": ("externalBoundary", "unclassified", "patch"),
}

#: Pair kinds (spec F3) and FoamMesh's relation kind for each (table 4.4 as corrected, section 3.1).
RELATION_KINDS = {
    "cyclic": "periodic",
    "cyclicNonConformal": "periodic",
    "slidingInterface": "slidingInterface",
    "mapped": "regionInterfaceNonConformal",
    "regionInterface": "regionInterfaceConformal",
}
#: Kinds an older document stores, as the kind FoamMesh knows (LANE-B.md).
LEGACY_KINDS = {"periodic": "cyclic", "interface": "regionInterface", "coupled": "mapped"}

_TOKEN = re.compile(r"\b(Face|Edge|Vertex|Wire|Shell|Solid)(\d+)\b")


# --------------------------------------------------------------------------- pure helpers

def pair_kind(kind: str | None) -> str | None:
    """The pair kind written: one of `RELATION_KINDS`; a legacy kind is mapped, an unknown one is None."""
    kind = LEGACY_KINDS.get(str(kind or "interface"), str(kind or ""))
    return kind if kind in RELATION_KINDS else None


def relation_kind(kind: str) -> str | None:
    """FoamMesh's word for a pair kind: lane A's `semantic.foammesh_defaults.relation_kind` when present."""
    try:
        from ..semantic import foammesh_defaults  # noqa: PLC0415 - lane A's module

        value = foammesh_defaults.relation_kind(kind)
        if value:
            return value
    except (ImportError, AttributeError, KeyError, ValueError):
        pass
    return RELATION_KINDS.get(kind)


def surface_mapping(role: str, patch_override: str | None = None,
                    relation: str | None = None) -> tuple[str, str, str | None]:
    """``(surfaceRole, boundaryCategory, meshPatchType)`` of a surface (table 4.4).

    *patch_override* is the person's type (``SurfaceRegion.mesh_patch_type``); *relation* the relation kind of the
    pair the surface is a side of, which decides an interface side's surface role and makes the patch type null
    (coupled types come only from a pair)."""
    surface_role, category, patch = ROLE_MAP.get(role, ROLE_MAP["unclassified"])
    if role == "interface_side" and relation is not None:
        surface_role = "regionInterfaceConformal" if relation == "regionInterfaceConformal" \
            else "regionInterfaceNonConformal"
    if relation is not None:
        return surface_role, category, None
    if patch_override in PATCH_TYPES:
        patch = patch_override
        if patch_override == "wedge":
            category = "wedge"
        elif patch_override == "empty":
            category = "unclassified"
    return surface_role, category, patch


def safe_text(text: str) -> str:
    """*text* with any FaceN-like token split (``Solid001`` -> ``Solid 001``), so no hand-off JSON carries one."""
    return _TOKEN.sub(lambda m: f"{m.group(1)} {m.group(2)}", str(text))


def has_token(text: str) -> bool:
    return bool(_TOKEN.search(str(text)))


BREP_HEADER = "DBRep_DrawableShape\n"
_TRAILER = "\nFoamCADExactLocations "


def strip_brep_trailer(text: str) -> str:
    """The BREP text without FoamCAD's exact-location trailer (BUG-2373), as OCCT 7 readers read it (F6, step 2)."""
    at = text.rfind(_TRAILER)
    if at < 0:
        return text
    return text[:at] + "\n"


def brep_format_version(text: str) -> int | None:
    """The format version a BREP text declares ("CASCADE Topology V1, ..." -> 1)."""
    match = re.search(r"CASCADE Topology V(\d+)", text[:4096])
    return int(match.group(1)) if match else None


def brep_triangulations(text: str) -> int:
    """How many triangulations a BREP text carries (the hand-off copy carries none)."""
    match = re.search(r"^Triangulations (\d+)", text, re.MULTILINE)
    return int(match.group(1)) if match else 0


def check_brep_text(text: str) -> list[str]:
    """What is wrong with a hand-off BREP text, by the pinned rules (F6): version 1, no triangulation, no
    trailer. Empty when it is right."""
    problems = []
    if not text.startswith(BREP_HEADER):
        problems.append("it does not start with the DBRep_DrawableShape header")
    if brep_format_version(text) != 1:
        problems.append(f"its format is version {brep_format_version(text)}, not 1")
    if brep_triangulations(text):
        problems.append("it carries a triangulation")
    if "FoamCADExactLocations" in text:
        problems.append("it carries FoamCAD's exact-location trailer")
    return problems


def finding(code: str, severity: str, message: str, ids=()) -> dict:
    return {"code": code, "severity": severity, "message": safe_text(message), "ids": [str(i) for i in ids]}


def validation_block(findings: list[dict], flags: dict[str, bool]) -> dict:
    """``handoff["validation"]``: status ``failed`` with any blocking finding, ``warnings`` with only warnings."""
    blocking = any(f["severity"] == "blocking" for f in findings)
    status = "failed" if blocking else ("warnings" if findings else "passed")
    return {"status": status, **flags, "findings": findings}


def token_findings(payload: Any) -> list[dict]:
    """The token gate on a hand-off JSON (`publication.manifest.assert_no_topological_tokens`), as findings."""
    from ..publication.manifest import ManifestViolation, assert_no_topological_tokens  # noqa: PLC0415

    try:
        assert_no_topological_tokens(payload)
    except ManifestViolation as exc:
        return [finding("TOPOLOGY_TOKEN", "blocking", str(exc).split(".")[0])]
    return []


def scale_transform(transform: dict | None, scale: float = SCALE_TO_M) -> dict | None:
    """A stored pair transform (mm, degrees) in metres; FoamMesh's field set (spec 4.3)."""
    if not transform:
        return None
    out = dict(transform)
    for key in ("separationVector", "rotationCentre"):
        if out.get(key) is not None:
            out[key] = [float(v) * scale for v in out[key]]
    return out


def file_sha256(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _fmt(value: float, digits: int = LENGTH_DIGITS) -> str:
    text = f"{value:.{digits}f}"
    zero = f"{0.0:.{digits}f}"
    return zero if text == "-" + zero else text


def write_ascii_stl(path: str, name: str, triangles, digits: int = LENGTH_DIGITS) -> int:
    """One ``solid <name>`` block (ASCII). ``patches.write_stl`` ignores its ``digits`` argument (LANE-B.md), so the
    hand-off writes its own, at 9 decimals of a metre."""
    from .patches import facet_normal  # noqa: PLC0415

    with open(path, "w", encoding="ascii", newline="\n") as handle:
        handle.write(f"solid {name}\n")
        for tri in triangles:
            n = facet_normal(tri)
            handle.write(f"facet normal {_fmt(n[0], 6)} {_fmt(n[1], 6)} {_fmt(n[2], 6)}\n  outer loop\n")
            for x, y, z in tri:
                handle.write(f"    vertex {_fmt(x, digits)} {_fmt(y, digits)} {_fmt(z, digits)}\n")
            handle.write("  endloop\nendfacet\n")
        handle.write(f"endsolid {name}\n")
    return len(triangles)


def write_edges(path: str, polylines, digits: int = LENGTH_DIGITS) -> int:
    """Feature edges as an OBJ line set in metres. Returns the segment count."""
    index: dict = {}
    vertices: list = []
    segments: list = []
    for line in polylines:
        ids = []
        for point in line:
            key = tuple(round(c, digits) for c in point)
            if key not in index:
                index[key] = len(vertices) + 1
                vertices.append(key)
            if not ids or ids[-1] != index[key]:
                ids.append(index[key])
        segments.extend(zip(ids, ids[1:]))
    with open(path, "w", encoding="ascii", newline="\n") as handle:
        handle.write("# FoamCAD feature edges, units m\n")
        for x, y, z in vertices:
            handle.write(f"v {_fmt(x, digits)} {_fmt(y, digits)} {_fmt(z, digits)}\n")
        for a, b in segments:
            handle.write(f"l {a} {b}\n")
    return len(segments)


def _triangle_area(tri) -> float:
    (ax, ay, az), (bx, by, bz), (cx, cy, cz) = tri
    ux, uy, uz = bx - ax, by - ay, bz - az
    vx, vy, vz = cx - ax, cy - ay, cz - az
    return 0.5 * math.sqrt((uy * vz - uz * vy) ** 2 + (uz * vx - ux * vz) ** 2 + (ux * vy - uy * vx) ** 2)


def _rounded(value: Any, digits: int = 12) -> Any:
    if isinstance(value, float):
        return float(f"{value:.{digits}g}")
    if isinstance(value, list):
        return [_rounded(v, digits) for v in value]
    if isinstance(value, dict):
        return {k: _rounded(v, digits) for k, v in value.items()}
    return value


SCHEMA_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "foammesh_schema.json")


def load_schema() -> dict:
    with open(SCHEMA_FILE, encoding="utf-8") as handle:
        return json.load(handle)


def schema_errors(payload: dict) -> list[str]:
    """Where *payload* breaks foammesh_schema.json (draft 2020-12, `jsonschema`)."""
    import jsonschema  # noqa: PLC0415 - in the build's Python; only tests and checks call this

    validator = jsonschema.Draft202012Validator(load_schema())
    return [f"{'/'.join(map(str, e.absolute_path)) or '$'}: {e.message}" for e in validator.iter_errors(payload)]


# --------------------------------------------------------------------------- the model, read from regions

def _role(region) -> str:
    role = getattr(region, "role", None)
    return str(getattr(role, "value", role) or "unclassified")


def _kind(region) -> str:
    return region.sem_id.kind.value


def latest_revision(regions):
    """The newest revision with memberships (revision ids are ULIDs: they sort by time)."""
    revisions = {rev for (_sid, rev) in regions.memberships}
    return max(revisions, key=str) if revisions else None


class Model:
    """What the section is written from: the named surfaces, the volumes and the pairs at one revision."""

    def __init__(self, doc, regions, rev):
        from .foammesh_measure import one_body_per_solid  # noqa: PLC0415

        self.doc, self.regions, self.rev = doc, regions, rev
        self.findings: list[dict] = []
        all_regions = regions.regions_for_revision(rev) if rev is not None else []
        self.surfaces = sorted((r for r in all_regions if _kind(r) == "surfreg" and _role(r) != "analysis_group"),
                               key=lambda r: r.export_name)
        named = sorted((r for r in all_regions if _kind(r) == "volreg"), key=lambda r: r.export_name)
        #: F-11-21: one body per solid, whatever is named on it; `volumes` are the bodies
        self.bodies = one_body_per_solid(doc, regions, rev, named)
        self.volumes = self.bodies.bodies
        self.named_volumes = named
        # an interface region's members are its two sides, so it may have no membership row in a revision
        self.interfaces = sorted((r for r in regions.regions.values() if getattr(r, "pair", None) is not None),
                                 key=lambda r: r.export_name)
        self.face_owner: dict[tuple[str, str], str] = {}   # (object, FaceN) -> surface sem_id
        self.members: dict[str, list[tuple[str, str]]] = {}
        objects: list[str] = []
        overlaps: dict[str, set] = {}
        for region in self.surfaces:
            sid = str(region.sem_id)
            refs = []
            for ref in self._refs(region):
                if not str(ref.subelement).startswith("Face"):
                    continue
                key = (ref.object_name, ref.subelement)
                refs.append(key)
                owner = self.face_owner.setdefault(key, sid)
                if owner != sid:
                    overlaps.setdefault(owner, set()).add(sid)
                if ref.object_name not in objects:
                    objects.append(ref.object_name)
            self.members[sid] = refs
        self.volume_objects: dict[str, list[str]] = {}
        for region in named:
            for ref in self._refs(region):
                if not ref.subelement and ref.object_name not in objects:
                    objects.append(ref.object_name)
        for region in self.volumes:
            refs = getattr(self.bodies.memberships.get((region.sem_id, rev)), "members", ()) or ()
            self.volume_objects[str(region.sem_id)] = list(dict.fromkeys(ref.object_name for ref in refs))
        self.object_names = sorted(objects)
        for owner, others in sorted(overlaps.items()):
            self.findings.append(finding(
                "FACE_IN_TWO_SURFACES", "blocking",
                f"surface {self.shown_name(owner)!r} shares faces with "
                f"{', '.join(sorted(map(self.shown_name, others)))}; a face belongs to one surface only",
                [owner, *sorted(others)]))

    def _refs(self, region):
        membership = self.regions.memberships.get((region.sem_id, self.rev))
        return list(getattr(membership, "members", ()) or ())

    def body_id(self, sem_id) -> str:
        """The body a stored volume id means: its own, or the one that holds its solids (F-11-21)."""
        return self.bodies.body_id.get(str(sem_id), str(sem_id))

    def name_of(self, sem_id: str) -> str:
        for region in self.surfaces + self.volumes + self.interfaces:
            if str(region.sem_id) == sem_id:
                return region.export_name
        return sem_id

    def shown_name(self, sem_id: str) -> str:
        """The name the Regions panel shows (D-B037-5: findings read in the GUI named the export names)."""
        for region in self.surfaces + self.volumes + self.interfaces:
            if str(region.sem_id) == sem_id:
                return getattr(region, "display_name", "") or region.export_name
        return sem_id

    def body_of(self, sid: str) -> str | None:
        objects = {obj for obj, _face in self.members.get(sid, [])}
        for region in self.volumes:
            if objects and objects <= set(self.volume_objects[str(region.sem_id)]):
                return str(region.sem_id)
        for region in self.volumes:
            if objects & set(self.volume_objects[str(region.sem_id)]):
                return str(region.sem_id)
        return None

    def face_names(self) -> dict[str, dict[str, str]]:
        """``{object: {FaceN: export name}}`` (the table `write_xcaf` takes)."""
        names = {str(r.sem_id): r.export_name for r in self.surfaces}
        out: dict[str, dict[str, str]] = {}
        for (obj, face), sid in self.face_owner.items():
            out.setdefault(obj, {})[face] = names[sid]
        return out

    def bodies_left_out(self) -> list[dict]:
        """F-11-18: the shown solids that no region names; FoamMesh does not get them."""
        from .foammesh_measure import _refinement_boxes  # noqa: PLC0415
        from .model_bodies import model_objects  # noqa: PLC0415

        if not getattr(self.doc, "Objects", None):
            return []
        boxes = {box["name"] for box in _refinement_boxes(self.doc)}
        names = [obj.Label for obj in model_objects(self.doc, flatten=True)
                 if getattr(obj, "Visibility", False) and obj.Shape.Solids and obj.Name not in self.object_names
                 and obj.Label not in boxes]
        if not names:
            return []
        shown = ", ".join(map(repr, names[:5])) + (", ..." if len(names) > 5 else "")
        return [finding("BODIES_LEFT_OUT", "warning",
                        f"shown bodies that no region names are not handed over ({len(names)}): {shown}. Name their "
                        "faces, or hide them")]

    def empty_findings(self) -> list[dict]:
        """Surfaces to be published that have no faces (F-11-24); a rule for the remaining faces may find none."""
        lost, idle = [], []
        for region in sorted(self.regions.regions.values(), key=lambda r: r.export_name):
            if (_kind(region) == "surfreg" and region.is_published and region.pair is None
                    and _role(region) != "analysis_group" and not self._refs(region)):
                (idle if region.remainder_of else lost).append(region)
        out = []
        if lost:
            names = ", ".join(repr(r.display_name) for r in lost)
            message = (f"named surfaces with no faces: {names}. Add faces to them (Named Regions > Add Selected "
                       "Faces) or delete them")
            out.append(finding("EMPTY_SURFACES", "blocking", message, [r.sem_id for r in lost]))
        if idle:
            names = ", ".join(repr(r.display_name) for r in idle)
            message = f"no faces are left for the surfaces of all remaining faces: {names}. They are not handed over"
            out.append(finding("EMPTY_SURFACES", "warning", message, [r.sem_id for r in idle]))
        return out

    def name_findings(self) -> list[dict]:
        """Duplicate names, names that are not file stems, names with a FaceN token (blocking)."""
        from .patches import patch_name  # noqa: PLC0415

        out = self.empty_findings()
        seen: dict[str, list[str]] = {}
        for region in self.surfaces:
            seen.setdefault(region.export_name.lower(), []).append(str(region.sem_id))
            if has_token(region.export_name):
                out.append(finding("TOPOLOGY_TOKEN_IN_NAME", "blocking",
                                   f"surface {region.export_name!r} is named like a raw face; rename it",
                                   [region.sem_id]))
            elif patch_name(region.export_name) != region.export_name:
                out.append(finding("NAME_NOT_FILE_SAFE", "blocking",
                                   f"surface {region.export_name!r} cannot be an STL file and solid name "
                                   "(letters, digits and _ only); rename it", [region.sem_id]))
        for _lower, ids in sorted(seen.items()):
            if len(ids) > 1:
                out.append(finding("DUPLICATE_NAME", "blocking",
                                   f"{len(ids)} surfaces are named {self.name_of(ids[0])!r} (names are compared "
                                   "without case: they are file names)", ids))
        return out

    def failed_findings(self) -> list[dict]:
        """Bodies that could not be rebuilt: their shape is not the one the model describes (F-11-27, blocking)."""
        from .model_bodies import failed_rebuilds, failed_text  # noqa: PLC0415

        objects = [obj for obj in map(self.doc.getObject, self.object_names) if obj is not None]
        return [finding("BODY_REBUILD_FAILED", "blocking", safe_text(failed_text(*row)))
                for row in failed_rebuilds(objects)]

    def stale_findings(self) -> list[dict]:
        """Fluids and zones that no longer match what they were made from, as the package has them (F-11-6)."""
        from ..cfd.handlers import stale_derived_objects, stale_text  # noqa: PLC0415

        codes = {"fluid": "STALE_FLUID", "zone": "STALE_ZONE"}
        return [finding(codes.get(item["kind"], "STALE_BODY"), "blocking", safe_text(stale_text(item)))
                for item in stale_derived_objects(self.doc) if item["object"] in self.object_names]

    def unnamed_findings(self) -> list[dict]:
        """Faces of the written bodies that no surface names (F6: unnamed faces refuse the publish)."""
        out = []
        for name in self.object_names:
            obj = self.doc.getObject(name) if self.doc is not None else None
            shape = getattr(obj, "Shape", None)
            if shape is None or shape.isNull():
                out.append(finding("BODY_MISSING", "blocking",
                                   "a region names a body that is not in the document or has no shape"))
                continue
            count = sum(1 for i in range(1, len(shape.Faces) + 1) if (name, f"Face{i}") not in self.face_owner)
            if count:
                body = next((r for r in self.volumes if name in self.volume_objects[str(r.sem_id)]), None)
                label = (self.shown_name(str(body.sem_id)) if body is not None
                         else safe_text(getattr(obj, "Label", name)))
                out.append(finding("UNNAMED_FACES", "blocking",
                                   f"{count} face(s) of body {label!r} belong to no surface; name them "
                                   "(Regions tab > Check > Find Unassigned)",
                                   [body.sem_id] if body is not None else []))
        return out


# --------------------------------------------------------------------------- geometry (kernel)

def geometry_key(model: Model, deviation_mm: float) -> str:
    """Changes when the written geometry would change: a shape, a placement, a face name, the surface a face belongs
    to (the geometry record is kept by surface id: F-11-2) or the deviation."""
    # Older cache entries accepted a partial STEP readback when distinct surface names matched.
    digest = hashlib.sha256(b"step-face-counts-v1")
    digest.update(repr(round(deviation_mm, 12)).encode())
    from ..cad.partdesign import container_frame  # noqa: PLC0415

    for name in model.object_names:
        obj = model.doc.getObject(name)
        shape = getattr(obj, "Shape", None)
        if shape is None or shape.isNull():
            digest.update(f"{name}:none".encode())
            continue
        digest.update(f"{name}:{shape.hashCode()}:{len(shape.Faces)}:{shape.Placement.toMatrix().A}".encode())
        digest.update(repr(tuple(round(v, 9) for v in container_frame(obj).toMatrix().A)).encode())
    digest.update(json.dumps(model.face_names(), sort_keys=True).encode())
    digest.update(repr(sorted(model.face_owner.items())).encode())
    return digest.hexdigest()


def export_brep_for_foammesh(shape, path: str) -> dict:
    """Write *shape* as the hand-off BREP (F6): format version 1, no triangulation, no FoamCAD trailer.

    The one function the pinned format goes through. `TopoShape::exportBrep` writes version 1 without triangles
    (Test/test_fmh_b_brep.py pins that in the source); the trailer is cut here. Refuses to write anything else.
    """
    text = BREP_HEADER + strip_brep_trailer(shape.exportBrepToString())
    problems = check_brep_text(text)
    if problems:
        raise RuntimeError("the hand-off BREP is not in the pinned format: " + "; ".join(problems))
    with open(path, "w", encoding="ascii", newline="\n") as handle:
        handle.write(text)
    return {"brepFormatVersion": brep_format_version(text)}


def _vec(v, scale: float = 1.0) -> list[float]:
    return [float(v.x) * scale, float(v.y) * scale, float(v.z) * scale]


def _surface_type(face) -> str:
    name = type(getattr(face, "Surface", None)).__name__
    return {"Plane": "plane", "Cylinder": "cylinder", "Cone": "cone", "Sphere": "sphere", "Toroid": "torus",
            "BSplineSurface": "bspline", "BezierSurface": "bezier", "SurfaceOfRevolution": "revolution",
            "SurfaceOfExtrusion": "extrusion", "OffsetSurface": "offset"}.get(name, "other")


def _occt_version() -> str | None:
    try:
        import FoamApp  # noqa: PLC0415

        return str(FoamApp.ConfigDump().get("OCC_VERSION", "") or "") or None
    except Exception:  # noqa: BLE001
        return None


def _step_face_counts(face_names: dict, occurrences: list) -> tuple[Counter, list[str]]:
    """Count named faces across the imported occurrences and compare with the model's assigned faces."""
    found = Counter(name for occurrence in occurrences for name in occurrence.get("face_names") or [] if name)
    expected = Counter(name for faces in face_names.values() for name in faces.values())
    differences = [f"{name}: expected {expected[name]}, read {found[name]}"
                   for name in sorted(found.keys() | expected.keys()) if found[name] != expected[name]]
    return found, differences


def write_geometry(model: Model, out: str, deviation_mm: float) -> tuple[dict, list[dict], dict]:
    """Write the BREP, STEP, STL and feature files of *model* into *out* and read them back.

    Returns ``(info, findings, flags)``: ``info`` holds the geometry list and each surface's ``in`` record (in
    metres), findings what did not read back as written. Raises only on a kernel failure (the caller records it).
    """
    import Part  # noqa: PLC0415

    from ..cad.partdesign import world_shape  # noqa: PLC0415
    from .cfd_geometry import _curved_edge_length, area_allowance  # noqa: PLC0415
    from .handlers import _feature_edges, write_xcaf  # noqa: PLC0415

    findings: list[dict] = []
    flags = {"brepReadBack": False, "brepFaceMapComplete": False, "stepNamesReadBack": False,
             "stlAreaChecked": False}
    doc = model.doc
    objects = [doc.getObject(n) for n in model.object_names]
    names = {str(r.sem_id): r.export_name for r in model.surfaces}
    per_surface: dict[str, dict] = {sid: {} for sid in names}
    os.makedirs(os.path.join(out, STL_DIR), exist_ok=True)
    os.makedirs(os.path.dirname(os.path.join(out, FEATURES_FILE)), exist_ok=True)
    geometry = []

    # ---- BREP: the compound, its faces named by identity in memory, then read back from the file
    # where the model shows them, and one shape per body from here on: two reads need not give the same faces;
    # a copy: the two bodies of a zone share faces, and the compound lists a shared face once (F-11-14)
    shapes = {obj.Name: world_shape(obj).copy() for obj in objects}
    compound = Part.makeCompound(list(shapes.values()))
    by_hash: dict[str, dict[int, list[tuple[int, Any]]]] = {}
    for obj in objects:
        table: dict[int, list] = {}
        for index, face in enumerate(shapes[obj.Name].Faces, start=1):
            table.setdefault(face.hashCode(), []).append((index, face))
        by_hash[obj.Name] = table
    expected = []   # per compound face: (owner sem_id, area m2, centroid m)
    for face in compound.Faces:
        owner = None
        for obj in objects:
            for index, candidate in by_hash[obj.Name].get(face.hashCode(), ()):
                if candidate.isSame(face):
                    owner = model.face_owner.get((obj.Name, f"Face{index}"))
                    break
            if owner is not None:
                break
        expected.append((owner, float(face.Area) * SCALE_TO_M ** 2, _vec(face.CenterOfMass, SCALE_TO_M),
                         _surface_type(face)))
    scaled = compound.copy()
    scaled.scale(SCALE_TO_M)
    brep_path = os.path.join(out, BREP_FILE)
    brep = export_brep_for_foammesh(scaled, brep_path)
    back = Part.Shape()
    back.importBrep(brep_path)
    read_faces = list(back.Faces)
    flags["brepReadBack"] = not back.isNull()
    total_written = sum(e[1] for e in expected)
    total_read = sum(float(f.Area) for f in read_faces)
    if len(read_faces) != len(expected) or abs(total_read - total_written) > 1e-6 * max(total_written, 1e-30):
        findings.append(finding("BREP_FACE_MAP", "blocking",
                                f"the BREP reads back with {len(read_faces)} faces and {total_read:.9g} m2; the model "
                                f"has {len(expected)} faces and {total_written:.9g} m2"))
    else:
        complete = True
        for index, (face, (owner, area, centroid, kind)) in enumerate(zip(read_faces, expected), start=1):
            got_area = float(face.Area)
            got_centre = _vec(face.CenterOfMass)
            size = math.sqrt(max(area, 1e-30))
            if abs(got_area - area) > 1e-6 * max(area, 1e-30) or math.dist(got_centre, centroid) > 1e-6 * max(size, 1e-9):
                complete = False
            if owner is None:
                complete = False
                continue
            per_surface[owner].setdefault("brep", {"faces": []})["faces"].append(
                {"index": index, "area": got_area, "centroid": got_centre, "surfaceType": kind})
        flags["brepFaceMapComplete"] = complete
        if not complete:
            findings.append(finding("BREP_FACE_MAP", "blocking",
                                    "a face of the BREP read back does not match its face in the model by area and "
                                    "centroid, or belongs to no surface"))
    geometry.append({"role": "gmsh", "priority": 1, "format": "brep", "file": BREP_FILE, "unit": "m",
                     "occtVersionWritten": _occt_version(), "brepFormatVersion": brep["brepFormatVersion"],
                     "faceOrder": "TopExp.MapShapes", "faceCount": len(read_faces), "names": "faceIndex",
                     "sha256": file_sha256(brep_path), "bytes": os.path.getsize(brep_path)})

    # ---- STEP: face names = export names, read back through XDE
    step_path = os.path.join(out, STEP_FILE)
    face_names = model.face_names()
    write_xcaf(objects, step_path, face_names=face_names, schema="AP242", unit="M")
    from ..cad import step_compare  # noqa: PLC0415

    reread = step_compare.read_xde(step_path)
    face_counts, differences = _step_face_counts(face_names, reread["occurrences"])
    declared = step_compare.step_length_unit(step_path)
    flags["stepNamesReadBack"] = not differences
    if differences:
        findings.append(finding("STEP_NAMES", "blocking",
                                "the STEP named-face counts differ: " + "; ".join(differences)))
    if str(declared or "").lower() not in ("m", "metre", "meter"):
        findings.append(finding("STEP_UNIT", "blocking", f"the STEP declares {declared!r}, not metres"))
    for sid, name in names.items():
        if face_counts.get(name):
            per_surface[sid]["step"] = {"faceName": name, "faces": face_counts[name]}
    geometry.append({"role": "gmsh", "priority": 2, "format": "step", "file": STEP_FILE, "stepSchema": "AP242",
                     "declaredUnit": "m" if str(declared or "").lower() in ("m", "metre", "meter") else declared,
                     "names": "faceName", "sha256": file_sha256(step_path), "bytes": os.path.getsize(step_path)})

    # ---- STL: one ASCII file per surface, metres; area against the exact B-rep within the deviation bound
    triangles: dict[str, list] = {sid: [] for sid in names}
    brep_area: dict[str, float] = {sid: 0.0 for sid in names}
    bound: dict[str, float | None] = {sid: 0.0 for sid in names}
    for obj in objects:
        shape = shapes[obj.Name]
        try:
            shape.tessellate(deviation_mm, True)
        except TypeError:  # pragma: no cover - a runtime without the cache-clearing flag
            shape.tessellate(deviation_mm)
        for index, face in enumerate(shape.Faces, start=1):
            sid = model.face_owner.get((obj.Name, f"Face{index}"))
            if sid is None:
                continue
            points, facets = face.tessellate(deviation_mm)
            triangles[sid].extend(tuple(_vec(points[i], SCALE_TO_M) for i in facet) for facet in facets)
            kind = type(getattr(face, "Surface", None)).__name__
            radius = getattr(getattr(face, "Surface", None), "Radius", None)
            area = float(face.Area)
            _mode, allow = area_allowance(kind, float(radius) if radius is not None else None, area, deviation_mm,
                                          _curved_edge_length(face))
            brep_area[sid] += area
            bound[sid] = None if (allow is None or bound[sid] is None) else bound[sid] + allow
    sha_by_file = {}
    area_ok = True
    for sid, name in sorted(names.items(), key=lambda item: item[1]):
        rel = f"{STL_DIR}/{name}.stl"
        count = write_ascii_stl(os.path.join(out, rel), name, triangles[sid])
        sha_by_file[f"{name}.stl"] = file_sha256(os.path.join(out, rel))
        mesh_m2 = sum(_triangle_area(t) for t in triangles[sid])
        exact_m2 = brep_area[sid] * SCALE_TO_M ** 2
        error = exact_m2 - mesh_m2
        per_surface[sid]["stl"] = {"solid": name, "file": rel, "triangles": count, "area": mesh_m2,
                                   "areaError": error}
        allowed = bound[sid]
        if allowed is not None and abs(error) > allowed * SCALE_TO_M ** 2 + 1e-18:
            area_ok = False
            findings.append(finding("STL_AREA", "blocking",
                                    f"surface {name!r}: its triangles cover {mesh_m2:.9g} m2, its exact faces "
                                    f"{exact_m2:.9g} m2, beyond the {deviation_mm * SCALE_TO_M:g} m deviation's bound",
                                    [sid]))
    flags["stlAreaChecked"] = area_ok
    geometry.append({"role": "snappy", "format": "stl", "directory": f"{STL_DIR}/", "encoding": "ascii",
                     "unit": "m", "names": "file+solid", "deviation": deviation_mm * SCALE_TO_M,
                     "angularDeflectionDeg": math.degrees(min(0.1, deviation_mm * 5.0 + 0.005)),
                     "sha256ByFile": sha_by_file})

    # ---- feature edges (F26), metres
    lines = _feature_edges(objects, deviation_mm, face_names, FEATURE_ANGLE_DEG)
    feature_path = os.path.join(out, FEATURES_FILE)
    segments = write_edges(feature_path, [[tuple(c * SCALE_TO_M for c in p) for p in line] for line in lines])
    geometry.append({"role": "features", "format": "obj", "file": FEATURES_FILE, "unit": "m",
                     "minAngle": FEATURE_ANGLE_DEG, "segments": segments, "sha256": file_sha256(feature_path)})

    for sid, record in per_surface.items():
        missing = [fmt for fmt in ("brep", "step", "stl") if fmt not in record]
        if missing:
            findings.append(finding("SURFACE_MISSING_IN_GEOMETRY", "blocking",
                                    f"surface {names[sid]!r} is not in the {', '.join(missing)} file(s)", [sid]))
    return {"geometry": geometry, "in": per_surface}, findings, flags


# --------------------------------------------------------------------------- the handoff record

def _pair_records(model: Model) -> tuple[list[dict], list[dict], dict[str, str]]:
    """``(pairs, findings, relation by side)``: every pair in the file, with its gate checks (spec F5, 4.3)."""
    surfaces = {str(r.sem_id): r for r in model.surfaces}
    pairs, findings, side_relation = [], [], {}
    used: dict[str, str] = {}
    for region in model.interfaces:
        pair = region.pair
        pid = str(region.sem_id)
        raw_kind = getattr(pair, "kind", "interface")
        kind = pair_kind(raw_kind)
        side_a, side_b = str(pair.side_a), str(pair.side_b)
        record: dict[str, Any] = {"id": pid, "name": region.export_name, "kind": kind,
                                  "relationKind": relation_kind(kind) if kind else None,
                                  "sideA": side_a, "sideB": side_b,
                                  # FC-7: the parent recorded at pairing, else the volume region the side bounds
                                  # (its `body`); a pair whose volumes are whole objects records no parent
                                  "regionA": (model.body_id(pair.parent_a) if getattr(pair, "parent_a", None)
                                              else model.body_of(side_a)),
                                  "regionB": (model.body_id(pair.parent_b) if getattr(pair, "parent_b", None)
                                              else model.body_of(side_b))}
        zone = getattr(pair, "zone", None)
        if zone:
            record["zone"] = model.body_id(zone)
        transform = scale_transform(getattr(pair, "transform", None))
        record["transform"] = transform
        tolerance = getattr(pair, "match_tolerance", None)
        record["matchTolerance"] = float(tolerance) * SCALE_TO_M if tolerance is not None else None
        check = getattr(pair, "check", None)
        if check:
            from .foammesh_measure import in_units  # noqa: PLC0415

            record["check"] = in_units(dict(check), SCALE_TO_M)
        if transform and transform.get("type") == "rotational":
            from .foammesh_measure import sector_count  # noqa: PLC0415

            count = sector_count(transform.get("rotationAngleDegrees"))
            if count:
                record["sectorCount"] = count
        pairs.append(record)
        if kind is None:
            findings.append(finding("PAIR_KIND_UNKNOWN", "blocking",
                                    f"pair {region.export_name!r} has the kind {raw_kind!r}, which FoamMesh does not "
                                    "know", [pid]))
        for side in (side_a, side_b):
            if side not in surfaces:
                volume_sided = side.startswith("volreg")
                findings.append(finding(
                    "PAIR_SIDE_NOT_SURFACE" if volume_sided else "PAIR_SIDE_MISSING",
                    "warning" if volume_sided else "blocking",
                    f"pair {region.export_name!r}: a side is a volume, carried as a region pair only" if volume_sided
                    else f"pair {region.export_name!r}: a side is not a named surface in this revision", [pid]))
                continue
            if side in used and used[side] != pid:
                findings.append(finding("SURFACE_IN_TWO_PAIRS", "blocking",
                                        f"surface {surfaces[side].export_name!r} is a side of two pairs",
                                        [side, used[side], pid]))
            used[side] = pid
            if record["relationKind"]:
                side_relation[side] = record["relationKind"]
        status = (check or {}).get("status")
        if not check:
            findings.append(finding("PAIR_UNCHECKED", "blocking",
                                    f"pair {region.export_name!r} has not been checked (SEM.INTERFACE.CHECK)", [pid]))
        elif status == "failed":
            findings.append(finding("PAIR_CHECK_FAILED", "blocking",
                                    f"pair {region.export_name!r} failed its check: {check.get('reason') or 'no reason'}",
                                    [pid]))
        elif status == "stale" or _check_stale(model, region, check):
            findings.append(finding("PAIR_CHECK_STALE", "blocking",
                                    f"pair {region.export_name!r} changed since it was checked; check it again",
                                    [pid]))
    return pairs, findings, side_relation


def _check_stale(model: Model, region, check: dict) -> bool:
    """A check is stale when what it checked changed: its fingerprint (side signatures, kind, transform, tolerance,
    zone axis; LANE-A) no longer matches at this revision. A later revision alone (a native Undo checkpoint, an
    unrelated edit) does not make it stale. A check stored without a fingerprint falls back to its revision."""
    if check.get("fingerprint"):
        from ..cad.partdesign import member_frames  # noqa: PLC0415
        from ..semantic.pair_checks import check_status  # noqa: PLC0415

        return check_status(model.regions, region, model.rev, member_frames(model.doc)) == "stale"
    return bool(check.get("revision")) and str(check.get("revision")) != str(model.rev)


def _surface_records(model: Model, side_relation: dict[str, str], geometry_in: dict, setup: dict) -> list[dict]:
    from .foammesh_measure import in_units  # noqa: PLC0415

    measured = {row["surface"]: in_units(row, SCALE_TO_M) for row in setup.get("surfaces", [])}
    out = []
    for region in model.surfaces:
        sid = str(region.sem_id)
        override = getattr(region, "mesh_patch_type", None)
        surface_role, category, patch = surface_mapping(_role(region), override, side_relation.get(sid))
        try:  # lane A's role default, when it gives one
            from ..semantic import foammesh_defaults  # noqa: PLC0415

            stored = foammesh_defaults.patch_type_for(region)
            if stored in PATCH_TYPES and sid not in side_relation:
                patch = stored
        except (ImportError, AttributeError, KeyError, ValueError):
            pass
        geo = measured.get(sid, {})
        box = geo.get("boundingBox")
        out.append({"id": sid, "name": safe_text(region.export_name),
                    "displayName": safe_text(region.display_name), "body": model.body_of(sid),
                    "foamcadRole": _role(region), "surfaceRole": surface_role, "boundaryCategory": category,
                    "meshPatchType": patch, "area": geo.get("area"), "faceCount": len(model.members.get(sid, [])),
                    "centroid": geo.get("centre"),
                    "bbox": (box["min"] + box["max"]) if box else None,
                    "in": geometry_in.get(sid, {})})
    return out


def _body_records(model: Model, setup: dict) -> tuple[list[dict], list[dict]]:
    from .foammesh_measure import in_units  # noqa: PLC0415

    measured = {row["region"]: in_units(row, SCALE_TO_M) for row in setup.get("regions", [])}
    rotors = {row["zone"]: in_units(row, SCALE_TO_M) for row in setup.get("rotatingParts", [])}
    bodies, unsupported = [], []
    for region in model.volumes:
        vid = str(region.sem_id)
        role = _role(region)
        geo = measured.get(vid, {})
        record = {"id": vid, "name": safe_text(region.export_name), "displayName": safe_text(region.display_name),
                  "foamcadRole": role, "regionType": geo.get("regionType"),
                  "role": "rotating" if role == "rotating_volume" else "porous" if role == "porous_volume"
                  else "stationary",
                  "insidePoint": geo.get("insidePoint"), "volume": geo.get("volume"),
                  "boundarySurfaces": [str(s.sem_id) for s in model.surfaces if model.body_of(str(s.sem_id)) == vid]}
        if vid in rotors:
            record["origin"] = rotors[vid].get("origin")
            record["axis"] = rotors[vid].get("axis")
        bodies.append(record)
        if role == "overset_volume":
            unsupported.append({"id": vid, "kind": "overset",
                                "message": "FoamMesh has no overset region; the volume is carried, not meshed as one"})
    return bodies, unsupported


def _producer() -> dict:
    version = None
    try:
        import FoamApp  # noqa: PLC0415

        parts = FoamApp.Version()
        version = ".".join(str(p) for p in parts[:3]) + (f"-{parts[3]}" if len(parts) > 3 and parts[3] else "")
    except Exception:  # noqa: BLE001
        pass
    return {"application": "FoamCAD", "version": version,
            "writtenAt": datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")}


def document_label(doc) -> str | None:
    from ..replica.header import document_file  # noqa: PLC0415

    path = document_file(doc)
    return os.path.basename(path) if path else None


def build_section(doc, regions, rev, out: str | None, *, cache: dict | None = None,
                  measure_cache: dict | None = None, write_geometry_files: bool = True) -> tuple[dict, dict]:
    """Build the section of *doc* at *rev* into *out* (None: build the record only, no files).

    *cache* is the previous save's ``{"key", "geometry", "findings", "flags"}``; when the key still matches and
    the files are in *out*, the geometry is not rewritten. Returns ``(handoff, cache)``. Never raises for a model
    that is not ready: what is wrong goes into ``handoff["validation"]``.
    """
    from ..cad.assembly_export import not_exact  # noqa: PLC0415
    from .foammesh_measure import forbidden_keys, in_units, measure_setup  # noqa: PLC0415
    from .patches import model_diagonal_mm, suggested_deviation_mm  # noqa: PLC0415

    model = Model(doc, regions, rev)
    findings = model.failed_findings() + model.stale_findings() + list(model.findings) + model.name_findings()
    flags = {"allFacesNamed": True, "namesUnique": True, "noTopologyTokens": True, "brepReadBack": False,
             "brepFaceMapComplete": False, "stepNamesReadBack": False, "stlAreaChecked": False,
             "pairsChecked": False}
    unnamed = model.unnamed_findings()
    findings.extend(unnamed)
    flags["allFacesNamed"] = not unnamed and not any(f["code"] == "FACE_IN_TWO_SURFACES" for f in findings)
    flags["namesUnique"] = not any(f["code"] == "DUPLICATE_NAME" for f in findings)
    objects = [doc.getObject(n) for n in model.object_names]
    boxed = not_exact([o for o in objects if o is not None], "export")
    if boxed:  # the faces named, and the volume, would be those of the box
        findings.append(finding("PART_NOT_EXACT", "blocking", boxed))
    deviation = suggested_deviation_mm(model_diagonal_mm([o for o in objects if o is not None])) if objects else 0.1
    naming_blocks = any(f["severity"] == "blocking" for f in findings)
    findings.extend(finding(f["code"], f["severity"], f["message"], f["ids"]) for f in model.bodies.findings)
    findings.extend(model.bodies_left_out())
    if not model.surfaces:
        findings.append(finding("NO_NAMED_SURFACES", "blocking",
                                "the model has no named surface; name the boundary faces first (Name Surface)"))

    geometry_info: dict = {"geometry": [], "in": {}}
    key = None
    new_cache = None
    if model.surfaces and not naming_blocks:
        key = geometry_key(model, deviation)
        reuse = (cache is not None and cache.get("key") == key and out is not None
                 and os.path.isfile(os.path.join(out, BREP_FILE)))
        if reuse:
            geometry_info, geo_findings, geo_flags = cache["geometry"], cache["findings"], cache["flags"]
        elif write_geometry_files and out is not None:
            clear_geometry(out)   # nothing of an older geometry stays (F10)
            geometry_info, geo_findings, geo_flags = write_geometry(model, out, deviation)
        else:
            geo_findings, geo_flags = [], {}
        findings.extend(geo_findings)
        flags.update(geo_flags)
        new_cache = {"key": key, "geometry": geometry_info, "findings": geo_findings, "flags": geo_flags}

    pairs, pair_findings, side_relation = _pair_records(model)
    findings.extend(pair_findings)
    flags["pairsChecked"] = not pair_findings

    mkey = measure_key(model, key)
    if measure_cache is not None and measure_cache.get("key") == mkey and key is not None:
        setup_mm, setup_findings = measure_cache["setup"], measure_cache["findings"]
    else:
        try:
            pair_map = {p["id"]: p for p in pairs}
            setup_mm, setup_findings = measure_setup(doc, regions, rev, deviation_mm=deviation, pairs=pair_map)
        except Exception as exc:  # noqa: BLE001 - a measurement that fails is a finding, never a lost save
            setup_mm, setup_findings = {"version": 1}, [finding("MEASURE_FAILED", "warning",
                                                                 f"the CAD measurements failed: {exc}")]
    findings.extend(setup_findings)
    if new_cache is not None:
        new_cache["measure"] = {"key": mkey, "setup": setup_mm, "findings": setup_findings}
    setup = in_units(setup_mm, SCALE_TO_M)
    if "meshing" in setup:
        setup["meshing"]["featureEdges"] = [{"file": f"FoamMesh/{FEATURES_FILE}", "minAngle": FEATURE_ANGLE_DEG}] \
            if any(g.get("role") == "features" for g in geometry_info.get("geometry", [])) else []
    for datum in setup.get("datums", []):
        datum["name"] = safe_text(datum["name"])
    banned = forbidden_keys(setup)
    if banned:  # never written (spec 9.3): the keys are dropped and the save says so
        findings.append(finding("SOLVER_VALUE_IN_SETUP", "blocking",
                                f"the setup block held solver values ({', '.join(banned)}); they were not written"))
        setup = {"version": setup.get("version", 1)}

    bodies, unsupported = _body_records(model, setup_mm)
    handoff: dict[str, Any] = {
        "schema": SCHEMA_ID,
        "schemaVersion": SCHEMA_VERSION,
        "producer": _producer(),
        "source": {"document": safe_text(document_label(doc) or "") or None, "section": "FoamMesh/",
                   "documentSha256": None, "revision": str(rev) if rev is not None else None,
                   "publication": None},
        "units": {"length": "m", "angle": "deg", "modelUnit": "mm", "scaleToLength": SCALE_TO_M},
        "frame": {"handedness": "right", "up": "+Z"},
        "geometry": geometry_info.get("geometry", []),
        "bodies": bodies,
        "surfaces": _surface_records(model, side_relation, geometry_info.get("in", {}), setup_mm),
        "pairs": pairs,
        "unsupported": unsupported,
        "setup": setup,
    }
    handoff = _rounded(handoff)
    tokens = token_findings(handoff)
    flags["noTopologyTokens"] = not tokens
    findings.extend(tokens)
    handoff["validation"] = validation_block(findings, flags)
    if tokens:  # nothing with a raw face token is written: the record shrinks to what is safe
        handoff = {k: handoff[k] for k in ("schema", "schemaVersion", "producer", "units", "validation")}
    return handoff, new_cache


def clear_geometry(out: str) -> None:
    """Remove the geometry files of an earlier write from *out* (handoff.json stays until it is replaced). For a folder
    of FoamCAD's own only: into one that the user chose, ``chosen_folder.place_files`` puts the section."""
    for rel in (BREP_FILE, STEP_FILE):
        path = os.path.join(out, rel)
        if os.path.isfile(path):
            os.remove(path)
    for rel in (STL_DIR, os.path.dirname(FEATURES_FILE)):
        shutil.rmtree(os.path.join(out, rel), ignore_errors=True)


def _earlier_files(out: str) -> set[str]:
    """The files that an earlier section wrote into *out*, by its handoff.json, and that nobody changed (F-26-1)."""
    from .chosen_folder import unchanged  # noqa: PLC0415

    named = {}
    try:
        with open(os.path.join(out, HANDOFF_FILE), encoding="utf-8") as handle:
            record = json.load(handle)
        if record.get("schema") != SCHEMA_ID:
            return set()
        for item in record.get("geometry", []):
            if item.get("file") in (BREP_FILE, STEP_FILE, FEATURES_FILE):
                named[item["file"]] = item.get("sha256")
            for name, digest in item.get("sha256ByFile", {}).items():
                if os.path.basename(name) == name:
                    named[f"{STL_DIR}/{name}"] = digest
        return {HANDOFF_FILE} | unchanged(out, named)
    except (OSError, ValueError, AttributeError, TypeError):   # no record of ours
        return set()


def failure_handoff(doc, rev, message: str) -> dict:
    """The minimal ``handoff.json`` written when building the section failed (the save goes on)."""
    record = {"schema": SCHEMA_ID, "schemaVersion": SCHEMA_VERSION, "producer": _producer(),
              "source": {"document": safe_text(document_label(doc) or "") or None, "section": "FoamMesh/",
                         "documentSha256": None, "revision": str(rev) if rev is not None else None,
                         "publication": None},
              "units": {"length": "m", "angle": "deg", "modelUnit": "mm", "scaleToLength": SCALE_TO_M},
              "frame": {"handedness": "right", "up": "+Z"},
              "geometry": [], "bodies": [], "surfaces": [], "pairs": [], "unsupported": [], "setup": {"version": 1}}
    record["validation"] = validation_block(
        [finding("SECTION_FAILED", "blocking", f"the FoamMesh section could not be written: {message}")],
        {"allFacesNamed": False, "namesUnique": False, "noTopologyTokens": True, "brepReadBack": False,
         "brepFaceMapComplete": False, "stepNamesReadBack": False, "stlAreaChecked": False, "pairsChecked": False})
    return record


def write_json(path: str, payload: dict) -> None:
    pending = path + ".part"
    with open(pending, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(payload, handle, indent=2, sort_keys=False, ensure_ascii=False)
        handle.write("\n")
    os.replace(pending, path)


# --------------------------------------------------------------------------- staging for the save

def _transient_dir(doc) -> str | None:
    path = str(getattr(doc, "TransientDir", "") or "")
    return path if path and os.path.isdir(path) else None


#: Optional lookup the GUI may set: ``doc -> facade or None``, so a save uses the live session's regions and head
#: (``Gui/commands._SESSIONS``; `foamcad/` cannot import Gui). Without it the regions are read from the document.
SESSION_LOOKUP = None

#: Facades that bound the publication ops to a document (``doc.Name -> facade``, weak): a save without the GUI
#: lookup (FoamCADCmd, scripts, the agent) still writes from the live regions, which reach the document's stored
#: metadata only when something calls ``save_to_document``.
_BOUND: weakref.WeakValueDictionary = weakref.WeakValueDictionary()


def remember_session(facade) -> None:
    """Note *facade* as the live session of its bound document (called by ``publish.register_all``)."""
    name = getattr(getattr(facade, "document", None), "Name", None)
    if name:
        _BOUND[name] = facade


def _bound_session(doc):
    try:
        facade = _BOUND.get(getattr(doc, "Name", None))
        return facade if facade is not None and facade.document is doc else None
    except Exception:  # noqa: BLE001 - a closed document or a dead facade is no session
        return None


def regions_and_revision(doc):
    """The region table and revision a save writes from: the live facade's when `SESSION_LOOKUP` or the facade
    that bound the publication ops finds one, else the document's stored metadata at its newest revision."""
    facade = None
    if SESSION_LOOKUP is not None:
        try:
            facade = SESSION_LOOKUP(doc)
        except Exception:  # noqa: BLE001
            facade = None
    if facade is None:
        facade = _bound_session(doc)
    if facade is not None:
        table = getattr(facade, "regions", None) or getattr(facade, "_regions", None)
        if table is not None:
            return table, facade.head
    from ..revision.persistence import load_from_document  # noqa: PLC0415

    table = load_from_document(doc)
    return table, latest_revision(table)


def stage_section(doc, regions=None, rev=None) -> dict:
    """Build the section of *doc* into ``<TransientDir>/FoamMeshSection`` and write the ready marker.

    Returns the handoff written. Never raises: a failure writes the minimal handoff with the reason.
    """
    root = _transient_dir(doc)
    if root is None:
        return {}
    staging = os.path.join(root, SECTION_DIR)
    cache_path = os.path.join(root, CACHE_FILE)
    try:
        cache = None
        if os.path.isfile(cache_path):
            with open(cache_path, encoding="utf-8") as handle:
                cache = json.load(handle)
        if regions is None:
            regions, rev = regions_and_revision(doc)
        os.makedirs(staging, exist_ok=True)
        handoff, new_cache = build_section(doc, regions, rev, staging, cache=cache,
                                           measure_cache=(cache or {}).get("measure"))
        if new_cache is None:
            clear_geometry(staging)   # a model that is not ready carries only handoff.json
        write_json(os.path.join(staging, HANDOFF_FILE), handoff)
        if new_cache is not None:
            write_json(cache_path, new_cache)
        elif os.path.exists(cache_path):
            os.remove(cache_path)
    except Exception as exc:  # noqa: BLE001 - the save never fails for the section
        handoff = failure_handoff(doc, rev, f"{type(exc).__name__}: {exc}")
        try:
            shutil.rmtree(staging, ignore_errors=True)
            os.makedirs(staging, exist_ok=True)
            write_json(os.path.join(staging, HANDOFF_FILE), handoff)
            if os.path.exists(cache_path):
                os.remove(cache_path)
        except OSError:
            return handoff
    try:
        with open(os.path.join(root, READY_MARKER), "w", encoding="ascii") as handle:
            handle.write("1\n")
    except OSError:
        pass
    return handoff


def saved_check(doc, path: str) -> dict | None:
    """BUG-5238: what the check found in the section that the save of *doc* to *path* just wrote (None: no section,
    as in an .FCStd): the number of ``blocking`` findings, for which FoamMesh refuses the file, and their text."""
    root = _transient_dir(doc) if str(path).lower().endswith(".foamcad") else None
    if root is None:
        return None
    try:
        with open(os.path.join(root, SECTION_DIR, HANDOFF_FILE), encoding="utf-8") as handle:
            found = json.load(handle)["validation"]["findings"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    blocking = [f for f in found if f.get("severity") == "blocking"]
    texts = [f["message"] + (" (SEM.SURFACE.CREATE with remainder_of names all that are left)"
                             if f.get("code") == "UNNAMED_FACES" else "") for f in blocking]
    return {"blocking": len(blocking), "findings": texts}


def _same_file(a: str, b: str) -> bool:
    try:
        return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))
    except (TypeError, ValueError):
        return False


class SaveObserver:
    """Stages the section at StartSave of a document's own ``.foamcad`` (not of a copy, a checkpoint or a replica)."""

    def slotStartSaveDocument(self, doc, filename):  # noqa: N802 - FoamApp's observer protocol
        try:
            target = str(filename or "")
            if not target.lower().endswith(".foamcad"):
                return
            try:
                from ..replica.sliced_snapshot import is_replica_copy  # noqa: PLC0415

                if is_replica_copy(target):
                    return
            except ImportError:
                pass
            if not _same_file(target, str(getattr(doc, "FileName", "") or "")):
                return   # saveCopy and checkpoints are plain archives without the section
            stage_section(doc)
        except Exception:  # noqa: BLE001 - an observer must never break a save
            pass


_OBSERVER: SaveObserver | None = None


def install_observer() -> bool:
    """Register the save observer once per process (outside FoamCAD: does nothing)."""
    global _OBSERVER
    if _OBSERVER is not None:
        return True
    try:
        import FoamApp  # noqa: PLC0415
    except ImportError:
        return False
    _OBSERVER = SaveObserver()
    FoamApp.addDocumentObserver(_OBSERVER)
    return True


# --------------------------------------------------------------------------- the facade operation

def foammesh_section(ctx) -> None:
    """PUB.FOAMMESH_SECTION (F1): build the FoamMesh/ section of the bound document.

    ``dry_run`` (or a dry-run command): returns ``{handoff, validation}`` as the artifact payload and leaves
    nothing behind. ``output_dir``: writes the section's files there. Otherwise the section is staged for the next
    save. Refuses a model with unnamed or doubly named faces (F6), a body that could not be rebuilt or a fluid
    that is out of date; every other finding is reported, not refused.
    """
    from ..facade.envelope import OperationArtifact  # noqa: PLC0415
    from .chosen_folder import place_files  # noqa: PLC0415
    from .handlers import PublishError  # noqa: PLC0415

    doc = ctx.document
    if doc is None:
        raise PublishError(f"{ctx.command.command_id}: no document is bound")
    params = ctx.command.params
    dry = bool(params.get("dry_run", False)) or bool(getattr(ctx, "dry_run", False))
    rev = ctx.revision.rev_id
    if dry:
        scratch = tempfile.mkdtemp(prefix="foammesh-section-")
        try:
            handoff, _cache = build_section(doc, ctx.regions, rev, scratch)
        finally:
            shutil.rmtree(scratch, ignore_errors=True)
        ctx.artifacts.append(OperationArtifact(kind="foammesh_section", payload={
            "handoff": handoff, "validation": handoff["validation"]}))
        return
    out = params.get("output_dir")
    probe, _cache = build_section(doc, ctx.regions, rev, None, write_geometry_files=False)
    refused = [f for f in probe["validation"]["findings"]
               if f["severity"] == "blocking" and f["code"] in (
                   "BODY_REBUILD_FAILED", "STALE_FLUID", "STALE_ZONE", "STALE_BODY", "UNNAMED_FACES",
                   "FACE_IN_TWO_SURFACES", "NO_NAMED_SURFACES", "PART_NOT_EXACT", "EMPTY_SURFACES")]
    if refused:
        raise PublishError(f"{ctx.command.command_id}: " + "; ".join(f["message"] for f in refused))
    if out:
        out = os.path.abspath(str(out))
        os.makedirs(out, exist_ok=True)
        path = os.path.join(out, HANDOFF_FILE)
        scratch = tempfile.mkdtemp(prefix="foammesh-section-")
        try:
            handoff, _cache = build_section(doc, ctx.regions, rev, scratch)
            write_json(os.path.join(scratch, HANDOFF_FILE), handoff)
            place_files(scratch, out, _earlier_files(out), HANDOFF_FILE)
        finally:
            shutil.rmtree(scratch, ignore_errors=True)
    else:
        handoff = stage_section(doc, ctx.regions, rev)
        path = os.path.join(_transient_dir(doc) or "", SECTION_DIR, HANDOFF_FILE)
    ctx.artifacts.append(OperationArtifact(kind="foammesh_section", path=path, payload={
        "handoff": handoff, "validation": handoff.get("validation")}))


def foammesh_measure(ctx) -> None:
    """PUB.FOAMMESH_MEASURE (F15): the setup block, read-only, in model units (mm) and in metres.

    Uses the last save's measurement when the model has not changed since; ``{remeasure: true}`` measures again.
    """
    from ..cad.assembly_export import not_exact  # noqa: PLC0415
    from ..facade.envelope import OperationArtifact  # noqa: PLC0415
    from .foammesh_measure import in_units, measure_setup  # noqa: PLC0415
    from .handlers import PublishError  # noqa: PLC0415
    from .patches import model_diagonal_mm, suggested_deviation_mm  # noqa: PLC0415

    doc = ctx.document
    if doc is None:
        raise PublishError(f"{ctx.command.command_id}: no document is bound")
    rev = ctx.revision.rev_id
    model = Model(doc, ctx.regions, rev)
    objects = [o for o in (doc.getObject(n) for n in model.object_names) if o is not None]
    boxed = not_exact(objects, "measure")
    if boxed:
        raise PublishError(f"{ctx.command.command_id}: {boxed}")
    deviation = suggested_deviation_mm(model_diagonal_mm(objects)) if objects else 0.1
    cached = None
    if not ctx.command.params.get("remeasure", False):
        root = _transient_dir(doc)
        try:
            with open(os.path.join(root or "", CACHE_FILE), encoding="utf-8") as handle:
                cache = json.load(handle)
            key = geometry_key(model, deviation) if model.surfaces else None
            stored = cache.get("measure") or {}
            if key is not None and cache.get("key") == key and stored.get("key") == measure_key(model, key):
                cached = stored
        except (OSError, ValueError, AttributeError):
            cached = None
    if cached is not None:
        setup_mm, findings = cached["setup"], cached["findings"]
    else:
        pairs, _pf, _sr = _pair_records(model)
        setup_mm, findings = measure_setup(doc, ctx.regions, rev, deviation_mm=deviation,
                                           pairs={p["id"]: p for p in pairs})
    ctx.artifacts.append(OperationArtifact(kind="foammesh_measure", payload={
        "setup_mm": setup_mm, "setup_m": in_units(setup_mm, SCALE_TO_M),
        "findings": model.failed_findings() + model.stale_findings() + model.bodies.findings + findings,
        "cached": cached is not None}))


def measure_key(model: Model, geometry: str | None) -> str:
    """Changes when the measurement would (F-11-1): the geometry key, anything stored on a named region, its members,
    or what `measure_setup` reads from the document itself."""
    from .foammesh_measure import document_facts  # noqa: PLC0415

    regions = sorted((str(r.sem_id), vars(r), [(ref.object_name, ref.subelement) for ref in model._refs(r)])
                     for r in model.surfaces + model.named_volumes + model.interfaces)
    objects = [obj for obj in map(model.doc.getObject, model.object_names) if obj is not None]
    return json.dumps([geometry, regions, document_facts(model.doc, objects)],
                      default=lambda v: sorted(v) if isinstance(v, (set, frozenset)) else str(v))


__all__ = ["SCHEMA_ID", "SCHEMA_VERSION", "ROLE_MAP", "RELATION_KINDS", "surface_mapping", "pair_kind",
           "strip_brep_trailer", "check_brep_text", "export_brep_for_foammesh", "validation_block",
           "build_section", "stage_section", "install_observer", "foammesh_section", "foammesh_measure"]
