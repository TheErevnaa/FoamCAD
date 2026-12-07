"""Invalid parameters are refused cleanly, never crash (IF-01, IF-04, IF-10, IF-12).

The robustness audit's fuzz corpus (Plan/artifacts/improvement-audit-20260927/
F-robustness-quality/harness/audit_qa_fuzz1.py) crashed FoamCADCmd outright on
DIRECT.SHELL thickness=NaN and DIRECT.PULL.PLANAR distance=NaN/inf, committed
no-op shells and a 1e9 mm pull, leaked a raw int() error, and let an unknown
command raise instead of returning a failure envelope.

A segfault takes the whole interpreter with it, so each case runs in its own
FoamCADCmd subprocess and the parent judges the exit status and the one
RESULT line the child prints. Run under foamcadcmd:
  foamcadcmd Test/param_fuzz_check.py
"""
import os
import subprocess
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_HERE))

import FoamApp  # noqa: E402

from foamcad.agent.discovery import register_families  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Quantity, Source  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

nan, inf = float("nan"), float("inf")


def q(value):
    return Quantity(float(value), "mm")


# (label, command, params, expected outcome, text the message/warning must contain)
# "Box" is a 20 x 20 x 10 box; Face6 is its top.
CASES = [
    ("fillet r=-1", "CAD.FILLET", dict(base="Box", radius=q(-1)), "refused", "positive"),
    ("fillet r=0", "CAD.FILLET", dict(base="Box", radius=q(0)), "refused", "positive"),
    ("fillet r=nan", "CAD.FILLET", dict(base="Box", radius=q(nan)), "refused", "finite"),
    ("fillet r=inf", "CAD.FILLET", dict(base="Box", radius=q(inf)), "refused", "finite"),
    ("shell t=0", "DIRECT.SHELL", dict(base="Box", faces=[6], thickness=q(0)), "refused", "positive"),
    ("shell t=nan", "DIRECT.SHELL", dict(base="Box", faces=[6], thickness=q(nan)), "refused", "finite"),
    ("shell t=25", "DIRECT.SHELL", dict(base="Box", faces=[6], thickness=q(25)), "refused", ""),
    ("shell all faces", "DIRECT.SHELL", dict(base="Box", faces=[1, 2, 3, 4, 5, 6], thickness=q(1)),
     "refused", ""),
    ("pull d=nan", "DIRECT.PULL.PLANAR", dict(base="Box", faces=[6], distance=q(nan)), "refused", "finite"),
    ("pull d=inf", "DIRECT.PULL.PLANAR", dict(base="Box", faces=[6], distance=q(inf)), "refused", "finite"),
    ("pull d=-inf nested", "DIRECT.MOVE.BODY", dict(base="Box", position=[q(0), q(-inf), q(0)]),
     "refused", "finite"),
    ("pull d=1e9", "DIRECT.PULL.PLANAR", dict(base="Box", faces=[6], distance=q(1e9)), "refused",
     "out of range"),
    ("pull faces=['x']", "DIRECT.PULL.PLANAR", dict(base="Box", faces=["x"], distance=q(1)),
     "refused", "integer indices"),
    ("pull unknown key", "DIRECT.PULL.PLANAR", dict(base="Box", faces=[6], distnace=q(1)),
     "refused", "does not accept"),
    ("fuse base==tool", "CAD.BOOLEAN.FUSE", dict(base="Box", tool="Box"), "refused", "same object"),
    ("cut base==tool", "CAD.BOOLEAN.CUT", dict(base="Box", tool="Box"), "refused", "same object"),
    ("box length=nan", "CAD.PRIMITIVE.CREATE", dict(kind="box", length=q(nan), width=q(1), height=q(1)),
     "refused", "finite"),
    ("edge round d=-2", "DIRECT.PULL.EDGE_ROUND", dict(base="Box", edges=[1], distance=q(-2)),
     "refused", "positive"),
    ("unknown command", "NO.SUCH.COMMAND", dict(), "refused", "no handler"),
    # IF-10: every family refuses a mistyped key, not only CAD/DIRECT.
    ("prep unknown key", "PREP.HEAL", dict(target="Box", tolerence=q(0.1)), "refused", "does not accept"),
    ("cfd unknown key", "CFD.ENCLOSURE.BOX", dict(around=["Box"], marigns=q(5)), "refused", "does not accept"),
    ("pub unknown key", "PUB.GENERATE_MANIFEST", dict(outptu_dir="x"), "refused", "does not accept"),
    # Controls: valid requests still succeed.
    ("control fillet r=1", "CAD.FILLET", dict(base="Box", radius=q(1), edges=[1]), "ok", ""),
    ("control shell t=1", "DIRECT.SHELL", dict(base="Box", faces=[6], thickness=q(1)), "ok", ""),
    ("control pull d=5", "DIRECT.PULL.PLANAR", dict(base="Box", faces=[6], distance=q(5)), "ok", ""),
    # IA-A-01 stage 2 (ISSUE-25): a pull next to rounds re-applies them and
    # commits (the slab-plus-warning of IA-A-02 is only the fallback now).
    ("pull beside fillets", "DIRECT.PULL.PLANAR", "FILLETED", "ok", ""),
]


