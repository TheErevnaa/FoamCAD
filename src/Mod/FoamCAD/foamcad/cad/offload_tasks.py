# SPDX-License-Identifier: LGPL-2.1-or-later
"""Task description for a shape task (immutable geometry in, explicit geometry out).

A *shape task* carries BREP bytes plus parameters, which is sufficient for a
pure shape calculation only (plan section 5). Everything a FeaturePython or the
FoamCAD semantic layer knows about the operands -- links, expressions, mapped
element names, region memberships -- stays in the live document; the worker
cannot see it and the commit step (Facade.execute with the precomputed shape)
re-attaches the result to it. What that loses is listed in REPORT.md ("parity").
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field

SCHEMA = 1
TASK_FILE = "task.json"
RESULT_FILE = "result.json"
RESULT_SHAPE = "result.brep"
OUTPUTS = (RESULT_FILE, RESULT_SHAPE)

#: Boolean features offloaded, with the operation name the compute adapter and
#: `fuzzy_boolean.compute` use.
OFFLOAD_TYPES = {"Part::Cut": "Cut", "Part::MultiFuse": "Fuse", "Part::Common": "Common", "Part::Fillet": "Fillet",
                 "Direct::PullPlanar": "Pull"}

#: The only commands the service accepts, mapped to the feature type they create.
OFFLOAD_COMMANDS = {"CAD.BOOLEAN.CUT": "Part::Cut", "CAD.BOOLEAN.FUSE": "Part::MultiFuse",
                    "CAD.BOOLEAN.COMMON": "Part::Common",
                    # BUG-2187: a constant-radius fillet of explicit edges (88 s of OCCT plus 19 s of isValid on the
                    # 2353-face pavilion) runs in the worker like a Boolean; not inside a CAD.BATCH (offload_batch).
                    "CAD.FILLET": "Part::Fillet",
                    # BUG-2181: a planar pull (extrude + fuse/cut of the whole solid, 15 s on the 906-face plate)
                    # computes in the worker, cancellable; the handler seeds the stack node with the result.
                    "DIRECT.PULL.PLANAR": "Direct::PullPlanar"}

#: What the worker attests per feature type (names of the facts in result.json). The common
#: part is what the stock handler would otherwise measure on the GUI thread; the last entry is
#: the operation's own invariant (`offload_compute.invariants`), which the stock handler never
#: checks -- a violated one sends the commit to the stock handler instead of trusting the shape.
_COMMON_ATTESTS = ("valid", "inverted", "solids", "faces", "bbox", "volume", "slivers", "thin_faces",
                   "overrun_faces", "result_sha256")
ATTESTS = {
    "Part::Cut": _COMMON_ATTESTS + ("volume_le_base",),
    "Part::Common": _COMMON_ATTESTS + ("volume_le_smallest_operand",),
    "Part::MultiFuse": _COMMON_ATTESTS + ("volume_within_union_bounds",),
    "Part::Fillet": _COMMON_ATTESTS + ("blend_ok",),
    "Direct::PullPlanar": _COMMON_ATTESTS,  # its material guard runs inside the compute (PLAN-021 2A.0)
}


#: BUG-368: with no explicit setting (FOAMCAD_OFFLOAD env, OffloadModelling preference) a Boolean is offloaded
#: when its operands carry at least this many faces together. Below it the worker start-up (a FoamCADCmd
#: process) costs more than the in-process Boolean, and the stock path keeps its repair handling in-process.
AUTO_MIN_FACES = 300

#: A fillet of at least this many explicit edges is offloaded whatever the model size (BUG-2263, BUG-2274): a junction
#: round is where OCCT's blend overruns for minutes or dies natively, which must happen in the killable worker.
AUTO_MIN_BLEND_EDGES = 3


def face_count(shape) -> int:
    """Faces of *shape* without building the Python face list when the core can count them."""
    counter = getattr(shape, "countElement", None)
    if callable(counter):
        try:
            return int(counter("Face"))
        except Exception:  # noqa: BLE001 - fall back to the list
            pass
    return len(shape.Faces)


def auto_wanted(document, command, min_faces: int = AUTO_MIN_FACES) -> bool:
    """Whether a single Boolean command is heavy enough to offload without being asked (BUG-368)."""
    if command.command_id not in OFFLOAD_COMMANDS:
        return False
    params = command.params
    names = [params.get("base")]
    if command.command_id not in ("CAD.FILLET", "DIRECT.PULL.PLANAR"):
        names += [str(n) for n in params["tools"]] if params.get("tools") else [params.get("tool")]
    shapes = []
    for name in names:
        obj = document.getObject(str(name)) if name else None
        shape = getattr(obj, "Shape", None) if obj is not None else None
        if shape is None or shape.isNull():
            return False  # describe() refuses it with the proper message; nothing to estimate
        shapes.append(shape)
    if command.command_id == "CAD.FILLET" and len(params.get("edges") or ()) >= AUTO_MIN_BLEND_EDGES:
        return True
    return sum(face_count(shape) for shape in shapes) >= min_faces


class OffloadRefused(ValueError):
    """The command cannot be offloaded (wrong shape of request); run it synchronously."""


@dataclass
class ShapeTask:
    command_id: str
    type_id: str
    base: str
    tools: list
    merge_gap_mm: float = 0.0
    refine: bool = True
    inputs: dict = field(default_factory=dict)  # operand name -> relative BREP path in the workspace
    params: dict = field(default_factory=dict)  # operation-specific: a fillet's {"edges": [...], "radius_mm": r}

    def to_json(self) -> str:
        return json.dumps({
            "schema": SCHEMA, "command_id": self.command_id, "type_id": self.type_id, "base": self.base,
            "tools": list(self.tools), "merge_gap_mm": self.merge_gap_mm, "refine": self.refine,
            "inputs": dict(self.inputs), "params": dict(self.params)}, indent=1, sort_keys=True)

    @classmethod
    def from_json(cls, text: str) -> "ShapeTask":
        data = json.loads(text)
        if data.get("schema") != SCHEMA:
            raise ValueError(f"unsupported shape-task schema {data.get('schema')!r}")
        return cls(data["command_id"], data["type_id"], data["base"], list(data["tools"]),
                   float(data.get("merge_gap_mm", 0.0)), bool(data.get("refine", True)),
                   dict(data.get("inputs", {})), dict(data.get("params", {})))


def default_refine() -> bool:
    """Part::Boolean's Refine default: the `Mod/Part/Boolean/RefineModel` preference (true if unset)."""
    import FoamApp  # noqa: PLC0415

    group = FoamApp.ParamGet("User parameter:BaseApp/Preferences/Mod/Part/Boolean")
    return bool(group.GetBool("RefineModel", True))


