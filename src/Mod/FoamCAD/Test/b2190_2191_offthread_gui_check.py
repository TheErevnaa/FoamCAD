# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py (PLAN-019 P8-CYC):

    python Distribution/gui_evidence.py --script Test/b2190_2191_offthread_gui_check.py

BUG-2190  the turntable's ffmpeg runs as a QProcess: the event loop keeps ticking while a slow encoder runs, the dialog
          accepts from the process's finished signal, and a failing encoder reports its error without accepting
BUG-2191  the update check's network fetch runs on a worker thread: the event loop keeps ticking during a slow fetch
          and the result arrives on the GUI thread
A fake encoder (a .bat that sleeps ~2 s and writes its last argument) stands in for ffmpeg, so the check needs no ffmpeg.
"""
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended
import json
import os
import sys
import tempfile
import threading
import time
import traceback
from pathlib import Path


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtWidgets

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    passed = failed = 0

    def check(label, condition):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)

    app = QtWidgets.QApplication.instance()

    def pump_until(predicate, seconds, gaps=None):
        last = time.perf_counter()
        end = last + seconds
        while time.perf_counter() < end and not predicate():
            app.processEvents()
            time.sleep(0.005)
            now = time.perf_counter()
            if gaps is not None:
                gaps.append(now - last)
            last = now

    for name in list(FoamApp.listDocuments()):
        FoamApp.closeDocument(name)

    from Gui import capture, commands, commands_views, update_check
    from foamcad.facade import Quantity

    # ------------------------------------------------------------------ BUG-2191
    def update_section():
        main_thread = threading.get_ident()
        seen = {}
        feed = json.dumps({"version": "99.0.0", "url": "https://example.invalid/d"})

        def slow_fetch(_url):
            seen["fetch_thread"] = threading.get_ident()
            time.sleep(1.5)
            return feed

        def done(result):
            seen["result"] = result
            seen["done_thread"] = threading.get_ident()

        gaps = []
        began = time.perf_counter()
        relay = update_check.check_async(True, "https://example.invalid/f", "0.0.1", done, fetch=slow_fetch)
        back = time.perf_counter() - began
        check("BUG-2191: check_async returns at once (%.3f s) instead of waiting for the fetch" % back, back < 0.5)
        pump_until(lambda: "result" in seen, 10, gaps)
        check("BUG-2191: the result arrived (%s)" % (seen.get("result") or {}).get("status"),
              (seen.get("result") or {}).get("status") == "newer")
        check("BUG-2191: the fetch ran off the GUI thread", seen.get("fetch_thread") not in (None, main_thread))
        check("BUG-2191: on_done ran on the GUI thread", seen.get("done_thread") == main_thread)
        check("BUG-2191: the event loop kept turning during the fetch (longest gap %.0f ms over %d turns)"
              % (max(gaps or [9]) * 1000, len(gaps)), len(gaps) > 50 and max(gaps) < 0.5)
        # the command itself must not wait either: it returns while the (disabled) check finishes on a worker
        shown = []
        real_info = QtWidgets.QMessageBox.information
        QtWidgets.QMessageBox.information = staticmethod(lambda *a, **k: shown.append(a[2] if len(a) > 2 else ""))
        try:
            began = time.perf_counter()
            commands_views.CheckForUpdates().Activated()
            back = time.perf_counter() - began
            pump_until(lambda: bool(shown), 5)
            check("BUG-2191: the command returned in %.3f s and the message box appeared later (%s)"
                  % (back, shown[:1]), back < 0.5 and bool(shown))
        finally:
            QtWidgets.QMessageBox.information = real_info
        del relay

    # ------------------------------------------------------------------ BUG-2190
    def turntable_section():
        tmp = Path(tempfile.mkdtemp(prefix="b2190_"))
        fake = tmp / "fakeffmpeg.bat"
        fake.write_text("@echo off\r\nping -n 3 127.0.0.1 >nul\r\necho video> \"%B2190_OUT%\"\r\n", encoding="ascii")
        failing = tmp / "failffmpeg.bat"
        failing.write_text("@echo off\r\necho boom from the encoder 1>&2\r\nexit /b 3\r\n", encoding="ascii")
        doc = FoamApp.newDocument("B2190")
        FoamApp.setActiveDocument(doc.Name)
        FoamGui.setActiveDocument(doc.Name)
        real = capture.find_encoder
        try:
            _settled(commands.invoke("CAD.PRIMITIVE.CREATE", kind="box", name="Blk", length=Quantity(10.0, "mm"),
                            width=Quantity(20.0, "mm"), height=Quantity(30.0, "mm")))
            FoamGui.ActiveDocument.ActiveView.fitAll()
            pump_until(lambda: False, 0.5)

            def drive(encoder_path, label):
                capture.find_encoder = lambda *a, **k: str(encoder_path)
                folder = tmp / label
                folder.mkdir()
                os.environ["B2190_OUT"] = str(folder / "turntable.mp4")  # the fake encoder ignores its arguments
                dialog = commands_views.build_capture_dialog(turntable=True)
                f = dialog._foamcad
                f["video"].setChecked(True)
                f["frames"].setValue(3)
                f["size"].setCurrentIndex(f["size"].count() - 1)
                f["width"].setValue(160)
                f["height"].setValue(120)
                f["path"].setText(str(folder))
                state = {"accepted": False}
                dialog.accepted.connect(lambda: state.update(accepted=True))
                began = time.perf_counter()
                f["run"]()
                back = time.perf_counter() - began
                return dialog, f, folder, state, back

            dialog, f, folder, state, back = drive(fake, "ok")
            gaps = []
            check("BUG-2190: run() returned in %.2f s while the 2 s encoder was still running" % back,
                  back < 1.5 and not state["accepted"])
            check("BUG-2190: the dialog says it is making the video (%s)" % f["message"].text(),
                  "video" in f["message"].text().lower())
            pump_until(lambda: state["accepted"], 15, gaps)
            movie = folder / "turntable.mp4"
            check("BUG-2190: the dialog accepted after the encoder finished", state["accepted"])
            check("BUG-2190: the movie exists and is listed in result_paths",
                  movie.is_file() and str(movie) in getattr(dialog, "result_paths", []))
            check("BUG-2190: the event loop kept turning while ffmpeg ran (longest gap %.0f ms over %d turns)"
                  % (max(gaps or [9]) * 1000, len(gaps)), len(gaps) > 100 and max(gaps) < 0.5)
            check("BUG-2190: the message names the images and the movie (%s)" % f["message"].text(),
                  "images and" in f["message"].text())

            dialog, f, folder, state, back = drive(failing, "bad")
            pump_until(lambda: "encoder failed" in f["message"].text(), 15)
            check("BUG-2190: a failing encoder reports its own error (%s)" % f["message"].text(),
                  "The video encoder failed" in f["message"].text() and "boom" in f["message"].text())
            check("BUG-2190: and the dialog stays open", not state["accepted"])
        finally:
            capture.find_encoder = real
            FoamApp.closeDocument(doc.Name)

    for title, function in (("update check", update_section), ("turntable video", turntable_section)):
        print("--- %s" % title, flush=True)
        try:
            function()
        except Exception:
            traceback.print_exc()
            check("%s ran without an exception" % title, False)
    print("B2190/2191: %d pass, %d fail" % (passed, failed), flush=True)
    return 0 if not failed else 1


if __name__ in ("__main__", "b2190_2191_offthread_gui_check"):
    sys.exit(main())
