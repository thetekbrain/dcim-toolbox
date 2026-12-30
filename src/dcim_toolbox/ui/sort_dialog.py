"""Fenster „Ins Archiv einsortieren“: Inbox oder einen Ordner des Archivs nach dem Profil einsortieren.

Erst eine Vorschau, dann auf Knopfdruck verschieben. Kameras ohne Ordner lassen sich hier zuordnen. Die Arbeit steckt in
`remediation/sorting.py` und läuft im Hintergrund; zurücknehmen geht wie bei jedem Verschieben.
"""

from __future__ import annotations

import os
from collections import Counter
from collections.abc import Callable

from PySide6.QtCore import QSettings, Qt, QTimer
from PySide6.QtWidgets import (QComboBox, QDialogButtonBox, QDialog, QFileDialog, QFormLayout, QHBoxLayout, QLabel,
                               QLineEdit, QPushButton, QTreeWidget, QTreeWidgetItem, QWidget)

from ..archive import registry, store
from ..catalog import Catalog
from ..i18n import tr
from ..remediation import sorting
from .common import Tasks
from .dialogs import _ErrorLabel, _button_box, _layout
from .theme import GAP
from .widgets import natural_scrolling, role

_FOLDER = "folder"


class SortDialog(QDialog):
    def __init__(self, catalog: Catalog, tasks: Tasks, keep_apart: list[str], journal_dir: str,
                 moved: Callable[[str, str], None], parent=None, probe: registry.Probe | None = None,
                 archive_id: int | None = None, settings: QSettings | None = None):
        super().__init__(parent)
        self.setWindowTitle(tr("Ins Archiv einsortieren"))
        self._catalog, self._tasks, self._keep_apart = catalog, tasks, keep_apart
        self._journal_dir, self._moved, self._probe = journal_dir, moved, probe
        self._plan: sorting.Plan | None = None
        self._folder = ""  # Ordner des laufenden Plans, für das Aufräumen
        self._kind = "inbox"
        self._running = False
        self._cancel = False
        self._request = 0
        self._progress = ("", 0, 0)
        self._note = ""  # Ergebnis des letzten Einsortierens, bleibt nach der neuen Vorschau stehen
        self.done_moves: list[tuple[str, str]] = []

        self._archives = QComboBox()
        for entry in store.archives(catalog):
            self._archives.addItem(entry.root, entry)
            if entry.id == archive_id:
                self._archives.setCurrentIndex(self._archives.count() - 1)
        self._archives.currentIndexChanged.connect(lambda _: self._load_settings())
        self._scope = QComboBox()
        self._scope.addItem(tr("Inbox"), "inbox")
        self._scope.addItem(tr("Ordner im Archiv …"), _FOLDER)
        self._scope.activated.connect(self._scope_chosen)
        self._inbox = QLineEdit()
        self._target = QLineEdit(placeholderText=tr("das Archiv selbst"))
        self._target.setToolTip(tr("Ordner im Archiv, unter dem das Muster beginnt"))
        form = QFormLayout()
        form.setSpacing(GAP)
        form.addRow(tr("Archiv"), self._archives)
        scope = QHBoxLayout()
        scope.setSpacing(GAP)
        scope.addWidget(self._scope, 1)
        self._preview_button = QPushButton(tr("Vorschau"))
        self._preview_button.clicked.connect(self.preview)
        scope.addWidget(self._preview_button)
        form.addRow(tr("Einsortieren aus"), scope)
        form.addRow(tr("Inbox-Ordner"), self._inbox)
        form.addRow(tr("Zielordner"), self._target)
        self._profile = QLabel(wordWrap=True)
        role(self._profile, "muted")

        self._cameras = QWidget()
        self._camera_rows = QFormLayout(self._cameras)
        self._camera_rows.setContentsMargins(0, 0, 0, 0)
        self._camera_rows.setSpacing(GAP)
        self._cameras.hide()

        self._rows = QTreeWidget()
        self._rows.setHeaderLabels([tr("Datei"), tr("Ziel"), tr("Stand")])
        self._rows.setRootIsDecorated(False)
        self._rows.setUniformRowHeights(True)
        natural_scrolling(self._rows)
        self._summary = QLabel(wordWrap=True)
        self._error = _ErrorLabel()
        self._status = QLabel()
        role(self._status, "muted")
        buttons = _button_box()
        self._close = buttons.addButton(tr("Schließen"), QDialogButtonBox.ButtonRole.RejectRole)
        self._run = buttons.addButton(tr("Einsortieren"), QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.accepted.connect(self.execute)
        buttons.rejected.connect(self.reject)
        bottom = QHBoxLayout()
        bottom.setSpacing(GAP)
        bottom.addWidget(self._status, 1)
        bottom.addWidget(buttons)

        layout = _layout(self)
        layout.addLayout(form)
        layout.addWidget(self._profile)
        layout.addWidget(self._cameras)
        layout.addWidget(self._summary)
        layout.addWidget(self._error)
        layout.addWidget(self._rows, 1)
        layout.addLayout(bottom)
        self.setMinimumWidth(880)
        self.resize(1000, 680)
        self._timer = QTimer(self, interval=200, timeout=self._tick)
        self._load_settings()

    # --- Einstellungen -----------------------------------------------------------------------------------------------

    def _archive(self) -> store.Archive | None:
        return self._archives.currentData()

    def _load_settings(self) -> None:
        entry = self._archive()
        self._clear()
        if entry is None:
            self._error.setText(tr("Noch kein Archiv registriert. Registriere es unter Bearbeiten → Archiv prüfen …"))
            self._update_buttons()
            return
        inbox, target = store.sorting(self._catalog, entry.id)
        self._inbox.setText(inbox)
        self._target.setText(target)
        self._profile.setText(
            tr("Profil Revisor: Kamera/JJJJ/MM/TT, Namen wie JJJJ-MM-TT-HHmmss") if entry.profile == "revisor" else
            tr("Profil DIP-Standard: Ordner nach „{pattern}“, die Namen bleiben", pattern=entry.pattern))
        self._update_buttons()

    def _scope_chosen(self) -> None:
        entry = self._archive()
        if self._scope.currentData() != _FOLDER or entry is None:
            return
        folder = QFileDialog.getExistingDirectory(self, tr("Ordner im Archiv wählen"), entry.root)
        if folder:
            self.choose_folder(folder)
        else:
            self._scope.setCurrentIndex(0)

    def choose_folder(self, folder: str) -> None:
        entry = self._archive()
        relative = os.path.relpath(os.path.realpath(folder), entry.root).replace(os.sep, "/")
        if relative.startswith(".."):
            self._error.setText(tr("Der Ordner liegt nicht im Archiv."))
            self._scope.setCurrentIndex(0)
            return
        while self._scope.count() > 2:
            self._scope.removeItem(2)
        self._scope.addItem(relative, relative)
        self._scope.setCurrentIndex(2)
        self.preview()

    # --- Vorschau ----------------------------------------------------------------------------------------------------

    def _clear(self) -> None:
        self._plan = None
        self._rows.clear()
        self._summary.clear()
        self._error.clear()
        self._fill_cameras({})

    def preview(self) -> None:
        entry = self._archive()
        if entry is None or self._running:
            return
        self._clear()
        try:
            store.set_sorting(self._catalog, entry.id, self._inbox.text(), self._target.text())
            scope = self._scope.currentData()
            if scope == _FOLDER:
                return
            folder, files = sorting.scope_files(self._catalog, entry, scope)
        except (ValueError, OSError) as error:
            self._error.setText(str(error))
            return
        self._kind = "inbox" if scope == "inbox" else "folder"
        self._start()
        self._request += 1
        request = self._request

        def progress(phase: str, done: int, total: int) -> None:
            self._progress = (phase, done, total)

        def done(result) -> None:
            self._stop()
            if request != self._request or result is None:
                return
            self._folder = folder
            self._show(result)

        self._tasks.run(lambda: sorting.plan(self._catalog, entry.id, files, self._keep_apart, self._probe, progress,
                                             lambda: self._cancel), done, self._failed)

    def _show(self, plan: sorting.Plan) -> None:
        self._plan = plan
        root = plan.archive.root
        self._rows.clear()
        items = []
        for row in plan.rows:
            target = os.path.relpath(row.target, root) if row.target else ""
            note = sorting.reason_label(row.reason)
            if row.detail and row.reason in (sorting.ARCHIVED, sorting.DUPLICATE, sorting.HELD):
                note += f": {os.path.relpath(row.detail, root) if os.path.isabs(row.detail) else row.detail}"
            elif row.reason == sorting.UNKNOWN_CAMERA:
                note += f": {row.detail or tr('ohne Angabe')}"
            item = QTreeWidgetItem([os.path.relpath(row.path, root), target, note])
            for column, text in enumerate((row.path, row.target or "", note)):
                item.setToolTip(column, text)
            items.append(item)
        self._rows.addTopLevelItems(items)
        width = self._rows.viewport().width() // 3
        for column in range(2):
            self._rows.resizeColumnToContents(column)
            self._rows.setColumnWidth(column, max(width // 2, min(width, self._rows.columnWidth(column))))
        counts = Counter(row.reason for row in plan.rows)
        parts = [f"{sorting.reason_label(reason)}: {count}" for reason, count in counts.most_common()]
        self._summary.setText(" · ".join(parts) if parts else tr("Keine Dateien gefunden."))
        self._fill_cameras(plan.unknown_cameras())
        self._update_buttons()

    def _fill_cameras(self, unknown: dict[str, int]) -> None:
        while self._camera_rows.rowCount():
            self._camera_rows.removeRow(0)
        for camera, count in sorted(unknown.items(), key=lambda item: -item[1]):
            if not camera:
                continue  # ohne Angabe zur Kamera lässt sich nichts zuordnen
            field = QLineEdit(sorting.folder_suggestion(camera))
            button = QPushButton(tr("Zuordnen"))
            button.clicked.connect(lambda _=False, c=camera, f=field: self.teach(c, f.text()))
            row = QHBoxLayout()
            row.setSpacing(GAP)
            row.addWidget(field, 1)
            row.addWidget(button)
            label = QLabel(tr("{camera} ({count} Dateien) in Ordner", camera=camera, count=count))
            self._camera_rows.addRow(label, row)
        self._cameras.setVisible(self._camera_rows.rowCount() > 0)

    def teach(self, camera: str, folder: str) -> None:
        try:
            store.set_camera(self._catalog, camera, folder)
        except ValueError as error:
            self._error.setText(str(error))
            return
        self.preview()

    # --- Ausführen ---------------------------------------------------------------------------------------------------

    def execute(self) -> None:
        plan = self._plan
        if plan is None or not plan.moves or self._running:
            return
        self._start()
        folder, kind = self._folder, self._kind

        def done(outcome: sorting.Outcome) -> None:
            self._stop()
            self.done_moves += outcome.done
            text = tr("{done} von {total} einsortiert", done=len(outcome.done), total=len(plan.moves))
            if outcome.removed:
                text += " · " + tr("{count} leere Ordner entfernt", count=len(outcome.removed))
            self._note = text
            if outcome.errors:
                self._error.setText("\n".join(f"{os.path.basename(p)}: {e}" for p, e in outcome.errors[:10]))
            self.preview()

        self._tasks.run(lambda: sorting.run(plan, self._moved, self._journal_dir, folder, kind=kind,
                                            progress=lambda d, t: setattr(self, "_progress", ("move", d, t)),
                                            cancelled=lambda: self._cancel), done, self._failed)

    def _failed(self, error: Exception) -> None:
        self._stop()
        self._error.setText(str(error.args[0] if error.args else error))

    def _start(self) -> None:
        self._running, self._cancel = True, False
        self._progress = ("", 0, 0)
        self._timer.start()
        self._update_buttons()

    def _stop(self) -> None:
        self._timer.stop()
        self._running = False
        self._status.setText(self._note)
        self._update_buttons()

    def _tick(self) -> None:
        phase, done, total = self._progress
        self._status.setText({"read": tr("Aufnahmedaten werden gelesen …"),
                              "hash": tr("Vergleich mit dem Archiv: {done} von {total}", done=done, total=total),
                              "move": tr("Verschiebt {done} von {total}", done=done, total=total)}.get(
            phase, tr("Bestand wird eingelesen …")))

    def _update_buttons(self) -> None:
        idle = not self._running
        ready = idle and self._archive() is not None
        self._preview_button.setEnabled(ready)
        moves = len(self._plan.moves) if self._plan else 0
        self._run.setEnabled(ready and moves > 0)
        self._run.setText(tr("{n} Dateien einsortieren", n=moves) if moves else tr("Einsortieren"))
        self._close.setText(tr("Abbrechen") if self._running else tr("Schließen"))

    def reject(self) -> None:
        if self._running:
            self._cancel = True
            QTimer.singleShot(100, self.reject)
            return
        super().reject()
