# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4078 native check (FoamCADCmd): what the GUI document sees when a change set writes a template's
EditableTexts (Title Block Done and Refresh run in a worker and come back that way).

The template is flagged Restore while the set is applied, and DrawSVGTemplate::processTemplate() is empty then;
the page view drew the template on that EditableTexts change and drew it blank. This check proves the condition
(the change arrives while the template restores) and that the apply leaves the template restored with the typed
text and a readable sheet; the redraw itself is ViewProviderTemplate::finishRestoring(), driven from
Document::afterApplyChangeSet (GUI proof: Test/bug4078_titleblock_frame_gui_check.py).
Run:  FoamCADCmd Test/bug4078_template_changeset_check.py
"""
import os

import FoamApp
import TechDraw  # noqa: F401
from _bugfix_env import check, finish  # noqa: E402,I001

TEMPLATE = os.path.join(FoamApp.getResourceDir(), "Mod", "TechDraw", "Templates", "ISO",
                        "A3_Landscape_ISO5457_minimal.svg")


class _Seen:
    def __init__(self):
        self.rows = []

    def slotChangedObject(self, obj, prop):  # noqa: N802 - observer API
        if obj.TypeId == "TechDraw::DrawSVGTemplate" and prop == "EditableTexts":
            self.rows.append(("Restore" in list(obj.State), bool(obj.Document.ApplyingChangeSet)))


def main():
    master = FoamApp.newDocument("B4078M")
    replica = FoamApp.newDocument("B4078R")
    master.UndoMode = replica.UndoMode = 1
    page = master.addObject("TechDraw::DrawPage", "Drawing")
    tpl = master.addObject("TechDraw::DrawSVGTemplate", "DrawingTemplate")
    tpl.Template = TEMPLATE
    page.Template = tpl
    master.recompute()
    data, _ = master.exportChangeSet(0)
    applied = replica.applyChangeSet(data)["to"]
    rt = replica.getObject("DrawingTemplate")
    check(rt is not None and os.path.isfile(rt.PageResult), "the replica has the template and its sheet file")

    texts = dict(tpl.EditableTexts)
    check(bool(texts), f"the template has editable fields ({len(texts)})")
    key = sorted(texts)[0]
    texts[key] = "P7 Flange Plate"
    tpl.EditableTexts = texts
    master.recompute()
    if replica.ChangeSeq != applied:
        replica.adoptChangeSeq(applied)
    data, _ = master.exportChangeSet(applied)
    seen = _Seen()
    FoamApp.addDocumentObserver(seen)
    try:
        replica.openTransaction("apply")
        replica.applyChangeSet(data)
        replica.commitTransaction()
    finally:
        FoamApp.removeDocumentObserver(seen)
    check(bool(seen.rows), f"the change set wrote EditableTexts on the replica ({seen.rows})")
    check(all(restoring and applying for restoring, applying in seen.rows),
          "it arrives while the template restores inside the apply (the page cannot draw it then)")
    check("Restore" not in list(rt.State), f"after the apply the template is restored ({list(rt.State)})")
    check(dict(rt.EditableTexts).get(key) == "P7 Flange Plate", "the replica holds the typed text")
    check(os.path.isfile(rt.PageResult), "the sheet file is still readable, so the redraw after the apply has it")
    FoamApp.closeDocument(replica.Name)
    FoamApp.closeDocument(master.Name)
    finish("BUG4078")


main()
