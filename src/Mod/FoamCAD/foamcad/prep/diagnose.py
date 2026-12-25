# SPDX-License-Identifier: LGPL-2.1-or-later
"""Geometry diagnostics (Master Plan 9.1, 13.2).

FC5's first exit criterion is that the reference dirty-geometry corpus is
*classified correctly* -- not repaired, classified. Telling a user "this shape
is invalid" is nearly useless; telling them "it has 3 free edges and an open
shell, so it is a surface model, not a solid" is actionable.

So each finding carries the 13.4 fields: a stable ID, the affected entity, an
explanation, evidence, a suggested action, and whether an automatic repair
exists. A diagnostic that cannot say what to do next has not finished its job.

Diagnostics are strictly read-only. 3.8 forbids silent geometry modification,
and a "check" that quietly healed something on the way past would be exactly
that.

`Finding` and the severity ladder are pure Python; only `analyze` touches the
kernel.
"""

from __future__ import annotations

from ..cad.tolerance_health import valid_in_own_frame  # noqa: E402 - BUG-2497: the one validity rule

from dataclasses import dataclass, field

from ..semantic.validate import Finding, Severity

#: Below this a face is a sliver: it exists topologically but has no useful
#: area, and a mesher will either drop it or produce a degenerate cell.
SLIVER_AREA_MM2 = 1e-6

#: Below this an edge is shorter than any mesh element anyone would ask for.
SHORT_EDGE_MM = 1e-4

#: A face whose aspect ratio exceeds this is a sliver by shape rather than by
#: area -- long and thin, which is what actually breaks a boundary layer.
SLIVER_ASPECT = 1000.0

#: The absolute limits above are floors, not the working thresholds. A 0.01 mm
#: step on a 100 mm part is a sliver whatever its area, and a 0.01 mm edge on a
#: 10 m hull is not worth a finding. So the working thresholds scale with the
#: model: a short edge is one below this fraction of the bounding diagonal ...
RELATIVE_SHORT_EDGE = 1e-4

#: ... or, when the caller declares the target cell size it will mesh at, below
#: this fraction of that size -- the declared size is the better yardstick,
#: because it is what the mesher will actually be asked to resolve.
CELL_SHORT_EDGE = 0.1


@dataclass
class Diagnosis:
    """The result of analysing one shape (9.1)."""

    entity: str
    findings: list[Finding] = field(default_factory=list)
    is_valid: bool = True
    is_solid: bool = False
    is_closed: bool = False
    faces: int = 0
    edges: int = 0
    free_edges: int = 0
    solids: int = 0
    shells: int = 0
    volume_mm3: float = 0.0
    area_mm2: float = 0.0
    thresholds: dict = field(default_factory=dict)

    @property
    def blocking(self) -> list[Finding]:
        return [f for f in self.findings if f.severity is Severity.BLOCKING]

    @property
    def warnings(self) -> list[Finding]:
        return [f for f in self.findings if f.severity is Severity.WARNING]

    @property
    def clean(self) -> bool:
        return not self.blocking and not self.warnings

    @property
    def repairable(self) -> list[Finding]:
        """9.1 -> 9.2: which findings a repair could act on."""
        return [f for f in self.findings if f.auto_repair_available]

    def classification(self) -> str:
        """A one-word verdict, for the corpus.

        Exit criterion 1 is about *classification*, so the corpus asserts this
        string. It is deliberately coarse: the findings carry the detail.
        """
        if not self.is_valid:
            return "invalid"
        if self.solids and self.is_closed:
            return "solid"
        if self.free_edges:
            return "open_shell"
        if self.faces:
            return "surface"
        return "empty"

    def to_dict(self) -> dict:
        return {
            "entity": self.entity,
            "classification": self.classification(),
            "is_valid": self.is_valid,
            "is_solid": self.is_solid,
            "is_closed": self.is_closed,
            "faces": self.faces,
            "edges": self.edges,
            "free_edges": self.free_edges,
            "solids": self.solids,
            "shells": self.shells,
            "volume_mm3": self.volume_mm3,
            "area_mm2": self.area_mm2,
            "thresholds": self.thresholds,
            "findings": [
                {
                    "id": f.finding_id,
                    "severity": f.severity.value,
                    "entity": f.entity,
                    "explanation": f.explanation,
                    "evidence": f.evidence,
                    "suggested_action": f.suggested_action,
                    "auto_repair_available": f.auto_repair_available,
                }
                for f in self.findings
            ],
        }


