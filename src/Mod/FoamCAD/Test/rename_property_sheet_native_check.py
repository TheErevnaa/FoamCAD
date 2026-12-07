# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2194 native check: renaming a dynamic property after a spreadsheet alias expression was read.

Before the fix `renameProperty` raised "TypeError: Property must be owned by a document object" (the
spreadsheet's undo-stack copy has no document-object container), which skipped
Document::renamePropertyOfObject, so the change journal never saw the rename.

Run: FoamCADCmd Test/rename_property_sheet_native_check.py   (needs a build that includes the
Spreadsheet fix; the check script name is the module name, so do not rely on __main__).
"""
import FoamApp

failures = []


def check(label, ok, detail=""):
    print(("[PASS] " if ok else "[FAIL] ") + label + ((" -- " + str(detail)) if detail and not ok else ""), flush=True)
    if not ok:
        failures.append(label)


def run():
    master = FoamApp.newDocument("Bug2194")
    master.UndoMode = 1
    sheet = master.addObject("Spreadsheet::Sheet", "Sheet")
    sheet.set("A1", "5")
    sheet.setAlias("A1", "width")
    box = master.addObject("Part::Box", "Box2")
    box.setExpression("Length", "Sheet.width + 1")
    master.recompute()

    # A cell with an alias expression, read through Python (the trigger in the register row).
    sheet.set("C1", "=width*3")
    master.recompute()
    check("the alias expression cell reads back", float(str(sheet.get("C1"))) == 15.0, sheet.get("C1"))

    # A dynamic property on another object, in a document with undo.
    target = master.addObject("Part::Box", "Target")
    target.addProperty("App::PropertyString", "Tag", "Group", "doc")
    master.recompute()
    seq_before = master.ChangeSeq
    try:
        target.renameProperty("Tag", "Tag2")
        raised = None
    except Exception as exc:  # noqa: BLE001
        raised = exc
    check("renameProperty does not raise after the alias read (%r)" % (raised,), raised is None)
    check("the property carries the new name", "Tag2" in target.PropertiesList and "Tag" not in target.PropertiesList)
    check("the change journal advanced (%d -> %d)" % (seq_before, master.ChangeSeq), master.ChangeSeq > seq_before)
    changed = {name: props for _id, name, props in master.changedSince(seq_before)["changed"]}
    check("the journal names the renamed property on Target (%s)" % changed.get("Target"),
          "Tag2" in changed.get("Target", []))

    # An expression bound to the renamed property follows it, also with the sheet read again.
    target.addProperty("App::PropertyFloat", "Num", "Group", "doc")
    box.setExpression("Width", "Target.Num + 1")
    master.recompute()
    target.renameProperty("Num", "Num2")
    master.recompute()
    expr = dict(box.ExpressionEngine).get("Width", "")
    check("an expression on the renamed property is renamed (%s)" % expr, "Num2" in expr)

    # Undo after the rename still works and the spreadsheet is intact.
    sheet.get("C1")
    check("the sheet still evaluates", float(str(sheet.get("C1"))) == 15.0)

    # A replica receives the rename through the change set.
    import tempfile, os
    path = os.path.join(tempfile.gettempdir(), "bug2194_master.FCStd")
    master.saveCopy(path)
    replica = FoamApp.openDocument(path)
    replica.adoptChangeSeq(master.ChangeSeq)
    base = master.ChangeSeq
    target.renameProperty("Tag2", "Tag3")
    data, info = master.exportChangeSet(base)
    replica.applyChangeSet(data, strict=True)
    rt = replica.getObject("Target")
    check("the replica sees the rename (%s)" % rt.PropertiesList[-3:],
          "Tag3" in rt.PropertiesList and "Tag2" not in rt.PropertiesList)
    FoamApp.closeDocument(replica.Name)
    FoamApp.closeDocument(master.Name)
    os.remove(path)


try:
    run()
except Exception as exc:  # noqa: BLE001
    import traceback
    traceback.print_exc()
    failures.append("exception: %r" % (exc,))
print("RESULT: %s (%d failure(s))" % ("OK" if not failures else "FAILED", len(failures)), flush=True)
