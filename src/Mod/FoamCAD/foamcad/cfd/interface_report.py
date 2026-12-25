# SPDX-License-Identifier: LGPL-2.1-or-later
"""Body-pair interface report, multi-seed and port names (G1 wave 2, CF-6 / CR-12; Q10, Q11).

Which pairs of bodies overlap, touch conformally, touch non-conformally, leave a
gap or are apart -- measured on the exact shapes, reported, and never acted on.
Ownership of an overlap is an engineering decision (fluid or solid?); a report
that fused the overlap, or made two touching solids one, would be making it
silently (Plan III.4(4)). So this module has no mutation path at all: the
facade op `CFD.INTERFACE_REPORT` is read-only.

The module is split the way `volume_review` is: classification, seed and
port-name bookkeeping are pure and tested without a kernel
(`Test/test_interface_report.py`); `measure` runs on shapes and is checked by
`Test/q11_cht_check.py`.

Kinds, by precedence:

  overlapping   the bodies share volume (`overlap_mm3` > `vol_tol`).
  conformal     touching within `tol`; every contact face matches one face of the
                other body exactly (equal area, fully covered): a shared face.
  non_conformal touching within `tol` but at least one contact face is only
                partly covered or split across several faces on the other side.
  edge_contact  touching within `tol` along an edge or point only (no area).
  gapped        no contact, nearest approach at most `max_gap`.
  separate      farther apart than `max_gap`.
"""

from __future__ import annotations

KINDS = ("overlapping", "conformal", "non_conformal", "edge_contact", "gapped", "separate")

#: Relative tolerance for "this face is fully covered / matched".
AREA_REL_TOL = 1e-6
#: Overlap below this volume is numerical noise from a shared face, not shared material.
VOL_TOL_MM3 = 1e-9

_ACTION = {
    "overlapping": ("Decide which body owns the overlap and cut it from the other; the report "
                    "never merges or removes material."),
    "conformal": "Shared face; ready to name as an interface.",
    "non_conformal": ("Contact patches differ between the bodies. Share Topology imprints them "
                      "so each patch is one face on both; nothing is imprinted by this report."),
    "edge_contact": "Touch along an edge or point only; they exchange no heat or flow.",
    "gapped": "A gap separates the bodies. Close it deliberately or widen the tolerance.",
    "separate": "Not interacting within the search distance.",
}


def _near(a: float, b: float) -> bool:
    return abs(a - b) <= AREA_REL_TOL * max(abs(a), abs(b), 1e-12)


def classify_pair(*, overlap_mm3, distance_mm, contacts, tol, max_gap,
                  vol_tol: float = VOL_TOL_MM3) -> dict:
    """Classify one body pair from measured numbers (see the module docstring).

    `contacts`: one dict per touching face pair, `{a, b, area_a, area_b, common_mm2}` --
    face names on side a / side b, their areas, and the area they share.
    """
    row = {
        "overlap_mm3": round(float(overlap_mm3), 9),
        "gap_mm": round(float(distance_mm), 9),
        "contact_area_mm2": 0.0,
        "paired": [],
        "unpaired": [],
    }
    if overlap_mm3 > vol_tol:
        row["kind"] = "overlapping"
    elif distance_mm <= tol:
        live = [c for c in contacts if c["common_mm2"] > tol * tol]
        if not live:
            row["kind"] = "edge_contact"
        else:
            row["contact_area_mm2"] = round(sum(c["common_mm2"] for c in live), 9)
            uses = {"a": {}, "b": {}}
            covered = {"a": {}, "b": {}}
            area = {"a": {}, "b": {}}
            for c in live:
                for side in ("a", "b"):
                    uses[side][c[side]] = uses[side].get(c[side], 0) + 1
                    covered[side][c[side]] = covered[side].get(c[side], 0.0) + c["common_mm2"]
                    area[side][c[side]] = c["area_" + side]
            good = set()
            for c in live:
                if (_near(c["common_mm2"], c["area_a"]) and _near(c["common_mm2"], c["area_b"])
                        and uses["a"][c["a"]] == 1 and uses["b"][c["b"]] == 1):
                    row["paired"].append({"a": c["a"], "b": c["b"],
                                          "area_mm2": round(c["common_mm2"], 9)})
                    good.update((("a", c["a"]), ("b", c["b"])))
            for side in ("a", "b"):
                for face in sorted(covered[side]):
                    if (side, face) in good:
                        continue
                    row["unpaired"].append({
                        "side": side, "face": face,
                        "area_mm2": round(area[side][face], 9),
                        "covered_fraction": round(min(1.0, covered[side][face] / area[side][face]), 9),
                    })
            row["kind"] = "conformal" if not row["unpaired"] else "non_conformal"
    elif distance_mm <= max_gap:
        row["kind"] = "gapped"
    else:
        row["kind"] = "separate"
    row["action"] = _ACTION[row["kind"]]
    return row