def describe(document, command) -> ShapeTask:
    """Turn a Facade `Command` into a ShapeTask, or raise OffloadRefused.

    Mirrors the parameter reading of `cad.handlers._boolean` (CAD.BOOLEAN.CUT / COMMON take one
    ``tool``; FUSE takes ``tools=[...]`` or one ``tool``) so the offloaded and synchronous paths
    cannot disagree about the operands.
    """
    type_id = OFFLOAD_COMMANDS.get(command.command_id)
    if type_id is None:
        raise OffloadRefused(f"{command.command_id} is not an offloadable operation")
    params = command.params
    if type_id == "Direct::PullPlanar":
        return _describe_pull(document, command)
    if type_id == "Part::Fillet":
        return _describe_fillet(document, command)
    base = params.get("base")
    if type_id == "Part::MultiFuse" and params.get("tools"):
        tools = [str(name) for name in params["tools"]]
    else:
        tools = [str(params["tool"])] if params.get("tool") else []
    if not base or not tools:
        raise OffloadRefused("base and tool are required")
    names = [str(base), *tools]
    if len(set(names)) != len(names):  # one BREP per operand name in the snapshot
        raise OffloadRefused("an operand is named twice; run it synchronously")
    for name in names:
        obj = document.getObject(str(name))
        if obj is None or getattr(obj, "Shape", None) is None or obj.Shape.isNull():
            raise OffloadRefused(f"{name!r} is not a shape object in {document.Name!r}")
    gap = params.get("merge_gap")
    gap_mm = _to_mm(gap) if gap is not None else 0.0
    if gap_mm < 0.0:
        raise OffloadRefused("merge_gap must not be negative")
    refine = params["refine"] if "refine" in params and params["refine"] is not None else default_refine()
    return ShapeTask(command.command_id, type_id, str(base), tools, gap_mm, bool(refine))


