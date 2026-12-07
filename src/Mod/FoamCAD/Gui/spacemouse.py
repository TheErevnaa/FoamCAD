# SPDX-License-Identifier: LGPL-2.1-or-later
"""SpaceMouse (3Dconnexion) support around the native NavLib / legacy paths: backend choice, fallback, motion model.

BUG-1010. The native code (FoamCADGui's NavLib interface and legacy raw-input path) moves a stock view when a cap
is pushed; FoamCAD does not replace it. What this module adds, all of it testable without a device:

* `choose_backend`: which path serves the machine, and the fallback when the driver is missing but a 3D mouse is
  plugged in (switch on the legacy path; it needs a restart, and `apply_choice` writes the preference once).
* `scan_hid_registry` / `find_navlib`: the two facts the choice needs, read from Windows (empty elsewhere).
* `MotionModel`: dead zone, axis dominance, glitch rejection, stalled-stream detection and the sample -> pan /
  zoom / orbit step, applied to any view with ``pan``, ``zoom`` and ``orbit`` methods. `CoinView` is that view
  for a live FoamCAD 3D window. Checks feed it a `SimulatedDevice`.
* `diagnose` / `format_report`: what the machine has, in words, for the Report view and bug reports.

No Qt and no `FoamApp` import at module level, so the unit tests run in plain CPython.
"""

from __future__ import annotations

import math
import os
import re
from dataclasses import dataclass

#: Raw cap deflection is about +-350 for 3Dconnexion devices (up to 1000+ on some). Anything inside is noise.
DEAD_ZONE = 25
FULL_SCALE = 350
#: A sample beyond this is a driver / transport glitch, not a hand.
GLITCH_LIMIT = 2000
#: No sample for this long while a cap was held means the device went away.
STALL_SECONDS = 0.25

#: Pan, orbit and zoom rates at full deflection and sensitivity 1.
PAN_PER_SECOND = 1.0        # view heights per second
ORBIT_PER_SECOND = 1.5      # radians per second
ZOOM_PER_SECOND = 1.5       # natural-log of the scale per second

PREFERENCE_LEGACY = "LegacySpaceMouseDevices"
VENDOR_LOGITECH = 0x046D
VENDOR_3DCONNEXION = 0x256F
#: 3Dconnexion devices that still enumerate under Logitech's vendor id.
LOGITECH_ERA_PRODUCTS = frozenset(
    (0xC603, 0xC605, 0xC606, 0xC621, 0xC623, 0xC625, 0xC626, 0xC627, 0xC628, 0xC629, 0xC62B, 0xC62E, 0xC62F,
     0xC631, 0xC632, 0xC633, 0xC635, 0xC636, 0xC640, 0xC652))


def is_spacemouse(vendor: int, product: int) -> bool:
    return vendor == VENDOR_3DCONNEXION or (vendor == VENDOR_LOGITECH and product in LOGITECH_ERA_PRODUCTS)


_HID_ID = re.compile(r"VID_([0-9A-Fa-f]{4})&PID_([0-9A-Fa-f]{4})")


def devices_from_hid_names(names) -> list[tuple[int, int]]:
    """The (vendor, product) pairs of 3D mice among HID instance names such as ``HID\\VID_256F&PID_C635\\6&1``."""
    found = []
    for name in names:
        match = _HID_ID.search(str(name))
        if match:
            ids = (int(match.group(1), 16), int(match.group(2), 16))
            if is_spacemouse(*ids) and ids not in found:
                found.append(ids)
    return found


def scan_hid_registry() -> list[tuple[int, int]]:  # pragma: no cover - needs Windows
    """3D mice Windows has enumerated (present now or earlier); empty on other systems or when unreadable."""
    try:
        import winreg  # noqa: PLC0415
    except ImportError:
        return []
    names = []
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Enum\HID") as key:
            for index in range(winreg.QueryInfoKey(key)[0]):
                names.append("HID\\" + winreg.EnumKey(key, index))
    except OSError:
        return []
    return devices_from_hid_names(names)


def find_navlib() -> str | None:  # pragma: no cover - needs the file system
    """Path of 3DxWare's ``TDxNavlib.dll`` (on PATH or in its install folders), or None."""
    folders = os.environ.get("PATH", "").split(os.pathsep)
    for base in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramW6432")):
        if base:
            folders += [os.path.join(base, "3Dconnexion", "3DxWare", "3DxWinCore64"),
                        os.path.join(base, "3Dconnexion", "3DxWare", "3DxWinCore")]
    for folder in folders:
        candidate = os.path.join(folder, "TDxNavlib.dll") if folder else ""
        if candidate and os.path.isfile(candidate):
            return candidate
    return None