def _free_edges(shape) -> list[int]:
    """Edges belonging to exactly one face (9.1: free edges).

    A closed solid has none. Any free edge means the shell is open somewhere,
    which is the single most common reason an imported STEP will not mesh.

    Counted over WIRES, not over `face.Edges`, and this is the whole
    correctness of the function.

    A periodic face -- a cylinder, a sphere, a torus, every bore and every
    fillet -- is closed by a SEAM edge. The seam belongs to one face and is
    traversed twice by that face's wire, once in each direction. `face.Edges`
    lists it once, so a use-count over it read every seam as free: a plain
    cylinder reported 1, a sphere 3, a torus 2, a three-bore plate 3, all while
    `isClosed()` was True. §9.1 treats a free edge as "the shell is open
    somewhere", so `PREP.ANALYZE` was reporting a hole in essentially every
    real CFD model, since curved faces are not exotic.

    `wire.OrderedEdges` lists the seam twice, which is what a seam topologically
    is. Degenerate edges are skipped: a sphere's poles are zero-length, used
    once, and bound nothing.
    """
    from collections import Counter  # noqa: PLC0415

    counts: Counter = Counter()
    for face in shape.Faces:
        for wire in face.Wires:
            for edge in wire.OrderedEdges:
                if getattr(edge, "Degenerated", False):
                    continue
                counts[edge.hashCode()] += 1

    free = []
    for index, edge in enumerate(shape.Edges, start=1):
        if getattr(edge, "Degenerated", False):
            continue
        if counts.get(edge.hashCode(), 0) == 1:
            free.append(index)
    return free


def thresholds(shape, target_size_mm: float | None = None, min_feature_mm: float | None = None) -> dict:
    """The working sliver / short-edge thresholds for this shape (IB-03).

    Size-relative, never below the absolute floors: against a declared target
    cell size when there is one, otherwise against the bounding diagonal.
    """
    try:
        diagonal = float(shape.BoundBox.DiagonalLength) if shape.Faces else 0.0
    except Exception:  # noqa: BLE001 - an empty shape has no box
        diagonal = 0.0
    if min_feature_mm:
        # R4-m59: one number -- the smallest feature that matters -- is the short-edge length and
        # the square root of the sliver area at once.
        basis, short = "min_feature", float(min_feature_mm)
    elif target_size_mm:
        basis, short = "target_size", CELL_SHORT_EDGE * float(target_size_mm)
    else:
        basis, short = "diagonal", RELATIVE_SHORT_EDGE * diagonal
    short = max(SHORT_EDGE_MM, short)
    return {
        "basis": basis,
        "diagonal_mm": round(diagonal, 9),
        "target_size_mm": float(target_size_mm) if target_size_mm else None,
        "min_feature_mm": short,
        "short_edge_mm": short,
        "sliver_area_mm2": max(SLIVER_AREA_MM2, short * short),
        "sliver_aspect": SLIVER_ASPECT,
    }


def _aspect(face) -> float:
    """Length over width of a face: (half its boundary length)^2 / area.

    A long thin rectangle L x w gives ~L/w; a square gives 4. A seam is
    counted twice, which raises the ratio of a cylinder slightly; it stays far
    below SLIVER_ASPECT for any face a mesher could resolve.
    """
    area = float(face.Area)
    if area <= 0.0:
        return float("inf")
    half = sum(edge.Length for wire in face.Wires for edge in wire.OrderedEdges) / 2.0
    return half * half / area


