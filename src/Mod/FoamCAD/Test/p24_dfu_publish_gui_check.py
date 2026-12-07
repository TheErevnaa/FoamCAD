# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 lane 4-D FU, live: the Publish buttons from the GUI against the same operation over MCP (route_diff).

Ledger cells T719-T723 (diff) and T721 (options): each button runs from its ribbon control in a FoamCAD window with
the MCP input tools only (folder typed into the panel's own field, Done / Publish clicked); the facade command the
GUI built is recorded and run again over MCP (session_execute) into a second folder of the same document, and the
written files are compared:

- the same file names;
- JSON files equal after the volatile values are taken out (ids of the package and revision, times, the output
  folder); the document name is compared on its own (BUG-2804: the GUI route ran on a worker replica);
- STL / STEP files: the same size within 1 % and the same triangle count (STL);
- IFC: the same entity histogram and the same IFCPROJECT name;
- neither route adds an undo step or a revision for a file-only operation (L6-010 / BUG-2823).

Fixture (MCP): a 100 x 40 x 20 mm duct with Inlet (Face1), Outlet (Face2), Walls (Face3..6) and a fluid volume Air.

Run: python <gui_slot.py> <token> --runtime c --script Test/p24_dfu_publish_gui_check.py --json <out>
"""
import json
import os
import re
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import p24_live as L  # noqa: E402
from harness.panel_fields import Recorder  # noqa: E402
from p24_w1c_surface_gui_check import unplain  # noqa: E402

RECORDER = Recorder()
VOLATILE = {"revision", "parent_revision", "parent_revision_id", "revision_id", "package_id", "publication_id", "created", "created_at",
            "generated_at", "timestamp", "time", "date", "output_dir", "folder", "path", "file", "elapsed_s",
            "elapsed_ms", "duration_s", "software", "id", "semantic_revision", "head"}
DOC_KEYS = {"document", "document_name"}
#: Values that differ by route or by order and say so: the semantics hash covers the revision ids above, the actor
#: is "user" for the GUI and "agent" for MCP, an IFC GUID is "new" for the first export and "stored" after, and the
#: IFC readback hash covers the file header's time stamp.
VOLATILE_AT = {("content_hashes", "semantics"), ("provenance", "actor"), (None, "guid_origin"), ("readback", "sha256")}


def strip(value, doc_names, parent=None):
    """*value* with the volatile keys dropped and document names noted (BUG-2804 is compared on its own)."""
    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            if k in VOLATILE or (parent, k) in VOLATILE_AT or (None, k) in VOLATILE_AT:
                continue
            if k in DOC_KEYS:
                doc_names.append(v)
                continue
            out[k] = strip(v, doc_names, k)
        return out
    if isinstance(value, list):
        return [strip(v, doc_names, parent) for v in value]
    if isinstance(value, str) and (":\\" in value or value.startswith("/")):
        return Path(value).name
    return value


def stl_triangles(path):
    data = path.read_bytes()
    if data[:5] == b"solid" and b"facet" in data[:4096]:
        return data.count(b"facet normal")
    return int.from_bytes(data[80:84], "little") if len(data) >= 84 else None


def ifc_signature(path):
    text = path.read_text(encoding="utf-8", errors="replace")
    hist = Counter(m.group(1) for m in re.finditer(r"=\s*(IFC[A-Z0-9]+)\(", text))
    project = next((line for line in text.splitlines() if "IFCPROJECT(" in line), "")
    names = re.findall(r"'([^']*)'", project)
    return dict(hist), (names[1] if len(names) > 1 else None)


def compare_folders(gdir, mdir):
    """(problems, notes, document names {gui: [...], mcp: [...]}) of two output folders."""
    problems, notes, docs = [], [], {"gui": [], "mcp": []}
    gfiles = sorted(p.relative_to(gdir).as_posix() for p in gdir.rglob("*") if p.is_file())
    mfiles = sorted(p.relative_to(mdir).as_posix() for p in mdir.rglob("*") if p.is_file())
    if gfiles != mfiles:
        problems.append("files differ: GUI %s MCP %s" % (gfiles, mfiles))
    for rel in sorted(set(gfiles) & set(mfiles)):
        g, m = gdir / rel, mdir / rel
        suffix = g.suffix.lower()
        if suffix == ".json":
            gd, md = [], []
            gj = strip(json.loads(g.read_text(encoding="utf-8")), gd)
            mj = strip(json.loads(m.read_text(encoding="utf-8")), md)
            docs["gui"] += gd
            docs["mcp"] += md
            if gj != mj:
                problems.append("%s differs: %s" % (rel, first_diff(gj, mj)))
        elif suffix == ".stl":
            gt, mt = stl_triangles(g), stl_triangles(m)
            if gt != mt or abs(g.stat().st_size - m.stat().st_size) > 0.01 * max(1, m.stat().st_size):
                problems.append("%s: triangles %s/%s size %d/%d" % (rel, gt, mt, g.stat().st_size, m.stat().st_size))
        elif suffix == ".ifc":
            gh, gp = ifc_signature(g)
            mh, mp = ifc_signature(m)
            docs["gui"].append(gp)
            docs["mcp"].append(mp)
            if gh != mh:
                problems.append("%s entity histogram differs: %s" % (rel, {k: (gh.get(k), mh.get(k)) for k in
                                                                           set(gh) | set(mh) if gh.get(k) != mh.get(k)}))
        else:
            if abs(g.stat().st_size - m.stat().st_size) > 0.01 * max(1, m.stat().st_size):
                problems.append("%s size %d/%d" % (rel, g.stat().st_size, m.stat().st_size))
            else:
                notes.append("%s size %d/%d" % (rel, g.stat().st_size, m.stat().st_size))
    return problems, notes, docs


def first_diff(a, b, where=""):
    if type(a) is not type(b):
        return "%s: %r vs %r" % (where or "/", str(a)[:120], str(b)[:120])
    if isinstance(a, dict):
        for k in sorted(set(a) | set(b)):
            if a.get(k) != b.get(k):
                return first_diff(a.get(k), b.get(k), where + "/" + str(k))
    if isinstance(a, list):
        if len(a) != len(b):
            return "%s: %d vs %d items" % (where, len(a), len(b))
        for i, (x, y) in enumerate(zip(a, b)):
            if x != y:
                return first_diff(x, y, "%s[%d]" % (where, i))
    return "%s: %r vs %r" % (where or "/", str(a)[:120], str(b)[:120])


def listing(folder):
    return sorted(p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file())         if folder.is_dir() else []


def wait_files(folder, names=None, seconds=90.0):
    """True once *names* (else any file) exist in *folder* and the listing and sizes held still for 2 s."""
    end = time.monotonic() + seconds
    last, still = None, 0
    while time.monotonic() < end:
        files = listing(folder)
        ready = all(n in files for n in names) if names else bool(files)
        state = [(f, (folder / f).stat().st_size) for f in files] if ready else None
        still = still + 1 if ready and state == last else 0
        last = state
        if still >= 4:
            return True
        time.sleep(0.5)
    return False


def wait_commit(op, mark, seconds=60.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        sent = [c for c in RECORDER.commits(mark) if c["command_id"] == op]
        if sent:
            return sent[-1]
        time.sleep(0.3)
    return None


class Case:
    def __init__(self, live, lane, root, label, op):
        self.live, self.lane, self.label, self.op = live, lane, label, op
        self.gdir, self.mdir = root / (label.replace(" ", "_") + "-gui"), root / (label.replace(" ", "_") + "-mcp")

    def check(self, ok, text, detail=""):
        return self.lane.check(ok, "%s: %s" % (self.label, text), detail)

    def counters(self):
        return self.live.undo(), self.live.revision()

    def gui_ran(self, before):
        """Record the GUI run's undo / revision change (from *before*); the GUI adds no undo step."""
        undo1, rev1 = self.counters()
        self.gui_delta = (undo1 - before[0], rev1 != before[1])
        self.check(undo1 == before[0], "the GUI run adds no undo step", "%s->%s" % (before[0], undo1))
        self.lane.note("%s: GUI revision advanced %s" % (self.label, self.gui_delta[1]))

    def replay(self, sent, out_key, out_value, expect, file_only=True):
        params = {k: unplain(v) for k, v in (sent or {}).get("params", {}).items()}
        params[out_key] = out_value
        self.lane.note("%s: replay over MCP %s %s" % (self.label, self.op, {k: str(v)[:80] for k, v in params.items()}))
        undo0, rev0 = self.counters()
        ok, reply = self.live.ex(self.op, **params)
        self.check(ok, "%s commits over MCP" % self.op, "" if ok else str(reply)[:300])
        wait_files(self.mdir, expect)
        undo1, rev1 = self.counters()
        if file_only:
            # L6-010 / BUG-2823: the GUI and MCP routes treat the revision alike (a publication pins the revision
            # it was published in: manifest revision_id); neither adds an undo step
            gui = getattr(self, "gui_delta", None)
            self.check(undo1 == undo0 and gui is not None and (rev1 != rev0) == gui[1],
                       "route_diff: MCP and GUI add the same undo steps (none) and revision (L6-010)",
                       "MCP undo %s->%s revision advanced %s; GUI %s" % (undo0, undo1, rev1 != rev0, gui))
        else:
            self.lane.note("%s: MCP undo %s->%s revision %s->%s" % (self.label, undo0, undo1, rev0, rev1))

    def diff(self, doc_label, doc_name):
        problems, notes, docs = compare_folders(self.gdir, self.mdir)
        self.lane.note("%s: notes %s; document fields %s" % (self.label, notes, docs))
        self.check(not problems, "route_diff: the GUI and MCP files are the same (ids, times and folder taken out)",
                   problems)
        wanted = {doc_label, doc_name}
        gui_ok = all(d in wanted for d in docs["gui"]) and len(docs["gui"]) == len(docs["mcp"])
        mcp_ok = all(d in wanted for d in docs["mcp"])
        self.check(gui_ok and mcp_ok and docs["gui"] == docs["mcp"],
                   "route_diff: both routes write the document's own name (BUG-2804)", docs)


def fixture(live):
    steps = [("CAD.PRIMITIVE.CREATE", dict(kind="box", name="Duct", length=live.mm(100), width=live.mm(40),
                                           height=live.mm(20))),
             ("SEM.SURFACE.CREATE", dict(name="Inlet", role="inlet", members=["Duct.Face1"])),
             ("SEM.SURFACE.CREATE", dict(name="Outlet", role="outlet", members=["Duct.Face2"])),
             ("SEM.SURFACE.CREATE", dict(name="Walls", role="wall", members=["Duct.Face%d" % i for i in range(3, 7)])),
             ("SEM.VOLUME.CREATE", dict(name="Air", role="fluid_volume", members=["Duct"]))]
    for op, params in steps:
        ok, reply = live.ex(op, **params)
        if not ok:
            return "%s: %s" % (op, str(reply)[:300])
    return None


def type_into(live, widget, text):
    live.ptr(action="click", widget=widget, wait_ms=400)
    live.keys("Ctrl+A", wait_ms=150)
    live.typ(text, wait_ms=300)


def publish_dock_ready(live):
    for _ in range(20):
        if "FoamCADValidatePublish" in [d.get("objectName") for d in live.ui().get("docks") or []]:
            return True
        time.sleep(0.4)
    return False


def case_manifest(live, lane, root, doc):
    c = Case(live, lane, root, "Manifest", "PUB.GENERATE_MANIFEST")
    live.esc_to_idle()
    live.open_tool("FoamCAD_PublishPanel", wait_ms=2000)  # the panel first: its remembered folder is replaced
    if not c.check(publish_dock_ready(live), "the Validate and Publish panel opens"):
        return
    type_into(live, "FoamCADPublishDirectory", str(c.gdir))
    undo0, rev0 = c.counters()
    mark = RECORDER.mark()
    live.open_tool("FoamCAD_GenerateManifest", wait_ms=2000)
    sent = wait_commit(c.op, mark)
    wrote = wait_files(c.gdir, ["manifest.json"])
    live.shot("manifest_gui")
    if not c.check(sent is not None and wrote, "the ribbon button writes manifest.json into the typed folder",
                   live.ui().get("status_bar")):
        return
    c.gui_ran((undo0, rev0))
    c.replay(sent, "output_dir", str(c.mdir), ["manifest.json"])
    c.diff(*doc)


def case_package(live, lane, root, doc):
    c = Case(live, lane, root, "Package", "PUB.PUBLISH_PACKAGE")
    live.esc_to_idle()
    live.open_tool("FoamCAD_PublishPackage", wait_ms=2500)
    if not c.check(publish_dock_ready(live), "the Validate and Publish panel opens"):
        return
    type_into(live, "FoamCADPublishDirectory", str(c.gdir))
    # the button validates; Publish Package is enabled once every gate passed
    for _ in range(30):
        st = live.ui(panel="FoamCADValidatePublish")
        time.sleep(0.5)
        if st:
            break
    mark = RECORDER.mark()
    out, err = live.ptr(action="click", widget="FoamCADValidatePublish", item="Validate", wait_ms=2000)
    time.sleep(3.0)
    before = c.counters()
    out, err = live.ptr(action="click", widget="FoamCADValidatePublish", item="Publish Package", wait_ms=2000)
    lane.note("package: Publish Package -> %s" % str(out)[:200])
    sent = wait_commit(c.op, mark, 90.0)
    wrote = wait_files(c.gdir, ["manifest.json"], 120.0)
    live.shot("package_gui")
    if not c.check(sent is not None and wrote, "Publish Package writes the package into the typed folder",
                   (str(out)[:200], live.ui().get("status_bar"))):
        return
    wait_files(c.gdir, None, 60.0)
    c.gui_ran(before)
    c.replay(sent, "output_dir", str(c.mdir), listing(c.gdir))
    c.diff(*doc)


CFD_CONTROLS = {"output_dir": "FoamCADCfdGeometryFolder", "regions": "FoamCADCfdGeometryRegions"}


def options_case(live, lane, root, doc, label, action, op, folder):
    """CFD Geometry / Export for Solver from the options panel: folder typed, Done; *folder* is the header widget
    objectName (CFD Geometry) or the OptionField key (Export for Solver)."""
    c = Case(live, lane, root, label, op)
    live.esc_to_idle()
    live.open_tool(action, wait_ms=2000)
    panel = live.panel()
    if not c.check(bool(panel.get("fields")), "the options panel opens", panel.get("title")):
        return
    if op == "PUB.CFD_GEOMETRY":  # T721 options: every declared key has a control
        from foamcad.facade.params import DECLARED
        names = {f.get("objectName") for f in panel.get("fields") or []}
        for key in sorted(DECLARED[op]):
            lane.check(live.has_key(key, panel) or CFD_CONTROLS.get(key) in names,
                       "%s: the panel has a control for '%s'" % (label, key))
    if folder.startswith("FoamCAD"):
        type_into(live, folder, str(c.gdir))
        live.keys("Tab", wait_ms=300)
    else:
        live.set_field(folder, str(c.gdir), then="Tab")
    undo0, rev0 = c.counters()
    mark = RECORDER.mark()
    live.commit("Done", wait_ms=2000)
    sent = wait_commit(op, mark, 90.0)
    wrote = wait_files(c.gdir, None, 180.0)
    live.shot(label.replace(" ", "_") + "_gui")
    if not c.check(sent is not None and wrote, "Done writes the set into the typed folder",
                   (live.ui().get("status_bar"), listing(c.gdir))):
        live.esc_to_idle()
        return
    c.gui_ran((undo0, rev0))
    live.esc_to_idle()
    c.replay(sent, "output_dir", str(c.mdir), listing(c.gdir))
    c.diff(*doc)


def case_ifc(live, lane, root, doc):
    c = Case(live, lane, root, "IFC Export", "PUB.IFC_EXPORT")
    c.gdir.mkdir(parents=True, exist_ok=True)
    c.mdir.mkdir(parents=True, exist_ok=True)
    live.esc_to_idle()
    live.open_tool("FoamCAD_PublishIfc", wait_ms=2000)
    panel = live.panel()
    if not c.check(bool(panel.get("fields")), "the options panel opens", panel.get("title")):
        return
    type_into(live, "FoamCADIfcPath", str(c.gdir / "model.ifc"))
    undo0, rev0 = c.counters()
    mark = RECORDER.mark()
    live.commit("Done", wait_ms=2000)
    sent = wait_commit(c.op, mark, 90.0)
    wrote = wait_files(c.gdir, ["model.ifc"], 180.0)
    live.shot("ifc_gui")
    if not c.check(sent is not None and wrote, "Done writes model.ifc and its report", live.ui().get("status_bar")):
        live.esc_to_idle()
        return
    undo1, rev1 = c.counters()
    lane.note("ifc: GUI undo %s->%s (persist=True stores ids on the objects: one undo step expected)" % (undo0, undo1))
    live.esc_to_idle()
    c.replay(sent, "path", str(c.mdir / "model.ifc"), listing(c.gdir), file_only=False)
    c.diff(*doc)


def scenario(live, lane):
    RECORDER.install()
    root = Path(tempfile.mkdtemp(prefix="dfu-publish-"))
    evidence = os.environ.get("P24_CHECK_EVIDENCE")
    if evidence:
        root = Path(evidence) / "p24_dfu_publish_gui_check" / "out"
        root.mkdir(parents=True, exist_ok=True)
    try:
        problem = fixture(live)
        if not lane.check(problem is None, "fixture: duct with Inlet, Outlet, Walls and the fluid volume Air", problem):
            return
        doc = live.gui(lambda d: (d.Label, d.Name))
        lane.note("document label/name %s; output %s" % (doc, root))
        only = [c for c in os.environ.get("P24_DFU_CASES", "").split(",") if c]

        def guarded(name, fn, *args):
            if only and name not in only:
                return
            try:
                fn(*args)
            except Exception as exc:  # noqa: BLE001 - one case's crash is its failure, the others still run
                import traceback
                traceback.print_exc()
                lane.check(False, "%s ran to its end" % name, "%s: %s" % (type(exc).__name__, exc))
                live.esc_to_idle()

        guarded("manifest", case_manifest, live, lane, root, doc)
        guarded("package", case_package, live, lane, root, doc)
        guarded("cfd", options_case, live, lane, root, doc, "CFD Geometry", "FoamCAD_PublishCfdGeometry",
                "PUB.CFD_GEOMETRY", "FoamCADCfdGeometryFolder")
        guarded("solver", options_case, live, lane, root, doc, "Export for Solver", "FoamCAD_ExportForSolver",
                "PUB.EXPORT_FOR_SOLVER", "folder")
        guarded("ifc", case_ifc, live, lane, root, doc)
    finally:
        RECORDER.uninstall()
        lane.note("input retries: %s" % live.__dict__.get("retries", []))


L.run(scenario, "p24_dfu_publish_gui_check", timeout=850)
