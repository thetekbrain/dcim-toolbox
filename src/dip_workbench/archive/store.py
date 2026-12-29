"""Archive, Prüfläufe, Befunde, Prüfsummen und Baseline im Katalog (PLAN.md, E6).

Die Tabellen entstehen beim ersten Zugriff; `catalog.py` bleibt dafür unverändert wie in DIP Workbench. Weil sie im
Katalog liegen, gehören sie von selbst zur Katalogsicherung. Je Lauf steht jede Datei mit Größe, Zeit, Prüfsumme
und ihren Befunden in `check_files`; das ist zugleich das Manifest für den Vergleich.
"""

from __future__ import annotations

import json
import time
import uuid
from collections.abc import Iterable
from dataclasses import dataclass

from ..catalog import Catalog
from ..i18n import tr
from ..organize import DEFAULT

KEEP = 10  # so viele Läufe je Archiv bleiben, die Baseline zusätzlich

_TABLES = (
    "CREATE TABLE IF NOT EXISTS archives(id INTEGER PRIMARY KEY, root TEXT UNIQUE NOT NULL, volume TEXT NOT NULL, "
    "inode TEXT NOT NULL, profile TEXT NOT NULL, pattern TEXT NOT NULL, registered REAL NOT NULL)",
    "CREATE TABLE IF NOT EXISTS check_runs(id TEXT PRIMARY KEY, "
    "archive INTEGER NOT NULL REFERENCES archives(id) ON DELETE CASCADE, started REAL NOT NULL, finished REAL NOT NULL, "
    "profile TEXT NOT NULL, rules TEXT NOT NULL, complete INTEGER NOT NULL, hashed INTEGER NOT NULL, "
    "summary TEXT NOT NULL)",
    "CREATE INDEX IF NOT EXISTS check_runs_archive ON check_runs(archive, started)",
    "CREATE TABLE IF NOT EXISTS check_files(run TEXT NOT NULL REFERENCES check_runs(id) ON DELETE CASCADE, "
    "path TEXT NOT NULL, size INTEGER NOT NULL, mtime_ns INTEGER NOT NULL, sha256 TEXT, failed TEXT, "
    "PRIMARY KEY(run, path)) WITHOUT ROWID",
    "CREATE TABLE IF NOT EXISTS baselines(archive INTEGER PRIMARY KEY REFERENCES archives(id) ON DELETE CASCADE, "
    "run TEXT NOT NULL REFERENCES check_runs(id), confirmed REAL NOT NULL)",
    # Phase 4: wohin Dateien beim Einsortieren gehen, und welche Kamera in welchen Ordner kommt
    "CREATE TABLE IF NOT EXISTS archive_sorting(archive INTEGER PRIMARY KEY REFERENCES archives(id) ON DELETE CASCADE, "
    "inbox TEXT NOT NULL, target TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS archive_cameras(camera TEXT PRIMARY KEY, folder TEXT NOT NULL)",
    # Prüft der Bericht im Profil DIP-Standard auch die Dateinamen? Ohne Eintrag: nein
    "CREATE TABLE IF NOT EXISTS archive_names(archive INTEGER PRIMARY KEY REFERENCES archives(id) ON DELETE CASCADE, "
    "checked INTEGER NOT NULL)",
    # „So lassen“ (`kept.py`): Pfad relativ zum Archiv, Datei oder Ordner
    "CREATE TABLE IF NOT EXISTS archive_kept(archive INTEGER NOT NULL REFERENCES archives(id) ON DELETE CASCADE, "
    "path TEXT NOT NULL, PRIMARY KEY(archive, path)) WITHOUT ROWID",
)
_NAMES = {"archives", "check_runs", "check_files", "baselines", "archive_sorting", "archive_cameras", "archive_names",
          "archive_kept"}
INBOX = "Inbox"


@dataclass(frozen=True)
class Archive:
    id: int
    root: str
    volume: str
    inode: str
    profile: str
    pattern: str
    registered: float


@dataclass(frozen=True)
class Run:
    id: str
    archive: int
    started: float
    finished: float
    profile: str
    rules: list[str]
    complete: bool
    hashed: bool
    summary: dict


@dataclass(frozen=True)
class Entry:
    path: str
    size: int
    mtime_ns: int
    sha256: str | None
    failed: tuple[tuple[str, str], ...]  # (Regel, Grund)


def _ready(catalog: Catalog) -> None:
    # Jedes Mal nachsehen: Ein zurückgespielter älterer Katalog hat die Tabellen vielleicht noch nicht.
    if _NAMES <= {row[0] for row in catalog._all("SELECT name FROM sqlite_master WHERE type='table'")}:
        return
    with catalog._write() as db:
        for statement in _TABLES:
            db.execute(statement)


def archives(catalog: Catalog) -> list[Archive]:
    _ready(catalog)
    return [Archive(*row) for row in catalog._all("SELECT * FROM archives ORDER BY root")]


