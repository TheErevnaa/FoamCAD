# SPDX-License-Identifier: LGPL-2.1-or-later
"""One self-closing GUI evidence session, launched by gui_evidence.py."""

from __future__ import annotations

import contextlib
import io
import json
import os
import runpy
import sys
import traceback
from datetime import datetime, timezone
from pathlib import Path


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def main():
    result_path = Path(os.environ["FOAMCAD_GUI_RESULT"])
    scripts = [Path(item) for item in json.loads(os.environ["FOAMCAD_GUI_SCRIPTS"])]
    started = _now()
    records = []
    overall = True
    for script in scripts:
        stdout = io.StringIO()
        stderr = io.StringIO()
        code = 1
        error = ""
        try:
            with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                namespace = runpy.run_path(str(script), run_name="foamcad_gui_evidence")
                entry = namespace.get("main")
                if not callable(entry):
                    raise RuntimeError(f"{script.name} has no callable main()")
                value = entry()
                code = int(value or 0)
        except Exception as exc:  # noqa: BLE001
            error = f"{type(exc).__name__}: {exc}"
            stderr.write(traceback.format_exc(limit=30))
            code = 1
        output = stdout.getvalue() + stderr.getvalue()
        failures = output.count("[FAIL]")
        passes = output.count("[PASS]")
        ok = code == 0 and failures == 0 and passes > 0
        overall = overall and ok
        records.append(
            {
                "script": script.name,
                "ok": ok,
                "returncode": code,
                "passes": passes,
                "failures": failures,
                "error": error,
                "output": output,
            }
        )
    payload = {
        "format": "foamcad.gui-evidence-session",
        "version": 1,
        "started_at": started,
        "finished_at": _now(),
        "gui_up": False,
        "qt_version": "",
        "records": records,
        "overall_ok": overall,
    }
    try:
        import FoamApp
        import FoamGui
        from PySide6 import QtCore

        payload["gui_up"] = bool(FoamApp.GuiUp)
        payload["qt_version"] = QtCore.qVersion()
        temporary = result_path.with_name(result_path.name + ".tmp")
        temporary.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", "utf-8")
        os.replace(temporary, result_path)
        FoamApp.Console.PrintMessage(
            "FOAMCAD_GUI_EVIDENCE %s\n" % ("PASS" if overall else "FAIL")
        )
        from PySide6 import QtWidgets

        QtCore.QTimer.singleShot(50, QtWidgets.QApplication.closeAllWindows)
        QtCore.QTimer.singleShot(100, QtWidgets.QApplication.quit)
    except Exception:
        result_path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", "utf-8")
        raise
    return 0 if overall else 2


if __name__ == "__main__" or globals().get("__spec__") is None:
    _exit = main()
    if __name__ == "__main__":
        raise SystemExit(_exit)
