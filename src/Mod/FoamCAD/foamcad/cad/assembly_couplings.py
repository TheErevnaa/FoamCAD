# SPDX-License-Identifier: LGPL-2.1-or-later
"""Parts that move together: gears, belts, racks and screws in step, and joints inside their limits (PLAN-038 F-6-20, F-6-9).

The native ``solve()`` takes the constant of a coupling from the pose it starts with, so any pose satisfies it: a part
moved by a command left its partner behind, and Solve could not tell. It also leaves limits out. Here the partner is
moved by the ratio before the solve, and a pose is compared with the one before.

A coupling holds ``k1 * q1 + k2 * q2 = constant``. ``q`` is the turn (deg) of a part about its connector, measured from
the line between the two connectors, or the travel (mm) of a rack or nut along its axis. The hidden property
``FoamCADPhase`` of a coupling keeps ``q1`` and ``q2`` of the pose the user made it in. A joint without it (an older file)
is not judged, and nothing is written when a file is opened.
"""

from __future__ import annotations

import json
import math
from fractions import Fraction

from .assembly_diagnostics import COUPLERS, known_elements

PHASE = "FoamCADPhase"
#: How far a partner may stand from its place and still count as in step.
STEP_TOL = {"deg": 0.05, "mm": 0.005}
LIMIT_TOL = 1.0e-5
UNITS = {"length": "mm", "angle": "deg"}


# -- pure --------------------------------------------------------------------------------------------------------


def near(angle: float, about: float) -> float:
    """``angle`` plus the full turns that bring it nearest to ``about``."""
    return angle + 360.0 * round((about - angle) / 360.0)


def period(kind: str, k1: float, k2: float) -> float | None:
    """The amount of ``k1 * q1 + k2 * q2`` that full turns of the parts can add, so that a pose does not show it; None
    when the ratio is so fine that every pose is as good as in step."""
    if kind == "Screw" or kind == "RackPinion":
        return abs(360.0 * k2)
    ratio = Fraction(abs(k1 / k2)).limit_denominator(1000)
    if not ratio or abs(float(ratio) - abs(k1 / k2)) > 1.0e-9 or max(ratio.numerator, ratio.denominator) > 360:
        return None
    return 360.0 * abs(k2) / ratio.denominator


def misses(now: dict, was: dict) -> float:
    """How far (deg or mm of the second part) a coupling stands from the pose ``was``, whole turns aside."""
    k1, k2 = now["k"]
    away = sum(k * (a - b) for k, a, b in zip(now["k"], now["q"], was["q"]))
    turn = period(now["kind"], k1, k2)
    return 0.0 if turn is None else (away - turn * round(away / turn)) / k2


# -- the joints of an assembly -------------------------------------------------------------------------------------


def _groups(assembly):
    """The joint groups the assembly's solve uses: its own and those of its flexible sub-assemblies."""
    for owner in (assembly, *(m for m in getattr(assembly, "Group", ()) if not getattr(m, "Rigid", True))):
        yield from (c for c in getattr(owner, "Group", ()) if getattr(c, "TypeId", "") == "Assembly::JointGroup")


def joints(assembly) -> list:
    """The active joints with both connectors on a part."""
    out = []
    for group in _groups(assembly):
        for joint in getattr(group, "Group", ()):
            refs = getattr(joint, "Reference1", None), getattr(joint, "Reference2", None)
            if (hasattr(joint, "JointType") and not getattr(joint, "Suppressed", False)
                    and all(r and len(r) == 2 and r[0] is not None for r in refs)):
                out.append(joint)
    return out


def fixed_names(assembly) -> set:
    return {joint.ObjectToGround.Name for group in _groups(assembly) for joint in getattr(group, "Group", ())
            if getattr(joint, "ObjectToGround", None) is not None}


