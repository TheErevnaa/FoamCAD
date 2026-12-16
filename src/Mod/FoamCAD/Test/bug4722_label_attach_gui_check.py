# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4722 (live GUI): an object whose Python view provider has ``attach`` frees its name when deleted.

ViewProviderFeaturePythonImp::attach calls the provider's ``attach`` and then touches the Label. The touch re-booked
the Label from a stale oldLabel, so it was booked twice, freed once on delete, and the next object of that name
came out "...001" (live objects and reopened files alike). A frozen object's rename re-booked from a stale oldLabel
the same way. Uses FoamCAD's own Gui.feature_edit.ReplayViewProvider (it has ``attach``) and a provider set after
the Label, as the scene tree did before BUG-4721. The headless half is Test/bug4722_label_touch_check.py.

Run with ``Distribution/gui_evidence.py --script Test/bug4722_label_attach_gui_check.py``.
"""
import os
import shutil
import tempfile

import FoamApp
import FoamGui

from Gui import feature_edit


def check(ok, label):
    print(("[PASS] " if ok else "[FAIL] ") + label, flush=True)
    return ok


class AttachProvider:
    """A provider with ``attach``, set after the Label is written (the BUG-4721 scene-tree pattern)."""

    def __init__(self, view_object):
        view_object.Proxy = self

    def attach(self, view_object):
        self.Object = view_object.Object

    def __getstate__(self):
        return None

    def __setstate__(self, state):
        return None


def make(doc, label, provider, name="L4722"):
    obj = doc.addObject("App::FeaturePython", name)
    obj.Label = label
    if provider:
        provider(obj.ViewObject)  # the core runs attach, then touches the Label
    return obj


def free(doc, label):
    """True when a new object asking for ``label`` gets it as is (the label is not booked)."""
    probe = doc.addObject("App::FeaturePython", "L4722Probe")
    probe.Label = label
    got = probe.Label
    doc.removeObject(probe.Name)
    return got == label


def run(folder):
    doc = FoamApp.newDocument("L4722Gui")
    FoamGui.ActiveDocument = FoamGui.getDocument(doc.Name)

    for provider in (AttachProvider, feature_edit.ReplayViewProvider):
        tag = provider.__name__
        a = make(doc, "Key light", provider)
        check(hasattr(a.ViewObject.Proxy, "Object"), "%s: attach ran" % tag)
        doc.removeObject(a.Name)
        check(free(doc, "Key light"), "%s: 'Key light' is free after the delete" % tag)
        b = make(doc, "Key light", provider)
        check(b.Label == "Key light", "%s: the next object gets the plain label (got %r)" % (tag, b.Label))
        b.Label = "Fill light"
        check(free(doc, "Key light") and not free(doc, "Fill light"), "%s: a rename moves the booking" % tag)
        doc.removeObject(b.Name)
        check(free(doc, "Fill light"), "%s: 'Fill light' is free after the delete" % tag)

    print("frozen object renamed, then deleted (no provider, so no touch resyncs the old label)")
    a = make(doc, "Frozen A", None, name="Frz")
    FoamGui.Selection.clearSelection()
    FoamGui.Selection.addSelection(doc.Name, a.Name)
    FoamGui.runCommand("Std_ToggleFreeze")
    FoamGui.Selection.clearSelection()
    check(a.getStatusString() == "Freezed", "object frozen (status %r)" % a.getStatusString())
    a.Label = "Frozen B"
    check(a.Label == "Frozen B", "the frozen object took the rename (%r)" % a.Label)
    check(free(doc, "Frozen A"), "'Frozen A' is free after the frozen object's rename")
    doc.removeObject(a.Name)
    check(free(doc, "Frozen B"), "'Frozen B' is free after the delete")

    print("reopened file: providers attach on load")
    make(doc, "Saved keep", feature_edit.ReplayViewProvider, name="Keep")
    make(doc, "Saved drop", feature_edit.ReplayViewProvider, name="Drop")
    path = os.path.join(folder, "labels.FCStd")
    doc.saveAs(path)
    FoamApp.closeDocument(doc.Name)
    doc = FoamApp.openDocument(path)
    drop = doc.getObjectsByLabel("Saved drop")
    check(len(drop) == 1 and isinstance(drop[0].ViewObject.Proxy, feature_edit.ReplayViewProvider)
          and hasattr(drop[0].ViewObject.Proxy, "Object"), "the reopened provider is restored and attached")
    if drop:
        doc.removeObject(drop[0].Name)
    check(free(doc, "Saved drop"), "'Saved drop' is free after the delete in the reopened file")
    check(not free(doc, "Saved keep"), "'Saved keep' stays booked")
    FoamApp.closeDocument(doc.Name)


_params = FoamApp.ParamGet("User parameter:BaseApp/Preferences/Document")
_duplicates = _params.GetBool("DuplicateLabels", False)
_params.SetBool("DuplicateLabels", False)
_folder = tempfile.mkdtemp(prefix="bug4722gui_")
try:
    run(_folder)
finally:
    _params.SetBool("DuplicateLabels", _duplicates)
    shutil.rmtree(_folder, ignore_errors=True)
