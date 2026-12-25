# SPDX-License-Identifier: LGPL-2.1-or-later
"""IO-5: the Pack and Go dialog and the missing-reference panel (File tab, Project group).

Pack and Go: pick the target folder, flatten and prefix/suffix, and read the file list (what is copied,
renamed or missing) before anything is written. The list comes from the same planner the operation uses
(``foamcad.cad.pack_and_go.pack(dry_run=True)``, read-only); Pack runs ``DOC.PACK_AND_GO`` through
``commands.invoke``. The source files are never written.

Missing references: the unresolved external links of the open document (object, last-known name, expected
path, reason) from ``DOC.REFERENCES.QUERY``; Locate... re-points the selected link to a chosen file and
Locate Folder... searches a folder for every missing file name (``DOC.REFERENCES.LOCATE``, one undo step).

The pure helpers take plain values so the unit tests run without Qt.
"""

from __future__ import annotations

import os
try:  # BUG-2459: display text follows the interface language
    from .i18n import kernel_words, tr, trn
    from . import tool_guidance
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import kernel_words, tr, trn  # type: ignore[no-redef]
    import tool_guidance  # type: ignore[no-redef]

STATUS_TEXT = {"copied": "Copy", "missing": "Missing", "unreadable": "Copy as is (unreadable)"}
REASON_TEXT = {"file_missing": "File missing", "object_missing": "Object not in file", "unreadable": "File unreadable"}
_DIALOGS: dict[str, object] = {}


# ------------------------------------------------------------------ pure helpers


def file_rows(manifest: dict) -> list[tuple[str, str, str, str]]:
    """(file, role, status, packed as) per document of a pack manifest, in plan order."""
    rows = []
    for entry in manifest.get("files", ()):
        status = tr(STATUS_TEXT[entry["status"]]) if entry["status"] in STATUS_TEXT else entry["status"]
        if entry.get("renamed") and entry["status"] != "missing":
            status = tr("{status}, renamed").format(status=status)
        packed = entry["relative_target"] if entry["status"] != "missing" else tr(
            "(not copied; would be %s)") % entry["relative_target"]
        rows.append((os.path.basename(entry["source"]), tr("Top document") if entry["role"] == "top" else tr("Linked"),
                     status, packed))
    return rows


def summary_text(manifest: dict, *, done: bool = False) -> str:
    s = manifest["summary"]
    text = (trn("Packed %d file", "Packed %d files", s["copied"]) if done
            else trn("Will copy %d file", "Will copy %d files", s["copied"])) % s["copied"]
    if s["renamed"]:
        text += tr(", %d renamed") % s["renamed"]
    if s["links_rewritten"]:
        text += trn(", %d link rewritten", ", %d links rewritten", s["links_rewritten"]) % s["links_rewritten"]
    if s["missing"]:
        text += tr("; %d missing: %s") % (
            s["missing"], ", ".join(os.path.basename(m["source"]) for m in manifest["missing"]))
    if s.get("configurations"):  # BUG-720: part configurations travel inside each document and are verified
        text += trn("; %d part configuration", "; %d part configurations", s["configurations"]) % s["configurations"]
        problems = s.get("configuration_problems")
        text += ((trn(" (%d problem: %s)", " (%d problems: %s)", problems) % (
            problems, "; ".join(p for f in manifest["files"] for p in f["configurations"]["problems"][:2])))
                 if problems else tr(", all verified") if done else "")
    return text


def reference_rows(payload: dict) -> list[tuple[str, str, str, str, str]]:
    """(object, property, last-known name, expected path, reason) per unresolved link."""
    return [(r["owner"], r["property"], r["name"], r["expected_path"], tr(REASON_TEXT.get(r["reason"], r["reason"])))
            for r in payload.get("references", ()) if r["reason"] != "ok"]


def _file_dialog(*args, **kwargs):  # pragma: no cover - GUI
    """`options_host.file_dialog`: opens where this kind of file was last chosen (2C.5)."""
    try:
        from .options_host import file_dialog  # noqa: PLC0415
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        from options_host import file_dialog  # type: ignore[no-redef]  # noqa: PLC0415
    return file_dialog(*args, **kwargs)


