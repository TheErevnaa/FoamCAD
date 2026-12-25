# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4897, BUG-4898, BUG-4893, BUG-4848: a drawing saved by an older version shows in the window what it prints.

``fixtures/drawing_1_1_6.FCStd`` was made with the released FoamCAD 1.1.6: a hatch on a view's whole outline with a note
on a leader, an ordinate series, and a detail. It is opened, nothing is changed in it, each sheet
is shown, and its window PDF is compared with its print by the functions of the G2 check (bug4831_print_matches_window_gui_check.py). Opening it marks
nothing as changed; saved and opened again it is the same.
Run: Distribution/gui_evidence.py --script Test/bug4897_older_drawing_gui_check.py --json <out>
"""
import shutil
import sys
from pathlib import Path

TEST = Path(__file__).resolve().parent
sys.path.insert(0, str(TEST))
import p24_live as L  # noqa: E402

G2 = {"__file__": str(TEST / "bug4831_print_matches_window_gui_check.py"), "__name__": "g2_pictures"}
exec(compile(Path(G2["__file__"]).read_text(encoding="utf-8").rpartition("\nL.run(")[0], G2["__file__"], "exec"), G2)


def scenario(live, lane):
    import FoamApp
    import FoamGui
    from PySide6 import QtTest

    path = live.folder / "older.FCStd"
    shutil.copy(TEST / "fixtures" / "drawing_1_1_6.FCStd", path)

    def look(again):
        doc = FoamApp.openDocument(str(path))
        try:
            QtTest.QTest.qWait(2500)
            # TechDraw itself leaves the templates, the detail and (once saved again) the hatch touched
            changed = [o.Name for o in doc.Objects if "Touched" in o.State and o.Name not in ("Zoom", "Fill")
                       and not o.Name.endswith("Template")]
            seen = {"clear": doc.MarksView.ViewObject.FaceTransparency, "title": doc.Zoom.Caption,
                    "arrows": sorted({str(o.ViewObject.ArrowStyle) for o in doc.Objects if getattr(o, "FcSeries", "")}),
                    "flat": [o.Name for o in doc.Objects if getattr(o, "AutoHorizontal", False)]}
            lane.check(not FoamGui.getDocument(doc.Name).Modified and not changed and not doc.UndoCount,
                       again + "opening marked nothing as changed",
                       (FoamGui.getDocument(doc.Name).Modified, changed, doc.UndoCount))
            lane.check(seen == {"clear": 100, "title": "DETAIL B  (2:1)", "arrows": ["None"], "flat": []},
                       again + "hatch, title, ordinate arrows and leader are set as they print", seen)
            # 1.1.6 wrote the file without a window: the colour of the note's frame, which a window saves, is not in it
            doc.Note.ViewObject.LineColor = (0.0, 0.0, 0.0)
            from Gui.commands import invoke
            from job_wait import resolve
            for name in ("Marks", "Ordinate", "Details"):
                sheet = doc.getObject(name).ViewObject  # the file was made without a window: its sheets are not open
                sheet.doubleClicked() if hasattr(sheet, "doubleClicked") else sheet.show()
                QtTest.QTest.qWait(1000)
                files = [live.folder / ("%s%s-%s.pdf" % (again[:5], name, kind)) for kind in ("window", "print")]
                for operation, file, more in (("DRAWING.EXPORT.PDF", files[0], {}), ("DRAWING.PRINT", files[1], {"scale": "1:1"})):
                    result = resolve(invoke(operation, sheet=name, path=str(file), **more))
                    if not result.succeeded:
                        lane.check(False, "%s%s: %s" % (again, name, operation), result.message)
                pictures = [G2["pdf_picture"](file) for file in files]
                masks = [G2["ink"](p) for p in pictures]
                G2["overlay"](*masks, live.folder / ("%s%s-overlay.png" % (again[:5], name)))
                same, there, belongs, detail = G2["compare"](*masks)
                lane.check(same and there > 0.97 and belongs > 0.97, "%s%s: print shows what the window shows"
                           % (again, name), detail)
            if not again:
                doc.save()
        finally:
            FoamApp.closeDocument(doc.Name)

    for again in ("", "again: "):
        L.on_gui(lambda again=again: look(again), timeout=300)


L.run(scenario, "bug4897_older_drawing_gui_check", timeout=600)