def _known_valid(shape) -> bool:
    """BUG-3222: a shape this process already validated (direct.stack's TShape memo) is not validated again."""
    from ..direct import stack  # noqa: PLC0415
    return stack.known_valid(shape)


def analyze(
    shape,
    entity: str = "",
    *,
    target_size_mm: float | None = None,
    interference: bool = False,
    gap_mm: float | None = None,
    min_feature_mm: float | None = None,
) -> Diagnosis:
    """Run the 9.1 diagnostic checks. Read-only.

    Returns a Diagnosis whose findings carry 13.4's required fields, so a
    caller can act rather than merely despair.

    `interference=True` adds the IB-06 checks (`interference_findings`) over the
    shape's solids. It is opt-in so a caller that maps every finding ID it can
    receive (publish) is not handed new IDs it has not mapped.
    """
    result = Diagnosis(
        entity=entity,
        is_valid=valid_in_own_frame(shape) if not _known_valid(shape) else True,
        faces=len(shape.Faces),
        edges=len(shape.Edges),
        solids=len(shape.Solids),
        shells=len(shape.Shells),
        area_mm2=round(shape.Area, 9),
    )
    result.is_solid = bool(shape.Solids)
    limits = result.thresholds = thresholds(shape, target_size_mm, min_feature_mm)
    if shape.Solids:
        from ..cad.volume import material_volume  # noqa: PLC0415 - BUG-257: OffsetSurface solids

        # BUG-1860: a compound's own Volume is not the sum of its solids' volumes (a loose face or
        # shell adds a spurious term even beside one solid); anything but a bare Solid reports the sum
        result.volume_mm3 = round(material_volume(shape), 9)
    else:
        result.volume_mm3 = 0.0

    try:
        result.is_closed = bool(shape.Solids) and all(
            solid.isClosed() for solid in shape.Solids
        )
    except Exception:  # noqa: BLE001 - isClosed is not defined for every type
        result.is_closed = False

    # -- invalid shape (9.1) -------------------------------------------
    if not result.is_valid:
        result.findings.append(
            Finding(
                finding_id="GEOM.INVALID_SHAPE",
                severity=Severity.BLOCKING,
                entity=entity,
                explanation="the shape fails the kernel's own validity check",
                evidence={"faces": result.faces, "solids": result.solids},
                suggested_action="Run PREP.HEAL",
                auto_repair_available=True,
            )
        )

    # -- empty ----------------------------------------------------------
    if not result.faces:
        result.findings.append(
            Finding(
                finding_id="GEOM.EMPTY",
                severity=Severity.BLOCKING,
                entity=entity,
                explanation="the shape has no faces",
                evidence={},
                suggested_action="Check the import; the file may be empty or unreadable",
                auto_repair_available=False,
            )
        )
        return result

    # -- free edges and open shells (9.1) -------------------------------
    free = _free_edges(shape)
    result.free_edges = len(free)
    if free:
        result.findings.append(
            Finding(
                finding_id="GEOM.FREE_EDGES",
                severity=Severity.BLOCKING if result.solids else Severity.WARNING,
                entity=entity,
                explanation=(
                    f"{len(free)} edge(s) belong to only one face, so the shell "
                    f"is open. A shape with free edges cannot bound a fluid "
                    f"volume."
                ),
                evidence={"count": len(free), "edges": free[:20]},
                suggested_action="Run PREP.SEW to stitch the faces, then PREP.HEAL",
                auto_repair_available=True,
            )
        )

    # -- edges shared by more than two faces (wave D1, R4-m13) ------------
    from .repair_extra import non_manifold_edges  # noqa: PLC0415 - repair_extra imports this module

    shared = non_manifold_edges(shape)
    if shared:
        result.findings.append(
            Finding(
                finding_id="GEOM.NON_MANIFOLD",
                severity=Severity.BLOCKING if result.solids else Severity.WARNING,
                entity=entity,
                explanation=(
                    f"{len(shared)} edge(s) are shared by more than two faces of one shell, "
                    f"so it is not a manifold surface and cannot bound one fluid volume."
                ),
                evidence={"count": len(shared), "edges": shared[:20]},
                suggested_action="Run PREP.FIX_TOPOLOGY (mode non_manifold) to split it into manifold pieces",
                auto_repair_available=True,
            )
        )

    if not result.solids:
        result.findings.append(
            Finding(
                finding_id="GEOM.NO_SOLID",
                severity=Severity.WARNING,
                entity=entity,
                explanation=(
                    "the shape contains no solids; it is a surface model. CFD "
                    "domain creation needs a closed solid."
                ),
                evidence={"faces": result.faces, "shells": result.shells},
                suggested_action="Run PREP.SEW with solid=True once the shell is closed",
                auto_repair_available=True,
            )
        )
    elif not result.is_closed:
        result.findings.append(
            Finding(
                finding_id="GEOM.OPEN_SHELL",
                severity=Severity.BLOCKING,
                entity=entity,
                explanation="a solid's shell is not closed",
                evidence={"solids": result.solids},
                suggested_action="Run PREP.HEAL",
                auto_repair_available=True,
            )
        )

    # -- zero or near-zero volume (9.1) ---------------------------------
    if result.solids and result.volume_mm3 <= SLIVER_AREA_MM2:
        result.findings.append(
            Finding(
                finding_id="GEOM.ZERO_VOLUME",
                severity=Severity.BLOCKING,
                entity=entity,
                explanation=f"the solid has no usable volume ({result.volume_mm3} mm^3)",
                evidence={"volume_mm3": result.volume_mm3},
                suggested_action="Check the import units and scale",
                auto_repair_available=False,
            )
        )

    # -- sliver faces (9.1): negligible area, or long and thin (IB-03) ----
    by_area = []
    by_aspect = []
    for index, face in enumerate(shape.Faces, start=1):
        if face.Area < limits["sliver_area_mm2"]:
            by_area.append(index)
        elif _aspect(face) > SLIVER_ASPECT:
            by_aspect.append(index)
    slivers = sorted(by_area + by_aspect)
    if slivers:
        result.findings.append(
            Finding(
                finding_id="GEOM.SLIVER_FACES",
                severity=Severity.WARNING,
                entity=entity,
                explanation=(
                    f"{len(slivers)} face(s) are slivers: {len(by_area)} below "
                    f"{limits['sliver_area_mm2']:.3g} mm^2, {len(by_aspect)} "
                    f"longer than {SLIVER_ASPECT:g}x their width. A mesher "
                    f"will drop them or produce degenerate cells."
                ),
                evidence={
                    "count": len(slivers), "faces": slivers[:20],
                    "by_area": by_area[:20], "by_aspect": by_aspect[:20],
                },
                suggested_action="Run PREP.REMOVE_SMALL",
                auto_repair_available=True,
            )
        )

    # -- short edges (9.1), relative to the model (IB-03) ---------------
    short = [
        index
        for index, edge in enumerate(shape.Edges, start=1)
        if not getattr(edge, "Degenerated", False)
        and edge.Length < limits["short_edge_mm"]
    ]
    if short:
        result.findings.append(
            Finding(
                finding_id="GEOM.SHORT_EDGES",
                severity=Severity.WARNING,
                entity=entity,
                explanation=(
                    f"{len(short)} edge(s) are shorter than "
                    f"{limits['short_edge_mm']:.3g} mm ({limits['basis']}-"
                    f"relative) and will force an unnecessarily fine mesh"
                ),
                evidence={"count": len(short), "edges": short[:20]},
                suggested_action="Run PREP.REMOVE_SMALL",
                auto_repair_available=True,
            )
        )

    # -- disconnected bodies (9.1) --------------------------------------
    if result.solids > 1:
        result.findings.append(
            Finding(
                finding_id="GEOM.MULTIPLE_SOLIDS",
                severity=Severity.INFO,
                entity=entity,
                explanation=(
                    f"the shape contains {result.solids} solids. This is normal "
                    f"for an assembly and a problem for a single fluid domain."
                ),
                evidence={"solids": result.solids},
                suggested_action="Split into separate bodies, or select the one you mean",
                auto_repair_available=False,
            )
        )

    if interference:
        solids = list(shape.Solids)
        result.findings.extend(
            interference_findings(
                solids, entity=entity, gap_mm=gap_mm, target_size_mm=target_size_mm,
            )
        )
        if not solids:
            # Surface lumps that cross each other have no solid to carry the finding (R4-m14):
            # the kernel's check on the whole shape reports it.
            if shape.Shells:
                result.findings.extend(interference_findings([shape], entity=entity))

    return result


