# SPDX-License-Identifier: LGPL-2.1-or-later
"""B2 FT-4: centreline, thin, cut, merge-faces, seam and interior-tangent lofts for ``CAD.LOFT``.

- ``centerline``: the sections are swept along the curve (a multi-section ``Part::Sweep``,
  spike S8); they keep their own orientation, so draw them normal to the curve. The sweep's
  orientation mode, transition, scale law, twist law and one guide apply as on CAD.SWEEP (E4, E5 BUG-926):
  with several sections the law acts on the section blended between them (``sweep_laws.law_sweep_multi``).
- ``thin``: the wall of a plain loft, one loft per offset loop (see ``feature_post``). Start/end
  conditions, seams and interior sections apply to each offset loop's loft; non-planar sections
  give a plain loft surface offset into the wall (E4, BUG-924).
- ``cut``: the loft is removed from a body.  ``merge_faces``: ``Part::Refine`` afterwards.
- ``seams``: one vertex per section; each closed section's wire restarts there
  (``SeamSectionFeature``) and the loft keeps those starts as its seam.  ``Part::Loft``
  realigns the starts of its sections (OCCT's compatibility check), so a picked seam is
  built by the SM-22 fitted loft, which keeps them; the section fit is reported.
- ``interior``: interior sections crossed normal to their plane (an interior tangent
  flag on the SM-22 loft), or tangent to a face the section lies on (``face``, E4); the
  crossing angle is reported. Sections with equal edge counts are lofted exactly (E4).
"""

from __future__ import annotations

from . import feature_post as post
from .handlers import (GeometryError, HandlerContext, _doc, _hide_consumed, _object, _record,
                       _recompute)
from .units import to_scalar

OP = "CAD.LOFT"
EXTRA_KEYS = ("centerline", "cut", "thin", "merge_faces", "seams", "interior")
#: CAD.SWEEP options a centerline loft honours (E4, BUG-926; twist, twist_turns and guide: E5 BUG-926).
CENTERLINE_SWEEP_KEYS = ("mode", "frenet", "binormal", "auxiliary", "scale", "twist", "twist_turns", "guide")
#: Keys that only mean something to the plain Part::Loft or the fitted loft they are refused with.
PLAIN_ONLY = ("ruled", "closed", "max_degree", "normalize")


def wanted(params) -> bool:
    return any(params.get(k) is not None and params.get(k) is not False for k in EXTRA_KEYS)


# ------------------------------------------------------------------ seams


class SeamSectionFeature:
    """FeaturePython: a closed section's wire restarted at the picked vertex (Seam)."""

    def __init__(self, obj):
        obj.Proxy = self

    @staticmethod
    def setup(obj, section, vertex: str):
        obj.addProperty("App::PropertyLinkSub", "Seam", "Section", "The vertex the section starts at")
        obj.Seam = (section, [vertex])
        SeamSectionFeature(obj)

    def execute(self, obj):
        import Part  # noqa: PLC0415

        from .sweep_laws import as_wire  # noqa: PLC0415

        link, subs = obj.Seam[0], list(obj.Seam[1])
        wire = as_wire(link.Shape)
        if wire is None or not wire.isClosed():
            raise ValueError(f"{link.Name}: a seam needs a closed section")
        point = link.Shape.getElement(subs[0]).Point
        vertices, edges = wire.OrderedVertexes, wire.OrderedEdges
        at = min(range(len(vertices)), key=lambda k: (vertices[k].Point - point).Length)
        if (vertices[at].Point - point).Length > 1e-6:
            raise ValueError(f"{subs[0]} is not a corner of {link.Name}'s wire")
        obj.Shape = Part.Wire(edges[at:] + edges[:at])

    def onDocumentRestored(self, obj):
        obj.Proxy = self

    def __getstate__(self):
        return None

    def __setstate__(self, state):
        pass


