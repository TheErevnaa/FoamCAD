# SPDX-License-Identifier: LGPL-2.1-or-later
"""What the status bar's measurement zone says about a pick (R5 P15).

P15's target is "the status bar prints length/area/radius of whatever is
selected, without a tool". Four of those five readings already shipped in
`statusbar.py` -- a face's area, an edge's length, a vertex's position, the
distance between two picks, and a body's volume. Radius did not, and it is the
one a SpaceClaim user reaches for most: the whole point of clicking a hole is
to find out how big it is.

The phrasing moved here so it could be tested. `statusbar.py` imports FoamCAD
at module scope and cannot be imported without an application, so the rules
about *what a pick reads as* had no coverage at all -- and those rules are
where a measurement zone goes wrong quietly: a number with the wrong unit, or
a radius reported for a plane. Everything above the runtime divider is
duck-typed and takes plain objects, so `Test/test_measure_zone.py` drives all
of it on a bare interpreter.

**Radius is read the way the selection engine reads it.**
`direct/handlers.py:139-140` decides a face has a radius by asking its surface
for one -- `if hasattr(surface, "Radius")` -- and takes the value unchanged.
That rule is mirrored here rather than improved on. A status bar that decided
for itself which surfaces are round would eventually disagree with the engine
that selects "everything at radius 9", and then one of the two numbers on the
user's screen would be wrong with no way to tell which.

**Radius is added, never substituted.** A cylindrical face still reports its
area; the radius follows it. The existing readings are what the zone has been
saying since GP4, and P15 is a gap to fill, not a rewrite of what already
worked.

**Nothing here computes geometry.** Areas, lengths and radii are read off the
kernel objects the selection hands over; this module chooses which of them to
show and how to word it. That is presentation, which is the GUI's job.
"""

from __future__ import annotations

import math
try:  # BUG-2459: display text follows the interface language
    from .i18n import tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr  # type: ignore[no-redef]


#: The zone's prefix, from the approved mockup. It is a delta because the zone
#: was specified as a running readout rather than a labelled field.
PREFIX = "Δ"

#: What the zone says when the selection has nothing it can measure. Not an
#: error and not a zero: "we have no reading" is its own statement.
EMPTY = PREFIX + " —"

#: Between two readings of one pick -- an area and the radius it belongs to.
JOIN = " · "

#: PLAN-021 A4-05: a fixed number of decimals, never exponent notation ("%.4g"
#: printed a 50 mm cube as "1.25e+05 mm³"). The runtime takes the count from
#: the unit preferences (`Decimals`); 2 is the stock default.
DECIMALS = [2]

#: How a value in mm, mm² or mm³ is shown: (value in the shown unit, unit
#: text). Millimetres here; the runtime installs the document's unit schema.
_UNIT_TEXT = {"length": "mm", "area": "mm²", "volume": "mm³", "mass": "kg"}  # i18n-ok: unit symbols


def _millimetres(value, dimension):
    return value, _UNIT_TEXT[dimension]


UNIT = [_millimetres]

#: Below Precision::Confusion (1e-7 mm) a reading is arithmetic noise, not a measurement.
NOISE = 1e-7


def number(value) -> str:
    """A measurement as the zone writes it, or "" when there is no reading."""
    try:
        magnitude = float(value)
    except (TypeError, ValueError):
        return ""
    if math.isnan(magnitude) or math.isinf(magnitude):
        return ""
    decimals = max(0, int(DECIMALS[0]))
    if abs(magnitude) < NOISE:
        magnitude = 0.0  # BUG-3865: float noise (-4.44e-14) is a zero, below the kernel's confusion tolerance
    if magnitude and abs(magnitude) < 0.5 * 10.0 ** -decimals:
        return "%.3g" % magnitude  # too small for the decimals: say it rather than print 0.00
    return "%.*f" % (decimals, magnitude)


def quantity(value, dimension="length") -> str:
    """*value* (mm, mm² or mm³) in the shown unit with its unit text, or ""."""
    try:
        value = 0.0 if abs(float(value)) < 1e-9 else value  # BUG-3573: kernel round-off ("1.42e-14 mm") is zero
        shown, unit = UNIT[0](float(value), dimension)
    except Exception:  # noqa: BLE001 - a unit schema that cannot convert falls back to mm
        shown, unit = _millimetres(value, dimension)
    text = number(shown)
    return "%s %s" % (text, unit) if text else ""