@dataclass(frozen=True)
class Choice:
    backend: str                  # "navlib" | "legacy" | "none"
    reason: str
    advice: str = ""
    change_preference: bool = False   # True: turn LegacySpaceMouseDevices on (effective after a restart)


def choose_backend(navlib_found: bool, legacy_requested: bool, device_ids) -> Choice:
    """Which native path serves this machine, and what to tell the user when none does."""
    if legacy_requested:
        return Choice("legacy", "the legacy raw-input path is switched on in Preferences")
    if navlib_found:
        return Choice("navlib", "3DxWare's NavLib driver is installed")
    if device_ids:
        return Choice("legacy", "a 3D mouse is connected but 3DxWare (NavLib) is not installed",
                      "FoamCAD switched on legacy SpaceMouse support for it; restart FoamCAD for it to take "
                      "effect, or install 3Dconnexion's 3DxWare driver for the full NavLib behaviour.",
                      change_preference=True)
    return Choice("none", "no 3D mouse found and no NavLib driver installed",
                  "To use a SpaceMouse install 3Dconnexion's 3DxWare driver and restart FoamCAD.")


def apply_choice(choice: Choice, set_preference) -> bool:
    """Write the legacy switch when the choice asks for it. ``set_preference(key, value)``; returns whether it did."""
    if not choice.change_preference:
        return False
    set_preference(PREFERENCE_LEGACY, True)
    return True


def diagnose(navlib_found: bool, legacy_requested: bool, device_ids, dll_has_support: bool = True) -> dict:
    choice = choose_backend(navlib_found, legacy_requested, device_ids)
    return {"backend": choice.backend, "reason": choice.reason, "advice": choice.advice,
            "navlib_driver": bool(navlib_found), "legacy_switch": bool(legacy_requested),
            "devices": [("%04X:%04X" % ids) for ids in device_ids], "build_has_support": bool(dll_has_support)}


def format_report(report: dict) -> str:
    lines = ["SpaceMouse: %s (%s)" % (report["backend"], report["reason"]),
             "  FoamCAD build has NavLib and legacy support: %s" % ("yes" if report["build_has_support"] else "NO"),
             "  3DxWare NavLib driver: %s" % ("found" if report["navlib_driver"] else "not found"),
             "  legacy switch (LegacySpaceMouseDevices): %s" % ("on" if report["legacy_switch"] else "off"),
             "  3D mice seen by Windows: %s" % (", ".join(report["devices"]) or "no 3D mouse")]
    if report["advice"]:
        lines.append("  " + report["advice"])
    return "\n".join(lines)


@dataclass(frozen=True)
class Sample:
    tx: float = 0.0
    ty: float = 0.0
    tz: float = 0.0
    rx: float = 0.0
    ry: float = 0.0
    rz: float = 0.0

    def axes(self) -> tuple:
        return (self.tx, self.ty, self.tz, self.rx, self.ry, self.rz)

    def is_rest(self) -> bool:
        return not any(self.axes())


def _scaled(value: float) -> float:
    """Dead zone removed, then 0..1 over the rest of the range (sign kept, clamped at 1)."""
    magnitude = abs(value)
    if magnitude <= DEAD_ZONE:
        return 0.0
    return math.copysign(min(1.0, (magnitude - DEAD_ZONE) / (FULL_SCALE - DEAD_ZONE)), value)


class MotionModel:
    """6-axis samples to pan / zoom / orbit steps on a view; one `step` per sample."""

    def __init__(self, sensitivity: float = 1.0, dominant: bool = False):
        self.sensitivity = float(sensitivity)
        self.dominant = bool(dominant)
        self.dropped = 0
        self.errors = 0
        self.stalled = False
        self._silent = 0.0

    def step(self, sample: Sample, dt: float, view) -> None:
        self._silent = 0.0
        self.stalled = False
        axes = sample.axes()
        if any(abs(a) > GLITCH_LIMIT for a in axes):
            self.dropped += 1
            return
        scaled = [_scaled(a) for a in axes]
        if self.dominant and any(scaled):
            keep = max(range(6), key=lambda i: abs(scaled[i]))
            scaled = [v if i == keep else 0.0 for i, v in enumerate(scaled)]
        k = self.sensitivity * dt
        tx, ty, tz, rx, ry, rz = scaled
        if tx or ty:
            self._apply(view.pan, tx * k * PAN_PER_SECOND, ty * k * PAN_PER_SECOND)
        if tz:
            self._apply(view.zoom, math.exp(tz * k * ZOOM_PER_SECOND))
        if rx or ry or rz:
            self._apply(view.orbit, rx * k * ORBIT_PER_SECOND, ry * k * ORBIT_PER_SECOND, rz * k * ORBIT_PER_SECOND)

    def tick_without_sample(self, dt: float, view=None) -> None:
        """Call on a timer. After STALL_SECONDS with no sample the stream counts as stalled; nothing moves on a tick."""
        self._silent += dt
        if self._silent > STALL_SECONDS:
            self.stalled = True

    def _apply(self, call, *args) -> None:
        try:
            call(*args)
        except Exception:  # noqa: BLE001 - a closed or mid-change view must not end the stream
            self.errors += 1


