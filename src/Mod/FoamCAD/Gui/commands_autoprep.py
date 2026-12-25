# SPDX-License-Identifier: LGPL-2.1-or-later
"""Auto-Prep (CF-1) and Protect Faces (CF-3) GUI adapters.

Both stop at ``commands.invoke``: selection and exact-entry forms live here;
geometry, the protected set, the review numbers and the "ready" verdict stay
behind the facade (PREP.AUTO / PREP.PROTECT).
"""

from __future__ import annotations

import FoamGui
from foamcad.facade import Quantity

try:
    from .statusbar import user_error
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from statusbar import user_error  # type: ignore[no-redef]

try:
    from .commands import _FoamCADCommand, invoke, preview, show_result_in_inspect
    from .options_host import FieldError, OptionField, show_options
    from .panel_autoprep import AutoPrepPanel, report_from
except ImportError:  # pragma: no cover - FoamCAD flat import path
    from commands import _FoamCADCommand, invoke, preview, show_result_in_inspect  # type: ignore
    from options_host import FieldError, OptionField, show_options  # type: ignore
    from panel_autoprep import AutoPrepPanel, report_from  # type: ignore
try:  # BUG-2459: display text follows the interface language
    from .i18n import tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr  # type: ignore[no-redef]


def _target_and_faces():
    """The selected body and any of its faces picked in the view."""
    target, faces = None, []
    for selected in FoamGui.Selection.getSelectionEx():
        obj = selected.Object
        if not hasattr(obj, "Shape"):
            continue
        if target is None:
            target = obj
        if obj.Name == target.Name:
            for sub in selected.SubElementNames:
                if sub.startswith("Face") and sub[4:].isdigit():
                    faces.append(int(sub[4:]))
    return target, faces


def autoprep_params(values, faces):
    """PREP.AUTO parameters from the form. A zero advanced size means "the preset's".

    Only what the user changed is sent, so the preset stays the single source of
    the defaults and a run from the panel equals the same run from the facade.
    """
    from foamcad.prep import presets

    params = {"preset": values.get("preset") or presets.DEFAULT_PRESET}
    for key in ("tolerance", "max_deviation", "max_hole_diameter", "max_fillet_radius"):
        value = values.get(key)
        if value is not None and float(getattr(value, "value", value)) > 0:
            params[key] = value if hasattr(value, "unit") or hasattr(value, "Unit")                 else Quantity(float(value), "mm")
    area = float(values.get("min_face_area") or 0.0)
    if area > 0:
        params["min_face_area"] = Quantity(area, "mm^2")
    for flag, key in (("fill_holes", "fill_holes"), ("remove_rounds", "remove_rounds"),
                      ("remove_small_faces", "remove_small_faces")):
        if values.get(flag) is False:
            params[key] = False
    if values.get("remove_rounds") and not presets.PRESETS[params["preset"]].fillet_fraction:
        # BUG-4784: this preset keeps rounds, so the ticked box is sent, and it needs a size
        if "max_fillet_radius" not in params:
            raise FieldError("max_fillet_radius", tr("this preset has no round size: type the largest round to remove"))
        params["remove_rounds"] = True
    regions = [name.strip() for name in str(values.get("protect_regions") or "").split(",") if name.strip()]
    if regions:
        params["protect_regions"] = regions
    if faces:
        params["protect_faces"] = sorted(set(faces))
        params["protect_label"] = "Auto-Prep protected"
    return params


