# SPDX-License-Identifier: LGPL-2.1-or-later
"""P2.1 / IO-1 / CR-15: DXF outline import into a Sketcher sketch, optionally extruding the closed regions.

``SKETCH.IMPORT.DXF`` reads a DXF (``dxf_parse``), plans the import (units, layer filter, cleanup, closed
regions and open chains: pure Python, shared with the dialog's preview), then in ONE facade command
creates a sketch on the chosen plane or planar face, adds the cleaned geometry, ties the joined endpoints
with Coincident constraints, refreshes the derived region through ``CAD.SKETCH.REGION.SYNC``'s own code
and, when asked, extrudes the selected closed regions (add or cut). One command is one undo step.

Cleanup rules (all reported, none silent):

- entities shorter than the merge tolerance are dropped (``zero_length_dropped``);
- duplicates (same curve, either direction) are dropped (``duplicates_dropped``);
- endpoints within the merge tolerance are joined; a join that closes a real gap is counted
  (``healed_gaps``) and tied with a Coincident constraint so the solver closes it;
- a connected group that is not a single simple loop (a gap, a T-junction, a spur) is an *open chain*;
  by default its geometry is imported as construction geometry so the closed loops still make regions.

Nesting: a loop inside a loop is a hole, inside a hole an island, to any depth (even depth = material).
"""

from __future__ import annotations

import math
import os
import shutil
from pathlib import Path

from . import dxf_geom as G
from .dxf_geom import Prim, endpoints, sample  # noqa: F401  (re-exported for callers and tests)
from .dxf_parse import Drawing, DwgError, DxfError, DxfRefusal, parse_dxf, unit_factor, UNIT_NAMES  # noqa: F401

OP = "SKETCH.IMPORT.DXF"
ANCHORS = ("origin", "center", "min")
OPEN_CHAINS = ("construction", "model")
DIRECTIONS = ("normal", "reverse")
OPERATIONS = ("add", "cut")
EXTRUDE_DIRECTIONS = ("auto", "normal", "reverse")
UNIT_CHOICES = ("auto",) + UNIT_NAMES
DEFAULT_TOLERANCE_MM = 0.01
_MAX_ENTITIES = 20000


# ------------------------------------------------------------------ reading (DXF, binary refusal, DWG converter)

_DWG_HELP = (
    "DWG needs an external converter, and FoamCAD does not bundle one. Install ODA File Converter or "
    "LibreDWG (dwg2dxf), then set the FOAMCAD_DWG_CONVERTER environment variable to the converter "
    "program (or put dwg2dxf on PATH). Or save the drawing as DXF from your CAD program.")


