# SPDX-License-Identifier: LGPL-2.1-or-later
"""Read-only mobility and conflict diagnostics for native Assembly joints.

The native OndselSolver exposes no degree-of-freedom count and no conflict
list to Python: ``AssemblyObject.solve()`` returns 0 on success, -6 without a
grounded part, -1 on a solver exception and -7 when it dropped a relation that
does not hold where the parts are now (a second, different Distance joint
between the same faces; before BUG-5031 that "solved" with code 0).  This
module therefore analyses the document's *own* joints without moving anything:

* ``collect`` reads bodies, grounded parts and joint connector frames from the
  native objects (the only FoamCAD-dependent part);
* ``analyze`` is pure numpy.  It writes each joint as the algebraic relation
  the native solver enforces between the two connector frames, finds the
  nearest pose that satisfies all of them (Levenberg-Marquardt on copies of
  the poses), and takes the rank of the relation Jacobian there.

Results are instantaneous (first-order) mobility at the satisfied pose: the
count is exact away from singular poses (a toggle position of a linkage shows
an extra instantaneous DOF).  Joint kinds without a closed-form relation here
(couplers, Distance between curved geometry) make ``dof`` an upper bound and
are named in ``limits``.  No second constraint model is stored.
"""

from __future__ import annotations

import math
import time
from typing import Any

#: What ``AssemblyObject.solve()`` returns when the parts moved, but a joint does not hold (BUG-5031).
NOT_HELD = -7

#: Joint types whose relation is modelled exactly, with the scalar equation count.
EQUATIONS = {
    "Fixed": 6, "Revolute": 5, "Cylindrical": 4, "Slider": 5, "Ball": 3,
    "Parallel": 2, "Perpendicular": 1, "Angle": 1,
}
#: Joint types that couple two other joints' motions; one velocity relation each.
COUPLERS = ("RackPinion", "Screw", "Gears", "Belt")
#: Largest number of equations an unmodelled Distance geometry pair can add.
_UNMODELLED_DISTANCE_MAX = 5

#: Distance between two edges: their axes, a straight edge being one of radius 0 (BUG-4964, 4970).
_EDGE_PAIRS = ("line-line", "line-circle", "circle-line", "circle-circle")

CONSISTENT_TOL = 1e-6   # mm of residual (rotation residuals are scaled to mm)
RANK_TOL = 1e-7         # relative singular value cut for the Jacobian