def frame(joint, number: int):
    """The world placement of connector ``number``."""
    import UtilsAssembly  # type: ignore[import-not-found]
    return UtilsAssembly.getJcsGlobalPlc(getattr(joint, f"Placement{number}"), known_elements(getattr(joint, f"Reference{number}")))


def _axis(place, way=(0, 0, 1)):
    import FoamApp
    return place.Rotation.multVec(FoamApp.Vector(*way))


def _angle(axis, start, end) -> float:
    """Degrees from ``start`` to ``end`` about ``axis``."""
    return math.degrees(math.atan2(start.cross(end).dot(axis), start.dot(end) - start.dot(axis) * end.dot(axis)))


def _slides(joint, every) -> int:
    """The connector (1 or 2) on the part that a Slider moves along that connector's axis, as the native joint finds it."""
    found = 0
    for other in every:
        if str(other.JointType) != "Slider":
            continue
        for number in (1, 2):
            part = getattr(joint, f"Reference{number}")[0]
            own = next((n for n in (1, 2) if getattr(other, f"Reference{n}")[0] is part), 0)
            if own and _axis(frame(other, own)).getAngle(_axis(frame(joint, number))) < 1.0e-6:
                found = number
                break
    return found


def read(joint, every) -> dict | None:
    """Where a coupling stands: {kind, parts, q, k, units, frames}; None when the native solver does not use it."""
    kind = str(joint.JointType)
    order = (1, 2)
    if kind in ("Screw", "RackPinion"):
        slider = _slides(joint, every)
        if not slider:
            return None
        order = (slider, 3 - slider)
    first, second = (frame(joint, n) for n in order)
    z1, z2 = _axis(first), _axis(second)
    value = float(joint.Distance)
    if kind in ("Gears", "Belt"):
        line = second.Base - first.Base
        q = _angle(z1, line, _axis(first, (1, 0, 0))), _angle(z2, line * -1, _axis(second, (1, 0, 0)))
        k = value, float(joint.Distance2) * (1.0 if kind == "Gears" else -1.0)
        axes, units = (z1, z2), ("deg", "deg")
    elif kind == "Screw":
        q = (first.Base - second.Base).dot(z2), _angle(z2, _axis(first, (1, 0, 0)), _axis(second, (1, 0, 0)))
        k, axes, units = (1.0, value / 360.0), (z2, z2), ("mm", "deg")
    else:
        q = (first.Base - second.Base).dot(z1), _angle(z2, z1, _axis(second, (1, 0, 0)))
        k, axes, units = (1.0, -math.radians(value)), (z1, z2), ("mm", "deg")
    if not (k[0] and k[1]):
        return None  # without its radii the joint has no ratio
    return {"kind": kind, "parts": tuple(getattr(joint, f"Reference{n}")[0].Name for n in order), "q": q, "k": k, "units": units,
            "axes": axes, "centres": (first.Base, second.Base), "label": joint.Label}


def states(assembly) -> dict:
    """{name: ``read``} of the couplings that work in this pose; empty when there is none."""
    every = joints(assembly)
    out = {}
    for joint in every:
        if str(joint.JointType) in COUPLERS:
            state = read(joint, every)
            if state is not None and any(assembly.isPartConnected(getattr(joint, f"Reference{n}")[0]) for n in (1, 2)):
                out[joint.Name] = state
    return out


# -- moving the partner ------------------------------------------------------------------------------------------


def _rigid(name: str, every) -> set:
    """The parts that Fixed joints hold on ``name``, itself included."""
    held, front = {name}, [name]
    for one in front:
        for joint in every:
            pair = {joint.Reference1[0].Name, joint.Reference2[0].Name}
            if str(joint.JointType) == "Fixed" and one in pair and not pair <= held:
                front += pair - held
                held |= pair
    return held


def move(assembly, part, shift) -> None:
    """Move ``part`` by the world placement ``shift``."""
    owner = getattr(part, "getParentGeoFeatureGroup", lambda: None)() or assembly  # a part of a flexible sub-assembly
    world = owner.getGlobalPlacement()
    part.Placement = world.inverse().multiply(shift).multiply(world).multiply(part.Placement)