def seam_sections(ctx: HandlerContext, sections, seams):
    """Hidden seam-restarted copies of `sections`, one per picked vertex."""
    if not isinstance(seams, (list, tuple)) or len(seams) != len(sections):
        raise GeometryError(f"{OP}: seams needs one vertex per section ({len(sections)}); "
                            f"got {seams!r}")
    doc = _doc(ctx)
    out = []
    for section, ref in zip(sections, seams):
        name, _, sub = str(ref).partition(".")
        if name != section.Name or not (sub.startswith("Vertex") and sub[6:].isdigit()):
            raise GeometryError(f"{OP}: seam {ref!r} is not a vertex of section {section.Name}; use "
                                f"'{section.Name}.VertexN'")
        count = len(section.Shape.Vertexes)
        if not 1 <= int(sub[6:]) <= count:
            raise GeometryError(f"{OP}: seam {ref!r}: {section.Name} has {count} vertices")
        obj = doc.addObject("Part::FeaturePython", f"{section.Name}Seam")
        SeamSectionFeature.setup(obj, section, sub)
        if getattr(obj, "ViewObject", None) is not None:
            obj.ViewObject.Proxy = 0
        try:
            _recompute(ctx, obj)
        except GeometryError as exc:
            raise GeometryError(f"{OP}: seam {ref}: {exc}") from None
        obj.Visibility = False
        _record(ctx, obj)
        out.append(obj)
    return out


def _thin_seams(ctx: HandlerContext, loops, sections, seams):
    """Seam-restarted copies of the offset `loops`, each at its vertex nearest the seam picked on its section."""
    if not isinstance(seams, (list, tuple)) or len(seams) != len(sections):
        raise GeometryError(f"{OP}: seams needs one vertex per section ({len(sections)}); got {seams!r}")
    refs = []
    for loop, section, ref in zip(loops, sections, seams):
        name, _, sub = str(ref).partition(".")
        count = len(section.Shape.Vertexes)
        if name != section.Name or not (sub.startswith("Vertex") and sub[6:].isdigit()) or not (
                1 <= int(sub[6:]) <= count):
            raise GeometryError(f"{OP}: seam {ref!r} is not a vertex of section {section.Name}; use "
                                f"'{section.Name}.VertexN' (1..{count})")
        point = section.Shape.getElement(sub).Point
        verts = loop.Shape.Vertexes
        k = min(range(len(verts)), key=lambda i: (verts[i].Point - point).Length)
        refs.append(f"{loop.Name}.Vertex{k + 1}")
    return seam_sections(ctx, loops, refs)


# ------------------------------------------------------------------ twist order (BUG-2334, BUG-2311)

#: Points sampled round each closed section to measure its turn.
TWIST_SAMPLES = 64
#: A section rounder than this (spread of its second moments) has no direction to turn.
TWIST_MIN_ANISOTROPY = 0.05
#: Net turns (deg) closer to zero than this keep the given order.
TWIST_EPS_DEG = 0.01


def _turn(points, centre, u, v):
    """(principal direction in deg, anisotropy) of `points` projected on the plane (u, v) through `centre`."""
    import math  # noqa: PLC0415

    xy = [(sum((p[i] - centre[i]) * u[i] for i in range(3)), sum((p[i] - centre[i]) * v[i] for i in range(3)))
          for p in points]
    mx, my = sum(x for x, _ in xy) / len(xy), sum(y for _, y in xy) / len(xy)
    sxx = sum((x - mx) ** 2 for x, _ in xy)
    syy = sum((y - my) ** 2 for _, y in xy)
    sxy = sum((x - mx) * (y - my) for x, y in xy)
    spread = math.hypot(sxx - syy, 2 * sxy)
    return math.degrees(0.5 * math.atan2(2 * sxy, sxx - syy)), (spread / (sxx + syy) if sxx + syy else 0.0)


def net_twist(sections) -> float:
    """Net turn (deg) of closed one-edge `sections` (lists of 3D points in their curve's parameter order),
    counter-clockwise positive about each section's own curve normal (the way its parameter runs): each
    neighbouring pair adds the turn of its principal axis about the first one's normal (wrapped to +-90 deg);
    a pair with a round section adds nothing."""
    import math  # noqa: PLC0415

    total = 0.0
    for a, b in zip(sections, sections[1:]):
        ca = [sum(p[i] for p in a) / len(a) for i in range(3)]
        cb = [sum(p[i] for p in b) / len(b) for i in range(3)]
        n = [0.0, 0.0, 0.0]  # Newell normal of a
        for p, q in zip(a, a[1:] + a[:1]):
            n[0] += (p[1] - q[1]) * (p[2] + q[2])
            n[1] += (p[2] - q[2]) * (p[0] + q[0])
            n[2] += (p[0] - q[0]) * (p[1] + q[1])
        length = math.sqrt(sum(x * x for x in n))
        if length < 1e-12:
            continue
        n = [x / length for x in n]
        seed = (1.0, 0.0, 0.0) if abs(n[0]) < 0.9 else (0.0, 1.0, 0.0)
        u = [seed[i] - sum(s * x for s, x in zip(seed, n)) * n[i] for i in range(3)]
        norm = math.sqrt(sum(x * x for x in u))
        u = [x / norm for x in u]
        v = [n[1] * u[2] - n[2] * u[1], n[2] * u[0] - n[0] * u[2], n[0] * u[1] - n[1] * u[0]]
        (pa, sa), (pb, sb) = _turn(a, ca, u, v), _turn(b, cb, u, v)
        if min(sa, sb) < TWIST_MIN_ANISOTROPY:
            continue
        total += (pb - pa + 90.0) % 180.0 - 90.0
    return total