def to_plain(value):
    """JSON-safe copy of a report (numpy scalars and tuples become Python ones)."""
    if isinstance(value, dict):
        return {str(k): to_plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [to_plain(v) for v in value]
    if hasattr(value, "item") and not isinstance(value, (str, bytes)):
        return value.item()
    return value


def _np():
    import numpy as np
    return np


# ---------------------------------------------------------------- rigid math

def _hat(w):
    np = _np()
    return np.array([[0.0, -w[2], w[1]], [w[2], 0.0, -w[0]], [-w[1], w[0], 0.0]])


def _exp_rot(w):
    np = _np()
    theta = float(np.linalg.norm(w))
    k = _hat(w)
    if theta < 1e-12:
        return np.eye(3) + k
    return (np.eye(3) + math.sin(theta) / theta * k
            + (1.0 - math.cos(theta)) / (theta * theta) * (k @ k))


def _apply_twist(W, xi, scale):
    """Left-multiply world pose ``W`` by a small twist (rotation scaled to length)."""
    np = _np()
    R = _exp_rot(xi[:3] / scale)
    out = np.array(W, dtype=float)
    out[:3, :3] = R @ W[:3, :3]
    out[:3, 3] = R @ W[:3, 3] + xi[3:]
    return out


def _inv(T):
    np = _np()
    out = np.eye(4)
    out[:3, :3] = T[:3, :3].T
    out[:3, 3] = -T[:3, :3].T @ T[:3, 3]
    return out


# ------------------------------------------------------------- joint relations

def joint_residual(joint: dict, F1, F2, scale: float):
    """Algebraic relation of one joint as a vector in mm (empty if unmodelled)."""
    np = _np()
    kind = joint["type"]
    T = _inv(F1) @ F2
    p, R = T[:3, 3], T[:3, :3]
    if kind == "Fixed":
        # The native Fixed holds the frames square, matched or flipped (BUG-3697: the skew part of R loses two
        # equations at the flipped pose, so a part fixed face to face still counted 2 DOF).
        return np.concatenate([p, scale * np.array([R[2, 1], R[0, 2], R[1, 0]])])
    if kind == "Revolute":
        return np.array([p[0], p[1], p[2], scale * R[0, 2], scale * R[1, 2]])
    if kind == "Cylindrical":
        return np.array([p[0], p[1], scale * R[0, 2], scale * R[1, 2]])
    if kind == "Slider":
        return np.array([p[0], p[1], scale * R[0, 2], scale * R[1, 2], scale * R[1, 0]])
    if kind == "Ball":
        return p.copy()
    if kind == "Parallel":
        return np.array([scale * R[0, 2], scale * R[1, 2]])
    if kind == "Perpendicular":
        return np.array([scale * R[2, 2]])
    if kind == "Angle":
        return np.array([scale * (R[2, 2] - math.cos(math.radians(joint.get("angle", 0.0))))])
    if kind == "Distance":
        geometry = joint.get("distance_geometry")
        d = float(joint.get("distance", 0.0))
        if geometry == "plane-plane":
            return np.array([scale * R[0, 2], scale * R[1, 2], p[2] - d])
        if geometry == "point-point":
            return p.copy() if abs(d) < 1e-9 else np.array([float(np.linalg.norm(p)) - abs(d)])
        if geometry in ("point-plane", "plane-point"):
            # signed distance of the point from the plane along the plane normal
            if geometry == "point-plane":   # reference 2 carries the plane
                value = float((F1[:3, 3] - F2[:3, 3]) @ F2[:3, 2])
            else:
                value = float((F2[:3, 3] - F1[:3, 3]) @ F1[:3, 2])
            sign = joint.setdefault("_sign", 1.0 if value >= 0.0 else -1.0)
            return np.array([value - sign * abs(d)])
        if geometry in ("plane-cylinder", "cylinder-plane", "plane-sphere", "sphere-plane"):
            # BUG-3690: Tangent of a curved face on a plane (the native line / point in plane joint)
            plane, curved = (F1, F2) if geometry.startswith("plane") else (F2, F1)
            value = float((curved[:3, 3] - plane[:3, 3]) @ plane[:3, 2])
            sign = joint.setdefault("_sign", 1.0 if value >= 0.0 else -1.0)
            row = [value - sign * abs(d + joint.get("radius", 0.0))]
            if "cylinder" in geometry:
                row.append(scale * float(curved[:3, 2] @ plane[:3, 2]))
            return np.array(row)
        if geometry in ("cylinder-cylinder", *_EDGE_PAIRS, "cylinder-sphere", "sphere-cylinder", "sphere-sphere"):
            apart = abs(d + joint.get("radius", 0.0))
            if geometry == "sphere-sphere":
                return np.array([float(np.linalg.norm(p)) - apart])
            axis, other = (F1, F2) if geometry.startswith("cylinder") else (F2, F1)
            v = other[:3, 3] - axis[:3, 3]
            off = float(np.linalg.norm(v - (v @ axis[:3, 2]) * axis[:3, 2]))
            if geometry == "cylinder-cylinder" or geometry in _EDGE_PAIRS:  # BUG-4964: two edges as two axes
                return np.array([scale * R[0, 2], scale * R[1, 2], off - apart])
            return np.array([off - apart])
    return np.zeros(0)


def is_modelled(joint: dict) -> bool:
    kind = joint["type"]
    if kind in EQUATIONS:
        return True
    return kind == "Distance" and joint.get("distance_geometry") in (
        "plane-plane", "point-point", "point-plane", "plane-point", "plane-cylinder", "cylinder-plane",
        "plane-sphere", "sphere-plane", "cylinder-cylinder", *_EDGE_PAIRS, "cylinder-sphere", "sphere-cylinder",
        "sphere-sphere")


def _limit_state(joint: dict, F1, F2):
    """State of the joint's enabled min/max limits at the current pose."""
    np = _np()
    out = []
    T = _inv(F1) @ F2
    for kind, key_min, key_max, value in (
            ("length", "length_min", "length_max", float(T[2, 3])),
            ("angle", "angle_min", "angle_max",
             math.degrees(math.atan2(T[1, 0], T[0, 0])))):
        lo, hi = joint.get(key_min), joint.get(key_max)
        if lo is None and hi is None:
            continue
        tol = 1e-6 if kind == "length" else 1e-5
        state = "inside"
        if lo is not None and value < lo - tol or hi is not None and value > hi + tol:
            state = "violated"
        elif lo is not None and abs(value - lo) <= tol:
            state = "at_min"
        elif hi is not None and abs(value - hi) <= tol:
            state = "at_max"
        out.append({"joint": joint["name"], "kind": kind, "min": lo, "max": hi,
                    "value": value, "state": state})
    return out


# ------------------------------------------------------------------- analysis

class _Model:
    def __init__(self, bodies, joints):
        np = _np()
        self.bodies = bodies
        self.joints = joints
        self.index = {b["name"]: i for i, b in enumerate(bodies)}
        self.W = [np.array(b["world"], dtype=float) for b in bodies]
        self.scale = 1.0
        points = [W[:3, 3] for W in self.W]
        for j in joints:
            for key in ("local1", "local2"):
                points.append(np.array(j[key], dtype=float)[:3, 3])
        if len(points) > 1:
            pts = np.array(points)
            self.scale = max(1.0, float(np.linalg.norm(pts.max(0) - pts.min(0))))

    def frames(self, j, W):
        a, b = self.index[j["body1"]], self.index[j["body2"]]
        import numpy
        return (W[a] @ numpy.array(j["local1"], dtype=float),
                W[b] @ numpy.array(j["local2"], dtype=float))

    def residual(self, j, W):
        F1, F2 = self.frames(j, W)
        return joint_residual(j, F1, F2, self.scale)


def _connected_to_ground(bodies, joints):
    grounded = {b["name"] for b in bodies if b.get("grounded")}
    reached = set(grounded)
    changed = True
    while changed:
        changed = False
        for j in joints:
            a, b = j["body1"], j["body2"]
            if (a in reached) != (b in reached):
                reached.update((a, b))
                changed = True
    return reached


def _jacobian(model, joints, movable, W, h=1e-5):
    """Central-difference Jacobian of the stacked residuals (rows x 6*len(movable))."""
    np = _np()
    col = {name: 6 * k for k, name in enumerate(movable)}
    blocks, rows = [], 0
    n = 6 * len(movable)
    sizes = [len(model.residual(j, W)) for j in joints]
    J = np.zeros((sum(sizes), n))
    for j, size in zip(joints, sizes):
        if size == 0:
            continue
        for name in {j["body1"], j["body2"]}:
            if name not in col:
                continue
            i = model.index[name]
            for axis in range(6):
                xi = np.zeros(6)
                xi[axis] = h
                saved = W[i]
                W[i] = _apply_twist(saved, xi, model.scale)
                plus = model.residual(j, W)
                W[i] = _apply_twist(saved, -xi, model.scale)
                minus = model.residual(j, W)
                W[i] = saved
                J[rows:rows + size, col[name] + axis] = (plus - minus) / (2 * h)
        rows += size
    return J


def _stack(model, joints, W):
    np = _np()
    parts = [model.residual(j, W) for j in joints]
    return np.concatenate(parts) if parts else np.zeros(0)


def _solve_pose(model, joints, movable, W, iterations=60):
    """Levenberg-Marquardt on copies of the poses; returns (poses, max |r|)."""
    np = _np()
    W = [w.copy() for w in W]
    if not movable or not joints:
        r = _stack(model, joints, W)
        return W, float(np.abs(r).max()) if r.size else 0.0
    lam = 1e-3
    r = _stack(model, joints, W)
    cost = float(r @ r)
    for _ in range(iterations):
        if r.size == 0 or float(np.abs(r).max()) < 1e-10:
            break
        J = _jacobian(model, joints, movable, W)
        g = J.T @ r
        improved = False
        for _try in range(12):
            A = J.T @ J + lam * np.eye(J.shape[1])
            try:
                delta = np.linalg.solve(A, -g)
            except np.linalg.LinAlgError:
                lam *= 10
                continue
            trial = [w.copy() for w in W]
            for k, name in enumerate(movable):
                i = model.index[name]
                trial[i] = _apply_twist(W[i], delta[6 * k:6 * k + 6], model.scale)
            rt = _stack(model, joints, trial)
            ct = float(rt @ rt)
            if ct < cost:
                W, r, cost, lam = trial, rt, ct, max(lam / 5.0, 1e-12)
                improved = True
                break
            lam *= 10
        if not improved:
            break
    return W, float(np.abs(r).max()) if r.size else 0.0


def _per_joint_residual(model, joints, W):
    np = _np()
    out = {}
    for j in joints:
        r = model.residual(j, W)
        out[j["name"]] = float(np.abs(r).max()) if r.size else 0.0
    return out


def analyze(bodies: list[dict], joints: list[dict], *, detail: bool = True) -> dict:
    """Mobility report for one assembly scope.

    ``bodies``: ``{name, label, grounded, world}`` (4x4 world pose, row-major).
    ``joints``: ``{name, label, type, body1, body2, local1, local2, suppressed,
    ...}`` with connector frames ``local1/local2`` relative to their bodies and
    the type-specific values (``distance``, ``angle``, limits, ``distance_geometry``).
    """
    np = _np()
    t0 = time.perf_counter()
    report: dict[str, Any] = {"bodies": len(bodies), "limits": [], "timings_ms": {}}
    active = [j for j in joints if not j.get("suppressed")]
    report["suppressed_joints"] = [j["name"] for j in joints if j.get("suppressed")]
    grounded = [b["name"] for b in bodies if b.get("grounded")]
    report["grounded"] = grounded
    if not bodies:
        report.update(classification="empty", dof=0, dof_exact=True,
                      message="The assembly has no components.")
        return report
    if not grounded:
        report.update(
            classification="no_ground", dof=None, dof_exact=False,
            message="No component is grounded: the native solver returns -6 and nothing "
                    "is solved. Ground one component to measure mobility.")
        return report
    reach = _connected_to_ground(bodies, active)
    movable = [b["name"] for b in bodies if b["name"] in reach and not b.get("grounded")]
    unconnected = [b["name"] for b in bodies if b["name"] not in reach]
    report["unconnected"] = unconnected
    used = [j for j in active if j["body1"] in reach and j["body2"] in reach]
    ignored = [j["name"] for j in active if j not in used]
    if ignored:
        report["limits"].append(
            "relations %s join only bodies that are not connected to a grounded "
            "component; the native solver ignores them" % ignored)
    model = _Model([b for b in bodies], used)
    fixed = {b["name"] for b in bodies if b.get("grounded")}
    modelled = [j for j in used if is_modelled(j)]
    unmodelled = [j for j in used if not is_modelled(j)]
    unmod_names = {}
    for j in unmodelled:
        kind = j["type"]
        if kind in COUPLERS:
            unmod_names[j["name"]] = (1, "%s coupler joins the motion of two other joints" % kind)
        elif kind == "Distance":
            unmod_names[j["name"]] = (
                _UNMODELLED_DISTANCE_MAX,
                "Distance between %s geometry has no relation modelled here"
                % (j.get("distance_geometry") or "unrecognised"))
        else:
            unmod_names[j["name"]] = (_UNMODELLED_DISTANCE_MAX, "%s joint is not modelled" % kind)
    # Relations only count if both ends can be evaluated at world poses.
    start_res = _per_joint_residual(model, modelled, model.W)
    scale = model.scale
    tol = CONSISTENT_TOL * max(1.0, scale / 100.0)
    report["pose_satisfied"] = all(v <= tol for v in start_res.values())
    t1 = time.perf_counter()
    W, worst = _solve_pose(model, modelled, movable, model.W)
    consistent = worst <= tol
    t2 = time.perf_counter()
    report["timings_ms"]["pose_solve"] = round((t2 - t1) * 1000, 3)
    rows = {}
    J = _jacobian(model, modelled, movable, W)
    sizes = [len(model.residual(j, W)) for j in modelled]
    cursor = 0
    for j, size in zip(modelled, sizes):
        rows[j["name"]] = (cursor, size)
        cursor += size
    n = 6 * len(movable)
    equations = J.shape[0]
    if n and equations:
        s = np.linalg.svd(J, compute_uv=False)
        rank = int((s > RANK_TOL * s[0]).sum()) if s[0] > 0 else 0
    else:
        rank = 0
    dof_modelled = n - rank
    max_removed = sum(v[0] for v in unmod_names.values())
    dof_exact = not unmodelled or dof_modelled == 0   # unmodelled relations only remove DOF
    report["dof"] = dof_modelled
    if unmodelled and not dof_exact:
        report["dof_lower_bound"] = max(0, dof_modelled - max_removed)
        report["limits"].extend(sorted({v[1] for v in unmod_names.values()}))
        report["unmodelled_joints"] = list(unmod_names)
    report["dof_exact"] = dof_exact
    report["equations"] = equations
    report["rank"] = rank
    report["redundant_equations"] = max(0, equations - rank) if consistent else None
    report["pose_satisfied_after_solve"] = consistent
    # Which relations are redundant, given the ones before them.
    redundant = []
    if consistent and equations > rank and detail:
        prev = 0
        for j in modelled:
            start, size = rows[j["name"]]
            if not size:
                continue
            sub = J[:start + size]
            sv = np.linalg.svd(sub, compute_uv=False) if sub.size and n else np.zeros(0)
            r_now = int((sv > RANK_TOL * sv[0]).sum()) if sv.size and sv[0] > 0 else 0
            extra = size - (r_now - prev)
            prev = r_now
            if extra > 0:
                redundant.append({"joint": j["name"], "redundant_equations": extra,
                                  "of": size})
    report["redundant_joints"] = redundant
    # Per-body remaining DOF: dimension of the body's motion subspace.
    per_body = {}
    null = None
    if n:
        _u, sv, vt = np.linalg.svd(J, full_matrices=True) if equations else (
            None, np.zeros(0), np.eye(n))
        nr = int((sv > RANK_TOL * sv[0]).sum()) if sv.size and sv[0] > 0 else 0
        null = vt[nr:].T if nr < n else np.zeros((n, 0))
    for b in bodies:
        name = b["name"]
        if name in fixed:
            per_body[name] = {"label": b.get("label", name), "dof": 0, "state": "grounded"}
        elif name in unconnected:
            per_body[name] = {"label": b.get("label", name), "dof": 6, "state": "unconnected"}
        else:
            k = movable.index(name)
            block = null[6 * k:6 * k + 6] if null is not None else np.zeros((6, 0))
            d = int(np.linalg.matrix_rank(block, tol=1e-7)) if block.size else 0
            per_body[name] = {"label": b.get("label", name), "dof": d,
                              "state": "fixed" if d == 0 else "movable"}
    report["per_body"] = per_body
    # Conflicts: which relations cannot hold together.
    conflicting, violated = [], []
    if not consistent:
        res = _per_joint_residual(model, modelled, W)
        violated = [name for name, v in res.items() if v > tol]
        critical = []
        for j in modelled:  # a satisfied relation may still be the odd one out
            rest = [k for k in modelled if k is not j]
            _w, w2 = _solve_pose(model, rest, movable, model.W, iterations=40)
            if w2 <= tol:
                critical.append(j["name"])
        conflicting = critical or violated
        report["violated_joints"] = violated
    report["conflicting_joints"] = conflicting
    report["limit_mates"] = []
    for j in used:
        if j["type"] in ("Slider", "Cylindrical", "Revolute"):
            F1, F2 = model.frames(j, W if consistent else model.W)
            report["limit_mates"].extend(_limit_state(j, F1, F2))
    if any(m["state"] == "violated" for m in report["limit_mates"]):
        report.setdefault("limits", []).append(
            "a limit mate is violated at the current pose; limits are inequalities "
            "and do not reduce the DOF count")
    # Classification.
    if not consistent:
        cls = "inconsistent"
    elif dof_modelled == 0:
        cls = ("over_constrained_redundant" if equations > rank and not unmodelled
               else "fully_constrained")
    else:
        cls = "under_constrained"
    report["classification"] = cls
    report["mechanism_dof"] = dof_modelled if consistent else None
    report["unconnected_dof"] = 6 * len(unconnected)
    if unconnected and cls in ("fully_constrained", "over_constrained_redundant"):
        report["classification"] = "under_constrained"  # BUG-5181: a part with no mate is free
    report["message"] = _message(report)
    report = to_plain(report)
    report["timings_ms"]["analysis_total"] = round((time.perf_counter() - t0) * 1000, 3)
    report["timings_ms"]["collect_to_rank"] = round((time.perf_counter() - t2) * 1000, 3)
    return report


def _message(report: dict) -> str:
    cls = report["classification"]
    dof = report.get("dof")
    exact = "" if report.get("dof_exact", True) else " (upper bound)"
    if cls == "inconsistent":
        names = ", ".join(report.get("conflicting_joints") or report.get("violated_joints") or ["?"])
        return "Inconsistent: these relations cannot all hold: " + names
    if cls == "under_constrained":
        text = "Under-constrained: %d DOF%s" % (dof + report.get("unconnected_dof", 0), exact)
    elif cls == "over_constrained_redundant":
        names = ", ".join(r["joint"] for r in report.get("redundant_joints", ())) or "?"
        text = "Fully constrained with redundant relations (%d extra equations): %s" % (
            report["redundant_equations"], names)
    else:
        text = "Fully constrained (0 DOF)"
    if report.get("redundant_equations") and cls == "under_constrained":
        text += "; %d redundant equations (%s)" % (
            report["redundant_equations"],
            ", ".join(r["joint"] for r in report["redundant_joints"]))
    if report.get("unconnected"):
        text += "; unconnected to ground: " + ", ".join(report["unconnected"])
    return text


# --------------------------------------------------- native object extraction

_SKIP_TYPES = ("Assembly::JointGroup", "Assembly::BomGroup", "Assembly::ViewGroup",
               "Assembly::SimulationGroup")


def _components(group):
    out = []
    for child in getattr(group, "Group", ()):
        if getattr(child, "TypeId", "") in _SKIP_TYPES:
            continue
        if getattr(child, "TypeId", "") == "App::DocumentObjectGroup":
            out.extend(_components(child))
        elif hasattr(child, "Placement"):
            out.append(child)
    return out


def _matrix(placement):
    np = _np()
    m = placement.toMatrix()
    return np.array([[m.A11, m.A12, m.A13, m.A14], [m.A21, m.A22, m.A23, m.A24],
                     [m.A31, m.A32, m.A33, m.A34], [0.0, 0.0, 0.0, 1.0]])


def _world(obj):
    try:
        return _matrix(obj.getGlobalPlacement())
    except Exception:  # noqa: BLE001 - objects without a global placement
        return _matrix(obj.Placement)


def _element_kind(ref):
    """'plane', 'point', 'line', 'circle', 'cylinder', 'sphere', ... of a connector."""
    try:
        sub = ref[1][0] if ref and len(ref) == 2 and ref[1] else ""
        name = sub.rsplit(".", 1)[-1]
        if not name:
            return "frame"
        shape = ref[0].getSubObject(sub, 0) if hasattr(ref[0], "getSubObject") else None
        if shape is None:
            return "unknown"
        if name.startswith("Vertex"):
            return "point"
        if name.startswith("Face"):
            return str(getattr(getattr(shape, "Surface", None), "TypeId", "") or "").replace(
                "Part::Geom", "").replace("Surface", "").lower() or "unknown"
        if name.startswith("Edge"):
            return str(getattr(getattr(shape, "Curve", None), "TypeId", "") or "").replace(
                "Part::Geom", "").lower() or "unknown"
    except Exception:  # noqa: BLE001
        return "unknown"
    return "unknown"


def _radius(ref) -> float:
    """Radius of a connector on a cylinder or sphere face or a circular edge, 0 for anything else (as the native joint
    reads it)."""
    try:
        shape = ref[0].getSubObject(ref[1][0], 0)
        return float(getattr(getattr(shape, "Curve" if shape.ShapeType == "Edge" else "Surface", None), "Radius", 0.0))
    except Exception:  # noqa: BLE001 - a whole-part or broken connector has no radius
        return 0.0


def _distance_geometry(joint, r1=None, r2=None):
    a, b = _element_kind(r1 or joint.Reference1), _element_kind(r2 or joint.Reference2)
    pair = (a, b)
    if pair == ("plane", "plane"):
        return "plane-plane"
    if pair == ("point", "point"):
        return "point-point"
    if pair == ("point", "plane"):
        return "point-plane"
    if pair == ("plane", "point"):
        return "plane-point"
    return "%s-%s" % pair


def known_elements(ref):
    """BUG-3884: *ref* with the "?" of an element name the part's map has not resolved yet taken off (pure).

    A1_alt opens with R3's shaft reference as ``['?Face9', '?Face9']`` until a recompute of the joint maps it again.
    `UtilsAssembly.getGlobalPlacement` treats any "?" reference as invalid and returns the identity, so the shaft
    was read at the origin, R3 44 mm off and pose_satisfied false for a pose that holds (a solve then moved
    nothing and read true). The object path is what places the connector; the element keeps its last name."""
    if not ref or len(ref) != 2 or not isinstance(ref[1], (list, tuple)):
        return ref
    subs = [str(sub).replace("?", "") if isinstance(sub, str) else sub for sub in ref[1]]
    return ref if list(ref[1]) == subs else (ref[0], subs)


def _part_missing(obj) -> bool:
    """BUG-3693: a component link whose target did not restore (its part file moved away)."""
    return getattr(obj, "TypeId", "") == "App::Link" and getattr(obj, "LinkedObject", True) is None


def collect(assembly) -> tuple[list[dict], list[dict]]:
    """Bodies and joints of one native assembly scope (no mutation)."""
    import UtilsAssembly  # type: ignore[import-not-found]
    np = _np()
    group = next((c for c in getattr(assembly, "Group", ())
                  if getattr(c, "TypeId", "") == "Assembly::JointGroup"), None)
    objs = {}
    for comp in _components(assembly):
        objs[comp.Name] = comp
    ground = set()
    joint_objs = []
    for joint in getattr(group, "Group", ()) if group is not None else ():
        target = getattr(joint, "ObjectToGround", None)
        if target is not None:
            ground.add(target.Name)
            objs.setdefault(target.Name, target)
        elif hasattr(joint, "JointType"):
            joint_objs.append(joint)
    for joint in joint_objs:
        for prop in ("Reference1", "Reference2"):
            ref = getattr(joint, prop, None)
            if ref and len(ref) == 2 and ref[0] is not None:
                objs.setdefault(ref[0].Name, ref[0])
    bodies = [{"name": n, "label": getattr(o, "Label", n), "grounded": n in ground,
               "world": _world(o).tolist(), "kind": getattr(o, "TypeId", "")}
              for n, o in objs.items() if not _part_missing(o)]
    joints = []
    for joint in joint_objs:
        r1, r2 = joint.Reference1, joint.Reference2
        record = {"name": joint.Name, "label": joint.Label, "type": str(joint.JointType),
                  "suppressed": bool(getattr(joint, "Suppressed", False))}
        if not (r1 and r2 and len(r1) == 2 and len(r2) == 2 and r1[0] and r2[0]):
            record.update(body1="", body2="", broken=True)
            record["suppressed"] = True
            joints.append(record)
            continue
        missing = [r[0].Name for r in (r1, r2) if _part_missing(r[0])]
        if missing:  # BUG-3693: a part whose file is gone has no geometry; its relations cannot be evaluated
            record.update(body1=r1[0].Name, body2=r2[0].Name, broken=True, missing_parts=missing)
            joints.append(record)
            continue
        b1, b2 = r1[0].Name, r2[0].Name
        r1, r2 = known_elements(r1), known_elements(r2)  # BUG-3884
        F1 = _matrix(UtilsAssembly.getJcsGlobalPlc(joint.Placement1, r1))
        F2 = _matrix(UtilsAssembly.getJcsGlobalPlc(joint.Placement2, r2))
        W1, W2 = _world(objs[b1]), _world(objs[b2])
        record.update(
            body1=b1, body2=b2,
            local1=(np.linalg.inv(W1) @ F1).tolist(), local2=(np.linalg.inv(W2) @ F2).tolist(),
            distance=float(getattr(joint, "Distance", 0.0)),
            angle=float(getattr(joint, "Angle", 0.0)))
        if record["type"] == "Distance":
            record["distance_geometry"] = _distance_geometry(joint, r1, r2)
            record["radius"] = _radius(r1) + _radius(r2)
        if getattr(joint, "EnableLengthMin", False):
            record["length_min"] = float(joint.LengthMin)
        if getattr(joint, "EnableLengthMax", False):
            record["length_max"] = float(joint.LengthMax)
        if getattr(joint, "EnableAngleMin", False):
            record["angle_min"] = float(joint.AngleMin)
        if getattr(joint, "EnableAngleMax", False):
            record["angle_max"] = float(joint.AngleMax)
        joints.append(record)
    return bodies, joints


def analyze_assembly(assembly, *, detail: bool = True) -> dict:
    """Report for ``assembly`` and, recursively, the nested sub-assemblies it owns."""
    t0 = time.perf_counter()
    bodies, joints = collect(assembly)
    t1 = time.perf_counter()
    broken = [j for j in joints if j.get("broken")]
    live = [j for j in joints if not j.get("broken")]
    report = analyze(bodies, live, detail=detail)
    report["assembly"] = assembly.Name
    report["assembly_label"] = getattr(assembly, "Label", assembly.Name)
    report["joints"] = [{"name": j["name"], "label": j.get("label", j["name"]),
                         "type": j["type"], "suppressed": j.get("suppressed", False),
                         "body1": j.get("body1"), "body2": j.get("body2")} for j in joints]
    if broken:
        report["broken_joints"] = [j["name"] for j in broken]
        report.setdefault("limits", []).append(
            "joints with an unresolved reference are skipped: %s" % [j["name"] for j in broken])
    missing = sorted({getattr(c, "Label", c.Name) for c in _components(assembly) if _part_missing(c)})
    if missing:  # BUG-3693: say which parts are gone instead of a DOF that silently counts them
        report["missing_parts"] = missing
        report["missing_part_joints"] = [j["name"] for j in joints if j.get("missing_parts")]
        skipped = [j.get("label", j["name"]) for j in joints if j.get("missing_parts")]
        report["message"] = "%s; part file missing: %s%s" % (
            report.get("message", ""), ", ".join(missing),
            " (relations skipped: %s)" % ", ".join(skipped) if skipped else "")
    report["timings_ms"]["collect"] = round((t1 - t0) * 1000, 3)
    scopes = []
    for child in getattr(assembly, "Group", ()):
        if getattr(child, "TypeId", "") == "Assembly::AssemblyObject":
            scopes.append(analyze_assembly(child, detail=detail))
    report["scopes"] = scopes
    own = report.get("mechanism_dof")
    inner = [s.get("total_dof") for s in scopes]
    if own is not None and all(v is not None for v in inner):
        report["total_dof"] = own + report.get("unconnected_dof", 0) + sum(inner)
    else:
        report["total_dof"] = None
    return report


def violated_relations(assembly) -> list[str]:
    """Names of modelled joints whose relation does not hold at the current pose."""
    return list(relation_errors(assembly))


def relation_errors(assembly) -> dict[str, float]:
    """``violated_relations`` with how far off (mm) each one is."""
    bodies, joints = collect(assembly)
    live = [j for j in joints if not j.get("broken") and not j.get("suppressed")]
    model = _Model(bodies, [j for j in live if is_modelled(j)])
    tol = CONSISTENT_TOL * max(1.0, model.scale / 100.0)
    res = _per_joint_residual(model, model.joints, model.W)
    return {name: value for name, value in res.items() if value > tol}


def limits_missed(assembly, joint) -> dict[str, tuple[float, float]]:
    """{"length" / "angle": (value, nearest allowed value)} for the limits of ``joint`` the pose is outside of."""
    bodies, joints = collect(assembly)
    record = next((j for j in joints if j["name"] == joint.Name and not j.get("broken") and not j.get("suppressed")), None)
    if record is None:
        return {}
    model = _Model(bodies, [record])
    return {row["kind"]: (row["value"], row["min"] if row["min"] is not None and row["value"] < row["min"] else row["max"])
            for row in _limit_state(record, *model.frames(record, model.W)) if row["state"] == "violated"}