#: Below this a common volume is numerical noise from touching faces, not an
#: overlap (mm^3).
OVERLAP_VOLUME_MM3 = 1e-6

#: Without a declared cell size, a gap narrower than this fraction of the
#: bodies' combined diagonal is reported as thin (IB-06).
RELATIVE_GAP = 1e-2

#: Face pairs sectioned when locating a self-intersection; the check itself is
#: the kernel's, this only bounds the cost of finding a witness point.
_SELF_INTERSECT_PAIRS = 5000


def _point(vector) -> list[float]:
    return [round(float(vector.x), 6), round(float(vector.y), 6), round(float(vector.z), 6)]


def _self_intersection_witness(solid):
    """A point where two non-adjacent faces of `solid` cross, or None."""
    faces = list(solid.Faces)
    edges_of = [{e.hashCode() for e in face.Edges} for face in faces]
    tried = 0
    for i, a in enumerate(faces):
        for j in range(i + 1, len(faces)):
            if edges_of[i] & edges_of[j]:
                continue
            b = faces[j]
            if not a.BoundBox.intersect(b.BoundBox):
                continue
            tried += 1
            if tried > _SELF_INTERSECT_PAIRS:
                return None
            try:
                section = a.section(b)
            except Exception:  # noqa: BLE001 - a failed section is no witness
                continue
            if section.Vertexes or section.Edges:
                return {"faces": [i + 1, j + 1], "location_mm": _point(section.BoundBox.Center)}
    return None


