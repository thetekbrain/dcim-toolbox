"""Dateien organisieren: Fotos und Videos nach einem Ordnermuster verschieben, mit Zielbaum als Vorschau."""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFileDialog, QHBoxLayout, QHeaderView,
                               QInputDialog, QLabel, QLineEdit, QMessageBox, QPushButton, QSizePolicy, QTreeWidget,
                               QTreeWidgetItem, QWidget)

from .. import batch, organize
from ..archive import kept, store
from ..i18n import tr
from .common import Tasks
from .dialogs import _button_box, _ErrorLabel, _form, _layout
from .theme import GAP, theme
from .widgets import FlowLayout, natural_scrolling, role

_BLOCKS = {tr("Jahr"): "{jahr}", tr("Monat"): "{monat}", tr("Tag"): "{tag}", tr("Datum"): "{datum}",
           tr("Kamera"): "{kamera}", tr("Unterordner"): "/"}
_TEMPLATES = {tr("Jahr / Jahr-Monat-Tag"): organize.DEFAULT, tr("Jahr / Monat"): "{jahr}/{monat}",
              tr("Jahr / Monat / Tag"): "{jahr}/{monat}/{tag}", tr("Kamera / Jahr"): "{kamera}/{jahr}"}
_BLOCKS = {name: batch.localize(block) for name, block in _BLOCKS.items()}
TEMPLATES = _TEMPLATES = {name: batch.localize(pattern) for name, pattern in _TEMPLATES.items()}
_EXPAND_ALL = 300  # bis zu so vielen Dateien ist der Baum ganz aufgeklappt
_MOVE = Qt.ItemDataRole.UserRole


def default_root(paths: list[str], roots: list[str]) -> str:
    """Bibliotheksordner der ersten Datei, sonst ihr Ordner."""
    folder = os.path.dirname(paths[0]) if paths else ""
    inside = [root for root in roots if folder == root or folder.startswith(root.rstrip(os.sep) + os.sep)]
    return max(inside, key=len) if inside else folder


