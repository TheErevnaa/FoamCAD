# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2481 / BUG-2488 (cost): a body whose sub-shapes carry long location chains, rebuilt with them baked in.

Cause (2A r10, `Plan/artifacts/plan-021-20261111/2A/r10-bug2488/`): every chained document feature (Part::Cut,
Part::MultiFuse ... over placed tools) wraps the sub-shapes of its result in one more location, about two
elementary items per feature, so a body at the end of a feature chain carries chains of 20-30 items that mostly
net to identity (pavilion vents50 FCStd body: 538 locations, longest 30, 153 of 8 or more). OCCT returns a
transformed copy of the surface and of every curve for each such use, and every Boolean and classifier call on
the body pays for it: pavilion Face3 (330 vent holes) against one slab 4.8 s, 0.73 s with the locations baked,
0.77 s read back from STEP; a synthetic chain of 12 Part::Cut features (chain 22, 101 holes) 4.7x slower on the
face, 2.4x on the body Cut. Refine and heal neither create nor remove the chains; a raw Boolean (depth 1-2) is
not slow, nor is a non-periodic closed B-spline face as such (the BUG-2481 symptom, not its cause).

`unclosed` is the cheap test for the cause (the location records of the body's BRep, 0.3 s on the pavilion);
`reclosed` the one-time repair, checked before it is adopted: in memory through `Part.Shape.removeLocations`
when the build has it (FoamCAD core patch, build 3), otherwise OCCT's own STEP writer and reader. Nothing is
written next to the model.
"""

#: a rebuilt body is adopted only within this relative volume change and with no element added or lost. It is
#: the source's volume that is off: OCCT integrates a non-periodic full-turn face less exactly (the refined
#: pavilion reads 1.2e-6 above its original STEP import, the re-read body matches that import to 1e-8; a
#: non-periodic B-spline cylinder 1.3e-4 above its periodic self).
VOLUME_SLACK = 1.0e-3
#: a location record counts as a chain from this many elementary items (pavilion 8-30; a raw Boolean 1-2)
CHAIN_LIMIT = 8
_RECLOSED = []      # (source shape, fingerprint, result or None)
_RECLOSED_KEEP = 4
_UNCLOSED = []      # BUG-2644: (shape, chain count) of the last few scans, clean ones too
_UNCLOSED_KEEP = 4


def _chain_lengths(text):
    """Elementary-item count of every location record in the BRep text ``text`` (its ``Locations`` section)."""
    lines = text.splitlines()
    at = next(k for k, line in enumerate(lines) if line.startswith("Locations"))
    size = {}
    k = at + 1
    for index in range(1, int(lines[at].split()[1]) + 1):
        tokens = lines[k].split()
        if tokens[0] == "1":            # an elementary item: its 3 x 4 matrix follows on three lines
            size[index] = 1
            k += 4
            continue
        items = tokens[1:]              # "2 i1 p1 i2 p2 ... 0", possibly over several lines
        while items[-1] != "0":
            k += 1
            items += lines[k].split()
        size[index] = sum(size[int(items[j])] * abs(int(items[j + 1])) for j in range(0, len(items) - 1, 2))
        k += 1
    return list(size.values())


def unclosed(shape) -> int:
    """How many location records of ``shape`` are chains of CHAIN_LIMIT or more items (0 for a STEP import).

    BUG-2644: memoised per body state, a clean answer too (the scan writes the whole BRep: 0.3 s on the pavilion,
    and every edit naming the body asked again). The key is the one the heal memos use: the same TShape
    (`isPartner`) under the same Placement; any edit of the geometry makes a new TShape, and the entry holds its
    shape, so the TShape cannot be recycled under it."""
    for source, count in _UNCLOSED:
        try:
            if source.isPartner(shape) and source.Placement.isSame(shape.Placement, 1e-12):
                return count
        except Exception:  # noqa: BLE001 - a stand-in without the topology API: never a hit
            break
    try:
        count = sum(1 for n in _chain_lengths(shape.exportBrepToString()) if n >= CHAIN_LIMIT)
    except Exception:  # noqa: BLE001 - a stand-in or an unwritable shape: nothing to repair
        return 0
    if hasattr(shape, "isPartner"):
        _UNCLOSED.insert(0, (shape, count))
        del _UNCLOSED[_UNCLOSED_KEEP:]
    return count


def _valid_in_own_frame(shape) -> bool:
    """The one validity rule (BUG-2497): `tolerance_health.valid_in_own_frame`."""
    from .tolerance_health import valid_in_own_frame  # noqa: PLC0415

    return valid_in_own_frame(shape)


def _same_body(shape, copy, count, valid=True):
    """The report when ``copy`` is ``shape`` with its chains gone, else None. ``valid`` False leaves the validity
    test to the caller (BUG-2372: a damaged body is baked first and its healed copy is the one checked)."""
    from .occt_threads import apart, side_by_side  # noqa: PLC0415
    from .shape_memo import recall_volume, remember_volume  # noqa: PLC0415
    from .tolerance_health import max_tolerance  # noqa: PLC0415

    known = recall_volume(shape)  # BUG-2372: measured by the heal or the host already (2.5 s on the pavilion)
    faces, copied = shape.Faces, copy.Faces
    same = (len(copied), len(copy.Edges), len(copy.Vertexes)) == (len(faces), len(shape.Edges), len(shape.Vertexes))
    # FaceN keeps its meaning: the same faces in the same order (each box centre within 1 % of its face's size,
    # each area within 1 %) and where it was: the body's own location (a document object's Placement) is kept, not
    # baked. BUG-2372: the box centre, not the centre of mass, and each area once: the integrations were 10 s of
    # the 29 s re-close on the pavilion
    same = same and copy.Placement.isSame(shape.Placement, 1e-12)
    # BUG-3762: the volumes, the areas and the validity release the GIL and run side by side (11.4 s one after
    # another on VentSmall); the longest first
    checked = same and valid  # BUG-3762 (lane D run 7): beside the validity test of ``copy``, on a copy (`apart`)
    copied_volume = recall_volume(copy)  # BUG-5098: measured by `_checked_and_healed` already
    calls = [lambda: float((apart(copy) if checked else copy).Volume) if copied_volume is None else copied_volume]
    if known is None:
        calls.append(lambda: float(shape.Volume))
    if checked:
        calls.append(lambda: _valid_in_own_frame(copy))
    if same:
        calls.extend((lambda face=face: (face.BoundBox, abs(face.Area))) for face in faces + copied)
    got = side_by_side(*calls)
    volume = got.pop(0)
    before = abs(got.pop(0) if known is None else known)
    sound = got.pop(0) if checked else True
    remember_volume(copy, volume)  # the worker's report and the edit measure it next
    change = abs(volume) / before - 1.0 if before else 0.0

    def _face_same(a, b):
        (box_a, area_a), (box_b, area_b) = a, b
        return ((box_a.Center - box_b.Center).Length <= 1e-2 * box_a.DiagonalLength
                and abs(area_a - area_b) <= 1e-2 * area_a)

    same = same and all(_face_same(got[k], got[k + len(faces)]) for k in range(len(faces)))
    if (same and abs(change) <= VOLUME_SLACK and unclosed(copy) == 0
            and max_tolerance(copy) <= max(max_tolerance(shape), 1e-7) and sound):
        return {"faces_reclosed": count, "volume_change": change,
                "max_tolerance_before_mm": max_tolerance(shape), "max_tolerance_after_mm": max_tolerance(copy)}
    return None


def reclosed(shape):
    """``(copy, report)``: ``shape`` with its location chains baked in, or None when there is nothing to repair
    or the copy is not the same body (validity, element counts and order, per-face centre and area, volume within
    VOLUME_SLACK, largest tolerance not larger, same Placement). In memory (`Part.Shape.removeLocations`, report route
    "in-memory") when the build has it and the guards pass, else written to STEP and read back (route "step",
    23-35 s on the pavilion vents50 body). ``faces_reclosed`` is the number of chains found. Once per body state."""
    import os  # noqa: PLC0415
    import shutil  # noqa: PLC0415
    import tempfile  # noqa: PLC0415
    import time  # noqa: PLC0415

    import FreeCAD  # noqa: PLC0415
    import Part  # noqa: PLC0415

    from .tolerance_health import REFIT_PCURVES, _fingerprint  # noqa: PLC0415

    from .shape_memo import recall_volume, remember_volume  # noqa: PLC0415

    def _unshared(entry):  # BUG-2535: the memo entry is never handed out itself (tolerance_health._unshared)
        if entry is None:
            return None
        out, volume = entry[0].copy(False), recall_volume(entry[0])
        if volume is not None:
            remember_volume(out, volume)  # BUG-2372: the copy has the entry's volume; it is measured next otherwise
        return out, entry[1]

    count = unclosed(shape)     # first: the fingerprint is blind to locations, a rebuilt copy shares it
    if not count:
        return None
    key = _fingerprint(shape)
    for source, known, result in _RECLOSED:
        # partners ignore location: the same TShape under another Placement is another body state
        if (source.isPartner(shape) or known == key) and source.Placement.isSame(shape.Placement, 1e-12):
            return _unshared(result)
    result = None
    if len(shape.Solids) == 1:
        started = time.perf_counter()
        if hasattr(shape, "removeLocations"):
            try:
                solids = shape.removeLocations(REFIT_PCURVES).Solids  # BUG-3762: no refit
            except Exception:  # noqa: BLE001 - OCCT refused: the STEP route decides
                solids = []
            report = _same_body(shape, solids[0], count) if len(solids) == 1 else None
            if report:
                report.update(route="in-memory", seconds=time.perf_counter() - started)
                result = (solids[0], report)
        if result is None:
            # written without its own location and given it back, as removeLocations does: a placed document
            # body keeps its Placement and its geometry stays in its own frame
            bare = shape.copy(False)
            bare.Placement = FreeCAD.Placement()
            folder = tempfile.mkdtemp(prefix="foamcad_reclose_")
            try:
                path = os.path.join(folder, "body.step")
                bare.exportStep(path)
                solids = Part.read(path).Solids
            finally:
                shutil.rmtree(folder, ignore_errors=True)
            if len(solids) == 1:
                solids[0].Placement = shape.Placement
            report = _same_body(shape, solids[0], count) if len(solids) == 1 else None
            if report:
                report.update(route="step", seconds=time.perf_counter() - started)
                result = (solids[0], report)
    _RECLOSED.insert(0, (shape, key, result))
    del _RECLOSED[_RECLOSED_KEEP:]
    return _unshared(result)