#: How far (deg) a section's start may turn from the turn of its principal axis and still follow the twist.
START_FOLLOW_DEG = 10.0


def starts_follow_twist(sections) -> bool:
    """True when closed one-edge `sections` (point lists as for net_twist) twist, every one has a direction to
    turn, all run the same way round, and each start point turns with its section's principal axis: the
    sections' own starts already pair up along the twist (BUG-2358)."""
    import math  # noqa: PLC0415

    if len(sections) < 2 or abs(net_twist(sections)) <= TWIST_EPS_DEG:
        return False
    for a, b in zip(sections, sections[1:]):
        ca = [sum(p[i] for p in a) / len(a) for i in range(3)]
        cb = [sum(p[i] for p in b) / len(b) for i in range(3)]
        normals = []
        for s in (a, b):
            n = [0.0, 0.0, 0.0]
            for p, q in zip(s, s[1:] + s[:1]):
                n[0] += (p[1] - q[1]) * (p[2] + q[2])
                n[1] += (p[2] - q[2]) * (p[0] + q[0])
                n[2] += (p[0] - q[0]) * (p[1] + q[1])
            length = math.sqrt(sum(x * x for x in n))
            if length < 1e-12:
                return False
            normals.append([x / length for x in n])
        n, nb = normals
        if sum(x * y for x, y in zip(n, nb)) <= 0.0:
            return False
        seed = (1.0, 0.0, 0.0) if abs(n[0]) < 0.9 else (0.0, 1.0, 0.0)
        u = [seed[i] - sum(s * x for s, x in zip(seed, n)) * n[i] for i in range(3)]
        norm = math.sqrt(sum(x * x for x in u))
        u = [x / norm for x in u]
        v = [n[1] * u[2] - n[2] * u[1], n[2] * u[0] - n[0] * u[2], n[0] * u[1] - n[1] * u[0]]
        (pa, sa), (pb, sb) = _turn(a, ca, u, v), _turn(b, cb, u, v)
        if min(sa, sb) < TWIST_MIN_ANISOTROPY:
            return False
        start = [math.degrees(math.atan2(sum((s[0][i] - c[i]) * v[i] for i in range(3)),
                                         sum((s[0][i] - c[i]) * u[i] for i in range(3)))) for s, c in ((a, ca), (b, cb))]
        turn = (pb - pa + 90.0) % 180.0 - 90.0
        moved = (start[1] - start[0] + 180.0) % 360.0 - 180.0
        if abs(moved - turn) > START_FOLLOW_DEG:
            return False
    return True


def _one_edge_points(sections):
    """Each closed one-edge section's points in its edge's running order, or None for any other sections."""
    from .loft_sections import as_section  # noqa: PLC0415

    points = []
    for section in sections:
        edges = as_section(section.Shape).Edges
        if len(edges) != 1 or not edges[0].isClosed():
            return None
        edge = edges[0]
        first, last = edge.FirstParameter, edge.LastParameter
        run = [tuple(edge.Curve.value(first + (last - first) * k / TWIST_SAMPLES)) for k in range(TWIST_SAMPLES)]
        points.append(run if edge.Orientation != "Reversed" else run[:1] + run[:0:-1])
    return points


