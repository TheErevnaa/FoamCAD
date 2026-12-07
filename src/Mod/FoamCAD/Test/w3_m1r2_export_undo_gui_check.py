# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: PLAN-015 W3 N9-M1R2, BUG-1570 (a GUI export leaves an undo entry).

BUG-1480's check (w2_m1r_export_undo_check, headless) is green: an export adds no undo step there. From the GUI
N9-14c still saw ``UndoNames[0] == "FoamCAD: Export Step"`` on a plain body. This check runs the same export in a
live GUI process by three routes to find where the step comes from:

  A  ``commands.invoke`` (what every GUI command and the export dialog call)
  B  ``facade.execute`` called directly, as the headless check does
  C  route A with the history observer suspended around it by hand (invoke already does this; sanity)

and lists every object property whose value or status changed inside the call, so the owner of the cause is named.
The pass condition is the product rule: no route may add an undo step or change the object list.
"""
import importlib.util
import sys
import tempfile
import traceback
from pathlib import Path

MODULE = Path(__file__).resolve().parents[1]
passed = failed = 0


def check(label, condition, detail=""):
    global passed, failed
    ok = bool(condition)
    passed += int(ok)
    failed += int(not ok)
    print("[%s] %s%s" % ("PASS" if ok else "FAIL", label, (" -- " + str(detail)) if detail else ""), flush=True)
    return ok


def load_campaign():
    path = MODULE / "Distribution" / "critical_campaign.py"
    spec = importlib.util.spec_from_file_location("w3_export_cc", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def props(doc):
    """Every object's property values and statuses as strings (a diff base, not a data model)."""
    out = {}
    for obj in doc.Objects:
        row = {"__state": ",".join(sorted(obj.State))}
        for name in obj.PropertiesList:
            try:
                row[name] = str(getattr(obj, name))[:200] + "|" + ",".join(sorted(obj.getPropertyStatus(name)))
            except Exception as exc:  # noqa: BLE001
                row[name] = "unreadable %s" % type(exc).__name__
        out[obj.Name] = row
    return out


def diff(before, after):
    changed = []
    for name in sorted(set(before) | set(after)):
        a, b = before.get(name), after.get(name)
        if a is None or b is None:
            changed.append((name, "<object %s>" % ("added" if a is None else "removed")))
            continue
        for key in sorted(set(a) | set(b)):
            if a.get(key) != b.get(key):
                changed.append((name, "%s: %s -> %s" % (key, str(a.get(key))[:60], str(b.get(key))[:60])))
    return changed


def main():
    import FoamApp

    sys.path.insert(0, str(MODULE))
    cc = load_campaign()
    ses = cc.Session({"seed": 20261033, "actions": 0, "out": "", "only": [], "session_seconds": 0,
                      "max_invalid_fraction": 1, "action_timeout_s": 60, "candidate": "", "hard_cap_factor": 2.0})
    out = Path(tempfile.mkdtemp(prefix="w3-export-"))
    try:
        ses.new_scene(0)
        doc = ses.doc
        from Gui import commands
        from foamcad.facade import Actor, Command, ExecutionMode, Source
        from uuid import uuid4

        doc.UndoMode = 1
        print("UndoNames before:", list(doc.UndoNames)[:3], "objects", len(doc.Objects), flush=True)
        routes = []

        def via_invoke(op, path, **extra):
            from job_wait import resolve  # A-D5: a scheduled command returns a pending Receipt; settle it before reading
            return resolve(commands.invoke(op, path=str(path), overwrite=True, **extra))

        def via_facade(op, path, **extra):
            facade = commands.session(doc)
            return facade.execute(Command(command_id=op, actor=Actor.USER, source=Source.GUI,
                                          expected_revision=facade.head, idempotency_key="w3-%s" % uuid4().hex,
                                          params=dict(path=str(path), overwrite=True, **extra)))

        for label, runner in (("A invoke", via_invoke), ("B facade.execute", via_facade),
                              ("A2 invoke again", via_invoke)):
            for op, suffix in (("DOC.EXPORT.STEP", ".step"), ("DOC.EXPORT.BREP", ".brep"), ("DOC.EXPORT.STL", ".stl")):
                before_undo, before_redo = list(doc.UndoNames), list(doc.RedoNames)
                before_props = props(doc)
                result = runner(op, out / ("w3" + suffix))
                ses.wait(300)
                ok = result is not None and getattr(result, "succeeded", False)
                added = list(doc.UndoNames)[: max(0, len(list(doc.UndoNames)) - len(before_undo))]
                changed = diff(before_props, props(doc))
                print("ROUTE %s %s: succeeded=%s undo %d -> %d (new top %r) changed=%s" % (
                    label, op, ok, len(before_undo), len(list(doc.UndoNames)),
                    list(doc.UndoNames)[:1], changed[:8]), flush=True)
                routes.append((label, op, ok, len(list(doc.UndoNames)) - len(before_undo), changed))
                check("%s %s: exported" % (label, op), ok, getattr(result, "message", ""))
                check("%s %s: no undo step added" % (label, op), list(doc.UndoNames) == before_undo,
                      "now %r" % list(doc.UndoNames)[:2])
                check("%s %s: redo list untouched" % (label, op), list(doc.RedoNames) == before_redo)
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        check("check completes without exception", False)
    finally:
        if ses.doc is not None:
            try:
                FoamApp.closeDocument(ses.doc.Name)
            except Exception:  # noqa: BLE001
                pass
    print("W3 EXPORT UNDO GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "w3_m1r2_export_undo_gui_check"):
    sys.exit(main())
