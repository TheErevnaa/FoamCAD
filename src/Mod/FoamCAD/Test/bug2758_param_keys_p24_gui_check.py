# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W0-E, BUG-2758 (High; lane report only): PARAM.REGISTER impact, PARAM.STUDY.RUN objects/points (live).

Baseline fault (PLAN-023 L6-009, read from panel_param, not seen in a run): PARAM.REGISTER impact and
PARAM.STUDY.RUN objects/points have no GUI field.
Acceptance (PLAN-024 wave 3, lane 3-H): PARAM.REGISTER impact and STUDY.RUN objects/points are panel controls.

Each tool is opened by clicking its ribbon control through input_pointer; ui_state reads the form by its objectName.
BUG-3241: lane 3-H moved both into the Parameters panel (Register: form FoamCADParamForm; Study: FoamCADParamStudy,
opened with FoamCAD_ParametersPanel), and PARAM.REGISTER takes the length as ``dimension`` (``type`` is the
ParameterType); p24_w3h_lane_gui_check covers the rest of the forms.
Run: python <gui_slot.py> <token> --runtime baseline --script Test/bug2758_param_keys_p24_gui_check.py --json <path>
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402


def form_case(live, lane, label, action, form, keys, select=()):
    live.esc_to_idle()
    live.select(*select)
    out, _err = live.open_tool(action)
    time.sleep(1.0)
    panel = live.panel(form)
    live.shot("%s-form" % label.replace(" ", "_"))
    fields = sorted(live.field_keys(panel))
    lane.note("%s (%s): form=%s fields=%s" % (label, action, panel.get("objectName"), fields))
    opened = lane.check(bool(panel.get("fields")), "%s: the tool opens its form %s" % (label, form),
                        "" if panel.get("fields") else "open: %s" % str(out)[:200])
    for key in keys:
        found = live.has_key(key, panel) or any(f.startswith(key + ".") for f in fields)
        lane.check(opened and found, "%s: the form has a control for '%s'" % (label, key))
    live.esc_to_idle()


def scenario(live, lane):
    mm = live.mm
    live.ex("CAD.PRIMITIVE.CREATE", kind="box", name="Box", length=mm(10), width=mm(10), height=mm(10))
    ok, v = live.ex("PARAM.REGISTER", name="L", value=mm(10), unit="mm", dimension="length")
    lane.check(ok, "fixture: PARAM.REGISTER L commits", "" if ok else str(v)[:200])
    form_case(live, lane, "Register Parameter", "FoamCAD_ParamRegister", "FoamCADParamForm", ["impact"])
    form_case(live, lane, "Run Study", "FoamCAD_ParametersPanel", "FoamCADParamStudy", ["objects", "points"],
              select=["Box"])


L.run(scenario, "bug2758_param_keys_p24_gui_check")
