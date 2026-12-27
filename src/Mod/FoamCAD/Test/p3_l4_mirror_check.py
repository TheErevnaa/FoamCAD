"""P3-L4 gate: region table + parameter registry mirror through the StateDelta; dry runs leave no residue.

Run: FoamCADCmd.exe Test/p3_l4_mirror_check.py   (foamcad is imported from src/, FoamApp from the build)
Compares the same command sequence run inline (Facade.execute on doc A) and scheduled (Scheduler over a
LoopbackExecutor, workers on replicas, doc B).
"""
import json
import os
import re
import sys
from uuid import uuid4

SRC = r"N:\FoamCAD\foamcad-src\src\Mod\FoamCAD"
sys.path.insert(0, SRC)
for n in tuple(sys.modules):
    if n == "foamcad" or n.startswith("foamcad."):
        del sys.modules[n]
import FoamApp
from foamcad.sched import state_mirror
from foamcad.sched.executors import LoopbackExecutor
from foamcad.sched.scheduler import Scheduler
from foamcad.replica.changeset_api import FoamAppApi
from foamcad.facade import Actor, Command, Facade, Source
from foamcad.facade.envelope import Quantity, ExecutionMode
from foamcad.capability import CapabilityRegistry
from foamcad.revision import RevisionGraph
from foamcad.revision.persistence import head_state, restore_head_state
from foamcad.semantic import RegionTable
from foamcad.param.registry import REGISTRY_ATTRIBUTE, registry_of

FAILS = []


def check(ok, what):
    print(("  [PASS] " if ok else "  [FAIL] ") + what)
    if not ok:
        FAILS.append(what)


def mm(v):
    return Quantity(float(v), "mm")


def make(tag):
    doc = FoamApp.newDocument("L4_%s_%s" % (tag, uuid4().hex[:5]))
    doc.UndoMode = 1
    box = doc.addObject("Part::Box", "Block")
    box.Length, box.Width, box.Height = 100.0, 60.0, 40.0
    doc.recompute()
    f = Facade(document=doc, graph=RevisionGraph(), regions=RegionTable(), capabilities=CapabilityRegistry.from_csv())
    for fam in state_mirror.families():
        fam.register_all(f)
    return doc, f


def cmd(f, op, mode=ExecutionMode.EXECUTE, **p):
    return Command(op, Actor.USER, Source.GUI, f.head, uuid4().hex, p, mode=mode)


def reg_rows(f):
    r = registry_of(f._regions)
    return None if r is None else json.dumps(r.to_dict(), sort_keys=True)


def normal(text, doc):
    """Names that legitimately differ between two independent runs (ids minted per run, the document name)."""
    if text is None:
        return None
    text = text.replace(doc.Name, "<DOC>")
    ids = {}
    for m in re.finditer(r"[a-z]+_[0-9A-Z]{26}", text):
        ids.setdefault(m.group(0), "<ID%d>" % len(ids))
    for k, v in ids.items():
        text = text.replace(k, v)
    text = re.sub(r"(Face\d+;)[0-9a-f]+", r"\1<ID>", text)
    return re.sub(r'(targets\\*": \{\\*"Block\\*": )\d+', r"\1<ID>", text)  # the object's own number in its document


def fingerprint(doc, f):
    rev = f._graph.get(f.head)
    return {
        "regions": normal(head_state(f._regions, f.head), doc),
        "params": normal(reg_rows(f), doc),
        "attrs": sorted(k for k in vars(f._regions) if k not in ("regions", "memberships")),
        "objs": sorted(o.Name for o in doc.Objects),
        "box": [round(doc.Block.Length.Value, 9), round(doc.Block.Width.Value, 9), round(doc.Block.Shape.Volume, 6)],
        "inv": sorted(rev.body_inventory),
        "params_rev": json.dumps(rev.parameter_values, sort_keys=True, default=str),
        "n_revisions": sum(1 for r in f._graph._revisions.values() if r.status.value != "discarded"),
    }


docA, fA = make("inline")
docB, fB = make("sched")
api = FoamAppApi(FoamApp)
queue = []
ex = LoopbackExecutor(api, workers=2, verify=True)
sch = Scheduler(fB, ex, post=queue.append)


def drain():
    while queue:
        queue.pop(0)()


def rid(name):
    """The region ids differ between the two runs, so a parameter can be `rid("Inlet")`: resolved per facade."""
    return lambda f: next(str(sid) for sid, r in f._regions.regions.items() if r.display_name == name)


def resolve(f, p):
    return {k: ([x(f) if callable(x) else x for x in v] if isinstance(v, list) else v(f) if callable(v) else v)
            for k, v in p.items()}