def system_unit(dimension, stored) -> tuple:
    """F-10-9: (factor, unit) that takes a value in *stored* units (mm, mm^3, kg) to the unit system in force.

    The unit is the system's own for one stored unit, whatever the value: 1e-07 mm stays in mm, never 0.1 nm."""
    convert = UNIT[0]
    if convert is not _millimetres:
        try:
            factor, unit = convert(1.0, dimension)
            if factor != 1.0:
                return float(factor), unit
        except Exception:  # noqa: BLE001 - a schema that cannot convert keeps the stored unit
            pass
    return 1.0, stored


def radius_of(entity):
    """The radius of a face or edge, or `None` when it does not have one.

    A face carries its geometry on `Surface` and an edge on `Curve`; both are
    asked, so one function answers for either kind of pick. The test for
    roundness is `hasattr(..., "Radius")`, which is exactly the test
    `direct/handlers.py` applies when it builds a `FaceInfo` -- see the module
    docstring for why this mirrors rather than improves on it.

    A non-positive or unreadable radius is treated as no radius. Zero is not a
    hole, and a zone that printed "R 0 mm" would be stating a measurement it
    does not have.
    """
    for attribute in ("Surface", "Curve"):
        geometry = getattr(entity, attribute, None)
        if geometry is None:
            continue
        if not hasattr(geometry, "Radius"):
            continue
        try:
            radius = float(geometry.Radius)
        except (TypeError, ValueError):
            continue
        if math.isnan(radius) or math.isinf(radius) or radius <= 0.0:
            continue
        return radius
    return None


def with_radius(text, entity) -> str:
    """*text*, followed by the entity's radius when it has one."""
    radius = radius_of(entity)
    if radius is None or not text:
        return text
    return text + JOIN + "R " + quantity(radius)


def as_picked(text, tool_id) -> str:
    """PLAN-027 B3 (BUG-3565, BUG-3738): while a tool is open the zone still reads the pick as it is in the model
    (a Pull's face stays "R 18.00 mm" while the drag offsets it; a Fillet's clicked edge while the round follows
    its tangent chain), so the reading says it is the pick; the tool's value is in its own box. *text* is the
    zone's reading with or without the mark; it is re-marked for *tool_id* ("" for no tool)."""
    mark = tr(" (as picked)")
    base = text[:-len(mark)] if text.endswith(mark) else text
    if not tool_id or not base or base == EMPTY:
        return base
    return base + mark


def describe_subobject(sub) -> str:
    """One picked face, edge or vertex, or "" when it reads as none of them.

    The kind is taken from `ShapeType` rather than guessed from which
    attributes happen to be present: a face has a length in the sense that its
    boundary does, and a zone that reported it would be answering a question
    nobody asked.
    """
    shape_type = str(getattr(sub, "ShapeType", "") or "")
    if shape_type == "Face":
        area = quantity(getattr(sub, "Area", None), "area")
        return with_radius("%s area %s" % (PREFIX, area), sub) if area else ""
    if shape_type == "Edge":
        length = quantity(getattr(sub, "Length", None))
        return (
            with_radius("%s length %s" % (PREFIX, length), sub) if length else ""
        )
    point = getattr(sub, "Point", None)
    if point is None:
        return ""
    try:
        values = [float(getattr(point, axis)) for axis in ("x", "y", "z")]
    except (AttributeError, TypeError, ValueError):
        return ""
    if any(math.isnan(v) or math.isinf(v) for v in values):
        return ""
    # One unit for the three coordinates: the one the largest of them reads in.
    largest = max(abs(v) for v in values)
    try:
        shown, unit = UNIT[0](largest, "length")
    except Exception:  # noqa: BLE001 - fall back to mm
        shown, unit = largest, "mm"
    scale = shown / largest if largest else 1.0
    coordinates = [number(v * scale) for v in values]
    return "%s (%s, %s, %s) %s" % (PREFIX, coordinates[0], coordinates[1], coordinates[2], unit)


def _reading(shapes):
    """`foamcad.cad.measure_ext.quick_reading`: the kernel decides the numbers, this module the words."""
    from foamcad.cad.measure_ext import quick_reading  # noqa: PLC0415

    return quick_reading(shapes)


