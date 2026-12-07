# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 0-D: the panel field recorder. For an open tool panel: every field, the facade key it feeds and the
value the commit sent.

Two halves:

* ``Recorder`` (inside a FoamCAD session, GUI thread): wraps ``Command.__post_init__`` so every facade command built
  in this process is logged with its id, mode, source and parameters, whichever route sends it (inline execute,
  the scheduler, the offload host), and wraps ``Gui.preview.show`` so previews that never build a ``Command`` are
  logged too. ``uninstall()`` puts both back. No product file changes.
* ``field_report(fields, values, params)`` (pure): joins the panel's fields (``ui_state`` rows), the form's own
  values (``dock._foamcad_values()``) and the parameters of the commit. A field is matched to a key by name first,
  then by an equal value that no other field has; anything left is listed as a field that sent nothing, or a key
  that no field sent.
"""
from __future__ import annotations

import threading
import time


# ----------------------------------------------------------------------------------------------- plain values

def plain(value):
    """A JSON-able copy of a facade parameter: a Quantity becomes [value, unit], sequences and maps recurse."""
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        return round(value, 9)
    unit = getattr(value, "unit", None)
    number = getattr(value, "value", None)
    if isinstance(unit, str) and isinstance(number, (int, float)):
        return [round(float(number), 9), unit]
    if isinstance(value, dict):
        return {str(k): plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [plain(v) for v in value]
    enum = getattr(value, "value", None)
    if isinstance(enum, str):
        return enum
    return str(value)


def _number(value):
    """The number in a plain value: 7, 7.0, [7.0, 'mm'], '7 mm', '7,0 mm' -> 7.0; else None."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, list) and len(value) == 2 and isinstance(value[0], (int, float)) and isinstance(value[1], str):
        return float(value[0])
    if isinstance(value, str):
        head = value.strip().split(" ")[0].replace(",", ".")
        try:
            return float(head)
        except ValueError:
            return None
    return None


def same_value(a, b) -> bool:
    if isinstance(a, bool) or isinstance(b, bool):
        return type(a) is type(b) and a == b
    if a == b:
        return True
    x, y = _number(a), _number(b)
    if x is not None and y is not None:
        return abs(x - y) <= 1e-9 * max(1.0, abs(x))
    if isinstance(a, str) and isinstance(b, str):
        return a.strip().lower() == b.strip().lower()
    return False


# ----------------------------------------------------------------------------------------------- report (pure)

def field_report(fields, values, params) -> dict:
    """Rows ``field, label, kind, shown, enabled, visible, form_value, facade_key, value_sent, matched_by``.

    ``fields``: the panel rows of ``ui_state`` (only rows with a ``field`` name are form fields; the rest are
    labels and buttons). ``values``: ``dock._foamcad_values()`` (plain). ``params``: the commit's parameters
    (plain), or None when nothing was sent.
    """
    values = values or {}
    params = dict(params or {})
    rows, used = [], set()
    named = [f for f in fields if f.get("field")]
    seen = set()
    for f in named:
        if f["field"] in seen:  # a field drawn by two widgets (a value box and its unit box): one row
            continue
        seen.add(f["field"])
        rows.append({"field": f["field"], "label": f.get("label"), "kind": f.get("kind"), "shown": f.get("value"),
                     "enabled": f.get("enabled"), "visible": f.get("visible"),
                     "form_value": values.get(f["field"]), "facade_key": None, "value_sent": None,
                     "matched_by": None})
    for name in values:
        if name not in seen:  # a form value with no widget the panel reader saw (hidden group)
            rows.append({"field": name, "label": None, "kind": None, "shown": None, "enabled": None,
                         "visible": False, "form_value": values[name], "facade_key": None, "value_sent": None,
                         "matched_by": None})
            seen.add(name)
    for row in rows:
        if row["field"] in params:
            row.update(facade_key=row["field"], value_sent=params[row["field"]], matched_by="name")
            used.add(row["field"])
    for row in rows:
        if row["matched_by"] or row["form_value"] in (None, "", [], False):
            continue
        candidates = [k for k, v in params.items() if k not in used and same_value(row["form_value"], v)]
        rivals = [r for r in rows if not r["matched_by"] and r is not row
                  and r["form_value"] not in (None, "", [], False)
                  and any(same_value(r["form_value"], params[k]) for k in candidates)]
        if len(candidates) == 1 and not rivals:
            row.update(facade_key=candidates[0], value_sent=params[candidates[0]], matched_by="value")
            used.add(candidates[0])
    return {"rows": rows,
            "fields_not_sent": [r["field"] for r in rows if not r["matched_by"]],
            "keys_without_field": {k: v for k, v in params.items() if k not in used},
            "sent": params}