class PrepAuto(_FoamCADCommand):
    operation_id = "PREP.AUTO"
    icon_key = "autoprep"
    menu_text = "Auto-Prep"
    tool_tip = (
        "Check, heal, remove duplicates and defeature the selected body by CFD "
        "preset, with protected faces kept. Preview shows each step's deviation "
        "and volume change; Apply is one undo step and keeps the original."
    )

    def Activated(self):  # pragma: no cover - GUI
        from foamcad.prep import presets

        obj, picked = _target_and_faces()
        if obj is None:
            user_error(tr("[FoamCAD] select the body to prepare\n"))
            return None
        target = obj.Name
        state = {"panel": None, "dock": None}

        def request():
            dock = state["dock"]
            if dock is not None:
                dock._foamcad_request_preview()

        def switch_widget(flag):
            # options_host keeps (widget, units) per field (seen live on build 2: a bare .isChecked() failed).
            dock = state["dock"]
            pair = dock._foamcad_fields.get(flag) if dock is not None else None
            return pair[0] if pair is not None else None

        def switch_on(flag):
            widget = switch_widget(flag)
            return widget.isChecked() if widget is not None else True

        def set_switch(flag, on):
            # A6-16: a step unticked in the list switches its stage off in the form; the preview reruns.
            widget = switch_widget(flag)
            if widget is not None:
                widget.setChecked(bool(on))
                request()

        def header(body):
            state["panel"] = AutoPrepPanel(body, target, picked, request, switches=(switch_on, set_switch))
            return state["panel"].widget

        def params(values):
            params = dict(autoprep_params(dict(values), state["panel"].faces), target=target)
            name = str(values.get("name") or "").strip()
            if name:
                params["name"] = name
            return params

        def check(values):
            result = preview(self.operation_id, **params(values))
            if result is not None and report_from(result) is not None:
                state["panel"].show_report(result)
            return result

        def apply(values):
            # Routed: a worker run gives the in-process regions (2D.4, changeset_gaps_check). The report shows when it
            # ends (2D.2).
            def done(result):
                if result is not None and report_from(result) is not None:
                    state["panel"].show_report(result)
                    show_result_in_inspect("Auto-Prep", result)

            return invoke(self.operation_id, then=done, **params(values))

        fields = (
            OptionField("preset", "Preset", "choice", presets.DEFAULT_PRESET, tuple(presets.PRESETS),
                        help="External aero fills small holes and rounds; internal flow and CHT "
                        "keep through passages and rounds."),
            OptionField("name", "Result name (empty = the operation's)", "text", "",
                        help="Name of the prepared body; the original is kept."),
            OptionField("tolerance", "Heal / sew tolerance (mm)", "number", presets.DEFAULT_TOLERANCE_MM,
                        minimum=0.0, help="Working tolerance; repairs never exceed 10x this."),
            OptionField("max_deviation", "Maximum deviation, mm (0 = preset)", "number", 0.0, minimum=0.0,
                        group="Advanced"),
            OptionField("max_hole_diameter", "Largest hole to fill, mm (0 = preset)", "number", 0.0,
                        minimum=0.0, group="Advanced"),
            OptionField("max_fillet_radius", "Largest round to remove, mm (0 = preset)", "number", 0.0,
                        minimum=0.0, group="Advanced"),
            OptionField("min_face_area", "Sliver face area, mm^2 (0 = automatic)", "number", 0.0,
                        minimum=0.0, group="Advanced"),
            OptionField("fill_holes", "Remove holes", "bool", True, group="Advanced"),
            OptionField("remove_rounds", "Remove rounds", "bool", True, group="Advanced", remember=False,
                        help="Follows the preset until switched here; a preset that keeps rounds needs the "
                             "largest round to remove."),
            OptionField("remove_small_faces", "Remove sliver faces", "bool", True, group="Advanced"),
            OptionField("protect_regions", "Protect regions (stable IDs, set by the checklist)", "text", "",
                        group="Advanced",
                        help="Named regions whose faces on this body are kept unchanged by every stage."),
        )
        dock = show_options(
            "AutoPrep", self.menu_text, fields, apply, preview=check, header=header,
            instructions=tr("Enter applies as one undo step; Esc cancels. Share-topology, closing "
            "openings and inlet/outlet inference are separate tools and are not run."),
            prompt=tr("Choose the preset, preview, then Enter."),
        )
        state["dock"] = dock
        if dock is not None:
            dock._foamcad_preview_done = lambda outcome: (
                report_from(outcome) is not None and state["panel"].show_report(outcome))
            preset, radius = dock._foamcad_fields["preset"][0], dock._foamcad_fields["max_fillet_radius"][0]

            def rounds_follow(*_):  # BUG-4784: the box says what the run does; a size typed here asks for rounds
                switch_widget("remove_rounds").setChecked(
                    presets.PRESETS[preset.currentText()].fillet_fraction > 0 or radius.value() > 0)

            preset.currentIndexChanged.connect(rounds_follow)
            radius.valueChanged.connect(rounds_follow)
            rounds_follow()
        return dock