def pair_tooltip(reading) -> str:
    """The detail of a two-pick reading: minimum distance, X/Y/Z deltas, centre distance, angle."""
    lines = []
    if "min_distance_mm" in reading:
        lines.append(tr("Minimum distance: %s") % quantity(reading["min_distance_mm"]))
        dx, dy, dz = reading["delta_mm"]
        lines.append(tr("dX %s   dY %s   dZ %s") % (quantity(dx), quantity(dy), quantity(dz)))
        if "plane_distance_mm" in reading:
            lines.append(tr("Plane to plane: %s") % quantity(reading["plane_distance_mm"]))
    elif reading.get("min_pending"):
        lines.append(tr("Minimum distance: not computed here for picks this large; "
                        "Measure (Q) computes it in the background"))
    if "centre_distance_mm" in reading:
        what = tr("Axis to axis") if reading.get("centres") else tr("Centre to centre")
        lines.append("%s: %s" % (what, quantity(reading["centre_distance_mm"])))
    if "angle_deg" in reading:
        lines.append(tr("Angle: %s°") % number(reading["angle_deg"]))
    if "axis_angle_deg" in reading:  # BUG-4272: a cone's axis against the plane normal, beside the surface angle
        lines.append(tr("Axis to normal: %s°") % number(reading["axis_angle_deg"]))
    return "\n".join(lines)


def describe_pair(reading) -> str:
    """Two picks: the minimum distance (the centre distance first for two circular picks), and the angle.

    PLAN-021 A4-05. The zone used to report centroid to centroid as "distance":
    two parallel faces 10 apart but offset sideways read more than 10.
    """
    parts = []
    minimum = quantity(reading["min_distance_mm"]) if "min_distance_mm" in reading else ""
    centre = quantity(reading["centre_distance_mm"]) if "centre_distance_mm" in reading else ""
    if reading.get("centres") and centre:
        parts.append(tr("centres {value}").format(value=centre))
        if minimum:
            parts.append(tr("min {value}").format(value=minimum))
    elif minimum:
        gap = reading.get("plane_distance_mm")
        if gap is not None and abs(gap - reading["min_distance_mm"]) > 1e-6:  # BUG-3582: say what each number is
            parts.append(tr("planes {value}").format(value=quantity(gap)))
            parts.append(tr("min {value}").format(value=minimum))
        else:
            parts.append(tr("distance {value}").format(value=minimum))
    elif centre:
        parts.append(tr("centres {value} (min: use Measure)").format(value=centre))
    elif reading.get("min_pending"):  # BUG-2599: a pick too large to read here has no centre distance either
        parts.append(tr("distance: use Measure"))
    if "angle_deg" in reading:
        parts.append("∠ %s°" % number(reading["angle_deg"]))
    return "%s %s" % (PREFIX, JOIN.join(parts)) if parts else ""


def describe_many(reading) -> str:
    """Three or more picks: the total length of edges or the total area of faces, else ""."""
    count = reading.get("count", 0)
    if "total_length_mm" in reading:
        return tr("%s total length %s (%d edges)") % (PREFIX, quantity(reading["total_length_mm"]), count)
    if "total_area_mm2" in reading:
        return tr("%s total area %s (%d faces)") % (PREFIX, quantity(reading["total_area_mm2"], "area"), count)
    if reading.get("total_pending"):  # BUG-2598: over measure_ext.QUICK_MANY picks the total is not read here
        what = {"Face": tr("%d faces"), "Edge": tr("%d edges")}.get(reading.get("type"), tr("%d picks")) % count
        return tr("%s %s (over %d picks: the total is in Measure)") % (PREFIX, what, reading.get("limit", 0))
    return ""


#: What a pending minimum distance reads as in the Measure panel (a value code; `shown_value` translates it).
PENDING = "computing…"  # i18n-ok: compared by measure_live; shown through shown_value
#: BUG-2459: the Measure panel's row labels. `reading_rows` keeps them English (they name the value widgets,
#: FoamCADMeasureValue_<label>); `shown_label` gives the words the panel draws.
_ROW_WORDS = {"Length": "Length", "Area": "Area", "Volume": "Volume", "Radius": "Radius", "Diameter": "Diameter", "Distance": "Distance",
              "Plane to plane": "Plane to plane", "Axis to axis": "Axis to axis", "Centre to centre": "Centre to centre", "Angle": "Angle",
              "Total length": "Total length", "Total area": "Total area", "Picks": "Picks",
              "Angle about centre": "Angle about centre", "Major radius": "Major radius",
              "Inertia about line": "Inertia about line", "Axis to normal": "Axis to normal"}