def both(op, mode=ExecutionMode.EXECUTE, **p):
    """Run `op` inline on A and scheduled on B; return (inline result, scheduled receipt)."""
    rA = fA.execute(cmd(fA, op, mode, **resolve(fA, p)))
    rB = sch.submit(cmd(fB, op, mode, **resolve(fB, p)))
    drain()
    return rA, rB


def status_of(rB):
    if rB.result:
        return rB.result.status.value
    print("      receipt:", rB.outcome, rB.detail[:600])
    return str(rB.outcome)


def same(label):
    a, b = fingerprint(docA, fA), fingerprint(docB, fB)
    bad = [k for k in a if a[k] != b[k]]
    check(not bad, f"{label}: inline == scheduled ({'all fields' if not bad else bad})")
    for k in bad:
        x, y = str(a[k]), str(b[k])
        i = next((j for j in range(min(len(x), len(y))) if x[j] != y[j]), min(len(x), len(y)))
        print(f"      {k} differs at {i}: A ...{x[max(0, i - 60):i + 80]!r}")
        print(f"      {k} differs at {i}: B ...{y[max(0, i - 60):i + 80]!r}")


def step(label, op, mode=ExecutionMode.EXECUTE, expect_ok=True, **p):
    rA, rB = both(op, mode, **p)
    check(rA.status.value == status_of(rB), f"{label}: status inline={rA.status.value} scheduled={status_of(rB)}")
    if expect_ok:
        check(rA.succeeded or mode is ExecutionMode.DRY_RUN, f"{label}: ok ({rA.message[:80]})")
    same(label)
    return rA, rB


print("== 1. dry runs on a fresh table leave no residue (inline and scheduled)")
before_a, before_b = fingerprint(docA, fA), fingerprint(docB, fB)
jA, jB = len(fA.journal), len(fB.journal)
for op, p in (("PARAM.REGISTER", dict(name="Dry length", value=mm(100))),
              ("SEM.SURFACE.CREATE", dict(name="DryFace", role="inlet", members=["Block.Face1"]))):
    rA, rB = both(op, ExecutionMode.DRY_RUN, **p)
    check(rA.status.value == status_of(rB), f"dry {op}: inline={rA.status.value} scheduled={status_of(rB)}")
fa, fb = fingerprint(docA, fA), fingerprint(docB, fB)
for k in before_a:
    check(fa[k] == before_a[k], f"dry runs: inline {k} unchanged")
    check(fb[k] == before_b[k], f"dry runs: scheduled {k} unchanged")
check(REGISTRY_ATTRIBUTE not in vars(fA._regions) and REGISTRY_ATTRIBUTE not in vars(fB._regions),
      "dry PARAM.REGISTER did not park a registry attribute on the table")
check(docA.getObject("FoamCADSemantics") is None and docB.getObject("FoamCADSemantics") is None,
      "dry runs wrote no names undo record")

print("== 2. parameter registry mirrors through the StateDelta")
step("register length", "PARAM.REGISTER", name="Block length", value=mm(100), minimum=mm(10), maximum=mm(400))
step("register width", "PARAM.REGISTER", name="Block width", value=Quantity(0.06, "m"))
step("register aspect (formula)", "PARAM.REGISTER", name="Aspect", formula="block_length / block_width")
step("bind length", "PARAM.BIND.PROPERTY", parameter="block_length", object="Block", property="Length")
step("bind width", "PARAM.BIND.PROPERTY", parameter="block_width", object="Block", property="Width")
check(registry_of(fB._regions) is not None and len(registry_of(fB._regions)) == 3,
      "master registry holds 3 parameters after adopt")
step("set length 130", "PARAM.SET", parameter="block_length", value=mm(130))
step("dry PARAM.SET 200", "PARAM.SET", ExecutionMode.DRY_RUN, parameter="block_length", value=mm(200))
step("regenerate 150", "PARAM.REGENERATE", values={"block_length": mm(150)})
check(abs(docB.Block.Length.Value - 150.0) < 1e-9 and abs(docA.Block.Length.Value - 150.0) < 1e-9,
      "PARAM.REGENERATE moved the box to 150 mm inline and on the scheduled master")
step("unregister aspect", "PARAM.UNREGISTER", parameter="aspect")
check(len(registry_of(fB._regions)) == 2, "master registry holds 2 parameters after unregister")

