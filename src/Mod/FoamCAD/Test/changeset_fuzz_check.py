# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-019 P2: seeded random operations, master -> replica, digest compared after every apply.

Runs under FoamCADCmd.  The master takes random model operations (primitives, property edits, Booleans, fillets,
sketch edits, spreadsheet cells, expressions, labels, link rewires, dynamic properties, deletions, undo/redo);
every 1-50 operations a change set is exported and applied to the replica, which never recomputes, and the whole
canonical form (Test/changeset_canon.py) of both documents is compared.  The gate is 10,000 operations with 0
drift.  Environment:

* FOAMCAD_CHANGESET_OPS    number of model operations (default 500, a short run for run_checks)
* FOAMCAD_CHANGESET_SEED   seed (default 20261107)
* FOAMCAD_CHANGESET_START  ``fresh`` (empty replica from seq 0, default) or ``snapshot`` (saveCopy + adopt)
* FOAMCAD_CHANGESET_REPLAY path of an op log written by a failing run; replays it
* FOAMCAD_CHANGESET_REPLAY_PREFIX  replay only the first N log entries (prefix bisection)
* FOAMCAD_CHANGESET_OUT    evidence folder (op log, canonical forms of the first drift)

Cross-set Booleans (DESIGN s5 item 2): every Boolean whose Base/Tool objects reached the replica in different
change sets is tracked; at checkpoints and at the end a clone of the replica is touched and recomputed and its
volumes and face/edge counts must equal the master's, which proves that shapes arriving in different sets (each
with its own private hasher table) combine.