def has_unsaved_edits(document) -> bool:
    """True when the open document has edits the saved file (which Pack and Go copies) does not."""
    modified = _tab_modified(document)
    if modified is not None:  # M7 D-B024-4: the tab's star decides, as document_list's "modified" does
        return modified
    try:
        from .history_observer import _INSTANCE  # noqa: PLC0415
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        from history_observer import _INSTANCE  # type: ignore[no-redef]  # noqa: PLC0415
    if _INSTANCE is not None:
        return bool(_INSTANCE.unsaved_changes(document))
    return any("Touched" in (getattr(o, "State", ()) or ()) for o in getattr(document, "Objects", ()))


def _tab_modified(document):
    """The GUI document's Modified flag (the tab's star), or None when there is no GUI document."""
    try:
        import FoamGui  # noqa: PLC0415
        gui_document = FoamGui.getDocument(document.Name)
        return None if gui_document is None else bool(gui_document.Modified)
    except Exception:  # noqa: BLE001 - headless host or a document already gone
        return None


def pack_params(target: str, *, flatten: bool, prefix: str, suffix: str, overwrite: bool) -> dict:
    params = {"target": target}
    if flatten:
        params["flatten"] = True
    if prefix:
        params["prefix"] = prefix
    if suffix:
        params["suffix"] = suffix
    if overwrite:
        params["overwrite"] = True
    return params


def default_target(document_path: str) -> str:
    stem = os.path.splitext(os.path.basename(document_path))[0]
    # M7 D-B024-7: one separator style (the document path came with "/", the join added the system's)
    return os.path.normpath(os.path.join(os.path.dirname(document_path), stem + "_packed"))


def stale_dialogs(dialogs: dict, active: str) -> list:
    """M7 D-B024-5: the keys of the open dialogs that belong to a document other than *active* (pure)."""
    return [key for key, dialog in dialogs.items()
            if getattr(dialog, "document", None) and getattr(dialog, "document", None) != active]


# ------------------------------------------------------------------ Qt


def _artifact(result, kind):
    for artifact in getattr(result, "artifacts", ()) or ():
        if artifact.kind == kind:
            return artifact.payload
    return None


def _message(text, error=False):
    try:
        from .statusbar import user_error, user_message
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        from statusbar import user_error, user_message  # type: ignore[no-redef]
    (user_error if error else user_message)("[FoamCAD] " + text + "\n")


def _invoke(*args, document=None, **kwargs):
    """Run a facade command on ``document`` (a name); the panel's document, not whichever became active."""
    import FoamApp

    try:
        from .commands import invoke
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        from commands import invoke  # type: ignore[no-redef]
    if document and FoamApp.getDocument(document) is not None and (
            FoamApp.ActiveDocument is None or FoamApp.ActiveDocument.Name != document):
        FoamApp.setActiveDocument(document)
    return invoke(*args, **kwargs)


def save_then(invoke_fn, document, proceed, refuse):
    """RCPT B1: DOC.SAVE, then ``proceed()`` once it committed or ``refuse(text)``. The outcome is read only in
    the ``then`` callback, never from the return value, which is a pending Receipt while a routed job runs."""

    def saved(result):
        if result is not None and result.succeeded:
            proceed()
        else:
            refuse(getattr(result, "message", "") or "the document could not be saved")

    return invoke_fn("DOC.SAVE", document=document, then=saved)


def save_linked(documents) -> str:  # pragma: no cover - GUI
    """F-1-5: save the linked documents, each before those that link it; the reason when one was not saved, or ""."""
    import FoamGui

    left = {d.Name: d for d in documents}
    while left:
        # one that links another unsaved one comes after it: Gui.Document.save would ask about that one
        name = next((n for n, d in left.items()
                     if not any(o.Name in left and o.Name != n for o in d.getDependentDocuments())), next(iter(left)))
        document = left.pop(name)
        file = os.path.basename(document.FileName)
        if not FoamGui.getDocument(name).save():
            return tr("{name} was not saved").format(name=file)
    return ""


def _active_name():
    import FoamApp

    doc = FoamApp.ActiveDocument
    return doc.Name if doc is not None else ""


