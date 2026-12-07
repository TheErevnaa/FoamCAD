# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2547: the FoamScan propeller (P4-weak-20261112d syn_propeller_10, 07_fit; CAD steps only, values in mm) fused
into one Body that read back invalid from STEP. Cause: CAD.CURVE.COMPOSITE stamped its 1e-3 mm join tolerance on the
whole hub profile, the revolved hub carried it, and the hub/blade fuse at a grazing blade root came out valid in memory
but not after the STEP round trip. Now the composite gets the tolerance its joints need.

Checks: the composite hub profile and the revolved hub carry under 1e-6 mm; the hub + 3-blade Body (and hub + one
blade) export through geometry_export_step with the round trip passing.

Run:  FoamCADCmd Test/bug2547_propeller_export_check.py
"""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import FoamApp  # noqa: E402

from foamcad.agent.handoff import export_document_step  # noqa: E402
from foamcad.cad import register_all  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Quantity, Source  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

_STEPS = json.loads(
    "[[\"CAD.CURVE.CREATE\",{\"kind\":\"polyline\",\"name\":\"hub_prof0\",\"closed\":false,\"points\":[[0.0,0.0,0.0],[18.94086,0."
    "0,0.0],[18.94086,0.0,19.941759]]}],[\"CAD.CURVE.CREATE\",{\"kind\":\"spline\",\"name\":\"hub_prof1\",\"closed\":false,\"pol"
    "es\":[[18.94086,0.0,19.941759],[18.94086,0.0,24.150495],[18.94086,0.0,28.359231],[17.556047,0.0,32.567968]],\"de"
    "gree\":3,\"knots\":[0,1],\"mults\":[4,4]}],[\"CAD.CURVE.CREATE\",{\"kind\":\"spline\",\"name\":\"hub_prof2\",\"closed\":false,\""
    "poles\":[[17.556047,0.0,32.567968],[16.325103,0.0,36.309066],[14.561215,0.0,40.050165],[10.120019,0.0,43.791264"
    "]],\"degree\":3,\"knots\":[0,1],\"mults\":[4,4]}],[\"CAD.CURVE.CREATE\",{\"kind\":\"spline\",\"name\":\"hub_prof3\",\"closed\":f"
    "alse,\"poles\":[[10.120019,0.0,43.791264],[8.45457,0.0,45.194176],[6.237163,0.0,46.597088],[4.295735,0.0,48.0]],"
    "\"degree\":3,\"knots\":[0,1],\"mults\":[4,4]}],[\"CAD.CURVE.CREATE\",{\"kind\":\"polyline\",\"name\":\"hub_prof4\",\"closed\":fa"
    "lse,\"points\":[[4.295735,0.0,48.0],[0.0,0.0,48.0],[0.0,0.0,0.0]]}],[\"CAD.CURVE.COMPOSITE\",{\"name\":\"hub_profile\""
    ",\"sources\":[\"hub_prof0\",\"hub_prof1\",\"hub_prof2\",\"hub_prof3\",\"hub_prof4\"]}],[\"CAD.REVOLVE\",{\"name\":\"P_hub\",\"pro"
    "file\":\"hub_profile\",\"axis\":\"Z\"}],[\"CAD.CURVE.CREATE\",{\"kind\":\"spline\",\"name\":\"blade_s0\",\"closed\":false,\"poles\""
    ":[[4.735215,10.754615,34.336543],[4.735215,6.789481,32.825874],[4.735215,1.347021,30.041854],[4.735215,-4.3534"
    "68,25.985997],[4.735215,-7.683922,22.885733],[4.735215,-9.838099,19.738846],[4.735215,-10.988227,16.9316],[4.7"
    "35215,-11.286993,14.776779],[4.735215,-10.849933,13.489372],[4.735215,-9.840962,13.271953],[4.735215,-8.375689"
    ",14.212836],[4.735215,-6.421036,16.182846],[4.735215,-3.968211,19.018942],[4.735215,-0.885147,22.376655],[4.73"
    "5215,3.82392,27.464244],[4.735215,7.926112,31.643029],[4.735215,10.754615,34.336543]],\"degree\":3,\"knots\":[0.0,"
    "0.125,0.1875,0.25,0.3125,0.375,0.4375,0.5,0.5625,0.625,0.6875,0.75,0.8125,0.875,1.0],\"mults\":[4,1,1,1,1,1,1,1,"
    "1,1,1,1,1,1,4]}],[\"CAD.CURVE.CREATE\",{\"kind\":\"spline\",\"name\":\"blade_s1\",\"closed\":false,\"poles\":[[22.166989,19."
    "633202,38.87398],[22.166989,13.490747,36.301246],[22.166989,4.721057,31.870718],[22.166989,-5.007742,25.787505"
    "],[22.166989,-11.039989,21.308684],[22.166989,-15.485891,16.966876],[22.166989,-18.396848,13.222251],[22.16698"
    "9,-19.832564,10.445237],[22.166989,-19.848557,8.888679],[22.166989,-18.572418,8.781645],[22.166989,-16.120147,"
    "10.216645],[22.166989,-12.508085,13.035701],[22.166989,-7.801926,17.033929],[22.166989,-1.985267,21.797361],[2"
    "2.166989,6.879555,29.021159],[22.166989,14.481265,34.993605],[22.166989,19.633202,38.87398]],\"degree\":3,\"knots"
    "\":[0.0,0.125,0.1875,0.25,0.3125,0.375,0.4375,0.5,0.5625,0.625,0.6875,0.75,0.8125,0.875,1.0],\"mults\":[4,1,1,1,1"
    ",1,1,1,1,1,1,1,1,1,4]}],[\"CAD.CURVE.CREATE\",{\"kind\":\"spline\",\"name\":\"blade_s2\",\"closed\":false,\"poles\":[[62.841"
    "129,22.181416,36.527412],[62.841129,15.652506,34.523124],[62.841129,6.192468,30.945082],[62.841129,-4.520932,2"
    "5.879506],[62.841129,-11.301702,22.085172],[62.841129,-16.497495,18.317777],[62.841129,-20.087245,15.038279],["
    "62.841129,-22.063272,12.603442],[62.841129,-22.436636,11.260894],[62.841129,-21.278682,11.213988],[62.841129,-"
    "18.669729,12.527956],[62.841129,-14.643458,15.034407],[62.841129,-9.285625,18.514838],[62.841129,-2.639083,22."
    "546884],[62.841129,7.536388,28.565091],[62.841129,16.269221,33.430965],[62.841129,22.181416,36.527412]],\"degre"
    "e\":3,\"knots\":[0.0,0.125,0.1875,0.25,0.3125,0.375,0.4375,0.5,0.5625,0.625,0.6875,0.75,0.8125,0.875,1.0],\"mults\""
    ":[4,1,1,1,1,1,1,1,1,1,1,1,1,1,4]}],[\"CAD.CURVE.CREATE\",{\"kind\":\"spline\",\"name\":\"blade_s3\",\"closed\":false,\"pole"
    "s\":[[113.683804,17.747271,30.626382],[113.683804,12.587558,30.264214],[113.683804,5.085759,29.103488],[113.683"
    "804,-3.448534,26.832605],[113.683804,-8.872487,24.840242],[113.683804,-13.06135,22.502072],[113.683804,-15.981"
    "173,20.248144],[113.683804,-17.612397,18.413321],[113.683804,-17.954205,17.233869],[113.683804,-17.054407,16.9"
    "18392],[113.683804,-14.973055,17.547261],[113.683804,-11.742784,18.969459],[113.683804,-7.43868,20.998882],[11"
    "3.683804,-2.110189,23.247001],[113.683804,6.041537,26.542831],[113.683804,13.026158,29.089147],[113.683804,17."
    "747271,30.626382]],\"degree\":3,\"knots\":[0.0,0.125,0.1875,0.25,0.3125,0.375,0.4375,0.5,0.5625,0.625,0.6875,0.75,"
    "0.8125,0.875,1.0],\"mults\":[4,1,1,1,1,1,1,1,1,1,1,1,1,1,4]}],[\"CAD.CURVE.CREATE\",{\"kind\":\"spline\",\"name\":\"blade"
    "_s4\",\"closed\":false,\"poles\":[[150.0,13.58849,26.675551],[150.0,9.773498,27.279814],[150.0,4.175234,27.580685],"
    "[150.0,-2.272338,27.06486],[150.0,-6.417327,26.249979],[150.0,-9.685695,24.903616],[150.0,-12.021312,23.430454"
    "],[150.0,-13.382962,22.133864],[150.0,-13.751605,21.232863],[150.0,-13.141558,20.906857],[150.0,-11.585169,21."
    "213625],[150.0,-9.115242,22.004121],[150.0,-5.797017,23.097071],[150.0,-1.693328,24.121871],[150.0,4.588734,25"
    ".478951],[150.0,9.96325,26.315344],[150.0,13.58849,26.675551]],\"degree\":3,\"knots\":[0.0,0.125,0.1875,0.25,0.312"
    "5,0.375,0.4375,0.5,0.5625,0.625,0.6875,0.75,0.8125,0.875,1.0],\"mults\":[4,1,1,1,1,1,1,1,1,1,1,1,1,1,4]}],[\"CAD."
    "CURVE.CREATE\",{\"kind\":\"spline\",\"name\":\"blade_s0_1\",\"closed\":false,\"poles\":[[13.451102,15.88552,37.50874],[13.4"
    "51102,10.651591,35.235018],[13.451102,3.275138,31.278045],[13.451102,-4.759807,25.792126],[13.451102,-9.652077"
    ",21.727196],[13.451102,-13.125703,17.754542],[13.451102,-15.285616,14.307166],[13.451102,-16.23287,11.734048],"
    "[13.451102,-16.049811,10.273727],[13.451102,-14.881009,10.144085],[13.451102,-12.843214,11.434588],[13.451102,"
    "-9.931171,13.99736],[13.451102,-6.178345,17.64164],[13.451102,-1.517355,21.978584],[13.451102,5.590734,28.5546"
    "06],[13.451102,11.714201,33.985253],[13.451102,15.88552,37.50874]],\"degree\":3,\"knots\":[0.0,0.125,0.1875,0.25,0"
    ".3125,0.375,0.4375,0.5,0.5625,0.625,0.6875,0.75,0.8125,0.875,1.0],\"mults\":[4,1,1,1,1,1,1,1,1,1,1,1,1,1,4]}],[\""
    "CAD.CURVE.CREATE\",{\"kind\":\"spline\",\"name\":\"blade_s1_1\",\"closed\":false,\"poles\":[[42.504059,21.378084,37.659167]"
    ",[42.504059,14.93921,35.398783],[42.504059,5.661483,31.429457],[42.504059,-4.764488,25.885687],[42.504059,-11."
    "312938,21.762998],[42.504059,-16.260115,17.71127],[42.504059,-19.612762,14.194252],[42.504059,-21.38984,11.578"
    "493],[42.504059,-21.620029,10.116302],[42.504059,-20.398549,10.026774],[42.504059,-17.821801,11.390768],[42.50"
    "4059,-13.917632,14.044459],[42.504059,-8.765724,17.775711],[42.504059,-2.386866,22.163871],[42.504059,7.35946,"
    "28.771525],[42.504059,15.718399,34.179078],[42.504059,21.378084,37.659167]],\"degree\":3,\"knots\":[0.0,0.125,0.18"
    "75,0.25,0.3125,0.375,0.4375,0.5,0.5625,0.625,0.6875,0.75,0.8125,0.875,1.0],\"mults\":[4,1,1,1,1,1,1,1,1,1,1,1,1,"
    "1,4]}],[\"CAD.CURVE.CREATE\",{\"kind\":\"spline\",\"name\":\"blade_s2_1\",\"closed\":false,\"poles\":[[88.262466,20.870485,3"
    "3.829599],[88.262466,14.781094,32.581518],[88.262466,5.936402,30.114349],[88.262466,-4.112446,26.32964],[88.26"
    "2466,-10.491367,23.359237],[88.262466,-15.406668,20.242541],[88.262466,-18.824207,17.427839],[88.262466,-20.72"
    "5519,15.263027],[88.262466,-21.112911,13.991365],[88.262466,-20.045743,13.819396],[88.262466,-17.596059,14.819"
    "636],[88.262466,-13.800315,16.831149],[88.262466,-8.74462,19.649692],[88.262466,-2.481997,22.867075],[88.26246"
    "6,7.100787,27.64156],[88.262466,15.315422,31.446774],[88.262466,20.870485,33.829599]],\"degree\":3,\"knots\":[0.0,"
    "0.125,0.1875,0.25,0.3125,0.375,0.4375,0.5,0.5625,0.625,0.6875,0.75,0.8125,0.875,1.0],\"mults\":[4,1,1,1,1,1,1,1,"
    "1,1,1,1,1,1,4]}],[\"CAD.CURVE.CREATE\",{\"kind\":\"spline\",\"name\":\"blade_s3_1\",\"closed\":false,\"poles\":[[131.841902,"
    "15.7863,28.514304],[131.841902,11.26376,28.692392],[131.841902,4.662991,28.340684],[131.841902,-2.885077,27.02"
    "8239],[131.841902,-7.70558,25.670217],[131.841902,-11.461563,23.855736],[131.841902,-14.108168,22.002435],[131"
    ".841902,-15.615108,20.431448],[131.841902,-15.972635,19.371636],[131.841902,-15.212151,19.021663],[131.841902,"
    "-13.380147,19.455383],[131.841902,-10.50935,20.524324],[131.841902,-6.670144,22.047643],[131.841902,-1.918579,"
    "23.646855],[131.841902,5.353215,25.92587],[131.841902,11.580498,27.584252],[131.841902,15.7863,28.514304]],\"de"
    "gree\":3,\"knots\":[0.0,0.125,0.1875,0.25,0.3125,0.375,0.4375,0.5,0.5625,0.625,0.6875,0.75,0.8125,0.875,1.0],\"mul"
    "ts\":[4,1,1,1,1,1,1,1,1,1,1,1,1,1,4]}],[\"CAD.LOFT\",{\"name\":\"P_blade_seed\",\"sections\":[\"blade_s0\",\"blade_s0_1\",\""
    "blade_s1\",\"blade_s1_1\",\"blade_s2\",\"blade_s2_1\",\"blade_s3\",\"blade_s3_1\",\"blade_s4\"],\"solid\":true,\"ruled\":false,"
    "\"max_degree\":2,\"check_compatibility\":false}],[\"CAD.PATTERN.CIRCULAR\",{\"base\":\"P_blade_seed\",\"axis\":\"Z\",\"count\""
    ":3,\"centre\":[0.0,0.0,0.0],\"name\":\"P_blade\"}],[\"CAD.BOOLEAN.FUSE\",{\"base\":\"P_hub\",\"tool\":\"P_blade\",\"name\":\"Body"
    "\"}]]")
_failures: list[str] = []


def check(condition: bool, description: str) -> None:
    print(f"  [{'PASS' if condition else 'FAIL'}] {description}", flush=True)
    if not condition:
        _failures.append(description)


def mm(value):
    if isinstance(value, list):
        return [mm(v) for v in value]
    return Quantity(float(value), "mm")


def build(case):
    doc = FoamApp.newDocument(case)
    graph = RevisionGraph(root_actor="user")
    facade = Facade(graph=graph, regions=RegionTable(), capabilities=CapabilityRegistry.from_csv(),
                    journal=OperationJournal(), document=doc)
    register_all(facade)
    for n, (command_id, params) in enumerate(_STEPS):
        params = {k: mm(v) if k in ("points", "poles", "centre") else v for k, v in params.items()}
        if case == "one_blade":
            if command_id == "CAD.PATTERN.CIRCULAR":
                continue
            if command_id == "CAD.BOOLEAN.FUSE":
                params["tool"] = "P_blade_seed"
        res = facade.execute(Command(command_id=command_id, actor=Actor.AGENT, source=Source.API,
                                     expected_revision=graph.head, idempotency_key=f"{case}-{n}", params=params))
        if not res.succeeded:
            check(False, f"{case}: {command_id} {params.get('name')} committed ({res.message[:200]})")
            return None, graph
    return doc, graph


def main() -> None:
    for case in ("three_blades", "one_blade"):
        doc, graph = build(case)
        if doc is None:
            continue
        if case == "three_blades":
            for name in ("hub_profile", "P_hub"):
                tol = doc.getObject(name).Shape.getTolerance(1)
                check(tol < 1e-6, f"{name} carries the tolerance its geometry needs (largest {tol:.3g} mm)")
        body = doc.getObject("Body").Shape
        print(f"  {case}: Body valid {body.isValid()} solids {len(body.Solids)} vol {body.Volume:.1f}")
        out = tempfile.mkdtemp(prefix="bug2547-")
        try:
            export_document_step(doc, out, str(graph.head), names=["Body"])
            check(True, f"{case}: geometry_export_step writes the Body and its round trip passes")
        except Exception as exc:  # noqa: BLE001 - the refusal is the failure being checked
            check(False, f"{case}: geometry_export_step refused: {str(exc)[:300]}")
        finally:
            shutil.rmtree(out, ignore_errors=True)
        FoamApp.closeDocument(doc.Name)


main()
print(f"bug2547_propeller_export_check: {len(_failures)} failure(s)")
print("BUG-2547:", "PASS" if not _failures else "FAIL")
