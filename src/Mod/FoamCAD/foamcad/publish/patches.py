# SPDX-License-Identifier: LGPL-2.1-or-later
"""Named-patch surface writers: multi-solid STL, grouped OBJ, feature edges.

Boundary geometry, not meshing. A CFD surface mesher (snappyHexMesh, and most
others) reads one ``solid <name>`` block per boundary patch and names the
patch after it; a single anonymous ``solid foamcad`` block forces the user to
re-split the surface by hand and throws away every name FoamCAD carries.

Pure Python on purpose: the adapter (`handlers.py`) owns the kernel and hands
over plain coordinates, so the formats are testable on a bare interpreter.

A patch is ``(name, triangles)``; a triangle is three ``(x, y, z)`` tuples in
millimetres, wound so the right-hand normal points out of the solid.
"""

from __future__ import annotations

import math
import re

Point = tuple[float, float, float]
Triangle = tuple[Point, Point, Point]

_ILLEGAL = re.compile(r"[^A-Za-z0-9_]")


#: Chordal deviation used when the caller does not name one, in millimetres.
#: Not a Quantity: it is this module's own constant, not a value that crossed
#: the Facade boundary, so Contract A.3 has nothing to check.
DEFAULT_DEVIATION_MM = 0.1

#: A default deviation scales with the model: this fraction of its bounding-box
#: diagonal, clamped to [DEFAULT_DEVIATION_MM, MAX_DEFAULT_DEVIATION_MM]. A
#: fixed 0.1 mm on a 64 m aircraft (F35) made 6.2 million triangles, took three
#: minutes and wrote a 1.36 GB file (TD-L3-003); 1/50 000 of that diagonal is
#: 1.3 mm: 0.74 million triangles, a 161 MB ASCII (37 MB binary) file in
#: about 20 s. Models under 5 m keep 0.1 mm.
DEFAULT_DEVIATION_FRACTION = 2e-5
MAX_DEFAULT_DEVIATION_MM = 10.0


def suggested_deviation_mm(diagonal_mm: float) -> float:
    """The default chordal deviation for a model whose bounding-box diagonal
    is *diagonal_mm* (see DEFAULT_DEVIATION_FRACTION)."""
    scaled = float(diagonal_mm) * DEFAULT_DEVIATION_FRACTION
    return min(MAX_DEFAULT_DEVIATION_MM, max(DEFAULT_DEVIATION_MM, scaled))


def model_diagonal_mm(objects) -> float:
    """The diagonal of the box around every object's shape, where the model shows it, in millimetres."""
    from .model_bodies import bodies  # noqa: PLC0415 - this module stays importable on its own

    boxes = [row.Shape.BoundBox for row in bodies(objects) if getattr(row.Shape, "BoundBox", None)]
    if not boxes:
        return 0.0
    low = [min(getattr(b, f"{a}Min") for b in boxes) for a in "XYZ"]
    high = [max(getattr(b, f"{a}Max") for b in boxes) for a in "XYZ"]
    return math.dist(low, high)


def patch_name(raw: str, fallback: str = "patch") -> str:
    """A token every STL/OBJ reader accepts: letters, digits and underscores.

    Region export names already satisfy this (12.3); body labels need not.
    A name that would start with a digit gets a leading underscore rather than
    a changed meaning.
    """
    name = _ILLEGAL.sub("_", str(raw or "").strip()) or fallback
    return name if not name[0].isdigit() else "_" + name


def distinct_patch_names(raws, taken=()) -> tuple[dict[str, str], list[tuple[str, str]]]:
    """F-32-1: ``({raw name: patch name}, [(first raw, second raw)])`` - different names never share one patch.

    A name that is alone keeps the patch name it always had. Of several that would get the same one, a name that
    needs no change goes first, else the first in order; the others get ``_2``, ``_3`` ... and are listed with the
    name they met. *taken*: patch names already in the file (the regions').
    """
    raws = list(dict.fromkeys(raws))
    plain = {raw: patch_name(raw, "body") for raw in raws}
    owner = {name: name for name in taken}
    out: dict[str, str] = {}
    met: list[tuple[str, str]] = []
    used = set(owner) | set(plain.values())
    for raw in sorted(raws, key=lambda raw: plain[raw] != raw):  # stable: exact names first
        name = plain[raw]
        if owner.setdefault(name, raw) != raw:
            met.append((owner[name], raw))
            number = 2
            while f"{name}_{number}" in used:
                number += 1
            name = f"{name}_{number}"
            used.add(name)
        out[raw] = name
    return out, met


def facet_normal(tri: Triangle) -> Point:
    """The unit right-hand normal, or (0, 0, 0) for a degenerate triangle."""
    (ax, ay, az), (bx, by, bz), (cx, cy, cz) = tri
    ux, uy, uz = bx - ax, by - ay, bz - az
    vx, vy, vz = cx - ax, cy - ay, cz - az
    nx, ny, nz = uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx
    length = (nx * nx + ny * ny + nz * nz) ** 0.5
    if length == 0.0:
        return (0.0, 0.0, 0.0)
    return (nx / length, ny / length, nz / length)