def _active_path():
    import FoamApp

    doc = FoamApp.ActiveDocument
    return str(getattr(doc, "FileName", "") or "") if doc is not None else ""


def _pack_class():
    from PySide import QtCore, QtWidgets

    class PackAndGoDialog(QtWidgets.QDialog):
        def __init__(self, source, target, parent=None):
            super().__init__(parent)
            self.source = source
            self.document = _active_name()
            self.setObjectName("FoamCADPackAndGoDialog")
            self.setWindowTitle(tr("Pack and Go"))
            self.resize(760, 520)
            layout = QtWidgets.QVBoxLayout(self)
            intro = QtWidgets.QLabel(self)
            tool_guidance.set_note(
                intro, tr("Copies the document and its links into one folder."),
                tr("Copies %s and every document it links into one folder and points the copies' links at each "
                "other, so the folder can be moved or sent. The originals are not changed.") % os.path.basename(source))
            intro.setWordWrap(True)
            layout.addWidget(intro)
            form = QtWidgets.QFormLayout()
            row = QtWidgets.QHBoxLayout()
            self.target = QtWidgets.QLineEdit(target)
            self.target.setObjectName("FoamCADPackTarget")
            browse = QtWidgets.QPushButton(tr("Browse..."))
            browse.setObjectName("FoamCADPackBrowse")
            row.addWidget(self.target, 1)
            row.addWidget(browse)
            form.addRow(tr("Target folder"), row)
            self.flatten = QtWidgets.QCheckBox(tr("Put every file in the target folder (flatten)"))
            self.flatten.setObjectName("FoamCADPackFlatten")
            self.flatten.setToolTip(tr("Off keeps the folder structure the documents have now."))
            form.addRow("", self.flatten)
            self.prefix = QtWidgets.QLineEdit()
            self.prefix.setObjectName("FoamCADPackPrefix")
            self.suffix = QtWidgets.QLineEdit()
            self.suffix.setObjectName("FoamCADPackSuffix")
            form.addRow(tr("Add prefix to file names"), self.prefix)
            form.addRow(tr("Add suffix to file names"), self.suffix)
            self.overwrite = QtWidgets.QCheckBox(tr("Replace files that already exist in the target"))
            self.overwrite.setObjectName("FoamCADPackOverwrite")
            form.addRow("", self.overwrite)
            self.save_first = QtWidgets.QCheckBox()
            self.save_first.setObjectName("FoamCADPackSaveFirst")
            self.save_first.setToolTip(tr("Pack and Go copies the saved files; unsaved edits are not in them. "
                                       "Ticked, they are saved before they are packed."))
            self.save_first.setChecked(True)
            self.unsaved = []
            form.addRow("", self.save_first)
            layout.addLayout(form)
            self.files = QtWidgets.QTreeWidget()
            self.files.setObjectName("FoamCADPackFiles")
            self.files.setHeaderLabels((tr("File"), tr("Role"), tr("Status"), tr("Packed as")))
            self.files.setRootIsDecorated(False)
            layout.addWidget(self.files, 1)
            self.summary = QtWidgets.QLabel("")
            self.summary.setObjectName("FoamCADPackSummary")
            self.summary.setWordWrap(True)
            layout.addWidget(self.summary)
            self.buttons = QtWidgets.QDialogButtonBox()
            self.pack_button = self.buttons.addButton(tr("Pack"), QtWidgets.QDialogButtonBox.AcceptRole)
            self.pack_button.setObjectName("FoamCADPackGo")
            self.pack_button.setDefault(True)
            self.close_button = self.buttons.addButton(QtWidgets.QDialogButtonBox.Cancel)
            layout.addWidget(self.buttons)
            self.manifest = None
            browse.clicked.connect(self._browse)
            for field in (self.target, self.prefix, self.suffix):
                field.textChanged.connect(self.refresh)
            for box in (self.flatten, self.overwrite):
                box.toggled.connect(self.refresh)
            self.pack_button.clicked.connect(self.accept_pack)
            self.close_button.clicked.connect(self.reject)
            self.refresh()

        def values(self):
            return pack_params(self.target.text().strip(), flatten=self.flatten.isChecked(),
                               prefix=self.prefix.text(), suffix=self.suffix.text(),
                               overwrite=self.overwrite.isChecked())

        def refresh(self, *_):
            from foamcad.cad import pack_and_go as engine

            self.files.clear()
            values = self.values()
            self.manifest = None
            self._find_unsaved()
            if not values["target"]:
                self.summary.setText(tr("Choose a target folder."))
                self.pack_button.setEnabled(False)
                return
            try:
                self.manifest = engine.pack(self.source, values["target"], flatten=values.get("flatten", False),
                                            prefix=values.get("prefix", ""), suffix=values.get("suffix", ""),
                                            overwrite=values.get("overwrite", False), dry_run=True)
            except engine.PackError as exc:
                self.summary.setText(kernel_words(exc))
                self.pack_button.setEnabled(False)
                return
            self._find_unsaved()
            for row in file_rows(self.manifest):
                item = QtWidgets.QTreeWidgetItem(list(row))
                if row[2].startswith("Missing"):
                    item.setForeground(2, self.palette().link())
                self.files.addTopLevelItem(item)
            for column in range(4):
                self.files.resizeColumnToContents(column)
            self.summary.setText(summary_text(self.manifest))
            self.pack_button.setEnabled(True)

        def _find_unsaved(self):
            """F-1-5: the open documents of the package whose edits the copied files would lack, this one last."""
            import FoamApp
            from foamcad.cad import pack_and_go as engine

            doc = FoamApp.getDocument(self.document) if self.document else None
            files = [f["source"] for f in self.manifest["files"]] if self.manifest else []
            self.unsaved = [d for d in engine.unsaved_open_documents(files) if d.Name != self.document]
            names = [os.path.basename(d.FileName) for d in self.unsaved]
            if doc is not None and has_unsaved_edits(doc):
                self.unsaved.append(doc)
                names.append(tr("this document"))
            self.save_first.setText(tr("Save first what has unsaved changes: {names}").format(names=", ".join(names)))
            self.save_first.setVisible(bool(names))

        def _browse(self):
            folder = _file_dialog("folder", self, "Pack and Go target folder", key="pack", name=self.target.text())
            if folder:
                self.target.setText(folder)

        def accept_pack(self):
            if self.manifest is None:
                return
            self._find_unsaved()    # the models may have changed since the list was made
            if self.unsaved and self.save_first.isChecked():
                refused = save_linked([d for d in self.unsaved if d.Name != self.document])
                if refused:
                    self._not_saved(refused)
                    return
                if self.unsaved[-1].Name != self.document:
                    self._saved_then_pack()
                    return
                # RCPT B1: the save's outcome arrives in a callback (a routed job makes it a pending Receipt).
                save_then(_invoke, self.document, self._saved_then_pack, self._not_saved)
                return
            self._pack()

        def _not_saved(self, text):
            self.summary.setText(tr("Not packed: {text}").format(text=text))
            _message("Pack and Go: " + text, error=True)

        def _saved_then_pack(self):
            self.refresh()
            if self.manifest is not None:
                self._pack()

        def _pack(self):
            _invoke("DOC.PACK_AND_GO", document=self.document, then=self._packed, **self.values())   # 2D.2

        def _packed(self, result):
            payload = _artifact(result, "pack_and_go") if result is not None and result.succeeded else None
            if payload is None:
                text = getattr(result, "message", "") or tr("Pack and Go failed")
                self.summary.setText(text)
                _message("Pack and Go: " + text, error=True)
                return
            self.manifest = payload
            self.summary.setText(summary_text(payload, done=True) + " -> " + payload["target_dir"])
            _message("Pack and Go: " + summary_text(payload, done=True))
            self.pack_button.setEnabled(False)
            self.close_button.setText(tr("Close"))

    return PackAndGoDialog


