# SPDX-License-Identifier: LGPL-2.1-or-later
"""A worker's validated result, ready to be installed by the Facade handler.

`install` puts the precomputed shape on the feature the stock handler just
created (Base/Tool/Refine set exactly as in the synchronous path) and clears
its touched flag, so the handler's `doc.recompute()` does not run the Boolean
again. The facts the worker attested are served from here instead of being
recomputed on the GUI thread; they are valid only for the installed object.
"""

from __future__ import annotations

import hashlib
import os
import time

from .offload_tasks import OPERANDS, RESULT_SHAPE, ShapeTask

#: Set by the GUI host: `hook(document_name, object_name)` is called after a result was installed on a
#: feature whose view provider was hidden for the assignment; the host shows it on a later event-loop
#: turn. None (headless, or no host) means the feature is shown again at once.
display_hook = None


def set_display_hook(hook) -> None:
    global display_hook
    display_hook = hook


#: Set by the GUI host: `hook(document, object_name, shape, token)` tells the history tracker the
#: identity of an installed shape, so it does not serialise and hash it (seconds for a large shell).
identity_hook = None


def set_identity_hook(hook) -> None:
    global identity_hook
    identity_hook = hook


def read_healed(directory: str, name: str, entry: dict):
    """(shape, entry) of the worker's healed operand `name`, read and digest-checked like
    `PrecomputedResult.healed_operand` but without touching the volume memo (any thread)."""
    import Part  # noqa: PLC0415

    path = os.path.join(directory, entry["file"])
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    if digest.hexdigest() != entry["sha256"]:
        raise ValueError(f"the worker's healed {name} does not match its attestation")
    shape = Part.Shape()
    shape.importBinary(path)
    return shape, entry


