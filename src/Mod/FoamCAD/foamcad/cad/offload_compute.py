# SPDX-License-Identifier: LGPL-2.1-or-later
"""The compute adapter a worker process runs for one shape task.

Entry: `run_workspace(directory)` reads task.json + operand BREPs, performs the
Boolean exactly as the stock feature would (cut/common/fuse, optional face refine,
optional fuzzy gap), and attests -- in the worker, where an expensive
`isValid()` (33 s on the pavilion shell) costs the GUI nothing -- every fact the
synchronous handler would otherwise compute on the GUI thread:

  * validity and inside-out solids,
  * per-solid (volume, area) and the bounding diagonal, for the sliver rule,
  * thin (attached sliver) faces,
  * B-spline faces that overrun their surface after a refine,
  * the operation's own volume invariant (`invariants`; the list per feature type is
    `offload_tasks.ATTESTS`).

The commit step trusts these only for *this exact* result shape (it carries the
sha256 of the result BREP). Anything that would need an in-process repair
(invalid, inside-out, slivers, overrun) is reported, not repaired: the commit
falls back to the stock synchronous handler for those.
"""

from __future__ import annotations

import json
import os
import time

from .offload_tasks import ATTESTS, RESULT_FILE, RESULT_SHAPE, TASK_FILE, ShapeTask


def _solid_volume(shape):
    """Total solid volume of `shape`, or None when it holds no solid (a shell or face has no volume to bound)."""
    solids = shape.Solids
    if len(solids) == 1 and len(shape.Faces) == len(solids[0].Faces):
        from .handlers import _signed_volume  # noqa: PLC0415

        return _signed_volume(shape)  # BUG-2185: the inverted-operand check measured this one already
    return sum(float(s.Volume) for s in solids) if solids else None


def invariants(type_id: str, operands, result_volume: float, gap_mm: float) -> dict:
    """The operation's own volume invariant, as {name: bool or None}. None = not applicable.

    Cut: nothing is added, so result <= base. Common: result <= every operand. Fuse: result <=
    sum of operands and >= the largest single operand solid (a compound operand may overlap
    itself, so its summed volume is no lower bound). A merge gap moves volumes, so it widens
    the slack.
    """
    slack = 1.0e-3 if gap_mm > 0.0 else 1.0e-6
    volumes = [_solid_volume(shape) for shape in operands]
    if any(v is None for v in volumes):
        return {name: None for name in ATTESTS[type_id][-1:]}
    limit = lambda v: v * (1.0 + slack) + 1.0e-9  # noqa: E731
    if type_id == "Part::Cut":
        return {"volume_le_base": result_volume <= limit(volumes[0])}
    if type_id == "Part::Common":
        return {"volume_le_smallest_operand": result_volume <= limit(min(volumes))}
    largest = max(float(s.Volume) for shape in operands for s in shape.Solids)
    return {"volume_within_union_bounds": largest * (1.0 - slack) - 1.0e-9 <= result_volume <= limit(sum(volumes))}


def _file_sha256(path: str) -> str:
    import hashlib  # noqa: PLC0415

    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _write_json(path: str, payload: dict) -> None:
    temporary = os.path.join(os.path.dirname(path), "." + os.path.basename(path) + ".tmp")
    with open(temporary, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, allow_nan=False)
    os.replace(temporary, path)


def _finish(directory: str, payload: dict, timings: dict) -> dict:
    payload["timings"] = timings
    shape_path = os.path.join(directory, RESULT_SHAPE)
    if not os.path.exists(shape_path):  # the supervisor requires every declared output to exist
        open(shape_path, "wb").close()
    _write_json(os.path.join(directory, RESULT_FILE), payload)
    return payload