def _missing_class():
    from PySide import QtWidgets

    class MissingReferencesDialog(QtWidgets.QDialog):
        def __init__(self, parent=None):
            super().__init__(parent)
            self.document = _active_name()
            self.setObjectName("FoamCADMissingRefsDialog")
            self.setWindowTitle(tr("Missing References"))
            self.resize(820, 380)
            layout = QtWidgets.QVBoxLayout(self)
            self.info = QtWidgets.QLabel("")
            self.info.setObjectName("FoamCADMissingRefsInfo")
            self.info.setWordWrap(True)
            layout.addWidget(self.info)
            self.table = QtWidgets.QTreeWidget()
            self.table.setObjectName("FoamCADMissingRefsTable")
            self.table.setHeaderLabels((tr("Object"), tr("Property"), tr("Last-known name"), tr("Expected path"),
                                        tr("Problem")))
            self.table.setRootIsDecorated(False)
            layout.addWidget(self.table, 1)
            buttons = QtWidgets.QHBoxLayout()
            self.locate = QtWidgets.QPushButton(tr("Locate..."))
            self.locate.setObjectName("FoamCADMissingRefsLocate")
            self.locate.setToolTip(tr("Choose the file the selected link should point at."))
            self.locate_folder = QtWidgets.QPushButton(tr("Locate Folder..."))
            self.locate_folder.setObjectName("FoamCADMissingRefsLocateFolder")
            self.locate_folder.setToolTip(tr("Search a folder for every missing file name and re-point all that "
                                             "are found."))
            self.recheck = QtWidgets.QPushButton(tr("Refresh"))
            self.recheck.setObjectName("FoamCADMissingRefsRefresh")
            close = QtWidgets.QPushButton(tr("Close"))
            for button in (self.locate, self.locate_folder, self.recheck):
                buttons.addWidget(button)
            buttons.addStretch(1)
            buttons.addWidget(close)
            layout.addLayout(buttons)
            self.payload = None
            self.locate.clicked.connect(self._locate_file)
            self.locate_folder.clicked.connect(self._locate_folder)
            self.recheck.clicked.connect(self.refresh)
            self.table.itemSelectionChanged.connect(self._buttons)
            close.clicked.connect(self.reject)
            self.refresh()

        def _buttons(self):
            self.locate.setEnabled(bool(self.table.selectedItems()))
            self.locate_folder.setEnabled(self.table.topLevelItemCount() > 0)

        def refresh(self, *_):
            self.table.clear()
            _invoke("DOC.REFERENCES.QUERY", document=self.document, then=self._listed)   # 2D.2

        def _listed(self, result):
            payload = _artifact(result, "document_references") if result is not None and result.succeeded else None
            self.payload = payload
            if payload is None:
                self.info.setText(
                    kernel_words(getattr(result, "message", "")) or tr("The document could not be inspected."))
            else:
                for row in reference_rows(payload):
                    self.table.addTopLevelItem(QtWidgets.QTreeWidgetItem(list(row)))
                for column in range(5):
                    self.table.resizeColumnToContents(column)
                count = self.table.topLevelItemCount()
                self.info.setText(
                    trn("All %d external link resolve.", "All %d external links resolve.", payload["count"])
                    % payload["count"] if not count else
                    trn("%d external link cannot be followed. Locate the file, then save the document to keep "
                        "the repair.", "%d external links cannot be followed. Locate the file, then save the "
                        "document to keep the repair.", count) % count)
            self._buttons()

        def _after(self, result, what):
            payload = _artifact(result, "document_references_located") if result is not None and result.succeeded else None
            if payload is None:
                _message("%s: %s" % (what, getattr(result, "message", "") or "failed"), error=True)
            else:
                _message(trn("%s: re-pointed %d link; save the document to keep it",
                             "%s: re-pointed %d links; save the document to keep it",
                             len(payload["changed"])) % (what, len(payload["changed"])))
            self.refresh()

        def _locate_file(self):
            items = self.table.selectedItems()
            if not items:
                return
            wanted = os.path.basename(items[0].text(3))
            path = _file_dialog("open", self, "Locate " + wanted, "FoamCAD documents (*.foamcad *.FCStd);;All files (*)",
                                key="pack", name=os.path.dirname(items[0].text(3)))
            if path:
                _invoke("DOC.REFERENCES.LOCATE", document=self.document, object=items[0].text(0), path=path,
                        then=lambda result: self._after(result, "Locate"))   # 2D.2

        def _locate_folder(self):
            folder = _file_dialog("folder", self, "Search folder for the missing files", key="pack")
            if folder:
                _invoke("DOC.REFERENCES.LOCATE", document=self.document, path=folder,
                        then=lambda result: self._after(result, "Locate Folder"))   # 2D.2

    return MissingReferencesDialog


