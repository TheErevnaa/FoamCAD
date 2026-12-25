# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-021 R1 closure: the native (FoamCADCmd, build) level for the Low rows whose fix is reachable without a GUI.

* BUG-055: a rolled-back command naming a missing object comes back from the agent session as MISSING_REFERENCE and
  an unknown parameter as INVALID_INPUT, not INVALID_GEOMETRY (real facade, real CAD.PAD);
* BUG-2282: discover(family="cad") is refused and names the real family cad_modelling;
* BUG-2283: an output reference with "index": null decodes as index 0;
* BUG-2291: CAD.SKETCH.CREATE on YZ reports its frame from the real Placement: local x = world Y, y = world Z,
  normal +X since D47 (the unit test mocks the rotation);
* BUG-2285: a stock icon key registers and reaches the ribbon record (the icon drawing itself is a live-GUI matter);
* BUG-2286: approving an add-on version in a signed approvals file marks its tab verified; a hand-edited file is not
  honoured.
Run:  FoamCADCmd Test/r1_low_native_check.py
"""
import os  # noqa: I001
import tempfile

from _bugfix_env import Env, check, finish, mm  # noqa: E402

from foamcad import ribbon  # noqa: E402
from foamcad.agent import discover  # noqa: E402
from foamcad.agent.codec import decode  # noqa: E402
from foamcad.agent.errors import CadApiError  # noqa: E402
from foamcad.agent.protocol import ApiRequest  # noqa: E402
from foamcad.agent.session import SessionService  # noqa: E402
from foamcad.capability import CapabilityRegistry, default_policy  # noqa: E402
from foamcad.ribbon import ButtonSpec, Contribution, GroupSpec, TabSpec  # noqa: E402


def bug055(env):
    env.doc.addObject("Sketcher::SketchObject", "SomeSketch")  # a missing profile is told first
    service = SessionService(env.facade)
    for params, code in (({"profile": "NoSuchSketch", "length": mm(5)}, "MISSING_REFERENCE"),
                         ({"profile": "SomeSketch", "length": mm(5), "bogus": 1}, "INVALID_INPUT")):
        response = service.execute_command(ApiRequest(operation_id="CAD.PAD", params=params,
                                                      expected_revision=service.revision))
        codes = [e.get("code") for e in response.errors]
        check(codes[:1] == [code], f"BUG-055: CAD.PAD {sorted(params)} is refused as {code} (got {codes}: "
                                   f"{[e.get('message', '')[:90] for e in response.errors]})")


def bug2282():
    registry = CapabilityRegistry.from_csv()
    try:
        discover(registry, default_policy(), family="cad")
        refused = ""
    except CadApiError as exc:
        refused = str(exc)
    check("cad_modelling" in refused, f"BUG-2282: family 'cad' is refused and names cad_modelling ({refused[:120]})")
    check(bool(discover(registry, default_policy(), family="cad_modelling")), "BUG-2282: cad_modelling lists capabilities")


def bug2283():
    ref = decode({"$type": "output", "step": "a", "index": None})
    check((ref.step, ref.index) == ("a", 0), f"BUG-2283: an output reference with index null decodes as index 0 ({ref})")


def bug2291(env):
    r = env.run("CAD.SKETCH.CREATE", name="FrameYZ", plane="YZ")
    frame = next((a.payload for a in r.artifacts if a.kind == "sketch_frame"), {}) if r.succeeded else {}

    def rounded(v):
        return [round(float(c), 6) + 0.0 for c in v or ()]

    got = (rounded(frame.get("local_x")), rounded(frame.get("local_y")), rounded(frame.get("normal")))
    check(got == ([0.0, 1.0, 0.0], [0.0, 0.0, 1.0], [1.0, 0.0, 0.0]),
          f"BUG-2291: the YZ sketch reports local x = +Y, y = +Z, normal +X (D47) from its real placement ({got})")


def bug2285_2286():
    from Gui import ribbon_extensions  # noqa: PLC0415

    with tempfile.TemporaryDirectory() as folder:
        store = os.path.join(folder, "ext-approvals.json")
        os.environ["FOAMCAD_APPROVALS_FILE"] = store
        try:
            ribbon._reset_for_tests()
            spec = Contribution("foam.scan", "1.2", (TabSpec("t", "FoamScan", (GroupSpec(
                "G", (ButtonSpec("B", "Cmd", icon="bindsketch"), ButtonSpec("U", "Cmd2", icon="no_such_key"))),)),))
            check(ribbon.register(spec), "BUG-2285: an add-on tab with a stock icon key registers")
            icons = [b.icon for b in ribbon_extensions.to_ribbon_tab(spec.tabs[0]).groups[0].buttons]
            check(icons == ["bindsketch", ""], f"BUG-2285: the stock key reaches the ribbon record, an unknown one is dropped ({icons})")
            tabs, _ = ribbon_extensions.admitted_tabs(None, frozenset())
            check(tabs and tabs[0].tab.label.endswith("(unverified)"), "BUG-2286: before approval the tab is '(unverified)'")
            ribbon.approve("foam.scan", "1.2")
            tabs, _ = ribbon_extensions.admitted_tabs(None, frozenset())
            check(tabs and tabs[0].tab.label == "FoamScan" and tabs[0].approved,
                  f"BUG-2286: approving foam.scan 1.2 marks the tab verified ({tabs[0].tab.label if tabs else None})")
            with open(store, encoding="utf-8") as handle:
                text = handle.read().replace("1.2", "9.9")
            with open(store, "w", encoding="utf-8") as handle:
                handle.write(text)
            edited = ribbon.read_approvals()
            forged = Contribution("foam.scan", "9.9", spec.tabs)
            ribbon.refresh_approvals()
            check(edited == {} and not ribbon.is_approved(forged),
                  f"BUG-2286: a hand-edited approvals file is not honoured (read {edited}, 9.9 approved: "
                  f"{ribbon.is_approved(forged)})")
        finally:
            os.environ.pop("FOAMCAD_APPROVALS_FILE", None)
            ribbon._reset_for_tests()


def main():
    env = Env("r1low")
    bug055(env)
    bug2282()
    bug2283()
    bug2291(env)
    bug2285_2286()
    finish("R1LOW")


main()
