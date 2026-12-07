# SPDX-License-Identifier: LGPL-2.1-or-later
"""Reload-and-compare check of a recovery payload (debug / validation mode).

Opens the payload hidden and compares object names, types and property values with the
live document. It needs FoamCAD and the thread that owns documents, so it is not part of
the pure-Python ``foamcad.release`` package. Slow on large documents: for tests and for
``FOAMCAD_AUTOSAVE_VERIFY=reload``, never the default.
"""


_SKIP_PROPERTIES = frozenset({
    "FileName", "Uid", "TransientDir", "LastModifiedDate", "LastModifiedBy", "CreationDate",
    "Id", "Material", "Comment",
    # Part::PropertyShapeCache (Part/App/PropertyTopoShape.cpp, SHAPE_CACHE_NAME) is created lazily on a
    # shape query and registered Prop_NoPersist | Prop_Output | Prop_Hidden: no save path writes it, so a
    # reloaded document never has it whether or not the live one does (M4P-D2: the one flaky
    # "Assembly._Part_ShapeCache != <missing>" verify failure in the 40-cycle GUI stress).
    "_Part_ShapeCache",
})


def _plain(value):
    """A comparable form of a property value, or None when it is not comparable."""
    if isinstance(value, (bool, int, str)) or value is None:
        return value
    if isinstance(value, float):
        return round(value, 9)
    if isinstance(value, (list, tuple)):
        items = [_plain(v) for v in value]
        return items
    name = type(value).__name__
    if name == "Placement":
        return [_plain(v) for v in (*value.Base, *value.Rotation.Q)]
    if name == "Vector":
        return [_plain(v) for v in value]
    if name == "Rotation":
        return [_plain(v) for v in value.Q]
    if name == "Matrix":
        return [_plain(v) for v in value.A]
    if hasattr(value, "Name") and hasattr(value, "TypeId"):  # a link target
        return "obj:" + value.Name
    if hasattr(value, "Volume") and hasattr(value, "ShapeType"):
        try:
            return ["shape", value.ShapeType, round(value.Volume, 6), round(value.Area, 6), len(value.Faces)]
        except Exception:  # noqa: BLE001 - null shape
            return ["shape", "null"]
    return None


def snapshot_model(document) -> dict:
    """Object name -> (type, {property: comparable value}) for comparing two documents."""
    model = {}
    for obj in document.Objects:
        props = {}
        for name in obj.PropertiesList:
            if name in _SKIP_PROPERTIES:
                continue
            try:
                value = _plain(getattr(obj, name))
            except Exception:  # noqa: BLE001 - unreadable on one side shows as a difference below
                value = "<unreadable>"
            if value is not None or name in ("Label",):
                props[name] = value
        model[obj.Name] = (obj.TypeId, props)
    return model


def _same_colour(prop, value, other):
    # App::Part.Color is stored with alpha 0.0 live and reloads with 1.0 on the stock synchronous
    # saveCopy as well (verified on the unmodified path), so only RGB is compared for Color.
    return (prop == "Color" and isinstance(value, (list, tuple)) and isinstance(other, (list, tuple))
            and len(value) == 4 and len(other) == 4 and list(value[:3]) == list(other[:3]))


def compare_models(live: dict, recovered: dict) -> list:
    """Differences between two :func:`snapshot_model` results (empty when equal)."""
    problems = []
    if set(live) != set(recovered):
        missing = sorted(set(live) - set(recovered))[:5]
        extra = sorted(set(recovered) - set(live))[:5]
        problems.append("object sets differ: missing %s, extra %s" % (missing, extra))  # i18n-ok: log-only record
    for name in sorted(set(live) & set(recovered)):
        if live[name][0] != recovered[name][0]:
            problems.append("%s: type %s != %s" % (  # i18n-ok: log-only record
                name, live[name][0], recovered[name][0]))
            continue
        for prop, value in live[name][1].items():
            other = recovered[name][1].get(prop, "<missing>")
            if other != value and not _same_colour(prop, value, other):
                problems.append("%s.%s: %r != %r" % (name, prop, value, other))  # i18n-ok: log-only record
        if len(problems) > 50:
            break
    return problems


def _reopen(path):
    import FoamApp

    reopened = FoamApp.openDocument(str(path), True)
    try:
        return snapshot_model(reopened)
    finally:
        FoamApp.closeDocument(reopened.Name)


def _key(problem):
    return problem.split(":", 1)[0]


def reload_and_compare(document, payload) -> list:
    """Open ``payload`` hidden, compare it with ``document``, close it; return differences.

    Some properties never survive a reload even through the stock synchronous ``saveCopy`` (runtime
    caches, identifiers regenerated on open). When the payload differs, the same comparison is made
    for a synchronous copy and only the differences it does not share are returned, so the mode
    reports what the slicing changed, not what a reload always changes.
    """
    import os
    import tempfile

    live = snapshot_model(document)
    problems = compare_models(live, _reopen(payload))
    if not problems:
        return []
    baseline = set()
    handle, path = tempfile.mkstemp(suffix=".foamcad", prefix="foamcad-verify-")
    os.close(handle)
    try:
        document.saveCopy(path)
        baseline = {_key(p) for p in compare_models(live, _reopen(path))}
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass
    return [p for p in problems if _key(p) not in baseline]