def shown_label(label) -> str:
    """A `reading_rows` label as the panel draws it (X / Y / Z / dX... stay as they are)."""
    return tr(_ROW_WORDS[label]) if label in _ROW_WORDS else label


def shown_value(value) -> str:
    """A `reading_rows` value as the panel draws it: the pending marker translated, a measured value as it is."""
    return tr(PENDING) if value == PENDING else value


def inertia_text(reading) -> str:
    """P29-199: the inertia about the picked line (kg·mm², lb·in²) when the body has a density, else the volume
    moment (mm⁵, in⁵), in the unit system in force."""
    moment, density = reading["inertia_about_mm5"], reading.get("density_kg_m3")
    length, unit = system_unit("length", "mm")
    if density:
        mass, mass_unit = system_unit("mass", "kg")
        return "%s %s·%s²" % (number(moment * float(density) * 1e-9 * mass * length ** 2), mass_unit, unit)
    return "%s %s⁵" % (number(moment * length ** 5), unit)  # no density on the body


def reading_rows(reading) -> list:
    """The Measure panel's rows for a `quick_reading`: (label, value text), every value at once (A4-04)."""
    rows = []
    kind = reading.get("kind")
    if kind == "one":
        if "point_mm" in reading:
            rows += [(axis, quantity(v)) for axis, v in zip("XYZ", reading["point_mm"])]
        for key, label, dimension in (("length_mm", "Length", "length"), ("area_mm2", "Area", "area"),
                                      ("volume_mm3", "Volume", "volume"), ("radius_mm", "Radius", "length")):
            if key in reading:
                rows.append((label, quantity(reading[key], dimension)))
        if "radius_mm" in reading:
            rows.append(("Diameter", quantity(2.0 * reading["radius_mm"])))  # i18n-ok: label key (BUG-3655)
        if "major_radius_mm" in reading:  # P29-199: a torus reads its tube radius above and its major radius here
            rows.append(("Major radius", quantity(reading["major_radius_mm"])))  # i18n-ok: label key
    elif kind == "pair":
        if "min_distance_mm" in reading:
            rows.append(("Distance", quantity(reading["min_distance_mm"])))  # i18n-ok: label key (shown_label)
            rows += [(label, quantity(v)) for label, v in zip(("dX", "dY", "dZ"), reading["delta_mm"])]
        elif reading.get("min_pending"):
            rows.append(("Distance", PENDING))  # i18n-ok: label key and value code (shown_label / shown_value)
        if "plane_distance_mm" in reading:
            rows.append(("Plane to plane", quantity(reading["plane_distance_mm"])))  # i18n-ok: label key (BUG-3582)
        if "centre_distance_mm" in reading:
            rows.append(("Axis to axis" if reading.get("centres") else "Centre to centre",  # i18n-ok: label key
                         quantity(reading["centre_distance_mm"])))
        if "angle_deg" in reading:
            rows.append(("Angle", "%s°" % number(reading["angle_deg"])))  # i18n-ok: label key (shown_label)
        if "axis_angle_deg" in reading:  # BUG-4272: the cone's axis against the plane normal, labelled
            rows.append(("Axis to normal", "%s°" % number(reading["axis_angle_deg"])))  # i18n-ok: label key
        if reading.get("inertia_about_mm5") is not None:  # P29-199: the body's inertia about the picked line
            rows.append(("Inertia about line", inertia_text(reading)))  # i18n-ok: label key (shown_label)
    elif kind == "many":
        if "total_length_mm" in reading:
            rows.append(("Total length", quantity(reading["total_length_mm"])))  # i18n-ok: label key
        if "total_area_mm2" in reading:
            rows.append(("Total area", quantity(reading["total_area_mm2"], "area")))  # i18n-ok: label key
        pending = {"Face": "Total area", "Edge": "Total length"}.get(reading.get("type"))  # i18n-ok: label keys
        if reading.get("total_pending") and pending:  # BUG-2598: CAD.MEASURE reads it in a worker
            rows.append((pending, PENDING))
        if "angle_about_deg" in reading:  # BUG-3651: the first two picks about the third
            rows.append(("Angle about centre", "%s°" % number(reading["angle_about_deg"])))  # i18n-ok: label key
        rows.append(("Picks", str(reading.get("count", 0))))  # i18n-ok: label key (shown_label)
    return rows


