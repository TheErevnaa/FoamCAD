# SPDX-License-Identifier: LGPL-2.1-or-later
"""STEP 11 lane B run 19: BUG-4446, access violation inside OCCT HLR on TechDraw's drawing thread.

R27 (ERE-3) logged a caught "Access violation read of 0x262daded000" at TKHLR.dll+0x21a66 (called from
HLRBRep_Data::NextInterference <- HLRBRep_Hider::Hide <- HLRBRep_InternalAlgo::HideSelected/Hide <-
TechDraw::GeometryObject::projectShape), then "TechDraw did not retrieve any geometry for Drawing_Iso".
TKHLR.dll+0x219e0..0x21a7c is the insert-and-sort of HLRBRep_Data's edge-pair rejection table: its bubble
sort reads the row's -1 end marker before it checks the row length, so a full row is read one int past
the end of its malloc block. The fault needs that block to end on the last byte of a committed page, which
the normal heap does only now and then (once in R27); the fault address was page aligned (...000).

Fix (Part/App/AppPart.cpp padHlrMalloc): at Part's start TKHLR's malloc import is pointed at a malloc
that adds 16 bytes, so the stray read stays inside the block (its value is never used).

This check (FoamCADCmd, run_checks):
  1. TKHLR's malloc import points into Part.pyd and returns blocks 16 bytes larger (ucrt _msize);
  2. the R27 plate (906 faces) gets an iso view three times: plainly; with a guard allocator that ends
     every TKHLR malloc block on a no-access page (pad 0: reproduces the R27 fault every time while TKHLR
     has the defect, frames TKHLR+0x21a66/0x271ed/0x311cd/0x439b9/0x42c99 as in R27; informative only);
     and with the guard plus Part's 16-byte pad, which must draw the same edges as the plain run.
"""
import ctypes
import os
import sys
import time
from pathlib import Path

import FoamApp
import Part
import TechDraw  # noqa: F401 - registers the TechDraw types

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p27s11b_r19_hlr_guard as G  # noqa: E402

N = int(os.environ.get("R19_PLATE_N", "30"))
PAD = 16  # AppPart.cpp hlrMallocPad
_results = []


def check(name, ok, detail):
    _results.append(ok)
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}: {detail}", flush=True)


def plate_doc():
    doc = FoamApp.newDocument("R19HlrPad")
    plate = Part.makeBox(10.0 * N + 10, 10.0 * N + 10, 8)
    holes = [Part.makeCylinder(3, 8, FoamApp.Vector(10 + 10 * i, 10 + 10 * j, 0))
             for i in range(N) for j in range(N)]
    part = doc.addObject("Part::Feature", "Plate")
    part.Shape = plate.cut(Part.makeCompound(holes))
    page = doc.addObject("TechDraw::DrawPage", "Drawing")
    template = doc.addObject("TechDraw::DrawSVGTemplate", "Template")
    template.Template = os.path.join(FoamApp.getResourceDir(), "Mod", "TechDraw", "Templates", "ISO",
                                     "A3_Landscape_blank.svg")
    page.Template = template
    doc.recompute()
    return doc, part, page


def iso_edges(pad):
    """Visible edge count of the plate's iso view; `pad` None = no guard, else guard with that pad."""
    doc, part, page = plate_doc()
    guard = G.Guard(pad=pad) if pad is not None else None
    if guard:
        guard.install()
    t0 = time.monotonic()
    try:
        view = doc.addObject("TechDraw::DrawViewPart", "Drawing_Iso")
        page.addView(view)
        view.Source = [part]
        view.Direction = FoamApp.Vector(1, -1, 1)
        view.XDirection = FoamApp.Vector(0.7071067811865476, 0.7071067811865476, 0)
        view.Scale = 0.1
        doc.recompute()
        edges = len(view.getVisibleEdges())
    finally:
        FoamApp.closeDocument(doc.Name)
        if guard:
            guard.uninstall()
    extra = f", {guard.guarded} guarded blocks" if guard else ""
    return edges, f"{time.monotonic() - t0:.1f} s{extra}"


slot, target = G.malloc_slot()
owner = G.module_of(target)
check("TKHLR's malloc import points at Part's padded malloc", owner.lower() == "part.pyd",
      f"slot 0x{slot:x} -> 0x{target:x} in {owner or '?'}")

ucrt = ctypes.CDLL("ucrtbase")
ucrt._msize.restype = ctypes.c_size_t
ucrt._msize.argtypes = (ctypes.c_void_p,)
ucrt.free.argtypes = (ctypes.c_void_p,)
block = G.MALLOC(target)(32)
size = ucrt._msize(block)
ucrt.free(block)
check("a 32-byte TKHLR malloc gets the pad", size >= 32 + PAD, f"_msize {size} (bar {32 + PAD})")

plain, plain_t = iso_edges(None)
bare, bare_t = iso_edges(0)
padded, padded_t = iso_edges(PAD)
print(f"  [INFO] iso view, blocks ending on a no-access page, no pad: {bare} edges ({bare_t}); "
      f"{'TKHLR still reads past a full row (OCCT defect present)' if bare == 0 else 'no stray read'}", flush=True)
check(f"iso view of the {N * N}-hole plate, plain", plain > 0, f"{plain} edges ({plain_t})")
check("iso view with every TKHLR block ending on a no-access page behind Part's pad", padded == plain,
      f"{padded} edges ({padded_t}), plain {plain}")

failed = _results.count(False)
print(f"p27s11b_r19_hlr_pad: {len(_results) - failed} passed, {failed} failed", flush=True)
if failed:
    sys.exit(1)
