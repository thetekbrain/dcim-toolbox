"""Fenster „Archiv prüfen“: Archiv registrieren, Ordnung festlegen, prüfen, Berichte ansehen, Baseline bestätigen.

Liest das Archiv nur. Die Arbeit steckt in `archive/` und läuft im Hintergrund.
"""

from __future__ import annotations

import os
import threading
from datetime import datetime

from PySide6.QtCore import QSettings, Qt, QTimer
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QHBoxLayout, QLabel, QLineEdit,
                               QListWidget, QListWidgetItem, QMessageBox, QPushButton, QSizePolicy, QSplitter,
                               QTextBrowser)

from .. import batch, organize
from ..archive import checks, detect, registry, report, rules, store
from ..catalog import Catalog
from ..i18n import tr, when
from ..organize import DEFAULT
from .common import Tasks
from .dialogs import _ErrorLabel, _button_box, _form, _layout
from .findings_dialog import FindingsDialog
from .organize_dialog import TEMPLATES
from .theme import GAP
from .widgets import role

_EXAMPLE = batch.Source("", datetime(2024, 5, 17, 14, 30), camera="Fujifilm X-T5")
SHOWN = 300  # so viele Zeilen je Liste zeigt der Bericht im Fenster; der gesicherte Bericht ist vollständig


def _profile_text(profile: str, pattern: str) -> str:
    if profile == "revisor":
        return tr("Revisor: Kamera/JJJJ/MM/TT und Namen wie JJJJ-MM-TT-HHmmss")
    return tr("DIP-Standard: Ordner nach dem Muster „{pattern}“", pattern=batch.localize(pattern))