def interference_findings(
    bodies,
    *,
    entity: str = "",
    gap_mm: float | None = None,
    target_size_mm: float | None = None,
) -> list[Finding]:
    """Self-intersection, overlap and thin-gap findings (IB-06). Read-only.

    `bodies` is a list of shapes, or of `(label, shape)` pairs; labels name the
    bodies in the evidence (default `Solid<n>`). Every finding carries
    `evidence["location_mm"]`, a witness point the GUI can frame.

    * GEOM.SELF_INTERSECT (blocking): the kernel's own `check(True)` reports a
      BOPAlgo self-intersection in one body. `isValid()` does not.
    * GEOM.OVERLAP (blocking): two bodies share volume. Located at the centre
      of the common region; `evidence["volume_mm3"]` says how much (None: not known).
    * GEOM.OVERLAP_UNCHECKED (warning): the kernel could not say whether two bodies overlap.
    * GEOM.THIN_GAP (warning): two bodies are closer than `gap_mm` without
      touching. Located midway between the closest points. `gap_mm` defaults
      to the target cell size, else `RELATIVE_GAP` of the combined diagonal.

    Pairs are found with a sort-and-sweep over bounding boxes enlarged by the
    gap, so disjoint bodies cost one box comparison, not a boolean.
    """
    items = []
    for index, body in enumerate(bodies, start=1):
        label, shape = body if isinstance(body, tuple) else (f"Solid{index}", body)
        if shape is None or shape.isNull():
            continue
        items.append((str(label), shape))
    findings: list[Finding] = []
    if not items:
        return findings

    for label, shape in items:
        try:
            shape.check(True)
            continue
        except Exception as exc:  # noqa: BLE001 - the kernel reports by raising
            if "SelfIntersect" not in str(exc):
                continue
        witness = _self_intersection_witness(shape) or {
            "faces": [], "location_mm": _point(shape.BoundBox.Center),
        }
        findings.append(
            Finding(
                finding_id="GEOM.SELF_INTERSECT",
                severity=Severity.BLOCKING,
                entity=entity or label,
                explanation=(
                    f"{label} intersects itself. The kernel's validity flag misses "
                    f"this; a mesher will not."
                ),
                evidence={"bodies": [label], **witness},
                suggested_action="Rebuild or heal the self-intersecting faces",
                auto_repair_available=False,
            )
        )

    if len(items) < 2:
        return findings
    from ..cad import overlap  # noqa: PLC0415
    from .policy import DEFAULT_TOLERANCE_MM  # noqa: PLC0415

    combined = items[0][1].BoundBox
    for _label, shape in items[1:]:
        combined = combined.united(shape.BoundBox)
    if gap_mm is None:
        gap_mm = float(target_size_mm) if target_size_mm else RELATIVE_GAP * combined.DiagonalLength

    boxes = []
    for position, (_label, shape) in enumerate(items):
        box = shape.BoundBox
        box.enlarge(gap_mm / 2.0)
        boxes.append((box.XMin, position, box))
    boxes.sort(key=lambda entry: (entry[0], entry[1]))
    for k, (_x, i, box_i) in enumerate(boxes):
        for _x2, j, box_j in boxes[k + 1:]:
            if box_j.XMin > box_i.XMax:
                break
            if not box_i.intersect(box_j):
                continue
            (label_a, a), (label_b, b) = sorted((items[i], items[j]), key=lambda it: it[0])
            found = overlap.measure(a, b, DEFAULT_TOLERANCE_MM, contact=False)
            volume = found.volume
            if found.failed:  # BUG-4909: no answer is not "no overlap"
                findings.append(
                    Finding(
                        finding_id="GEOM.OVERLAP_UNCHECKED",
                        severity=Severity.WARNING,
                        entity=entity or label_a,
                        explanation=(f"{label_a} and {label_b} could not be compared for an overlap: "
                                     f"{found.failed}."),
                        evidence={"bodies": [label_a, label_b],
                                  "location_mm": _point(a.BoundBox.intersected(b.BoundBox).Center)},
                        suggested_action="Repair the two bodies, then check again",
                        auto_repair_available=False,
                    )
                )
                continue
            if found.exceeds(OVERLAP_VOLUME_MM3):
                # BUG-1861: an exact repeat (the overlap is the whole of both bodies) is a duplicate
                # import, not two parts to fuse; point at the operation that removes it.
                try:
                    duplicate = volume is not None and (abs(volume - a.Volume) <= 1e-6 * max(volume, 1.0)
                                                        and abs(volume - b.Volume) <= 1e-6 * max(volume, 1.0))
                except Exception:  # noqa: BLE001
                    duplicate = False
                by = " (the shared volume could not be measured)" if volume is None else f" by {volume:.6g} mm^3"
                findings.append(
                    Finding(
                        finding_id="GEOM.OVERLAP",
                        severity=Severity.BLOCKING,
                        entity=entity or label_a,
                        explanation=(
                            f"{label_a} and {label_b} overlap{by}. "
                            + (f"They are identical: {label_b} is a repeat of {label_a}."
                               if duplicate else
                               "A fluid domain cannot be cut from interpenetrating bodies.")
                        ),
                        evidence={
                            "bodies": [label_a, label_b],
                            "volume_mm3": None if volume is None else round(volume, 9),
                            "location_mm": _point(found.point if found.common is None else found.common.BoundBox.Center),
                        },
                        suggested_action=(
                            "Run PREP.REMOVE_DUPLICATES to drop the repeated body" if duplicate
                            else "Fuse or cut the bodies so they only touch"),
                        auto_repair_available=False,
                    )
                )
                continue
            try:
                distance, pairs, _info = a.distToShape(b)
            except Exception:  # noqa: BLE001
                continue
            if 1e-7 < distance < gap_mm:
                p, q = pairs[0]
                findings.append(
                    Finding(
                        finding_id="GEOM.THIN_GAP",
                        severity=Severity.WARNING,
                        entity=entity or label_a,
                        explanation=(
                            f"{label_a} and {label_b} are {distance:.6g} mm apart, "
                            f"under the {gap_mm:.6g} mm gap threshold. The gap "
                            f"needs cells across it, or it should be closed."
                        ),
                        evidence={
                            "bodies": [label_a, label_b],
                            "distance_mm": round(distance, 9),
                            "gap_mm": gap_mm,
                            "location_mm": _point((p + q) * 0.5),
                            "points_mm": [_point(p), _point(q)],
                        },
                        suggested_action="Close the gap, or declare a finer cell size",
                        auto_repair_available=False,
                    )
                )
    return findings


