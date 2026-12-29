"""Fenster „Zeit und Ort prüfen“: Hinweise je Kamera und Tag, Zeit korrigieren, Ort übernehmen (Phase 5).

Korrekturen gehen in den Katalog, in Dateien nur auf ausdrücklichen Wunsch (PLAN.md, E4). Die Arbeit steckt in
`timing/` und läuft im Hintergrund.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QSettings, Qt, QTimer
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QCompleter, QDialog, QDialogButtonBox,
                               QFormLayout, QHBoxLayout, QLabel, QMessageBox, QPushButton, QSpinBox, QTreeWidget,
                               QTreeWidgetItem)

from .. import assets, redate
from ..catalog import Catalog
from ..i18n import tr
from ..timing import facts, zones
from ..timing.hints import Result, Settings, check
from .common import Tasks
from .dialogs import _ErrorLabel, _button_box, _layout
from .theme import GAP
from .widgets import natural_scrolling, role

_GEOCODERS: dict[Path, object] = {}


def _zone_lookup(model_dir: Path | None) -> Callable | None:
    """Zeitzone am Ort aus den Ortsdaten; None, solange sie nicht geladen sind."""
    if model_dir is None or not assets.available(model_dir, "geo"):
        return None
    if model_dir not in _GEOCODERS:
        from ..geo import Geocoder
        _GEOCODERS[model_dir] = Geocoder(model_dir / "cities500.zip", model_dir / "admin1CodesASCII.txt")
    return _GEOCODERS[model_dir].zone


def kind_label(kind: str) -> str:
    return {"shift": tr("Uhr versetzt"), "zone": tr("Falsche Zeitzone"), "clock": tr("Uhr weicht von GPS ab"),
            "night": tr("Nachts aufgenommen"), "missing": tr("Ohne Ort")}[kind]


def explain(series) -> str:
    camera = (tr("Kamera ohne Angabe, gelesen als {offset}", offset=series.offset) if series.assumed else
              tr("Kamera {offset}", offset=series.offset))
    match series.kind:
        case "zone":
            text = tr("{camera}, in {country} gilt {expected}", camera=camera,
                      country=series.place.country_name, expected=series.expected)
        case "shift":
            text = tr("Passt um {hours} Std. versetzt zu {devices}", hours=f"{series.hours:+g}",
                      devices=series.lender)
        case "clock":
            text = tr("{hours} Std. gegen die GPS-Zeit", hours=f"{series.hours:+g}")
        case "night":
            text = tr("Ortszeit im Nachtfenster")
        case _:
            text = tr("Kein Ort, auch nicht von einem anderen Gerät")
    if series.kind == "zone" and series.source in ("cluster", "device"):
        text += " · " + tr("Ort von {device}", device=series.lender)
    elif series.kind == "zone" and series.source == "pair":
        text += " · " + tr("Ort von der Datei derselben Aufnahme")
    return text


class TimeDialog(QDialog):
    def __init__(self, paths: list[str], catalog: Catalog, tasks: Tasks, settings: QSettings,
                 model_dir: Path | None = None, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr("Zeit und Ort prüfen"))
        self._paths, self._catalog, self._tasks, self._settings = paths, catalog, tasks, settings
        self._model_dir = model_dir
        self._result: Result | None = None
        self._captures: dict = {}
        self._request = 0
        self._running = False
        self._cancel = False
        self._progress = (0, 0)
        self.changed = False  # Katalog oder Dateien geändert: Das Hauptfenster lädt neu

        self._zone = QComboBox(editable=True)
        self._zone.addItems(zones.names())
        self._zone.setCurrentText(str(settings.value("timing/home_zone", "") or zones.system_zone()))
        self._zone.completer().setFilterMode(Qt.MatchFlag.MatchContains)
        self._zone.completer().setCompletionMode(QCompleter.CompletionMode.PopupCompletion)
        self._night_start = QSpinBox(minimum=0, maximum=23, suffix=tr(" Uhr"),
                                     value=int(settings.value("timing/night_start", 0)))
        self._night_end = QSpinBox(minimum=0, maximum=23, suffix=tr(" Uhr"),
                                   value=int(settings.value("timing/night_end", 5)))
        self._gap = QSpinBox(minimum=15, maximum=720, singleStep=15, suffix=tr(" Min."),
                             value=int(settings.value("timing/gap", 120)))
        self._gap.setToolTip(tr("So lange Pause, und die nächste Aufnahme beginnt eine neue Zeitgruppe."))
        self._check = QPushButton(tr("Prüfen"))
        self._check.clicked.connect(self.run_check)
        night = QHBoxLayout()
        night.setSpacing(GAP)
        for widget in (self._night_start, QLabel(tr("bis")), self._night_end):
            night.addWidget(widget)
        night.addStretch(1)
        zone_row = QHBoxLayout()
        zone_row.setSpacing(GAP)
        zone_row.addWidget(self._zone, 1)
        zone_row.addWidget(self._check)
        form = QFormLayout()
        form.setSpacing(GAP)
        form.addRow(tr("Heimatzeitzone"), zone_row)
        form.addRow(tr("Nachtfenster"), night)
        gap = QHBoxLayout()
        gap.setSpacing(GAP)
        gap.addWidget(self._gap)
        gap.addStretch(1)
        form.addRow(tr("Neue Zeitgruppe nach"), gap)
        self._note = QLabel(wordWrap=True)
        role(self._note, "muted")

        self._rows = QTreeWidget()
        self._rows.setHeaderLabels([tr("Hinweis"), tr("Kamera"), tr("Tag"), tr("Dateien"), tr("Erklärung")])
        self._rows.setRootIsDecorated(False)
        self._rows.setUniformRowHeights(True)
        self._rows.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self._rows.itemSelectionChanged.connect(self._update_buttons)
        natural_scrolling(self._rows)
        self._example = QLabel(wordWrap=True)
        self._write = QCheckBox(tr("Auch in die Dateien schreiben (JPEG und TIFF)"))
        self._write.setToolTip(tr("Ersetzt das Aufnahmedatum in der Datei. Andere Dateien werden nur im Katalog "
                                  "korrigiert."))
        self._error = _ErrorLabel()
        self._status = QLabel()
        role(self._status, "muted")

        self._undo = QPushButton(tr("Korrekturen zurücknehmen"))
        self._undo.clicked.connect(self.undo)
        self._place = QPushButton(tr("Ort übernehmen"))
        self._place.setToolTip(tr("Dateien ohne eigenen Ort bekommen den Ort des anderen Geräts zur selben Zeit."))
        self._place.clicked.connect(self.take_places)
        buttons = _button_box()
        self._close = buttons.addButton(tr("Schließen"), QDialogButtonBox.ButtonRole.RejectRole)
        self._fix = buttons.addButton(tr("Zeit korrigieren"), QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.accepted.connect(self.correct)
        buttons.rejected.connect(self.reject)
        bottom = QHBoxLayout()
        bottom.setSpacing(GAP)
        bottom.addWidget(self._undo)
        bottom.addWidget(self._place)
        bottom.addWidget(self._status, 1)
        bottom.addWidget(buttons)

        layout = _layout(self)
        layout.addLayout(form)
        layout.addWidget(self._note)
        layout.addWidget(self._error)
        layout.addWidget(self._rows, 1)
        layout.addWidget(self._example)
        layout.addWidget(self._write)
        layout.addLayout(bottom)
        self.setMinimumWidth(900)
        self.resize(1040, 660)
        self._timer = QTimer(self, interval=200, timeout=self._tick)
        self._update_buttons()
        QTimer.singleShot(0, self.run_check)

    # --- Prüfen ------------------------------------------------------------------------------------------------------

    def _settings_now(self) -> Settings:
        return Settings(self._zone.currentText().strip(), self._night_start.value(), self._night_end.value(),
                        self._gap.value())

    def run_check(self) -> None:
        if self._running:
            return
        settings = self._settings_now()
        if not zones.valid(settings.home_zone):
            self._error.setText(tr("Bitte eine Zeitzone wie Europe/Berlin wählen."))
            return
        for key, value in (("home_zone", settings.home_zone), ("night_start", settings.night_start),
                           ("night_end", settings.night_end), ("gap", settings.cluster_gap)):
            self._settings.setValue(f"timing/{key}", value)
        self._error.clear()
        self._start()
        self._request += 1
        request = self._request

        def work():
            found = facts.captures(self._catalog, self._paths, lambda n, t: setattr(self, "_progress", (n, t)),
                                   lambda: self._cancel)
            if found is None:
                return None
            lookup = _zone_lookup(self._model_dir)
            return found, check(found, settings, lookup or (lambda lat, lon: None)), lookup is not None

        def done(outcome) -> None:
            self._stop()
            if request == self._request and outcome is not None:
                self._show(*outcome)

        self._tasks.run(work, done, self._failed)

    def _show(self, captures, result: Result, places: bool) -> None:
        self._result = result
        self._captures = {c.path: c for c in captures}
        self._rows.clear()
        for series in result.series:
            item = QTreeWidgetItem([kind_label(series.kind), series.camera or tr("Unbekannte Kamera"), series.day,
                                    tr("{count} von {total}", count=series.count, total=series.total),
                                    explain(series)])
            item.setData(0, Qt.ItemDataRole.UserRole, series)
            item.setToolTip(4, explain(series))
            self._rows.addTopLevelItem(item)
        for column in range(4):
            self._rows.resizeColumnToContents(column)
        note = tr("{n} Fotos und Videos mit Aufnahmedatum geprüft.", n=len(captures))
        if not places:
            note += " " + tr("Ohne Ortsdaten lässt sich die Zeitzone am Ort nicht prüfen. Du lädst sie im Menü "
                             "Datei unter „KI-Modelle und Ortsdaten …“.")
        if not result.series:
            note += " " + tr("Keine Auffälligkeiten.")
        self._note.setText(note)
        self._update_buttons()

    # --- Auswahl -----------------------------------------------------------------------------------------------------

    def _selected_paths(self) -> set[str]:
        return {path for item in self._rows.selectedItems() for path in item.data(0, Qt.ItemDataRole.UserRole).paths}

    def _corrections(self) -> dict:
        if not self._result:
            return {}
        return {path: value for path in self._selected_paths()
                if (value := self._result.corrections.get(path)) and path in self._captures
                and (value[0] != self._captures[path].local or value[1] != self._captures[path].offset)}

    def _borrowed(self) -> dict:
        if not self._result:
            return {}
        return {path: point for path in self._selected_paths()
                if (point := self._result.borrowed.get(path)) and not self._captures[path].point}

    def _update_buttons(self) -> None:
        idle = not self._running
        corrections = self._corrections()
        self._fix.setEnabled(idle and bool(corrections))
        self._fix.setText(tr("{n} Zeiten korrigieren", n=len(corrections)) if corrections else tr("Zeit korrigieren"))
        self._place.setEnabled(idle and bool(self._borrowed()))
        self._undo.setEnabled(idle and bool(self._catalog.retimed(self._paths)))
        self._check.setEnabled(idle)
        self._write.setEnabled(idle and any(redate.correctable(p) for p in corrections))
        self._close.setText(tr("Abbrechen") if self._running else tr("Schließen"))
        if corrections:
            path, (local, offset) = min(corrections.items())
            before = self._captures[path]
            self._example.setText(tr("Beispiel {name}: {before} → {after}", name=Path(path).name,
                                     before=f"{before.local:%d.%m.%Y %H:%M:%S}" +
                                     (f" ({before.offset})" if before.offset else ""),
                                     after=f"{local:%d.%m.%Y %H:%M:%S} ({offset})"))
        else:
            self._example.setText(tr("Wähle eine Zeile mit falscher Zeitzone, um die Zeit zu korrigieren."))

    # --- Ändern ------------------------------------------------------------------------------------------------------

    def correct(self) -> None:
        corrections = self._corrections()
        if not corrections or self._running:
            return
        write = self._write.isChecked() and self._write.isEnabled()
        files = sum(redate.correctable(p) for p in corrections)
        if write and QMessageBox.question(
                self, tr("Zeit korrigieren"),
                tr("In {n} Dateien das Aufnahmedatum ersetzen? „Korrekturen zurücknehmen“ schreibt es wieder zurück.",
                   n=files)) != QMessageBox.StandardButton.Yes:
            return
        self._start()

        def done(applied: facts.Applied) -> None:
            self._stop()
            self.changed = True
            self._report(tr("{n} Zeiten korrigiert", n=len(applied.changed)), applied)
            self.run_check()

        self._tasks.run(lambda: facts.apply(self._catalog, corrections, write), done, self._failed)

    def undo(self) -> None:
        if self._running:
            return
        self._start()

        def done(applied: facts.Applied) -> None:
            self._stop()
            self.changed = True
            self._report(tr("{n} Korrekturen zurückgenommen", n=len(applied.changed)), applied)
            self.run_check()

        self._tasks.run(lambda: facts.undo(self._catalog, self._paths), done, self._failed)

    def take_places(self) -> None:
        borrowed = self._borrowed()
        by_point: dict = {}
        for path, point in borrowed.items():
            by_point.setdefault(point, []).append(path)
        changed = [path for point, paths in by_point.items() for path in self._catalog.set_location(paths, *point)]
        self.changed = self.changed or bool(changed)
        self._status.setText(tr("{n} Orte übernommen", n=len(changed)))
        self.run_check()

    def _report(self, text: str, applied: facts.Applied) -> None:
        if applied.written:
            text += " · " + tr("{n} Dateien geändert", n=len(applied.written))
        self._status.setText(text)
        if applied.errors:
            self._error.setText("\n".join(f"{Path(p).name}: {e}" for p, e in applied.errors[:10]))

    # --- Ablauf ------------------------------------------------------------------------------------------------------

    def _failed(self, error: Exception) -> None:
        self._stop()
        self._error.setText(str(error.args[0] if error.args else error))

    def _start(self) -> None:
        self._running, self._cancel = True, False
        self._progress = (0, 0)
        self._timer.start()
        self._update_buttons()

    def _stop(self) -> None:
        self._timer.stop()
        self._running = False
        self._update_buttons()

    def _tick(self) -> None:
        done, total = self._progress
        self._status.setText(tr("Aufnahmedaten werden gelesen: {n} von {total}", n=done, total=total) if total else
                             tr("Aufnahmedaten werden gelesen …"))

    def reject(self) -> None:
        if self._running:
            self._cancel = True
            QTimer.singleShot(100, self.reject)
            return
        super().reject()