class OrganizeDialog(QDialog):
    """Ordnermuster, Zielordner und Vorschau. Nach „Verschieben“ steht in `moves`, was verschoben werden soll."""

    _progress = Signal(int, int)

    def __init__(self, paths: list[str], roots: list[str], tasks: Tasks, settings, parent=None, root: str = "",
                 corrected=None, catalog=None):
        super().__init__(parent)
        self.setWindowTitle(tr("{n} Dateien organisieren", n=len(paths)))
        self._settings = settings
        self._stop = threading.Event()
        self._sources: list[batch.Source] = []
        self._staying = self._lacking = self._spared = 0
        self.moves: list[tuple[str, str]] = []
        self._own: dict[str, str] = json.loads(settings.value("organize/templates", "{}"))
        self._catalog = catalog
        self._archive: store.Archive | None = None  # Archiv, in dem der Zielordner liegt
        if (home := self._home(paths)) is not None:
            root = os.path.join(home.root, store.sorting(catalog, home.id)[1]).rstrip(os.sep)
        # Aus dem Menü eines Ordners oder im Archiv: dieser Ordner, ohne ihn als Vorgabe zu merken
        self._fixed_root = bool(root)
        self._root = QLineEdit(root or str(settings.value("organize/root", "") or default_root(paths, roots)))
        self._root.setReadOnly(True)
        self._root.setToolTip(self._root.text())
        choose = QPushButton(tr("Wählen …"), autoDefault=False)
        choose.clicked.connect(self._choose_root)
        root_row = QHBoxLayout()
        root_row.setSpacing(GAP)
        root_row.addWidget(self._root, 1)
        root_row.addWidget(choose)
        self._pattern = QLineEdit(batch.localize(settings.value("organize/pattern", organize.DEFAULT)))
        self._general = self._pattern.text()  # Muster außerhalb eines Archivs
        self._note_archive = role(QLabel(wordWrap=True), "muted")
        self._template = QComboBox()
        self._template.activated.connect(self._use_template)
        self._save = QPushButton(tr("Speichern …"), autoDefault=False)
        self._save.setToolTip(tr("Das aktuelle Muster als eigene Vorlage speichern"))
        self._save.clicked.connect(self._save_template)
        self._delete = QPushButton(tr("Löschen"), autoDefault=False)
        self._delete.setToolTip(tr("Diese eigene Vorlage löschen"))
        self._delete.clicked.connect(self._delete_template)
        templates = QHBoxLayout()
        templates.setSpacing(GAP)
        templates.addWidget(self._template, 1)
        templates.addWidget(self._save)
        templates.addWidget(self._delete)
        blocks = QWidget()
        flow = FlowLayout(6)
        blocks.setLayout(flow)
        policy = QSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        policy.setHeightForWidth(True)
        blocks.setSizePolicy(policy)
        for name, block in _BLOCKS.items():
            button = QPushButton(name, autoDefault=False, focusPolicy=Qt.FocusPolicy.NoFocus)
            button.setToolTip(tr("{block} an der Schreibmarke einfügen", block=block))
            button.clicked.connect(lambda _=False, b=block: (self._pattern.insert(b), self._pattern.setFocus()))
            flow.addWidget(button)
        self._tree = QTreeWidget(columnCount=2, headerHidden=True)
        self._tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self._tree.header().setStretchLastSection(False)
        self._tree.header().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        natural_scrolling(self._tree)
        self._tree.setMinimumHeight(240)
        self._tree.itemChanged.connect(self._count)
        self._error = _ErrorLabel()
        self._hint = role(QLabel(wordWrap=True), "muted")
        form = _form()
        form.addRow(tr("Zielordner"), root_row)
        form.addRow(tr("Vorlage"), templates)
        form.addRow(tr("Ordner"), self._pattern)
        form.addRow(tr("Bausteine"), blocks)
        buttons = _button_box()
        self._ok = buttons.addButton(tr("Verschieben"), QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.addButton(tr("Abbrechen"), QDialogButtonBox.ButtonRole.RejectRole)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout = _layout(self)
        layout.addLayout(form)
        layout.addWidget(self._note_archive)
        layout.addWidget(self._tree, 1)
        layout.addWidget(self._hint)
        layout.addWidget(self._error)
        layout.addWidget(buttons)
        self.setMinimumWidth(720)
        self.resize(760, 680)
        blocks.ensurePolished()
        blocks.setFixedHeight(flow.heightForWidth(520))
        self._fill_templates()
        self._follow_archive()
        self._pattern.textChanged.connect(self._update)
        self._ok.setEnabled(False)
        self._pattern.setFocus()
        self._hint.setText(tr("Aufnahmedaten werden gelesen …"))
        self._progress.connect(lambda n, total: self._hint.setText(
            tr("Aufnahmedaten werden gelesen: {n} von {total}", n=n, total=total)))
        self._corrected = corrected  # korrigierte Aufnahmezeiten aus dem Katalog (Phase 5) gelten auch hier
        tasks.run(lambda: self._read(paths), self._loaded, lambda e: self._error.setText(str(e)))

    def _home(self, paths: list[str]) -> store.Archive | None:
        """Archiv, in dem alle Dateien liegen."""
        if self._catalog is None:
            return None
        homes = {store.find(self._catalog, folder) for folder in {os.path.dirname(path) for path in paths}}
        return homes.pop() if len(homes) == 1 else None

    def _follow_archive(self) -> None:
        """Liegt der Zielordner in einem Archiv, gilt dessen Muster, sonst das zuletzt benutzte."""
        found = store.find(self._catalog, self._root.text()) if self._catalog else None
        if found != self._archive:
            if self._archive is None:
                self._general = self._pattern.text()
            self._archive = found
            self._pattern.setText(batch.localize(found.pattern) if found else self._general)
        self._show_archive()

    def _show_archive(self) -> None:
        entry = self._archive
        self._pattern.setEnabled(entry is None or entry.profile == "dip")
        self._template.setEnabled(self._pattern.isEnabled())
        self._note_archive.setVisible(entry is not None)
        if entry is None or entry.profile != "dip":
            text = tr("Dieses Archiv folgt dem Profil Revisor. Nutze dafür Bearbeiten → Ins Archiv einsortieren …") \
                if entry else ""
        elif self._pattern.text() == batch.localize(entry.pattern):
            text = tr("Der Zielordner liegt in deinem Archiv, deshalb gilt dessen Muster. Doppelte Dateien erkennt nur "
                      "„Ins Archiv einsortieren“.")
        else:
            text = tr("Achtung: Dein Archiv ist nach „{pattern}“ geordnet. Mit einem anderen Muster meldet die Prüfung "
                      "diese Dateien als falsch einsortiert.", pattern=batch.localize(entry.pattern))
        self._note_archive.setText(text)

    def _read(self, paths: list[str]):
        sources = []
        if self._catalog is not None:
            spared = kept.protected(self._catalog, paths)
            self._spared = len(spared)
            paths = [path for path in paths if path not in spared]
        for number, path in enumerate(paths, 1):
            if self._stop.is_set():
                return None
            self._progress.emit(number, len(paths))
            sources.append(batch.read_source(path))
        return self._corrected(sources) if self._corrected else sources

    def _loaded(self, sources) -> None:
        if sources and not self._stop.is_set():
            self._sources = sources
            self._update()
        elif sources is not None and not self._stop.is_set():
            self._hint.setText(self._spared_text())

    def _spared_text(self) -> str:
        return tr("Bleiben wegen „So lassen“, wo sie sind: {n}.", n=self._spared) if self._spared else ""

    def _choose_root(self) -> None:
        if folder := QFileDialog.getExistingDirectory(self, tr("Zielordner"), self._root.text()):
            self._root.setText(folder)
            self._root.setToolTip(folder)
            self._follow_archive()
            self._update()

    def _fill_templates(self) -> None:
        self._template.clear()
        self._template.addItem(tr("Eigenes Muster"), "")
        for name, pattern in {**_TEMPLATES, **self._own}.items():
            self._template.addItem(name, pattern)
        self._match_template()

    def _match_template(self) -> None:
        self._template.setCurrentIndex(max(0, self._template.findData(self._pattern.text())))
        self._delete.setEnabled(self._template.currentText() in self._own)

    def _use_template(self, index: int) -> None:
        if pattern := self._template.itemData(index):
            self._pattern.setText(pattern)
        self._pattern.setFocus()

    def _save_template(self) -> None:
        name, ok = QInputDialog.getText(self, tr("Vorlage speichern"), tr("Name der Vorlage:"))
        name = name.strip()
        if not ok or not name:
            return
        if name in _TEMPLATES or name == tr("Eigenes Muster"):
            QMessageBox.information(self, tr("Vorlage speichern"),
                                    tr("Dieser Name gehört schon zu einer mitgelieferten Vorlage."))
            return
        self._own[name] = self._pattern.text()
        self._store_templates()

    def _delete_template(self) -> None:
        self._own.pop(self._template.currentText(), None)
        self._store_templates()

    def _store_templates(self) -> None:
        self._settings.setValue("organize/templates", json.dumps(self._own, ensure_ascii=False))
        self._fill_templates()

    @staticmethod
    def _note(move: organize.Move) -> str:
        notes = []
        if "datum" in move.missing:
            notes.append(tr("Kein Aufnahmedatum, Änderungsdatum verwendet"))
        if "kamera" in move.missing:
            notes.append(tr("Keine Kamera angegeben"))
        if move.renamed:
            notes.append(tr("Name schon vergeben, war {name}", name=os.path.basename(move.source)))
        return ", ".join(notes)

    def _update(self) -> None:
        self._match_template()
        self._show_archive()
        if not self._sources:
            return
        self._tree.blockSignals(True)
        self._tree.clear()
        if self._archive is not None and self._archive.profile != "dip":  # Kameraordner und Namen kann nur Einsortieren
            self._tree.blockSignals(False)
            self._error.clear()
            self._staying = self._lacking = 0
            self._count()
            return
        try:
            moves, self._staying = organize.plan(self._sources, self._pattern.text(), self._root.text())
        except ValueError as error:
            self._error.setText(str(error))
            moves = []
        else:
            self._error.clear()
        self._lacking = sum(bool(move.missing) for move in moves)
        root = Path(self._root.text())
        folders: dict[Path, QTreeWidgetItem] = {}

        def folder_item(folder: Path) -> QTreeWidgetItem:
            if folder not in folders:
                parent = self._tree.invisibleRootItem() if folder.parent in (root, folder) else folder_item(folder.parent)
                item = QTreeWidgetItem(parent, [folder.name])
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsAutoTristate)
                item.setToolTip(0, str(folder))
                folders[folder] = item
            return folders[folder]

        for move in moves:
            target = Path(move.target)
            item = QTreeWidgetItem(folder_item(target.parent), [target.name, self._note(move)])
            item.setData(0, _MOVE, (move.source, move.target))
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setToolTip(0, move.source)
            item.setToolTip(1, item.text(1))
            if move.missing or move.renamed:
                item.setForeground(1, theme["error"])
            # Fehlt ein Wert, landet die Datei sonst im falschen Ordner: erst nach einem Blick darauf mitnehmen
            item.setCheckState(0, Qt.CheckState.Unchecked if move.missing else Qt.CheckState.Checked)
        if len(moves) <= _EXPAND_ALL:
            self._tree.expandAll()
        else:
            for index in range(self._tree.topLevelItemCount()):
                self._tree.topLevelItem(index).setExpanded(True)
        self._tree.blockSignals(False)
        self._count()

    def _checked(self) -> list[tuple[str, str]]:
        result = []

        def walk(item: QTreeWidgetItem) -> None:
            for index in range(item.childCount()):
                child = item.child(index)
                if (move := child.data(0, _MOVE)) is not None:
                    if child.checkState(0) == Qt.CheckState.Checked:
                        result.append(tuple(move))
                else:
                    walk(child)
        walk(self._tree.invisibleRootItem())
        return result

    def _count(self, *_) -> None:
        if not self._sources:
            return
        self.moves = self._checked()
        hint = tr("{n} Dateien werden verschoben.", n=len(self.moves))
        if self._staying:
            hint += " " + tr("{n} liegen schon im richtigen Ordner.", n=self._staying)
        if self._lacking:
            hint += " " + tr("Abgewählt, weil eine Angabe für das Muster fehlt: {n}.", n=self._lacking)
        self._hint.setText(f"{hint} {self._spared_text()}".strip())
        self._ok.setEnabled(bool(self.moves))

    def accept(self) -> None:
        if self._archive is None:  # das Muster eines Archivs gilt nur dort
            self._settings.setValue("organize/pattern", self._pattern.text())
        if not self._fixed_root:
            self._settings.setValue("organize/root", self._root.text())
        super().accept()

    def reject(self) -> None:
        self._stop.set()
        super().reject()
