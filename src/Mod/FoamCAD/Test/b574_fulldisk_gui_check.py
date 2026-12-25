# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-574 / BUG-4519: Save from the GUI onto a full disk.

Run with ``Distribution/gui_evidence.py --script Test/b574_fulldisk_gui_check.py`` on a machine where X: is a
throw-away 64 MB NTFS volume labelled FC574 (a VHDX made with diskpart; see the lane D run 6 record under
Plan/artifacts/plan-027-20261124/STEP11-20261130). The check refuses to touch any other volume.

A copy of the drone model is opened from X:, edited, and the disk is filled to 3 MB free. Then, through Std_Save:

1. two saves onto the full disk each show an error box that names the full disk; the check closes it;
2. neither hangs the GUI (each attempt ends; the longest event-loop gap is reported and bounded);
3. the file on disk is still the original, byte for byte, and the document still reads modified;
4. no temporary file (``Model.foamcad.<hex>``, or a worker's ``.gui`` sidecar) is left on X: and the free space
   is back (before the fix every attempt left a partial temporary that took the rest of the disk);
5. with the disk freed and a partial temporary planted beside the file, a Save succeeds, writes the edit and
   removes the planted temporary (the sweep of a successful save).
"""
import os as _os_bug4533  # BUG-4533: GUI checks walk top-level widgets / item-view models via _qt_live
import sys as _sys_bug4533
_sys_bug4533.path.insert(0, _os_bug4533.path.dirname(_os_bug4533.path.abspath(__file__)))
import _qt_live  # noqa: E402
import ctypes
import hashlib
import io
import os
import shutil
import subprocess
import sys
import time
import traceback
import zipfile
from pathlib import Path

DRIVE = "X:\\"
LABEL = "FC574"
MODELS = (os.environ.get("FOAMCAD_B574_MODEL", ""), r"C:\N\FoamCAD\Pusher_Drone.foamcad",
          r"N:\FoamCAD\Pusher_Drone.foamcad")
SPARE = 3 * 1024 * 1024          # the free space left, as the BUG-574 run did
ATTEMPT_S = 300.0                # a save that has not ended (box shown, no job in flight) by then is a hang
GAP_LIMIT_MS = 20000.0           # the stock inline save blocks the GUI thread while it writes; a longer gap is a hang


def volume_label(root):
    name = ctypes.create_unicode_buffer(261)
    if not ctypes.windll.kernel32.GetVolumeInformationW(root, name, 261, None, None, None, None, 0):
        return None
    return name.value


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtCore, QtWidgets

    src = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(src))
    FoamGui.activateWorkbench("FoamCADModel")   # the product's observers (save driver) install there
    from Gui import save_driver

    passed = failed = 0

    def check(label, condition):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)
        return bool(condition)

    app = QtWidgets.QApplication.instance()
    root = Path(DRIVE)
    target = root / "Model.foamcad"
    filler = root / "filler.bin"

    def listing():
        return sorted((p.name, p.stat().st_size) for p in root.iterdir() if "System Volume" not in p.name)

    def strays():
        return [n for n, _s in listing() if n.startswith("Model.foamcad.") and not n.lower().endswith(".fcbak")]

    def clear_volume():
        for p in list(root.iterdir()):
            if "System Volume" not in p.name:
                shutil.rmtree(p) if p.is_dir() else p.unlink()

    label = volume_label(DRIVE) if os.path.isdir(DRIVE) else None
    total = shutil.disk_usage(DRIVE).total if label else 0
    if not check("X: is the throw-away FC574 test volume (label %r, %d bytes)" % (label, total),
                 label == LABEL and 0 < total < 100 * 1024 * 1024):
        print("BUG-574 FULL DISK GUI: %d pass, %d fail" % (passed, failed), flush=True)
        return 1
    model = next((m for m in MODELS if m and os.path.isfile(m)), None)
    if not check("the drone model is present (%s)" % model, model is not None):
        print("BUG-574 FULL DISK GUI: %d pass, %d fail" % (passed, failed), flush=True)
        return 1

    # the event-loop gap: a 5 ms ticker runs in nested (modal) loops too
    gaps, last = [0.0], [time.perf_counter()]

    def tick():
        now = time.perf_counter()
        gaps[0] = max(gaps[0], (now - last[0]) * 1000.0)
        last[0] = now
    ticker = QtCore.QTimer()
    ticker.setInterval(5)
    ticker.timeout.connect(tick)
    ticker.start()

    boxes = []

    def close_boxes():   # the user reads the box and dismisses it: No to "save under another name?", else OK
        for w in _qt_live.top_level_widgets():
            if isinstance(w, QtWidgets.QMessageBox) and w.isVisible():
                boxes.append((w.windowTitle(), w.text(), w.informativeText()))
                print("[INFO] box %r: %r" % (w.windowTitle(), w.text()[:400]), flush=True)
                button = w.button(QtWidgets.QMessageBox.No) or w.button(QtWidgets.QMessageBox.Ok)
                if button is not None:
                    button.click()
                else:
                    w.reject()
    closer = QtCore.QTimer()
    closer.setInterval(200)
    closer.timeout.connect(close_boxes)
    closer.start()

    def wait_for(condition, seconds):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            if condition():
                return True
            time.sleep(0.02)
        return bool(condition())

    params = FoamApp.ParamGet("User parameter:BaseApp/Preferences/Mod/FoamCAD")
    autosave_was = params.GetBool("AutosaveEnabled", True)
    params.SetBool("AutosaveEnabled", False)   # no checkpoint of its own during the run
    doc = None
    try:
        driver = save_driver.driver()
        if driver.observer is None:
            save_driver.install()
        clear_volume()
        shutil.copyfile(model, target)
        good = sha(target)
        doc = FoamApp.openDocument(str(target))
        FoamApp.setActiveDocument(doc.Name)
        FoamGui.setActiveDocument(doc.Name)   # Std_Save acts on the active GUI document
        doc.addObject("Part::Box", "B574Edit").Length = 17.0
        doc.recompute()
        subprocess.run(["fsutil", "file", "createnew", str(filler),
                        str(shutil.disk_usage(DRIVE).free - SPARE)], capture_output=True, check=False)
        free_before = shutil.disk_usage(DRIVE).free
        print("[INFO] X: before the saves: %s ; free %d" % (listing(), free_before), flush=True)
        check("the disk is full but for %d bytes (model %d bytes)" % (free_before, target.stat().st_size),
              free_before <= SPARE + 1024 * 1024)

        for attempt in (1, 2):
            seen = len(boxes)
            gaps[0], last[0] = 0.0, time.perf_counter()
            started = time.time()
            FoamGui.runCommand("Std_Save")
            ended = wait_for(lambda: len(boxes) > seen and driver.jobs.get(doc.Name) is None, ATTEMPT_S)
            wait_for(lambda: False, 1.0)
            history = driver.history[-1] if driver.history else {}
            print("[INFO] attempt %d: %.1f s, longest gap %.0f ms, worker job %s" % (
                attempt, time.time() - started, gaps[0], history), flush=True)
            check("attempt %d: the save ended with an error box within %.0f s (no hang)" % (attempt, ATTEMPT_S), ended)
            check("attempt %d: the GUI kept running (longest event-loop gap %.0f ms < %.0f)" % (
                attempt, gaps[0], GAP_LIMIT_MS), gaps[0] < GAP_LIMIT_MS)
            shown = " ".join(" ".join(b) for b in boxes[seen:])
            check("attempt %d: the box names the full disk (%r)" % (attempt, shown[:200]),
                  "No space left on device" in shown)
            check("attempt %d: the box was closed by the check" % attempt,
                  not any(isinstance(w, QtWidgets.QMessageBox) and w.isVisible() for w in _qt_live.top_level_widgets()))
            free_after = shutil.disk_usage(DRIVE).free
            print("[INFO] X: after attempt %d: %s ; free %d" % (attempt, listing(), free_after), flush=True)
            check("attempt %d: the file is the original, byte for byte" % attempt, sha(target) == good)
            check("attempt %d: no temporary file left on X: (%s)" % (attempt, strays()), not strays())
            check("attempt %d: the free space is back (%d of %d bytes)" % (attempt, free_after, free_before),
                  free_after >= free_before - 64 * 1024)
            check("attempt %d: the document still reads modified" % attempt,
                  bool(FoamGui.getDocument(doc.Name).Modified))

        # the disk freed, a partial temporary of an older build beside the file: a Save succeeds and sweeps it
        filler.unlink()
        planted = root / "Model.foamcad.0123abcd"
        planted.write_bytes(b"PK\x03\x04partial")
        seen = len(boxes)
        FoamGui.runCommand("Std_Save")
        saved = wait_for(lambda: driver.jobs.get(doc.Name) is None and not FoamGui.getDocument(doc.Name).Modified,
                         ATTEMPT_S)
        wait_for(lambda: False, 1.0)
        print("[INFO] X: after the save with space: %s ; boxes %s" % (listing(), boxes[seen:]), flush=True)
        check("with space again, Save succeeds without a box", saved and len(boxes) == seen)
        try:
            from foamcad.publish import foammesh_container  # .foamcad is an encrypted container since F10
            with zipfile.ZipFile(io.BytesIO(foammesh_container.unseal(target.read_bytes())[0])) as archive:
                written = b'name="B574Edit"' in archive.read("Document.xml")
        except Exception as exc:  # noqa: BLE001
            print("[INFO] saved file read failed: %s" % exc, flush=True)
            written = False
        check("the saved file holds the edit", written)
        check("the successful save removed the planted partial temporary (%s)" % strays(), not strays())
    except Exception:
        traceback.print_exc()
        check("GUI fixture completes without exception", False)
    finally:
        closer.stop()
        ticker.stop()
        params.SetBool("AutosaveEnabled", autosave_was)
        if doc is not None:
            try:
                FoamApp.closeDocument(doc.Name)
            except Exception:  # noqa: BLE001
                pass
        try:
            clear_volume()
        except Exception:  # noqa: BLE001
            traceback.print_exc()
        print("[INFO] X: at the end: %s" % (listing(),), flush=True)
    print("BUG-574 FULL DISK GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "b574_fulldisk_gui_check"):
    sys.exit(main())
