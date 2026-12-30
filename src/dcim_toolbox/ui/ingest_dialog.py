"""Fenster „Speicherkarte einlesen“: Vorschau, dann geprüft kopieren, auf Wunsch zusätzlich sichern (Phase 6).

Die Arbeit steckt in `remediation/ingest.py` und läuft im Hintergrund. Ein zweiter Klick auf „Einlesen“ nach einem
Abbruch oder Kartenfehler setzt fort.
"""

from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtCore import QSettings, QTimer
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout,
                               QLabel, QLineEdit, QPushButton, QTreeWidget, QTreeWidgetItem)

from .. import batch, organize
from ..archive import registry
from ..catalog import Catalog
from ..i18n import tr
from ..remediation import ingest
from .common import Tasks
from .dialogs import _ErrorLabel, _button_box, _fit, _layout
from .theme import GAP
from .widgets import natural_scrolling, role

_CHOOSE = ""


def card_id(root: str, probe: registry.Probe | None = None) -> str:
    """Kennung der Karte: Volume-UUID, sonst ihr Einhängepunkt. Ein gewählter Ordner zählt mit seinem Pfad."""
    try:
        volume = (probe or registry.system_probe)(root)
    except (OSError, ValueError):
        return "ordner:" + root
    if os.path.realpath(volume.mount) != os.path.realpath(root):
        return "ordner:" + root
    return volume.uuid or "laufwerk:" + volume.mount