def _show(key, dialog):
    old = _DIALOGS.get(key)
    if old is not None:
        try:
            old.close()
            old.deleteLater()  # a closed dialog must not answer findChild as if it were the open one
        except RuntimeError:  # already deleted
            pass
    _DIALOGS[key] = dialog
    _watch_documents()
    dialog.show()
    dialog.raise_()
    # BUG-3317 (W7-X7): the keyboard focus stayed on the ribbon, so Esc never reached the dialog (6 presses left it
    # open); the dialog takes the activation and the focus, as Find Command does. Opened from a ribbon menu, the
    # closing menu gives the activation back to the main window some 30 ms later (live diag d3), so the dialog takes
    # it again while the main window, not another window or application, holds it.
    from PySide import QtCore

    _take_focus(dialog)
    for delay in (0, 120, 300):
        QtCore.QTimer.singleShot(delay, lambda: _take_focus(dialog, again=True))
    return dialog


_WATCHER = []


def _watch_documents():  # pragma: no cover - GUI
    """M7 D-B024-5: a Pack and Go or Missing References dialog closes when another model's view comes to the
    front (a new or opened model) or its document's view is closed: it showed the old model's content over the new
    one. The window's view activation is followed, not the document service, so a linked document loaded without a
    view (a repair, a pack) never closes it."""
    if _WATCHER:
        return
    try:
        import FoamGui
        from PySide import QtWidgets
        mdi = FoamGui.getMainWindow().findChild(QtWidgets.QMdiArea)
        if mdi is not None:
            mdi.subWindowActivated.connect(lambda *_a: _close_stale())
            _WATCHER.append(mdi)
    except Exception:  # noqa: BLE001 - no main window: the dialogs stay as before
        pass


