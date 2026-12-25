# SPDX-License-Identifier: LGPL-2.1-or-later
"""Per-occurrence part configuration card (PLAN-015 W4 H-7, BUG-1614).

Pick which configuration of its part each occurrence shows, so two occurrences of one part (a bolt in M6 and in
M10) sit side by side with their own geometry and BOM identity. The card is a plain Qt dialog over the facade
operation CAD.ASSEMBLY.OCCURRENCE.CONFIGURE; nothing here edits a shape. A refusal stays in the card as text.
"""

from __future__ import annotations

from foamcad.cad import occurrence_config

try:
    from .commands_assembly import _AssemblyCommand, _execute, _owned, _selection, resolve_assembly, when_done
    from .commands_assembly_mates import _buttons, _card, _combo, _show, _status
    from .assembly_context import display_name, is_occurrence
    from . import assembly_card_host as card_host
except ImportError:  # pragma: no cover - standalone adapter audits
    from commands_assembly import _AssemblyCommand, _execute, _owned, _selection, resolve_assembly, when_done
    from commands_assembly_mates import _buttons, _card, _combo, _show, _status
    from assembly_context import display_name, is_occurrence
    import assembly_card_host as card_host
try:  # BUG-2459: display text follows the interface language
    from .i18n import kernel_words, tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import kernel_words, tr  # type: ignore[no-redef]

PART_ACTIVE = ""  # the combo's data for "follow the part"
#: BUG-2459: what happened to unmatched joint connectors, whole per action (translated where shown)
_UNMAPPED_DONE = {"suspend": "{count} joint connector(s) had no match and were suspended.",
                  "remove": "{count} joint connector(s) had no match and were removed.",
                  "refuse": "{count} joint connector(s) had no match and were refused."}


def _shows(row) -> str:
    if row["pinned"]:
        return row["pinned"]
    return tr("{active} (part's active)").format(active=row['active']) if row["active"] else tr("the part as it is")