def summarise(rows) -> dict:
    counts = {k: 0 for k in KINDS}
    for r in rows:
        counts[r["kind"]] = counts.get(r["kind"], 0) + 1
    return {
        "counts": counts,
        "unpaired_faces": sum(len(r.get("unpaired") or ()) for r in rows),
        "clean": all(r["kind"] in ("conformal", "separate", "edge_contact") for r in rows),
    }


def describe_pair(r: dict) -> str:
    """One line for the review list: pair, kind and the number that matters."""
    kind = r["kind"]
    if kind == "overlapping":
        what = "overlap %.6g mm3" % r["overlap_mm3"]
    elif kind == "gapped":
        what = "gap %.6g mm" % r["gap_mm"]
    elif kind in ("conformal", "non_conformal"):
        what = "contact %.6g mm2" % r["contact_area_mm2"]
        if r.get("unpaired"):
            what += ", %d unpaired face(s)" % len(r["unpaired"])
    else:
        what = ""
    return ("%s / %s: %s %s" % (r["a"], r["b"], kind, what)).rstrip()


def seed_points(params: dict) -> list:
    """The seeds of an extraction: `seed` plus `seeds`, de-duplicated, in order."""
    out: list = []
    given = []
    if params.get("seed") is not None:
        given.append(("seed", params["seed"]))
    for i, p in enumerate(params.get("seeds") or ()):
        given.append((f"seeds[{i}]", p))
    for label, p in given:
        try:
            point = tuple(float(c) for c in p)
        except (TypeError, ValueError):
            raise ValueError(f"{label} needs three coordinates; got {p!r}") from None
        if len(point) != 3:
            raise ValueError(f"{label} needs three coordinates; got {list(p)!r}")
        if point not in out:
            out.append(point)
    return out


def named_ports(names: dict, ports: list) -> list:
    """Attach user port names to retained ports; refuse what cannot be kept.

    A name for an unknown id, for a port that did not land on the fluid, a blank
    name, or two names that differ only in case would each silently publish the
    wrong patch name, so each is refused with the ids that exist.
    """
    by_id = {p["id"]: p for p in ports}
    seen: dict = {}
    out = []
    for pid, name in names.items():
        if pid not in by_id:
            raise ValueError(
                f"port_names: {pid!r} is not an accepted opening; accepted ports are "
                f"{sorted(by_id)}")
        text = str(name).strip()
        if not text:
            raise ValueError(f"port_names: the name for {pid} is blank")
        if text.lower() in seen:
            raise ValueError(
                f"port_names: {pid} and {seen[text.lower()]} would both be named {text!r}")
        seen[text.lower()] = pid
        port = by_id[pid]
        if not port.get("retained"):
            raise ValueError(
                f"port_names: {pid} is not on the extracted fluid (no fluid face lies in its "
                f"plane), so the name {text!r} would label nothing")
        out.append({"id": pid, "name": text, "cavity": port["cavity"],
                    "fluid_face": port["fluid_face"],
                    "fluid_faces": list(port.get("fluid_faces") or [port["fluid_face"]])})
    return out


# --------------------------------------------------------------------------
# Kernel half
# --------------------------------------------------------------------------


def _boxes_apart(a, b, reach: float) -> bool:
    return (a.XMax + reach < b.XMin or b.XMax + reach < a.XMin
            or a.YMax + reach < b.YMin or b.YMax + reach < a.YMin
            or a.ZMax + reach < b.ZMin or b.ZMax + reach < a.ZMin)


def _kernel_common(fa, fb, tol: float) -> float:
    return float(sum(f.Area for f in fa.common(fb, tol).Faces))


#: Sample grid (per direction) of the fallback for faces the kernel cannot intersect.
SAMPLE_GRID = 12


def _sampled_common_area(fa, fb, tol: float) -> float:
    """Area of `fa` lying on `fb`, estimated by sampling, for pairs the kernel refuses (BUG-550).

    A curved contact (a pipe in a bore, a sphere in a socket) can be a surface pair
    the boolean cannot intersect; counting it as no contact made a perfect fit an
    unpaired face. Here `fa`'s own points are tested against `fb`: all within `tol`
    means `fa` is fully on `fb` (the area is exact); some means a partial contact,
    reported as the sampled fraction of `fa` (an estimate, never enough to pair);
    none means no contact.
    """
    import Part  # noqa: PLC0415

    u0, u1, v0, v1 = fa.ParameterRange
    inside = total = 0
    for i in range(SAMPLE_GRID):
        for j in range(SAMPLE_GRID):
            u = u0 + (u1 - u0) * (i + 0.5) / SAMPLE_GRID
            v = v0 + (v1 - v0) * (j + 0.5) / SAMPLE_GRID
            try:
                if not fa.isPartOfDomain(u, v):
                    continue
                point = fa.valueAt(u, v)
                total += 1
                if fb.distToShape(Part.Vertex(point))[0] <= tol:
                    inside += 1
            except Exception:  # noqa: BLE001 - an unsampleable point proves nothing
                continue
    if total == 0 or inside == 0:
        return 0.0
    if inside == total:
        return float(fa.Area)
    return float(fa.Area) * inside / total * (1.0 - 1e-3)  # estimate: strictly below "fully covered"


