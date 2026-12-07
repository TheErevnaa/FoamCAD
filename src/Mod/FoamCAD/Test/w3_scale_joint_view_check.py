# SPDX-License-Identifier: LGPL-2.1-or-later
"""W3b B-A BUG-1670: repairing a headless-authored joint's view provider must survive an empty DisplayMode enumeration.

A joint restored from a file saved without GUI data has view proxy ``1`` and a DisplayMode enumeration that does not
list "Wireframe"; assigning the name raised ValueError ("'Wireframe' is not part of the enumeration"), the repair
stopped half way and CAD.ASSEMBLY.SOLVE / DRAG then failed. The stand-in view object here behaves like that
property: it rejects a name until the enumeration list has been assigned. Headless (FoamCADCmd).
"""

from __future__ import annotations

import sys
import types
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
if str(HERE / "Test") not in sys.path:
    sys.path.insert(0, str(HERE / "Test"))

from _module_stubs import patch_modules  # noqa: E402 - BUG-2590: patch.dict(sys.modules) drops compiled modules

import FoamApp  # noqa: E402

from foamcad.cad import assembly_operations  # noqa: E402

passed = failed = 0


def check(label, condition):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)


class EnumView:
    """A ViewObject whose DisplayMode is an enumeration that starts empty."""

    def __init__(self):
        self.Proxy = 1
        self._modes = []
        self._value = ""

    @property
    def DisplayMode(self):
        return self._value

    @DisplayMode.setter
    def DisplayMode(self, value):
        if isinstance(value, (list, tuple)):
            self._modes = list(value)
            return
        if value not in self._modes:
            raise ValueError("'%s' is not part of the enumeration in Joint.ViewObject.DisplayMode" % value)
        self._value = value


def main() -> int:
    import os

    if os.environ.get("W3S_RED") == "1":  # the W2 behaviour: assign the name directly (shows the check is red without the fix)
        assembly_operations._select_wireframe = lambda vobj: setattr(vobj, "DisplayMode", "Wireframe")

    class Joint:
        pass

    class ViewProviderJoint:
        def __init__(self, vobj):
            raise AssertionError("__init__ re-adds the view extension")

        def attach(self, vobj):
            self.attached = vobj
            for field in ("app_obj", "switch_JCS1", "switch_JCS2", "switch_JCS_preview", "display_mode"):
                setattr(self, field, object())

        def redrawJointPlacements(self, joint):
            self.redrawn = joint

    fake = types.SimpleNamespace(ViewProviderJoint=ViewProviderJoint, ViewProviderGroundedJoint=object)
    joint = types.SimpleNamespace(Name="J001", Proxy=Joint(), ViewObject=EnumView())
    was_up = getattr(FoamApp, "GuiUp", False)
    FoamApp.GuiUp = True
    try:
        with patch_modules({"JointObject": fake}):
            try:
                repaired = assembly_operations.repair_joint_views([joint])
                error = ""
            except Exception as exc:  # noqa: BLE001
                repaired, error = None, "%s: %s" % (type(exc).__name__, exc)
    finally:
        FoamApp.GuiUp = was_up
    check("repair of a joint with an empty DisplayMode enumeration does not raise (%s)" % error, not error)
    check("the joint is reported repaired (%r)" % (repaired,), repaired == ["J001"])
    check("DisplayMode is Wireframe", joint.ViewObject.DisplayMode == "Wireframe")
    check("the placements were redrawn after the mode was set", isinstance(joint.ViewObject.Proxy, ViewProviderJoint)
          and getattr(joint.ViewObject.Proxy, "redrawn", None) is joint)
    print("W3 SCALE JOINT VIEW: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    raise SystemExit(main())