def _child(index):
    label, cid, params, _, _ = CASES[index]
    doc = FoamApp.newDocument("param_fuzz")
    graph = RevisionGraph(root_actor="user")
    facade = Facade(graph=graph, regions=RegionTable(), capabilities=CapabilityRegistry.from_csv(),
                    journal=OperationJournal(), document=doc)
    register_families(facade)
    counter = [0]

    def run(command_id, **p):
        counter[0] += 1
        return facade.execute(Command(command_id=command_id, actor=Actor.USER, source=Source.GUI,
                                      expected_revision=graph.head,
                                      idempotency_key="fuzz-%d" % counter[0], params=p))

    box = run("CAD.PRIMITIVE.CREATE", kind="box", length=q(20), width=q(20), height=q(10))
    assert box.succeeded and box.created[0].identifier == "Box", box.message
    if params == "FILLETED":
        top_edges = [i for i, e in enumerate(doc.getObject("Box").Shape.Edges, 1)
                     if all(abs(v.Point.z - 10) < 1e-9 for v in e.Vertexes)]
        rounded = run("CAD.FILLET", base="Box", radius=q(2), edges=top_edges)
        assert rounded.succeeded, rounded.message
        name = rounded.created[0].identifier
        top = max(range(len(doc.getObject(name).Shape.Faces)),
                  key=lambda i: doc.getObject(name).Shape.Faces[i].CenterOfMass.z) + 1
        params = dict(base=name, faces=[top], distance=q(3))
    before = graph.head
    result = run(cid, **params)
    outcome = "ok" if result.succeeded else "refused"
    if not result.succeeded and graph.head != before:
        outcome = "refused_but_head_moved"
    text = " ".join([result.message or ""] + list(result.warnings or ())).replace("|", "/")
    print("RESULT|%d|%s|%s" % (index, outcome, text[:300]), flush=True)


def _parent():
    exe = Path(FoamApp.getHomePath()) / "bin" / ("FoamCADCmd.exe" if os.name == "nt" else "FoamCADCmd")
    ok_all = True
    for index, (label, _, _, expected, needle) in enumerate(CASES):
        env = dict(os.environ, FOAMCAD_PARAM_FUZZ_CASE=str(index))
        proc = subprocess.run([str(exe), str(Path(__file__).resolve())], env=env,
                              capture_output=True, text=True, errors="replace", timeout=300)
        line = next((l for l in proc.stdout.splitlines() if l.startswith("RESULT|")), None)
        if line is None:
            ok, detail = False, "no result, exit %s (crash?)" % proc.returncode
        else:
            _, _, outcome, text = line.split("|", 3)
            ok = outcome == expected and needle.lower() in text.lower()
            detail = "%s: %s" % (outcome, text[:160])
        ok_all &= ok
        print("  [%s] %-22s expected %-7s -> %s" % ("PASS" if ok else "FAIL", label, expected, detail))
    print("")
    print("PARAM FUZZ CHECK: %s" % ("ALL CHECKS PASSED" if ok_all else "FAILED"))
    raise SystemExit(0 if ok_all else 1)


if "FOAMCAD_PARAM_FUZZ_CASE" in os.environ:
    _child(int(os.environ["FOAMCAD_PARAM_FUZZ_CASE"]))
else:
    _parent()