def _fmt(value: float, digits: int = 6) -> str:
    text = f"{value:.{digits}f}"
    zero = f"{0.0:.{digits}f}"
    return zero if text == "-" + zero else text


def write_stl(path: str, patches: list[tuple[str, list[Triangle]]], digits: int = 6) -> dict[str, int]:
    """ASCII STL with one ``solid <name>`` block per patch.

    *digits* is the decimals written per coordinate; a model written in metres
    needs more than the 6 that suit millimetres (CF-8).

    Returns the triangle count per patch, in file order, so the caller can
    publish counts that describe the file rather than its own bookkeeping.
    """
    counts: dict[str, int] = {}
    with open(path, "w", encoding="ascii", newline="\n") as handle:
        for name, triangles in patches:
            handle.write(f"solid {name}\n")
            for tri in triangles:
                n = facet_normal(tri)
                handle.write(f"facet normal {_fmt(n[0])} {_fmt(n[1])} {_fmt(n[2])}\n")
                handle.write("  outer loop\n")
                for x, y, z in tri:
                    handle.write(f"    vertex {_fmt(x, digits)} {_fmt(y, digits)} {_fmt(z, digits)}\n")
                handle.write("  endloop\nendfacet\n")
            handle.write(f"endsolid {name}\n")
            counts[name] = counts.get(name, 0) + len(triangles)
    return counts


def write_stl_binary(path: str, patches: list[tuple[str, list[Triangle]]]) -> dict[str, int]:
    """Binary STL: about a fifth of the ASCII size, the same triangles.

    Binary STL has one unnamed solid, so the patches travel as each facet's
    attribute word: the index of its patch in file order, which is the order
    of the returned counts (and of the export receipt's ``patches``). The
    80-byte header lists the names too, as far as they fit.
    """
    import struct  # noqa: PLC0415

    if len(patches) > 0xFFFF:
        raise ValueError("binary STL numbers patches in 16 bits; too many patches")
    header = ("FoamCAD patches: " + " ".join(name for name, _t in patches)).encode("ascii", "replace")
    facet = struct.Struct("<12fH")
    counts: dict[str, int] = {}
    with open(path, "wb") as handle:
        handle.write(header[:80].ljust(80, b" "))
        handle.write(struct.pack("<I", sum(len(t) for _n, t in patches)))
        for index, (name, triangles) in enumerate(patches):
            for tri in triangles:
                (ax, ay, az), (bx, by, bz), (cx, cy, cz) = tri
                handle.write(facet.pack(*facet_normal(tri), ax, ay, az, bx, by, bz, cx, cy, cz, index))
            counts[name] = counts.get(name, 0) + len(triangles)
    return counts


def write_obj(path: str, patches: list[tuple[str, list[Triangle]]], digits: int = 6,
              note: str = "units mm") -> dict[str, int]:
    """Wavefront OBJ with one ``g <name>`` group per patch.

    Vertices are shared within the file (welded on exact coordinates), so a
    closed surface stays closed for a reader that follows indices.
    """
    index: dict[Point, int] = {}
    vertices: list[Point] = []
    groups: list[tuple[str, list[tuple[int, int, int]]]] = []
    for name, triangles in patches:
        faces = []
        for tri in triangles:
            ids = []
            for point in tri:
                key = (round(point[0], digits), round(point[1], digits), round(point[2], digits))
                if key not in index:
                    index[key] = len(vertices) + 1
                    vertices.append(key)
                ids.append(index[key])
            faces.append(tuple(ids))
        groups.append((name, faces))

    counts: dict[str, int] = {}
    with open(path, "w", encoding="ascii", newline="\n") as handle:
        handle.write(f"# FoamCAD named-patch surface, {note}\n")
        for x, y, z in vertices:
            handle.write(f"v {_fmt(x, digits)} {_fmt(y, digits)} {_fmt(z, digits)}\n")
        for name, faces in groups:
            handle.write(f"g {name}\n")
            for a, b, c in faces:
                handle.write(f"f {a} {b} {c}\n")
            counts[name] = counts.get(name, 0) + len(faces)
    return counts


def write_edges_obj(path: str, polylines: list[list[Point]]) -> int:
    """Feature edges as an OBJ line set (``l`` records).

    OpenFOAM's edgeMesh reads this directly (surfaceFeatureExtract /
    snappyHexMesh ``features``), as do most viewers. Returns the segment count.
    """
    index: dict[Point, int] = {}
    vertices: list[Point] = []
    lines: list[list[int]] = []
    for polyline in polylines:
        ids = []
        for point in polyline:
            key = (round(point[0], 6), round(point[1], 6), round(point[2], 6))
            if key not in index:
                index[key] = len(vertices) + 1
                vertices.append(key)
            if not ids or ids[-1] != index[key]:
                ids.append(index[key])
        if len(ids) >= 2:
            lines.append(ids)

    segments = 0
    with open(path, "w", encoding="ascii", newline="\n") as handle:
        handle.write("# FoamCAD feature edges, units mm\n")
        for x, y, z in vertices:
            handle.write(f"v {_fmt(x)} {_fmt(y)} {_fmt(z)}\n")
        for ids in lines:
            for a, b in zip(ids, ids[1:]):
                handle.write(f"l {a} {b}\n")
                segments += 1
    return segments