def _common_area(fa, fb, tol: float) -> float:
    """Area shared by two faces within `tol` (0.0 if they only meet on an edge)."""
    try:
        return _kernel_common(fa, fb, tol)
    except Exception:  # noqa: BLE001 - a surface pair the kernel cannot intersect
        return _sampled_common_area(fa, fb, tol)


def _face_at(shape, point) -> str:
    """The face of `shape` nearest `point`, as 'FaceN'."""
    import Part  # noqa: PLC0415

    vertex = Part.Vertex(point)
    best = min(range(len(shape.Faces)), key=lambda i: shape.Faces[i].distToShape(vertex)[0])
    return f"Face{best + 1}"


def measure(named, *, tol: float, max_gap: float, vol_tol: float = VOL_TOL_MM3,
            progress=None) -> list:
    """Classify every pair of `named` ([(name, shape)]); read-only.

    One row per pair, `{a, b, kind, ...}`. Pairs whose bounding boxes are more
    than `max_gap` apart are `separate` without further measurement. A pair the
    kernel cannot measure is `unmeasured`, never guessed. `progress(done, total,
    a, b)`, when given, is called as each pair starts (BUG-551), so a long run on a
    large assembly can show where it is.
    """
    from ..cad import overlap as shared  # noqa: PLC0415 - BUG-4909: an empty common is not taken as apart

    rows = []
    total = len(named) * (len(named) - 1) // 2
    done = 0
    for i in range(len(named)):
        for j in range(i + 1, len(named)):
            (na, sa), (nb, sb) = named[i], named[j]
            done += 1
            if progress is not None:
                progress(done, total, na, nb)
            if _boxes_apart(sa.BoundBox, sb.BoundBox, max_gap):
                row = classify_pair(overlap_mm3=0.0, distance_mm=max_gap + 1.0, contacts=[],
                                    tol=tol, max_gap=max_gap)
                row["gap_mm"] = None
                rows.append({"a": na, "b": nb, **row})
                continue
            try:
                distance, pts, _info = sa.distToShape(sb)
                # Shared volume needs distance 0; the full solid boolean is the costly step
                # of a pair, so it only runs for bodies that touch (BUG-551).
                found = shared.measure(sa, sb, tol, contact=False) if distance <= tol else None
                common = found.common if found is not None else None
                overlap = found.volume if found is not None else 0.0
            except Exception:  # noqa: BLE001 - kernel refusal: say so, do not guess
                found = overlap = None
            if overlap is None:
                action = ("These bodies overlap, but the kernel could not measure the volume they share; repair "
                          "them first." if found is not None and not found.failed else
                          "The kernel could not measure these bodies; repair them first.")
                rows.append({"a": na, "b": nb, "kind": "unmeasured", "overlap_mm3": None,
                             "gap_mm": None, "contact_area_mm2": 0.0, "paired": [], "unpaired": [],
                             "action": action})
                continue
            contacts = []
            if overlap <= vol_tol and distance <= tol:
                for ia, fa in enumerate(sa.Faces, start=1):
                    for ib, fb in enumerate(sb.Faces, start=1):
                        if _boxes_apart(fa.BoundBox, fb.BoundBox, tol):
                            continue
                        area = _common_area(fa, fb, tol)
                        if area > 0.0:
                            contacts.append({"a": f"Face{ia}", "b": f"Face{ib}", "area_a": fa.Area,
                                             "area_b": fb.Area, "common_mm2": area})
            row = classify_pair(overlap_mm3=overlap, distance_mm=distance, contacts=contacts,
                                tol=tol, max_gap=max_gap, vol_tol=vol_tol)
            if row["kind"] == "gapped" and pts:
                p, q = pts[0]
                row["location"] = [round((p.x + q.x) / 2, 6), round((p.y + q.y) / 2, 6),
                                   round((p.z + q.z) / 2, 6)]
                row["nearest_faces"] = [f"{na}.{_face_at(sa, p)}", f"{nb}.{_face_at(sb, q)}"]
            elif row["kind"] == "overlapping":
                solids = [x for x in common.Solids if abs(x.Volume) > vol_tol] or list(common.Solids)
                weight = sum(abs(x.Volume) for x in solids) or 1.0
                c = [sum(abs(x.Volume) * getattr(x.CenterOfMass, axis) for x in solids) / weight
                     for axis in ("x", "y", "z")]
                row["location"] = [round(v, 6) for v in c]
            rows.append({"a": na, "b": nb, **row})
    return rows
