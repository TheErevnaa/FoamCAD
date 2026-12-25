# SPDX-License-Identifier: LGPL-2.1-or-later
"""Live GUI, BUG-5089: shapes hidden in a new document stay hidden; a file with every shape hidden is still shown.

D-06 shows the shapes of a file that was saved without a window and so has none of them visible. The same ran 300 ms
after a new document was made, and showed what a client or a script had just hidden there. Rows: new documents (over
MCP and by a script), then the file by every route: MCP document_open, a script, the recent files list, and read under
no name of its own, which is how the recovery of a document that was never saved leaves it. A file saved from the
window with everything hidden keeps that.
Run: Distribution/gui_evidence.py --script Test/bug5089_new_document_hidden_gui_check.py --json <out>
"""
import os
import sys
import time
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402
import FoamApp as App  # noqa: E402

SETTLE = 1.5  # seconds: well past the 300 ms


def scenario(live, lane):
    def boxes(doc):
        for index in range(2):
            box = doc.addObject("Part::Box", "Box%d" % index)
            box.Placement.Base = App.Vector(30 * index, 0, 0)
            box.Visibility = False
        doc.recompute()
        return doc.Name

    def visible(name):
        return [o.Name for o in App.getDocument(name).Objects if o.isDerivedFrom("Part::Feature") and o.Visibility]

    def after(name, wanted, label):
        time.sleep(SETTLE)
        got = L.on_gui(lambda: visible(name))
        lane.check(got == wanted, label, got)
        L.on_gui(lambda: App.closeDocument(name))

    both = ["Box0", "Box1"]
    made, err = live.c.tool("document_create", name="FromClient", pid=os.getpid())
    if err:
        raise RuntimeError("fixture: %s" % made)
    after(L.on_gui(lambda: boxes(App.getDocument(made["document"]))), [],
          "a new document of an MCP client: what was hidden stays hidden")
    after(L.on_gui(lambda: boxes(App.newDocument("FromScript"))), [],
          "a new document of a script: what was hidden stays hidden")

    whole, bare = live.folder / "window.FCStd", live.folder / "bare.FCStd"

    def write():
        name = boxes(App.newDocument("Writer"))
        App.getDocument(name).saveCopy(str(whole))
        App.closeDocument(name)
    L.on_gui(write)
    with zipfile.ZipFile(whole) as source, zipfile.ZipFile(bare, "w", zipfile.ZIP_DEFLATED) as target:
        for entry in source.namelist():  # as a save without a window writes it: no view state
            if entry != "GuiDocument.xml":
                target.writestr(entry, source.read(entry))

    opened, err = live.c.tool("document_open", path=str(bare), pid=os.getpid())
    if err:
        raise RuntimeError("fixture: %s" % opened)
    after(opened["document"], both, "a file opened over MCP: its hidden shapes are shown")
    after(L.on_gui(lambda: App.openDocument(str(bare)).Name), both, "a file opened by a script: shown")

    def recent():
        from Gui.open_router import open_paths
        open_paths([str(bare)])  # what a click in the list does
    L.on_gui(recent)
    name = None
    for _wait in range(50):
        name = L.on_gui(lambda: next((n for n, d in App.listDocuments().items()
                                      if d.FileName and os.path.samefile(d.FileName, bare)), None))
        if name:
            break
        time.sleep(0.1)
    if lane.check(name, "a file opened from the recent list: it opens"):
        after(name, both, "a file opened from the recent list: shown")

    def recovered():
        doc = App.newDocument("Recovered")
        doc.load(str(bare))
        doc.FileName = ""
        return doc.Name
    after(L.on_gui(recovered), both, "read under no name of its own, as a recovery leaves it: shown")
    after(L.on_gui(lambda: App.openDocument(str(whole)).Name), [],
          "a file saved from the window with everything hidden: it stays so")


L.run(scenario, "bug5089_new_document_hidden_gui_check")