def describe_distance(first, second) -> str:
    """The span between two picks, or "" when it cannot be read."""
    try:
        return describe_pair(_reading([first, second]))
    except Exception:  # noqa: BLE001 - an unreadable pair reads as nothing
        return ""


#: BUG-2555: a body with more faces than this is not integrated on the GUI thread. Its volume and area are OCCT
#: adaptive integrations that hold the interpreter: the 2172-face pavilion's Volume took 1.5-1.6 s and its Area 1.9 s
#: in every selection of the whole body (Select All stalled 1.2 s). Measure (CAD.MEASURE) reads them on request.
BODY_INLINE_FACES = 200


def _face_count(shape):
    """The number of faces, or None for a shape without faces. BUG-4513: counted in OCCT (`countSubElements`, under
    1 ms) where the shape can: `len(shape.Faces)` builds a Python face for each, 30-45 ms for the 2172-face pavilion,
    and a whole-body pick counted twice."""
    count = getattr(shape, "countSubElements", None)
    if count is not None:
        try:
            return int(count("Face"))
        except Exception:  # noqa: BLE001 - not a TopoShape after all: count the list
            pass
    faces = getattr(shape, "Faces", None)
    return None if faces is None else len(faces)


def is_large_body(shape) -> bool:
    """Whether a body-level pick is too large to integrate in the status chip (`BODY_INLINE_FACES`)."""
    count = _face_count(shape)
    return count is not None and count > BODY_INLINE_FACES


def describe_large_body(shape) -> str:
    """A large body's chip text from what costs nothing to read: its enclosing box and its face count."""
    count = _face_count(shape) or 0
    box = getattr(shape, "BoundBox", None)
    sizes = [quantity(getattr(box, name, None)) for name in ("XLength", "YLength", "ZLength")] if box else []
    if sizes and all(sizes):
        return tr("%s box %s") % (PREFIX, " × ".join(sizes)) + JOIN + tr("%d faces") % count
    return tr("%s %d faces") % (PREFIX, count)


UNBOUNDED_MM = 1e12  # a body this large is a construction shape (datum plane, line), not a size worth reading


def _unbounded(shape) -> bool:
    try:
        diagonal = float(getattr(getattr(shape, "BoundBox", None), "DiagonalLength", 0.0))
    except (TypeError, ValueError):
        return False
    return not math.isfinite(diagonal) or diagonal > UNBOUNDED_MM


def describe_shape(shape) -> str:
    """A whole body: its volume, or its area when it encloses none.

    Volume first, because a solid's size is the question a body-level pick is
    asking. A shell or a face-only import has no volume, and reporting its area
    is a true answer to a narrower question rather than a zero.
    """
    if shape is None or getattr(shape, "isNull", bool)():
        return ""
    if is_large_body(shape):
        return describe_large_body(shape)
    if _unbounded(shape):  # BUG-3335: a datum's construction shape gave "Δ volume 1.33e95 m³"
        return ""
    volume = body_volume(shape)
    try:
        if float(volume) > 0.0 and getattr(shape, "Solids", True):  # only a solid encloses a volume
            return tr("%s volume %s") % (PREFIX, quantity(volume, "volume"))
    except (TypeError, ValueError):
        pass
    area = getattr(shape, "Area", 0.0)
    try:
        if float(area) > 0.0:
            return tr("%s area %s") % (PREFIX, quantity(area, "area"))
    except (TypeError, ValueError):
        pass
    return ""


#: BUG-4603: the last whole body whose volume was read on a thread: (shape, thread, [volume once it landed]).
_LATE_VOLUME = [None]


def _freeform(shape) -> bool:
    """Whether *shape* has a face that is not analytic, so `Shape.Volume` (a fixed-point integration) can be several
    percent off and the adaptive `cad.volume.reported_volume` is the reading (BUG-2270)."""
    if not callable(getattr(shape, "preciseVolume", None)) or not getattr(shape, "Solids", True):
        return False  # no adaptive integral, or no solid to enclose a volume (a shell reads its area)
    from foamcad.cad.volume import _all_analytic  # noqa: PLC0415

    try:
        return not _all_analytic(shape)
    except Exception:  # noqa: BLE001 - faces that cannot be read keep the plain read
        return False