class OrderDialog(QDialog):
    """Archiv einstellen: Profil und Ordnermuster, dazu Inbox und Zielordner fürs Einsortieren."""

    _save_text = tr("Speichern")

    def __init__(self, root: str, profile: str, pattern: str, parent=None, inbox: str = store.INBOX, target: str = "",
                 names: bool = False):
        super().__init__(parent)
        self.setWindowTitle(tr("Archiv einstellen"))
        self._root = root
        # Von Hand geändert: Das Erkannte überschreibt es nicht mehr
        self._order_touched = self._inbox_touched = False
        self._stop = threading.Event()
        self._found = role(QLabel(wordWrap=True), "muted")
        self._found.hide()
        folder = QLineEdit(root, readOnly=True)
        folder.setToolTip(root)
        self._profile = QComboBox()
        self._profile.addItem(tr("DIP-Standard: eigenes Ordnermuster, Namen bleiben"), "dip")
        self._profile.addItem(_profile_text("revisor", ""), "revisor")
        self._profile.setCurrentIndex(self._profile.findData(profile))
        self._template = QComboBox()
        self._template.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._template.addItem(tr("Eigenes Muster"), "")
        for name, template in TEMPLATES.items():
            self._template.addItem(name, template)
        self._pattern = QLineEdit(batch.localize(pattern))
        self._example = role(QLabel(wordWrap=True), "muted")
        self._error = _ErrorLabel()
        form = _form()
        form.addRow(tr("Ordner"), folder)
        form.addRow(tr("Profil"), self._profile)
        form.addRow(tr("Vorlage"), self._template)
        form.addRow(tr("Ordnermuster"), self._pattern)
        self._inbox = QLineEdit(inbox)
        self._inbox.setToolTip(tr("Ordner im Archiv, in dem Neues auf das Einsortieren wartet"))
        self._target = QLineEdit(target, placeholderText=tr("das Archiv selbst"))
        self._target.setToolTip(tr("Ordner im Archiv, unter dem das Muster beginnt"))
        self._names = QCheckBox(tr("Dateinamen prüfen"), checked=names)
        self._names.setToolTip(tr("Erwartet JJJJ-MM-TT-HHmmss. Zähler und Originalname dürfen dahinter stehen, zum "
                                  "Beispiel 2024-05-17-143000_IMG_0332.jpg."))
        self._names_wanted = names
        self._names.toggled.connect(self._names_toggled)
        form.addRow("", self._names)
        form.addRow(tr("Inbox-Ordner"), self._inbox)
        form.addRow(tr("Zielordner"), self._target)
        buttons = _button_box()
        buttons.addButton(tr("Abbrechen"), QDialogButtonBox.ButtonRole.RejectRole)
        self._buttons = buttons
        self._ok = buttons.addButton(self._save_text, QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout = _layout(self)
        layout.addLayout(form)
        layout.addWidget(self._found)
        layout.addWidget(self._example)
        layout.addWidget(self._error)
        layout.addWidget(buttons)
        self.setMinimumWidth(560)
        self._profile.currentIndexChanged.connect(self._update)
        for field in (self._pattern, self._inbox, self._target):
            field.textChanged.connect(self._update)
        self._pattern.textEdited.connect(self._touch_order)
        self._inbox.textEdited.connect(self._touch_inbox)
        self._template.activated.connect(self._use_template)
        self._template.activated.connect(self._touch_order)
        self._profile.activated.connect(self._touch_order)
        self._update()

    def _touch_order(self, *_) -> None:
        self._order_touched = True

    def _touch_inbox(self, *_) -> None:
        self._inbox_touched = True

    def detect(self, tasks: Tasks) -> None:
        """Ordnung und Inbox im Hintergrund erkennen und eintragen."""
        self._found.setText(tr("Ordnung wird erkannt …"))
        self._found.show()

        def done(found: detect.Suggestion | None) -> None:
            if self._stop.is_set() or found is None:
                return
            if not found.pattern:
                self._found.setText(tr("Keine eindeutige Ordnung erkannt. Wähle sie selbst.") if found.files else
                                    tr("Hier liegen noch keine Fotos oder Videos. Wähle die Ordnung selbst."))
            else:
                self._found.setText(tr("Ordnung erkannt: {share} % der geprüften Dateien passen.",
                                       share=int(found.share * 100)))
            if not self._inbox_touched:
                self._inbox.setText(found.inbox)
            if self._order_touched:
                self._found.hide()
            elif found.pattern:
                self._profile.setCurrentIndex(self._profile.findData(found.profile))
                if found.profile == "dip":
                    self._pattern.setText(batch.localize(found.pattern))

        def failed(error: Exception) -> None:
            if not self._stop.is_set():
                self._found.setText(tr("Ordnung nicht erkannt: {error}", error=str(error)))

        tasks.run(lambda: detect.suggest(self._root, self._stop.is_set), done, failed)

    def done(self, result: int) -> None:
        self._stop.set()
        super().done(result)

    def order(self) -> tuple[str, str]:
        """(Profil, Muster)"""
        return self._profile.currentData(), self._pattern.text().strip()

    def names(self) -> bool:
        """Dateinamen prüfen? Beim Profil Revisor gehört das immer dazu."""
        return self._names_wanted

    def _names_toggled(self, checked: bool) -> None:
        if self._profile.currentData() == "dip":
            self._names_wanted = checked
            self._update()

    def sorting(self) -> tuple[str, str]:
        """(Inbox, Zielordner)"""
        return store.check_sorting(self._inbox.text(), self._target.text())

    def _use_template(self, index: int) -> None:
        if pattern := self._template.itemData(index):
            self._pattern.setText(pattern)

    def _update(self) -> None:
        profile, pattern = self.order()
        self._template.setCurrentIndex(max(0, self._template.findData(pattern)))
        self._template.setEnabled(profile == "dip")
        self._pattern.setEnabled(profile == "dip")
        self._names.setEnabled(profile == "dip")
        self._names.setChecked(self._names_wanted or profile == "revisor")
        self._error.clear()
        self._ok.setEnabled(True)
        example = "Fuji/2024/05/17/2024-05-17-143000.jpg"
        try:
            if profile == "dip":
                rules.folder_rule(pattern)
                example = organize.folder(pattern, _EXAMPLE) + (
                    "/2024-05-17-143000_DSCF0001.jpg" if self._names_wanted else "/DSCF0001.jpg")
            _, target = self.sorting()
            self._example.setText(tr("Beispiel: {path}", path=(target + "/" if target else "") + example))
        except ValueError as error:
            self._example.clear()
            self._error.setText(str(error))
            self._ok.setEnabled(False)


class AddDialog(OrderDialog):
    """Ordner zur Bibliothek hinzufügen und dabei fragen, ob er das Archiv ist."""

    _save_text = tr("Als Archiv hinzufügen")

    def __init__(self, root: str, pattern: str, parent=None):
        super().__init__(root, "dip", pattern, parent)
        self.setWindowTitle(tr("Ordner hinzufügen"))
        self.archive = True
        title = role(QLabel(tr("Ist das dein Archiv?")), "title")
        text = QLabel(tr("Ein Archiv hat eine feste Ordnung. Die App prüft, ob alles richtig liegt, und sortiert Neues "
                         "ein. Beim Hinzufügen bleiben deine Dateien, wo sie sind."), wordWrap=True)
        self.layout().insertWidget(0, title)
        self.layout().insertWidget(1, text)
        self._only = self._buttons.addButton(tr("Nur Bibliothek"), QDialogButtonBox.ButtonRole.ActionRole)
        self._only.clicked.connect(self._library_only)

    def _library_only(self) -> None:
        self.archive = False
        self.accept()


def configure(catalog: Catalog, entry: store.Archive, parent) -> bool:
    """Archiv einstellen; liefert, ob sich etwas geändert hat."""
    before, names = store.sorting(catalog, entry.id), store.names_checked(catalog, entry.id)
    dialog = OrderDialog(entry.root, entry.profile, entry.pattern, parent, *before, names=names)
    if not dialog.exec():
        return False
    order, sorting = dialog.order(), dialog.sorting()
    if order != (entry.profile, batch.localize(entry.pattern)):
        store.change(catalog, entry.id, *order)
    elif sorting == before and dialog.names() == names:
        return False
    store.set_sorting(catalog, entry.id, *sorting)
    store.check_names(catalog, entry.id, dialog.names())
    return True


def ask_order(catalog: Catalog, settings: QSettings, tasks: Tasks, folder: str, parent) -> OrderDialog | None:
    """Vor dem Registrieren nach der Ordnung fragen. Ein schon registriertes Archiv bringt seine mit."""
    known = next((a for a in store.archives(catalog) if a.root == os.path.realpath(folder)), None)
    if known:
        dialog = OrderDialog(folder, known.profile, known.pattern, parent, *store.sorting(catalog, known.id),
                             names=store.names_checked(catalog, known.id))
    else:
        dialog = OrderDialog(folder, "dip", str(settings.value("organize/pattern", DEFAULT) or DEFAULT), parent)
        dialog.detect(tasks)
    return dialog if dialog.exec() else None


def ask_forget(root: str, parent) -> bool:
    box = QMessageBox(QMessageBox.Icon.Question, tr("Archiv entfernen"),
                      tr("„{name}“ nicht mehr als Archiv führen?", name=os.path.basename(root)), parent=parent)
    box.setInformativeText(tr("Prüfläufe, Prüfsummen, Baseline und die Einstellungen des Archivs samt „So lassen“ werden aus dem Katalog "
                              "gelöscht. Workflows, die in dieses Archiv einsortieren, brauchen danach ein neues "
                              "Ziel. Das lässt sich nicht zurücknehmen. Deine Fotos und Videos bleiben unverändert."))
    cancel = box.addButton(tr("Abbrechen"), QMessageBox.ButtonRole.RejectRole)
    remove = box.addButton(tr("Entfernen"), QMessageBox.ButtonRole.DestructiveRole)
    box.setDefaultButton(cancel)
    box.exec()
    return box.clickedButton() is remove


class ArchiveDialog(QDialog):
    def __init__(self, catalog: Catalog, settings: QSettings, tasks: Tasks, keep_apart: list[str], parent=None,
                 probe: registry.Probe | None = None, sort=None, archive_id: int | None = None):
        super().__init__(parent)
        self.setWindowTitle(tr("Archiv prüfen"))
        self._catalog, self._settings, self._tasks = catalog, settings, tasks
        self._keep_apart, self._probe = keep_apart, probe
        self._running = False
        self._busy = False
        self._cancel = False
        self._progress: tuple[str, int, int] = ("", 0, 0)
        self._shown: report.Report | None = None
        self._request = 0  # zählt Berichtsanfragen; ältere Ergebnisse verfallen

        self._archives = QComboBox()
        self._archives.currentIndexChanged.connect(lambda _: self._show_archive())
        self._order = QPushButton(tr("Einstellen …"))
        self._order.clicked.connect(self._change_order)
        self._remove = QPushButton(tr("Entfernen …"))
        self._remove.setToolTip(tr("Nicht mehr als Archiv führen. Die Dateien bleiben, wo sie sind."))
        self._remove.clicked.connect(self._forget)
        self._register = register = QPushButton(tr("Ordner registrieren …"))
        register.clicked.connect(self._choose)
        top = QHBoxLayout()
        top.setSpacing(GAP)
        top.addWidget(self._archives, 1)
        top.addWidget(self._order)
        top.addWidget(self._remove)
        top.addWidget(register)
        self._state = QLabel(wordWrap=True)
        self._state.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self._error = _ErrorLabel()

        self._runs = QListWidget()
        self._runs.currentItemChanged.connect(lambda item, _: self._show_run(item))
        self._view = QTextBrowser()
        self._view.setOpenLinks(False)
        split = QSplitter()
        split.addWidget(self._runs)
        split.addWidget(self._view)
        split.setStretchFactor(1, 1)
        split.setSizes([300, 600])
        self._runs.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        self._hashes = QPushButton(tr("Mit Prüfsummen prüfen"))
        self._hashes.setToolTip(tr("Liest jede Datei ganz und bildet SHA-256. Dauert bei großen Archiven lange."))
        self._hashes.clicked.connect(lambda: self._check(True))
        self._confirm = QPushButton(tr("Als Baseline bestätigen"))
        self._confirm.clicked.connect(self._confirm_run)
        self._save = QPushButton(tr("Bericht sichern …"))
        self._save.clicked.connect(self._save_report)
        self._findings = QPushButton(tr("Befunde …"))
        self._findings.setToolTip(tr("Befunde nach Ordner ansehen und auswählen, was so bleiben soll"))
        self._findings.clicked.connect(self._show_findings)
        self._sort = QPushButton(tr("Einsortieren …"))
        self._sort.clicked.connect(lambda: sort(self._current().id))
        self._sort.setVisible(sort is not None)
        self._status = QLabel()
        role(self._status, "muted")
        buttons = _button_box()
        self._close = buttons.addButton(tr("Schließen"), QDialogButtonBox.ButtonRole.RejectRole)
        self._run = buttons.addButton(tr("Prüfen"), QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.accepted.connect(lambda: self._check(False))
        buttons.rejected.connect(self.reject)
        bottom = QHBoxLayout()
        bottom.setSpacing(GAP)
        for widget in (self._findings, self._hashes, self._confirm, self._save, self._sort):
            bottom.addWidget(widget)
        bottom.addStretch(1)
        bottom.addWidget(buttons)

        layout = _layout(self)
        layout.addLayout(top)
        layout.addWidget(self._state)
        layout.addWidget(self._error)
        layout.addWidget(split, 1)
        layout.addWidget(self._status)
        layout.addLayout(bottom)
        self.setMinimumWidth(880)
        self.resize(1000, 680)
        self._timer = QTimer(self, interval=200, timeout=self._tick)
        self._load_archives(archive_id)

    # --- Archive -----------------------------------------------------------------------------------------------------

    def _current(self) -> store.Archive | None:
        return self._archives.currentData()

    def _load_archives(self, select: int | None = None) -> None:
        self._archives.blockSignals(True)
        self._archives.clear()
        for entry in store.archives(self._catalog):
            self._archives.addItem(entry.root, entry)
            if entry.id == select:
                self._archives.setCurrentIndex(self._archives.count() - 1)
        self._archives.blockSignals(False)
        self._archives.setVisible(self._archives.count() > 0)
        self._show_archive()

    def _show_archive(self) -> None:
        entry = self._current()
        self._error.clear()
        if entry is None:
            self._state.setText(tr("Noch kein Archiv registriert. Wähle den Ordner, in dem deine Fotos und Videos "
                                   "geordnet liegen, und danach seine Ordnung. Die Prüfung liest nur, sie ändert "
                                   "nichts im Archiv."))
            self._state.show()
        else:
            text = tr("Profil: {profile}", profile=_profile_text(entry.profile, entry.pattern))
            if entry.profile == "dip" and store.names_checked(self._catalog, entry.id):
                text += " · " + tr("Dateinamen werden geprüft")
            self._state.setText(text)
        self._load_runs()
        self._update_buttons()

    def _choose(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, tr("Ordner als Archiv registrieren"))
        if not folder:
            return
        if dialog := ask_order(self._catalog, self._settings, self._tasks, folder, self):
            self.register(folder, *dialog.order(), dialog.sorting(), dialog.names())

    def register(self, folder: str, profile: str | None = None, pattern: str | None = None,
                 sorting: tuple[str, str] | None = None, names: bool | None = None) -> None:
        """Ohne Profil und Muster behält ein schon registriertes Archiv seine Ordnung."""
        self._error.clear()

        def done(found) -> None:
            status, volume, inode = found
            if not status.ok:
                self._error.setText(tr("Nicht registriert. {problems}", problems=status.problems()))
                return
            entry = store.register(self._catalog, status.root, volume, inode, profile, pattern)
            if sorting:
                store.set_sorting(self._catalog, entry.id, *sorting)
            if names is not None:
                store.check_names(self._catalog, entry.id, names)
            self._load_archives(entry.id)

        self._tasks.run(lambda: registry.identify(folder, self._keep_apart, self._probe), done,
                        lambda error: self._error.setText(str(error)))

    def _change_order(self) -> None:
        entry = self._current()
        inbox = store.sorting(self._catalog, entry.id)[0]
        if configure(self._catalog, entry, self):
            self._load_archives(entry.id)
            now = self._current()
            # Dateinamen wertet der Bericht sofort neu aus, Ordnung und Inbox erst ein neuer Lauf
            later = (now.profile, now.pattern, store.sorting(self._catalog, now.id)[0]) != (
                entry.profile, entry.pattern, inbox)
            self._status.setText(tr("Gilt ab dem nächsten Prüflauf") if later else "")

    def _forget(self) -> None:
        entry = self._current()
        if ask_forget(entry.root, self):
            self.forget(entry.id)

    def forget(self, archive_id: int) -> None:
        self._busy = True  # viele Läufe zu löschen dauert, deshalb im Hintergrund
        self._status.setText(tr("Wird entfernt …"))
        self._update_buttons()

        def done(_) -> None:
            self._busy = False
            self._status.setText(tr("Archiv entfernt"))
            self._load_archives()

        def failed(error: Exception) -> None:
            self._busy = False
            self._status.clear()
            self._error.setText(str(error))
            self._update_buttons()

        self._tasks.run(lambda: store.forget(self._catalog, archive_id), done, failed)

    # --- Läufe -------------------------------------------------------------------------------------------------------

    def _load_runs(self) -> None:
        self._runs.clear()
        self._view.clear()
        self._shown = None
        entry = self._current()
        if entry is None:
            return
        base = store.baseline(self._catalog, entry.id)
        for run in store.runs(self._catalog, entry.id):
            marks = [tr("Baseline")] if base and base[0] == run.id else []
            if run.hashed:
                marks.append(tr("Prüfsummen"))
            if not run.complete:
                marks.append(tr("unvollständig"))
            text = tr("{when}\nDateien: {files}", when=when(datetime.fromtimestamp(run.started)),
                      files=run.summary["files"])
            item = QListWidgetItem(text + (" · " + ", ".join(marks) if marks else ""))
            item.setData(Qt.ItemDataRole.UserRole, run)
            self._runs.addItem(item)
        if self._runs.count():
            self._runs.setCurrentRow(0)

    def _show_run(self, item: QListWidgetItem | None) -> None:
        self._shown = None
        self._view.clear()
        self._update_buttons()
        self._request += 1
        if item is None:
            return
        request, run_id = self._request, item.data(Qt.ItemDataRole.UserRole).id

        def work():
            built = report.build(self._catalog, run_id)
            return built, report.render(built, "html", limit=SHOWN)

        def done(result) -> None:
            if request != self._request:  # inzwischen ein anderer Lauf gewählt
                return
            self._shown, page = result
            self._view.setHtml(page)
            self._update_buttons()

        self._tasks.run(work, done, lambda error: self._error.setText(str(error)))

    def _update_buttons(self) -> None:
        idle = not self._running and not self._busy
        ready = idle and self._current() is not None
        self._run.setEnabled(ready)
        self._hashes.setEnabled(ready)
        shown = self._shown
        base = self._current() and store.baseline(self._catalog, self._current().id)
        self._confirm.setEnabled(bool(idle and shown and shown.complete and shown.hashed
                                      and not (base and base[0] == shown.run)))
        self._save.setEnabled(idle and shown is not None)
        self._findings.setEnabled(bool(idle and shown and (shown.findings or shown.kept)))
        self._sort.setEnabled(ready)
        self._archives.setEnabled(idle)
        self._register.setEnabled(idle)
        for button in (self._order, self._remove):
            button.setEnabled(ready)
        self._close.setText(tr("Abbrechen") if self._running else tr("Schließen"))

    def _check(self, hashes: bool) -> None:
        entry = self._current()
        if entry is None or self._running:
            return
        self._running, self._cancel = True, False
        self._error.clear()
        self._progress = ("scan", 0, 0)
        self._timer.start()
        self._update_buttons()

        def progress(phase: str, done: int, total: int) -> None:
            self._progress = (phase, done, total)

        def finished(run_id) -> None:
            self._stop()
            if run_id is None:
                self._status.setText(tr("Abgebrochen"))
            else:
                self._status.setText(tr("Prüflauf gespeichert"))
            self._load_runs()

        def failed(error: Exception) -> None:
            self._stop()
            self._status.clear()
            self._error.setText(str(error))

        self._tasks.run(lambda: checks.run(self._catalog, entry.id, self._keep_apart, hashes, progress,
                                           lambda: self._cancel, self._probe), finished, failed)

    def _stop(self) -> None:
        self._timer.stop()
        self._running = False
        self._update_buttons()

    def _tick(self) -> None:
        phase, done, total = self._progress
        self._status.setText(tr("Prüfsummen: {done} von {total}", done=done, total=total) if phase == "hash" else
                             tr("Bestand wird eingelesen …"))

    def _confirm_run(self) -> None:
        if self._shown is None:
            return
        try:
            store.confirm(self._catalog, self._shown.run)
        except ValueError as error:
            self._error.setText(str(error))
            return
        row = self._runs.currentRow()
        self._load_runs()
        self._runs.setCurrentRow(row)

    def _show_findings(self) -> None:
        dialog = FindingsDialog(self._catalog, self._current().id, self._shown, self._tasks, self)
        dialog.exec()
        if dialog.changed:
            self._show_run(self._runs.currentItem())

    def _save_report(self) -> None:
        if self._shown is None:
            return
        names = {"html": tr("HTML-Bericht (*.html)"), "markdown": tr("Markdown (*.md)"), "text": tr("Text (*.txt)"),
                 "csv": tr("Tabelle (*.csv)"), "json": tr("JSON (*.json)")}
        start = self._settings.value("archive/report_folder", "") or os.path.expanduser("~/Documents")
        name = os.path.join(start, f"{tr('Prüfbericht')} {datetime.fromtimestamp(self._shown.started):%Y-%m-%d}.html")
        path, chosen = QFileDialog.getSaveFileName(self, tr("Bericht sichern"), name, ";;".join(names.values()))
        if not path:
            return
        kind = next((k for k, s in report.SUFFIX.items() if path.lower().endswith(s)),
                    next((k for k, v in names.items() if v == chosen), "html"))
        if not path.lower().endswith(report.SUFFIX[kind]):
            path += report.SUFFIX[kind]
        try:
            with open(path, "w", encoding="utf-8") as out:
                out.write(report.render(self._shown, kind))
        except OSError as error:
            self._error.setText(str(error))
            return
        self._settings.setValue("archive/report_folder", os.path.dirname(path))
        self._status.setText(tr("Bericht gesichert"))

    def reject(self) -> None:
        if self._running:  # erst abbrechen; das Fenster schließt, wenn der Lauf steht
            self._cancel = True
            self._status.setText(tr("Wird abgebrochen …"))
            QTimer.singleShot(0, self._close_when_stopped)
            return
        super().reject()

    def _close_when_stopped(self) -> None:
        if self._running:
            QTimer.singleShot(100, self._close_when_stopped)
        else:
            super().reject()
