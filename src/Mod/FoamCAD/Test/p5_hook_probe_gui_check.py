# SPDX-License-Identifier: LGPL-2.1-or-later
"""W5-PREVHOOK probe: runs `p5_preview_drag_gui_check` and adds what the scheduler logged for the previews.

    P5_FIXTURE=box python Distribution/gui_evidence.py --script Test/p5_hook_probe_gui_check.py --skip-build-check --json <out>

Writes ``<P5_OUT>/<fixture>-scheduler.json``: the `Scheduler.preview_log` rows (GUI-thread cost of starting each
preview, worker timings, submit-to-answer latency) and the executor's sync log (what each preview sent the worker).
"""
import json
import os
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))

import p5_preview_drag_gui_check as drag  # noqa: E402
from Gui import job_host  # noqa: E402

_ROWS = {}
_CALLS = []     # (name, start monotonic, ms) of the GUI-thread steps a preview request takes


def _timed(owner, name, label):
    import time

    original = getattr(owner, name)

    def wrapper(*args, **kwargs):
        began = time.monotonic()
        try:
            return original(*args, **kwargs)
        finally:
            _CALLS.append((label, began, (time.monotonic() - began) * 1000.0))

    setattr(owner, name, wrapper)
    return lambda: setattr(owner, name, original)


def _keep_logs():
    original = job_host.JobHost.close_document

    def close_document(self, doc_name):
        entry = self.entries.get(doc_name)
        if entry is not None:
            _ROWS[doc_name] = {"preview_log": list(entry.scheduler.preview_log),
                               "sync_log": [list(row) for row in entry.scheduler.executor.sync_log][-200:]}
        return original(self, doc_name)

    job_host.JobHost.close_document = close_document
    return original


def _hold_after_release():
    """P5_HOLD_S: keep the event loop running after the release until the lane has displayed a preview (or the
    time is up). A heavy fixture's preview takes longer than the check's own 1.5 s settle window."""
    import time

    original = drag._live

    def patched():
        module = original()
        real_release = module.release

        def release(vp, pos):
            real_release(vp, pos)
            hold = float(os.environ.get("P5_HOLD_S", "0") or 0)
            if hold:
                end = time.monotonic() + hold
                while time.monotonic() < end:
                    drag.QtTest.QTest.qWait(100)
                    from Gui import preview
                    if any(r.get("action") == "display" for r in preview.lane_telemetry()):
                        break

        module.release = release
        return module

    drag._live = patched
    return lambda: setattr(drag, "_live", original)


def main():
    out = Path(os.environ.get("P5_OUT") or tempfile.mkdtemp()).resolve()
    os.environ["P5_OUT"] = str(out)
    original = _keep_logs()
    unhold = _hold_after_release()
    from Gui import history_observer, preview
    undo = [_timed(history_observer.HistoryObserver, "reconcile", "reconcile"),
            _timed(preview, "backend_for", "backend_for"), _timed(preview, "_context", "context"),
            _timed(preview, "show_in_lane", "show_in_lane"), _timed(job_host.JobHost, "submit_preview", "submit_preview"),
            _timed(preview, "display", "display")]
    try:
        code = drag.main()
    finally:
        job_host.JobHost.close_document = original
        unhold()
        for restore in undo:
            restore()
    slow = sorted(_CALLS, key=lambda c: -c[2])[:25]
    _ROWS["gui_thread_steps"] = {"slowest": [[n, round(t, 3), round(ms, 2)] for n, t, ms in slow],
                                 "totals_ms": {n: round(sum(c[2] for c in _CALLS if c[0] == n), 1)
                                               for n in {c[0] for c in _CALLS}},
                                 "counts": {n: sum(1 for c in _CALLS if c[0] == n) for n in {c[0] for c in _CALLS}}}
    (out / ("%s-scheduler.json" % os.environ.get("P5_FIXTURE", "box"))).write_text(
        json.dumps(_ROWS, indent=1, default=str), encoding="utf-8")
    print("  scheduler log written to %s" % out, flush=True)
    return code


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    raise SystemExit(main())
