# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-015 W4 N9-29 (M6): sample >= 60 distinct facade failure paths and score each message.

Four-part rule: a refusal names (1) the OPERATION, (2) the TARGET (object/parameter/face it concerns),
(3) the FAILED CONDITION, (4) a NEXT ACTION (what to give or do). Scoring is a declared heuristic
(see N9-29/ORACLE.md); the table is written under the folder given by FOAMCAD_DIAG_OUT.
Route: headless facade (FoamCADCmd), the same Facade.execute path the GUI commands use.
"""
import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from a7_env import Env, V, check, finish, mm, deg  # noqa: E402

import FoamApp  # noqa: E402
import Part  # noqa: E402

MIN_SAMPLES = 60

_COND = re.compile(r"(must|not |cannot|can't|could not|couldn't|does not|doesn't|refus|invalid|exceed|missing|"
                   r"requires?|unknown|fail|unsupported|empty|outside|beyond|same|zero|negative|only|needs?|"
                   r"still opening|closed|stale|out of range|no such|no object|no edges|no faces)", re.I)
_ACT = re.compile(r"(\bpass\b|\bgive\b|\buse\b|\bchoose\b|\bselect\b|\bcheck\b|\bretry\b|\btry\b|accepted:|supported|"
                  r"must be|one of|\breduce\b|\bincrease\b|\bspecify\b|e\.g\.|\bprovide\b|re-read|\bopen\b|\bcreate\b|"
                  r"\badd\b|\bpick\b|\bset\b|\blower\b|\braise\b|\binstead\b|\bfirst\b|\bbefore\b|\bsmaller\b|"
                  r"\blarger\b|\bsmaller\b|\bshorter\b|\bremove\b|\bchange\b)", re.I)


def build_env():
    env = Env("DiagSample")
    for modname in ("foamcad.cfd.handlers", "foamcad.naming.handlers", "foamcad.prep.handlers", "foamcad.publish.handlers"):
        try:  # the other handler families a Document Create / Import / Defeature / Surface op needs
            __import__(modname)
            sys.modules[modname].register_all(env.facade)
        except Exception as exc:  # noqa: BLE001 - recorded, the sample then shows the op as unregistered
            print("  [note] %s not registered: %s" % (modname, exc))
    blk = env.doc.addObject("Part::Feature", "Block")
    blk.Shape = Part.makeBox(40, 40, 20)
    blk2 = env.doc.addObject("Part::Feature", "Block2")
    blk2.Shape = Part.makeBox(10, 10, 10, V(100, 0, 0))
    cyl = env.doc.addObject("Part::Feature", "Cyl")
    cyl.Shape = Part.makeCylinder(5, 20, V(0, 100, 0))
    ln = env.doc.addObject("Part::Feature", "Line1")
    ln.Shape = Part.makeLine(V(0, 0, 0), V(10, 0, 0))
    env.doc.recompute()
    return env


M = mm
CASES = [
    # (label, op, params)
    ("unknown parameter", "CAD.FILLET", dict(base="Block", edges=[1], radius=M(2), colour="red")),
    ("missing required base", "CAD.FILLET", dict(edges=[1], radius=M(2))),
    ("missing required thickness", "CAD.SHELL", dict(base="Block", faces=[1])),
    ("bare number for length", "CAD.SHELL", dict(base="Block", faces=[1], thickness=3)),
    ("negative thickness", "CAD.SHELL", dict(base="Block", faces=[1], thickness=M(-3))),
    ("zero radius fillet", "CAD.FILLET", dict(base="Block", edges=[1], radius=M(0))),
    ("NaN length", "CAD.FILLET", dict(base="Block", edges=[1], radius=M(float("nan")))),
    ("absurd length 1e12", "CAD.PRIMITIVE.CREATE", dict(kind="box", length=M(1e12), width=M(1), height=M(1))),
    ("bad primitive kind", "CAD.PRIMITIVE.CREATE", dict(kind="pyramid", length=M(1))),
    ("name too long", "CAD.PRIMITIVE.CREATE", dict(kind="box", name="x" * 400, length=M(1), width=M(1), height=M(1))),
    ("edge index zero", "CAD.FILLET", dict(base="Block", edges=[0], radius=M(1))),
    ("edge index as text", "CAD.FILLET", dict(base="Block", edges=["Edge1"], radius=M(1))),
    ("edge index out of range", "CAD.FILLET", dict(base="Block", edges=[99], radius=M(1))),
    ("face index out of range", "CAD.SHELL", dict(base="Block", faces=[99], thickness=M(2))),
    ("unknown object", "CAD.FILLET", dict(base="Nope", edges=[1], radius=M(1))),
    ("unknown object shell", "CAD.SHELL", dict(base="Ghost", faces=[1], thickness=M(1))),
    ("boolean same object", "CAD.BOOLEAN.CUT", dict(base="Block", tool="Block")),
    ("boolean no tool", "CAD.BOOLEAN.CUT", dict(base="Block")),
    ("boolean extra key tools", "CAD.BOOLEAN.CUT", dict(base="Block", tool="Block2", tools=["Block2"])),
    ("boolean unknown tool", "CAD.BOOLEAN.CUT", dict(base="Block", tool="Zed")),
    ("chamfer no edges", "CAD.CHAMFER", dict(base="Block", distance=M(1))),
    ("chamfer too big", "CAD.CHAMFER", dict(base="Block", edges=[1], distance=M(500))),
    ("chamfer bad mode", "CAD.CHAMFER", dict(base="Block", edges=[1], distance=M(1), mode="round")),
    ("fillet too big", "CAD.FILLET", dict(base="Block", edges=[1], radius=M(900))),
    ("fillet no edges no faces", "CAD.FILLET", dict(base="Block", radius=M(1))),
    ("fillet bad method", "CAD.FILLET", dict(base="Block", edges=[1], radius=M(1), method="magic")),
    ("fillet bool as text", "CAD.FILLET", dict(base="Block", edges=[1], radius=M(1), propagate="maybe")),
    ("shell too thick", "CAD.SHELL", dict(base="Block", faces=[1], thickness=M(100))),
    ("shell on a line", "CAD.SHELL", dict(base="Line1", faces=[1], thickness=M(1))),
    ("hole bad type", "CAD.HOLE", dict(base="Block", face="Face1", hole_type="octagonal", diameter=M(3))),
    ("hole face missing", "CAD.HOLE", dict(base="Block", hole_type="simple", diameter=M(3))),
    ("hole bad face name", "CAD.HOLE", dict(base="Block", face="Face99", diameter=M(3))),
    ("hole bigger than face", "CAD.HOLE", dict(base="Block", face="Face1", diameter=M(500), through=True)),
    ("hole negative diameter", "CAD.HOLE", dict(base="Block", face="Face1", diameter=M(-4))),
    ("pad without profile", "CAD.PAD", dict(length=M(5))),
    ("pad profile unknown", "CAD.PAD", dict(profile="NoSketch", length=M(5))),
    ("pad bad end condition", "CAD.PAD", dict(profile="Block", length=M(5), end_condition="forever")),
    ("pad on a solid", "CAD.PAD", dict(profile="Block", length=M(5))),
    ("pull no faces", "DIRECT.PULL.PLANAR", dict(base="Block", distance=M(5))),
    ("pull face out of range", "DIRECT.PULL.PLANAR", dict(base="Block", seed=42, distance=M(5))),
    ("pull cylinder face planar", "DIRECT.PULL.PLANAR", dict(base="Cyl", seed=1, distance=M(5))),
    ("pull bad intent", "DIRECT.PULL.PLANAR", dict(base="Block", seed=1, distance=M(5), intent="everything")),
    ("pull bad policy", "DIRECT.PULL.PLANAR", dict(base="Block", seed=1, distance=M(5), result_policy="vanish")),
    ("pull collapses solid", "DIRECT.PULL.PLANAR", dict(base="Block", seed=1, distance=M(-500))),
    ("pull target body unknown", "DIRECT.PULL.PLANAR", dict(base="Block", seed=1, distance=M(5), target_body="Zzz")),
    ("move face unknown base", "DIRECT.MOVE.FACE", dict(base="Nope", seed=1, distance=M(5))),
    ("move face no motion", "DIRECT.MOVE.FACE", dict(base="Block", seed=1)),
    ("linear pattern no spacing", "CAD.PATTERN.LINEAR", dict(base="Block", count=3)),
    ("linear pattern count 0", "CAD.PATTERN.LINEAR", dict(base="Block", count=0, spacing=M(5))),
    ("linear pattern bad axis", "CAD.PATTERN.LINEAR", dict(base="Block", count=3, spacing=M(5), axis="Q")),
    ("linear pattern circular key", "CAD.PATTERN.LINEAR", dict(base="Block", count=3, spacing=M(5), angle=deg(30))),
    ("import missing file", "DOC.IMPORT.STEP", dict(path="C:/definitely/not/here.step")),
    ("import scale zero", "DOC.IMPORT.STEP", dict(path="x.step", scale=0)),
    ("defeature no rules", "PREP.DEFEATURE.RULE", dict(target="Block")),
    ("defeature unknown target", "PREP.DEFEATURE.RULE", dict(target="Zzz", max_hole_diameter=M(3))),
    ("defeature bad policy", "PREP.DEFEATURE.RULE", dict(target="Block", max_hole_diameter=M(3), policy="yolo")),
    ("surface create no name", "SEM.SURFACE.CREATE", dict(members=["Block.Face1"])),
    ("surface bad export name", "SEM.SURFACE.CREATE", dict(name="Inlet A", export_name="Bad Name!", members=["Block.Face1"])),
    ("surface bad role", "SEM.SURFACE.CREATE", dict(name="In", role="teleporter", members=["Block.Face1"])),
    ("surface unknown member", "SEM.SURFACE.CREATE", dict(name="In", members=["Nope.Face1"])),
    ("visibility bad flag", "CAD.VISIBILITY.SET", dict(objects=["Block"], visible="yes please")),
    ("visibility unknown object", "CAD.VISIBILITY.SET", dict(objects=["Nope"], visible=False)),
    ("appearance nothing to set", "CAD.APPEARANCE.SET", dict(objects=["Block"])),
    ("appearance transparency 400", "CAD.APPEARANCE.SET", dict(objects=["Block"], transparency=400)),
    ("appearance bad colour", "CAD.APPEARANCE.SET", dict(objects=["Block"], color="plaid")),
    ("feature set no property", "CAD.FEATURE.SET", dict(object="Block", property="Length", value=5)),
    ("feature set unknown object", "CAD.FEATURE.SET", dict(object="Nope", property="Placement", value=1)),
    ("subtract obstacle same", "CFD.SUBTRACT_OBSTACLE", dict(enclosure="Block", obstacle="Block")),
    ("subtract obstacle unknown", "CFD.SUBTRACT_OBSTACLE", dict(enclosure="Block", obstacle="Nope")),
    ("subtract obstacle missing", "CFD.SUBTRACT_OBSTACLE", dict(enclosure="Block")),
    ("unregistered operation", "CAD.NOT.A.THING", dict()),
    ("datum bad kind", "CAD.DATUM.CREATE", dict(kind="x", name="D")),
    ("datum plane no reference", "CAD.DATUM.CREATE", dict(kind="plane", name="D")),
    ("sketch unknown plane", "CAD.SKETCH.CREATE", dict(plane="QQ", name="S")),
    ("move body unknown object", "DIRECT.MOVE.BODY", dict(base="Nope", position=(M(1), M(0), M(0)))),
    ("move body no motion", "DIRECT.MOVE.BODY", dict(base="Block")),
    ("variable fillet order", "CAD.FILLET.VARIABLE",
     dict(base="Block", edges=[1], radius_start=M(1), radius_end=M(3),
          stations=[{"at": 0.7, "radius": M(2)}, {"at": 0.3, "radius": M(2)}])),
    ("fill round planar", "DIRECT.FILL.ROUND", dict(base="Block", seed=1, intent="tangent_chain")),
]


def score(op, params, message):
    msg = message or ""
    tail = op.split(".")[-1].lower()
    has_op = op in msg or (len(tail) > 3 and tail in msg.lower().replace("_", "").replace(" ", ""))
    values = []
    for k, v in params.items():
        values.append(str(k))
        if isinstance(v, str):
            values.append(v.split(".")[0])
    has_target = any(re.search(r"(?<![A-Za-z0-9_])" + re.escape(t) + r"(?![A-Za-z0-9_])", msg)
                     for t in values if len(t) > 1) or bool(re.search(r"'[^']+'|\"[^\"]+\"|\bFace\d+|\bEdge\d+", msg))
    return {"operation": has_op, "target": has_target, "condition": bool(_COND.search(msg)),
            "action": bool(_ACT.search(msg))}


def main():
    env = build_env()
    rows = []
    for label, op, params in CASES:
        before = sorted(o.Name for o in env.doc.Objects)
        try:
            r = env.run(op, quiet=True, **params)
            ok, msg, code = r.succeeded, r.message or "", getattr(r, "error_code", "")
            guidance = r.recovery.guidance if getattr(r, "recovery", None) else ""
        except Exception as exc:  # noqa: BLE001 - an escaping exception is itself a finding
            ok, msg, code, guidance = False, "RAISED %s: %s" % (type(exc).__name__, exc), "RAISED", ""
        unchanged = sorted(o.Name for o in env.doc.Objects) == before
        s = score(op, params, msg + " " + guidance if guidance and "no mutation" not in guidance else msg)
        rows.append({"label": label, "op": op, "succeeded": ok, "message": msg, "error_code": code,
                     "guidance": guidance, "model_unchanged": unchanged, "score": sum(s.values()), "parts": s})
    refused = [r for r in rows if not r["succeeded"]]
    for r in rows:
        if r["succeeded"]:
            print("  [note] unexpectedly succeeded: %s (%s)" % (r["label"], r["op"]))
    print("sampled failure paths: %d refused of %d cases" % (len(refused), len(rows)))
    check(len(refused) >= MIN_SAMPLES, "at least %d distinct failure paths refused (got %d)" % (MIN_SAMPLES, len(refused)))
    check(all(r["model_unchanged"] for r in refused), "every refusal left the model unchanged")
    check(not any(r["error_code"] == "RAISED" for r in rows), "no refusal escaped as a raw exception")
    full = sum(1 for r in refused if r["score"] == 4)
    print("four-part score: %d/%d messages score 4/4; mean %.2f" % (
        full, len(refused), sum(r["score"] for r in refused) / max(1, len(refused))))
    for r in sorted(refused, key=lambda r: r["score"]):
        print("  [%d/4 %s] %-30s %s :: %s" % (
            r["score"], "".join(k[0] if v else "-" for k, v in r["parts"].items()), r["label"], r["op"],
            r["message"][:170].replace("\n", " ")))
    out = os.environ.get("FOAMCAD_DIAG_OUT")
    if out:
        folder = Path(out)
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "diagnostic-sample.json").write_text(json.dumps(rows, indent=1), encoding="utf-8")
    threshold = float(os.environ.get("FOAMCAD_DIAG_MIN_FULL", "0"))
    check(full / max(1, len(refused)) >= threshold,
          "share of 4/4 messages %.2f >= required %.2f" % (full / max(1, len(refused)), threshold))
    finish("w4_diag_sample")


main()