def openings(shape) -> list[dict]:
    """The loops of free edges, i.e. the openings a cap would close (IB-07).

    Each entry says whether the loop is closed and planar (a planar cap fits)
    and gives its 1-based `edges` in `shape.Edges`, for selection.
    """
    import Part  # noqa: PLC0415

    free = _free_edges(shape)
    if not free:
        return []
    by_hash = {shape.Edges[i - 1].hashCode(): i for i in free}
    listed = []
    for cluster in Part.sortEdges([shape.Edges[i - 1] for i in free]):
        try:
            wire = Part.Wire(cluster)
            closed = bool(wire.isClosed())
        except Exception:  # noqa: BLE001 - an unorderable loop is still an opening
            wire, closed = Part.Compound(cluster), False
        try:
            planar = closed and wire.findPlane() is not None
        except Exception:  # noqa: BLE001
            planar = False
        listed.append(
            {
                "opening": len(listed) + 1,
                "closed": closed,
                "planar": planar,
                "edges": sorted(by_hash.get(e.hashCode(), 0) for e in cluster),
                "perimeter_mm": round(sum(e.Length for e in cluster), 9),
                "centre_mm": _point(wire.BoundBox.Center),
            }
        )
    return listed


def scale_sanity(shape, entity: str = "") -> list[Finding]:
    """Geometry scale sanity check (8.2 step 9).

    A STEP whose units were misread is not invalid -- it is valid and 1000x
    wrong, which nothing downstream will notice. Flagging an implausible
    bounding box is the only cheap defence, and it is advisory because a real
    model *might* be 8 metres across.
    """
    box = shape.BoundBox
    diagonal = box.DiagonalLength
    findings: list[Finding] = []

    if diagonal < 1e-3:
        findings.append(
            Finding(
                finding_id="SCALE.SUSPICIOUSLY_SMALL",
                severity=Severity.WARNING,
                entity=entity,
                explanation=(
                    f"the model is {diagonal:.6g} mm across. If the source was "
                    f"in metres and was read as millimetres, it would look like "
                    f"this."
                ),
                evidence={"diagonal_mm": diagonal},
                suggested_action="Confirm the import units",
                auto_repair_available=False,
            )
        )
    elif diagonal > 1e6:
        findings.append(
            Finding(
                finding_id="SCALE.SUSPICIOUSLY_LARGE",
                severity=Severity.WARNING,
                entity=entity,
                explanation=(
                    f"the model is {diagonal:.6g} mm across (>1 km). If the "
                    f"source was in millimetres and was read as metres, it "
                    f"would look like this."
                ),
                evidence={"diagonal_mm": diagonal},
                suggested_action="Confirm the import units",
                auto_repair_available=False,
            )
        )
    return findings
