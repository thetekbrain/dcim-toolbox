"""Katalog von DIP Revisor übernehmen, der Entwicklungsfassung, die im Dezember 2026 in DIP Workbench aufging.

Der Katalog wird nur gelesen und als Sicherung im Format dieser App verpackt. Den Rest erledigt „Katalog
zurückspielen“: Vorschau, Ordner umstellen, den bisherigen Katalog vorher sichern, dann ersetzen.
"""

from __future__ import annotations

import json
import shutil
import sqlite3
import tempfile
import zipfile
from contextlib import closing
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path

from .. import backup
from ..catalog import SCHEMA_VERSION
from ..i18n import tr

NAME = "DIP Revisor"
DB = "catalog.db"


@dataclass(frozen=True)
class Source:
    catalog: Path
    settings: Path | None


def data_folder(home: Path | None = None) -> Path:
    return (home or Path.home()) / "Library" / "Application Support" / NAME


def find(catalog_folder: str = "", home: Path | None = None) -> Source | None:
    """Katalog von DIP Revisor suchen. „catalog_folder“ ist der Wert aus deren Einstellungen, falls bekannt."""
    home = home or Path.home()
    data = data_folder(home)
    settings = data / "settings.ini"
    for folder in (Path(catalog_folder) if catalog_folder else None, home / "Pictures" / NAME, data):
        if folder and (folder / DB).is_file():
            return Source(folder / DB, settings if settings.is_file() else None)
    return None


def package(source: Source, target: Path) -> backup.Summary:
    """Katalog von DIP Revisor lesen und als Sicherung nach „target“ schreiben. Liefert, was darin steht."""
    with tempfile.TemporaryDirectory(dir=target.parent, prefix="uebernahme-") as folder:
        raw, copy = Path(folder) / "roh", Path(folder) / DB
        raw.mkdir()
        try:
            # Erst die Dateien kopieren: Schon das Öffnen legt neben einem Katalog Hilfsdateien an.
            for suffix in ("", "-wal"):
                if (part := source.catalog.with_name(DB + suffix)).is_file():
                    shutil.copyfile(part, raw / (DB + suffix))
            with closing(sqlite3.connect(raw / DB)) as old, closing(sqlite3.connect(copy)) as new:
                old.backup(new)
                new.execute("PRAGMA journal_mode=DELETE")
        except sqlite3.Error as error:
            raise backup.BackupError(tr("Der Katalog von {name} lässt sich nicht lesen: {error}",
                                        name=NAME, error=error)) from error
        summary = backup.summarize(copy)
        about = {"format": 1, "schema": SCHEMA_VERSION,  # gleiches Schema; Fehlendes ergänzt das Öffnen
                 "version": NAME, "created": datetime.now().isoformat(" ", "seconds"), "summary": asdict(summary)}
        with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("sicherung.json", json.dumps(about, ensure_ascii=False, indent=2))
            archive.write(copy, DB)
            if source.settings:
                settings = Path(folder) / "settings.ini"
                shutil.copyfile(source.settings, settings)
                archive.write(settings, "settings.ini")
    return summary
