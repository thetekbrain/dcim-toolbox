"""Fenster „Daten übernehmen“: Katalog von DIP Revisor, Daten von Revisor (Phase 7, PLAN.md E7).

Beides wird nur gelesen. Den Katalog übernimmt danach „Katalog zurückspielen“ mit seiner Vorschau; dieses Fenster
packt ihn nur. Die Arbeit steckt in `migration/` und läuft im Hintergrund.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QHBoxLayout, QLabel, QPushButton

from .. import backup
from ..catalog import Catalog
from ..i18n import tr
from ..migration import dip, revisor
from .common import Tasks
from .dialogs import _ErrorLabel, _button_box, _fit, _layout
from .theme import GAP
from .widgets import role


class TakeoverDialog(QDialog):
    def __init__(self, catalog: Catalog, tasks: Tasks, settings: QSettings, parent=None, *,
                 dip_folder: str = "", home: Path | None = None, revisor_home: Path | None = None,
                 desktop: Path | None = None):
        """„dip_folder“: Katalogordner aus den Einstellungen von DIP Revisor, falls bekannt."""
        super().__init__(parent)
        self.setWindowTitle(tr("Daten übernehmen"))
        self._catalog, self._tasks, self._settings = catalog, tasks, settings
        self._revisor_paths = (revisor_home, desktop)
        self._work = tempfile.TemporaryDirectory(dir=catalog.path.parent, prefix="uebernahme-",
                                                 ignore_cleanup_errors=True)
        self.package: Path | None = None  # zum Zurückspielen, wenn der Katalog übernommen werden soll
        self._plan: revisor.Plan | None = None

        hint = QLabel(tr("Beende DIP Revisor und Revisor vorher. Ihre Daten bleiben unverändert liegen. Übernimm "
                         "zuerst den Katalog und dann die Daten von Revisor: Der Katalog ersetzt alles."),
                      wordWrap=True)
        role(hint, "muted")
        dip_title = QLabel(dip.NAME)
        role(dip_title, "section")
        self._dip_text = QLabel(tr("Katalog wird gelesen …"), wordWrap=True)
        self._dip_button = QPushButton(tr("Katalog übernehmen …"), enabled=False)
        self._dip_button.clicked.connect(self._take_catalog)
        revisor_title = QLabel(tr("Revisor"))
        role(revisor_title, "section")
        self._revisor_text = QLabel(tr("Revisor-Daten werden gelesen …"), wordWrap=True)
        self._revisor_button = QPushButton(tr("Revisor-Daten übernehmen"), enabled=False)
        self._revisor_button.clicked.connect(self._take_revisor)
        self._error = _ErrorLabel()
        buttons = _button_box()
        self._close = buttons.addButton(tr("Schließen"), QDialogButtonBox.ButtonRole.RejectRole)
        buttons.rejected.connect(self.reject)

        layout = _layout(self)
        layout.addWidget(hint)
        for title, text, button in ((dip_title, self._dip_text, self._dip_button),
                                    (revisor_title, self._revisor_text, self._revisor_button)):
            button.setAutoDefault(False)  # kein Hauptknopf: beides sind eigene Schritte
            layout.addWidget(title)
            layout.addWidget(text)
            row = QHBoxLayout()
            row.setSpacing(GAP)
            row.addStretch(1)
            row.addWidget(button)
            layout.addLayout(row)
        layout.addWidget(self._error)
        layout.addStretch(1)
        layout.addWidget(buttons)
        self.setMinimumWidth(720)

        source = dip.find(dip_folder, home)
        if source:
            target = Path(self._work.name) / f"{dip.NAME}{backup.SUFFIX}"
            self._tasks.run(lambda: dip.package(source, target), lambda summary: self._dip_read(target, source,
                                                                                                  summary),
                            self._dip_failed)
        else:
            self._dip_text.setText(tr("Kein Katalog von DIP Revisor gefunden."))
        self._tasks.run(lambda: revisor.read(*self._revisor_paths), self._revisor_read, self._revisor_failed)

    # --- DIP Revisor -----------------------------------------------------

    def _dip_read(self, target: Path, source: dip.Source, summary) -> None:
        self._target = target
        self._dip_text.setText(tr("{path}\nDateien: {files}, Personen: {persons}, Alben: {albums}. Ersetzt den Katalog "
                                  "dieser App; der bisherige wird vorher gesichert.", path=str(source.catalog.parent),
                                  files=summary.files, persons=summary.persons, albums=summary.albums))
        self._dip_button.setEnabled(True)
        _fit(self)

    def _dip_failed(self, error: Exception) -> None:
        self._dip_text.setText(tr("Kein Katalog von DIP Revisor gefunden."))
        self._error.setText(str(error))

    def _take_catalog(self) -> None:
        self.package = self._target
        self.accept()

    # --- Revisor -----------------------------------------------------------

    def _revisor_read(self, plan: revisor.Plan) -> None:
        self._plan = plan
        if plan.empty:
            self._revisor_text.setText(tr("Keine Daten von Revisor gefunden."))
            return
        lines = []
        if plan.settings:
            lines.append(tr("Zeit und Ort: Heimatzone {zone}, Nacht {start} bis {end} Uhr, Abstand {gap} Minuten",
                            zone=plan.settings.zone, start=plan.settings.night_start, end=plan.settings.night_end,
                            gap=plan.settings.gap))
        if plan.cameras:
            lines.append(tr("{n} Kameras mit ihrem Ordner", n=len(plan.cameras)))
        if plan.makes_only:
            lines.append(tr("Ohne Modell, nicht übernommen: {makes}", makes=", ".join(plan.makes_only)))
        if plan.archive:
            lines.append(tr("Archiv: {path}", path=plan.archive.root))
        if plan.places or plan.unplaced:
            lines.append(tr("{n} Orte von Hand", n=len(plan.places)))
        if plan.unplaced:
            lines.append(tr("{n} Orte gehören zu Dateien, die nicht mehr dort liegen", n=plan.unplaced))
        self._revisor_text.setText("\n".join(lines))
        self._revisor_button.setEnabled(True)
        _fit(self)

    def _revisor_failed(self, error: Exception) -> None:
        self._revisor_text.setText(tr("Keine Daten von Revisor gefunden."))
        self._error.setText(str(error))

    def _take_revisor(self) -> None:
        plan = self._plan
        self._revisor_button.setEnabled(False)
        self._error.clear()
        if plan.settings:
            for key, value in (("home_zone", plan.settings.zone), ("night_start", plan.settings.night_start),
                               ("night_end", plan.settings.night_end), ("gap", plan.settings.gap)):
                self._settings.setValue(f"timing/{key}", value)
        self._tasks.run(lambda: revisor.apply(self._catalog, plan), self._revisor_done, self._revisor_failed)

    def _revisor_done(self, result: revisor.Applied) -> None:
        lines = [tr("Übernommen: {n} Kameras", n=result.cameras), tr("{n} Orte", n=result.places)]
        if result.archive:
            lines.append(tr("das Archiv"))
        text = ", ".join(lines) + "."
        if result.outside:
            text += " " + tr("{n} Orte gehören zu Dateien außerhalb der Bibliothek. Nimm den Archivordner in die "
                             "Bibliothek auf und übernimm noch einmal.", n=result.outside)
        self._revisor_text.setText(text)
        self._revisor_button.setEnabled(True)
        _fit(self)

    def done(self, result: int) -> None:
        if not self.package:
            self._work.cleanup()
        super().done(result)

    def cleanup(self) -> None:
        self._work.cleanup()
