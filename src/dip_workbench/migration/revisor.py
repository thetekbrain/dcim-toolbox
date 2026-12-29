"""Daten von Revisor übernehmen: Einstellungen für Zeit und Ort, Kameras, das Archiv und von Hand gesetzte Orte.

Revisor hält sie unter `~/.revisor` (Einstellungen, Kameras, Index mit dem Archiv) und im Datenordner der
Desktop-App (Orte unter „Ortsangaben“). Alles wird nur gelesen. Nicht übernommen werden die Journale der
Übertragungen (die Rücknahme bleibt in Revisor möglich) und die Urteile der Sichtprüfung.
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import quote

from .. import metadata
from ..archive import rules, store
from ..catalog import Catalog

_LIMIT = 256 * 1024  # größer sind die Dateien von Revisor nie


def home() -> Path:
    return Path(os.environ.get("REVISOR_HOME") or Path.home() / ".revisor")


def desktop() -> Path:
    return Path(os.environ.get("REVISOR_DESKTOP_DATA") or
                Path.home() / "Library" / "Application Support" / "Revisor-Test")


@dataclass(frozen=True)
class Settings:
    zone: str
    night_start: int
    night_end: int
    gap: int


@dataclass(frozen=True)
class LiveArchive:
    root: str
    volume: str
    inode: str


@dataclass
class Plan:
    settings: Settings | None = None
    cameras: list[tuple[str, str]] = field(default_factory=list)  # (Kamera wie in dieser App, Ordner)
    makes_only: list[str] = field(default_factory=list)  # Einträge ohne Modell: Hier gibt es kein „alle Modelle“
    archive: LiveArchive | None = None
    places: list[tuple[str, float, float]] = field(default_factory=list)  # (Pfad, Breite, Länge)
    unplaced: int = 0  # Orte, deren Datei nicht mehr dort liegt, wo Revisor sie kannte

    @property
    def empty(self) -> bool:
        return not (self.settings or self.cameras or self.archive or self.places)


@dataclass
class Applied:
    cameras: int = 0
    archive: bool = False
    places: int = 0
    outside: int = 0  # Orte zu Dateien, die nicht in der Bibliothek sind


def _json(path: Path):
    if not path.is_file() or path.stat().st_size > _LIMIT:
        return None
    return json.loads(path.read_text("utf-8"))


def _read_only(path: Path) -> sqlite3.Connection:
    """Ohne Spuren: Revisor schreibt ohne WAL, „immutable“ legt keine Sperr- oder Hilfsdateien an."""
    return sqlite3.connect(f"file:{quote(str(path))}?mode=ro&immutable=1", uri=True)


def _digest(data) -> str:
    """Wie `digest` in Revisor: SHA-256 über JSON.stringify."""
    return hashlib.sha256(json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


def _identity(root: str) -> str | None:
    try:
        stat = os.lstat(root)
    except OSError:
        return None
    return f"{stat.st_dev}:{stat.st_ino}"


def _settings(folder: Path) -> Settings | None:
    data = _json(folder / "settings.json")
    if not isinstance(data, dict):
        return None
    return Settings(str(data.get("homeZone", "Europe/Berlin")), int(data.get("nightStart", 0)),
                    int(data.get("nightEnd", 5)), int(data.get("clusterGap", 120)))


def _cameras(folder: Path, plan: Plan) -> None:
    for entry in _json(folder / "cameras.json") or []:
        make, model, target = (str(entry.get(key, "")).strip() for key in ("make", "model", "folder"))
        if not make or not target:
            continue
        if model:
            plan.cameras.append((metadata.camera_name(make, model), target))
        else:
            plan.makes_only.append(make)


def _index(folder: Path) -> tuple[LiveArchive | None, dict[str, str]]:
    """(Archiv, {Kennung: Ordner} aller Ordner, die Revisor geprüft hat)."""
    file = folder / "index.sqlite"
    if not file.is_file():
        return None, {}
    with closing(_read_only(file)) as db:
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        live = None
        if "live_archive" in tables and (row := db.execute("SELECT root,volume,inode FROM live_archive").fetchone()):
            live = LiveArchive(*map(str, row))
        known = dict(db.execute("SELECT identity,root FROM archives")) if "archives" in tables else {}
    return live, known


def _overrides(folder: Path) -> dict[str, tuple[float, float]]:
    file = folder / "locations.sqlite"
    if not file.is_file():
        return {}
    with closing(_read_only(file)) as db:
        return {key: (lat, lon) for key, lat, lon in db.execute("SELECT id,lat,lon FROM overrides")}


def read(revisor_home: Path | None = None, desktop_data: Path | None = None,
         progress: Callable[[int], None] = lambda done: None,
         cancelled: Callable[[], bool] = lambda: False) -> Plan:
    """Lesen, was sich übernehmen lässt. Für die Orte werden die Archivordner einmal durchgesehen."""
    folder, data = revisor_home or home(), desktop_data or desktop()
    plan = Plan(settings=_settings(folder))
    _cameras(folder, plan)
    plan.archive, known = _index(folder)
    overrides = _overrides(data)
    if not overrides:
        return plan
    # Revisor kennt eine Datei an Ordnerkennung, Pfad, Größe und Änderungszeit. Geprüft wurde oft eine Kopie;
    # die Kennung des Archivs selbst steht deshalb nur neben der des geprüften Ordners.
    roots = dict(known)
    if plan.archive and (now := _identity(plan.archive.root)):
        roots.setdefault(now, plan.archive.root)
    identities = list(roots)
    found: dict[str, tuple[str, float, float]] = {}
    seen = 0
    for root in sorted(set(roots.values())):
        if not os.path.isdir(root):
            continue
        for parent, folders, names in os.walk(root):
            folders.sort()
            for name in sorted(names):
                if cancelled():
                    return plan
                path = os.path.join(parent, name)
                try:
                    stat = os.lstat(path)
                except OSError:
                    continue
                relative = os.path.relpath(path, root).replace(os.sep, "/")
                for identity in identities:
                    key = _digest(["test", identity, relative, stat.st_size, str(stat.st_mtime_ns)])
                    if key in overrides and key not in found:
                        found[key] = (path, *overrides[key])
                seen += 1
                if seen % 500 == 0:
                    progress(seen)
    plan.places = sorted(found.values())
    plan.unplaced = len(overrides) - len(found)
    return plan


def apply(catalog: Catalog, plan: Plan) -> Applied:
    """Kameras, Archiv und Orte in den Katalog schreiben. Was hier schon eingestellt ist, bleibt."""
    result = Applied()
    mine = store.cameras(catalog)
    for camera, folder in plan.cameras:
        if camera not in mine:
            store.set_camera(catalog, camera, folder)
            result.cameras += 1
    if plan.archive and os.path.isdir(plan.archive.root) and \
            plan.archive.root not in {a.root for a in store.archives(catalog)}:
        store.register(catalog, plan.archive.root, plan.archive.volume, plan.archive.inode, "revisor",
                       rules.REVISOR_FOLDERS)
        result.archive = True
    for path, lat, lon in plan.places:
        if catalog.set_location([path], lat, lon):
            result.places += 1
        elif not catalog._all("SELECT 1 FROM files WHERE path=?", (path,)):
            result.outside += 1  # GPS aus der Kamera geht vor; das zählt nicht mit
    return result