def _describe_fillet(document, command) -> ShapeTask:
    """A constant-radius fillet of explicit edges on a plain shape object; anything else runs in-process.

    The cheap refusals live here, before a worker starts: an option the worker does not do, an edge that does
    not exist, a seam edge (the handler then refuses it in about a second instead of after the compute)."""
    from . import fillet_suite, partdesign  # noqa: PLC0415

    params = command.params
    if fillet_suite.wanted(params) or params.get("faces") is not None or params.get("edges") is None:
        raise OffloadRefused("only a constant radius on explicit edges is offloaded")
    base = params.get("base")
    obj = document.getObject(str(base)) if base else None
    shape = getattr(obj, "Shape", None) if obj is not None else None
    if shape is None or shape.isNull():
        raise OffloadRefused(f"{base!r} is not a shape object in {document.Name!r}")
    if partdesign._body_of(obj) is not None:
        raise OffloadRefused("a Body feature is blended by a PartDesign feature, in-process")
    try:
        indices = [int(i) for i in params["edges"]]
        radius = _to_mm(params["radius"])
    except (KeyError, TypeError, ValueError) as exc:
        raise OffloadRefused(f"edges/radius not usable: {exc}") from exc
    # BUG-2593: owner-thread work, so only the picked edges are looked at. len(shape.Edges) and the whole-shape
    # _seam_indices cost 0.65 s on the pavilion at idle and 7 s on a loaded machine (12 s of a submit in after-run 7).
    count = shape.countElement("Edge")
    if not indices or radius <= 0.0 or any(not 1 <= i <= count for i in indices):
        raise OffloadRefused("edges or radius out of range; the handler gives the message")
    if _picked_seam(shape, indices):
        raise OffloadRefused("a picked edge is a seam; the handler gives the message")
    return ShapeTask(command.command_id, "Part::Fillet", str(base), [], 0.0, False,
                     params={"edges": indices, "radius_mm": radius})


def _picked_seam(shape, indices) -> bool:
    """True when a picked edge (1-based) is a seam: the answer `handlers._seam_indices` gives for it (not degenerated,
    `isSeam` of a face that holds it), without the whole-shape scan. `isSeam` is false for a face whose surface the
    edge has no closed pcurve on, so it filters the faces first; only the faces it accepts are checked for holding
    the edge."""
    faces = None
    for index in indices:
        edge = shape.getElement(f"Edge{index}")
        if edge.Degenerated:
            continue
        if faces is None:
            faces = shape.Faces
        for face in faces:
            try:
                if edge.isSeam(face) and any(own.isSame(edge) for own in face.Edges):
                    return True
            except Exception:  # noqa: BLE001 - an edge OCCT cannot classify is not a seam
                continue
    return False


def _describe_pull(document, command) -> ShapeTask:
    """A plain planar pull (explicit faces, modify the base, no pull options) of one solid; the rest runs in-process.

    Only what `direct.handlers.pull_planar` sends to `_guarded_push` is offloaded, so the worker's
    `compute_pull_planar` is the very computation the stack node's first execute would do."""
    from ..direct import pull_result  # noqa: PLC0415

    params = command.params
    if (params.get("result_policy") or "modify") != "modify" or pull_result.has_options(params):
        raise OffloadRefused("a pull with options or a result policy runs in-process")
    base = params.get("base")
    obj = document.getObject(str(base)) if base else None
    shape = getattr(obj, "Shape", None) if obj is not None else None
    if shape is None or shape.isNull():
        raise OffloadRefused(f"{base!r} is not a shape object in {document.Name!r}")
    if len(shape.Solids) != 1:
        raise OffloadRefused("the pull needs exactly one solid base")
    if not params.get("faces"):
        raise OffloadRefused("only explicit faces are offloaded (a seed + intent expands in-process)")
    try:
        faces = [int(i) for i in params["faces"]]
        distance = _to_mm(params["distance"])
    except (KeyError, TypeError, ValueError) as exc:
        raise OffloadRefused(f"faces/distance not usable: {exc}") from exc
    count = shape.countElement("Face")  # BUG-2593: not len(shape.Faces) per picked face on the owner thread
    if abs(distance) < 1e-9 or any(not 1 <= i <= count for i in faces):
        raise OffloadRefused("faces or distance out of range; the handler gives the message")
    return ShapeTask(command.command_id, "Direct::PullPlanar", str(base), [], 0.0, False,
                     params={"faces": faces, "distance_mm": distance})


def _to_mm(value) -> float:
    from .units import to_mm  # noqa: PLC0415

    return float(to_mm(value))


