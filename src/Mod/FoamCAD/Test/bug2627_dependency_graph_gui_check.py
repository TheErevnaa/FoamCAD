# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2627 live check: the Dependency Graph view no longer waits for Graphviz on the GUI thread.

Run: python Distribution/gui_evidence.py --script Test/bug2627_dependency_graph_gui_check.py

The stock graph view ran `unflatten` and `dot` with waitForFinished on the GUI thread: about 0.4 s per graph, and 9-16 s
on the first run of a session (b8 sweep). GraphvizView now writes their input and reads their output when each
process has finished. Checks, three times (a fresh view each time): the GUI turns from the command until the graph is
drawn stay under 500 ms; the drawn graph is the same as `dot` makes from the same text with the same arguments
(the SVG item's size equals that SVG's own size).

Then a hung `dot` (a stand-in that sleeps past the 30 s limit, set as the Graphviz path): the view still gives up after
30 s with the stock "Graphviz failed to create an image file" message, as waitForFinished's timeout did, and no GUI
turn in the wait is over 500 ms. The stand-in is setuptools' script launcher run as dot.exe beside a dot-script.py.
"""
import os
import shutil
import subprocess
import sys
import tempfile
import time

BAR_MS = 500.0
RUNS = 3
DOT_ARGS = ["-Granksep=2", "-Goutputorder=edgesfirst", "-Gsplines=ortho", "-Tsvg"]
TIMEOUT_S = 30.0       # GraphvizView's limit per process (QProcess::waitForFinished's default, before BUG-2627)
HUNG_DOT_S = 40.0      # the stand-in sleeps past it, then exits on its own (only its launcher is killed)
SVG_ITEM_TYPE = 13     # QGraphicsSvgItem::Type


def main():
    import FoamApp as App
    import FoamGui as Gui
    from PySide6 import QtCore, QtSvg, QtWidgets

    results = []

    def check(label, ok, detail=""):
        print("[%s] %s %s" % ("PASS" if ok else "FAIL", label, detail), flush=True)
        results.append(ok)

    app = QtWidgets.QApplication.instance()
    beats = []
    heart = QtCore.QTimer()
    heart.setInterval(10)
    heart.timeout.connect(lambda: beats.append(time.perf_counter()))
    heart.start()

    def pump(seconds, until=None):
        end = time.perf_counter() + seconds
        while time.perf_counter() < end:
            app.processEvents()
            if until is not None and until():
                return True
            time.sleep(0.005)
        return False

    folder = App.ParamGet("User parameter:BaseApp/Preferences/Paths").GetString("Graphviz", "")
    dot = os.path.join(folder, "dot") if folder else shutil.which("dot")
    unflatten = os.path.join(folder, "unflatten") if folder else shutil.which("unflatten")
    if not dot or not unflatten:
        print("[SKIP] Graphviz dot/unflatten not found", flush=True)
        heart.stop()
        return

    doc = App.newDocument("Bug2627")
    box = doc.addObject("Part::Box", "Box")
    cyl = doc.addObject("Part::Cylinder", "Cylinder")
    cut = doc.addObject("Part::Cut", "Cut")
    cut.Base, cut.Tool = box, cyl
    doc.recompute()
    pump(0.5)

    flat = subprocess.run([unflatten, "-c2 -l2"], input=doc.DependencyGraph.encode("utf-8"), capture_output=True,
                          check=False).stdout
    if not App.ParamGet("User parameter:BaseApp/Preferences/DependencyGraph").GetBool("Unflatten", True):
        flat = doc.DependencyGraph.encode("utf-8")
    svg = subprocess.run([dot] + DOT_ARGS, input=flat, capture_output=True, check=False).stdout
    want = QtSvg.QSvgRenderer(QtCore.QByteArray(svg)).defaultSize()
    check("dot draws the reference graph", want.width() > 0 and want.height() > 0,
          "%dx%d" % (want.width(), want.height()))

    window = Gui.getMainWindow()

    def graph_items():
        # PySide wraps the view's C++-made SVG item as a plain QGraphicsItem, so isinstance never matched it (b9:
        # "graph is drawn" failed at the 30 s wait while the graph was on screen after ~2 s); its type() is exact
        return [item for view in window.findChildren(QtWidgets.QGraphicsView) if view.scene() is not None
                for item in view.scene().items() if item.type() == SVG_ITEM_TYPE]

    for run in range(1, RUNS + 1):
        before = graph_items()  # kept alive: a freed wrapper's id() can be reused by a new item
        drawn = []

        def done():
            drawn[:] = [item for item in graph_items() if not any(item is old for old in before)
                        and not item.boundingRect().isEmpty()]
            return bool(drawn)

        pump(0.3)
        start = len(beats)
        t0 = time.perf_counter()
        Gui.runCommand("Std_DependencyGraph")
        t1 = time.perf_counter()
        finished = pump(30.0, done)
        t2 = time.perf_counter()
        pump(0.3)
        ticks = [t0] + beats[start:] + [time.perf_counter()]
        longest = max(b - a for a, b in zip(ticks, ticks[1:])) * 1000.0
        check("run %d: the graph is drawn" % run, finished, "after %.2f s" % (t2 - t0))
        check("run %d: no GUI turn over %.0f ms from the command to the drawn graph" % (run, BAR_MS),
              longest <= BAR_MS, "longest %.1f ms (command call %.1f ms)" % (longest, (t1 - t0) * 1000.0))
        if drawn:
            size = drawn[0].boundingRect().size().toSize()
            check("run %d: the drawn graph is dot's graph of the same text" % run, size == want,
                  "%dx%d vs %dx%d" % (size.width(), size.height(), want.width(), want.height()))
        sub = window.findChild(QtWidgets.QMdiArea)
        active = sub.activeSubWindow() if sub is not None else None
        if active is not None:
            active.close()
        pump(0.5)

    hung_dot(App, Gui, QtCore, QtWidgets, window, graph_items, pump, beats, check)

    App.closeDocument(doc.Name)
    heart.stop()
    assert all(results), "BUG-2627 dependency graph check failed"


def fake_dot_folder():
    """A folder with a dot.exe that reads its input, ignores its arguments and sleeps `HUNG_DOT_S` seconds."""
    import setuptools  # noqa: PLC0415

    launcher = os.path.join(os.path.dirname(setuptools.__file__), "cli-64.exe")
    python = os.path.join(sys.prefix, "python.exe")
    if not (os.path.isfile(launcher) and os.path.isfile(python)):
        return None, "no launcher (%s) or python (%s)" % (launcher, python)
    folder = tempfile.mkdtemp(prefix="foamcad-bug2627-dot-")
    shutil.copyfile(launcher, os.path.join(folder, "dot.exe"))
    with open(os.path.join(folder, "dot-script.py"), "w", encoding="utf-8") as script:
        script.write("#!%s\nimport sys, time\nsys.stdin.read()\ntime.sleep(%s)\n" % (python, HUNG_DOT_S))
    return folder, ""


def hung_dot(App, Gui, QtCore, QtWidgets, window, graph_items, pump, beats, check):
    """The 30 s limit with a dot that never answers: the stock error message, and the GUI kept responsive."""
    folder, why = fake_dot_folder()
    check("hung dot: a stand-in dot.exe is made", folder is not None, why or folder)
    if folder is None:
        return
    paths = App.ParamGet("User parameter:BaseApp/Preferences/Paths")
    saved = paths.GetString("Graphviz", "")
    boxes = []

    def answer():  # the warning is modal: it runs its own loop inside the turn that delivers dot's end
        box = QtWidgets.QApplication.activeModalWidget()
        if isinstance(box, QtWidgets.QMessageBox) and box.isVisible():
            boxes.append((box.windowTitle(), box.text(), time.perf_counter()))
            box.done(QtWidgets.QMessageBox.Ok)

    closer = QtCore.QTimer()
    closer.setInterval(100)
    closer.timeout.connect(answer)
    closer.start()
    try:
        paths.SetString("Graphviz", folder)
        before = graph_items()
        pump(0.3)
        start = len(beats)
        t0 = time.perf_counter()
        Gui.runCommand("Std_DependencyGraph")
        pump(TIMEOUT_S + 15.0, lambda: bool(boxes))
        pump(0.5)
        ticks = [t0] + beats[start:] + [time.perf_counter()]
        longest = max(b - a for a, b in zip(ticks, ticks[1:])) * 1000.0
        title, text, at = boxes[0] if boxes else ("", "", time.perf_counter())
        check("hung dot: the stock error is shown", title == "Graphviz failed"
              and text == "Graphviz failed to create an image file", "%r %r" % (title, text))
        check("hung dot: it comes after the %.0f s limit, not before" % TIMEOUT_S,
              bool(boxes) and TIMEOUT_S - 0.5 <= at - t0 <= TIMEOUT_S + 10.0, "after %.1f s" % (at - t0))
        check("hung dot: no GUI turn over %.0f ms while it waits" % BAR_MS, longest <= BAR_MS,
              "longest %.1f ms" % longest)
        drawn = [item for item in graph_items() if not any(item is old for old in before)
                 and not item.boundingRect().isEmpty()]
        check("hung dot: no graph is drawn", not drawn, "%d drawn" % len(drawn))
    finally:
        paths.SetString("Graphviz", saved)
        closer.stop()
        sub = window.findChild(QtWidgets.QMdiArea)
        active = sub.activeSubWindow() if sub is not None else None
        if active is not None:
            active.close()
        pump(0.5)
        shutil.rmtree(folder, ignore_errors=True)  # dot.exe may still be held by its sleeping script: best effort


if __name__ in ("__main__", "bug2627_dependency_graph_gui_check"):
    main()
