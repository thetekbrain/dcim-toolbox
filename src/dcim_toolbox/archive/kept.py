"""„So lassen“: Dateien und Ordner im Archiv, die bewusst anders liegen oder heißen.

Dort zählen falscher Ordner, Datum und Name nicht als Befund, und weder Einsortieren noch „Dateien organisieren“ noch ein
Workflow verschiebt etwas daraus. Gemerkt wird der Ort: der Pfad relativ zum Archiv. Ein Ordner gilt samt Inhalt, eine Datei
samt den übrigen Dateien ihrer Aufnahme (RAW und JPG mit gleichem Namen).
"""

from __future__ import annotations

import os
from collections.abc import Iterable

from .. import batch
from ..catalog import Catalog
from ..i18n import tr
from . import rules, store


def _shot(path: str) -> str:
    """Pfad ohne Endung bei Fotos und Videos, sonst leer."""
    stem, suffix = os.path.splitext(path)
    return stem if suffix.lower() in rules.MEDIA else ""


class Kept:
    def __init__(self, paths: Iterable[str] = ()):
        self.paths = list(paths)
        self._places = {batch._key(path): path for path in self.paths}
        self._shots = {batch._key(shot): path for path in self.paths if (shot := _shot(path))}

    def covers(self, path: str) -> str:
        """Der Eintrag, der für diese Datei gilt, sonst leer."""
        if not self.paths:
            return ""
        place = batch._key(path)
        while place:
            if place in self._places:
                return self._places[place]
            place = place.rpartition("/")[0]
        shot = _shot(path)
        return self._shots.get(batch._key(shot), "") if shot else ""


def load(catalog: Catalog, archive_id: int) -> Kept:
    store._ready(catalog)
    return Kept(row[0] for row in catalog._all("SELECT path FROM archive_kept WHERE archive=? ORDER BY path",
                                               (archive_id,)))


def keep(catalog: Catalog, archive_id: int, paths: Iterable[str]) -> None:
    """Pfade relativ zum Archiv so lassen. ValueError für das ganze Archiv und für die Inbox."""
    inbox = batch._key(store.sorting(catalog, archive_id)[0])
    checked = []
    for path in paths:
        path = path.strip("/")
        if not path or any(part in ("", ".", "..") for part in path.split("/")):
            raise ValueError(tr("Wähle eine Datei oder einen Ordner im Archiv, nicht das ganze Archiv."))
        place = batch._key(path)
        if (place + "/").startswith(inbox + "/") or (inbox + "/").startswith(place + "/"):
            raise ValueError(tr("Die Inbox lässt sich nicht so lassen: Dort wartet Neues auf das Einsortieren."))
        checked.append(path)
    with catalog._write() as db:
        db.executemany("INSERT OR IGNORE INTO archive_kept VALUES(?,?)", [(archive_id, path) for path in checked])


def release(catalog: Catalog, archive_id: int, paths: Iterable[str]) -> None:
    """Wieder prüfen und einsortieren wie den Rest."""
    store._ready(catalog)
    with catalog._write() as db:
        db.executemany("DELETE FROM archive_kept WHERE archive=? AND path=?", [(archive_id, path) for path in paths])


def protected(catalog: Catalog, paths: Iterable[str]) -> set[str]:
    """Welche dieser Dateien (ganze Pfade) in irgendeinem Archiv so bleiben sollen."""
    known = [(a.root.rstrip("/") + "/", entries) for a in store.archives(catalog)
             if (entries := load(catalog, a.id)).paths]
    return {path for path in paths for root, entries in known
            if path.startswith(root) and entries.covers(path[len(root):])} if known else set()