def occurrence_config_card(assembly, picked, on_apply):
    """Open the card; ``on_apply(params)`` runs the facade operation and returns its result."""
    QtCore, QtWidgets, dialog = _card("FoamCADAssemblyOccurrenceConfigCard",
                                      tr("Occurrence configuration in {display_name}").format(
                                          display_name=display_name(assembly)))
    dialog.resize(560, 420)
    layout = QtWidgets.QVBoxLayout(dialog)
    rows = occurrence_config.configurations_report(assembly)
    table = QtWidgets.QTableWidget(len(rows), 3, dialog)
    table.setObjectName("FoamCADOccConfigTable")
    table.setHorizontalHeaderLabels([tr("Occurrence"), tr("Part"), tr("Shows")])
    table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
    table.setSelectionMode(QtWidgets.QAbstractItemView.ExtendedSelection)
    table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
    table.verticalHeader().setVisible(False)
    table.horizontalHeader().setStretchLastSection(True)
    for index, row in enumerate(rows):
        for column, text in enumerate((row["label"] or row["occurrence"], row["part_label"], _shows(row))):
            item = QtWidgets.QTableWidgetItem(text)
            item.setData(QtCore.Qt.UserRole, row["occurrence"])
            table.setItem(index, column, item)
    layout.addWidget(table)
    form = QtWidgets.QFormLayout()
    layout.addLayout(form)
    choice = _combo(QtWidgets, dialog, "FoamCADOccConfigChoice", [])
    form.addRow(tr("Show configuration"), choice)
    refresh = QtWidgets.QCheckBox(tr("Update from part (re-evaluate it now)"), dialog)
    refresh.setObjectName("FoamCADOccConfigRefresh")
    form.addRow("", refresh)
    unmapped = _combo(QtWidgets, dialog, "FoamCADOccConfigUnmapped", (
        ("Suspend joints without a match", "suspend"), ("Remove joints without a match", "remove"),
        ("Refuse the change", "refuse")))
    form.addRow(tr("Unmatched joints"), unmapped)
    status = _status(QtWidgets, dialog, "FoamCADOccConfigStatus",
                     tr("Select occurrences, choose a configuration of their part and press Apply. "
                     "The part document is not changed; undo restores the previous state in one step."))
    layout.addWidget(status)
    buttons = _buttons(QtWidgets, dialog, tr("Apply"))
    layout.addWidget(buttons)
    by_name = {row["occurrence"]: row for row in rows}

    def selected():
        names = []
        for index in table.selectionModel().selectedRows():
            name = table.item(index.row(), 0).data(QtCore.Qt.UserRole)
            if name not in names:
                names.append(name)
        return names

    def rebuild_choices():
        """Only configurations every selected occurrence's part defines (the same part gives all of them)."""
        names = selected()
        choice.clear()
        choice.addItem(tr("The part as it is (its active configuration)"), PART_ACTIVE)
        common = None
        for name in names:
            options = list(by_name[name]["configurations"])
            common = options if common is None else [o for o in common if o in options]
        for option in common or ():
            choice.addItem(option, option)
        if names:
            current = {by_name[n]["pinned"] for n in names}
            if len(current) == 1:
                index = choice.findData(current.pop())
                if index >= 0:
                    choice.setCurrentIndex(index)
        if names:  # M7 D-B055-4: say plainly which occurrences Apply changes
            status.setText(tr("Applies to: {names}").format(names=", ".join(
                by_name[n]["label"] or n for n in names)))
        if names and common is not None and not common:
            status.setText(tr("The selected occurrences have no configuration in common: define configurations in "
                           "the part's Parameters panel (Configurations) first."))

    table.itemSelectionChanged.connect(rebuild_choices)
    flags = QtCore.QItemSelectionModel.Select | QtCore.QItemSelectionModel.Rows
    for index, row in enumerate(rows):
        if row["occurrence"] in picked:  # M7 D-B055-4: add each row; selectRow replaced the earlier ones
            table.selectionModel().select(table.model().index(index, 0), flags)
    rebuild_choices()

    def apply():
        names = selected()
        if not names:
            dialog._foamcad_set_invalid(tr("Select the occurrence(s) to configure."))
            return
        params = {"targets": names, "configuration": choice.currentData() or PART_ACTIVE,
                  "refresh": refresh.isChecked(), "unmapped": unmapped.currentData()}
        try:
            result = on_apply(params)
        except Exception as exc:
            dialog._foamcad_set_invalid(tr("Configuration refused: {exc}").format(exc=kernel_words(exc)))
            return
        status.setText(tr("Applying…"))
        when_done(result, configured)  # BUG-2421 A2: a routed CONFIGURE returns a pending Receipt

    def configured(result):
        if result is None:  # refused or did not finish (`_execute` already warned)
            status.setText(tr("The configuration did not apply; nothing was changed."))
            return
        payload = next((a.payload for a in result.artifacts if a.kind == "assembly_operation"), {})
        lines = []
        for row_data in payload.get("occurrences", ()):
            what = row_data["configuration"] or tr("the part as it is")
            lines.append(f"{row_data['occurrence']}: {what}")
            row = by_name.get(row_data["occurrence"])
            if row is not None:
                row["pinned"] = row_data["configuration"]
        for index in range(table.rowCount()):
            row = by_name[table.item(index, 0).data(QtCore.Qt.UserRole)]
            table.item(index, 2).setText(_shows(row))
        if payload.get("unmapped"):
            lines.append(tr(_UNMAPPED_DONE.get(unmapped.currentData(), _UNMAPPED_DONE["suspend"])).format(
                count=len(payload['unmapped'])))
        status.setText("; ".join(lines) or tr("Done."))
        buttons.button(QtWidgets.QDialogButtonBox.Cancel).setText(tr("Close"))

    buttons.accepted.connect(lambda: dialog._foamcad_commit(apply))
    card_host.adopt(dialog, status, buttons.button(QtWidgets.QDialogButtonBox.Ok))
    # BUG-2988: the card's controls by facade key (targets: the occurrences selected in the table)
    dialog._foamcad_fields = {"targets": table, "configuration": choice, "refresh": refresh,
                              "unmapped": unmapped}
    return _show(dialog)


class AssemblyOccurrenceConfig(_AssemblyCommand):
    operation_id = "CAD.ASSEMBLY.OCCURRENCE.CONFIGURE"
    menu_text = "Occurrence configuration…"
    tool_tip = ("Show a named configuration of the part on selected occurrences, so two occurrences of one part "
                "can differ (geometry and BOM identity); the part document is unchanged")
    icon_key = "asmoccconfig"  # PLAN-035 A3: its own icon

    def Activated(self):
        assembly = resolve_assembly(prompt=tr("Configure occurrences in"))
        if assembly is None:
            return
        picked = [o.Name for o in _owned(_selection(), assembly) if is_occurrence(o)]
        occurrence_config_card(assembly, picked,
                               lambda params: _execute(self.operation_id, assembly=assembly.Name, **params))


COMMANDS = {
    "FoamCAD_AssemblyOccurrenceConfig": AssemblyOccurrenceConfig,
}
