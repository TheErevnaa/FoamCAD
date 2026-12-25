# SPDX-License-Identifier: LGPL-2.1-or-later
"""F-1-13: a sample opens as a model that was never saved, so Save asks for a place and leaves the sample as it is.

    python Distribution/gui_evidence.py --script Test/p38_sample_copy_gui_check.py

The window is told that a folder of the check is the examples folder, so Save never meets an installed sample; the cards
of the native Start view and the command line open the installed ones, and those are only looked at. Control: the same
file in another folder keeps its name.
"""
import hashlib
import shutil
import sys
import uuid
from pathlib import Path

import FoamApp

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p38_windows  # noqa: E402
import two_tabs  # noqa: E402

TIMEOUT_S = 900
BASE = "import sys; sys.path.insert(0, %r)" % str(Path(__file__).resolve().parent) + """
import os, time
import FoamApp, FoamGui
from PySide6 import QtCore, QtGui, QtTest, QtWidgets
from Gui import onboarding
import _qt_live  # noqa: E402
if @:
    onboarding.examples_dir = lambda: @
FoamApp.ParamGet('User parameter:BaseApp/Preferences/Dialog').SetBool('DontUseNativeDialog', True)
def settle(seconds=1.5):
    end = time.time() + seconds
    while time.time() < end:
        QtWidgets.QApplication.processEvents()
        time.sleep(0.01)
def look(doc):
    settle()
    gui = FoamGui.getDocument(doc.Name)
    out.update(file=doc.FileName, label=doc.Label, objects=sorted(o.Name for o in doc.Objects), changed=gui.Modified,
               shown=sorted(o.Name for o in doc.Objects if o.ViewObject.Visibility),
               camera=[round(x, 1) for x in gui.ActiveView.getCameraNode().position.getValue().getValue()])
"""
OPEN = BASE + """
path, way = %r, %r
before = set(FoamApp.listDocuments())
if way == 'sample':
    onboarding.open_sample(path)
elif way == 'python':
    FoamApp.openDocument(path)
elif way == 'open':  # recent files, the command line
    FoamGui.open(path)
elif way == 'drop':
    data = QtCore.QMimeData()
    data.setUrls([QtCore.QUrl.fromLocalFile(path)])
    window = FoamGui.getMainWindow()
    QtWidgets.QApplication.sendEvent(window, QtGui.QDragEnterEvent(  # Qt gives a drop to the window that was entered
        QtCore.QPoint(5, 5), QtCore.Qt.CopyAction, data, QtCore.Qt.LeftButton, QtCore.Qt.NoModifier))
    QtWidgets.QApplication.sendEvent(window, QtGui.QDropEvent(QtCore.QPointF(5, 5), QtCore.Qt.CopyAction, data,
                                                              QtCore.Qt.LeftButton, QtCore.Qt.NoModifier))
else:
    def choose():
        box = QtWidgets.QApplication.activeModalWidget()
        if isinstance(box, QtWidgets.QFileDialog) and not box.property('answered'):
            box.setProperty('answered', True)
            box.findChild(QtWidgets.QLineEdit, 'fileNameEdit').setText(path)
            QtCore.QMetaObject.invokeMethod(box, 'accept')
        elif box is not None:
            box.reject()
    chooser = QtCore.QTimer()
    chooser.timeout.connect(choose)
    chooser.start(500)
    FoamGui.runCommand('Std_Open')
    settle(2)
    chooser.stop()
end = time.time() + 60
while time.time() < end and not set(FoamApp.listDocuments()) - before:
    settle(0.2)
settle(2)
new = [n for n in FoamApp.listDocuments() if n not in before]
out['opened'] = len(new)
if new:
    look(FoamApp.getDocument(new[0]))
recent = FoamApp.ParamGet('User parameter:BaseApp/Preferences/RecentFiles')
out['recent'] = os.path.basename(path) in [os.path.basename(recent.GetString(n)) for n in recent.GetStrings()]
"""
LINKED = BASE + """
sample, model = %r, %r
part = FoamApp.openDocument(sample)
doc = FoamApp.newDocument('Uses')
link = doc.addObject('App::Link', 'Link')
doc.saveAs(model)
link.setLink(part.getObject('Body') or part.Objects[0])
doc.save()
for name in list(FoamApp.listDocuments()):
    FoamApp.closeDocument(name)
FoamGui.open(model)
settle(4)
out['files'] = sorted(os.path.basename(d.FileName) for d in FoamApp.listDocuments().values())
out['linked'] = all(o.LinkedObject is not None for d in FoamApp.listDocuments().values() for o in d.Objects
                    if o.TypeId == 'App::Link')
"""
CLOSE = BASE + "for name in list(FoamApp.listDocuments()):\n    FoamApp.closeDocument(name)\n"
SAVE = BASE + """
asked = []
def answer():
    box = QtWidgets.QApplication.activeModalWidget()
    if isinstance(box, QtWidgets.QFileDialog):
        asked.append(box.selectedFiles())
    if box is not None:
        box.reject()
timer = QtCore.QTimer()
timer.timeout.connect(answer)
timer.start(500)
FoamGui.runCommand('Std_Save')
settle(3)
timer.stop()
out['asked'] = asked
"""
CHANGE = BASE + """
from Gui import autosave
doc = onboarding.open_sample(%r)
settle()
out['file'] = doc.FileName
doc.Objects[0].Label = 'changed by the check'
doc.recompute()
store = autosave.recovery_store()
store.checkpoint(doc, reason='autosave')
store.flush(60)
"""
RECOVER = BASE + """
from Gui import autosave
store = autosave.recovery_store()
out['copies'] = []
for record in store.pending().records:
    doc = FoamApp.openDocument(str(store.verify(record)), True)
    if doc.Objects and doc.Objects[0].Label == 'changed by the check':
        out['copies'].append(sorted(o.Name for o in doc.Objects))
    FoamApp.closeDocument(doc.Name)
"""
CARD = BASE + """
view = FoamGui.getMainWindow().findChild(QtWidgets.QWidget, 'StartView')
if view is None:
    FoamGui.runCommand('Start_Start')
    settle(2)
    view = FoamGui.getMainWindow().findChild(QtWidgets.QWidget, 'StartView')
folder = os.path.normcase(os.path.normpath(onboarding.examples_dir()))
for cards in view.findChildren(QtWidgets.QListView):
    for row in range(_qt_live.view_model(cards).rowCount()):
        index = _qt_live.view_model(cards).index(row, 0)
        path = str(index.data(0x100 + 10))
        if path.endswith('PartDesignExample.FCStd') and os.path.normcase(os.path.normpath(path)).startswith(folder):
            before = set(FoamApp.listDocuments())
            cards.clicked.emit(index)
            settle(2)
            new = [n for n in FoamApp.listDocuments() if n not in before]
            out['opened'] = len(new)
            if new:
                look(FoamApp.getDocument(new[0]))
"""
COMMAND_LINE = BASE + """
end = time.time() + 40
while time.time() < end and not any(d.Label == 'PartDesignExample' for d in FoamApp.listDocuments().values()):
    settle(0.5)
settle(2)
out['docs'] = [[d.Label, d.FileName] for d in FoamApp.listDocuments().values() if not d.isAutoCreated()]
"""
SESSIONS = """
from Gui import agent_session
end = time.time() + 30
while time.time() < end and not agent_session._LIVE:
    settle(0.5)
settle(2)
out['docs'] = [[d.Label, d.FileName] for d in FoamApp.listDocuments().values() if not d.isAutoCreated()]
out['sessions'] = {FoamApp.getDocument(n).Label: live.session_id for n, live in agent_session._LIVE.items()}
"""
EXAMPLES = Path(FoamApp.getResourceDir()) / "examples"


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