class PrepProtect(_FoamCADCommand):
    operation_id = "PREP.PROTECT"
    icon_key = "protectfaces"
    menu_text = "Protect Faces"
    tool_tip = (
        "Keep the selected faces (a thin passage, a sealing surface) unchanged: "
        "every repair and defeature operation on the body skips them, and an "
        "operation that would alter them is refused."
    )

    def Activated(self):  # pragma: no cover - GUI
        from PySide import QtWidgets

        obj, faces = _target_and_faces()
        if obj is None:
            user_error(tr("[FoamCAD] select the body or the faces to protect\n"))
            return None
        target = obj.Name
        widgets = {}

        def protected():
            import FoamApp

            return protected_faces(FoamApp.ActiveDocument.getObject(target))

        def refresh(*_):
            now = protected()
            if widgets.get("label") is not None:
                widgets["label"].setText(protected_text(now))
            # A6-17: the protected faces are tinted while the form is open (never the selection; the
            # form clears the tint on Done/Cancel/Esc/tool switch).
            if widgets.get("dock") is not None:
                widgets["dock"]._foamcad_mark_faces(["%s.Face%d" % (target, i) for i in sorted(now)])

        def header(body):
            widget = QtWidgets.QWidget(body)
            layout = QtWidgets.QVBoxLayout(widget)
            layout.setContentsMargins(0, 0, 0, 0)
            widgets["label"] = QtWidgets.QLabel(widget)
            widgets["label"].setObjectName("FoamCADProtectedNow")
            widgets["label"].setWordWrap(True)
            layout.addWidget(widgets["label"])
            refresh()
            return widget

        fields = (
            OptionField("faces", "Faces", "pick", ["%s.Face%d" % (target, i) for i in sorted(set(faces))],
                        kinds=("Face",), limit=0, reset=True,
                        help="Faces of this body. Toggle protects them, or unprotects them when all are "
                        "protected already."),
            OptionField("action", "Action", "choice", "Toggle", PROTECT_ACTIONS,
                        help="Clear all empties the protected set of the body."),
            OptionField("label", "Name", "text", "Protected passage",
                        help="Names the faces protected in this step (one passage)."),
            OptionField("regions", "Regions (names, comma-separated)", "text", "", group="Advanced",
                        help="Named surface regions whose faces on this body are protected or unprotected "
                             "with the picked faces."),
        )
        widgets["dock"] = show_options(
            "ProtectFaces", self.menu_text, fields,
            lambda values: invoke(self.operation_id, then=refresh,
                                  **protect_params(values, target, protected())),
            header=header,
            instructions=tr("Pick faces, Enter protects or unprotects them as one undo step; the "
            "faces protected now are tinted. Double-click the tool to protect face after face. Esc closes."),
            prompt=tr("Pick faces, then Enter protects or unprotects them."),
        )
        refresh()
        return widgets["dock"]


#: Protect Faces form actions, in menu order.
PROTECT_ACTIONS = ("Toggle", "Protect", "Unprotect", "Clear all")


def protected_faces(obj) -> set:
    """1-based indices of `obj`'s faces in its protected set (read only)."""
    from foamcad.prep import protect

    if obj is None or not hasattr(obj, "Shape"):
        return set()
    return protect.protected_indices(obj.Shape, protect.read(obj))


def protected_text(indices) -> str:
    if not indices:
        return tr("No face of this body is protected.")
    return tr("Protected now (%d): %s.") % (len(indices), ", ".join("Face%d" % i for i in sorted(indices)))


def protect_params(values, target, protected) -> dict:
    """PREP.PROTECT parameters from the Protect Faces form.

    Toggle unprotects when every picked face is protected already, and
    protects otherwise (faces already protected are skipped by the operation),
    so one Enter is always one operation and one undo step.
    """
    action = values.get("action") or "Toggle"
    if action == "Clear all":
        return {"target": target, "action": "clear"}
    # PLAN-024 3-G: named regions whose faces on this body are protected (or unprotected) too.
    regions = [name.strip() for name in str(values.get("regions") or "").split(",") if name.strip()]
    refs = values.get("faces") or ()
    refs = [refs] if isinstance(refs, str) else list(refs)
    faces = []
    for ref in refs:
        name, _, sub = str(ref).strip().rpartition(".")
        if not sub.startswith("Face") or not sub[4:].isdigit():
            continue
        if name.split(".")[-1] != target:
            raise FieldError("faces",
                             tr("pick faces of {target} only; protection is kept per body").format(target=target))
        faces.append(int(sub[4:]))
    faces = sorted(set(faces))
    if not faces and not regions:
        raise FieldError("faces", tr("pick the faces to protect or unprotect, or name a region"))
    if action == "Toggle":
        action = "Unprotect" if faces and not regions and set(faces) <= set(protected) else "Protect"
    params = {"target": target, "action": "remove" if action == "Unprotect" else "add"}
    if faces:
        params["faces"] = faces
    if regions:
        params["regions"] = regions
    label = str(values.get("label") or "").strip()
    if params["action"] == "add" and label:
        params["label"] = label
    return params


COMMANDS = {
    "FoamCAD_PrepAuto": PrepAuto,
    "FoamCAD_PrepProtect": PrepProtect,
}

PREPARE_AUTOPREP_TOOLBAR = ("FoamCAD_PrepAuto", "FoamCAD_PrepProtect")
