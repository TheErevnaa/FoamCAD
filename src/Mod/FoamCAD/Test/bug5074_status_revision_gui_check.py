# SPDX-License-Identifier: LGPL-2.1-or-later
"""Live GUI, BUG-5074: the revision session_status gives out holds until somebody edits the model.

300 ms after a file was opened the window shows the shapes of one that has them all hidden. That was recorded as an edit
made outside the session, so a client that had asked for the revision before it was refused once as stale. Here a
client asks, the window does what it still has to do by itself, and the call with that revision goes through. The other
side: an edit made after the client asked, also one made while the window still has that to do, is refused as before,
nothing is changed, and the call works once the client has asked again.
Run: Distribution/gui_evidence.py --script Test/bug5074_status_revision_gui_check.py --json <out>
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
    count = [0]

    def told(name):
        """The revision a client is given now (GUI thread, so nothing comes between an edit and the question)."""
        from Gui import agent_session
        return agent_session._LIVE[name].service.status()["revision"]

    def attach(made, err):
        if err:
            raise RuntimeError("fixture: %s" % made)
        live.c.tool("session_attach", session_id=made["session_id"])
        return made["document"]

    def new():
        count[0] += 1
        return attach(*live.c.tool("document_create", name="Rev%d" % count[0], pid=os.getpid()))

    def call(name, revision):
        """CAD.ASSEMBLY.CREATE with *revision*: (went through, refused as stale, assemblies now)."""
        reply, _err = live.c.tool("session_execute", operation_id="CAD.ASSEMBLY.CREATE", expected_revision=revision,
                                  params=live._encode({"name": "Asm"}))
        made = L.on_gui(lambda: sum(o.TypeId == "Assembly::AssemblyObject" for o in App.getDocument(name).Objects))
        return str(reply.get("status")).upper() == "COMMITTED", "STALE_REVISION" in str(reply), made

    def visible(name):
        return [o.Name for o in App.getDocument(name).Objects if o.isDerivedFrom("Part::Feature") and o.Visibility]

    def shown(name):
        return L.on_gui(lambda: visible(name))

    def close(name):
        live.c.tool("session_detach")
        L.on_gui(lambda: App.closeDocument(name))

    def boxes(name, number=2, visible=False):
        doc = App.getDocument(name)
        for index in range(number):
            box = doc.addObject("Part::Box", "Box%d" % index)
            box.Placement.Base = App.Vector(30 * index, 0, 0)
            box.Visibility = visible
        doc.recompute()
        return doc

    # ---- the window shows the hidden shapes of a file by itself after the client asked
    path = live.folder / "hidden.FCStd"
    bare = live.folder / "bare.FCStd"

    def write():
        doc = boxes(App.newDocument("Writer").Name)
        doc.saveCopy(str(path))
        App.closeDocument(doc.Name)
    L.on_gui(write)
    with zipfile.ZipFile(path) as source, zipfile.ZipFile(bare, "w", zipfile.ZIP_DEFLATED) as target:
        for entry in source.namelist():  # as a save without a window writes it: no view state
            if entry != "GuiDocument.xml":
                target.writestr(entry, source.read(entry))

    def hidden(edit=None):
        """(document, revision told with every shape still hidden), with *edit* made in the same turn."""
        for _try in range(5):  # the client has to ask before the 300 ms are over
            name = attach(*live.c.tool("document_open", path=str(bare), pid=os.getpid()))
            revision, seen = L.on_gui(lambda n=name: (told(n), visible(n), edit and edit(App.getDocument(n)))[:2])
            if not seen:
                return name, revision
            close(name)
        raise RuntimeError("fixture: the shapes were shown before the client could ask")

    name, revision = hidden()
    time.sleep(SETTLE)
    lane.check(shown(name) == ["Box0", "Box1"], "opened file: its hidden shapes are shown", shown(name))
    now = L.on_gui(lambda: told(name))
    lane.check(now == revision, "opened file: the revision told before is still the one", (revision, now))
    result = call(name, revision)
    lane.check(result == (True, False, 1), "opened file: the first call with it goes through", result)
    close(name)

    name = new()
    revision = L.on_gui(lambda: (boxes(name), told(name))[1])
    time.sleep(SETTLE)
    result = call(name, revision)
    lane.check(result == (True, False, 1), "new document with hidden shapes: the first call goes through", result)
    close(name)

    # ---- an edit made after the client asked is still refused
    def refused(label, name, revision, edit):
        L.on_gui(lambda: edit(App.getDocument(name)))
        time.sleep(SETTLE)
        result = call(name, revision)
        lane.check(result == (False, True, 0), "%s: refused as stale, nothing made" % label, result)
        result = call(name, live.revision())
        lane.check(result == (True, False, 1), "%s: goes through once asked again" % label, result)
        close(name)

    def longer(doc):
        doc.Box0.Length = 25
        doc.recompute()

    name, revision = hidden(longer)
    refused("a size changed before the shapes were shown", name, revision, lambda doc: None)

    def settled():
        name = new()
        L.on_gui(lambda: boxes(name, visible=True))
        time.sleep(SETTLE)
        return name, live.revision()

    def step(doc):
        doc.openTransaction("Longer")
        longer(doc)
        doc.commitTransaction()

    refused("a size changed", *settled(), longer)
    refused("a size changed as one undo step", *settled(), step)
    refused("an object deleted", *settled(), lambda doc: doc.removeObject("Box1"))
    refused("a shape hidden by hand", *settled(), lambda doc: setattr(doc.Box0, "Visibility", False))
    name, _revision = settled()
    L.on_gui(lambda: step(App.getDocument(name)))
    refused("an undo", name, live.revision(), lambda doc: doc.undo())

    # ---- what else the window still does after an edit does not move the revision either
    def holds(label, name, edit):
        revision = L.on_gui(lambda: (edit(App.getDocument(name)), told(name))[1])
        time.sleep(SETTLE)
        now = L.on_gui(lambda: told(name))
        lane.check(now == revision, "asked right after %s: the revision holds" % label, (revision, now))
        return name

    name = settled()[0]
    holds("a step", name, step)
    holds("its undo", name, lambda doc: doc.undo())
    holds("its redo", name, lambda doc: doc.redo())

    def many(doc):
        doc.openTransaction("Many")
        for index in range(250):
            doc.addObject("Part::Box", "Many%d" % index)
        doc.recompute()
        doc.commitTransaction()
    holds("a step of 250 objects", name, many)

    def cut(doc):
        made = doc.addObject("Part::Cut", "Cut")
        made.Base, made.Tool = doc.Box0, doc.Box1
        folder = doc.addObject("App::DocumentObjectGroup", "Folder")
        folder.addObject(made)
        doc.recompute()
        made.Visibility = doc.Box0.Visibility = doc.Box1.Visibility = folder.Visibility = False
    L.on_gui(lambda: cut(App.getDocument(name)))
    time.sleep(SETTLE)

    def folder_shown(doc):
        doc.Folder.Visibility = True
        for one in (doc.Cut, doc.Box0, doc.Box1):
            one.Visibility = True
    holds("a folder with a cut was shown", name, folder_shown)
    close(name)


L.run(scenario, "bug5074_status_revision_gui_check")