class SimulatedDevice:
    """The samples a cap would produce, for tests and for checks on a machine with no device."""

    def rest(self, frames: int) -> list[Sample]:
        return [Sample() for _ in range(frames)]

    def noise(self, frames: int, amplitude: float) -> list[Sample]:
        return [Sample(*(amplitude * (1 if (i + j) % 2 else -1) for j in range(6))) for i in range(frames)]

    def push(self, tx=0.0, ty=0.0, tz=0.0, rx=0.0, ry=0.0, rz=0.0, frames: int = 1) -> list[Sample]:
        return [Sample(tx, ty, tz, rx, ry, rz) for _ in range(frames)]


class CoinView:  # pragma: no cover - needs a live 3D view
    """pan / zoom / orbit on a FoamCAD `View3DInventor` camera (the same camera calls the camera tools use)."""

    def __init__(self, view):
        self.view = view

    def _node_frame(self):
        import FoamApp  # noqa: PLC0415

        node = self.view.getCameraNode()
        rotation = self.view.getCameraOrientation()
        axes = [rotation.multVec(FoamApp.Vector(*a)) for a in ((1, 0, 0), (0, 1, 0), (0, 0, 1))]
        return node, axes

    def _height(self, node) -> float:
        if self.view.getCameraType() == "Orthographic":
            return float(node.height.getValue())
        return 2.0 * float(node.focalDistance.getValue()) * math.tan(float(node.heightAngle.getValue()) / 2.0)

    def pan(self, dx: float, dy: float) -> None:
        node, (right, up, _back) = self._node_frame()
        scale = self._height(node)
        x, y, z = node.position.getValue().getValue()
        node.position.setValue(x - (right.x * dx + up.x * dy) * scale, y - (right.y * dx + up.y * dy) * scale,
                               z - (right.z * dx + up.z * dy) * scale)

    def zoom(self, factor: float) -> None:
        node, (_right, _up, back) = self._node_frame()
        if self.view.getCameraType() == "Orthographic":
            node.height.setValue(node.height.getValue() * factor)
            return
        focal = float(node.focalDistance.getValue())
        new_focal = focal * factor
        x, y, z = node.position.getValue().getValue()
        node.position.setValue(x + back.x * (new_focal - focal), y + back.y * (new_focal - focal),
                               z + back.z * (new_focal - focal))
        node.focalDistance.setValue(new_focal)

    def orbit(self, rx: float, ry: float, rz: float) -> None:
        import FoamApp  # noqa: PLC0415

        node, (right, up, back) = self._node_frame()
        focal = float(node.focalDistance.getValue())
        px, py, pz = node.position.getValue().getValue()
        pivot = FoamApp.Vector(px, py, pz) - back * focal
        turn = FoamApp.Rotation(up, math.degrees(-ry)) * FoamApp.Rotation(right, math.degrees(-rx)) \
            * FoamApp.Rotation(back, math.degrees(rz))
        # P24-W6C3: on the camera node itself. The view's setCameraOrientation starts a navigation animation
        # (on by default) that the next frame's call stops at its first step, so a held cap never turned.
        node.orientation.setValue(*(turn * self.view.getCameraOrientation()).Q)
        new_back = turn.multVec(back)
        eye = pivot + new_back * focal
        node.position.setValue(eye.x, eye.y, eye.z)


def apply_startup() -> Choice | None:  # pragma: no cover - GUI host
    """At start-up: scan, choose, and switch on the legacy path when only a bare device is there. One Console line."""
    import FoamApp  # noqa: PLC0415

    view_params = FoamApp.ParamGet("User parameter:BaseApp/Preferences/View")
    navlib, legacy, devices = find_navlib() is not None, view_params.GetBool(PREFERENCE_LEGACY, False), scan_hid_registry()
    report = diagnose(navlib, legacy, devices)
    choice = choose_backend(navlib, legacy, devices)
    if apply_choice(choice, lambda key, value: view_params.SetBool(key, value)):
        FoamApp.Console.PrintMessage("[FoamCAD] %s\n" % choice.advice)
    elif report["devices"] and choice.backend == "none":
        FoamApp.Console.PrintWarning("[FoamCAD] %s\n" % format_report(report))
    return choice
