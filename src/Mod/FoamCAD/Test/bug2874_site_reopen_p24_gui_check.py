# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W1-F, BUG-2874 (Low): no traceback when a document with a Site is undone, redone or reopened (live).

Baseline fault (PLAN-023 L6-011): after a Site is made, undo/redo and a save + reopen print the stock
``ArchSite.py`` ``restoreConstraints`` AttributeError traceback ('int' object has no attribute 'restoreConstraints');
the model itself reopens equal.

The Site is made through the Site tool (Done in its panel); undo is Ctrl+Z through ``input_keys`` and redo the
ribbon's Redo button through ``input_pointer``; the save and the reopen go over MCP (``document_save`` /
``document_open``). Every Python traceback the window prints meanwhile (``sys.stderr`` and ``sys.excepthook``,
which a Qt timer callback goes through) is collected on the GUI thread.

Run: python <gui_slot.py> <token> --runtime <letter> --script Test/bug2874_site_reopen_p24_gui_check.py --json <path>
"""
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402

import FoamApp as App  # noqa: E402

CAUGHT = []


class _Tee:
    def __init__(self, stream):
        self.stream = stream

    def write(self, text):
        CAUGHT.append(str(text))
        return self.stream.write(text)

    def __getattr__(self, name):
        return getattr(self.stream, name)


def _install():
    hook = sys.excepthook

    def excepthook(kind, value, tb):
        import traceback
        CAUGHT.append("".join(traceback.format_exception(kind, value, tb)))
        hook(kind, value, tb)
    sys.excepthook = excepthook
    sys.stderr = _Tee(sys.stderr)
    return hook


def _report():
    """The Report view's text: an exception FoamCAD reports from C++ (a recompute, a view provider's onChanged)
    reaches it through the console, not through ``sys.stderr``."""
    import FoamGui
    from PySide6 import QtWidgets
    view = FoamGui.getMainWindow().findChild(QtWidgets.QTextEdit, "Report view")
    return view.toPlainText() if view is not None else ""


REPORT = {"mark": 0}


def _tracebacks():
    report = L.on_gui(_report)
    text = "".join(CAUGHT) + "\n" + report[REPORT["mark"]:]
    return [block for block in text.split("Traceback (most recent call last):")[1:]]


def _clear():
    CAUGHT.clear()
    REPORT["mark"] = len(L.on_gui(_report))


def settle(seconds=2.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        L.on_gui(lambda: None)
        time.sleep(0.1)


def scenario(live, lane):
    hook = L.on_gui(_install)
    _clear()
    try:
        run_scenario(live, lane)
    finally:
        def restore():
            sys.excepthook = hook
            if isinstance(sys.stderr, _Tee):
                sys.stderr = sys.stderr.stream
        L.on_gui(restore)


def run_scenario(live, lane):
    live.open_tool("FoamCAD_BimSite")
    lane.check(live.panel().get("fields"), "the Site tool opens its panel")
    undo0 = live.undo() or 0
    live.commit("Done", wait_ms=1000)
    end = time.monotonic() + 60
    while (live.undo() or 0) < undo0 + 1 and time.monotonic() < end:  # the commit runs in a worker; Esc cancels it
        time.sleep(0.5)
    live.esc_to_idle()
    sites = live.gui(lambda doc: [o.Name for o in doc.Objects if getattr(o, "IfcType", "") == "Site"])
    if not lane.check(len(sites) == 1, "Done makes one Site", sites):
        return
    settle()
    lane.check(not _tracebacks(), "no traceback after the Site is made", _tracebacks()[:1])

    def until(want, seconds=10.0):  # (sites, redo count, seconds waited) once want(sites, redo) or the time is up
        start = time.monotonic()
        while True:
            got = live.gui(lambda doc: ([o.Name for o in doc.Objects if getattr(o, "IfcType", "") == "Site"],
                                        doc.RedoCount))
            if want(*got) or time.monotonic() - start > seconds:
                return got + (round(time.monotonic() - start, 1),)
            time.sleep(0.2)

    _clear()
    live.keys("Ctrl+Z", target="view", wait_ms=300)
    gone = until(lambda names, redo: not names and redo >= 1)
    # redo through the ribbon's Redo button: Ctrl+Y through input_keys often does not redo, for a plain box too
    # (proposed row P24-W1F-006, see BUG-2955)
    live.open_tool("Std_Redo", wait_ms=300)
    back = until(lambda names, redo: names == sites)
    settle()
    lane.note("after Ctrl+Z (sites, redo, s): %s; after Redo: %s" % (gone, back))
    lane.check(not gone[0] and back[0] == sites, "Ctrl+Z removes the Site and the Redo button brings it back",
               "%s / %s" % (gone, back))
    lane.check(not _tracebacks(), "no traceback after undo and redo of the Site", _tracebacks()[:1])

    _clear()
    saved = str(live.folder / "site.FCStd")
    v, err = live.c.tool("document_save", path=saved)
    lane.check(not err, "document_save", v if err else "")
    name = live.made["document"]
    live.c.tool("session_detach")
    L.on_gui(lambda: App.closeDocument(name) if name in App.listDocuments() else None)
    opened, err = live.c.tool("document_open", path=saved, pid=os.getpid())
    if not lane.check(not err, "document_open of the saved document", opened if err else ""):
        return
    settle(3.0)
    blocks = _tracebacks()
    lane.check(not blocks, "no traceback when the document with a Site reopens",
               blocks[0][-400:] if blocks else "")

    def reopened(doc_name=opened.get("document")):
        doc = App.getDocument(doc_name) if doc_name else App.ActiveDocument
        doc.recompute()
        site = [o for o in doc.Objects if getattr(o, "IfcType", "") == "Site"]
        proxy = getattr(site[0].ViewObject, "Proxy", None) if site and site[0].ViewObject else None
        return doc.Name, len(site), type(proxy).__name__, [o.Name for o in doc.Objects if "Invalid" in o.State]
    doc_name, count, proxy, bad = L.on_gui(reopened)
    lane.check(count == 1 and not bad, "the reopened document has its Site and recomputes clean",
               "sites %d, invalid %s" % (count, bad))
    lane.note("reopened Site view provider proxy: %s" % proxy)
    L.on_gui(lambda: App.closeDocument(doc_name) if doc_name in App.listDocuments() else None)


L.run(scenario, "bug2874_site_reopen_p24_gui_check")