with p38_windows.Windows("P38 SAMPLE COPY", 700) as w:
    a = w.start("a")
    samples, own = w.work / "installed" / "examples", w.work / "own"
    samples.mkdir(parents=True)
    own.mkdir()
    HERE = BASE.replace("@", repr(str(samples)))
    INSTALLED = BASE.replace("@", "''")

    def ask(tab, code, base=HERE):
        return w.ask(tab, code.replace(BASE, base))

    for name in ("PartDesignExample", "AssemblyExample"):
        path = samples / (name + ".FCStd")
        for folder in (samples, own):
            shutil.copyfile(EXAMPLES / path.name, folder / path.name)
        before = digest(path)
        opened = ask(a, OPEN % (str(own / path.name), "open"))
        w.check(opened.get("file") and opened.get("objects"), "control: %s in another folder keeps its name" % name)
        ask(a, CLOSE)
        for way in ("sample", "python", "open", "drop", "dialog") if name == "PartDesignExample" else ("sample", "open"):
            said = ask(a, OPEN % (str(path), way))
            w.check((said.get("opened"), said.get("file"), said.get("label"), said.get("changed")) == (1, "", name, False),
                    "%s, %s: a copy without a file, with the sample's name, unchanged (%s)"
                    % (name, way, [said.get(k) for k in ("opened", "file", "label", "changed")]))
            w.check(all(said.get(k) == opened.get(k) for k in ("objects", "shown", "camera")),
                    "it looks as the opened file does (%s)" % [said.get("camera"), opened.get("camera")])
            if way in ("open", "drop", "dialog"):
                w.check(said.get("recent"), "the recent files name it")
            asked = ask(a, SAVE).get("asked", [])
            w.check(len(asked) == 1 and name in str(asked), "Save asks for a place and proposes the name (%s)" % asked)
            w.check(digest(path) == before, "the sample file is as it was")
            ask(a, CLOSE)
    for name, source in (("Mine", "PartDesignExample"), ("EngineBlock", "PartDesignExample")):
        shutil.copyfile(EXAMPLES / (source + ".FCStd"), samples / (name + ".FCStd"))
        said = ask(a, OPEN % (str(samples / (name + ".FCStd")), "open"))
        w.check(Path(said.get("file") or "").name == name + ".FCStd",
                "control: a model that the user saved in the examples folder as %s keeps its file (%r)"
                % (name, said.get("file")))
        ask(a, CLOSE)
    linked = ask(a, LINKED % (str(samples / "PartDesignExample.FCStd"), str(own / "Uses.foamcad")))
    w.check(linked.get("files") == ["PartDesignExample.FCStd", "Uses.foamcad"] and linked.get("linked"),
            "control: a sample that a model of the user links keeps its file (%s)" % linked)
    ask(a, CLOSE)
    shipped = EXAMPLES / "PartDesignExample.FCStd"
    before = digest(shipped)
    said = ask(a, CARD, INSTALLED)
    w.check(said.get("opened") == 1 and said.get("file") == "",
            "a card of the native Start view opens a copy too (%s)" % [said.get("opened"), said.get("file")])
    ask(a, CLOSE)
    said = ask(a, CHANGE % str(samples / "PartDesignExample.FCStd"))
    w.check(said.get("file") == "", "fixture: the changed model is a sample's copy (%r)" % said.get("file"))
    whole = ask(a, OPEN % (str(own / "PartDesignExample.FCStd"), "open")).get("objects")
    w.crash(a)
    b = w.start("b")
    copies = ask(b, RECOVER).get("copies", [])
    w.check(copies and all(found == whole for found in copies),
            "the recovery copy of a changed sample has all its objects (%s of %d)" % ([len(c) for c in copies], len(whole)))
    c = two_tabs.Tab(w.work, "c", [str(shipped)], settle=p38_windows.settle,
                     env={"FOAMCAD_DISABLE_RECOVERY_PROMPT": "1"})
    w.tabs.append(c)
    w.check(c.ready(), "window c starts with a sample on its command line")
    said = ask(c, COMMAND_LINE, INSTALLED)
    w.check(said.get("docs") == [["PartDesignExample", ""]], "it is a copy without a file (%s)" % said.get("docs"))
    asked = ask(c, SAVE, INSTALLED).get("asked", [])
    w.check(asked and asked[0] and Path(asked[0][0]).parent.resolve() != EXAMPLES.resolve(),
            "Save does not propose the folder of the installed samples (%s)" % asked)
    session = str(uuid.uuid4())
    d = two_tabs.Tab(w.work, "d", [str(shipped)], settle=p38_windows.settle,
                     env={"FOAMCAD_DISABLE_RECOVERY_PROMPT": "1", "FOAMCAD_AGENT_SESSION": session})
    w.tabs.append(d)
    w.check(d.ready(), "window d starts with a sample and a requested agent session")
    said = ask(d, COMMAND_LINE + SESSIONS, INSTALLED)
    w.check(said.get("docs") == [["PartDesignExample", ""]] and said.get("sessions") == {"PartDesignExample": session},
            "the session is on the one copy (%s, %s)" % (said.get("docs"), said.get("sessions")))
    w.check(digest(shipped) == before, "the installed sample is as it was")