def _size(number: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if number < 1000 or unit == "GB":
            return f"{number:.0f} {unit}" if unit == "B" else f"{number:.1f} {unit}".replace(".", ",")
        number /= 1000
    return ""


class CardDialog(QDialog):
    """Rückfrage vor dem Einlesen in die Inbox (Import-Seite), mit der Sicherung als einziger Wahl."""

    def __init__(self, name: str, result: ingest.Plan, settings: QSettings, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr("Speicherkarte einlesen"))
        self._plan, self._settings = result, settings
        title = role(QLabel(tr("{n:n} Dateien von „{card}“ einlesen?", n=len(result.ready), card=name), wordWrap=True),
                     "title")
        # Bei schon begonnenen Dateien kann die Kopie inzwischen im Archiv liegen
        first = next((row for row in result.ready if not row.copied), result.ready[0])
        folder = os.path.dirname(first.target)
        text = QLabel(tr("Zusammen {size}. Sie kommen nach: {folder}", size=_size(result.size()), folder=folder),
                      wordWrap=True)
        hint = role(QLabel(tr("Auf der Karte wird nichts gelöscht. Jede Kopie wird per Prüfsumme mit dem Original "
                              "verglichen, schon Eingelesenes nicht noch einmal kopiert."), wordWrap=True), "muted")
        self._backup_on = QCheckBox(tr("Zusätzlich sichern auf"),
                                    checked=settings.value("ingest/backup_on", False, type=bool))
        self._backup = QLineEdit(str(settings.value("ingest/backup", "")), readOnly=True)
        self._backup.setPlaceholderText(tr("Ordner wählen …"))
        choose = QPushButton(tr("Wählen …"), autoDefault=False)
        choose.clicked.connect(self._choose)
        backup = QHBoxLayout()
        backup.setSpacing(GAP)
        backup.addWidget(self._backup_on)
        backup.addWidget(self._backup, 1)
        backup.addWidget(choose)
        self._error = _ErrorLabel()
        buttons = _button_box()
        cancel = buttons.addButton(tr("Abbrechen"), QDialogButtonBox.ButtonRole.RejectRole)
        cancel.setAutoDefault(False)  # sonst wird er als erster Knopf zum Hauptknopf
        run = buttons.addButton(tr("Einlesen"), QDialogButtonBox.ButtonRole.AcceptRole)
        run.setDefault(True)
        run.setFocus()
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout = _layout(self)
        for widget in (title, text, hint):
            layout.addWidget(widget)
        layout.addLayout(backup)
        layout.addWidget(self._error)
        layout.addWidget(buttons)
        self.setMinimumWidth(560)
        _fit(self)

    def _choose(self) -> None:
        if folder := QFileDialog.getExistingDirectory(self, tr("Ordner wählen"), self._backup.text() or str(Path.home())):
            self.set_backup(folder)

    def set_backup(self, folder: str) -> None:
        self._backup.setText(folder)
        self._backup_on.setChecked(True)
        self._error.clear()

    def accept(self) -> None:
        backup = self._backup.text() if self._backup_on.isChecked() else None
        try:
            if backup == "":
                raise ValueError(tr("Bitte einen Ordner für die Sicherung wählen."))
            ingest.check_places(self._plan.root, self._plan.target_root, backup, new_target=True)
        except ValueError as error:
            self._error.setText(str(error))
            _fit(self)
            return
        self._settings.setValue("ingest/backup", self._backup.text())
        self._settings.setValue("ingest/backup_on", self._backup_on.isChecked())
        self._plan.backup_root = backup
        super().accept()


class IngestDialog(QDialog):
    def __init__(self, cards: list[tuple[str, str]], catalog: Catalog, tasks: Tasks, settings: QSettings,
                 default_target: str = "", parent=None, probe: registry.Probe | None = None):
        super().__init__(parent)
        self.setWindowTitle(tr("Speicherkarte einlesen"))
        self._catalog, self._tasks, self._settings, self._probe = catalog, tasks, settings, probe
        self._plan: ingest.Plan | None = None
        self._request = 0
        self._running = False
        self._cancel = False
        self._progress = ("", 0, 0)
        self._note = ""
        self.imported: list[tuple[str, str]] = []

        self._card = QComboBox()
        for name, mount in cards:
            self._card.addItem(name, mount)
        self._card.addItem(tr("Ordner wählen …"), _CHOOSE)
        self._card.activated.connect(self._card_chosen)
        self._target = QLineEdit(str(settings.value("ingest/target", "") or default_target), readOnly=True)
        self._pattern = QLineEdit(batch.localize(str(settings.value("ingest/pattern", "") or organize.DEFAULT)))
        self._rename_on = QCheckBox(tr("Umbenennen nach"),
                                    checked=settings.value("ingest/rename_on", False, type=bool))
        self._rename = QLineEdit(batch.localize(str(settings.value("ingest/rename", "") or "{datum}_{zeit}")))
        self._backup_on = QCheckBox(tr("Zusätzlich sichern auf"),
                                    checked=settings.value("ingest/backup_on", False, type=bool))
        self._backup = QLineEdit(str(settings.value("ingest/backup", "")), readOnly=True)
        for field in (self._target, self._backup):
            field.setPlaceholderText(tr("Ordner wählen …"))
        form = QFormLayout()
        form.setSpacing(GAP)
        form.addRow(tr("Karte"), self._card)
        form.addRow(tr("Ziel"), self._folder_row(self._target))
        form.addRow(tr("Ordnermuster"), self._pattern)
        form.addRow(self._rename_on, self._rename)
        form.addRow(self._backup_on, self._folder_row(self._backup))
        hint = QLabel(tr("Auf der Karte wird nichts gelöscht. Jede Kopie wird per Prüfsumme mit dem Original "
                         "verglichen, schon Eingelesenes nicht noch einmal kopiert."), wordWrap=True)
        role(hint, "muted")

        self._rows = QTreeWidget()
        self._rows.setHeaderLabels([tr("Datei"), tr("Ziel"), tr("Stand")])
        self._rows.setRootIsDecorated(False)
        self._rows.setUniformRowHeights(True)
        natural_scrolling(self._rows)
        self._summary = QLabel(wordWrap=True)
        self._error = _ErrorLabel()
        self._status = QLabel()
        role(self._status, "muted")
        self._preview_button = QPushButton(tr("Vorschau"))
        self._preview_button.clicked.connect(self.preview)
        buttons = _button_box()
        self._close = buttons.addButton(tr("Schließen"), QDialogButtonBox.ButtonRole.RejectRole)
        self._run = buttons.addButton(tr("Einlesen"), QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.accepted.connect(self.execute)
        buttons.rejected.connect(self.reject)
        bottom = QHBoxLayout()
        bottom.setSpacing(GAP)
        bottom.addWidget(self._preview_button)
        bottom.addWidget(self._status, 1)
        bottom.addWidget(buttons)

        layout = _layout(self)
        layout.addLayout(form)
        layout.addWidget(hint)
        layout.addWidget(self._summary)
        layout.addWidget(self._error)
        layout.addWidget(self._rows, 1)
        layout.addLayout(bottom)
        self.setMinimumWidth(880)
        self.resize(980, 660)
        self._timer = QTimer(self, interval=200, timeout=self._tick)
        for widget in (self._pattern, self._rename):
            widget.editingFinished.connect(self.preview)
        for box in (self._rename_on, self._backup_on):
            box.toggled.connect(lambda _: self.preview())
        self._rename.setEnabled(self._rename_on.isChecked())
        self._rename_on.toggled.connect(self._rename.setEnabled)
        self._update_buttons()
        if cards:
            QTimer.singleShot(0, self.preview)

    def _folder_row(self, field: QLineEdit) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(GAP)
        row.addWidget(field, 1)
        choose = QPushButton(tr("Wählen …"), autoDefault=False)
        choose.clicked.connect(lambda: self._choose(field))
        row.addWidget(choose)
        return row

    def _choose(self, field: QLineEdit) -> None:
        if folder := QFileDialog.getExistingDirectory(self, tr("Ordner wählen"), field.text() or str(Path.home())):
            self.set_folder(field is self._backup, folder)

    def set_folder(self, backup: bool, folder: str) -> None:
        (self._backup if backup else self._target).setText(folder)
        if backup:
            self._backup_on.setChecked(True)
        self.preview()

    def _card_chosen(self) -> None:
        if self._card.currentData() != _CHOOSE:
            self.preview()
            return
        if folder := QFileDialog.getExistingDirectory(self, tr("Karte oder Ordner wählen"), "/Volumes"):
            self.choose_card(folder)
        else:
            self._card.setCurrentIndex(0)

    def choose_card(self, folder: str) -> None:
        self._card.insertItem(self._card.count() - 1, os.path.basename(folder) or folder, folder)
        self._card.setCurrentIndex(self._card.count() - 2)
        self.preview()

    # --- Vorschau ----------------------------------------------------------------------------------------------------

    def _options(self):
        root = self._card.currentData()
        target = self._target.text()
        if not root:
            raise ValueError(tr("Bitte eine Karte oder einen Ordner wählen."))
        if not target:
            raise ValueError(tr("Bitte einen Zielordner wählen."))
        backup = self._backup.text() if self._backup_on.isChecked() else None
        if self._backup_on.isChecked() and not backup:
            raise ValueError(tr("Bitte einen Ordner für die Sicherung wählen."))
        rename = self._rename.text().strip() if self._rename_on.isChecked() else ""
        for key, value in (("target", target), ("pattern", self._pattern.text()), ("rename", self._rename.text()),
                           ("rename_on", self._rename_on.isChecked()), ("backup", self._backup.text()),
                           ("backup_on", self._backup_on.isChecked())):
            self._settings.setValue(f"ingest/{key}", value)
        return root, target, self._pattern.text().strip(), rename, backup

    def preview(self) -> None:
        if self._running:
            return
        self._plan = None
        self._rows.clear()
        self._summary.clear()
        self._error.clear()
        try:
            root, target, pattern, rename, backup = self._options()
        except ValueError as error:
            self._error.setText(str(error))
            self._update_buttons()
            return
        self._start()
        self._request += 1
        request = self._request

        def work():
            return ingest.plan(self._catalog, card_id(root, self._probe), root, target, pattern, rename, backup,
                               lambda n, t: setattr(self, "_progress", ("read", n, t)), lambda: self._cancel)

        def done(result) -> None:
            self._stop()
            if request == self._request and result is not None:
                self._show(result)

        self._tasks.run(work, done, self._failed)

    def _show(self, result: ingest.Plan) -> None:
        self._plan = result
        items = []
        for row in result.rows:
            target = os.path.relpath(row.target, result.target_root) if row.target else ""
            note = ingest.reason_label(row.reason) + (f": {row.detail}" if row.detail else "")
            item = QTreeWidgetItem([os.path.relpath(row.source, result.root), target, note])
            for column, text in enumerate((row.source, row.target or "", note)):
                item.setToolTip(column, text)
            items.append(item)
        self._rows.addTopLevelItems(items)
        width = self._rows.viewport().width() // 3
        for column in range(2):
            self._rows.resizeColumnToContents(column)
            self._rows.setColumnWidth(column, max(width // 2, min(width, self._rows.columnWidth(column))))
        counts = {}
        for row in result.rows:
            counts[row.reason] = counts.get(row.reason, 0) + 1
        parts = [f"{ingest.reason_label(reason)}: {count}" for reason, count in counts.items()]
        if result.ready:
            parts.append(_size(result.size()))
        self._summary.setText(" · ".join(parts) if parts else tr("Keine Fotos oder Videos gefunden."))
        self._update_buttons()

    # --- Einlesen ----------------------------------------------------------------------------------------------------

    def execute(self) -> None:
        result = self._plan
        if result is None or not result.ready or self._running:
            return
        self._start()

        def done(outcome: ingest.Outcome) -> None:
            self._stop()
            self.imported += outcome.done
            text = tr("{done} von {total} eingelesen", done=len(outcome.done), total=len(result.ready))
            missing = len(outcome.errors) + outcome.remaining
            if missing:
                text += " · " + tr("{n} Dateien fehlen noch. Prüfe die Karte und klicke noch einmal auf "
                                   "„Einlesen“, um fortzusetzen.", n=missing)
            self._note = text
            self.preview()  # leert die Fehler; die dieses Laufs kommen danach
            if outcome.errors:
                self._error.setText("\n".join(f"{os.path.basename(p)}: {e}" for p, e in outcome.errors[:10]))

        self._tasks.run(lambda: ingest.run(self._catalog, result,
                                           lambda n, t: setattr(self, "_progress", ("copy", n, t)),
                                           lambda: self._cancel), done, self._failed)

    def _failed(self, error: Exception) -> None:
        self._stop()
        self._error.setText(str(error.strerror if isinstance(error, OSError) and error.strerror else
                                error.args[0] if error.args else error))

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
        self._status.setText(
            tr("Kopiert {done} von {total}", done=done, total=total) if phase == "copy" else
            tr("Aufnahmedaten werden gelesen: {n} von {total}", n=done, total=total) if total else
            tr("Karte wird gelesen …"))

    def _update_buttons(self) -> None:
        idle = not self._running
        ready = len(self._plan.ready) if self._plan else 0
        self._run.setEnabled(idle and ready > 0)
        self._run.setText(tr("{n} Dateien einlesen", n=ready) if ready else tr("Einlesen"))
        self._preview_button.setEnabled(idle)
        self._close.setText(tr("Abbrechen") if self._running else tr("Schließen"))

    def reject(self) -> None:
        if self._running:
            self._cancel = True
            QTimer.singleShot(100, self.reject)
            return
        super().reject()
