# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-026 wave 6: the pure-Python grader of the model replay and orientation checks.

No FoamCAD import, so the unit suite tests it on plain CPython (Test/test_replay_grade.py).

A model's ``spec.json`` (beside its ``recipe.json`` in ``Documentation/tutorials/<slug>/``) holds:

- ``targets``: one entry per graded object, ``{"object": name, "what": text, ...}`` with any of
  ``volume``, ``area`` (each with ``tol``, an absolute tolerance, or ``rel``, a relative one; default rel 1e-6),
  ``extents`` ([dx, dy, dz], ``bbox_tol`` absolute, default 1e-3), ``solids``, ``shells``, ``faces``, ``valid``, ``visible``,
  ``absent`` (true: the object must not be in the document, e.g. a pull folded away),
  ``same_as`` (another object whose volume and area this one must equal to ``rel``),
  ``delta`` ({"from": object, "volume": dv}: this object's volume minus the other's, to ``tol``),
  ``distance_to`` ({"object": other, "distance": d, "tol": t}: the least distance between the two shapes, e.g. a
  clearance or a gap), ``common_with`` ({"object": other, "volume": v, "tol": t}: the volume the two share, 0 for no
  interference), and ``bug`` (the open register row a failure of this target is, named in the failure text).
- ``steps``: ``{step_id: "BUG-nnnn"}`` for recipe steps an open row makes refuse.

``measured`` maps an object name to ``None`` (not built) or a dict with ``volume``, ``area``, ``extents``,
``solids``, ``shells``, ``faces``, ``valid`` and ``visible``, plus ``distance:<other>`` and ``common:<other>`` for the pairs
the targets name (``pairs(spec)``).
"""

from __future__ import annotations

DEFAULT_REL = 1e-6
DEFAULT_BBOX_TOL = 1e-3


def close(value, expected, tol=None, rel=None):
    """True when *value* is within *tol* (absolute) or *rel* (relative to *expected*) of *expected*."""
    if value is None or expected is None:
        return False
    if tol is None:
        rel = DEFAULT_REL if rel is None else rel
        tol = rel * max(abs(expected), 1e-12)
    return abs(value - expected) <= tol


def _bug(entry):
    return " -- open row %s" % entry["bug"] if entry.get("bug") else ""


def grade_target(entry, measured):
    """[(ok, text)] for one target."""
    name = entry["object"]
    label = "%s (%s)" % (name, entry["what"]) if entry.get("what") else name
    got = measured.get(name)
    if entry.get("absent"):
        ok = got is None
        return [(ok, "%s: %s%s" % (label, "not in the document" if ok else "still in the document", "" if ok else _bug(entry)))]
    if got is None:
        return [(False, "%s: not built%s" % (label, _bug(entry)))]
    rows = []
    tol, rel = entry.get("tol"), entry.get("rel")
    for key in ("volume", "area"):
        if key in entry:
            rows.append((close(got.get(key), entry[key], tol, rel),
                         "%s: %s %.6f, expected %.6f" % (label, key, got.get(key) or 0.0, entry[key])))
    if "extents" in entry:
        bt = entry.get("bbox_tol", DEFAULT_BBOX_TOL)
        ext = got.get("extents") or [0.0, 0.0, 0.0]
        rows.append((all(abs(a - b) <= bt for a, b in zip(ext, entry["extents"])),
                     "%s: bounding box %s, expected %s" % (label, [round(v, 4) for v in ext], entry["extents"])))
    for key in ("solids", "shells", "faces", "valid", "visible"):
        if key in entry:
            rows.append((got.get(key) == entry[key], "%s: %s %s, expected %s" % (label, key, got.get(key), entry[key])))
    if "same_as" in entry:
        other = measured.get(entry["same_as"])
        r = entry.get("rel", DEFAULT_REL)
        ok = other is not None and close(got.get("volume"), other.get("volume"), rel=r) \
            and close(got.get("area"), other.get("area"), rel=r)
        rows.append((ok, "%s: volume and area equal %s's to %g relative (%s / %s)"
                     % (label, entry["same_as"], r, _pair(got), _pair(other))))
    if "delta" in entry:
        other = measured.get(entry["delta"]["from"])
        dv = None if other is None else got["volume"] - other["volume"]
        rows.append((close(dv, entry["delta"]["volume"], entry["delta"].get("tol", 1e-3)),
                     "%s: volume change from %s %s, expected %.4f"
                     % (label, entry["delta"]["from"], "n/a" if dv is None else "%.4f" % dv,
                        entry["delta"]["volume"])))
    for key, word in (("distance_to", "distance"), ("common_with", "common")):
        if key in entry:
            pair = entry[key]
            value = got.get("%s:%s" % (word, pair["object"]))
            rows.append((close(value, pair[{"distance": "distance", "common": "volume"}[word]], pair.get("tol", 1e-6)),
                         "%s: %s with %s %s, expected %s" % (
                             label, "least distance" if word == "distance" else "common volume", pair["object"],
                             "n/a" if value is None else "%.6f" % value,
                             pair.get("distance", pair.get("volume")))))
    suffix = _bug(entry)
    return [(ok, text if ok else text + suffix) for ok, text in rows]


def pairs(spec):
    """[(object, other, "distance" | "common")] the targets of *spec* ask to be measured."""
    out = []
    for entry in spec.get("targets", []):
        for key, word in (("distance_to", "distance"), ("common_with", "common")):
            if key in entry:
                out.append((entry["object"], entry[key]["object"], word))
    return out


def _pair(m):
    return "n/a" if m is None else "%.6f, %.6f" % (m.get("volume") or 0.0, m.get("area") or 0.0)


def grade(spec, measured, refused=None):
    """[(ok, text)] for a whole model: each refused step, then each target.

    *refused* maps a step id to the facade's message for each step that did not commit."""
    rows = []
    known = spec.get("steps", {})
    for step, message in (refused or {}).items():
        bug = known.get(step)
        rows.append((False, "step %s did not commit: %s%s" % (step, message, " -- open row %s" % bug if bug else "")))
    for entry in spec.get("targets", []):
        rows.extend(grade_target(entry, measured))
    return rows


def compare_orientations(op, results, rel=1e-6):
    """[(ok, text)] for one operation run in several orientations.

    *results* maps an orientation name to ``None`` (refused) or a dict with ``volume``, ``area`` and ``valid``;
    every orientation must give a valid result whose volume and area match the first orientation's to *rel*."""
    rows = []
    names = list(results)
    for name in names:
        got = results[name]
        rows.append((got is not None and bool(got.get("valid")),
                     "%s %s: a valid result%s" % (op, name, "" if got else " (refused or empty)")))
    base = results[names[0]] if names else None
    for name in names[1:]:
        got = results[name]
        for key in ("volume", "area"):
            ok = base is not None and got is not None and close(got.get(key), base.get(key), rel=rel)
            rows.append((ok, "%s %s: %s %s matches %s %s to %g relative"
                         % (op, name, key, _num(got, key), names[0], _num(base, key), rel)))
    return rows


def _num(m, key):
    return "n/a" if m is None or m.get(key) is None else "%.9g" % m[key]