Op decisions are made before execution as concrete arguments, so a log replays exactly.
CHANGESET_SURROGATE=1 swaps the change set for saveCopy+open (harness debug only).
"""
import json
import os
import random
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import changeset_canon as cc  # noqa: E402
from changeset_canon import check, finish  # noqa: E402

import FoamApp  # noqa: E402

OUT = Path(os.environ.get("FOAMCAD_CHANGESET_OUT") or tempfile.mkdtemp(prefix="csfz"))
OUT.mkdir(parents=True, exist_ok=True)
N_OPS = int(os.environ.get("FOAMCAD_CHANGESET_OPS", "500"))
SEED = int(os.environ.get("FOAMCAD_CHANGESET_SEED", "20261107"))
START = os.environ.get("FOAMCAD_CHANGESET_START", "fresh")
REPLAY = os.environ.get("FOAMCAD_CHANGESET_REPLAY", "")
# FOAMCAD_CHANGESET_EXCLUDE=fillet,sketch_expr leaves operation families out, so the run can get past a known
# apply defect and look for the next one.  Both are recorded in the summary and the report:
#   fillet       applyChangeSet restores element-mapped links as "?Edge7" (a file reload gives "Edge7")
#   dyn_remove   undoing the removal of a dynamic property exports a creation, and applying it raises
#                NameError "Property ... already exists" (repro_dynundo.py)
#   sheet_clear  clearing an alias-only spreadsheet cell removes it on the master, the replica keeps
#                <Cell address="C6" alias="al1"/> (repro_sheetclear.py)
#   sketch_expr  a sketch keeps its Constraints.<name> expression until the next change set that carries
#                the sketch's geometry; the replica then loses the expression (repro_expr.py)
# All four were fixed by P2-FIX (BUG-2200..2202, 2205); the variable remains for bisecting a future failure.
# Default: nothing excluded, so the defects show.
EXCLUDE = {x for x in os.environ.get("FOAMCAD_CHANGESET_EXCLUDE", "").split(",") if x}
FILLETS = "fillet" not in EXCLUDE
PREFIX = int(os.environ.get("FOAMCAD_CHANGESET_REPLAY_PREFIX", "0") or 0)
V = FoamApp.Vector
MAX_OBJECTS = 70
DIMS = ("Length", "Width", "Height", "Radius", "Radius1", "Radius2", "Angle")


class Fuzz:
    def __init__(self, seed):
        self.rng = random.Random(seed)
        self.pair = cc.Pair("fuzz", undo=True)
        self.M = self.pair.master
        self.log = []
        self.counts = {}
        self.serial = 0
        self.order = []                  # creation order of live object names (for acyclic rewires)
        self.arrival = {}                # object name -> index of the sync that first delivered it
        self.sync_index = 0
        self.crossset = {}               # boolean name -> (base, tool) arrival indices differ
        self.drift = None
        self.dropped_fillets = 0        # invalid-on-master fillets removed again in their own transaction
        self.last_delete = None
        self.undo_delete_checked = 0
        self.resyncs = 0
        self.negative_checks = 0
        self.canon_compares = 0
        self.canon_seconds = 0.0
        self.sync_bytes = 0
        self.ops_done = 0
        self.errors = {}

    # -- helpers -------------------------------------------------------
    def live(self, pred=None):
        out = []
        for n in self.order:
            o = self.M.getObject(n)
            if o is not None and (pred is None or pred(o)):
                out.append(n)
        return out

    def shapes(self):
        return self.live(lambda o: o.isDerivedFrom("Part::Feature") and "Shape" in o.PropertiesList)

    def name(self, prefix):
        self.serial += 1
        return "%s%d" % (prefix, self.serial)

    # -- op generation (concrete arguments) ------------------------------
    def gen(self):
        r, rng = self.rng, self.rng
        weights = [("add_primitive", 14), ("set_dim", 18), ("set_placement", 8), ("label", 4),
                   ("boolean", 10), ("fillet", 5), ("sketch_new", 3), ("sketch_edit", 6), ("extrude", 3),
                   ("sheet_new", 1), ("sheet_cell", 6), ("expr_set", 6), ("expr_clear", 2), ("rewire", 5),
                   ("dyn_add", 4), ("dyn_remove", 2), ("delete", 5), ("undo", 5), ("redo", 3), ("recompute", 2)]
        weights = [(k, w) for k, w in weights if k not in EXCLUDE]
        total = sum(w for _, w in weights)
        pick = rng.uniform(0, total)
        acc = 0
        kind = weights[-1][0]
        for k, w in weights:
            acc += w
            if pick <= acc:
                kind = k
                break
        if len(self.M.Objects) > MAX_OBJECTS and kind in ("add_primitive", "boolean", "sketch_new", "extrude"):
            kind = "delete"
        shapes = self.shapes()
        everything = self.live()
        if kind in ("set_dim", "set_placement", "label", "delete", "dyn_add", "dyn_remove", "rewire", "expr_set",
                    "expr_clear", "fillet") and not everything:
            kind = "add_primitive"
        op = {"op": kind}
        if kind == "add_primitive":
            op.update(type=rng.choice(["Part::Box", "Part::Cylinder", "Part::Sphere", "Part::Cone", "Part::Torus"]),
                      name=self.name("P"), size=[round(rng.uniform(5, 60), 3) for _ in range(3)],
                      pos=[round(rng.uniform(-80, 80), 2) for _ in range(3)])
        elif kind == "set_dim":
            cands = [n for n in everything if any(p in self.M.getObject(n).PropertiesList for p in DIMS)
                     and self.M.getObject(n).isDerivedFrom("Part::Primitive")]
            if not cands:
                return self.gen()
            n = rng.choice(cands)
            props = [p for p in DIMS if p in self.M.getObject(n).PropertiesList]
            op.update(obj=n, prop=rng.choice(props), value=round(rng.uniform(3, 70), 3))
        elif kind == "set_placement":
            op.update(obj=rng.choice(everything), pos=[round(rng.uniform(-90, 90), 2) for _ in range(3)],
                      axis=[0, 0, 1] if rng.random() < 0.5 else [1, 1, 0], angle=round(rng.uniform(0, 90), 2))
        elif kind == "label":
            op.update(obj=rng.choice(everything), label="L%d é<&>" % rng.randrange(10 ** 6))
        elif kind == "boolean":
            if len(shapes) < 2:
                return self.gen()
            a, b = rng.sample(shapes, 2)
            op.update(type=rng.choice(["Part::Cut", "Part::Fuse", "Part::Common"]), base=a, tool=b, name=self.name("B"))
        elif kind == "fillet":
            cands = [n for n in shapes if self.M.getObject(n).isDerivedFrom("Part::Feature")
                     and len(self.M.getObject(n).Shape.Edges) > 0 and len(self.M.getObject(n).Shape.Solids) == 1]
            if not cands:
                return self.gen()
            n = rng.choice(cands)
            ne = len(self.M.getObject(n).Shape.Edges)
            k = rng.randint(1, min(3, ne))
            op.update(base=n, edges=sorted(rng.sample(range(1, ne + 1), k)), radius=round(rng.uniform(0.3, 2.0), 3),
                      name=self.name("F"), kind=rng.choice(["Part::Fillet", "Part::Chamfer"]))
        elif kind == "sketch_new":
            op.update(name=self.name("S"), w=round(rng.uniform(10, 60), 2), h=round(rng.uniform(10, 40), 2),
                      pos=[round(rng.uniform(-50, 50), 2) for _ in range(3)])
        elif kind == "sketch_edit":
            sk = self.live(lambda o: o.TypeId == "Sketcher::SketchObject")
            if not sk:
                return self.gen()
            op.update(obj=rng.choice(sk), what=rng.choice(["w", "h", "circle", "delgeo", "construction"] + ([] if "sketch_expr" in EXCLUDE else ["expr"])),
                      value=round(rng.uniform(8, 50), 2))
        elif kind == "extrude":
            sk = self.live(lambda o: o.TypeId == "Sketcher::SketchObject")
            if not sk:
                return self.gen()
            op.update(sketch=rng.choice(sk), name=self.name("X"), length=round(rng.uniform(2, 30), 2))
        elif kind == "sheet_new":
            if self.live(lambda o: o.TypeId == "Spreadsheet::Sheet"):
                return self.gen()
            op.update(name="Sheet")
        elif kind == "sheet_cell":
            sh = self.live(lambda o: o.TypeId == "Spreadsheet::Sheet")
            if not sh:
                return self.gen()
            col = rng.choice("ABCD")
            row = rng.randint(1, 6)
            content = rng.choice(["%s" % rng.randint(1, 80), "=%s%d * 2" % (rng.choice("ABCD"), rng.randint(1, 6)),
                                  "text %d" % rng.randint(0, 99), "%d mm" % rng.randint(2, 50), ""])
            alias = rng.choice(["", "", "al%d" % rng.randint(0, 5)])
            if "sheet_clear" in EXCLUDE and content == "":
                content = "%d" % rng.randint(1, 80)
            op.update(obj=sh[0], cell="%s%d" % (col, row), content=content, alias=alias)
        elif kind == "expr_set":
            prims = [n for n in everything if self.M.getObject(n).isDerivedFrom("Part::Primitive")
                     and any(p in self.M.getObject(n).PropertiesList for p in ("Length", "Radius", "Height"))]
            if len(prims) < 2:
                return self.gen()
            i = rng.randrange(1, len(prims))
            tgt, src = prims[i], rng.choice(prims[:i])        # source created earlier: no cycle
            tp = [p for p in ("Length", "Radius", "Height") if p in self.M.getObject(tgt).PropertiesList]
            sp = [p for p in DIMS if p in self.M.getObject(src).PropertiesList]
            if not tp or not sp:
                return self.gen()
            op.update(obj=tgt, prop=rng.choice(tp), expr="%s.%s * %s" % (src, rng.choice(sp), rng.choice(["1.5", "0.5", "2"])))
        elif kind == "expr_clear":
            cands = [n for n in everything if self.M.getObject(n).ExpressionEngine]
            if not cands:
                return self.gen()
            n = rng.choice(cands)
            op.update(obj=n, prop=self.M.getObject(n).ExpressionEngine[0][0].lstrip("."))
        elif kind == "rewire":
            cands = [n for n in everything if self.M.getObject(n).TypeId in ("Part::Cut", "Part::Fuse", "Part::Common")]
            if not cands:
                return self.gen()
            n = rng.choice(cands)
            idx = self.order.index(n)
            earlier = [m for m in self.order[:idx] if m in shapes]
            if len(earlier) < 2:
                return self.gen()
            a, b = rng.sample(earlier, 2)
            op.update(obj=n, base=a, tool=b)
        elif kind == "dyn_add":
            op.update(obj=rng.choice(everything), type=rng.choice(["App::PropertyFloat", "App::PropertyString",
                                                                    "App::PropertyInteger", "App::PropertyLength"]),
                      prop="Dyn%d" % rng.randint(0, 6), value=rng.choice([1, 2, 3, 5, 8]))
        elif kind == "dyn_remove":
            cands = [n for n in everything if any(p.startswith("Dyn") for p in self.M.getObject(n).PropertiesList)]
            if not cands:
                return self.gen()
            n = rng.choice(cands)
            op.update(obj=n, prop=next(p for p in self.M.getObject(n).PropertiesList if p.startswith("Dyn")))
        elif kind == "delete":
            leaves = [n for n in everything if not self.M.getObject(n).InList]
            pool = leaves if leaves and rng.random() < 0.85 else everything
            op.update(obj=rng.choice(pool))
        return op

    # -- op execution (arguments only) -----------------------------------
    def execute(self, op):
        """Run one logged op on the master, inside one transaction.  Returns None or an error string."""
        M, k = self.M, op["op"]
        if k == "undo":
            if M.UndoCount:
                if self.last_delete and self.last_delete.get("committed"):
                    ld = self.last_delete
                    M.undo()
                    again = M.getObject(ld["name"])
                    self.undo_delete_checked += 1
                    check(again is not None and again.ID == ld["id"],
                          "undo of the deletion of %s restores the same id and name (id %s -> %s)"
                          % (ld["name"], ld["id"], getattr(again, "ID", None)))
                    self.last_delete = None
                    if again is not None and ld["name"] not in self.order:
                        self.order.append(ld["name"])
                else:
                    M.undo()
                self.reconcile_order()
            return None
        if k == "redo":
            if M.RedoCount:
                M.redo()
                self.reconcile_order()
            return None
        M.openTransaction(k)
        err = None
        try:
            self.apply_model_op(op)
            if op.get("recompute", True):
                M.recompute()
            if k == "fillet":       # only fillets that are valid on the master are fuzzed (lead, 2026-11-07)
                fo = M.getObject(op["name"])
                if fo is not None and "Invalid" in list(fo.State):
                    M.removeObject(op["name"])
                    self.order = [n for n in self.order if n != op["name"]]
                    self.dropped_fillets += 1
        except Exception as exc:
            err = "%s: %s" % (type(exc).__name__, str(exc)[:160])
            try:
                M.abortTransaction()
                FoamApp.closeActiveTransaction()
            except Exception:
                pass
            self.reconcile_order()
            return err
        M.commitTransaction()
        FoamApp.closeActiveTransaction()
        if k == "delete":
            self.last_delete = {"name": op["obj"], "id": op["_id"], "committed": True}
        else:
            self.last_delete = None
        return None

    def reconcile_order(self):
        names = {o.Name for o in self.M.Objects}
        self.order = [n for n in self.order if n in names]
        for o in self.M.Objects:
            if o.Name not in self.order and o.getParentGeoFeatureGroup() is None and not o.Name.startswith(("Origin", "X_Axis", "Y_Axis", "Z_Axis", "XY_", "XZ_", "YZ_")):
                self.order.append(o.Name)

    def apply_model_op(self, op):
        import Part
        import Sketcher
        M, k = self.M, op["op"]
        if k == "add_primitive":
            o = M.addObject(op["type"], op["name"])
            s = op["size"]
            if op["type"] == "Part::Box":
                o.Length, o.Width, o.Height = s
            elif op["type"] == "Part::Cylinder":
                o.Radius, o.Height = s[0] / 2, s[1]
            elif op["type"] == "Part::Sphere":
                o.Radius = s[0] / 2
            elif op["type"] == "Part::Cone":
                o.Radius1, o.Radius2, o.Height = s[0] / 2, s[1] / 4, s[2]
            elif op["type"] == "Part::Torus":
                o.Radius1, o.Radius2 = max(s[0], s[1]) / 2 + 3, 2 + s[2] / 20
            o.Placement = FoamApp.Placement(V(*op["pos"]), FoamApp.Rotation())
            self.order.append(op["name"])
        elif k == "set_dim":
            setattr(M.getObject(op["obj"]), op["prop"], op["value"])
        elif k == "set_placement":
            M.getObject(op["obj"]).Placement = FoamApp.Placement(V(*op["pos"]), FoamApp.Rotation(V(*op["axis"]), op["angle"]))
        elif k == "label":
            M.getObject(op["obj"]).Label = op["label"]
        elif k == "boolean":
            o = M.addObject(op["type"], op["name"])
            o.Base, o.Tool = M.getObject(op["base"]), M.getObject(op["tool"])
            self.order.append(op["name"])
        elif k == "fillet":
            o = M.addObject(op["kind"], op["name"])
            o.Base = M.getObject(op["base"])
            o.Edges = [(e, op["radius"], op["radius"]) for e in op["edges"]]
            self.order.append(op["name"])
        elif k == "sketch_new":
            sk = M.addObject("Sketcher::SketchObject", op["name"])
            w, h = op["w"], op["h"]
            pts = [(0, 0), (w, 0), (w, h), (0, h)]
            for i in range(4):
                a, b = pts[i], pts[(i + 1) % 4]
                sk.addGeometry(Part.LineSegment(V(a[0], a[1], 0), V(b[0], b[1], 0)))
            for a, b in ((0, 1), (1, 2), (2, 3), (3, 0)):
                sk.addConstraint(Sketcher.Constraint("Coincident", a, 2, b, 1))
            sk.addConstraint(Sketcher.Constraint("Horizontal", 0))
            sk.addConstraint(Sketcher.Constraint("Horizontal", 2))
            sk.addConstraint(Sketcher.Constraint("Vertical", 1))
            sk.addConstraint(Sketcher.Constraint("Vertical", 3))
            sk.addConstraint(Sketcher.Constraint("Coincident", 0, 1, -1, 1))
            c = sk.addConstraint(Sketcher.Constraint("DistanceX", 0, 1, 0, 2, w))
            sk.renameConstraint(c, "w")
            c = sk.addConstraint(Sketcher.Constraint("DistanceY", 1, 1, 1, 2, h))
            sk.renameConstraint(c, "h")
            sk.Placement = FoamApp.Placement(V(*op["pos"]), FoamApp.Rotation())
            self.order.append(op["name"])
        elif k == "sketch_edit":
            sk, what, val = M.getObject(op["obj"]), op["what"], op["value"]
            if what in ("w", "h"):
                sk.setDatum(what, FoamApp.Units.Quantity("%s mm" % val))
            elif what == "circle":
                sk.addGeometry(Part.Circle(V(val / 4, val / 4, 0), V(0, 0, 1), 1.0 + val / 50))
            elif what == "delgeo":
                if sk.GeometryCount > 4:
                    sk.delGeometry(sk.GeometryCount - 1)
            elif what == "construction":
                sk.toggleConstruction(sk.GeometryCount - 1)
            elif what == "expr":
                sk.setExpression("Constraints.w", "%s mm" % val)
        elif k == "extrude":
            o = M.addObject("Part::Extrusion", op["name"])
            o.Base = M.getObject(op["sketch"])
            o.DirMode = "Normal"
            o.LengthFwd = op["length"]
            o.Solid = True
            self.order.append(op["name"])
        elif k == "sheet_new":
            M.addObject("Spreadsheet::Sheet", op["name"])
            self.order.append(op["name"])
        elif k == "sheet_cell":
            sh = M.getObject(op["obj"])
            if op["content"] == "":
                sh.clear(op["cell"])
            else:
                sh.set(op["cell"], op["content"])
            if op["alias"]:
                try:
                    sh.setAlias(op["cell"], op["alias"])
                except Exception:
                    pass
        elif k == "expr_set":
            M.getObject(op["obj"]).setExpression(op["prop"], op["expr"])
        elif k == "expr_clear":
            M.getObject(op["obj"]).setExpression(op["prop"], None)
        elif k == "rewire":
            o = M.getObject(op["obj"])
            o.Base, o.Tool = M.getObject(op["base"]), M.getObject(op["tool"])
        elif k == "dyn_add":
            o = M.getObject(op["obj"])
            if op["prop"] not in o.PropertiesList:
                o.addProperty(op["type"], op["prop"], "Fuzz", "fuzz property")
            try:
                setattr(o, op["prop"], op["value"] if op["type"] != "App::PropertyString" else "v%d" % op["value"])
            except Exception:
                pass
        elif k == "dyn_remove":
            M.getObject(op["obj"]).removeProperty(op["prop"])
        elif k == "delete":
            o = M.getObject(op["obj"])
            op["_id"] = o.ID
            M.removeObject(op["obj"])
            if op["obj"] in self.order:
                self.order.remove(op["obj"])
        elif k == "recompute":
            pass
        else:
            raise ValueError("unknown op " + k)

    # -- sync and compare ---------------------------------------------------
    def canon_pair(self):
        t = time.time()
        a, b = cc.canon(self.M), cc.canon(self.pair.replica)
        self.canon_seconds += time.time() - t
        self.canon_compares += 1
        return a, b

    def note_arrivals(self):
        self.sync_index += 1
        for o in self.pair.replica.Objects:
            self.arrival.setdefault(o.Name, self.sync_index)
        for o in self.M.Objects:
            if o.TypeId in ("Part::Cut", "Part::Fuse", "Part::Common") and o.Base and o.Tool:
                ia, ib = self.arrival.get(o.Base.Name), self.arrival.get(o.Tool.Name)
                if ia is not None and ib is not None and ia != ib and o.Name in self.arrival:
                    self.crossset[o.Name] = (ia, ib, self.arrival[o.Name])

    def sync_and_compare(self, step):
        rec = self.pair.sync()
        self.sync_bytes += rec.get("bytes", 0)
        self.note_arrivals()
        a, b = self.canon_pair()
        d = cc.diff(a, b, limit=10000 if cc.surrogate_mode() else 10)
        if cc.surrogate_mode():       # file reload legitimately rewrites these; only for debugging the harness
            self.surrogate_diffs = getattr(self, "surrogate_diffs", 0) + len(d)
            d = []
        if d:
            self.drift = {"step": step, "first_diff": d[0], "diffs": d[:10], "property_dumps": self.dump_first_diff(d[0])}
            (OUT / "drift_master_canon.json").write_text(json.dumps(a, indent=1, default=str), encoding="utf-8")
            (OUT / "drift_replica_canon.json").write_text(json.dumps(b, indent=1, default=str), encoding="utf-8")
            return False
        if not cc.surrogate_mode():
            check(self.pair.replica.ChangeSeq == self.M.ChangeSeq,
                  "step %d: replica ChangeSeq %d == master ChangeSeq %d" % (step, self.pair.replica.ChangeSeq, self.M.ChangeSeq)) \
                if self.pair.replica.ChangeSeq != self.M.ChangeSeq else None
        return True

    def negative_checks_at(self, step):
        """Injected faults: a stale re-apply must be refused without touching the replica."""
        if cc.surrogate_mode():
            return True
        R = self.pair.replica
        before = cc.root_digest(cc.canon(R))
        data, _ = self.M.exportChangeSet(max(0, R.ChangeSeq - 1)) if R.ChangeSeq > 0 else (None, None)
        if data is not None:
            try:
                R.applyChangeSet(data)
                refused = False
            except Exception as exc:
                refused = type(exc).__name__ == "ChangeSetConflict" or "onflict" in str(exc)
            if not refused:
                self.drift = {"step": step, "first_diff": "a stale change set (base != replica seq) was NOT refused with ChangeSetConflict",
                              "diffs": []}
                return False
            after = cc.root_digest(cc.canon(R))
            if before != after:
                self.drift = {"step": step, "first_diff": "a refused (conflicting) change set altered the replica", "diffs": []}
                return False
        try:
            self.M.exportChangeSet(self.M.ChangeSeq + 5)
            self.drift = {"step": step, "first_diff": "exportChangeSet(from > ChangeSeq) did not raise ResyncRequired", "diffs": []}
            return False
        except Exception as exc:
            if "esync" not in type(exc).__name__ and "esync" not in str(exc):
                self.drift = {"step": step, "first_diff": "exportChangeSet(from > seq) raised %s, not ResyncRequired" % type(exc).__name__, "diffs": []}
                return False
        self.negative_checks += 1
        return True

    def dump_first_diff(self, text):
        """Persistence text of the first differing property on both sides, for the report."""
        import re
        m = re.match(r"object (\d+) \((.*?)\)\.(\w+) ", text)
        if not m:
            return None
        out = {}
        for side, doc in (("master", self.pair.master), ("replica", self.pair.replica)):
            try:
                members = cc.split_dump(doc.getObject(m.group(2)).dumpPropertyContent(m.group(3), Compression=0))
                out[side] = {k: v[:400].decode("latin1") for k, v in members.items() if not k.endswith(".bin")}
            except Exception as exc:
                out[side] = "ERR %s" % exc
        return out

    def injected_resync(self, step):
        """Replace the replica by a snapshot of the master and carry on from it."""
        self.pair.start_from_snapshot()
        self.resyncs += 1
        self.arrival = {o.Name: self.sync_index for o in self.pair.replica.Objects}
        a, b = self.canon_pair()
        d = cc.diff(a, b)
        if d:
            self.drift = {"step": step, "first_diff": "after snapshot resync: " + d[0], "diffs": d,
                          "property_dumps": self.dump_first_diff(d[0])}
            return False
        return True

    def crossset_proof(self, step, final=False):
        """Clone the replica, touch + recompute, compare shapes with the master's (cross-set Booleans first)."""
        if cc.surrogate_mode() or not self.crossset:
            return True
        import FoamApp as App
        import shutil
        d = tempfile.mkdtemp(prefix="cscl")
        path = os.path.join(d, "clone.FCStd")
        self.pair.replica.saveCopy(path)
        clone = App.openDocument(path)
        # The live master may be stale (operations with recompute=False), so the reference is a clone of
        # the master recomputed the same way: both are rebuilt from their inputs, the replica's inputs
        # having travelled in change sets.
        path_m = os.path.join(d, "master_clone.FCStd")
        self.M.saveCopy(path_m)
        mclone = App.openDocument(path_m)
        try:
            for dd in (clone, mclone):
                for o in dd.Objects:
                    o.touch()
                dd.recompute()
            bad = []
            for name in list(self.crossset):
                mo, co = mclone.getObject(name), clone.getObject(name)
                if mo is None or co is None or "Invalid" in mo.State:
                    continue
                try:
                    ms, cs = mo.Shape, co.Shape
                    if ms.isNull() or cs.isNull():
                        if ms.isNull() != cs.isNull():
                            bad.append("%s: null-ness differs" % name)
                        continue
                    if abs(ms.Volume - cs.Volume) > 1e-9 * max(1.0, abs(ms.Volume)) \
                            or len(ms.Faces) != len(cs.Faces) or len(ms.Edges) != len(cs.Edges):
                        bad.append("%s: volume %r/%r faces %d/%d edges %d/%d" % (
                            name, ms.Volume, cs.Volume, len(ms.Faces), len(cs.Faces), len(ms.Edges), len(cs.Edges)))
                except Exception as exc:
                    bad.append("%s: %s" % (name, exc))
            if bad:
                self.drift = {"step": step, "first_diff": "cross-set Boolean did not recompute equal on the replica clone: " + bad[0],
                              "diffs": bad}
                return False
            self.proofs = getattr(self, "proofs", 0) + 1
            self.proved = getattr(self, "proved", set()) | set(self.crossset)
        finally:
            App.closeDocument(clone.Name)
            App.closeDocument(mclone.Name)
            shutil.rmtree(d, ignore_errors=True)
        return True

    # -- main loop ---------------------------------------------------------------
    def run(self, replay=None):
        rng = self.rng
        pair = self.pair
        # a small seed model so the first syncs are not empty
        for op in ({"op": "add_primitive", "type": "Part::Box", "name": "P0", "size": [30, 20, 10], "pos": [0, 0, 0]},
                   {"op": "add_primitive", "type": "Part::Cylinder", "name": "P00", "size": [12, 40, 0], "pos": [10, 10, -10]}):
            self.log.append(dict(op))
            self.execute(op)
        if START == "snapshot":
            pair.start_from_snapshot()
            self.arrival = {o.Name: 0 for o in pair.replica.Objects}
        since = 0
        next_sync = rng.randint(1, 50)
        syncs = 0
        entries = replay if replay is not None else None
        i = 0
        t0 = time.time()
        while True:
            if entries is not None:
                if i >= len(entries) or (PREFIX and i >= PREFIX):
                    break
                op = entries[i]
                i += 1
            else:
                if self.ops_done >= N_OPS:
                    break
                op = self.gen()
                if since >= next_sync:
                    op = {"op": "sync"}
            if op["op"] == "sync":
                self.log.append(op)
                syncs += 1
                since = 0
                next_sync = rng.randint(1, 50)
                if not self.sync_and_compare(len(self.log)):
                    break
                if syncs % 17 == 0 and not self.negative_checks_at(len(self.log)):
                    break
                if syncs % 41 == 0:
                    self.log.append({"op": "resync"})
                    if not self.injected_resync(len(self.log)):
                        break
                if syncs % 25 == 0 and not self.crossset_proof(len(self.log)):
                    break
                continue
            if op["op"] == "resync":
                self.log.append(op)
                if not self.injected_resync(len(self.log)):
                    break
                continue
            if "recompute" not in op and op["op"] not in ("undo", "redo"):
                # fillet: must be valid on the master.  sheet_cell: the cell-result property (D6 = 71) is derived data
                # that the master refreshes only at recompute while the replica refreshes it on apply
                # (replica 55, master 71 at seed 20261107 op 1030): a replica "ahead" of an unrecomputed master.
                # sketch_new: a new sketch whose Placement is set and which is not recomputed before the
                # export arrives with an identity Placement (repro_sketchplacement.py).
                op["recompute"] = op["op"] in ("fillet", "sheet_cell", "sketch_new") or rng.random() < 0.85
            err = self.execute(op)
            entry = dict(op)
            if err:
                entry["error"] = err
                self.errors[op["op"]] = self.errors.get(op["op"], 0) + 1
            self.log.append(entry)
            self.counts[op["op"]] = self.counts.get(op["op"], 0) + 1
            self.ops_done += 1
            since += 1
            if self.ops_done % 250 == 0:
                print("  ... %d ops, %d syncs, %.0fs" % (self.ops_done, syncs, time.time() - t0), flush=True)
        if self.drift is None:
            if entries is None:
                self.log.append({"op": "sync"})
            if not self.sync_and_compare(len(self.log)):
                pass
            elif not self.crossset_proof(len(self.log), final=True):
                pass
        self.syncs = syncs
        self.seconds = time.time() - t0