print("== 3. region table mirrors through the StateDelta")
faces = ["Block.Face%d" % i for i in range(1, 7)]
step("surface Inlet", "SEM.SURFACE.CREATE", name="Inlet", role="inlet", members=[faces[0]])
step("surface Walls", "SEM.SURFACE.CREATE", name="Walls", role="wall", members=faces[1:])
step("volume Air", "SEM.VOLUME.CREATE", name="Air", role="fluid_volume", members=["Block"])
step("rename display", "SEM.RENAME.DISPLAY", region=rid("Inlet"), name="Inlet main")
step("classify walls", "SEM.SURFACE.CLASSIFY", region=rid("Walls"), role="wall")
step("save selection", "SEM.SELECTION.SAVE", name="sides", members=faces[1:3])
check(getattr(fB._regions, "selections", None) is not None and getattr(fA._regions, "selections", None) is not None,
      "the named-selection library (parked on the region table) is on the master after adopt")
step("split walls", "SEM.SURFACE.SPLIT", region=rid("Walls"), members=[faces[1]], name="Side")
step("add member", "SEM.SURFACE.ADD_MEMBER", region=rid("Side"), members=[faces[1]], expect_ok=False)
step("merge back", "SEM.SURFACE.MERGE", into=rid("Walls"), regions=[rid("Side")], expect_ok=False)
step("dry surface Extra", "SEM.SURFACE.CREATE", ExecutionMode.DRY_RUN, name="Extra", role="outlet",
     members=[faces[0]])
check(len(fB._regions.regions) == len(fA._regions.regions) and "Extra" not in [r.display_name for r in fB._regions.regions.values()],
      "dry SEM create added no region")
step("regenerate 170 with names", "PARAM.REGENERATE", values={"block_length": mm(170)}, expect_ok=False)

print("== 4. round trip of __foamcad_parameters__ through head_state")
txt = head_state(fB._regions, fB.head)
probe = RegionTable()
restore_head_state(probe, txt, fB.head)
check(head_state(probe, fB.head) == txt, "head_state -> restore_head_state -> head_state is a fixed point")
check(json.dumps(registry_of(probe).to_dict(), sort_keys=True) == reg_rows(fB), "registry rows survive the round trip")
exported = state_mirror.export_state(fB)
check(exported["regions"] == txt, "export_state carries the whole head_state (registry included)")
wf = state_mirror.build_facade(exported, docB)
check(reg_rows(wf) == reg_rows(fB), "a worker facade rebuilt from the state has the same registry")
check(head_state(wf._regions, wf.head) == txt, "...and the same region text")

print("== 5. a refused command leaves the master registry alone")
rA, rB = both("PARAM.SET", parameter="block_length", value=mm(9999))
check(rA.status.value == status_of(rB) and not rA.succeeded, f"out-of-range set refused identically ({status_of(rB)})")
same("refused PARAM.SET")

print("== 6. FOAMCAD_EXECUTION=inline: submit equals execute")
os.environ["FOAMCAD_EXECUTION"] = "inline"
docC, fC = make("envinline")
sch2 = Scheduler(fC, LoopbackExecutor(api, workers=1, verify=True), post=lambda fn: fn())
seen = []
rc = sch2.submit(cmd(fC, "PARAM.REGISTER", name="Block length", value=mm(100)), then=seen.append)
check(rc.done and seen and seen[0].succeeded, "inline mode: receipt done and then() ran before submit returned")
check(len(registry_of(fC._regions)) == 1, "inline mode: registry written on the master directly")
del os.environ["FOAMCAD_EXECUTION"]

print("== 7. the master's registry moves while a worker computes: the stale result is re-run, not merged")
docD, fD = make("stale")
exD = LoopbackExecutor(api, workers=1, verify=True, deferred=True)
qD = []
schD = Scheduler(fD, exD, post=qD.append)
fD.execute(cmd(fD, "PARAM.REGISTER", name="Slow one", value=mm(10)))
r1 = schD.submit(cmd(fD, "PARAM.SET", parameter="slow_one", value=mm(30)))
check(not r1.done, "the routed PARAM.SET is in flight (deferred worker)")
inline = fD.execute(cmd(fD, "PARAM.REGISTER", name="Fast one", value=mm(20)))   # master moves under the worker
check(inline.succeeded, "the master registered another parameter meanwhile")
for _ in range(8):
    exD.complete_all()
    while qD:
        qD.pop(0)()
    if r1.done:
        break
names = sorted(r["export_name"] for r in registry_of(fD._regions).to_dict()["parameters"])
check(r1.done and r1.result is not None and r1.result.succeeded,
      f"the stale task finished after a re-run ({r1.outcome}, rebases={r1.rebases})")
check(names == ["fast_one", "slow_one"], f"both parameters are in the master registry: {names}")
vals = {r["export_name"]: r["value"] for r in registry_of(fD._regions).to_dict()["parameters"]}
check(vals.get("slow_one") == 30.0 and vals.get("fast_one") == 20.0, f"neither write was lost: {vals}")

print("\nRESULT:", "PASS" if not FAILS else "FAIL %d: %s" % (len(FAILS), FAILS))
