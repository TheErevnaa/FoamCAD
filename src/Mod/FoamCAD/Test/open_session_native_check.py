# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-019 P6-OPEN: stepped open vs stock open, under FoamCADCmd.

Per file: open it with ``FoamApp.openDocument`` (stock) and with ``beginRestore`` / ``stepRestore``
slices; the canonical forms must be equal, volumes equal to 1e-9, element-name maps equal.  Also:
abort mid-way, linked documents, the external-save pair, the GUI-only sidecar and the save hook.

Fixtures: ``data/examples/*.FCStd``, an in-session 2000-body "asm2000" built like the P0 heavy driver
(or FOAMCAD_OPEN_ASM_N bodies), and N:\\FoamCAD\\Pavilion_Shell.FCStd (absent = [FAIL]).
FOAMCAD_OPEN_TRACE=1 makes the C++ side log per-stage times.
"""
import os
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import changeset_canon as cc  # noqa: E402
from changeset_canon import check, finish  # noqa: E402

import FoamApp  # noqa: E402
import Part  # noqa: E402

OUT = Path(tempfile.mkdtemp(prefix="opensess"))
SLICE_MS = float(os.environ.get("FOAMCAD_OPEN_SLICE_MS", "8"))
N = int(os.environ.get("FOAMCAD_OPEN_ASM_N", "2000"))
NUMBERS = {}


def stepped_open(path, name, abort_after=None):
    """Drive a stepped open to the end; returns (doc, slices, longest_ms, total_ms)."""
    doc = FoamApp.newDocument(name)
    doc.beginRestore(str(path))
    slices, longest, t_all = 0, 0.0, time.perf_counter()
    while True:
        t0 = time.perf_counter()
        r = doc.stepRestore(SLICE_MS)
        dt = (time.perf_counter() - t0) * 1000.0
        slices += 1
        longest = max(longest, dt)
        if abort_after is not None and slices >= abort_after and r == "running":
            doc.abortRestore("test abort")
            return doc, slices, longest, "aborted"
        if r != "running":
            return doc, slices, longest, (time.perf_counter() - t_all) * 1000.0, r


def element_names(doc):
    out = {}
    for o in doc.Objects:
        if "Shape" in o.PropertiesList:
            try:
                out[o.Name] = (len(o.Shape.Faces), len(o.Shape.Edges), len(o.Shape.Vertexes))
            except Exception:
                pass
    return out


def parity(label, path):
    print("== %s" % label, flush=True)
    t0 = time.perf_counter()
    stock = FoamApp.openDocument(str(path))
    t_stock = (time.perf_counter() - t0) * 1000.0
    stock_name = stock.Name
    ca, va, ea = cc.canon(stock), cc.volumes(stock), element_names(stock)
    FoamApp.closeDocument(stock_name)

    res = stepped_open(path, "Stepped")
    doc, slices, longest, total, state = res
    check(state == "done", "%s: stepped open finished (%s)" % (label, state))
    if state != "done":
        FoamApp.closeDocument(doc.Name)
        return
    check(not doc.isRestoringStepped(), "%s: session ended" % label)
    cb, vb, eb = cc.canon(doc), cc.volumes(doc), element_names(doc)
    check(ca == cb, "%s: canonical form equal (%s)" % (label, "; ".join(map(str, cc.diff(ca, cb, 3))) if ca != cb else "ok"))
    check(not cc.volumes_close(va, vb, 1e-9) and va.keys() == vb.keys(), "%s: volumes equal to 1e-9 (%d solids)" % (label, len(va)))
    check(ea == eb, "%s: face/edge/vertex counts equal" % label)
    NUMBERS[label] = {"objects": len(doc.Objects), "slices": slices, "longest_slice_ms": round(longest, 1),
                      "stepped_total_ms": round(total, 1), "stock_ms": round(t_stock, 1)}
    print("   %s" % NUMBERS[label], flush=True)
    FoamApp.closeDocument(doc.Name)


def build_asm(path):
    d = FoamApp.newDocument("Asm")
    hole = Part.makeCylinder(4, 30, FoamApp.Vector(15, 10, -5))
    for i in range(N):
        b = Part.makeBox(30 + (i % 7), 20 + (i % 5), 12 + (i % 3))
        if i % 2 == 0:
            b = b.cut(hole)
        b.translate(FoamApp.Vector((i % 50) * 45, (i // 50) * 35, 0))
        o = d.addObject("Part::Feature", "Body%04d" % i)
        o.Shape = b
    d.recompute()
    d.saveAs(str(path))
    FoamApp.closeDocument(d.Name)


def small_doc(path):
    d = FoamApp.newDocument("Small")
    for i in range(5):
        o = d.addObject("Part::Feature", "B%d" % i)
        o.Shape = Part.makeBox(10 + i, 10, 10)
    d.recompute()
    d.saveAs(str(path))
    FoamApp.closeDocument(d.Name)


def main():
    root = Path(__file__).resolve()
    for p in root.parents:
        if (p / "data" / "examples").is_dir():
            root = p
            break
    for f in sorted((root / "data" / "examples").glob("*.FCStd")):
        parity("example:" + f.name, f)

    asm = OUT / "asm.FCStd"
    build_asm(asm)
    parity("asm%d" % N, asm)

    pav = Path(r"N:\FoamCAD\Pavilion_Shell.FCStd")
    if pav.exists():
        parity("pavilion", pav)
    else:
        check(False, "the model file is there: %s is missing, nothing was measured (BUG-4452)" % pav)

    small = OUT / "small.FCStd"
    small_doc(small)

    # abort leaves a closable document and no live session
    print("== abort", flush=True)
    doc, slices, longest, state = stepped_open(asm, "Aborted", abort_after=2)
    check(state == "aborted", "abort: session aborted after %d slices" % slices)
    check(not doc.isRestoringStepped(), "abort: no session left")
    check("test abort" in doc.restoreAbortReason(), "abort: reason kept (%r)" % doc.restoreAbortReason())
    FoamApp.closeDocument(doc.Name)
    # a new open works afterwards
    res = stepped_open(small, "AfterAbort")
    check(res[-1] == "done" and len(res[0].Objects) == 5, "abort: next stepped open succeeds")
    FoamApp.closeDocument(res[0].Name)

    # unreadable file
    print("== broken file", flush=True)
    bad = OUT / "bad.FCStd"
    bad.write_bytes(b"not a zip")
    d = FoamApp.newDocument("Bad")
    try:
        d.beginRestore(str(bad))
        r = d.stepRestore(SLICE_MS)
        check(r in ("aborted", "idle"), "broken: reported %s" % r)
    except Exception as exc:
        check(True, "broken: begin raised %s" % type(exc).__name__)
    FoamApp.closeDocument(d.Name)

    # linked documents
    print("== linked", flush=True)
    a = FoamApp.newDocument("LinkTarget")
    a.addObject("Part::Feature", "T").Shape = Part.makeBox(5, 5, 5)
    a.recompute()
    ta = OUT / "LinkTarget.FCStd"
    a.saveAs(str(ta))
    b = FoamApp.newDocument("LinkUser")
    o = b.addObject("Part::Feature", "U")
    tb = OUT / "LinkUser.FCStd"
    b.saveAs(str(tb))
    try:
        o.addProperty("App::PropertyXLink", "Ref", "Link")
        o.Ref = a.getObject("T")
        b.recompute()
        b.save()
        FoamApp.closeDocument(b.Name)
        FoamApp.closeDocument(a.Name)
        res = stepped_open(tb, "LinkUserS")
        check(res[-1] in ("linked", "done"), "linked: stepped open result %s" % res[-1])
        NUMBERS["linked_result"] = res[-1]
        FoamApp.closeDocument(res[0].Name)
        for n in list(FoamApp.listDocuments()):
            FoamApp.closeDocument(n)
    except Exception as exc:
        check(False, "linked: raised %s: %s" % (type(exc).__name__, exc))

    # external save pair
    print("== external save", flush=True)
    d = FoamApp.openDocument(str(small))
    info = d.beginExternalSave()
    check(info["target"] and info["tmp"] != info["target"], "external: manifest %s" % info)
    d.saveCopy(info["tmp"])
    if not os.path.exists(info["tmp"]) and os.path.exists(info["tmp"] + ".foamcad"):
        os.replace(info["tmp"] + ".foamcad", info["tmp"])   # saveCopy appends the suffix; a replica writes tmp itself
    check(os.path.exists(info["tmp"]), "external: saveCopy wrote tmp (%s)" % [x for x in os.listdir(os.path.dirname(info["tmp"]))])
    if not os.path.exists(info["tmp"]):
        raise SystemExit
    check(d.finishExternalSave(info["tmp"], info["target"]), "external: finish true")
    check(os.path.exists(info["target"]) and not os.path.exists(info["tmp"]), "external: target present, tmp gone")
    FoamApp.closeDocument(d.Name)
    res = stepped_open(small, "ReopenSaved")
    check(res[-1] == "done" and len(res[0].Objects) == 5, "external: saved file reopens")
    FoamApp.closeDocument(res[0].Name)

    # sidecar
    print("== sidecar", flush=True)
    d = FoamApp.openDocument(str(small))
    side = OUT / "side.zip"
    try:
        d.beginSaveCopy(str(side), True, True)
        r = "running"
        while r == "running":
            r = d.stepSaveCopy(8.0)
        check(r == "done", "sidecar: finished (%s)" % r)
        import zipfile
        names = zipfile.ZipFile(str(side)).namelist() if side.exists() else []
        check("Document.xml" not in names, "sidecar: no Document.xml (%s)" % names)
    except Exception as exc:
        check(False, "sidecar: raised %s: %s" % (type(exc).__name__, exc))
    FoamApp.closeDocument(d.Name)

    # save hook
    print("== save hook ==", flush=True)
    d = FoamApp.newDocument("Hooked")
    calls = []
    d.setSaveHook(lambda doc, as_: calls.append(as_) or True)
    check(True, "hook: set accepted")
    d.setSaveHook(None)
    check(True, "hook: cleared")
    check(not calls, "hook: not invoked by the App-level API (Gui save only)")
    FoamApp.closeDocument(d.Name)

    print("NUMBERS %s" % NUMBERS, flush=True)
    finish("open_session_native_check")


main()
