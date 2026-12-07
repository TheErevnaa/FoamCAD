# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: BUG-3630 (PLAN-026 R831), the refusal of Pull on Schenkel Face318 says
what failed.

Schenkel.stp (data/examples, 409 faces) imported in the GUI; Pull's Offset face (DIRECT.OFFSET.FACE, what the Pull
tool commits for a curved face) on Face318, a drafted corner round in a tangent chain, alone and with its tangent
neighbours Face313/Face317. Each is refused, the model is unchanged, and the message names the reason (a drafted
round over the kernel's face limit; use Fillet or Defeature on the rim chain first), not "pick the whole chain".
Resizing such a round is an owner question (parked); this check covers the message only.
"""
from job_wait import resolve as _settled  # noqa: E402 - a routed command's result, once it ended
import shutil
import sys
import tempfile
import time
import traceback
from pathlib import Path


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtWidgets

    src = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(src))
    from Gui.commands import invoke
    from foamcad.facade import Quantity

    passed = failed = 0

    def check(label, condition):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)

    app = QtWidgets.QApplication.instance()

    def settle(seconds=0.5):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            time.sleep(0.02)

    fixture = src.parents[2] / "data" / "examples" / "Schenkel.stp"
    folder = Path(tempfile.mkdtemp(prefix="foamcad-bug3630-"))
    doc = None
    try:
        path = folder / "Schenkel.stp"
        shutil.copy(str(fixture), str(path))
        doc = FoamApp.newDocument("Bug3630")
        FoamApp.setActiveDocument(doc.Name)
        FoamGui.setActiveDocument(doc.Name)
        settle(1.0)
        result = _settled(invoke("DOC.IMPORT.STEP", path=str(path)))
        settle(2.0)
        check("Schenkel imports (%s)" % getattr(result, "status", None), result is not None and result.succeeded)
        body = next(o for o in doc.Objects if len(getattr(getattr(o, "Shape", None), "Faces", ())) == 409)
        volume, faces = body.Shape.Volume, len(body.Shape.Faces)
        face = body.Shape.Faces[317]
        check("Face318 is the drafted round (%s)" % type(face.Surface).__name__, type(face.Surface).__name__ == "Cone")
        for label, picks in (("Face318 alone", [318]), ("Face318 with its tangent neighbours", [318, 313, 317])):
            result = _settled(invoke("DIRECT.OFFSET.FACE", base=body.Name, faces=picks, distance=Quantity(1.0, "mm")))
            settle(1.0)
            message = getattr(result, "message", "") or ""
            print("    %s: %s" % (label, message), flush=True)
            check("%s: refused" % label, result is not None and not result.succeeded)
            check("%s: no 'pick the whole chain' and no 'through the kernel only'" % label,
                  "pick the whole chain" not in message and "through the kernel only" not in message)
            check("%s: says it cannot be offset or resized here, and why" % label,
                  "cannot be offset or resized here" in message and "409 faces" in message
                  and "drafted round" in message)
            check("%s: points to Fillet or Defeature on the rim chain" % label,
                  "Fillet or Defeature on the tangent rim chain first" in message)
            check("%s: the body is unchanged (%d faces, %.3f)" % (label, len(body.Shape.Faces), body.Shape.Volume),
                  len(body.Shape.Faces) == faces and abs(body.Shape.Volume - volume) < 1e-6)
    except Exception:
        traceback.print_exc()
        check("GUI fixture completes without exception", False)
    finally:
        try:
            if doc is not None:
                FoamApp.closeDocument(doc.Name)
        except Exception:  # noqa: BLE001 - already closed
            pass
        shutil.rmtree(folder, ignore_errors=True)
    print("BUG-3630 TANGENT CHAIN REFUSAL GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "bug3630_tangent_chain_refusal_gui_check"):
    sys.exit(main())