def carry(assembly, target, was, stays=False) -> list:
    """Move the partners of ``target``, and theirs, so that every coupling of ``was`` (``states`` before the move) is in step
    again. Without a ``target`` the part that moved least follows. Where the partner stands fixed the target itself gives way,
    unless it ``stays``. Returns the names of the couplings that cannot follow."""
    import FoamApp
    every = joints(assembly)
    document, fixed = assembly.Document, fixed_names(assembly)
    own = _rigid(target.Name, every) if target is not None else set()
    done, known, left, gave = set(own), {}, set(), set()
    for _step in range(2 * len(was) + 1):
        choice = None
        for name, before in was.items():
            joint = document.getObject(name)
            now = read(joint, every) if name not in left else None
            if now is None:
                continue
            if now["parts"] != before["parts"]:  # the solver turned the connectors round
                before = dict(before, parts=now["parts"], q=before["q"][::-1])
            delta = []
            for side in (0, 1):
                change = now["q"][side] - before["q"][side]
                if now["units"][side] == "deg":
                    axis, turn = known.get(now["parts"][side], (now["axes"][side], 0.0))
                    change = near(change, turn * axis.dot(now["axes"][side]))
                delta.append(change)
            away = now["k"][0] * delta[0] + now["k"][1] * delta[1]
            if all(abs(away / k) < 1.0e-7 for k in now["k"]):
                continue
            free = [side for side in (0, 1) if not _rigid(now["parts"][side], every) & (done | fixed)]
            if not free and not stays and name not in gave and not own & fixed:
                free = [side for side in (0, 1) if now["parts"][side] in own]
                gave.add(name)
            if not free:
                if any(abs(away / k) > STEP_TOL[u] for k, u in zip(now["k"], now["units"])):
                    left.add(name)
                continue
            led = any(part in done for part in now["parts"])
            side = min(free, key=lambda s: abs(delta[s]))
            if choice is None or led and not choice[0]:
                choice = led, now, side, -away / now["k"][side]
        if choice is None:
            break
        _led, now, side, by = choice
        axis, centre = now["axes"][side], now["centres"][side]
        if now["units"][side] == "deg":
            turn = FoamApp.Rotation(axis, by)
            shift = FoamApp.Placement(centre - turn.multVec(centre), turn)
        else:
            shift = FoamApp.Placement(axis * by, FoamApp.Rotation())
        for name in _rigid(now["parts"][side], every):
            move(assembly, document.getObject(name), shift)
            done.add(name)
            if now["units"][side] == "deg":
                known[name] = axis, by
        done.update(now["parts"])
    return sorted(left)


def solve_in_step(assembly, target, was, stays=False) -> tuple:
    """Solve after ``target`` was moved, with its partners taken along. Returns (solver code, ``carry``'s list)."""
    from .assembly_mates import _solve
    code = _solve(assembly)
    if code or not was:
        return code, []
    left = carry(assembly, target, was, stays)
    return _solve(assembly), left


def steps(was, bounds, turn: float, travel: float) -> int:
    """In how many steps a move by ``turn`` deg and ``travel`` mm is made, so that no part turns more than a quarter in one:
    a turn is read from the pose, which does not show a full one."""
    if not was and not bounds:
        return 1
    gain, lead = 1.0, 0.0
    for state in was.values():
        k1, k2 = (abs(k) for k in state["k"])
        if state["units"][0] == "deg":
            gain *= max(k1 / k2, k2 / k1) if bounds else 1.0
        else:
            lead = max(lead, k1 / k2)  # deg of the second part for a mm of the first
    return max(1, math.ceil(max(turn, travel * lead if bounds else 0.0) * gain / 90.0 - 1.0e-9))


# -- the phase ---------------------------------------------------------------------------------------------------


