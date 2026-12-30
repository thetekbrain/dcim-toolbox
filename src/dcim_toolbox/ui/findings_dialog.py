"""Fenster „Befunde“: Befunde eines Laufs nach Art und Ordner ansehen und auswählen, was so bleiben soll.

An den Dateien ändert es nichts. „So lassen“ steht nur im Katalog (`archive/kept.py`).
"""

from __future__ import annotations

import os
from collections import defaultdict

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QDialogButtonBox, QHeaderView, QLabel, QTreeWidget,
                               QTreeWidgetItem)

from ..archive import kept, report, rules
from ..catalog import Catalog
from ..i18n import tr
from .common import Tasks
from .dialogs import _button_box, _ErrorLabel, _layout
from .widgets import natural_scrolling, role

_KEPT = "kept"
_PATH, _FILES = Qt.ItemDataRole.UserRole, Qt.ItemDataRole.UserRole + 1


class FindingsDialog(QDialog):
    def __init__(self, catalog: Catalog, archive_id: int, shown: report.Report, tasks: Tasks, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr("Befunde"))
        self._catalog, self._archive_id, self._tasks = catalog, archive_id, tasks
        self._report = shown
        self._busy = False
        self.changed = False  # dann ist der Bericht im Fenster dahinter überholt
        self._kind = QComboBox()
        self._kind.setAccessibleName(tr("Art"))
        self._tree = QTreeWidget(columnCount=2)
        self._tree.setHeaderLabels([tr("Ordner und Dateien"), tr("Grund")])
        self._tree.header().setStretchLastSection(False)
        self._tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self._tree.header().setSectionResizeMode(1, QHeaderView.ResizeMode.Interactive)
        self._tree.setColumnWidth(1, 320)
        self._tree.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self._tree.setUniformRowHeights(True)  # sonst misst Qt bei vielen Tausend Zeilen jede einzeln
        self._tree.setMinimumHeight(240)
        natural_scrolling(self._tree)
        self._hint = role(QLabel(wordWrap=True), "muted")
        self._error = _ErrorLabel()
        buttons = _button_box()
        buttons.addButton(tr("Schließen"), QDialogButtonBox.ButtonRole.RejectRole)
        self._apply = buttons.addButton(tr("So lassen"), QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.accepted.connect(self.apply)
        buttons.rejected.connect(self.reject)
        layout = _layout(self)
        layout.addWidget(self._kind)
        layout.addWidget(self._tree, 1)
        layout.addWidget(self._hint)
        layout.addWidget(self._error)
        layout.addWidget(buttons)
        self.setMinimumWidth(720)
        self.resize(860, 640)
        self._kind.currentIndexChanged.connect(lambda _: self._fill())
        self._tree.itemExpanded.connect(self._open)
        self._tree.itemSelectionChanged.connect(self._update)
        self._fill_kinds()

    def _fill_kinds(self) -> None:
        before = self._kind.currentData()
        counts = {kind: self._report.summary["by_rule"][kind] for kind in ("folder", "date", "name", "duplicate")}
        self._kind.blockSignals(True)
        self._kind.clear()
        for kind, count in counts.items():
            if count or kind == before:
                self._kind.addItem(tr("{kind}: {n:n}", kind=report._kind(kind), n=count), kind)
        if self._report.kept or before == _KEPT or not self._kind.count():
            self._kind.addItem(tr("{kind}: {n:n}", kind=tr("So gelassen"), n=len(self._report.kept)), _KEPT)
        self._kind.setCurrentIndex(max(0, self._kind.findData(before)))
        self._kind.blockSignals(False)
        self._fill()

    def _fill(self) -> None:
        self._tree.clear()
        kind = self._kind.currentData()
        items = []
        if kind == _KEPT:
            for entry in self._report.kept:
                items.append(self._item(entry.path, entry.path, tr("Dateien ohne Befund dadurch: {n:n}", n=entry.files)))
        else:
            folders: dict[str, list[report.Finding]] = defaultdict(list)
            for finding in self._report.findings:
                if finding.rule == kind:
                    folders[os.path.dirname(finding.path)].append(finding)
            for folder, files in sorted(folders.items(), key=lambda f: (-len(f[1]), f[0])):
                item = self._item(folder or "/", folder, tr("{n:n} Dateien", n=len(files)))
                item.setData(0, _FILES, files)
                item.setChildIndicatorPolicy(QTreeWidgetItem.ChildIndicatorPolicy.ShowIndicator)
                items.append(item)
        self._tree.addTopLevelItems(items)
        self._tree.setRootIsDecorated(kind != _KEPT)
        if len(items) == 1 and kind != _KEPT:
            items[0].setExpanded(True)
        self._hint.setText({
            _KEPT: tr("Hier zählen Ordner, Datum und Name nicht als Befund, und die App sortiert nichts daraus um. "
                      "„Wieder prüfen“ hebt das auf."),
            "duplicate": tr("Dubletten sind nur zum Ansehen: „So lassen“ gilt für Ordner, Datum und Name. Neben jeder "
                            "Datei steht die, mit der sie übereinstimmt."),
        }.get(kind, tr("„So lassen“ gilt für einen Ordner samt allem darin, auch für Neues, oder für einzelne Dateien. "
                       "Die Dateien selbst bleiben unverändert.")))
        self._apply.setText(tr("Wieder prüfen") if kind == _KEPT else tr("So lassen"))
        self._update()

    @staticmethod
    def _item(text: str, path: str, note: str) -> QTreeWidgetItem:
        item = QTreeWidgetItem([text, note])
        item.setData(0, _PATH, path)
        item.setToolTip(0, path)
        item.setToolTip(1, note)
        return item

    def _open(self, item: QTreeWidgetItem) -> None:
        """Dateien erst beim Aufklappen eintragen: Ein Lauf kann Zehntausende Befunde haben."""
        if item.childCount() or not (files := item.data(0, _FILES)):
            return
        item.addChildren([self._item(os.path.basename(f.path), f.path, " · ".join(
            part for part in (rules.reason_label(f.reason), f.detail) if part)) for f in files])

    def _update(self) -> None:
        self._apply.setEnabled(not self._busy and self._kind.currentData() != "duplicate"
                               and bool(self._tree.selectedItems()))
        self._kind.setEnabled(not self._busy)

    def _chosen(self) -> list[str]:
        paths = []
        for item in self._tree.selectedItems():
            if path := item.data(0, _PATH):
                paths.append(path)
            else:  # oberste Ebene des Archivs: nur die Dateien, nie das ganze Archiv
                paths += [f.path for f in item.data(0, _FILES)]
        return list(dict.fromkeys(paths))

    def apply(self) -> None:
        paths = self._chosen()
        if self._busy or not paths:
            return
        self._error.clear()
        try:
            change = kept.release if self._kind.currentData() == _KEPT else kept.keep
            change(self._catalog, self._archive_id, paths)
        except ValueError as error:
            self._error.setText(str(error))
            return
        self.changed = self._busy = True
        self._update()

        def done(built: report.Report) -> None:
            self._busy = False
            self._report = built
            self._fill_kinds()

        def failed(error: Exception) -> None:
            self._busy = False
            self._error.setText(str(error))
            self._update()

        run = self._report.run
        self._tasks.run(lambda: report.build(self._catalog, run), done, failed)