def _registry_oda_dirs():
    """Install folders of ODA File Converter recorded in the Windows uninstall registry (BUG-471)."""
    try:
        import winreg  # noqa: PLC0415 - Windows only
    except ImportError:
        return []
    found = []
    for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        for root in (r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall",
                     r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"):
            try:
                key = winreg.OpenKey(hive, root)
            except OSError:
                continue
            with key:
                for i in range(winreg.QueryInfoKey(key)[0]):
                    try:
                        with winreg.OpenKey(key, winreg.EnumKey(key, i)) as entry:
                            name = str(winreg.QueryValueEx(entry, "DisplayName")[0])
                            if name.startswith("ODA File Converter"):
                                found.append(str(winreg.QueryValueEx(entry, "InstallLocation")[0]))
                    except OSError:
                        continue
    return found


def find_dwg_converter(env=None, registry=None):
    """Path of a usable DWG converter or None: ``FOAMCAD_DWG_CONVERTER``, then dwg2dxf / ODAFileConverter on
    PATH, under Program Files, then where the Windows registry says ODA File Converter is installed.
    ``registry`` (a callable returning folders) defaults to the real registry only when ``env`` is not given."""
    if registry is None:
        registry = _registry_oda_dirs if env is None else (lambda: [])
    env = os.environ if env is None else env
    env = {str(key).upper(): value for key, value in env.items()}   # BUG-3211: names match in any case, as on Windows
    configured = (env.get("FOAMCAD_DWG_CONVERTER") or "").strip().strip('"')
    if configured:
        return configured if os.path.isfile(configured) else None
    path = env.get("PATH", "")
    for name in ("dwg2dxf", "ODAFileConverter"):
        found = shutil.which(name, path=path)
        if found:
            return found
    for root in (env.get("PROGRAMFILES"), env.get("PROGRAMFILES(X86)")):
        if root:
            for candidate in sorted(Path(root).glob("ODA/ODAFileConverter*/ODAFileConverter.exe")):
                return str(candidate)
    for folder in registry():
        candidate = os.path.join(folder.strip().strip('"'), "ODAFileConverter.exe")
        if os.path.isfile(candidate):
            return candidate
    return None


def convert_dwg(path, env=None):
    """DWG is never read here. Raises DwgError saying what to do (the product runs no external programs)."""
    converter = find_dwg_converter(env)
    name = os.path.basename(path)
    if converter is None:
        raise DwgError("%s is a DWG file. %s" % (name, _DWG_HELP))
    stem = os.path.splitext(name)[0]
    if os.path.basename(converter).lower().startswith("odafileconverter"):
        how = 'ODAFileConverter <input folder> <output folder> ACAD2018 DXF 0 1 "%s"' % name
    else:
        how = '"%s" -o "%s.dxf" "%s"' % (converter, stem, name)
    raise DwgError("%s is a DWG file. FoamCAD finds a converter (%s) but does not run external programs. Convert it "
                   "yourself, then import the DXF: %s" % (name, converter, how))


def read_any(path, env=None):
    """Drawing from an ASCII .dxf file; a .dwg is refused with converter guidance."""
    path = os.fspath(path)
    if not os.path.isfile(path):
        raise DxfRefusal("DXF file not found: %s" % path)
    data = Path(path).read_bytes()
    if data[:2] == b"AC" and data[2:6].isdigit():
        return convert_dwg(path, env)
    if path.lower().endswith(".dwg"):
        return convert_dwg(path, env)
    return parse_dxf(data)


# ------------------------------------------------------------------ planning (pure)


class ImportPlan:
    """Cleaned geometry in millimetres plus the closed/open classification."""

    def __init__(self):
        self.prims = []
        self.construction = []   # per prim: True when it belongs to an open chain
        self.clusters = []       # lists of (prim index, "start" | "end") sharing one joined point
        self.loops = []          # {"prims": [...], "polygon": [...], "area": float, "depth": int, "parent": int|None}
        self.chains = []         # lists of prim indices
        self.chain_ends = []     # per chain: the free (degree-1) end points
        self.regions = []        # {"index", "outer", "holes", "outer_area", "area", "bbox"}
        self.overlaps = []       # BUG-472: groups of loop indices whose outlines cross or touch without a shared endpoint
        self.cells = False       # True when ``regions`` are the cells of the crossing outlines (see _split_overlaps)
        self.sketch_constraints = None  # BUG-802: the file's FoamCAD constraint record, with the unit factor
        self.report = {}


def _positive(value, name):
    try:
        value = float(value)
    except (TypeError, ValueError):
        raise DxfRefusal("%s must be a number." % name) from None
    if not value > 0 or math.isinf(value):
        raise DxfRefusal("%s must be greater than zero." % name)
    return value


def _samples(prim):
    if prim.kind == "L":
        return 1
    if prim.kind == "E":
        return max(24, int(math.ceil(abs(prim.t1 - prim.t0) / G.TAU * 360)))
    return 256


def _bbox(prims):
    xs, ys = [], []
    for prim in prims:
        for x, y in sample(prim, 64 if prim.kind != "L" else 1):
            xs.append(x)
            ys.append(y)
    return (min(xs), min(ys), max(xs), max(ys)) if xs else (0.0, 0.0, 0.0, 0.0)


def _duplicate_key(prim, tol):
    s, e = endpoints(prim)
    mid = sample(prim, 2)[1]
    q = lambda p: (round(p[0] / tol), round(p[1] / tol))  # noqa: E731
    ends = tuple(sorted((q(s), q(e))))
    return (prim.kind, ends, q(mid))


class _Union:
    def __init__(self, n):
        self.parent = list(range(n))

    def find(self, i):
        while self.parent[i] != i:
            self.parent[i] = self.parent[self.parent[i]]
            i = self.parent[i]
        return i

    def join(self, a, b):
        a, b = self.find(a), self.find(b)
        if a != b:
            self.parent[max(a, b)] = min(a, b)


def _cluster_points(points, tol):
    """Union-find over points within ``tol`` (grid-hashed). Returns the root index per point."""
    union = _Union(len(points))
    cells = {}
    for i, (x, y) in enumerate(points):
        cells.setdefault((math.floor(x / tol), math.floor(y / tol)), []).append(i)
    for i, (x, y) in enumerate(points):
        cx, cy = math.floor(x / tol), math.floor(y / tol)
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for j in cells.get((cx + dx, cy + dy), ()):
                    if j > i and math.dist(points[i], points[j]) <= tol:
                        union.join(i, j)
    return [union.find(i) for i in range(len(points))]


def plan_import(drawing, units="auto", scale=1.0, tolerance=DEFAULT_TOLERANCE_MM, layers=None, origin=(0.0, 0.0),
                anchor="origin", open_chains="construction"):
    """Plan an import of ``drawing``. Raises DxfRefusal (unitless file without a unit, bad options)."""
    if anchor not in ANCHORS:
        raise DxfRefusal("anchor must be one of: %s." % ", ".join(ANCHORS))
    if open_chains not in OPEN_CHAINS:
        raise DxfRefusal("open_chains must be one of: %s." % ", ".join(OPEN_CHAINS))
    tol = _positive(tolerance, "tolerance")
    extra = _positive(scale, "scale")
    factor = unit_factor(units, drawing.insunits) * extra
    plan = ImportPlan()
    report = plan.report
    wanted = None if layers is None else set(layers)
    kept, filtered = [], {}
    for prim in drawing.prims:
        if wanted is not None and prim.layer not in wanted:
            filtered[prim.layer] = filtered.get(prim.layer, 0) + 1
        else:
            kept.append(G.scale2d(prim, factor))
    if len(kept) > _MAX_ENTITIES:
        raise DxfRefusal("This drawing has %d entities; the import limit is %d. Filter layers or split the drawing."
                         % (len(kept), _MAX_ENTITIES))
    # anchor / origin
    shift = (float(origin[0]), float(origin[1]))
    if kept and anchor != "origin":
        x0, y0, x1, y1 = _bbox(kept)
        base = ((x0 + x1) / 2.0, (y0 + y1) / 2.0) if anchor == "center" else (x0, y0)
        shift = (shift[0] - base[0], shift[1] - base[1])
    kept = [G.translate2d(p, *shift) for p in kept]

    # zero-length and duplicates
    zero = dup = 0
    unique, seen = [], set()
    for prim in kept:
        if not G.is_full_loop(prim) and G.length_estimate(prim) <= tol:
            zero += 1
            continue
        if G.is_full_loop(prim) and max(math.hypot(*prim.u), math.hypot(*prim.v)) <= tol:
            zero += 1
            continue
        key = _duplicate_key(prim, tol)
        if key in seen:
            dup += 1
            continue
        seen.add(key)
        unique.append(prim)

    # endpoint clustering
    nodes = []          # (prim index, "start"|"end", point)
    for index, prim in enumerate(unique):
        if G.is_full_loop(prim):
            continue
        s, e = endpoints(prim)
        nodes.append((index, "start", s))
        nodes.append((index, "end", e))
    roots = _cluster_points([n[2] for n in nodes], tol) if nodes else []
    members = {}
    for k, root in enumerate(roots):
        members.setdefault(root, []).append(k)
    healed = 0
    node_of = {}
    for root, ks in members.items():
        cx = sum(nodes[k][2][0] for k in ks) / len(ks)
        cy = sum(nodes[k][2][1] for k in ks) / len(ks)
        spread = max((math.dist(nodes[a][2], nodes[b][2]) for a in ks for b in ks), default=0.0)
        if spread > 1e-7:
            healed += 1
        for k in ks:
            node_of[(nodes[k][0], nodes[k][1])] = root
        for k in ks:
            index, which, _p = nodes[k]
            prim = unique[index]
            if prim.kind == "L":
                unique[index] = prim = prim.copy(**{("a" if which == "start" else "b"): (cx, cy)})
        if len(ks) >= 2:
            plan.clusters.append([(nodes[k][0], nodes[k][1]) for k in ks])
    plan.clusters.sort()

    # components -> loops / chains
    edges = []                      # (prim index, node a, node b) for non-full prims
    for index, prim in enumerate(unique):
        if G.is_full_loop(prim):
            continue
        edges.append((index, node_of[(index, "start")], node_of[(index, "end")]))
    node_ids = sorted({n for e in edges for n in e[1:]})
    position = {n: i for i, n in enumerate(node_ids)}
    union = _Union(len(node_ids))
    for _i, a, b in edges:
        union.join(position[a], position[b])
    components = {}
    for index, a, b in edges:
        components.setdefault(union.find(position[a]), []).append((index, a, b))
    degree = {}
    for _i, a, b in edges:
        degree[a] = degree.get(a, 0) + 1
        degree[b] = degree.get(b, 0) + 1

    loops, chains = [], []
    for index, prim in enumerate(unique):
        if G.is_full_loop(prim):
            loops.append({"prims": [index], "polygon": sample(prim, _samples(prim))[:-1]})
    for root in sorted(components):
        comp = components[root]
        if all(degree[n] == 2 for _i, a, b in comp for n in (a, b)):
            loops.append({"prims": [i for i, _a, _b in comp], "polygon": _walk(unique, comp)})
        else:
            chains.append(sorted(i for i, _a, _b in comp))

    construction = [False] * len(unique)
    if open_chains == "construction":
        for chain in chains:
            for i in chain:
                construction[i] = True
    plan.prims, plan.construction, plan.loops, plan.chains = unique, construction, loops, chains
    plan.sketch_constraints = drawing.sketch_constraints
    for chain in chains:
        free = []
        for i in chain:
            pair = endpoints(unique[i])
            for which, point in zip(("start", "end"), pair):
                if degree.get(node_of[(i, which)], 0) == 1:
                    free.append(point)
        plan.chain_ends.append(free)
    _nest(plan)
    plan.overlaps = _find_overlaps(plan, tol)
    if plan.overlaps:
        _split_overlaps(plan, tol)

    layers_kept = {}
    for prim in unique:
        layers_kept[prim.layer] = layers_kept.get(prim.layer, 0) + 1
    holes = (sum(_hole_count(r) for r in plan.regions)
             if plan.cells else sum(1 for loop in plan.loops if loop["depth"] % 2 == 1))
    report.update({
        "version": drawing.version,
        "units_source": "user" if str(units or "auto").lower() != "auto" else "$INSUNITS",
        "insunits": drawing.insunits,
        "factor": factor,
        "scale": extra,
        "tolerance": tol,
        "entities": len(unique),
        "closed_regions": len(plan.regions),
        "holes": holes,
        "open_chains": len(chains),
        "open_entities": sum(len(c) for c in chains),
        "duplicates_dropped": dup,
        "zero_length_dropped": zero,
        "healed_gaps": healed,
        "unsupported": dict(drawing.unsupported),
        "filtered_out": filtered,
        "layers": layers_kept,
        "all_layers": dict(drawing.layers),
        "bbox": _bbox(unique) if unique else None,
        "area": sum(r["area"] for r in plan.regions),
        "open_chains_as": open_chains,
        "overlapping_loops": sum(len(group) for group in plan.overlaps),
        "overlap_groups": len(plan.overlaps),
        "split_regions": plan.cells,
        "open_gap_mm": open_chain_gap(plan.chain_ends),  # BUG-3874
    })
    return plan


def open_chain_gap(chain_ends):
    """BUG-3874: the merge tolerance that would close every open chain -- the largest over chains of each chain's
    smallest gap between two of its free ends -- or None (no chain with two free ends: a spur or T-junction)."""
    worst = None
    for free in chain_ends:
        gaps = [math.dist(free[a], free[b]) for a in range(len(free)) for b in range(a + 1, len(free))]
        if gaps and (worst is None or min(gaps) > worst):
            worst = min(gaps)
    return worst


def open_chain_note(report) -> str:
    """BUG-3874: an import that kept open chains as construction lines says so, since those lines are not
    shown outside sketch edit, and what merge tolerance would close them; "" when there are none."""
    chains = int(report.get("open_chains") or 0)
    if not chains or report.get("open_chains_as", "construction") != "construction":
        return ""
    text = ("%d open chain(s) came in as construction lines, which are not shown outside sketch edit and make no "
            "region" % chains)
    gap = report.get("open_gap_mm")
    if gap:
        text += ("; the gap is %.4g mm (merge tolerance %.4g mm): raise the merge tolerance to at least %.4g mm to "
                 "close it" % (gap, float(report.get("tolerance") or 0.0), gap * 1.01))
    return text


def _seg_distance(p, q, r, s):
    """Smallest distance between segments pq and rs (0 when they cross)."""
    def cross(a, b):
        return a[0] * b[1] - a[1] * b[0]

    d1, d2 = (q[0] - p[0], q[1] - p[1]), (s[0] - r[0], s[1] - r[1])
    den = cross(d1, d2)
    if abs(den) > 1e-18:
        t = cross((r[0] - p[0], r[1] - p[1]), d2) / den
        u = cross((r[0] - p[0], r[1] - p[1]), d1) / den
        if 0.0 <= t <= 1.0 and 0.0 <= u <= 1.0:
            return 0.0

    def point_segment(a, b, c):
        vx, vy = c[0] - b[0], c[1] - b[1]
        length2 = vx * vx + vy * vy
        t = 0.0 if length2 == 0 else max(0.0, min(1.0, ((a[0] - b[0]) * vx + (a[1] - b[1]) * vy) / length2))
        return math.hypot(a[0] - (b[0] + t * vx), a[1] - (b[1] + t * vy))

    return min(point_segment(p, r, s), point_segment(q, r, s), point_segment(r, p, q), point_segment(s, p, q))


def _loops_touch(a, b, tol):
    """True when two loop outlines cross, touch or come within ``tol`` of each other."""
    ax0, ay0, ax1, ay1 = a["bbox"]
    bx0, by0, bx1, by1 = b["bbox"]
    if ax1 < bx0 - tol or bx1 < ax0 - tol or ay1 < by0 - tol or by1 < ay0 - tol:
        return False
    pa, pb = a["polygon"], b["polygon"]
    for i in range(len(pa)):
        p, q = pa[i], pa[(i + 1) % len(pa)]
        lx0, lx1 = min(p[0], q[0]) - tol, max(p[0], q[0]) + tol
        ly0, ly1 = min(p[1], q[1]) - tol, max(p[1], q[1]) + tol
        for j in range(len(pb)):
            r, s = pb[j], pb[(j + 1) % len(pb)]
            if max(r[0], s[0]) < lx0 or min(r[0], s[0]) > lx1 or max(r[1], s[1]) < ly0 or min(r[1], s[1]) > ly1:
                continue
            if _seg_distance(p, q, r, s) <= tol:
                return True
    return False


def _find_overlaps(plan, tol):
    """BUG-472: groups of loops that cross or touch without sharing a joined endpoint.

    Loops that share an endpoint are one connected component and never get here; these are the outlines
    drawn on top of each other (a bracket over a plate, two rectangles that overlap, a T-junction). Each
    group is split into the cells of the arrangement by ``_split_overlaps``.
    """
    loops = plan.loops
    union = _Union(len(loops))
    touching = set()
    for i in range(len(loops)):
        for j in range(i + 1, len(loops)):
            if _loops_touch(loops[i], loops[j], tol):
                union.join(i, j)
                touching.update((i, j))
    groups = {}
    for i in sorted(touching):
        groups.setdefault(union.find(i), []).append(i)
    return [sorted(g) for _r, g in sorted(groups.items())]


def region_faces(wires, tol=1e-6):
    """Planar faces of closed ``wires`` as region dicts (face, area, outer_area, holes, bbox), largest first.

    Outlines that do not touch nest by containment (inside one is a hole, inside that an island). Outlines
    that cross or touch are split into the cells of their arrangement, each its own region, so that an
    overlap is neither extruded twice nor refused. Needs FoamCAD.
    """
    import Part  # noqa: PLC0415

    closed = [w for w in wires if w.isClosed()]
    if not closed:
        return []
    faces = [Part.Face(w) for w in closed]
    n = len(closed)
    union = _Union(n)
    for i in range(n):
        for j in range(i + 1, n):
            bi, bj = closed[i].BoundBox, closed[j].BoundBox
            if bi.XMax + tol < bj.XMin or bj.XMax + tol < bi.XMin or bi.YMax + tol < bj.YMin or bj.YMax + tol < bi.YMin:
                continue
            if closed[i].distToShape(closed[j])[0] <= tol:
                union.join(i, j)
    clusters = {}
    for i in range(n):
        clusters.setdefault(union.find(i), []).append(i)
    clusters = [clusters[r] for r in sorted(clusters)]
    if all(len(c) == 1 for c in clusters):
        pieces = list(Part.makeFace(closed, "Part::FaceMakerBullseye").Faces)
    else:
        # element: (fill faces for containment tests, region cells before holes are cut out)
        elements = []
        for members in clusters:
            if len(members) == 1:
                elements.append(([faces[members[0]]], [faces[members[0]]]))
                continue
            first, rest = faces[members[0]], [faces[m] for m in members[1:]]
            cells = list(first.generalFuse(rest, tol)[0].Faces)
            fused = first.fuse(rest).removeSplitter()
            elements.append((list(fused.Faces), cells))
        areas = [sum(f.Area for f in fill) for fill, _c in elements]

        def probe(index):
            return elements[index][1][0].Vertexes[0].Point

        parent, depth = [], []
        for i in range(len(elements)):
            holders = [k for k in range(len(elements)) if k != i and areas[k] > areas[i]
                       and any(f.isInside(probe(i), tol, False) for f in elements[k][0])]
            parent.append(min(holders, key=lambda k: areas[k]) if holders else None)
            depth.append(len(holders))
        pieces = []
        for i, (_fill, cells) in enumerate(elements):
            if depth[i] % 2:
                continue
            holes = [f for k in range(len(elements)) if parent[k] == i and depth[k] % 2
                     for f in elements[k][0]]
            for cell in cells:
                shape = cell.cut(Part.makeCompound(holes)) if holes else cell
                pieces.extend(shape.Faces)
    out = []
    for face in pieces:
        box = face.BoundBox
        outer = abs(Part.Face(face.OuterWire).Area)
        centre = face.CenterOfMass
        out.append({"face": face, "area": face.Area, "outer_area": outer, "holes": len(face.Wires) - 1,
                    "center": (centre.x, centre.y),
                    "bbox": (box.XMin, box.YMin, box.XMax, box.YMax)})
    out.sort(key=lambda r: (-round(r["outer_area"], 6), round(r["bbox"][0], 6), round(r["bbox"][1], 6)))
    return out


def _split_overlaps(plan, tol):
    """Replace ``plan.regions`` by the arrangement cells when outlines overlap (needs FoamCAD, else a note)."""
    try:
        import FoamApp  # noqa: PLC0415
        import Part  # noqa: PLC0415
    except ImportError:
        plan.report["split_note"] = "overlapping outlines are split into regions inside FoamCAD only"
        return
    try:
        wires = []
        for loop in plan.loops:
            edges = [_build_geometry(plan.prims[i], FoamApp, Part)[0].toShape() for i in loop["prims"]]
            groups = Part.sortEdges(edges)
            if len(groups) != 1:
                return
            wires.append(Part.Wire(groups[0]))
        cells = region_faces(wires, max(tol, 1e-6))
    except Exception as exc:  # noqa: BLE001 - a drawing OCC cannot split keeps the nesting-only plan
        plan.report["split_note"] = "overlapping outlines could not be split: %s" % exc
        return
    plan.regions = [{"index": k, "outer": None, "holes": c["holes"], "outer_area": c["outer_area"],
                     "area": c["area"], "bbox": c["bbox"], "center": c["center"]} for k, c in enumerate(cells)]
    plan.cells = True


def _walk(prims, comp):
    """Ordered polygon around a simple cycle given as (prim, node a, node b) edges."""
    by_node = {}
    for edge in comp:
        by_node.setdefault(edge[1], []).append(edge)
        if edge[2] != edge[1]:
            by_node.setdefault(edge[2], []).append(edge)
    first = comp[0]
    used = {first[0]}
    polygon = list(sample(prims[first[0]], _samples(prims[first[0]]))[:-1])
    node = first[2]
    while len(used) < len(comp):
        nxt = next((e for e in by_node[node] if e[0] not in used), None)
        if nxt is None:
            break
        used.add(nxt[0])
        pts = sample(prims[nxt[0]], _samples(prims[nxt[0]]))
        if nxt[1] == node:
            node = nxt[2]
        else:
            pts = pts[::-1]
            node = nxt[1]
        polygon.extend(pts[:-1])
    return polygon


def _centroid(polygon):
    """The centre of a polygon's area."""
    x0, y0 = polygon[0]
    twice = cx = cy = 0.0
    for (ax, ay), (bx, by) in zip(polygon, polygon[1:] + polygon[:1]):
        ax, ay, bx, by = ax - x0, ay - y0, bx - x0, by - y0
        cross = ax * by - bx * ay
        twice += cross
        cx += (ax + bx) * cross
        cy += (ay + by) * cross
    return (x0 + cx / (3 * twice), y0 + cy / (3 * twice)) if twice else (x0, y0)


def _nest(plan):
    loops = plan.loops
    for loop in loops:
        loop["area"] = abs(G.polygon_area(loop["polygon"]))
        xs = [p[0] for p in loop["polygon"]]
        ys = [p[1] for p in loop["polygon"]]
        loop["bbox"] = (min(xs), min(ys), max(xs), max(ys))
    for i, loop in enumerate(loops):
        poly = loop["polygon"]
        step = max(1, len(poly) // 16)
        probes = poly[::step][:16]
        parents = []
        for j, other in enumerate(loops):
            if j == i or other["area"] <= loop["area"]:
                continue
            ox0, oy0, ox1, oy1 = other["bbox"]
            lx0, ly0, lx1, ly1 = loop["bbox"]
            if lx0 < ox0 - 1e-9 or ly0 < oy0 - 1e-9 or lx1 > ox1 + 1e-9 or ly1 > oy1 + 1e-9:
                continue
            inside = sum(1 for p in probes if G.point_in_polygon(p, other["polygon"]))
            if inside * 2 > len(probes):
                parents.append(j)
        loop["ancestors"] = parents
        loop["parent"] = min(parents, key=lambda j: loops[j]["area"]) if parents else None
        loop["depth"] = len(parents)
    regions = []
    for i, loop in enumerate(loops):
        if loop["depth"] % 2:
            continue
        holes = [j for j, other in enumerate(loops) if other["parent"] == i and other["depth"] % 2 == 1]
        area = loop["area"] - sum(loops[j]["area"] for j in holes)
        parts = [(loop["area"], _centroid(loop["polygon"]))] + [(-loops[j]["area"], _centroid(loops[j]["polygon"]))
                                                                for j in holes]
        center = tuple(sum(a * c[k] for a, c in parts) / (area or 1.0) for k in (0, 1))
        regions.append({"outer": i, "holes": holes, "outer_area": loop["area"], "area": area, "bbox": loop["bbox"],
                        "center": center})
    regions.sort(key=lambda r: (-round(r["outer_area"], 6), round(r["bbox"][0], 6), round(r["bbox"][1], 6)))
    for index, region in enumerate(regions):
        region["index"] = index
    plan.regions = regions


def hidden_layers(drawing):
    """BUG-4864: the layers with entities that are switched off or frozen in the drawing, sorted."""
    hidden = {name.upper() for name, state in drawing.layer_state.items() if state["off"] or state["frozen"]}
    return sorted(name for name in drawing.layers if name.upper() in hidden)


def preview_dxf(path, units="auto", **options):
    """Report for the dialog: the plan's report plus region rows, or {"error": message} on refusal."""
    try:
        drawing = read_any(path)
    except DxfRefusal as exc:
        return {"error": str(exc), "refusal": True}
    base = {"version": drawing.version, "insunits": drawing.insunits, "layers": dict(drawing.layers),
            "layer_state": dict(drawing.layer_state), "unsupported": dict(drawing.unsupported),
            "units_declared": drawing.insunits in _declared_codes(), "hidden_layers": hidden_layers(drawing),
            "notes": list(drawing.notes)}
    try:
        plan = plan_import(drawing, units=units, **options)
    except DxfRefusal as exc:
        base.update({"error": str(exc), "refusal": True})
        return base
    base.update(plan.report)
    base["regions"] = [{"index": r["index"], "area": r["area"], "holes": _hole_count(r), "bbox": r["bbox"],
                        "center": r["center"]}
                       for r in plan.regions]
    return base


def _hole_count(region):
    holes = region["holes"]
    return holes if isinstance(holes, int) else len(holes)


def _declared_codes():
    from .dxf_parse import _BY_CODE  # noqa: PLC0415
    return set(_BY_CODE)


# ------------------------------------------------------------------ sketch building (needs FoamCAD)

_ABSENT_REF = -2000
_PASS_THROUGH = ("plane", "support", "support_ref", "support_face", "offset", "position")


def _build_geometry(prim, FoamApp, Part):
    """(Part geometry, swapped) -- swapped when the sketch's start is the primitive's end."""
    V = FoamApp.Vector
    if prim.kind == "L":
        return Part.LineSegment(V(prim.a[0], prim.a[1], 0), V(prim.b[0], prim.b[1], 0)), False
    if prim.kind == "E":
        swapped = prim.u[0] * prim.v[1] - prim.u[1] * prim.v[0] < 0
        center, major, minor_len, t0, t1 = G.normalize_ellipse(prim)
        major_len = math.hypot(*major)
        full = G.is_full_loop(prim)
        if abs(major_len - minor_len) <= 1e-9 * major_len:
            angle = math.atan2(major[1], major[0])
            circle = Part.Circle(V(center[0], center[1], 0), V(0, 0, 1), major_len)
            if full:
                return circle, False
            return Part.ArcOfCircle(circle, angle + t0, angle + t1), swapped
        axis = (major[0] / major_len, major[1] / major_len)
        side = (-axis[1], axis[0])
        c = V(center[0], center[1], 0)
        ellipse = Part.Ellipse(c + V(major[0], major[1], 0), c + V(side[0] * minor_len, side[1] * minor_len, 0), c)
        if full:
            return ellipse, False
        return Part.ArcOfEllipse(ellipse, t0, t1), swapped
    curve = Part.BSplineCurve()
    if prim.poles:
        unique, mults = [], []
        for k in prim.knots:
            if unique and abs(unique[-1] - k) < 1e-12:
                mults[-1] += 1
            else:
                unique.append(k)
                mults.append(1)
        poles = [V(x, y, 0) for x, y in prim.poles]
        curve.buildFromPolesMultsKnots(poles, mults, unique, False, prim.degree, prim.weights or [1.0] * len(poles))
    else:
        curve.interpolate([V(x, y, 0) for x, y in prim.fit])
    return curve, False


def _refuse_open_enclosing(plan):
    """BUG-570: an open outline that would bound closed loops must not be extruded as if it were absent.

    With the outline open, the loops inside it nest as outer regions, so extruding would turn the holes
    into solid material and drop the outline. Refuse, naming the gap and the tolerance that heals it.
    """
    from .handlers import GeometryError  # noqa: PLC0415
    for chain, free in zip(plan.chains, plan.chain_ends):
        pts = [q for i in chain for q in sample(plan.prims[i], 8)]
        x0, y0 = min(p[0] for p in pts), min(p[1] for p in pts)
        x1, y1 = max(p[0] for p in pts), max(p[1] for p in pts)
        inside = [loop for loop in plan.loops
                  if loop["bbox"][0] >= x0 - 1e-9 and loop["bbox"][1] >= y0 - 1e-9
                  and loop["bbox"][2] <= x1 + 1e-9 and loop["bbox"][3] <= y1 + 1e-9]
        if not inside:
            continue
        gap, where = None, None
        for a in range(len(free)):
            for b in range(a + 1, len(free)):
                d = math.dist(free[a], free[b])
                if gap is None or d < gap:
                    gap, where = d, ((free[a][0] + free[b][0]) / 2.0, (free[a][1] + free[b][1]) / 2.0)
        if gap is None:
            where = free[0] if free else ((x0 + x1) / 2.0, (y0 + y1) / 2.0)
        hint = ("Raise the merge tolerance to at least %.4g mm to close it, or fix the drawing." % (gap * 1.01)
                if gap is not None else "Close the outline in the drawing.")
        raise GeometryError(
            f"{OP}: the outline of {len(chain)} {'entity' if len(chain) == 1 else 'entities'} is open "
            f"({f'gap of {gap:.4g} mm ' if gap is not None else ''}at about ({where[0]:.4g}, {where[1]:.4g}) mm) and "
            f"encloses {len(inside)} closed loop(s) that would be extruded as solid material instead of holes. {hint!s}")


def sketch_regions(sketch, tol=1e-6):
    """The closed regions of ``sketch`` as ``region_faces`` gives them, in the sketch's own frame: that is how the
    plan numbered them (BUG-4829: sorted by global X and Y they came in another order on a turned plane)."""
    from .sketch_surface import local_shape  # noqa: PLC0415

    return region_faces(local_shape(sketch).Wires, tol)


def _same_place(region, regions):
    """The one of ``regions`` that lies where the plan's ``region`` does (areas of sampled curves differ a little
    from the exact ones, so numbers alone could swap two regions of one size)."""
    def gap(other):
        return (math.dist(region["center"], other["center"]) + math.dist(region["bbox"], other["bbox"])
                + abs(math.sqrt(region["area"]) - math.sqrt(other["area"])))

    return min(regions, key=gap)


def _proxy(ctx, params):
    """A context whose command carries ``params`` and shares every result list with ``ctx``."""
    import dataclasses  # noqa: PLC0415

    class _Shim:
        def __init__(self, base, command):
            object.__setattr__(self, "_base", base)
            object.__setattr__(self, "command", command)

        def __getattr__(self, name):
            return getattr(self._base, name)

    return _Shim(ctx, dataclasses.replace(ctx.command, params=params))


def populate_sketch(ctx, sketch, plan) -> dict:
    """Add the plan's geometry (model first, then construction) and the joined-endpoint Coincident constraints.

    Returns ``{plan primitive index: (sketch geometry index, swapped)}``. Shared by import and reimport.
    """
    from .handlers import _foamcad  # noqa: PLC0415

    FoamApp = _foamcad()
    import Part  # noqa: PLC0415
    import Sketcher  # noqa: PLC0415

    model_ids, construction_ids = [], []
    positions = {}
    for index, prim in enumerate(plan.prims):
        (construction_ids if plan.construction[index] else model_ids).append(index)
    for group, flag in ((model_ids, False), (construction_ids, True)):
        if not group:
            continue
        built = [_build_geometry(plan.prims[i], FoamApp, Part) for i in group]
        first = sketch.addGeometry([b[0] for b in built], flag)
        first = first[0] if isinstance(first, (list, tuple)) else first - len(built) + 1
        for offset, (i, (_geo, swapped)) in enumerate(zip(group, built)):
            positions[i] = (first + offset, swapped)
    constraints = []
    for cluster in plan.clusters:
        ends = []
        for index, which in cluster:
            if index not in positions:
                continue
            geo, swapped = positions[index]
            if plan.prims[index].kind == "E":
                pos = 1 if (which == "start") != swapped else 2
            else:
                pos = 1 if which == "start" else 2
            ends.append((geo, pos))
        distinct, seen_geo = [], set()
        for end in ends:
            if end[0] not in seen_geo:
                seen_geo.add(end[0])
                distinct.append(end)
        ends = distinct
        for other in ends[1:]:
            constraints.append(Sketcher.Constraint("Coincident", ends[0][0], ends[0][1], other[0], other[1]))
    if constraints:
        sketch.addConstraint(constraints)
        if sketch.solve() != 0:
            sketch.deleteAllConstraints()
            ctx.warnings.append("%s: the joined endpoints could not be constrained; the geometry was imported "
                                "without coincident constraints." % OP)
    if plan.sketch_constraints:
        plan.report["constraints_restored"] = restore_constraints(ctx, sketch, plan, positions)
    return positions


def restore_constraints(ctx, sketch, plan, positions) -> dict:
    """BUG-802: re-create the sketch constraints a FoamCAD export carried as XDATA on the imported geometry.

    Each is added on its own and kept only if the solver still converges (a joined-endpoint Coincident the
    import already made, or one a heal made redundant, is skipped rather than failing the lot). Lengths follow
    the import's unit factor relative to the export's. Returns ``{"restored", "skipped", "reasons"}``.
    """
    import Sketcher  # noqa: PLC0415

    record = plan.sketch_constraints
    ratio = float(plan.report.get("factor", 1.0)) / float(record.get("f", 1.0) or 1.0)
    where = {}        # exported geometry index -> (new geometry index, exported reversed, imported swapped)
    for index, prim in enumerate(plan.prims):
        if prim.tag is not None and index in positions and prim.tag[0] not in where:
            where[prim.tag[0]] = (positions[index][0], prim.tag[1], positions[index][1])
    restored, reasons = 0, {}

    def skip(why):
        reasons[why] = reasons.get(why, 0) + 1

    def locate(geo, pos):
        if geo < 0:
            return geo, pos
        new, exported, swapped = where[geo]
        if pos in (1, 2):
            at_end = (pos == 1) == exported          # a reversed arc was written from its end to its start
            pos = (1 if swapped else 2) if at_end else (2 if swapped else 1)
        return new, pos

    for row in record.get("c", ()):
        kind, g1, p1, g2, p2, g3, p3, value, driving, name = row
        if any(g != _ABSENT_REF and g >= 0 and g not in where for g in (g1, g2, g3)):
            skip("geometry dropped or merged by the import")
            continue
        args = [kind]
        for g, p in ((g1, p1), (g2, p2), (g3, p3)):
            if g == _ABSENT_REF:
                continue
            g, p = locate(g, p)
            args.append(g)
            if p:
                args.append(p)
        if kind in ("Distance", "DistanceX", "DistanceY", "Radius", "Diameter"):
            args.append(value * ratio)
        elif kind == "Angle":
            args.append(value)
        try:
            number = sketch.addConstraint(Sketcher.Constraint(*args))
        except (TypeError, ValueError, RuntimeError):
            skip("constraint form not accepted")
            continue
        if not driving:
            sketch.setDriving(number, False)
        if sketch.solve() != 0:
            sketch.delConstraint(number)
            skip("redundant or conflicting once imported")
            continue
        if name:
            try:
                sketch.renameConstraint(number, name)
            except (TypeError, ValueError, RuntimeError):
                pass
        restored += 1
    return {"restored": restored, "skipped": sum(reasons.values()), "reasons": reasons}


def import_dxf(ctx) -> None:
    """SKETCH.IMPORT.DXF: see the module docstring."""
    from ..facade.envelope import EntityRef, OperationArtifact  # noqa: PLC0415
    from . import features as _features, handlers as _handlers  # noqa: PLC0415
    from .handlers import GeometryError, _doc, _foamcad, _object, _recompute, _record  # noqa: PLC0415
    from .units import UnitError, to_mm, to_scalar  # noqa: PLC0415

    params = ctx.command.params
    path = params.get("file")
    if not path:
        raise GeometryError("%s requires parameter 'file' (a .dxf or .dwg path)" % OP)

    def length(key, default):
        value = params.get(key)
        try:
            return default if value is None else to_mm(value)
        except UnitError as exc:
            raise GeometryError("%s: %s: %s" % (OP, key, exc)) from None

    try:
        origin = params.get("origin")
        if origin is None:
            origin = (0.0, 0.0)
        else:
            if len(origin) != 2:
                raise GeometryError("%s: origin must be [x, y]" % OP)
            origin = (to_mm(origin[0]), to_mm(origin[1]))
        scale = 1.0 if params.get("scale") is None else to_scalar(params["scale"], bare_ok=True)
        tolerance = length("tolerance", DEFAULT_TOLERANCE_MM)
        drawing = read_any(path)
        plan = plan_import(drawing, units=params.get("units", "auto"), scale=scale, tolerance=tolerance,
                           layers=params.get("layers"), origin=origin, anchor=params.get("anchor", "origin"),
                           open_chains=params.get("open_chains", "construction"))
    except (DxfRefusal, UnitError) as exc:
        raise GeometryError("%s: %s" % (OP, exc)) from None
    if not plan.prims:
        summary = ", ".join("%d %s" % (n, k) for k, n in plan.report["unsupported"].items())
        raise GeometryError("%s: nothing to import from %s after the layer filter and cleanup%s." % (
            OP, os.path.basename(str(path)), (" (not imported: %s)" % summary) if summary else ""))

    extrude = bool(params.get("extrude", False))
    operation = str(params.get("extrude_operation", "add")).lower()
    direction = str(params.get("extrude_direction", "auto")).lower()
    selected = params.get("extrude_regions")
    distance = None
    if extrude:
        if operation not in OPERATIONS:
            raise GeometryError("%s: extrude_operation must be 'add' or 'cut'" % OP)
        if direction not in DIRECTIONS + ("auto",):
            raise GeometryError("%s: extrude_direction must be 'normal' or 'reverse'" % OP)
        if params.get("extrude_distance") is None:
            raise GeometryError("%s: extrude needs extrude_distance (a positive length)" % OP)
        distance = to_mm(params["extrude_distance"])
        if not distance > 0:
            raise GeometryError("%s: extrude_distance must be greater than zero" % OP)
        if not plan.regions:
            raise GeometryError(
                "%s: there is no closed region to extrude (%d open chain(s)). Raise the merge tolerance to heal "
                "gaps up to that size, or fix the drawing." % (OP, plan.report["open_chains"]))
        _refuse_open_enclosing(plan)
        if selected is not None:
            bad = [i for i in selected if not isinstance(i, int) or not 0 <= i < len(plan.regions)]
            if bad or not selected:
                raise GeometryError("%s: extrude_regions must be indices 0..%d, got %r" % (
                    OP, len(plan.regions) - 1, selected))

    FoamApp = _foamcad()
    from .sketch_surface import chosen_regions  # noqa: PLC0415

    doc = _doc(ctx)
    sketch_params = {k: params[k] for k in _PASS_THROUGH if params.get(k) is not None}
    sketch_params["name"] = params.get("name", "DXFSketch")
    before = len(ctx.created)
    # Fetched by name: the sketch and region handlers read their own parameters (station, source...) from the
    # proxy built here, not from this op's declared parameters.
    getattr(_handlers, "create_sketch")(_proxy(ctx, sketch_params))
    sketch = _object(ctx, ctx.created[before].identifier)

    populate_sketch(ctx, sketch, plan)
    from ..publish.reimport import dxf_settings, remember_source  # noqa: PLC0415
    # D-B027-7, BUG-4762: Update from File starts from the file this sketch came from and how it was read
    remember_source(sketch, path, dxf_settings(params.get("units", "auto"), scale, tolerance, params.get("layers"),
                                               origin, params.get("anchor", "origin"),
                                               params.get("open_chains", "construction")))
    _recompute(ctx, sketch)
    _record(ctx, sketch, created=False)
    ctx.modified.append(EntityRef("object", sketch.Name))

    notes = [open_chain_note(plan.report)] + list(drawing.notes)
    hidden = hidden_layers(drawing) if params.get("layers") is None else []
    if hidden:
        notes.append("layers that are off or frozen in the drawing were imported too: %s (name the wanted ones in "
                     "'layers' to leave them out)" % ", ".join(hidden))
    ctx.warnings.extend("%s: %s" % (OP, note) for note in notes if note)
    result = dict(plan.report)
    result.update({"sketch": sketch.Name, "file": os.path.basename(str(path)),
                   "regions": [{"index": r["index"], "area": r["area"], "holes": _hole_count(r)} for r in plan.regions]})

    sync = bool(params.get("sync_regions", not extrude))
    if sync and plan.regions:
        prior = {obj.Name for obj in doc.Objects}
        getattr(_features, "sync_sketch_regions")(_proxy(ctx, {"source": sketch.Name}))
        made = [obj.Name for obj in doc.Objects if obj.Name not in prior]
        result["region_objects"] = made

    if extrude:
        tol = max(tolerance, 1e-6)
        faces = sketch_regions(sketch, tol)
        if len(faces) != len(plan.regions):
            raise GeometryError(
                "%s: the sketch produced %d closed region(s) but the file analysis found %d; nothing was changed. "
                "The drawing has touching or overlapping outlines; clean it in the CAD program or raise the merge "
                "tolerance." % (OP, len(faces), len(plan.regions)))
        chosen = list(range(len(faces))) if selected is None else sorted(set(selected))
        normal = sketch.Placement.Rotation.multVec(FoamApp.Vector(0, 0, 1))
        sign = 1.0
        if direction == "reverse" or (direction == "auto" and operation == "cut"):
            sign = -1.0
        if len(chosen) == len(faces) and not plan.cells:
            base = sketch
        else:
            every = len(chosen) == len(faces)
            picked = faces if every else [_same_place(plan.regions[i], faces) for i in chosen]
            base = chosen_regions(doc, sketch, [r["face"] for r in picked], tol, every)  # BUG-4847
            _recompute(ctx, base)
            _record(ctx, base)
        feature = doc.addObject("Part::Extrusion", params.get("extrude_name", "DXFExtrude"))
        feature.Base = base
        feature.DirMode = "Custom"
        feature.Dir = normal * sign
        symmetric = bool(params.get("extrude_symmetric", False))
        feature.LengthFwd = distance  # Part::Extrusion splits a symmetric length over both sides
        feature.Symmetric = symmetric
        feature.Solid = True
        _recompute(ctx, feature)
        if not feature.Shape.Solids:
            raise GeometryError("%s: the extrusion produced no solid." % OP)
        final = feature
        if operation == "cut":
            target = params.get("extrude_target")
            if target is None:
                support = getattr(sketch, "AttachmentSupport", None)
                target = support[0][0].Name if support else None
            if target is None:
                raise GeometryError("%s: a cut needs extrude_target (the solid to cut), or a face as the target "
                                    "plane." % OP)
            body = _object(ctx, str(target))
            cut = doc.addObject("Part::Cut", params.get("extrude_name", "DXFCut"))
            cut.Base = body
            cut.Tool = feature
            _recompute(ctx, cut)
            if not cut.Shape.Solids:
                raise GeometryError("%s: the cut removed everything from %s." % (OP, body.Name))
            _record(ctx, feature)
            try:
                feature.Visibility = False
                body.Visibility = False
            except Exception:
                pass
            final = cut
        _record(ctx, final)
        if base is sketch:
            try:
                sketch.Visibility = False
            except Exception:
                pass
        result.update({"extrusion": final.Name, "extrude_regions": chosen, "extrude_volume": final.Shape.Volume})
    ctx.artifacts.append(OperationArtifact(kind="dxf_import", payload=result))


DXF_IMPORT_HANDLERS = {OP: import_dxf}