def run_workspace(directory: str) -> dict:
    """Run the task in `directory`; writes result.json (+ result.brep) and returns the payload."""
    import Part  # noqa: PLC0415

    timings = {}
    clock = time.perf_counter

    def lap(key, started):
        timings[key] = clock() - started
        return clock()

    t = clock()
    with open(os.path.join(directory, TASK_FILE), encoding="utf-8") as handle:
        task = ShapeTask.from_json(handle.read())

    digests = {}

    def load(name):
        shape = Part.Shape()
        path = os.path.join(directory, task.inputs[name])
        digests[name] = _file_sha256(path)  # attested in the result: the host compares it with what it staged
        (shape.importBinary if path.endswith(".bin") else shape.read)(path)  # OCCT binary: 2.6x faster than text
        return shape

    base = load(task.base)
    tools = [load(name) for name in task.tools]
    # BUG-2473 / BUG-2488 (PLAN-021 3A): an operand with inherited tolerance damage is healed, and one whose
    # sub-shapes carry long location chains is rebuilt, here, off the owner thread, and computed on; the host installs
    # the one repaired BREP in the edit's own transaction (dispatch._heal_inherited)
    from .tolerance_health import damaged, repair  # noqa: PLC0415
    from . import shape_memo  # noqa: PLC0415

    # BUG-2185: facts the host measured on its operands, remembered on the shapes as read. A healed operand
    # (BUG-2473) is a new shape, so it is not matched by them. BUG-2372: seeded before the repair, which needs the
    # volume of the shape as read (2.5 s each on the pavilion)
    for name, volume in task.params.get("operand_volumes", {}).items():  # BUG-2185: measured by the host already
        shape_memo.remember_volume(base if name == task.base else tools[task.tools.index(name)], float(volume))

    def _volume(shape):
        known = shape_memo.recall_volume(shape)  # BUG-2372: the re-close measured it
        return shape.Volume if known is None else known

    repaired = {}
    for index, name in enumerate([task.base, *task.tools]):
        shape = base if index == 0 else tools[index - 1]
        fixed, heal, again = repair(shape)
        if heal is None and again is None:
            if damaged(shape):
                repaired[name] = None  # cannot be healed: the host must not try again in-process
            continue
        # under tmp/: the supervisor accepts only the declared outputs elsewhere; result.json attests the digest
        os.makedirs(os.path.join(directory, "tmp"), exist_ok=True)
        relative = f"tmp/healed_{index}.bin"
        path = os.path.join(directory, relative)
        fixed.exportBinary(path)
        repaired[name] = {
            "file": relative, "sha256": _file_sha256(path),
            "volume_mm3": heal["volume_mm3"] if again is None else float(_volume(fixed)),
            "healed": heal and {key: heal[key] for key in ("max_tolerance_before_mm", "max_tolerance_after_mm",
                                                           "volume_change", "vertices_moved", "repair_wait_s")
                                if key in heal},
            "reclosed": again and {key: again[key] for key in ("faces_reclosed", "volume_change",
                                                               "max_tolerance_before_mm", "max_tolerance_after_mm",
                                                               "repair_wait_s") if key in again}}
        if index == 0:
            base = fixed
        else:
            tools[index - 1] = fixed
    from .fuzzy_boolean import known_face_widths, seed_face_widths  # noqa: PLC0415

    for name, widths in task.params.get("operand_widths", {}).items():  # BUG-2185: faces the host measured already
        if not repaired.get(name):
            seed_face_widths(base if name == task.base else tools[task.tools.index(name)], widths)
    # BUG-2185: operands the host proved valid; the result's check skips the faces copied unchanged from them
    trusted = [shape for name, shape in zip([task.base, *task.tools], [base, *tools])
               if name in task.params.get("operand_valid", ()) and name not in repaired]
    unrefined = []
    t = lap("read_s", t)

    payload = {"ok": False, "error": "", "operation": task.type_id, "refine": task.refine,
               "input_sha256": dict(digests), "healed": repaired}
    try:
        from .handlers import _inverted, _overrun_faces, sliver_split  # noqa: PLC0415
        from .fuzzy_boolean import compute, require_operands_kept, thin_faces  # noqa: PLC0415
        from .offload_tasks import OFFLOAD_TYPES  # noqa: PLC0415

        def inverted(shape) -> bool:
            if task.type_id == "Direct::PullPlanar" and shape is base and len(shape.Solids) == 1:
                # PLAN-021 2A worker attest (item 1): the pull measures this volume anyway (material_volume memo);
                # measure it once here, signed, and test the sign of that same number
                from ..direct import stack as direct_stack  # noqa: PLC0415
                from . import shape_memo  # noqa: PLC0415

                direct_stack.material_volume(shape)
                signed = shape_memo.recall_volume(shape)
                if signed is not None:
                    return signed < 0
            return _inverted(shape)

        inverted_in = [name for name, shape in zip([task.base, *task.tools], [base, *tools]) if inverted(shape)]
        if inverted_in:
            payload["error"] = (f"{', '.join(inverted_in)} holds an inside-out solid (negative volume); "
                                f"rebuild it before combining it further.")
            payload["error_kind"] = "inverted_operand"
            return _finish(directory, payload, timings)
        t = lap("operand_check_s", t)

        # The stock feature refines through ModelRefine (makeElementRefine); the Python
        # removeSplitter is the same face uniter. compute() applies it when asked.
        from . import offload_strategy  # noqa: PLC0415

        operation = OFFLOAD_TYPES[task.type_id]
        if not os.environ.get("FOAMCAD_OFFLOAD_OCCT_THREADS"):  # an explicit count was applied by the entry
            from .occt_threads import cap_occt_threads  # noqa: PLC0415
            applied = cap_occt_threads(offload_strategy.worker_threads(base, tools, operation))
            timings["occt_threads"] = float(applied or 0)
        dropped = {}

        def keep_refined(refined, plain):
            # BUG-2164 decided before the refined shape is validated (BUG-2185: a full check of a shape then dropped)
            from .handlers import _max_tolerance, refine_inflated  # noqa: PLC0415

            tolerance = _max_tolerance(refined)
            operands = max(_max_tolerance(s) for s in (base, *tools))
            if (refine_inflated(tolerance, operands, float(refined.BoundBox.DiagonalLength))
                    and _max_tolerance(plain) < tolerance):
                dropped["refined_max_tolerance_mm"] = tolerance
                return False
            return True

        def run(refine):
            if operation == "Fuse" and offload_strategy.fuse_tree_enabled(len(tools) + 1):
                payload["fuse_tree"] = True
                shape = offload_strategy.fuse_tree([base, *tools], task.merge_gap_mm)
                from .tolerance_health import refined  # noqa: PLC0415 - BUG-2488: the refine rule every path shares
                return refined(shape) if refine else shape
            from .safe_solid import InvalidResultError  # noqa: PLC0415

            try:
                shape = compute(base, tools, operation, task.merge_gap_mm, refine, unrefined=unrefined,
                                trusted=trusted, keep_refined=keep_refined)
                if operation == "Fuse" and task.merge_gap_mm > 0.0:
                    require_operands_kept(shape, [base, *tools], task.merge_gap_mm)  # BUG-3933
                return shape
            except InvalidResultError:
                # An empty or unusable Common/Cut: the stock handler, run in-process, gives the refusal and
                # tries its repairs (BUG-370), as for a result with no solids.
                return None

        if task.type_id == "Part::Fillet":
            attempt_started = clock()
            try:
                result = base.makeFillet(float(task.params["radius_mm"]),
                                         [base.Edges[int(i) - 1] for i in task.params["edges"]])
            except Exception as exc:  # noqa: BLE001 - OCCT reports a failed blend by raising
                # BUG-2263 / BUG-2274: the diagnosis (re-trying parts of the blend) runs here, in the killable
                # worker, bounded by what the failed attempt cost; the handler then does not run OCCT on the same
                # edges again in the GUI process. It keeps the rolling-ball fallback, which needs the document.
                payload["error"] = f"{type(exc).__name__}: {exc}"
                payload["error_kind"] = "blend_failed"
                payload["attempt_s"] = clock() - attempt_started
                try:
                    from .handlers import _blend_diagnosis  # noqa: PLC0415

                    found: dict = {}
                    radius = float(task.params["radius_mm"])
                    payload["diagnosis"] = _blend_diagnosis(
                        base, "Part::Fillet", [int(i) for i in task.params["edges"]], radius, radius, "radius",
                        found, attempt_s=payload["attempt_s"])
                    payload["blend_found"] = {"scope": found.get("scope", "selection"),
                                              "edges": [int(i) for i in found.get("edges", ())]}
                except Exception as diag_exc:  # noqa: BLE001 - the handler diagnoses in-process then
                    payload["diagnosis_error"] = f"{type(diag_exc).__name__}: {diag_exc}"
                return _finish(directory, payload, timings)
        elif task.type_id == "Direct::PullPlanar":
            from ..direct import stack as direct_stack  # noqa: PLC0415

            try:
                result = direct_stack.compute_pull_planar(
                    base, [f"Face{int(i)}" for i in task.params["faces"]], float(task.params["distance_mm"]))
            except direct_stack.DirectEditError as exc:
                # a refusal the handler words for the user; the service ends the job with this text instead of
                # recomputing the pull in-process just to fail again
                payload["error"] = str(exc)
                payload["error_kind"] = "direct_refused"
                return _finish(directory, payload, timings)
            # the commit's shaped-neighbour warning, decided here where the compute's follow scan is memoised
            # (0.5 s on the owner thread for vents50)
            from ..direct.handlers import _shaped_neighbours  # noqa: PLC0415

            payload["shaped_neighbours"] = _shaped_neighbours(
                base, [f"Face{int(i)}" for i in task.params["faces"]], float(task.params["distance_mm"]))
            # and the relation check's faces of both bodies (0.6 s there): direct.handlers._worker_geoms
            from ..direct.relations import geoms_rows  # noqa: PLC0415

            payload["relation_geoms"] = {"base": geoms_rows(base), "result": geoms_rows(result)}
        else:
            result = run(task.refine)
        t = lap("boolean_s", t)

        if result is None or result.isNull() or not result.Solids:
            payload["error"] = "the result has no solids. The operands may not intersect as expected."
            payload["error_kind"] = "no_solids"
            return _finish(directory, payload, timings)

        # BUG-2164: the handler drops a refine that inflated edge tolerances, by recomputing in-process (28 s on
        # the pavilion). Decide it here instead, off the GUI thread, and deliver the unrefined shape.
        from .handlers import _max_tolerance, refine_inflated  # noqa: PLC0415

        operand_tolerance = max(_max_tolerance(s) for s in (base, *tools))
        result_tolerance = _max_tolerance(result)
        if task.refine and refine_inflated(result_tolerance, operand_tolerance, float(result.BoundBox.DiagonalLength)):
            plain = unrefined[0] if unrefined else run(False)  # BUG-2185: the refine's own input, not a second Boolean
            if plain is not None and not plain.isNull() and plain.Solids:
                plain_tolerance = _max_tolerance(plain)
                if plain_tolerance < result_tolerance:  # else the tolerance was there without refine
                    payload.update(refine_dropped=True, refined_max_tolerance_mm=result_tolerance)
                    result, result_tolerance = plain, plain_tolerance
        if dropped:
            payload.update(refine_dropped=True, **dropped)
        if (task.refine and not payload.get("refine_dropped")
                and task.type_id not in ("Part::Fillet", "Direct::PullPlanar")):
            # BUG-219 decided here too, as the handler's _refine_left_surface would after a second, unrefined
            # recompute on the owner thread: refining put faces off their surface. Deliver the unrefined shape when
            # it has fewer such faces; else the operands brought them and the refined result stands.
            off = _overrun_faces(result)
            if off:
                plain = unrefined[0] if unrefined else run(False)
                if (plain is not None and not plain.isNull() and plain.Solids
                        and len(_overrun_faces(plain)) < len(off)):
                    payload.update(refine_dropped=True, refined_off_surface={
                        "faces_off_surface": [f"Face{i}" for i in off],
                        "refined_volume_mm3_approx": round(float(result.Volume), 6)})
                    result, result_tolerance = plain, _max_tolerance(plain)
            t = lap("refine_surface_s", t)
        from ..direct.stack import known_valid, mark_valid  # noqa: PLC0415
        from .tolerance_health import (  # noqa: PLC0415
            FLOOR, REFINE_GROWTH, tightened, tolerance_fault, valid_in_own_frame)

        quiet = max(REFINE_GROWTH * max(operand_tolerance, FLOOR), 1e-3)  # BUG-5210, as _tighten_blend
        if task.type_id == "Part::Fillet" and result_tolerance > quiet:
            # BUG-2474 / BUG-2488: a blend left tolerances its geometry does not need (13.15 mm on the pavilion,
            # 1.096 mm needed); retolerance it by the refine rule's own step, adopted only when it is valid
            fixed = tightened(result)
            if (fixed is not None and _max_tolerance(fixed) < result_tolerance
                    and valid_in_own_frame(fixed, frame=base.Placement)):
                mark_valid(fixed)
                payload["retoleranced_from_mm"] = result_tolerance
                result, result_tolerance = fixed, _max_tolerance(fixed)
            t = lap("retolerance_s", t)
        payload.update(max_tolerance_mm=result_tolerance, operand_max_tolerance_mm=operand_tolerance)

        # the commit rule on this result against the operands it was computed from: past the size bound it measures
        # the geometry (2.3 s for the pavilion fillet), here instead of on the owner thread (facade _tolerance_rule)
        payload["tolerance_fault"] = tolerance_fault(result, operand_tolerance, float(task.merge_gap_mm or 0.0))
        t = lap("tolerance_s", t)

        # PLAN-021 2A worker attest (item 2): the pull's compute validated this very TShape (mark_valid)
        # BUG-2497: judged in the frame of the body it was computed from (BRepCheck is not frame-independent)
        valid = known_valid(result) or valid_in_own_frame(result, trusted, frame=base.Placement)
        t = lap("validate_s", t)
        signed = None
        from . import shape_memo  # noqa: PLC0415

        # BUG-2374 / round 13: the volume the host signs is the one in the body's own frame; a placed body's result
        # is measured there (the compute's own memo is of that shape), so the commit need not measure it again
        framed = shape_memo.in_own_frame(result)
        if len(result.Solids) == 1 and (task.type_id == "Direct::PullPlanar"
                                        or len(result.Faces) == len(result.Solids[0].Faces)):
            # BUG-2185: a Boolean's compute measured its result's Volume too (the refine volume test)
            # PLAN-021 2A worker attest (item 3): the pull's compute measured this very result (material_volume,
            # signed in the shape memo); a refine-dropped or other shape misses the memo and is measured here
            signed = shape_memo.recall_volume(framed)
        if signed is not None:
            solids = [[float(signed), float(framed.Solids[0].Area)]]
        else:
            solids = [[float(s.Volume), float(s.Area)] for s in framed.Solids]
        box = result.BoundBox
        diagonal = float(box.DiagonalLength)
        slivers, cutoff, thickness = sliver_split([tuple(item) for item in solids], diagonal)
        thin = thin_faces(result, thickness)
        # a Boolean's refine was decided above (BUG-219): faces still off their surface came with the operands
        overrun = (_overrun_faces(result) if task.refine and not payload.get("refine_dropped")
                   and task.type_id in ("Part::Fillet", "Direct::PullPlanar") else [])
        if task.type_id == "Part::Fillet":  # a blend moves material either way; it must keep the solid count
            checks = {"blend_ok": len(solids) == len(base.Solids)}
        elif task.type_id == "Direct::PullPlanar":
            checks = {}  # the material is checked by compute_pull_planar itself (check_pull_material, PLAN-021 2A.0)
            # PLAN-021 2A worker attest (item 4): the numbers the host's check_pull_material needs, measured on the
            # staged base (a memo hit: the compute measured it) and on the result this file holds
            payload["material"] = {
                "before": direct_stack.material_volume(base), "after": abs(sum(v for v, _a in solids)),
                "base_format": "binary" if task.inputs[task.base].endswith(".bin") else "text"}
        else:
            checks = invariants(task.type_id, [base, *tools], sum(v for v, _a in solids), task.merge_gap_mm)
        t = lap("attest_s", t)

        path = os.path.join(directory, RESULT_SHAPE)
        try:
            result.exportBinary(path)
            shape_format = "binary"
        except Exception:  # noqa: BLE001 - the text form is the always-readable fallback
            result.exportBrep(path)
            shape_format = "brep"
        t = lap("write_s", t)
        import hashlib  # noqa: PLC0415

        digest = hashlib.sha256()
        with open(path, "rb") as handle:
            for block in iter(lambda: handle.read(1 << 20), b""):
                digest.update(block)
        payload.update(
            ok=True, shape_format=shape_format, valid=valid, inverted=any(v < 0 for v, _a in solids), solids=solids,
            faces=len(result.Faces), diagonal=diagonal,
            bbox=[float(v) for v in (box.XMin, box.YMin, box.ZMin, box.XMax, box.YMax, box.ZMax)], slivers=list(slivers), thin_faces=list(thin),
            overrun_faces=list(overrun), volume=sum(v for v, _a in solids), frame_volume=True,
            result_sha256=digest.hexdigest(),
            face_widths=known_face_widths(result),  # BUG-2185: the host's next scan of these faces reads them
            merge_gap_mm=task.merge_gap_mm, attested=list(ATTESTS[task.type_id]), invariants=checks)
    except Exception as exc:  # noqa: BLE001 - reported to the host as a failed job
        payload["error"] = f"{type(exc).__name__}: {exc}"
        payload["error_kind"] = "exception"
    return _finish(directory, payload, timings)