def loft_order(ctx: HandlerContext, sections, closed=False):
    """`sections` in the order Part::Loft gets them: last to first when they turn clockwise.

    BUG-2334/2311: Part::Loft forces OCCT's wire compatibility check, which on closed one-edge sections
    that turn clockwise about their curve's own normal (the way the curve parameter runs, whatever the
    edge's orientation flag) pairs their points the wrong way round: the loft fails, or builds a valid
    solid that has collapsed. Listed from last to first the same sections turn counter-clockwise and loft
    correctly; the solid passes through them in the same places either way."""
    from .loft_sections import as_section  # noqa: PLC0415

    if closed or len(sections) < 2:
        return sections
    points = []
    for section in sections:
        edges = as_section(section.Shape).Edges
        if len(edges) != 1 or not edges[0].isClosed():
            return sections
        edge = edges[0]
        first, last = edge.FirstParameter, edge.LastParameter
        points.append([tuple(edge.Curve.value(first + (last - first) * k / TWIST_SAMPLES))
                       for k in range(TWIST_SAMPLES)])
    turn = net_twist(points)
    if turn > -TWIST_EPS_DEG:
        return sections
    ctx.warnings.append(f"{OP}: the sections turn {-turn:.1f} deg clockwise about their normal; they are lofted "
                        f"from {sections[-1].Name} back to {sections[0].Name} (BUG-2334)")
    return list(sections)[::-1]


def part_loft_sections(ctx: HandlerContext, obj, sections):
    """The Sections of Part::Loft `obj` (Closed already set). ``check_compatibility`` false skips OCCT's wire
    compatibility step (Part::Loft CheckCompatibility, BUG-2334): each section is lofted from its own start, in
    the given order, whatever its twist does after a parameter change. Otherwise the check runs as before and
    the order comes from loft_order.

    BUG-2358: unless ``check_compatibility`` is given, twisting closed one-edge sections whose own starts turn
    with them skip the check too: it restarts each such wire at a new origin, splitting every span into two
    faces (6 faces / 12 edges for 4 twisted ellipses, not 3 / 3) and bulging the solid (+1 % volume)."""
    flag = ctx.command.params.get("check_compatibility")
    if flag is False:
        obj.CheckCompatibility = False
        return list(sections)
    if flag is None and not obj.Closed:
        points = _one_edge_points(sections)
        if points is not None and starts_follow_twist(points):
            obj.CheckCompatibility = False
            return list(sections)
    return loft_order(ctx, sections, obj.Closed)


def recompute_unfolded(ctx: HandlerContext, obj, recompute=None) -> None:
    """Recompute the Part::Loft `obj`. BUG-2728: OpenCascade's wire compatibility step reverses a polygon section
    wrongly when the sections turn about 70 deg or more per step, and builds a folded solid it reports valid. A
    loft that came out folded is built again with the step off, unless the caller asked for the step either way
    (the folded loft is then refused, like any loft the validity scan finds wrong)."""
    from .loft_precheck import LoftPrecheckError  # noqa: PLC0415

    try:
        (recompute or _recompute)(ctx, obj)
        return
    except LoftPrecheckError as exc:
        if (exc.domain_code != "LOFT_FAILED" or ctx.command.params.get("check_compatibility") is not None
                or not obj.CheckCompatibility):
            raise
    obj.CheckCompatibility = False
    (recompute or _recompute)(ctx, obj)
    ctx.warnings.append(f"{OP}: {obj.Name} is lofted with OpenCascade's wire compatibility step off: with it on, "
                        f"the sections' turn folded the loft through itself (BUG-2728)")


def refuse_compatibility(params) -> None:
    """``check_compatibility`` sets Part::Loft; refuse it with the options that build another kind of loft."""
    from .loft_conditions import conditions_of  # noqa: PLC0415

    others = [k for k in ("centerline", "seams", "interior", "guides", "target")
              if params.get(k) is not None and params.get(k) is not False]
    if conditions_of(params) is not None:
        others.append("start/end conditions")
    if others:
        raise GeometryError(f"{OP}: check_compatibility applies to a plain loft (Part::Loft); "
                            f"{', '.join(others)} build another kind of loft")


# ------------------------------------------------------------------ plain loft