def _read_volume(shape, landed):
    from foamcad.cad.volume import reported_volume  # noqa: PLC0415

    try:
        landed.append(reported_volume(shape))
    except Exception:  # noqa: BLE001 - an unreadable volume keeps the plain read
        landed.append(getattr(shape, "Volume", 0.0))


def body_volume(shape):
    """BUG-4603: a whole body's volume, by the policy `document_inspect` reads (`cad.volume.reported_volume`):
    adaptive on freeform faces, `Shape.Volume` on analytic ones. The chip read `Shape.Volume`, 13.84 % low on the
    airliner's three-face wing (35.39 for 41.07 m³). What `volume_pending` read on its thread is used as it is."""
    late = _LATE_VOLUME[0]
    if late is not None and late[2] and _same_faces([late[0]], [shape]):
        return late[2][0]
    if not _freeform(shape):
        return getattr(shape, "Volume", 0.0)
    landed = []
    _read_volume(shape, landed)
    return landed[0]


def volume_pending(shape, wait=None) -> bool:
    """BUG-4603: whether a freeform body's adaptive volume is still being read. It is read on a thread (Part's
    integrals release the GIL, BUG-4131), waited for `AREA_WAIT_S`, so a pick stays responsive; `body_volume` then
    reads the result."""
    late = _LATE_VOLUME[0]
    if late is not None and _same_faces([late[0]], [shape]):
        return late[1].is_alive()
    if not _freeform(shape):
        return False
    landed = []
    thread = _wait_for(_read_volume, (shape, landed), "FoamCAD-chip-volume", wait)
    _LATE_VOLUME[0] = (shape, thread, landed)
    return thread.is_alive()


def describe_volume_pending() -> str:
    """BUG-4603: what the chip says while `volume_pending`; the volume replaces it when the thread lands."""
    return tr("%s volume: reading…") % PREFIX


def _wait_for(target, args, name, wait):
    """A daemon thread running *target(*args)*, waited for `AREA_WAIT_S` (or *wait*)."""
    import threading  # noqa: PLC0415

    thread = threading.Thread(target=target, args=args, name=name, daemon=True)
    thread.start()
    thread.join(AREA_WAIT_S if wait is None else wait)
    return thread


#: BUG-4518: the boundary edges (an OCCT count), between the faces whose areas are not known yet, over which their
#: total area is read on a thread. A face's area integral runs along its boundary: 420-430 ms for a pavilion face
#: bounded by 991 B-splines, 7 ms for one with 3 edges.
SLOW_EDGES = 200
#: How long the chip waits for that thread before it says the total is still being read.
AREA_WAIT_S = 0.03
#: The faces the last area thread was started for, and the thread.
_LATE_AREAS = [None]


def _edge_count(face) -> int:
    try:
        return int(face.countSubElements("Edge"))
    except Exception:  # noqa: BLE001 - no OCCT count: the edges themselves
        return len(getattr(face, "Edges", ()) or ())


def _read_areas(faces):
    from foamcad.cad.measure_ext import face_area  # noqa: PLC0415

    for face in faces:
        try:
            face_area(face)
        except Exception:  # noqa: BLE001 - an unreadable face reads again, and fails, on the chip's own read
            pass


def areas_pending(faces, wait=None) -> bool:
    """BUG-4518: whether the total area of the picked *faces* is still being read. The areas not known yet are read
    on a thread when their boundaries have more than `SLOW_EDGES` edges between them (Part's area integral releases
    the GIL, BUG-4131), waited for `AREA_WAIT_S`; once every area is known the total reads at once, as it always
    read. The status chip read five pavilion faces in 1.1-1.7 s on the GUI thread."""
    from foamcad.cad.measure_ext import area_known  # noqa: PLC0415

    faces = list(faces)
    late = _LATE_AREAS[0]
    if late is not None and _same_faces(late[0], faces):
        return late[1].is_alive()  # landed: read here, and an area the thread could not read fails here as before
    unknown = [face for face in faces if not area_known(face)]
    if sum(_edge_count(face) for face in unknown) <= SLOW_EDGES:
        return False
    thread = _wait_for(_read_areas, (unknown,), "FoamCAD-chip-area", wait)
    _LATE_AREAS[0] = (faces, thread)
    return thread.is_alive()