def main():
    probe = FoamApp.newDocument("probe")
    present = cc.api_present(probe)
    FoamApp.closeDocument(probe.Name)
    print("exportChangeSet/applyChangeSet present: %s; surrogate mode: %s; seed %d; ops %d; start %s"
          % (present, cc.surrogate_mode(), SEED, N_OPS, START), flush=True)
    if not present and not cc.surrogate_mode():
        check(False, "App.Document has exportChangeSet/applyChangeSet in this build (P2-CPP API not landed)")
        finish("CHANGESET FUZZ CHECK")
        return
    replay = None
    if REPLAY:
        replay = json.loads(Path(REPLAY).read_text(encoding="utf-8"))["log"]
        print("replaying %d log entries from %s (prefix %s)" % (len(replay), REPLAY, PREFIX or "all"), flush=True)
    fz = Fuzz(SEED)
    try:
        fz.run(replay)
    except Exception as exc:
        import traceback
        traceback.print_exc()
        fz.drift = fz.drift or {"step": len(fz.log), "first_diff": "harness exception %s: %s" % (type(exc).__name__, str(exc)[:200]), "diffs": []}
    summary = {
        "seed": SEED, "start": START, "operations_requested": N_OPS, "operations_done": fz.ops_done,
        "log_entries": len(fz.log), "syncs": getattr(fz, "syncs", 0), "sync_bytes": fz.sync_bytes,
        "canon_compares": fz.canon_compares, "canon_seconds": round(fz.canon_seconds, 1),
        "negative_checks": fz.negative_checks, "injected_resyncs": fz.resyncs,
        "undo_delete_checked": fz.undo_delete_checked, "op_counts": fz.counts, "op_errors": fz.errors,
        "crossset_booleans": len(fz.crossset), "crossset_proofs": getattr(fz, "proofs", 0),
        "crossset_proved": len(getattr(fz, "proved", set())),
        "dropped_invalid_fillets": fz.dropped_fillets,
        "invalid_flag_differences_not_counted_as_drift": fz.pair.invalid_flag_diffs,
        "excluded_families": sorted(EXCLUDE),
        "drift": fz.drift, "seconds": round(getattr(fz, "seconds", 0.0), 1), "surrogate": cc.surrogate_mode(), "surrogate_diffs_ignored": getattr(fz, "surrogate_diffs", 0),
    }
    (OUT / "fuzz_oplog.json").write_text(json.dumps({"seed": SEED, "log": fz.log}, indent=0, default=str), encoding="utf-8")
    (OUT / "fuzz_summary.json").write_text(json.dumps(summary, indent=1, default=str), encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "op_counts"}, default=str), flush=True)
    if fz.drift:
        print("DRIFT at log step %s (seed %d): %s" % (fz.drift["step"], SEED, fz.drift["first_diff"]), flush=True)
        print("op log: %s" % (OUT / "fuzz_oplog.json"), flush=True)
    check(fz.drift is None, "%d operations, %d syncs: replica canonical form equal to the master after every apply (0 drift)%s"
          % (fz.ops_done, summary["syncs"], "" if not fz.drift else "; %s" % fz.drift["first_diff"]))
    check(summary["syncs"] >= 1 and fz.canon_compares >= summary["syncs"], "a full canonical comparison ran after every apply (%d compares, %d syncs)"
          % (fz.canon_compares, summary["syncs"]))
    if not cc.surrogate_mode() and not replay:
        check(fz.ops_done >= N_OPS or fz.drift is not None, "requested operation count reached (%d/%d)" % (fz.ops_done, N_OPS))
        if N_OPS >= 300:
            check(summary["crossset_proved"] >= 1, "at least one Boolean over objects from different change sets recomputed equal on a replica clone (%d proved)" % summary["crossset_proved"])
    finish("CHANGESET FUZZ CHECK")


if not os.environ.get("CHANGESET_NO_MAIN"):
    main()