def stored(joint) -> dict | None:
    try:
        data = json.loads(getattr(joint, PHASE, ""))
        return data if data["version"] == 1 and len(data["parts"]) == len(data["q"]) == len(data["values"]) == 2 else None
    except (KeyError, TypeError, ValueError):
        return None


def _values(joint) -> list:
    return [float(joint.Distance), float(joint.Distance2)]


def remember(joint, assembly) -> None:
    """Take the pose the coupling ``joint`` stands in as its right one."""
    state = states(assembly).get(joint.Name)
    if state is None:  # nothing fixes its parts yet, so they may still be put anywhere
        if stored(joint) is not None:
            setattr(joint, PHASE, "")
        return
    if PHASE not in joint.PropertiesList:
        joint.addProperty("App::PropertyString", PHASE, "FoamCAD", "The pose in which the coupled parts are in step (JSON)", 4 | 8)
    text = json.dumps({"version": 1, "parts": state["parts"], "q": [round(v, 9) for v in state["q"]], "values": _values(joint)},
                      sort_keys=True)
    if getattr(joint, PHASE) != text:
        setattr(joint, PHASE, text)


def out_of_step(assembly) -> list:
    """The couplings whose parts no longer stand in the ratio, as {joint, label, parts}. One without a stored phase, or whose
    ratio was changed since, is not judged."""
    out = []
    for name, now in states(assembly).items():
        joint = assembly.Document.getObject(name)
        was = stored(joint)
        if was is None or was["values"] != _values(joint) or set(was["parts"]) != set(now["parts"]):
            continue
        if list(was["parts"]) != list(now["parts"]):
            was = dict(was, q=was["q"][::-1])
        if abs(misses(now, was)) > STEP_TOL[now["units"][1]]:
            out.append({"joint": name, "label": joint.Label,
                        "parts": [assembly.Document.getObject(part).Label for part in now["parts"]]})
    return out


def remember_all(assembly, edited) -> None:
    """The pose is the one the couplings among ``edited`` (joints made, changed or switched on) are in step in from now on."""
    for joint in edited:
        if str(getattr(joint, "JointType", "")) in COUPLERS and not getattr(joint, "Suppressed", False):
            remember(joint, assembly)


# -- limits ------------------------------------------------------------------------------------------------------


def connector_values(joint) -> dict:
    """{"length": mm, "angle": deg} of the second connector along and about the first one."""
    now = frame(joint, 1).inverse().multiply(frame(joint, 2))
    x = _axis(now, (1, 0, 0))
    return {"length": now.Base.z, "angle": math.degrees(math.atan2(x.y, x.x))}


def limits(assembly) -> dict:
    """{joint: {label, parts, frame, length / angle: (value, min, max)}} of the active joints with limits."""
    out = {}
    for joint in joints(assembly):
        asked = {kind: tuple(float(getattr(joint, f"{prop}{end}")) if getattr(joint, f"Enable{prop}{end}", False) else None
                             for end in ("Min", "Max")) for kind, prop in (("length", "Length"), ("angle", "Angle"))}
        if not any(value is not None for pair in asked.values() for value in pair):
            continue
        value = connector_values(joint)
        out[joint.Name] = {"label": joint.Label, "parts": (joint.Reference1[0].Name, joint.Reference2[0].Name), "frame": frame(joint, 1),
                           **{kind: (value[kind], *pair) for kind, pair in asked.items() if pair != (None, None)}}
    return out


def room(assembly, target) -> list:
    """How far ``target`` can go along its joints to fixed parts: (label, world direction, least and most mm, the limits
    there) for each length limit. None stands for no limit on that side."""
    fixed, out = fixed_names(assembly), []
    for row in limits(assembly).values():
        parts = row["parts"]
        if "length" not in row or target.Name not in parts or parts[parts[0] == target.Name] not in fixed:
            continue
        value, low, high = row["length"]
        ends = [(None if end is None else end - value, end) for end in (low, high)]
        axis = _axis(row["frame"])
        if parts[0] == target.Name:
            axis = axis * -1
        (least, low), (most, high) = ends
        out.append((row["label"], axis, None if least is None else min(least, 0.0), None if most is None else max(most, 0.0),
                    low, high))
    return out