def operand_signature(document, names) -> dict:
    """What a result is a function of: per operand, the identity of its current shape.

    `hashCode` of a TopoDS shape changes whenever the underlying TShape (or its
    location/orientation) is replaced, which is what a recompute or a move does;
    it is cheap (no geometry walk). Keys are object names; a vanished object is
    recorded as None so deletion is a change.
    """
    signature = {}
    for name in names:
        obj = document.getObject(name)
        shape = getattr(obj, "Shape", None) if obj is not None else None
        signature[name] = None if shape is None or shape.isNull() else int(shape.hashCode(2 ** 31 - 1))
    return signature


def operand_shapes(document, names) -> dict:
    """The operands' current shapes (None for a vanished or null one), kept so a later hashCode mismatch can be
    judged by content (BUG-2189)."""
    shapes = {}
    for name in names:
        obj = document.getObject(name)
        shape = getattr(obj, "Shape", None) if obj is not None else None
        shapes[name] = None if shape is None or shape.isNull() else shape
    return shapes


def _same_wrapping(before, after) -> bool:
    """Same TShape, orientation and placement matrix: what an equal Placement re-assigned (or a Shape re-set from
    itself) gives. A new TopLoc_Location changes hashCode although nothing moved. O(1)."""
    return (before.isPartner(after) and before.Orientation == after.Orientation
            and tuple(before.Placement.Matrix.A) == tuple(after.Placement.Matrix.A))


_UV = ((0.5, 0.5),)  # one interior point per face: more samples cost ~55 ms each on the 2336-face pavilion


def geometry_samples(shape) -> tuple:
    """Where `shape` is, independent of which TShape holds it: topology counts, orientation, and sorted points of
    every vertex, every edge's mid-parameter and the mid-parameter of every face, in world coordinates
    (placement included). No mass properties (those cost seconds on a 2000-face body); one evaluation per sample."""
    counts = tuple(len(getattr(shape, kind)) for kind in ("Solids", "Shells", "Faces", "Edges", "Vertexes"))
    points = [tuple(v.Point) for v in shape.Vertexes]
    for edge in shape.Edges:
        first, last = edge.ParameterRange
        points.append(tuple(edge.valueAt(0.5 * (first + last))))
    for face in shape.Faces:
        u0, u1, v0, v1 = face.ParameterRange
        points.extend(tuple(face.valueAt(u0 + a * (u1 - u0), v0 + b * (v1 - v0))) for a, b in _UV)
    points.sort()
    return counts, str(shape.Orientation), points


def _close(a: list, b: list, tol: float) -> bool:
    return len(a) == len(b) and all(abs(p - q) <= tol for x, y in zip(a, b) for p, q in zip(x, y))


def same_content(before, after) -> bool:
    """True when `after` is the operand the worker computed from, only re-assigned (BUG-2189). Any doubt is False.

    Rule: stale means the operand's geometry or placement changed, not that its Shape was re-assigned. First the O(1)
    test (same TShape, orientation and placement: an equal Placement re-set); else `geometry_samples` of both, equal
    counts and every sample within 1e-9 of the samples' diagonal span (a recompute that rebuilt identical geometry).
    Asked only after the hashCode differed.
    """
    quick = quick_same(before, after)
    if quick is not None:
        return quick
    try:
        counts, orientation, points = geometry_samples(before)
        counts2, orientation2, points2 = geometry_samples(after)
        # the samples' own span, not BoundBox: a 2336-face BoundBox is one 100-350 ms call that holds the GIL
        tol = 1e-9 * max(1.0, _span(points))
        return counts == counts2 and orientation == orientation2 and _close(points, points2, tol)
    except Exception:  # noqa: BLE001 - a shape that cannot be compared is treated as changed
        return False


def quick_same(before, after) -> bool | None:
    """The O(1) part of `same_content`: False for a missing shape, True for the same wrapping, None when only the
    samples can tell (a rebuilt TShape: seconds on a 2000-face body, so the service runs it off the GUI thread)."""
    if before is None or after is None:
        return False
    try:
        return True if _same_wrapping(before, after) else None
    except Exception:  # noqa: BLE001
        return False


def _span(points: list) -> float:
    if not points:
        return 0.0
    lo = [min(p[i] for p in points) for i in range(3)]
    hi = [max(p[i] for p in points) for i in range(3)]
    return sum((h - l) ** 2 for h, l in zip(hi, lo)) ** 0.5