def plain_loft(ctx: HandlerContext, name: str, sections, hide=True, solid=None):
    """A ``Part::Loft`` of `sections` with the command's solid / ruled / closed / max_degree."""
    from .features import LOFT_MAX_DEGREE, LOFT_MIN_DEGREE  # noqa: PLC0415

    params = ctx.command.params
    obj = _doc(ctx).addObject("Part::Loft", name)
    obj.Closed = bool(params.get("closed", False))
    obj.Sections = part_loft_sections(ctx, obj, sections)
    obj.Solid = bool(params.get("solid", True)) if solid is None else bool(solid)
    obj.Ruled = bool(params.get("ruled", False))
    if params.get("max_degree") is not None:
        degree = params["max_degree"]
        if isinstance(degree, bool) or not isinstance(degree, int) or not (
                LOFT_MIN_DEGREE <= degree <= LOFT_MAX_DEGREE):
            raise GeometryError(f"{OP}: max_degree must be an integer from {LOFT_MIN_DEGREE} to "
                                f"{LOFT_MAX_DEGREE}; got {degree!r}")
        obj.MaxDegree = degree
    recompute_unfolded(ctx, obj)
    if obj.Solid and not obj.Shape.Solids:
        raise GeometryError(f"{OP}: no solid was produced; every section must be a closed wire when "
                            f"solid=True")
    _record(ctx, obj)
    if hide:
        _hide_consumed(ctx, *sections)
    return obj


# ------------------------------------------------------------------ handler


def interior_of(params, count: int, ctx=None):
    """[(0-based index, weight)] from ``interior``, refusing end sections."""
    out = []
    for item in params.get("interior") or ():
        if not isinstance(item, dict) or "section" not in item:
            raise GeometryError(f"{OP}: interior items are {{\"section\": n, \"weight\": w}}; got {item!r}")
        n = item["section"]
        if isinstance(n, bool) or not isinstance(n, int) or not 2 <= n <= count - 1:
            raise GeometryError(f"{OP}: an interior section is numbered 2 to {count - 1} (the first "
                                f"and last use start / end); got {n!r}")
        weight = to_scalar(item.get("weight", 1.0), bare_ok=True)
        if not weight > 0.0:
            raise GeometryError(f"{OP}: interior weight must be positive; got {weight}")
        if n - 1 in {i[0] for i in out}:
            raise GeometryError(f"{OP}: interior section {n} is listed twice")
        if item.get("face") is not None:
            if ctx is None:
                raise GeometryError(f"{OP}: interior face needs a document")
            from .loft_conditions import _face_ref  # noqa: PLC0415

            owner, sub = _face_ref(ctx, item["face"], f"interior section {n}")
            out.append((n - 1, float(weight), owner.Name, sub))
        else:
            out.append((n - 1, float(weight)))
    return sorted(out)