def archive(catalog: Catalog, archive_id: int) -> Archive:
    _ready(catalog)
    rows = catalog._all("SELECT * FROM archives WHERE id=?", (archive_id,))
    if not rows:
        raise KeyError(tr("Unbekanntes Archiv"))
    return Archive(*rows[0])


def find(catalog: Catalog, folder: str) -> Archive | None:
    """Archiv, in dem ein Ordner liegt oder das er selbst ist; bei verschachtelten das innere."""
    inside = [a for a in archives(catalog) if folder == a.root or folder.startswith(a.root.rstrip("/") + "/")]
    return max(inside, key=lambda a: len(a.root), default=None)


def register(catalog: Catalog, root: str, volume: str, inode: str, profile: str | None = None,
             pattern: str | None = None) -> Archive:
    """Archiv eintragen. Ist der Ordner schon registriert, gilt die Kennung neu, die Läufe bleiben.

    Ohne Angabe bleiben Profil und Muster, wie sie sind; bei einem neuen Archiv gelten die voreingestellten.
    """
    known = next((a for a in archives(catalog) if a.root == root), None)
    profile = profile or (known.profile if known else "dip")
    pattern = pattern or (known.pattern if known else DEFAULT)
    with catalog._write() as db:
        # Nummern, die noch in Workflows stehen, nicht neu vergeben: Sonst sortierten diese in ein fremdes Archiv ein.
        number = db.execute("SELECT 1 + max((SELECT coalesce(max(id), 0) FROM archives), "
                            "(SELECT coalesce(max(CAST(value AS INTEGER)), 0) FROM workflow_steps "
                            "WHERE kind='archive'))").fetchone()[0]
        db.execute("INSERT INTO archives(id,root,volume,inode,profile,pattern,registered) VALUES(?,?,?,?,?,?,?) "
                   "ON CONFLICT(root) DO UPDATE SET volume=excluded.volume, inode=excluded.inode, "
                   "profile=excluded.profile, pattern=excluded.pattern",
                   (number, root, volume, inode, profile, pattern, time.time()))
        archive_id = db.execute("SELECT id FROM archives WHERE root=?", (root,)).fetchone()[0]
    return archive(catalog, archive_id)


def change(catalog: Catalog, archive_id: int, profile: str, pattern: str) -> Archive:
    """Profil und Muster ändern. Frühere Läufe behalten die Regeln, nach denen sie geprüft wurden."""
    _ready(catalog)
    with catalog._write() as db:
        db.execute("UPDATE archives SET profile=?, pattern=? WHERE id=?", (profile, pattern, archive_id))
    return archive(catalog, archive_id)


def names_checked(catalog: Catalog, archive_id: int) -> bool:
    _ready(catalog)
    rows = catalog._all("SELECT checked FROM archive_names WHERE archive=?", (archive_id,))
    return bool(rows and rows[0][0])


def check_names(catalog: Catalog, archive_id: int, checked: bool) -> None:
    _ready(catalog)
    with catalog._write() as db:
        db.execute("INSERT INTO archive_names VALUES(?,?) ON CONFLICT(archive) DO UPDATE SET checked=excluded.checked",
                   (archive_id, int(checked)))


def forget(catalog: Catalog, archive_id: int) -> None:
    """Registrierung samt Läufen entfernen. Das Archiv selbst bleibt unberührt."""
    _ready(catalog)
    with catalog._write() as db:
        db.execute("DELETE FROM baselines WHERE archive=?", (archive_id,))
        db.execute("DELETE FROM check_runs WHERE archive=?", (archive_id,))
        db.execute("DELETE FROM archives WHERE id=?", (archive_id,))


def save(catalog: Catalog, archive_id: int, started: float, profile: str, rules: list[str], complete: bool,
         hashed: bool, summary: dict, entries: Iterable[Entry]) -> str:
    _ready(catalog)
    run_id = uuid.uuid4().hex
    with catalog._write() as db:
        db.execute("INSERT INTO check_runs VALUES(?,?,?,?,?,?,?,?,?)",
                   (run_id, archive_id, started, time.time(), profile, json.dumps(rules), int(complete), int(hashed),
                    json.dumps(summary)))
        db.executemany("INSERT INTO check_files VALUES(?,?,?,?,?,?)",
                       ((run_id, e.path, e.size, e.mtime_ns, e.sha256,
                         json.dumps(e.failed) if e.failed else None) for e in entries))
        keep = {row[0] for row in db.execute(
            "SELECT id FROM check_runs WHERE archive=? ORDER BY started DESC LIMIT ?", (archive_id, KEEP))}
        keep |= {row[0] for row in db.execute("SELECT run FROM baselines WHERE archive=?", (archive_id,))}
        old = [row[0] for row in db.execute("SELECT id FROM check_runs WHERE archive=?", (archive_id,))
               if row[0] not in keep]
        db.executemany("DELETE FROM check_runs WHERE id=?", ((run,) for run in old))
    return run_id


def _run(row: tuple) -> Run:
    run_id, archive_id, started, finished, profile, rules, complete, hashed, summary = row
    return Run(run_id, archive_id, started, finished, profile, json.loads(rules), bool(complete), bool(hashed),
               json.loads(summary))