class _OperandCache:
    """Serialised operands kept between jobs, keyed by the identity of the shape they were written from.

    Serialising is linear in model size and holds the GIL (measured: no Part call yields to another
    thread), so the only way to make it sub-linear is not to do it twice. Two sources fill it: an
    operand written for an earlier job, and a worker's result BREP once it has been installed (the
    next Boolean on that result starts from it). The key is (TShape/Location hash, orientation); the
    cache holds the shape so its TShape cannot be freed and its address reused by a different shape.
    """

    LIMIT = 6

    def __init__(self):
        import tempfile  # noqa: PLC0415

        self._dir = None
        self._tempfile = tempfile
        self._entries: dict = {}  # key -> (shape, path), oldest first

    @staticmethod
    def key(shape):
        return (int(shape.hashCode(2 ** 31 - 1)), shape.Orientation)

    def _directory(self) -> str:
        if self._dir is None:
            self._dir = self._tempfile.TemporaryDirectory(prefix="foamcad-operands-")
        return self._dir.name

    def lookup(self, shape):
        entry = self._entries.get(self.key(shape))
        if entry is None or entry[0].isNull() or not os.path.isfile(entry[1]):
            return None
        return entry[1]

    def remember(self, shape, source: str, move: bool = False) -> None:
        """Keep a copy of `source` (a .bin or .brep of `shape`); hard-linked when the filesystem allows."""
        import shutil  # noqa: PLC0415

        if shape is None or shape.isNull():
            return
        key = self.key(shape)
        self._entries.pop(key, None)
        target = os.path.join(self._directory(), f"{key[0]}_{key[1]}{os.path.splitext(source)[1]}")
        try:
            if os.path.exists(target):
                os.remove(target)
            os.link(source, target)
        except OSError:
            shutil.copyfile(source, target)
        self._entries[key] = (shape, target)
        while len(self._entries) > self.LIMIT:
            _key, (_shape, path) = next(iter(self._entries.items()))
            self._entries.pop(_key)
            try:
                os.remove(path)
            except OSError:
                pass


OPERANDS = _OperandCache()


def write_snapshot(document, task: ShapeTask, directory: str) -> dict:
    """Put the operands into `directory`; returns {operand: seconds}. GUI-thread work.

    An operand whose shape was serialised before (an earlier job's operand, or an installed worker
    result) is linked from `OPERANDS` instead of being serialised again.
    """
    import shutil  # noqa: PLC0415
    import time  # noqa: PLC0415

    seconds = {}
    for index, name in enumerate([task.base, *task.tools]):
        shape = document.getObject(name).Shape
        started = time.perf_counter()
        cached = OPERANDS.lookup(shape)
        if cached is not None:
            relative = f"operand_{index}{os.path.splitext(cached)[1]}"
            target = os.path.join(directory, relative)
            try:
                os.link(cached, target)
            except OSError:
                shutil.copyfile(cached, target)
        else:
            relative = f"operand_{index}.bin"
            target = os.path.join(directory, relative)
            try:
                shape.exportBinary(target)  # OCCT binary: 4x faster to write than text BREP
            except Exception:  # noqa: BLE001 - the text form is the always-readable fallback
                relative = f"operand_{index}.brep"
                target = os.path.join(directory, relative)
                shape.exportBrep(target)
            OPERANDS.remember(shape, target)
        seconds[name] = time.perf_counter() - started
        task.inputs[name] = relative
        from . import shape_memo  # noqa: PLC0415

        volume = shape_memo.recall_volume(shape)
        if volume is not None:  # BUG-2185: measured here already (2.5 s on the pavilion); the worker reuses it
            task.params.setdefault("operand_volumes", {})[name] = volume
        from ..direct.stack import known_valid  # noqa: PLC0415

        if relative.endswith(".bin") and known_valid(shape):  # binary BREP: the worker reads back this exact shape
            task.params.setdefault("operand_valid", []).append(name)
        from .fuzzy_boolean import known_face_widths  # noqa: PLC0415

        widths = known_face_widths(shape)
        if widths is not None:  # BUG-2185: the worker measures only the faces the Boolean made
            task.params.setdefault("operand_widths", {})[name] = widths
    with open(os.path.join(directory, TASK_FILE), "w", encoding="utf-8") as handle:
        handle.write(task.to_json())
    return seconds