def _close_stale():  # pragma: no cover - GUI
    from PySide import QtCore

    def close():
        import FoamGui
        from .native_tasks import in_command
        if in_command():  # BUG-4927: an agent's view call has another document in front for the moment
            return
        front = FoamGui.ActiveDocument
        active = front.Document.Name if front is not None else ""
        for key in stale_dialogs(_DIALOGS, active):
            dialog = _DIALOGS.pop(key, None)
            try:
                dialog.close()
                dialog.deleteLater()
            except RuntimeError:  # already deleted
                pass
    QtCore.QTimer.singleShot(0, close)  # after the observer call, never inside it


def _take_focus(dialog, again=False):  # pragma: no cover - GUI
    from PySide import QtCore, QtWidgets

    try:
        if not dialog.isVisible():
            return
    except RuntimeError:  # closed and deleted before the event loop turned
        return
    if again:
        app = QtWidgets.QApplication.instance()
        active, focus = app.activeWindow(), app.focusWidget()
        if active is dialog or active is None or active is not dialog.parentWidget():
            return  # the dialog has it, or the user went elsewhere
        if focus is not None and dialog.isAncestorOf(focus):
            return
    dialog.activateWindow()
    first = next((w for w in dialog.findChildren(QtWidgets.QWidget)
                  if w.isVisible() and w.isEnabled() and w.focusPolicy() & QtCore.Qt.TabFocus), None)
    (first or dialog).setFocus()


def open_pack_dialog(target=None):  # pragma: no cover - GUI
    import FoamGui

    source = _active_path()
    if not source:
        _message("Pack and Go: save the document first (File > Save As)", error=True)
        return None
    return _show("pack", _pack_class()(source, target or default_target(source), FoamGui.getMainWindow()))


def open_missing_dialog():  # pragma: no cover - GUI
    import FoamGui

    if not _active_path():
        _message("Missing References: save the document first (File > Save As)", error=True)
        return None
    return _show("missing", _missing_class()(FoamGui.getMainWindow()))