def past_limits(assembly, start, last=None) -> list:
    """The limits the pose is outside of and farther than at ``start`` (``limits`` before the change), as rows {joint, label,
    kind, value, limit, set, parts, frame}: ``set`` is the joint's limit, ``limit`` the value it may have (farther out for a
    joint that stood outside). ``last``: the angles of the step before, so that a turn past 180 deg is not taken for one from
    the other side; it is updated."""
    out = []
    for name, now in limits(assembly).items():
        was = start.get(name, {})
        for kind in UNITS:
            if kind not in now:
                continue
            value, low, high = now[kind]
            first = was[kind][0] if kind in was else None
            if kind == "angle" and last is not None:
                value = last[name] = near(value, last.get(name, value if first is None else first))
            for end, sign in ((low, -1.0), (high, 1.0)):
                if end is None:
                    continue
                limit = end if first is None else sign * max(sign * end, sign * first)
                if sign * (value - limit) > LIMIT_TOL:
                    out.append({"joint": name, "label": now["label"], "kind": kind, "value": value, "limit": limit, "set": end,
                                "parts": now["parts"], "frame": now["frame"]})
    return out


def _back(assembly, name, row) -> None:
    """Put the joint of ``row`` on its limit by moving the part ``name`` along or about the joint's axis."""
    import FoamApp
    by = row["limit"] - row["value"]
    shift = (FoamApp.Placement(FoamApp.Vector(0, 0, by), FoamApp.Rotation()) if row["kind"] == "length" else
             FoamApp.Placement(FoamApp.Vector(), FoamApp.Rotation(FoamApp.Vector(0, 0, 1), by)))
    if name == row["parts"][0]:
        shift = shift.inverse()
    move(assembly, assembly.Document.getObject(name), row["frame"].multiply(shift).multiply(row["frame"].inverse()))


def keep_limits(assembly, target, start, was, last=None, stays=False) -> tuple:
    """After ``target`` was moved and the assembly solved: a part joined to it with a limit is taken along, and where that one
    stands fixed or at its own limit the target goes back. ``was``: ``states`` before the move. ``stays``: the target keeps
    its place. Returns (rows of the limits that held the target, rows still outside)."""
    over = past_limits(assembly, start, last)
    if not over:
        return [], []
    stuck = fixed_names(assembly) | ({target.Name} if stays else set())
    pairs = [{joint.Reference1[0].Name, joint.Reference2[0].Name} for joint in joints(assembly)]
    depth, front = {target.Name: 0}, [target.Name]
    for name in front:
        for other in set().union(*(pair for pair in pairs if name in pair)) - depth.keys():
            depth[other] = depth[name] + 1
            front.append(other)
    held, taken = {}, {}
    for _round in range(min(2 * len(depth) + 2, 60)):
        if not over:
            break
        row = over[0]
        key = row["joint"], row["kind"]
        close, far = sorted(row["parts"], key=lambda name: depth.get(name, 1 << 30))
        part = far
        if key in taken:  # the solve left it a hair outside
            part = taken[key]
        elif far in stuck:
            held[key] = row
            if close in stuck:
                break
            part = taken[key] = close
            stuck.add(close)
        _back(assembly, part, row)
        code, left = solve_in_step(assembly, target, was, stays)
        if code not in (0, -6) or left:
            over = past_limits(assembly, start, last) or [row]
            break
        over = past_limits(assembly, start, last)
    return list(held.values()), [row for row in over if abs(row["value"] - row["limit"]) > 1.0e-3]


def limit_text(row, key: str = "set") -> str:
    return f"{row[key]:.4g} {UNITS[row['kind']]}"