def _same_faces(before, now) -> bool:
    try:
        return len(before) == len(now) and all(a.isSame(b) for a, b in zip(before, now))
    except Exception:  # noqa: BLE001 - not comparable: not the same picks
        return False


def describe_area_pending(count) -> str:
    """BUG-4518: what the chip says while `areas_pending`; the total replaces it when the thread lands."""
    return tr("%s total area: reading… (%d faces)") % (PREFIX, count)


def describe(subobjects=(), shapes=()) -> str:
    """The zone's whole text for a selection.

    *subobjects* are the picked sub-shapes and *shapes* the shapes of the
    picked objects; the caller supplies both because which one is meaningful
    depends on what the user clicked, not on what this module can reach.

    One sub-shape reads as itself, two as the minimum distance between them
    (and their angle), three or more edges as their total length and three or
    more faces as their total area (PLAN-021 A4-05). A body-level pick falls
    through to the shape; two bodies read as the distance between them.
    """
    subobjects = list(subobjects or ())
    picks = subobjects or [s for s in shapes or () if s is not None]
    if len(subobjects) == 1:
        text = describe_subobject(subobjects[0])
        if text:
            return text
    elif len(picks) == 2:
        text = describe_distance(picks[0], picks[1])
        if text:
            return text
    elif len(subobjects) > 2:
        try:
            text = describe_many(_reading(subobjects))
        except Exception:  # noqa: BLE001 - an unreadable pick reads as nothing
            text = ""
        if text:
            return text
    if not subobjects:
        shapes = list(shapes or ())
        if len(shapes) == 1:
            text = describe_shape(shapes[0])
            if text:
                return text
    return EMPTY


# ---------------------------------------------------------------- runtime
#
# Below the divider the live selection is read. `statusbar.py` calls this.

#: The detail of the last two-pick reading, for the zone's tooltip.
_LAST_TOOLTIP = [""]
#: BUG-4513: the last reading, (key, picked shapes, text, tooltip). The status bar reads the zone on every
#: selection change and again on its tick after any model change; the same picks of the same shapes read the same.
#: The shapes are held, so a shape that changed cannot be taken for one that did not (`isSame`).
_LAST_READING = [None]
#: BUG-4518: whether the last `measurement_text` said the total area is still being read.
_PENDING = [False]


def _user_unit(value, dimension):  # pragma: no cover - requires the application
    """*value* in the unit the document's unit schema prefers for it."""
    import FoamApp  # noqa: PLC0415

    unit = {"length": "mm", "area": "mm^2", "volume": "mm^3", "mass": "kg"}[dimension]
    _text, factor, name = FoamApp.Units.Quantity(float(value), FoamApp.Units.Unit(unit)).getUserPreferred()
    return float(value) / float(factor), str(name).replace("^2", "²").replace("^3", "³")


def _use_user_units():  # pragma: no cover - requires the application
    try:
        import FoamApp  # noqa: PLC0415

        DECIMALS[0] = FoamApp.ParamGet("User parameter:BaseApp/Preferences/Units").GetInt("Decimals", 2)
        UNIT[0] = _user_unit
    except Exception:  # noqa: BLE001 - mm with two decimals is still a true reading
        UNIT[0] = _millimetres


def measurement_text():  # pragma: no cover - requires a GUI session
    """The zone's text for the current 3D selection.

    Every failure is swallowed to `EMPTY`. This runs from a selection observer,
    so an exception raised here would surface as a broken pick -- the status
    chip must never disrupt the selection it is describing.
    """
    import FoamGui  # noqa: PLC0415

    _LAST_TOOLTIP[0] = ""
    _PENDING[0] = False
    try:
        _use_user_units()
        try:
            from .placed_picks import placed_items  # noqa: PLC0415
        except ImportError:  # FoamCAD's flat module path
            from placed_picks import placed_items  # type: ignore[no-redef]  # noqa: PLC0415
        selected = placed_items(FoamGui.Selection.getSelectionEx())
        key, held = _reading_key(selected)
        last = _LAST_READING[0]
        if last is not None and key is not None and last[0] == key and _same_shapes(last[1], held):
            _LAST_TOOLTIP[0] = last[3]
            return last[2]
        text = _read_selection(selected)
        _LAST_READING[0] = None if _PENDING[0] else (key, held, text, _LAST_TOOLTIP[0])
        return text
    except Exception:  # noqa: BLE001 - a status chip must never disrupt selection
        return EMPTY


