# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2653: the Inspect dock's shape measurements, taken in a preview worker instead of on the GUI thread.

QUERY.DOCUMENT_INVENTORY and QUERY.GEOMETRY_PROPERTIES measured the pavilion's 2,172-face solid on the GUI thread
(`preciseVolume` and `all_face_info`: 9.9-11.3 s). The read models now ask a `Measurements` provider first. The
dock asks once in *collecting* mode: every large shape the provider has no answer for is noted and the answer is
thrown away unread. The noted shapes go to this lane (`Host/preview_entry.py`, request kind ``shape_measure``), and
when the worker's records land -- for the same document and the same model generation -- the dock asks again and
every large shape is answered from them. A record is what `foamcad.query.read_models.shape_summary` and
`face_rows` return, so the answer is the one the GUI would have computed. BUG-2658: a record also holds ``mass``,
`foamcad.cad.handlers._mass_properties` at each density (kg/m3) the geometry model asked for (a typed density or
the object's material), so mass and inertia leave the GUI thread too; a density not yet in the record is asked
alone, without measuring the faces again.

A shape is known by its stamp: ``hashCode`` (its TShape and location), its placement and element counts, so a
changed or rebuilt shape is measured again rather than answered from an old record.
"""

from __future__ import annotations

import json
import shutil
import uuid
from collections import OrderedDict
from pathlib import Path

LARGE_FACES = 50  # a shape with more faces is measured off the GUI thread
KEEP = 32  # measured shapes remembered (records and their exported files)
STAND_IN = {"summary": {}, "faces": []}  # the collecting pass's answer for a shape still to be measured
STAND_IN_MASS = {}  # ... and for mass properties still to be measured


def density_key(density):
    """A record's ``mass`` key for *density*: `foamcad.query.measure_worker.density_key`."""
    return repr(float(density))
HERE = object()  # cache value: the worker could not read this shape, so the GUI measures it as before


def stamp(shape):
    """A text that changes whenever the measurements of *shape* could."""
    parts = [str(shape.hashCode())]
    try:
        parts.append(",".join("%.17g" % v for v in shape.Placement.toMatrix().A))
    except Exception:  # noqa: BLE001 - a shape without a placement
        parts.append("-")
    for kind in ("Face", "Edge", "Vertex", "Solid"):
        try:
            parts.append(str(shape.countElement(kind)))
        except Exception:  # noqa: BLE001
            parts.append("-")
    # Not the bounding box: OCCT tightens it once the 3D view has meshed the shape, so an unchanged shape got a new
    # stamp between the ask and the answer and was measured again on the GUI thread (BUG-2658, live 22 s turn).
    return "|".join(parts)


def _large(shape):
    """Whether *shape* is measured off the GUI thread: more than LARGE_FACES faces, or (BUG-4346) any face the
    adaptive volume converts with `toNurbs` first (neither analytic nor a spline: revolved, extruded, offset), a
    conversion that held the GUI thread in a Qt slot however few faces the shape has."""
    try:
        faces = shape.countElement("Face")
        if faces > LARGE_FACES:
            return True
        from foamcad.cad.volume import ANALYTIC, SPLINE  # noqa: PLC0415 - this module stays stdlib-only at import

        direct = ANALYTIC | SPLINE
        return any(type(shape.getElement("Face%d" % n).Surface).__name__ not in direct for n in range(1, faces + 1))
    except Exception:  # noqa: BLE001 - not a Part shape: measured where it is
        return False


def landed_for(state, token):
    """Whether a measurement asked for *token* still fits the dock's *state* (document, generation, query, params).

    The document is compared by identity, the rest by value: a document change, an edit (generation) or another
    query or target in between drops the answer, so a stale measurement is never shown."""
    if token is None or state is None or len(token) != len(state):
        return False
    return all((a is b) if i == 0 else (a == b) for i, (a, b) in enumerate(zip(token, state)))


class Measurements:
    """The read models' `measured(shape)` provider over *jobs*' records.

    *collect* marks the pass whose answer is never shown: a large shape with no record is noted in `missing`
    (stamp -> shape) with what it lacks in `wants` (stamp -> {"summary", "densities"}) and answered with a
    stand-in so the pass stays cheap. Otherwise an unknown shape is measured by the read models themselves (None)."""

    def __init__(self, jobs, collect=False, stamper=stamp, large=_large):
        self.jobs = jobs
        self.collect = collect
        self.missing = {}
        self.wants = {}
        self._stamp = stamper
        self._large = large

    def _want(self, key, shape):
        self.missing[key] = shape
        return self.wants.setdefault(key, {"summary": False, "densities": set()})

    def measured(self, shape):
        key = self._stamp(shape)
        record = self.jobs.record(key)
        if record is HERE:
            return None
        if record is not None and "summary" in record:
            return record
        if self.collect and self._large(shape):
            self._want(key, shape)["summary"] = True
            return STAND_IN
        return None

    def measured_mass(self, shape, density):
        """BUG-2658: the mass properties of *shape* at *density* (kg/m3) from a record, as `measured` does."""
        key = self._stamp(shape)
        record = self.jobs.record(key)
        if record is HERE:
            return None
        found = (record or {}).get("mass", {}).get(density_key(density))
        if found is not None:
            return found
        if self.collect and self._large(shape):
            self._want(key, shape)["densities"].add(float(density))
            return STAND_IN_MASS
        return None


class MeasureJobs:
    """Submit, poll and cancel ``shape_measure`` requests on *pool* (``submit``/``take``/``cancel`` of a
    PreviewPool), and keep the records that landed. Pure apart from the files it writes under *root*."""

    def __init__(self, pool, root, keep=KEEP):
        self.pool = pool
        self.root = Path(root)
        self.keep = keep
        self.records = OrderedDict()  # stamp -> record, or HERE
        self.files = OrderedDict()  # stamp -> exported shape file
        self.current = None  # (ticket, token, callback, request folder, stamps asked)

    def record(self, key):
        found = self.records.get(key)
        if found is not None:
            self.records.move_to_end(key)
        return found

    def _remember(self, store, key, value, drop=None):
        store[key] = value
        store.move_to_end(key)
        while len(store) > self.keep:
            _old, value = store.popitem(last=False)
            if drop is not None:
                drop(value)

    def _file(self, key, shape):
        known = self.files.get(key)
        if known is not None:
            self.files.move_to_end(key)
            return known
        self.root.mkdir(parents=True, exist_ok=True)
        path = str(self.root / ("shape-%s.bin" % uuid.uuid4().hex))
        shape.exportBinary(path)
        self._remember(self.files, key, path, drop=lambda old: Path(old).unlink(missing_ok=True))
        return path

    def submit(self, missing, token, callback, wants=None):
        """Measure *missing* (stamp -> shape): for each, what *wants* names (``{"summary", "densities"}``; the
        summary and faces when absent). ``callback(token, ok, message)`` runs from `poll` on the GUI thread once
        the records are stored. *token* names the document state the request was made for. Supersedes any
        earlier request."""
        self.cancel()
        wants = wants or {}
        bodies = []
        for key, shape in missing.items():
            want = wants.get(key, {"summary": True, "densities": ()})
            bodies.append({"stamp": key, "path": self._file(key, shape), "summary": bool(want["summary"]),
                           "densities": sorted(want["densities"])})
        source = self.root / ("measure-" + uuid.uuid4().hex)
        source.mkdir(parents=True)
        (source / "snapshot.foamcad").write_bytes(b"")  # the runner hands over these two files
        request = {"schema": 1, "kind": "shape_measure", "bodies": bodies, "tag": {"bodies": len(bodies)}}
        (source / "preview.json").write_text(json.dumps(request, allow_nan=False), encoding="utf-8")
        ticket = self.pool.submit("shape-measure-" + uuid.uuid4().hex, {"source": str(source)})
        self.current = (ticket, token, callback, source, list(missing))
        return ticket

    def poll(self):
        """Store and deliver a finished answer; True while a request is still out."""
        if self.current is None:
            return False
        ticket, token, callback, source, asked = self.current
        payload = self.pool.take(ticket, cache_success=False)
        if payload is None:
            return True
        self.current = None
        shutil.rmtree(source, ignore_errors=True)
        if payload.get("status") != "PLANNED" or payload.get("kind") != "shape_measure":
            callback(token, False, str(payload.get("message") or payload.get("status") or "no answer"))
            return False
        measured = payload.get("measured") or {}
        for key in asked:
            if key in measured:
                known = self.records.get(key)
                merged = dict(known) if isinstance(known, dict) else {}
                merged.update({k: v for k, v in measured[key].items() if k != "mass"})
                if "mass" in measured[key]:  # BUG-2658: densities add to the ones already measured
                    merged["mass"] = {**merged.get("mass", {}), **measured[key]["mass"]}
                self._remember(self.records, key, merged)
            elif key in (payload.get("errors") or {}):
                self._remember(self.records, key, HERE)  # unreadable there: measured on the GUI as before
        callback(token, True, "")
        return False

    def cancel(self):
        """Drop the request in flight: its answer is never stored or delivered."""
        if self.current is not None:
            self.pool.cancel()
            shutil.rmtree(self.current[3], ignore_errors=True)
            self.current = None


_JOBS = [None]


def jobs():  # pragma: no cover - starts a worker process; GUI only
    """The application's measurement lane, started on first use and polled every 25 ms while a request is out."""
    if _JOBS[0] is None:
        import os
        import tempfile

        import FoamApp
        import FoamGui
        from PySide import QtCore

        from Host.preview_pool import ContainedPreviewRunner, PreviewPool

        folder = tempfile.TemporaryDirectory(prefix="foamcad-measure-")
        module = Path(__file__).resolve().parents[1]
        executable = Path(FoamApp.getHomePath()) / "bin" / ("FoamCADCmd.exe" if os.name == "nt" else "FoamCADCmd")
        environment = dict(os.environ)
        environment["PYTHONPATH"] = str(module) + os.pathsep + environment.get("PYTHONPATH", "")
        root = Path(folder.name)
        lane = MeasureJobs(PreviewPool(ContainedPreviewRunner(root / "workers", executable, module, environment)),
                           root / "requests")
        lane.folder = folder  # kept alive with the lane
        timer = QtCore.QTimer(FoamGui.getMainWindow())
        timer.setInterval(25)
        timer.timeout.connect(lambda: lane.poll() or timer.stop())
        lane.timer = timer
        QtCore.QCoreApplication.instance().aboutToQuit.connect(lambda: lane.pool.close())
        _JOBS[0] = lane
    return _JOBS[0]


def submit(missing, token, callback, wants=None):  # pragma: no cover - GUI
    lane = jobs()
    ticket = lane.submit(missing, token, callback, wants)
    lane.timer.start()
    return ticket


def cancel():  # pragma: no cover - GUI
    if _JOBS[0] is not None:
        _JOBS[0].cancel()