def format_table(report) -> str:
    """The report as a fixed-width text table (for a log or a markdown code block)."""
    lines = ["%-18s %-26s %-9s %-22s %-18s %s" % ("field", "label", "kind", "form value", "facade key", "sent")]
    for r in report["rows"]:
        lines.append("%-18s %-26s %-9s %-22s %-18s %s" % (
            r["field"], str(r["label"] or "")[:26], str(r["kind"] or ""), str(r["form_value"])[:22],
            r["facade_key"] or "-", "-" if r["matched_by"] is None else str(r["value_sent"])[:60]))
    for key, value in report["keys_without_field"].items():
        lines.append("%-18s %-26s %-9s %-22s %-18s %s" % ("-", "(no field)", "", "", key, str(value)[:60]))
    return "\n".join(lines)


# ----------------------------------------------------------------------------------------------- recorder (GUI)

class Recorder:
    """Logs every facade command built, and every preview asked for, while installed."""

    def __init__(self):
        self.calls = []
        self._lock = threading.Lock()
        self._undo = []
        self._t0 = time.monotonic()

    def _log(self, via, command_id, mode, source, params):
        with self._lock:
            self.calls.append({"seq": len(self.calls), "t": round(time.monotonic() - self._t0, 3), "via": via,
                               "command_id": command_id, "mode": mode, "source": source, "params": plain(params)})

    def install(self):
        from foamcad.facade.envelope import Command
        original = Command.__post_init__
        recorder = self

        def post_init(command):
            original(command)
            try:
                # BUG-3057: a preview builds its Command in EXECUTE mode (key preview-...) and runs it as a
                # DRY_RUN on a clone: logged as a preview build, never as a commit
                via = "preview_command" if str(getattr(command, "idempotency_key", "")).startswith("preview-") else "command"
                recorder._log(via, command.command_id, plain(command.mode), plain(command.source),
                              dict(command.params))
            except Exception:  # noqa: BLE001 - recording never breaks the command
                pass
        Command.__post_init__ = post_init
        self._undo.append(lambda: setattr(Command, "__post_init__", original))
        try:
            from Gui import preview as preview_module
        except ImportError:  # pragma: no cover - flat module path
            preview_module = None
        if preview_module is not None and hasattr(preview_module, "show"):
            show = preview_module.show

            def logged_show(command_id, params, *args, **kwargs):
                recorder._log("preview", command_id, "preview", "gui", dict(params or {}))
                return show(command_id, params, *args, **kwargs)
            preview_module.show = logged_show
            self._undo.append(lambda: setattr(preview_module, "show", show))
        self._install_camera()
        return self

    def _install_camera(self):
        """BUG-3133: the Camera panel previews by moving the 3D view's camera (``camera_view.apply_exact``), not
        through ``Gui.preview.show``; each such preview is logged as a CAD.CAMERA.SET preview with the panel's
        field names (eye_x, target_y...), so a drag of its handles is seen previewing."""
        try:
            from Gui import camera_view
        except ImportError:  # pragma: no cover - flat module path / no Coin
            return
        apply_exact, recorder = camera_view.apply_exact, self

        def logged_apply(view, camera, aspect, *args, **kwargs):
            try:
                params = {"%s_%s" % (key, axis): float(value) for key in ("eye", "target", "up")
                          for axis, value in zip("xyz", getattr(camera, key))}
                recorder._log("preview", "CAD.CAMERA.SET", "preview", "gui", params)
            except Exception:  # noqa: BLE001 - recording never breaks the preview
                pass
            return apply_exact(view, camera, aspect, *args, **kwargs)
        camera_view.apply_exact = logged_apply
        self._undo.append(lambda: setattr(camera_view, "apply_exact", apply_exact))

    def uninstall(self):
        while self._undo:
            self._undo.pop()()

    def mark(self) -> int:
        with self._lock:
            return len(self.calls)

    def since(self, mark: int, *, via=None, mode=None, source=None) -> list:
        with self._lock:
            calls = list(self.calls[mark:])
        return [c for c in calls if (via is None or c["via"] == via) and (mode is None or c["mode"] == mode)
                and (source is None or c["source"] == source)]

    def commits(self, mark: int = 0) -> list:
        """Commands of the GUI that execute (not previews, not dry runs). A command built again right after itself
        (``dataclasses.replace`` runs ``__post_init__`` again) is one command, with ``copies``."""
        out = []
        for call in self.since(mark, via="command", mode="execute", source="gui"):
            last = out[-1] if out else None
            if last is not None and last["command_id"] == call["command_id"] and last["params"] == call["params"]                     and call["seq"] == last["seq"] + last.get("copies", 1):
                last["copies"] = last.get("copies", 1) + 1
                continue
            out.append(dict(call))
        return out

    def previews(self, mark: int = 0) -> list:
        return [c for c in self.since(mark) if c["via"] == "preview" or c["mode"] in ("preview_only", "dry_run")]


def form_values(dock) -> dict:
    """``dock._foamcad_values()`` as plain values, {} when the dock has no form."""
    values = getattr(dock, "_foamcad_values", None)
    if not callable(values):
        return {}
    try:
        return plain(values())
    except Exception as exc:  # noqa: BLE001 - a form mid-rebuild
        return {"__error__": repr(exc)}