def _reading_key(selected):  # pragma: no cover - requires the application
    """What the reading depends on besides the shapes: the picks' names and the unit settings. None (read again)
    when a pick has no shape of its own to compare (a link reads its target's)."""
    names, held = [], []
    for item in selected:
        obj = getattr(item, "Object", None)
        shape = getattr(obj, "Shape", None) if obj is not None else None
        if shape is None or not hasattr(shape, "isSame"):
            return None, []
        names.append((getattr(item, "DocumentName", None), getattr(item, "ObjectName", None),
                      tuple(getattr(item, "SubElementNames", ()) or ()),
                      str(getattr(item, "Frame", ""))))
        held.append(shape)
    try:
        import FoamApp  # noqa: PLC0415

        schema = FoamApp.Units.getSchema()
    except Exception:  # noqa: BLE001 - no Units API: the decimals and the unit function still key it
        schema = None
    return (tuple(names), DECIMALS[0], schema, UNIT[0]), held


def _same_shapes(before, now) -> bool:
    try:
        return len(before) == len(now) and all(a.isSame(b) for a, b in zip(before, now))
    except Exception:  # noqa: BLE001 - not comparable: read again
        return False


def _read_selection(selected):  # pragma: no cover - requires a GUI session
    """`measurement_text` for *selected* (`Selection.getSelectionEx()`), read now."""
    subobjects = [sub for item in selected for sub in item.SubObjects]
    shapes = []
    if not subobjects:
        for item in selected:
            obj = getattr(item, "Object", None)
            shape = getattr(item, "PlacedShape", None) or (getattr(obj, "Shape", None) if obj is not None else None)
            if shape is not None:
                shapes.append(shape)
    picks = subobjects or shapes
    if not subobjects and any(is_large_body(shape) for shape in shapes):
        # BUG-2555: the pair reading takes each body's centre of mass (a volume integration); say what is free
        return describe_large_body(shapes[0]) if len(shapes) == 1 else tr("%s %d bodies") % (PREFIX, len(shapes))
    if len(picks) == 2:  # read the pair once, for the text and the tooltip
        reading = _reading(picks)
        _LAST_TOOLTIP[0] = pair_tooltip(reading)
        return describe_pair(reading) or EMPTY
    if _many_faces(subobjects) and areas_pending(subobjects):  # BUG-4518: large boundaries integrate on a thread
        _PENDING[0] = True
        return describe_area_pending(len(subobjects))
    if not subobjects and len(shapes) == 1 and volume_pending(shapes[0]):  # BUG-4603: adaptive, on a thread
        _PENDING[0] = True
        return describe_volume_pending()
    return describe(subobjects, shapes)


def _many_faces(subobjects) -> bool:
    from foamcad.cad.measure_ext import QUICK_MANY  # noqa: PLC0415

    return 2 < len(subobjects) <= QUICK_MANY and all(str(getattr(s, "ShapeType", "")) == "Face" for s in subobjects)


def measurement_pending() -> bool:
    """BUG-4518: whether the last `measurement_text` is waiting for an area thread; the status bar reads it again."""
    return _PENDING[0]


def measurement_tooltip() -> str:  # pragma: no cover - requires a GUI session
    """The detail of the reading `measurement_text` last made (minimum distance, deltas, angle), or ""."""
    return _LAST_TOOLTIP[0]


__all__ = [
    "DECIMALS", "EMPTY", "JOIN", "PREFIX", "UNIT", "describe", "describe_distance",
    "describe_many", "describe_pair", "describe_shape", "describe_subobject", "BODY_INLINE_FACES",
    "describe_large_body", "is_large_body", "areas_pending", "describe_area_pending",
    "body_volume", "volume_pending", "describe_volume_pending",
    "measurement_pending", "measurement_text", "measurement_tooltip", "number", "pair_tooltip", "PENDING", "quantity",
    "reading_rows",
    "radius_of", "with_radius", "as_picked",
]