def runs(catalog: Catalog, archive_id: int) -> list[Run]:
    """Alle Läufe, der jüngste zuerst."""
    _ready(catalog)
    return [_run(row) for row in catalog._all(
        "SELECT * FROM check_runs WHERE archive=? ORDER BY started DESC", (archive_id,))]


def run(catalog: Catalog, run_id: str) -> Run:
    _ready(catalog)
    rows = catalog._all("SELECT * FROM check_runs WHERE id=?", (run_id,))
    if not rows:
        raise KeyError(tr("Unbekannter Prüflauf: {run}", run=run_id))
    return _run(rows[0])


def entries(catalog: Catalog, run_id: str) -> dict[str, Entry]:
    _ready(catalog)
    return {path: Entry(path, size, mtime, sha, tuple(tuple(f) for f in json.loads(failed)) if failed else ())
            for path, size, mtime, sha, failed in catalog._all(
                "SELECT path,size,mtime_ns,sha256,failed FROM check_files WHERE run=?", (run_id,))}


def baseline(catalog: Catalog, archive_id: int) -> tuple[str, float] | None:
    _ready(catalog)
    rows = catalog._all("SELECT run, confirmed FROM baselines WHERE archive=?", (archive_id,))
    return (rows[0][0], rows[0][1]) if rows else None


def confirm(catalog: Catalog, run_id: str) -> None:
    """Einen Lauf als Baseline bestätigen: nur einen vollständigen Lauf mit Prüfsummen."""
    checked = run(catalog, run_id)
    if not checked.complete or not checked.hashed:
        raise ValueError(tr("Als Baseline taugt nur ein vollständiger Lauf mit Prüfsummen."))
    with catalog._write() as db:
        db.execute("INSERT INTO baselines VALUES(?,?,?) ON CONFLICT(archive) DO UPDATE SET run=excluded.run, "
                   "confirmed=excluded.confirmed", (checked.archive, run_id, time.time()))


# --- Einsortieren (Phase 4) ------------------------------------------------------------------------------------------

def _folder_name(text: str) -> str:
    """Ein einfacher Ordnerpfad relativ zum Archiv, Teile mit „/“; leer heißt: das Archiv selbst."""
    parts = [p.strip() for p in text.replace("\\", "/").split("/") if p.strip()]
    if any(p in (".", "..") or p.startswith(".") for p in parts):
        raise ValueError(tr("Bitte einen Ordner im Archiv ohne „.“ am Anfang angeben."))
    return "/".join(parts)


def sorting(catalog: Catalog, archive_id: int) -> tuple[str, str]:
    """(Inbox, Zielordner), beide relativ zum Archiv. Ohne Eintrag: „Inbox“ und das Archiv selbst."""
    _ready(catalog)
    rows = catalog._all("SELECT inbox, target FROM archive_sorting WHERE archive=?", (archive_id,))
    return (rows[0][0], rows[0][1]) if rows else (INBOX, "")


def check_sorting(inbox: str, target: str) -> tuple[str, str]:
    """(Inbox, Zielordner) bereinigt; ValueError, wenn sie so nicht gehen."""
    inbox, target = _folder_name(inbox), _folder_name(target)
    if not inbox:
        raise ValueError(tr("Bitte einen Ordner für die Inbox angeben."))
    if target == inbox or target.startswith(inbox + "/"):
        raise ValueError(tr("Das Ziel darf nicht in der Inbox liegen."))
    return inbox, target


def set_sorting(catalog: Catalog, archive_id: int, inbox: str, target: str) -> None:
    inbox, target = check_sorting(inbox, target)
    _ready(catalog)
    with catalog._write() as db:
        db.execute("INSERT INTO archive_sorting VALUES(?,?,?) ON CONFLICT(archive) DO UPDATE SET inbox=excluded.inbox, "
                   "target=excluded.target", (archive_id, inbox, target))


def cameras(catalog: Catalog) -> dict[str, str]:
    """Kamera (wie in den Angaben der App, etwa „Fujifilm X-T5“) → Ordner."""
    _ready(catalog)
    return dict(catalog._all("SELECT camera, folder FROM archive_cameras ORDER BY camera"))


def set_camera(catalog: Catalog, camera: str, folder: str | None) -> None:
    """Kamera einem Ordner zuordnen; ohne Ordner die Zuordnung vergessen."""
    _ready(catalog)
    with catalog._write() as db:
        if folder is None:
            db.execute("DELETE FROM archive_cameras WHERE camera=?", (camera,))
            return
        folder = folder.strip()
        if not folder or "/" in folder or "\\" in folder or folder.startswith("."):
            raise ValueError(tr("Bitte einen einfachen Ordnernamen ohne „/“ und ohne Punkt am Anfang."))
        db.execute("INSERT INTO archive_cameras VALUES(?,?) ON CONFLICT(camera) DO UPDATE SET folder=excluded.folder",
                   (camera, folder))