def run(ctx: HandlerContext) -> None:
    """CAD.LOFT with centerline / thin / cut / merge_faces / seams / interior."""
    from . import loft_conditions as lc  # noqa: PLC0415
    from . import sweep_ext, sweep_laws  # noqa: PLC0415

    params = ctx.command.params
    given = lambda k: params.get(k) is not None and params.get(k) is not False  # noqa: E731
    for key in ("target", "guides"):
        if params.get(key) is not None:
            others = [k for k in EXTRA_KEYS if given(k)]
            raise GeometryError(f"{OP}: {', '.join(others)} do not apply with {key}; they build a "
                                f"new loft over ordered sections")
    names = params.get("sections")
    if not isinstance(names, (list, tuple)) or len(names) < 2:
        raise GeometryError(f"{OP} requires at least two sections in order; got {names!r}")
    sections = [_object(ctx, str(n)) for n in names]
    name = params.get("name", "Loft")
    solid = bool(params.get("solid", True))
    side = str(params.get("thin_side", "both"))
    if params.get("thin_side") is not None and params.get("thin") is None:
        raise GeometryError(f"{OP}: thin_side applies to thin only")
    thickness = post.check_thin(params["thin"], side) if params.get("thin") is not None else None
    if thickness is not None and not solid:
        raise GeometryError(f"{OP}: thin makes a wall (a solid); it cannot be combined with solid=False")
    if params.get("cut") is not None and not solid:
        raise GeometryError(f"{OP}: cut removes a solid tool; solid=False lofts a surface")
    cut_from = _object(ctx, str(params["cut"])) if params.get("cut") is not None else None
    if cut_from is not None and cut_from.Name in {s.Name for s in sections}:
        raise GeometryError(f"{OP}: cut target {cut_from.Name} is one of the loft's own sections")
    interior = interior_of(params, len(sections), ctx)
    clash = [k for k in ("start", "end") if params.get(k) not in (None, "g0")]

    if given("centerline"):
        bad = [k for k in ("seams", "interior", "ruled", "closed", "max_degree", "normalize", *clash)
               if given(k)]
        if bad:
            raise GeometryError(f"{OP}: centerline sweeps the sections along the curve; {', '.join(bad)} "
                                f"do not apply (they shape a plain loft)")
        path = _object(ctx, str(params["centerline"]))
        subs = sweep_laws.path_edges(ctx, path, None)
        if path.Name in {s.Name for s in sections}:
            raise GeometryError(f"{OP}: the centerline {path.Name} is one of the sections")
        sweep_params = {k: params[k] for k in CENTERLINE_SWEEP_KEYS if params.get(k) is not None}
        if any(sweep_params.get(k) is not None for k in ("scale", "twist", "twist_turns", "guide")) and (
                params.get("tolerance") is not None):
            sweep_params["tolerance"] = params["tolerance"]
        from .features import SWEEP_TRANSITIONS  # noqa: PLC0415

        transition = str(params.get("transition", "Right corner"))
        if transition not in SWEEP_TRANSITIONS:
            raise GeometryError(f"{OP}: transition must be one of {SWEEP_TRANSITIONS}; got {transition!r}")
        sweep_ext.run(ctx, sections, path, subs, sweep_laws.options(sweep_params), solid, transition)
        return

    from . import loft_precheck  # noqa: PLC0415 - BUG-2722: these builders loft the same sections

    loft_precheck.guard(sections, bool(params.get("closed", False)))
    shaped = bool(given("seams") or interior or clash)
    if thickness is not None and post.needs_shell(sections):
        # E4 (BUG-924): a non-planar section has no in-plane offset; the loft surface is offset into the wall
        bad = [k for k in ("seams", "interior", "normalize", *clash) if given(k)]
        if bad:
            raise GeometryError(f"{OP}: a thin loft through non-planar sections is an offset of the plain loft "
                                f"surface; {', '.join(bad)} do not apply to it")
        inside = post.inside_point(sections, side)
        surface = plain_loft(ctx, f"{name}Surface", sections, hide=False, solid=False)
        result = post.thin_shell(ctx, name, surface, thickness, side, inside)
        _hide_consumed(ctx, *sections)
    elif thickness is not None and shaped:
        # E4 (BUG-924): each offset loop is lofted with the same conditions (a normal-to-plane condition holds
        # for the offset loops exactly); seams move to the offset loop's vertex nearest the picked one
        bad = [k for k in ("normalize",) if given(k)]
        if any(len(i) > 2 for i in interior):
            bad.append("interior face tangency (the offset loops do not lie on the face)")
        if bad:
            raise GeometryError(f"{OP}: {', '.join(bad)} do not apply to a thin loft")
        specs = lc.conditions_of(params) or [("g0", None, 1.0), ("g0", None, 1.0)]
        outer, inner = post.thin_sections(ctx, sections, thickness, side, name)
        walls = []
        for role, loops in (("Outer", outer), ("Inner", inner)):
            if not loops:
                continue
            used = _thin_seams(ctx, loops, sections, params["seams"]) if given("seams") else loops
            walls.append(lc.conditioned_loft(ctx, used, specs, interior, keep_start=given("seams"), solid=True,
                                             name=f"{name}{role}"))
        result = post.thin_wall(ctx, name, walls[0], walls[1] if len(walls) > 1 else None)
        _hide_consumed(ctx, *sections)
    elif thickness is not None:
        bad = [k for k in ("normalize",) if given(k)]
        if bad:
            raise GeometryError(f"{OP}: thin walls are lofted loop by loft; {', '.join(bad)} do not "
                                f"apply to a thin loft (use them on the solid loft)")
        outer, inner = post.thin_sections(ctx, sections, thickness, side, name)
        wall_outer = plain_loft(ctx, f"{name}Outer", outer, hide=False)
        wall_inner = plain_loft(ctx, f"{name}Inner", inner, hide=False) if inner else None
        result = post.thin_wall(ctx, name, wall_outer, wall_inner)
        _hide_consumed(ctx, *sections)
    elif given("seams") or interior or clash:
        specs = lc.conditions_of(params) or [("g0", None, 1.0), ("g0", None, 1.0)]
        used = seam_sections(ctx, sections, params["seams"]) if given("seams") else sections
        result = lc.conditioned_loft(ctx, used, specs, interior, keep_start=given("seams"))
        _hide_consumed(ctx, *sections)
    else:
        result = plain_loft(ctx, name, sections)
    final = post.finish(ctx, name, result, cut_from=cut_from, merge_faces=bool(params.get("merge_faces")))
    if final is not result and cut_from is not None:
        ctx.warnings.append(f"{OP}: {result.Name} was cut from {cut_from.Name} as {final.Name}.")