class PrecomputedResult:
    def __init__(self, directory: str, task: ShapeTask, payload: dict):
        self.directory = directory
        self.task = task
        self.payload = payload
        self.shape = None
        self.installed = None  # object name this result was installed on
        self.timings = {}

    # -- decision --------------------------------------------------------
    def usable(self) -> tuple[bool, str]:
        """Whether the clean path applies; otherwise why the stock handler must run instead."""
        p = self.payload
        if not p.get("ok"):
            return False, p.get("error") or "the worker reported no result"
        if not p.get("valid"):
            return False, "the result is not a valid shape (needs the handler's repair path)"
        if p.get("inverted"):
            return False, "the result holds an inside-out solid"
        if len(p.get("solids", ())) >= 2 and p.get("slivers"):
            return False, "the result has sliver solids (needs the handler's cleanup path)"
        if p.get("overrun_faces"):
            return False, "refining moved faces off their surface (needs the handler's unrefine path)"
        broken = sorted(name for name, held in (p.get("invariants") or {}).items() if held is False)
        if broken:
            return False, f"the result breaks {', '.join(broken)} (needs the stock handler)"
        return True, ""

    def matches(self, type_id: str, base, tools, gap_mm: float, refine) -> bool:
        t = self.task
        return (type_id == t.type_id and base.Name == t.base and [o.Name for o in tools] == t.tools
                and abs(float(gap_mm) - t.merge_gap_mm) < 1e-12
                and (refine is None or bool(refine) == t.refine))

    def blend_failure(self) -> dict | None:
        """The worker's report of a blend OCCT refused (BUG-2263), or None: {error, attempt_s, diagnosis, found}."""
        p = self.payload
        if p.get("ok") or p.get("error_kind") != "blend_failed":
            return None
        return {"error": p.get("error") or "the blend failed", "attempt_s": float(p.get("attempt_s") or 0.0),
                "diagnosis": p.get("diagnosis") or "", "found": dict(p.get("blend_found") or {})}

    def matches_blend(self, base, indices, size_mm: float) -> bool:
        """For a fillet result: the same base, edges and radius the worker was given."""
        t = self.task
        return (t.type_id == "Part::Fillet" and base.Name == t.base
                and [int(i) for i in indices] == [int(i) for i in t.params.get("edges", ())]
                and abs(float(size_mm) - float(t.params.get("radius_mm", -1.0))) < 1e-12)

    def matches_pull(self, base, faces, distance_mm: float) -> bool:
        """For a planar-pull result: the same base, faces and distance the worker was given (BUG-2181)."""
        t = self.task
        return (t.type_id == "Direct::PullPlanar" and base.Name == t.base
                and [int(i) for i in faces] == [int(i) for i in t.params.get("faces", ())]
                and abs(float(distance_mm) - float(t.params.get("distance_mm", 0.0))) < 1e-12)

    def healed_operand(self, name: str):
        """BUG-2473: (shape, report) of the operand `name` as the worker healed it, or None when it could not be
        healed; read and digest-checked, nothing measured (the owner thread only installs it)."""
        entry = (self.payload.get("healed") or {}).get(name)
        if not entry:
            return None
        shape, entry = read_healed(self.directory, name, entry)
        if entry.get("volume_mm3") is not None:  # the worker measured it: the commit's signature reads the memo
            from . import shape_memo  # noqa: PLC0415

            shape_memo.remember_volume(shape, float(entry["volume_mm3"]))
        return shape, entry

    # -- loading / installing --------------------------------------------
    def load(self):
        """Read result.brep (checking its digest). GUI-thread cost; recorded in `timings`."""
        import Part  # noqa: PLC0415

        path = os.path.join(self.directory, RESULT_SHAPE)
        started = time.perf_counter()
        digest = hashlib.sha256()
        with open(path, "rb") as handle:
            for block in iter(lambda: handle.read(1 << 20), b""):
                digest.update(block)
        if digest.hexdigest() != self.payload.get("result_sha256"):
            raise ValueError("the worker's result file does not match its attestation")
        self.timings["verify_s"] = time.perf_counter() - started
        started = time.perf_counter()
        shape = Part.Shape()
        (shape.importBinary if self.payload.get("shape_format") == "binary" else shape.read)(path)
        self.timings["deserialise_s"] = time.perf_counter() - started
        self.shape = shape
        return shape

    def install(self, obj) -> None:
        """Assign the shape. With a view provider the visible assignment tessellates synchronously inside
        `obj.Shape = ...` (0.9 s on the pavilion; the assignment itself, observers included, is 6 ms), so the
        feature is hidden for it and shown by `display_hook` on a later turn."""
        started = time.perf_counter()
        deferred = self._hide_for_assign(obj)
        try:
            obj.Shape = self.shape
            obj.purgeTouched()
        finally:
            if deferred:
                self._schedule_show(obj)
        self.installed = obj.Name
        if identity_hook is not None and self.payload.get("result_sha256"):
            try:
                identity_hook(obj.Document, obj.Name, obj.Shape, "offload:" + self.payload["result_sha256"])
            except Exception:  # noqa: BLE001 - the tracker then hashes the shape itself
                pass
        self.timings["assign_s"] = time.perf_counter() - started
        # the next Boolean on this result starts from the worker's BREP instead of serialising it again
        try:
            OPERANDS.remember(obj.Shape, self._shape_file())
        except Exception:  # noqa: BLE001 - an optimisation only
            pass

    def _shape_file(self) -> str:
        """The result file under the extension its format needs, so a later job's worker picks the reader."""
        path = os.path.join(self.directory, RESULT_SHAPE)
        if self.payload.get("shape_format") != "binary":
            return path
        binary = os.path.splitext(path)[0] + ".bin"
        try:
            os.link(path, binary)
        except OSError:
            import shutil  # noqa: PLC0415

            shutil.copyfile(path, binary)
        return binary

    @staticmethod
    def _hide_for_assign(obj) -> bool:
        if display_hook is None or getattr(obj, "ViewObject", None) is None:
            return False
        if not getattr(obj, "Visibility", False):
            return False
        obj.Visibility = False
        return True

    @staticmethod
    def _schedule_show(obj) -> None:
        document = getattr(obj, "Document", None)
        names = (getattr(document, "Name", None), obj.Name)
        try:
            display_hook(*names)
        except Exception:  # noqa: BLE001 - never leave the feature hidden
            obj.Visibility = True

    def attests(self, obj) -> bool:
        return self.installed is not None and getattr(obj, "Name", None) == self.installed

    def signature_fields(self) -> dict:
        """The worker's bounding box and volume for `revision.model.geometry_signature`, so the commit
        does not recompute `Shape.Volume` on the GUI thread (2.6 s on the 2353-face pavilion)."""
        fields = {}
        if self.payload.get("bbox"):
            fields["bbox"] = list(self.payload["bbox"])
        if self.payload.get("volume") is not None:
            fields["volume"] = float(self.payload["volume"])
        if self.payload.get("frame_volume"):  # measured in the body's own frame: true at any Placement (BUG-2374)
            fields["frame_volume"] = True
        return fields
