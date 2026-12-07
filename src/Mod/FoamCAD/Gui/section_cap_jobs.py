# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2377: the section view's caps, computed in a preview worker instead of on the GUI thread.

One pavilion cap (a 2,172-face solid) took 3.5-38.7 s of OCCT slicing on the GUI thread. The panel now hands the
plane and the bodies to this lane and draws the caps when they land; a plane change bumps the panel's generation
and cancels the job, so a stale answer is never drawn.

The lane is its own `Host.preview_pool.PreviewPool` (a worker of `Host/preview_entry.py`, request kind
``section_cap``): sharing the tools' preview lane would cancel a tool's live preview, since a pool runs one request.
Each body's geometry goes to the worker as a BREP file written once per shape (its ``hashCode``), so dragging the
plane over an unchanged model writes and reads no geometry again.
"""

from __future__ import annotations

import json
import shutil
import uuid
from pathlib import Path


class CapJobs:
    """Submit, poll and cancel cap requests on *pool* (``submit``/``take``/``cancel`` of a PreviewPool).

    Pure apart from the files it writes under *root*; the GUI timer calls `poll`.
    """

    def __init__(self, pool, root):
        self.pool = pool
        self.root = Path(root)
        self.breps = {}  # body name -> (stamp, BREP path)
        self.current = None  # (ticket, generation, callback, request folder)

    def _brep(self, name, shape):
        stamp = "%s-%s" % (name, shape.hashCode())
        known = self.breps.get(name)
        if known is not None and known[0] == stamp:
            return stamp, known[1]
        self.root.mkdir(parents=True, exist_ok=True)
        path = self.root / ("body-%s.brep" % uuid.uuid4().hex)
        shape.exportBrep(str(path))
        if known is not None:
            Path(known[1]).unlink(missing_ok=True)
        self.breps[name] = (stamp, str(path))
        return stamp, str(path)

    def submit(self, bodies, normal, offset, generation, callback):
        """Cap *bodies* (``(name, shape)`` pairs) at ``normal . x = offset``; ``callback(generation, payload)``
        runs from `poll` on the GUI thread once the worker answers. Supersedes any earlier request."""
        self.cancel()
        listed = []
        for name, shape in bodies:
            stamp, path = self._brep(name, shape)
            listed.append({"name": name, "stamp": stamp, "brep": path})
        source = self.root / ("cap-" + uuid.uuid4().hex)
        source.mkdir(parents=True)
        (source / "snapshot.foamcad").write_bytes(b"")  # the runner hands over these two files
        request = {"schema": 1, "kind": "section_cap", "bodies": listed, "normal": [float(c) for c in normal],
                   "offset": float(offset), "tag": {"generation": generation}}
        (source / "preview.json").write_text(json.dumps(request, allow_nan=False), encoding="utf-8")
        ticket = self.pool.submit("section-cap-" + uuid.uuid4().hex, {"source": str(source)})
        self.current = (ticket, generation, callback, source)
        return ticket

    def poll(self):
        """Deliver a finished answer; True while a request is still out."""
        if self.current is None:
            return False
        ticket, generation, callback, source = self.current
        payload = self.pool.take(ticket, cache_success=False)
        if payload is None:
            return True
        self.current = None
        shutil.rmtree(source, ignore_errors=True)
        callback(generation, payload)
        return False

    def cancel(self):
        """Drop the request in flight: its answer is never delivered."""
        self.pool.cancel()
        if self.current is not None:
            shutil.rmtree(self.current[3], ignore_errors=True)
            self.current = None


_JOBS = [None]


def jobs():  # pragma: no cover - starts a worker process; GUI only
    """The application's cap lane, started on first use and polled every 25 ms while a request is out."""
    if _JOBS[0] is None:
        import os
        import tempfile

        import FoamApp
        import FoamGui
        from PySide import QtCore

        from Host.preview_pool import ContainedPreviewRunner, PreviewPool

        folder = tempfile.TemporaryDirectory(prefix="foamcad-caps-")
        module = Path(__file__).resolve().parents[1]
        executable = Path(FoamApp.getHomePath()) / "bin" / ("FoamCADCmd.exe" if os.name == "nt" else "FoamCADCmd")
        environment = dict(os.environ)
        environment["PYTHONPATH"] = str(module) + os.pathsep + environment.get("PYTHONPATH", "")
        root = Path(folder.name)
        lane = CapJobs(PreviewPool(ContainedPreviewRunner(root / "workers", executable, module, environment)),
                       root / "requests")
        lane.folder = folder  # kept alive with the lane
        timer = QtCore.QTimer(FoamGui.getMainWindow())
        timer.setInterval(25)
        timer.timeout.connect(lambda: lane.poll() or timer.stop())
        lane.timer = timer
        QtCore.QCoreApplication.instance().aboutToQuit.connect(lambda: lane.pool.close())
        _JOBS[0] = lane
    return _JOBS[0]


def submit(bodies, normal, offset, generation, callback):  # pragma: no cover - GUI
    lane = jobs()
    ticket = lane.submit(bodies, normal, offset, generation, callback)
    lane.timer.start()
    return ticket


def cancel():  # pragma: no cover - GUI
    if _JOBS[0] is not None:
        _JOBS[0].cancel()
