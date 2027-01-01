"""SQLite-Katalog: Bewertungen, Schlagwörter, Alben, Personen und Suchindex.

Der Katalog verändert keine Bilddateien und ist aus mehreren Threads nutzbar.
"""

from __future__ import annotations

import os
import re
import sqlite3
import threading
import time
import unicodedata
from collections import Counter
from collections.abc import Iterable
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import numpy as np

from . import i18n, iptc, keywords, quality, volumes
from .i18n import tr
from . import workflows
from .volumes import mount_of, within
from .workflows import Effect, Preview, Step

LABELS = {1: "Rot", 2: "Gelb", 3: "Grün", 4: "Blau", 5: "Violett"}
# Cosinus-Ähnlichkeit, ab der zwei Gesichter als dieselbe Person gelten (wie Immich).
SAME_PERSON = 0.5
# So viele ähnliche Gesichter braucht es, damit automatisch eine Person entsteht.
MIN_FACES = 3
# persons.hidden: ausgeblendete Person oder ignorierte Fremde
HIDDEN, IGNORED = 1, 2
ATTEMPTS = 10  # so oft sieht `Catalog._with_ids` nach, wenn sich der Katalog dazwischen ändert
SCHEMA_VERSION = 1  # erhöhen, wenn ältere Programmversionen den Katalog nicht mehr verstehen

_SCHEMA = """
CREATE TABLE IF NOT EXISTS files(
  id INTEGER PRIMARY KEY, path TEXT UNIQUE NOT NULL, name TEXT NOT NULL,
  size INTEGER NOT NULL, mtime_ns INTEGER NOT NULL,
  rating INTEGER NOT NULL DEFAULT 0, label INTEGER NOT NULL DEFAULT 0,
  meta_done INTEGER NOT NULL DEFAULT 0, faces_done INTEGER NOT NULL DEFAULT 0,
  taken TEXT, lat REAL, lon REAL, city TEXT, region TEXT, country TEXT,
  dhash BLOB, clip BLOB, probe BLOB, digest BLOB, missing_since REAL,
  camera TEXT, lens TEXT,  -- NULL: noch nicht gelesen, leer: keine Angabe
  video_keys BLOB, video_frames BLOB, tags_done INTEGER NOT NULL DEFAULT 0,
  xmp_flags INTEGER NOT NULL DEFAULT 0,
  sharpness REAL,  -- NULL: noch nicht gemessen, -1: nichts Messbares im Bild
  turn INTEGER NOT NULL DEFAULT 0,  -- Drehung nur im Katalog, siehe formats.turn_after
  district TEXT);  -- Stadtteil; NULL: Ort noch nicht oder vor 0.40.0 bestimmt
CREATE INDEX IF NOT EXISTS files_identity ON files(name, size, mtime_ns);
CREATE INDEX IF NOT EXISTS files_taken ON files(taken);
CREATE TABLE IF NOT EXISTS tags(
  file_id INTEGER NOT NULL REFERENCES files(id) ON DELETE CASCADE,
  tag TEXT NOT NULL COLLATE NOCASE, PRIMARY KEY(file_id, tag)) WITHOUT ROWID;
-- Vorgeschlagene Schlagwörter; decided=1: übernommen, verworfen oder schon von Hand vergeben
CREATE TABLE IF NOT EXISTS suggestions(
  file_id INTEGER NOT NULL REFERENCES files(id) ON DELETE CASCADE,
  key TEXT NOT NULL, score REAL NOT NULL DEFAULT 0, decided INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY(file_id, key)) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS suggestions_open ON suggestions(key) WHERE decided=0;
-- Sammlungen (im Code „albums“), parent: übergeordnete Sammlung oder NULL
CREATE TABLE IF NOT EXISTS albums(
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, parent INTEGER REFERENCES albums(id) ON DELETE CASCADE);
CREATE TABLE IF NOT EXISTS album_files(
  album_id INTEGER NOT NULL REFERENCES albums(id) ON DELETE CASCADE,
  file_id INTEGER NOT NULL REFERENCES files(id) ON DELETE CASCADE,
  PRIMARY KEY(album_id, file_id)) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS album_files_file ON album_files(file_id);
CREATE TABLE IF NOT EXISTS workflows(
  id INTEGER PRIMARY KEY, name TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS workflow_steps(
  workflow_id INTEGER NOT NULL REFERENCES workflows(id) ON DELETE CASCADE,
  position INTEGER NOT NULL, kind TEXT NOT NULL, value,
  album_id INTEGER REFERENCES albums(id) ON DELETE SET NULL,
  PRIMARY KEY(workflow_id, position)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS persons(
  id INTEGER PRIMARY KEY, name TEXT NOT NULL DEFAULT '', hidden INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS faces(
  id INTEGER PRIMARY KEY, file_id INTEGER NOT NULL REFERENCES files(id) ON DELETE CASCADE,
  x REAL, y REAL, w REAL, h REAL, score REAL, embedding BLOB NOT NULL,
  person_id INTEGER REFERENCES persons(id) ON DELETE SET NULL,
  rejected INTEGER NOT NULL DEFAULT 0,
  eyes REAL);  -- wie weit die Augen offen sind; NULL: noch nicht gemessen, -1: nicht beurteilbar
CREATE INDEX IF NOT EXISTS faces_person ON faces(person_id);
CREATE INDEX IF NOT EXISTS faces_file ON faces(file_id);
CREATE TABLE IF NOT EXISTS roots(path TEXT PRIMARY KEY);
-- Bildtexte wie Titel und Copyright; edited=0: aus der Datei gelesen, 1: hier geändert (leer heißt gelöscht)
CREATE TABLE IF NOT EXISTS texts(
  file_id INTEGER NOT NULL REFERENCES files(id) ON DELETE CASCADE,
  field TEXT NOT NULL, value TEXT NOT NULL, edited INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY(file_id, field)) WITHOUT ROWID;
-- Von Hand gesetzte Orte für Dateien ohne GPS. files.lat/lon tragen sie mit, damit Karte und Orte sie kennen;
-- diese Tabelle sorgt dafür, dass sie beim erneuten Einlesen bleiben. GPS aus der Datei geht immer vor.
CREATE TABLE IF NOT EXISTS placed(
  file_id INTEGER PRIMARY KEY REFERENCES files(id) ON DELETE CASCADE,
  lat REAL NOT NULL, lon REAL NOT NULL);
-- Korrigierte Aufnahmezeiten (Phase 5). files.taken trägt die Korrektur mit; diese Tabelle hält sie beim erneuten
-- Einlesen und merkt sich die ursprüngliche Zeit für die Rücknahme. offset: Abstand zu UTC am Ort; written: auch in
-- die Datei geschrieben, file_offset: Abstand, der vorher in der Datei stand (leer: keiner)
CREATE TABLE IF NOT EXISTS retimed(
  file_id INTEGER PRIMARY KEY REFERENCES files(id) ON DELETE CASCADE,
  taken TEXT NOT NULL, original TEXT NOT NULL, offset TEXT NOT NULL DEFAULT '',
  written INTEGER NOT NULL DEFAULT 0, file_offset TEXT NOT NULL DEFAULT '');
-- Von Speicherkarten eingelesene Dateien (Phase 6), damit nichts doppelt kopiert wird und ein Abbruch fortsetzbar
-- ist. card: Volume-UUID oder Name der Karte; path: Pfad auf der Karte
CREATE TABLE IF NOT EXISTS imports(
  card TEXT NOT NULL, path TEXT NOT NULL, size INTEGER NOT NULL, mtime_ns INTEGER NOT NULL,
  sha256 TEXT NOT NULL, target TEXT NOT NULL, at REAL NOT NULL,
  PRIMARY KEY(card, path, size, mtime_ns)) WITHOUT ROWID;
-- Begonnene, noch nicht fertige Dateien beim Einlesen: fertig ist eine erst mit Sicherung und Begleitdateien. target:
-- Ort der Kopie, zieht mit ihr um; mount: Einhängepunkt ihres Laufwerks; relative: Pfad unter Ziel und Sicherung;
-- copied: Die Kopie am Ziel steht
CREATE TABLE IF NOT EXISTS imports_open(
  card TEXT NOT NULL, path TEXT NOT NULL, size INTEGER NOT NULL, mtime_ns INTEGER NOT NULL,
  target TEXT NOT NULL, mount TEXT NOT NULL, relative TEXT NOT NULL, copied INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY(card, path, size, mtime_ns)) WITHOUT ROWID;
-- Ähnliche Dateien, die beide bleiben sollen; a < b
CREATE TABLE IF NOT EXISTS kept_pairs(
  a INTEGER NOT NULL REFERENCES files(id) ON DELETE CASCADE,
  b INTEGER NOT NULL REFERENCES files(id) ON DELETE CASCADE,
  PRIMARY KEY(a, b)) WITHOUT ROWID;
"""


@dataclass(frozen=True)
class OpenImport:
    """Beim Einlesen begonnene, noch nicht fertige Datei."""
    target: str  # Kopie am Ziel, auch nach einem Umzug
    mount: str  # Einhängepunkt ihres Laufwerks; leer: unbekannt
    relative: str  # Pfad unter Ziel und Sicherung
    copied: bool  # die Kopie steht


@dataclass(frozen=True)
class Retimed:
    """Korrigierte Aufnahmezeit einer Datei."""
    taken: datetime
    original: datetime
    offset: str  # Abstand zu UTC am Ort
    written: bool  # auch in der Datei
    file_offset: str  # Abstand, der vorher in der Datei stand


@dataclass
class Info:
    rating: int = 0
    label: int = 0
    tags: tuple[str, ...] = ()
    taken: str | None = None
    place: str = ""
    in_album: bool = False


@dataclass
class Album:
    """Eine Sammlung. `path` ist der ganze Name samt übergeordneten, etwa „Thailand › Bangkok“."""
    id: int
    name: str
    parent: int | None
    path: str
    depth: int
    count: int = 0


@dataclass
class Person:
    id: int
    name: str
    count: int
    face_path: str
    face_box: tuple[float, float, float, float]
    # Bei Gesichtern, aus denen noch keine Person entstanden ist (id 0): ihre Nummern
    faces: tuple[int, ...] = ()


@dataclass
class _Seen:
    """Was `_look_up` vor der Katalogsperre über eine Datei erfahren hat."""
    size: int
    mtime_ns: int
    # Alte Pfade mit gleichem Namen, gleicher Größe und Zeit: "there" (da), "gone" (nachweislich weg)
    # oder "away" (Laufwerk fehlt oder nicht prüfbar)
    candidates: dict[str, str]


class _Stale(Exception):
    """Der Katalog hat sich seit `_look_up` so geändert, dass noch einmal nachgesehen werden muss."""


def _state(path: str) -> str | None:
    """"there", "away" oder None: Die Datei gibt es nicht, ob mit oder ohne ihr Laufwerk."""
    try:
        os.lstat(path)
    except (FileNotFoundError, NotADirectoryError):
        return None
    except OSError:
        return "away"
    return "there"


def _similar(vectors: np.ndarray, rows: np.ndarray):
    """(Zeile, Ähnlichkeit zu allen) für die gewünschten Zeilen, blockweise gerechnet."""
    for start in range(0, len(rows), 512):
        block = rows[start:start + 512]
        yield from zip(block, vectors[block] @ vectors.T)


# Auf der Datei hat jemand die Augen zu. Abgelehnte Gesichter und ignorierte Personen zählen nicht, kleine Gesichter
# auch nicht: Das sind meist Fremde im Hintergrund, die gerade nach unten schauen (wie bei der Schärfe).
_COUNTED_FACE = ("faces.rejected=0 AND faces.eyes>=0 AND faces.eyes<? AND "
                 f"faces.w*faces.h>={quality.SUBJECT_FACE!r} AND (faces.person_id IS NULL OR "
                 "(SELECT hidden FROM persons WHERE persons.id=faces.person_id)<>2)")
_CLOSED_EYES = f"EXISTS(SELECT 1 FROM faces WHERE faces.file_id=files.id AND {_COUNTED_FACE})"


def _fold(text):
    return unicodedata.normalize("NFC", text).casefold() if isinstance(text, str) else text


def _chunks(values: list, size: int = 500):
    for i in range(0, len(values), size):
        yield values[i:i + size]


def _marks(values) -> str:
    return ",".join("?" * len(values))


def _like(path: str) -> str:
    """LIKE-Muster für alles unterhalb eines Ordners (mit ESCAPE '!')."""
    prefix = path.rstrip(os.sep) + os.sep
    return prefix.replace("!", "!!").replace("%", "!%").replace("_", "!_") + "%"


class Catalog:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self._db = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None)
        self._lock = threading.RLock()
        self._depth = 0
        self._prepare()

    def _prepare(self) -> None:
        # Für die Suche: Groß- und Kleinschreibung auch bei Umlauten gleich, „Ä“ wie „ä“
        self._db.create_function("caption_text", 2, iptc.contents_text, deterministic=True)
        self._db.create_function("fold", 1, _fold, deterministic=True)
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA foreign_keys=ON")
        had_texts = self._db.execute("SELECT 1 FROM sqlite_master WHERE name='texts'").fetchone()
        self._db.executescript(_SCHEMA)
        # Kataloge aus älteren Versionen ergänzen
        columns = {row[1] for row in self._db.execute("PRAGMA table_info(files)")}
        for name, kind in (("probe", "BLOB"), ("digest", "BLOB"), ("missing_since", "REAL"),
                           ("camera", "TEXT"), ("lens", "TEXT"), ("video_keys", "BLOB"),
                           ("video_frames", "BLOB"), ("tags_done", "INTEGER NOT NULL DEFAULT 0"),
                           ("profile", "TEXT NOT NULL DEFAULT ''"), ("sharpness", "REAL"),
                           ("xmp_flags", "INTEGER NOT NULL DEFAULT 0"),
                           ("turn", "INTEGER NOT NULL DEFAULT 0"), ("district", "TEXT")):
            if name not in columns:
                self._db.execute(f"ALTER TABLE files ADD COLUMN {name} {kind}")
        if "eyes" not in {row[1] for row in self._db.execute("PRAGMA table_info(faces)")}:
            self._db.execute("ALTER TABLE faces ADD COLUMN eyes REAL")
        if not had_texts:
            # Bildtexte gibt es seit 0.20.0: Metadaten aller Dateien beim nächsten Abgleich einmal neu lesen
            self._db.execute("UPDATE files SET camera=NULL")
        if "profile" not in columns:
            # Bildprofil gibt es seit 0.12.0: Kameradaten von Fujifilm und Nikon einmal neu lesen
            self._db.execute("UPDATE files SET camera=NULL WHERE camera LIKE 'fujifilm%' OR camera LIKE 'nikon%'")
        if "parent" not in {row[1] for row in self._db.execute("PRAGMA table_info(albums)")}:
            self._nest_albums()
        self._db.execute("CREATE UNIQUE INDEX IF NOT EXISTS albums_name ON albums(ifnull(parent, 0), name)")
        if self._db.execute("PRAGMA user_version").fetchone()[0] < 1:
            # Seit Version 1 zählt auch das Datum im Dateinamen: einmal neu einlesen.
            self._db.execute("UPDATE files SET meta_done=0")
            self._db.execute("PRAGMA user_version=1")
        if self._db.execute("PRAGMA user_version").fetchone()[0] < 2:
            # Seit Version 2 zählen bei der Schärfe nur noch große Gesichter: Fotos mit Gesichtern neu messen
            self._db.execute("UPDATE files SET sharpness=NULL WHERE id IN (SELECT file_id FROM faces WHERE score>0)")
            self._db.execute("PRAGMA user_version=2")

        if self._db.execute("PRAGMA user_version").fetchone()[0] < 3:
            # Neue IPTC-Felder beim nächsten Abgleich lesen. Eigene Bildtexte haben weiter Vorrang.
            self._db.execute("UPDATE files SET camera=NULL")
            self._db.execute("PRAGMA user_version=3")

        if "xmp_flags" not in columns:
            # Auch frühere Bibliotheken einmal einlesen, vorhandene Bewertungen behalten.
            self._db.execute("UPDATE files SET camera=NULL")

    def _nest_albums(self) -> None:
        """Sammlungen verschachteln sich seit 0.21.0: Tabelle neu anlegen, weil der Name nur noch je Ebene eindeutig ist."""
        # Ohne Fremdschlüssel, sonst nähme das Löschen der alten Tabelle die Zuordnung der Dateien mit
        self._db.commit()
        self._db.execute("PRAGMA foreign_keys=OFF")
        try:
            with self._db:
                self._db.execute("CREATE TABLE albums_nested(id INTEGER PRIMARY KEY, name TEXT NOT NULL, "
                                 "parent INTEGER REFERENCES albums(id) ON DELETE CASCADE)")
                self._db.execute("INSERT INTO albums_nested(id,name) SELECT id,name FROM albums")
                self._db.execute("DROP TABLE albums")
                self._db.execute("ALTER TABLE albums_nested RENAME TO albums")
        finally:
            self._db.execute("PRAGMA foreign_keys=ON")

    def copy_to(self, target: Path) -> None:
        """Den jetzigen Stand in eine eigene Datei kopieren, auch während geschrieben wird."""
        # Eigene Verbindung: Die Oberfläche wartet währenddessen nicht auf die Sperre.
        with closing(sqlite3.connect(self.path)) as source, closing(sqlite3.connect(target)) as copy:
            source.backup(copy)
            copy.execute("PRAGMA journal_mode=DELETE")  # alles in einer Datei, ohne Beiwerk

    def replace_with(self, source: Path) -> None:
        """Gesamten Inhalt durch einen anderen Katalog ersetzen: ganz oder, bei einem Fehler, gar nicht."""
        with self._lock, closing(sqlite3.connect(source)) as db:
            db.backup(self._db)
            self._prepare()

    def move_to(self, target: Path) -> None:
        """Katalog an einen anderen Ort verschieben, ganz oder, bei einem Fehler, gar nicht."""
        target = Path(target)
        partial = target.with_name(target.name + ".teil")
        with self._lock:
            partial.unlink(missing_ok=True)
            try:
                with closing(sqlite3.connect(partial)) as copy:
                    self._db.backup(copy)
                    if copy.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                        raise sqlite3.DatabaseError("integrity_check")
                os.replace(partial, target)
            finally:
                partial.unlink(missing_ok=True)
            old = self.path
            self._db.close()
            self._db = sqlite3.connect(str(target), check_same_thread=False, isolation_level=None)
            self.path = target
            self._prepare()
        for suffix in ("", "-wal", "-shm"):
            Path(f"{old}{suffix}").unlink(missing_ok=True)

    def close(self) -> None:
        with self._lock:
            self._db.close()

    @contextmanager
    def _write(self):
        """Transaktion; verschachtelte Aufrufe laufen in der äußeren mit."""
        with self._lock:
            if self._depth == 0:
                self._db.execute("BEGIN IMMEDIATE")
            self._depth += 1
            try:
                yield self._db
            except BaseException:
                self._depth -= 1
                if self._depth == 0:
                    self._db.execute("ROLLBACK")
                raise
            self._depth -= 1
            if self._depth == 0:
                self._db.execute("COMMIT")

    def _all(self, sql: str, args: Iterable = ()) -> list[tuple]:
        with self._lock:
            return self._db.execute(sql, tuple(args)).fetchall()

    # --- Dateien -----------------------------------------------------------

    def ensure(self, path: str) -> int:
        """Datei eintragen oder aktualisieren und ihre ID liefern.

        Wurde die Datei außerhalb der App verschoben, wandert ihr alter Eintrag
        (gleicher Name, Größe und Änderungszeit, alter Pfad weg) mit. Fehlt nur das
        Laufwerk des Originals, behält es seinen Eintrag, und die Datei bekommt
        einen eigenen mit denselben Angaben.
        """
        return self._with_ids([path], lambda db, ids: ids[0], always=True)

    def _look_up(self, paths: Iterable[str], always: bool = False) -> dict[str, _Seen]:
        """Alles, was zum Eintragen von den Dateien gebraucht wird. Läuft vor der Katalogsperre.

        Für Angaben: Schon erfasste, sichtbare Dateien werden nicht angefasst, und eine als fehlend vermerkte
        darf fehlen. Mit `always` (`ensure`) muss jede Datei erreichbar sein. Eine noch nicht erfasste
        Datei, die es nicht gibt, führt in beiden Fällen zu einem OSError.
        """
        paths = list(dict.fromkeys(paths))
        if not always:
            known = {row[0] for part in _chunks(paths) for row in self._all(
                f"SELECT path FROM files WHERE missing_since IS NULL AND path IN ({_marks(part)})", part)}
            paths = [path for path in paths if path not in known]
        found: dict[str, _Seen] = {}
        states: dict[str, str] = {}
        system = ""
        for path in paths:
            listed = self._all("SELECT 1 FROM files WHERE path=?", (path,))
            try:
                stat = os.stat(path)
            except OSError:
                if listed and not always:
                    continue  # Angaben trotzdem speichern, der Eintrag bleibt ausgeblendet
                raise
            seen = found[path] = _Seen(stat.st_size, stat.st_mtime_ns, {})
            if listed:
                continue
            for (old,) in self._all("SELECT path FROM files WHERE name=? AND size=? AND mtime_ns=?",
                                    (os.path.basename(path), stat.st_size, stat.st_mtime_ns)):
                if old not in states:
                    state = _state(old)
                    if state is None:
                        # Das Laufwerk erst nach der Datei ansehen: Es könnte eben erst verschwunden sein.
                        system = system or volumes.system_name()
                        # Dann noch einmal nachsehen, falls es gerade erst dazukam
                        state = (_state(old) or "gone") if volumes.connected(old, system) else "away"
                    states[old] = state
                seen.candidates[old] = states[old]
        return found

    def _with_ids(self, paths: list[str], action, found: dict[str, _Seen] | None = None, always: bool = False):
        """`action(db, ids)` in einer Transaktion ausführen, die IDs in der Reihenfolge der Pfade.

        Zwei Pfade können dieselbe ID haben, wenn der Eintrag des einen zum anderen gewandert ist.
        `found` kommt von `_look_up`, wenn der Aufrufer die Sperre schon hält. Passt es nicht mehr, folgt `_Stale`,
        sonst wird noch einmal nachgesehen, höchstens `ATTEMPTS`-mal.
        """
        for _ in range(ATTEMPTS):
            seen = self._look_up(paths, always) if found is None else found
            try:
                with self._write() as db:
                    # Vorher merken: Wandert ein Eintrag zu einem anderen Pfad der Liste, ist der alte weiter gemeint.
                    listed = {}
                    for path in paths:
                        if row := db.execute("SELECT id FROM files WHERE path=?", (path,)).fetchone():
                            listed[path] = row[0]
                    return action(db, [self._file_id(db, path, seen, listed) for path in paths])
            except _Stale:
                if found is not None:
                    raise
        raise OSError(tr("Der Katalog hat sich währenddessen mehrmals geändert. Versuch es noch einmal."))

    def _file_id(self, db, path: str, found: dict[str, _Seen], listed: dict[str, int]) -> int:
        """ID unter der Sperre bestimmen, ohne eine Datei oder die Laufwerke abzufragen."""
        seen = found.get(path)
        row = db.execute("SELECT id,size,mtime_ns,missing_since FROM files WHERE path=?", (path,)).fetchone()
        if not row and path in listed:
            return listed[path]  # eben zu einem anderen Pfad der Liste gewandert
        if seen is None:
            if row:
                return row[0]
            raise _Stale
        stamp = (seen.size, seen.mtime_ns)
        if row:
            if row[3] is not None:
                db.execute("UPDATE files SET missing_since=NULL WHERE id=?", (row[0],))
            if row[1:3] != stamp:
                db.execute("UPDATE files SET size=?,mtime_ns=?,meta_done=0,faces_done=0,"
                           "dhash=NULL,clip=NULL,probe=NULL,digest=NULL,"
                           "video_keys=NULL,video_frames=NULL,tags_done=0 WHERE id=?", (*stamp, row[0]))
            return row[0]
        name = os.path.basename(path)
        moved = lost = away = None
        for old_id, old_path, missing in db.execute(
                "SELECT id,path,missing_since FROM files WHERE name=? AND size=? AND mtime_ns=? ORDER BY id",
                (name, *stamp)).fetchall():
            # Was in `found` steht, gab es eben noch.
            state = seen.candidates.get(old_path) or ("there" if old_path in found else None)
            if state is None:
                raise _Stale
            if state == "gone":
                moved = moved or old_id
            elif state == "away":
                if missing is None:
                    away = away or old_id
                else:
                    lost = lost or old_id
        if old_id := moved or lost:
            db.execute("UPDATE files SET path=?,missing_since=NULL WHERE id=?", (path, old_id))
            return old_id
        if away:
            return self._copy_entry(db, away, path)
        return db.execute("INSERT INTO files(path,name,size,mtime_ns) VALUES(?,?,?,?)",
                          (path, name, *stamp)).lastrowid

    def _copy_entry(self, db, source: int, path: str) -> int:
        """Eintrag samt allen Angaben für dieselbe Datei an einem zweiten Ort anlegen."""
        def columns(table: str) -> list[str]:
            return [row[1] for row in db.execute(f"PRAGMA table_info({table})").fetchall()]

        names = ",".join(c for c in columns("files") if c not in ("id", "path", "missing_since"))
        copy = db.execute(f"INSERT INTO files(path,{names}) SELECT ?,{names} FROM files WHERE id=?",
                          (path, source)).lastrowid
        for (table,) in db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
            found = columns(table)
            if "file_id" in found:
                names = ",".join(c for c in found if c not in ("id", "file_id"))
                db.execute(f"INSERT INTO {table}(file_id,{names}) SELECT ?,{names} FROM {table} WHERE file_id=?",
                           (copy, source))
        # Die neue Nummer ist die höchste, a < b gilt also weiter.
        db.execute("INSERT INTO kept_pairs SELECT CASE a WHEN ? THEN b ELSE a END,? FROM kept_pairs "
                   "WHERE a=? OR b=?", (source, copy, source, source))
        return copy

    def moved(self, old: str, new: str) -> None:
        """Eintrag nach Umbenennen oder Verschieben durch die App mitnehmen."""
        with self._write() as db:
            if db.execute("SELECT 1 FROM files WHERE path=?", (old,)).fetchone():
                db.execute("DELETE FROM files WHERE path=?", (new,))
                db.execute("UPDATE files SET path=?,name=?,missing_since=NULL WHERE path=?",
                           (new, os.path.basename(new), old))
            if db.execute("SELECT 1 FROM imports_open WHERE target=?", (old,)).fetchone():
                db.execute("UPDATE imports_open SET target=?,mount=? WHERE target=?", (new, mount_of(new), old))

    def redated(self, path: str, taken: str) -> None:
        """Neues Aufnahmedatum in der Datei: nur ihren Stand nachführen.

        Das Bild ist dasselbe, Gesichter und Personen bleiben deshalb erhalten.
        """
        stat = os.stat(path)
        with self._write() as db:
            db.execute("UPDATE files SET size=?,mtime_ns=?,taken=?,probe=NULL,digest=NULL "
                       "WHERE path=?", (stat.st_size, stat.st_mtime_ns, taken, path))

    def all_paths(self) -> list[str]:
        """Alle Einträge, auch ausgeblendete und solche außerhalb der Bibliothek."""
        return [r[0] for r in self._all("SELECT path FROM files")]

    def missing(self, days: float = 0) -> list[str]:
        """Dateien, die seit mindestens so vielen Tagen fehlen."""
        return [r[0] for r in self._all("SELECT path FROM files WHERE missing_since<=? ORDER BY path",
                                        (time.time() - days * 86400,))]

    def set_missing(self, paths: list[str]) -> None:
        """Als fehlend merken und ausblenden. Alle Angaben bleiben vorerst erhalten."""
        now = time.time()
        with self._write() as db:
            for part in _chunks(paths):
                db.execute("UPDATE files SET missing_since=? WHERE missing_since IS NULL "
                           f"AND path IN ({_marks(part)})", [now, *part])

    def set_present(self, paths: list[str]) -> None:
        back = set(paths).intersection(self.missing())
        with self._write() as db:
            db.executemany("UPDATE files SET missing_since=NULL WHERE path=?", [(p,) for p in back])

    def forget(self, paths: list[str]) -> int:
        """Einträge fehlender Dateien samt Angaben löschen. Liefert ihre Anzahl."""
        number = 0
        with self._write() as db:
            for part in _chunks(paths):
                number += db.execute("DELETE FROM files WHERE missing_since IS NOT NULL "
                                     f"AND path IN ({_marks(part)})", part).rowcount
            self._drop_empty_persons()
        return number

    def info(self, paths: list[str]) -> dict[str, Info]:
        result: dict[str, Info] = {}
        for part in _chunks(paths):
            tags: dict[int, list[str]] = {}
            for file_id, tag in self._all(
                    "SELECT file_id,tag FROM tags JOIN files ON files.id=file_id "
                    f"WHERE path IN ({_marks(part)}) ORDER BY tag", part):
                tags.setdefault(file_id, []).append(tag)
            in_album = {r[0] for r in self._all(
                "SELECT file_id FROM album_files JOIN files ON files.id=file_id "
                f"WHERE path IN ({_marks(part)})", part)}
            for file_id, path, rating, label, taken, *place in self._all(
                    "SELECT id,path,rating,label,taken,district,city,region,country FROM files "
                    f"WHERE path IN ({_marks(part)})", part):
                place[3] = i18n.country(place[3] or "")
                result[path] = Info(rating, label, tuple(tags.get(file_id, ())), taken,
                                    ", ".join(dict.fromkeys(p for p in place if p)), file_id in in_album)
        return result

    def import_marks(self, file_id: int, rating: int, label: int, tags: list[str]) -> None:
        """Einmal beim Aufnehmen. Bits 1, 2 und 4 schützen auch bewusst geleerte Angaben, 8 merkt den Import."""
        with self._write() as db:
            stars, color, flags = db.execute(
                "SELECT rating,label,xmp_flags FROM files WHERE id=?", (file_id,)).fetchone()
            if flags & 8:
                return
            db.execute("UPDATE files SET rating=?,label=?,xmp_flags=xmp_flags|8 WHERE id=?",
                       (stars if stars or flags & 1 else rating, color if color or flags & 2 else label, file_id))
            if tags and not flags & 4:
                db.executemany("INSERT OR IGNORE INTO tags VALUES(?,?)", [(file_id, tag) for tag in tags])
                self._decide(file_id, tags)

    def xmp_flags(self, path: str) -> int:
        rows = self._all("SELECT xmp_flags FROM files WHERE path=?", (path,))
        return rows[0][0] if rows else 0

    def apply_xmp(self, path: str, values: dict) -> None:
        """Bestätigte Änderungen einer Begleitdatei in einer Transaktion übernehmen."""
        from . import xmp

        def save(db, ids):
            file_id = ids[0]
            for key, value in values.items():
                if key == "keywords":
                    db.executemany("INSERT OR IGNORE INTO tags VALUES(?,?)", [(file_id, t) for t in value])
                    self._decide(file_id, value)
                elif key == "label":
                    db.execute("UPDATE files SET label=?,xmp_flags=xmp_flags|2 WHERE id=?",
                               (xmp.color(value), file_id))
                else:
                    if key == "imageRating":
                        db.execute("UPDATE files SET rating=?,xmp_flags=xmp_flags|1 WHERE id=?",
                                   (xmp.stars(value), file_id))
                    db.execute("INSERT OR REPLACE INTO texts(file_id,field,value,edited) VALUES(?,?,?,1)",
                               (file_id, key, value))
        self._with_ids([path], save)

    def set_rating(self, paths: list[str], rating: int) -> None:
        def save(db, ids):
            for file_id in ids:
                self._rate(db, file_id, rating)
        self._with_ids(paths, save)

    def _rate(self, db, file_id: int, rating: int) -> None:
        db.execute("UPDATE files SET rating=?,xmp_flags=xmp_flags|1 WHERE id=?", (rating, file_id))
        db.execute("UPDATE texts SET value=?,edited=1 WHERE file_id=? AND field='imageRating'",
                   (str(rating), file_id))

    def turns(self) -> dict[str, int]:
        """Alle Dateien, die im Katalog gedreht oder gespiegelt sind."""
        return dict(self._all("SELECT path,turn FROM files WHERE turn!=0"))

    def turn(self, paths: list[str], step: str) -> dict[str, int]:
        """Gezeigtes Bild drehen (``right``, ``left``) oder spiegeln (``mirror``). Liefert die neuen Werte."""
        from . import formats

        def save(db, ids):
            turned = {}
            for file_id in dict.fromkeys(ids):  # jeden Eintrag nur einmal drehen
                old = db.execute("SELECT turn FROM files WHERE id=?", (file_id,)).fetchone()[0]
                turned[file_id] = formats.turn_after(old, step)
                db.execute("UPDATE files SET turn=? WHERE id=?", (turned[file_id], file_id))
            return {path: turned[file_id] for path, file_id in zip(paths, ids)}
        return self._with_ids(paths, save)

    def set_label(self, paths: list[str], label: int) -> None:
        self._with_ids(paths, lambda db, ids: db.executemany(
            "UPDATE files SET label=?,xmp_flags=xmp_flags|2 WHERE id=?", [(label, i) for i in ids]))

    def add_tags(self, paths: list[str], tags: Iterable[str], found: dict[str, _Seen] | None = None) -> None:
        clean = [t.strip() for t in tags if t.strip()]

        def save(db, ids):
            for file_id in ids:
                db.executemany("INSERT OR IGNORE INTO tags VALUES(?,?)",
                               [(file_id, tag) for tag in clean])
                self._decide(file_id, clean)
        self._with_ids(paths, save, found)

    def _decide(self, file_id: int, tags: Iterable[str]) -> None:
        """Was schon als Schlagwort dransteht, nicht mehr vorschlagen, auch nicht nach dem Entfernen."""
        keys = [keywords.KEYS[t.casefold()] for t in tags if t.casefold() in keywords.KEYS]
        self._db.executemany("INSERT INTO suggestions(file_id,key,decided) VALUES(?,?,1) "
                             "ON CONFLICT DO UPDATE SET decided=1", [(file_id, key) for key in keys])

    def remove_tag(self, paths: list[str], tag: str) -> None:
        with self._write() as db:
            for path in paths:
                db.execute("UPDATE files SET xmp_flags=xmp_flags|4 WHERE path=?", (path,))
                db.execute("DELETE FROM tags WHERE tag=? AND file_id="
                           "(SELECT id FROM files WHERE path=?)", (tag, path))

    def all_tags(self) -> list[str]:
        return [r[0] for r in self._all("SELECT DISTINCT tag FROM tags ORDER BY tag")]

    def tag_counts(self) -> list[tuple[str, int, str]]:
        """[(Schlagwort, Anzahl, neueste Datei), …] in alphabetischer Reihenfolge."""
        # Bei MAX() liefert SQLite die übrigen Spalten aus derselben Zeile
        rows = self._all("SELECT tag,COUNT(*),path,MAX(COALESCE(taken,'')) FROM tags "
                         "JOIN files ON files.id=file_id WHERE missing_since IS NULL GROUP BY tag")
        return sorted((row[:3] for row in rows), key=lambda row: unicodedata.normalize("NFKD", row[0].casefold()))  # Ä bei A

    def tagged(self, tag: str) -> list[str]:
        return [r[0] for r in self._all(
            "SELECT path FROM files JOIN tags ON file_id=files.id WHERE tag=? "
            "AND missing_since IS NULL ORDER BY taken DESC, path", (tag,))]

    # --- Vorgeschlagene Schlagwörter ---------------------------------------

    def save_suggestions(self, file_id: int, found: list[tuple[str, float]]) -> None:
        """Offene Vorschläge ersetzen. Schon Entschiedenes bleibt entschieden."""
        with self._write() as db:
            db.execute("DELETE FROM suggestions WHERE file_id=? AND decided=0", (file_id,))
            self._decide(file_id, [r[0] for r in db.execute("SELECT tag FROM tags WHERE file_id=?", (file_id,)).fetchall()])
            db.executemany("INSERT OR IGNORE INTO suggestions(file_id,key,score) VALUES(?,?,?)",
                           [(file_id, key, score) for key, score in found])
            db.execute("UPDATE files SET tags_done=? WHERE id=?", (keywords.VERSION, file_id))

    def suggestions(self, paths: list[str]) -> list[tuple[str, int]]:
        """Offene Vorschläge für diese Dateien: [(Schlüssel, Anzahl Dateien), …], häufigste zuerst."""
        counts, scores = Counter(), Counter()
        for part in _chunks(paths):
            for key, score in self._all("SELECT key,score FROM suggestions JOIN files ON files.id=file_id "
                                        f"WHERE decided=0 AND path IN ({_marks(part)})", part):
                counts[key] += 1
                scores[key] += score
        return sorted(counts.items(), key=lambda c: (-c[1], -scores[c[0]]))

    def suggestion_counts(self) -> list[tuple[str, int, str]]:
        """[(Schlüssel, Anzahl, sicherste Datei), …], häufigste zuerst."""
        scope, args = self._library()
        return [row[:3] for row in self._all(
            "SELECT key,COUNT(*),path,MAX(score) FROM suggestions JOIN files ON files.id=file_id "
            f"WHERE decided=0 AND {scope} GROUP BY key ORDER BY COUNT(*) DESC,key", args)]

    def suggestion_number(self) -> int:
        """Zahl der verschiedenen offenen Vorschläge, auch bei großen Bibliotheken sofort."""
        scope, args = self._library()
        return self._all("SELECT COUNT(*) FROM (SELECT DISTINCT key AS one FROM suggestions WHERE decided=0) "
                         "WHERE EXISTS(SELECT 1 FROM suggestions JOIN files ON files.id=file_id "
                         f"WHERE decided=0 AND key=one AND {scope})", args)[0][0]

    def suggested(self, key: str) -> list[str]:
        """Dateien mit diesem offenen Vorschlag, die sichersten zuerst."""
        scope, args = self._library()
        return [r[0] for r in self._all("SELECT path FROM suggestions JOIN files ON files.id=file_id "
                                        f"WHERE decided=0 AND key=? AND {scope} ORDER BY score DESC,path", [key, *args])]

    def accept_suggestion(self, paths: list[str], key: str) -> int:
        """Vorschlag als Schlagwort übernehmen, nur bei Dateien, für die er offen ist."""
        return self._settle(paths, key, keywords.label(key))

    def reject_suggestion(self, paths: list[str], key: str) -> int:
        return self._settle(paths, key)

    def _settle(self, paths: list[str], key: str, tag: str = "") -> int:
        number = 0
        with self._write() as db:
            for part in _chunks(paths):
                ids = [r[0] for r in db.execute(
                    "SELECT file_id FROM suggestions JOIN files ON files.id=file_id "
                    f"WHERE decided=0 AND key=? AND path IN ({_marks(part)})", [key, *part]).fetchall()]
                db.executemany("UPDATE suggestions SET decided=1 WHERE file_id=? AND key=?", [(i, key) for i in ids])
                if tag:
                    db.executemany("INSERT OR IGNORE INTO tags VALUES(?,?)", [(i, tag) for i in ids])
                number += len(ids)
        return number

    # --- Bibliothek --------------------------------------------------------

    def roots(self) -> list[str]:
        return [r[0] for r in self._all("SELECT path FROM roots ORDER BY path")]

    def add_root(self, path: str) -> None:
        with self._write() as db:
            db.execute("INSERT OR IGNORE INTO roots VALUES(?)", (path,))

    def in_library(self, folder: str) -> bool:
        return within(folder, self.roots())

    def include_root(self, path: str) -> list[str]:
        """Ordner aufnehmen. Darin enthaltene Bibliotheksordner gehen in ihm auf."""
        inner = [r for r in self.roots() if r != path and r.startswith(path.rstrip(os.sep) + os.sep)]
        with self._write():
            self.add_root(path)
            for root in inner:
                self.remove_root(root)
        return inner

    def remove_root(self, path: str) -> None:
        """Ordner nicht mehr indexieren; vorhandene Angaben bleiben erhalten."""
        with self._write() as db:
            db.execute("DELETE FROM roots WHERE path=?", (path,))

    def _library(self) -> tuple[str, list[str]]:
        roots = self.roots()
        if not roots:
            return "0", []
        condition = " OR ".join(["files.path LIKE ? ESCAPE '!'"] * len(roots))
        return f"files.missing_since IS NULL AND ({condition})", [_like(r) for r in roots]

    def inboxes(self) -> dict[str, str]:
        """{Inbox-Ordner: Archiv} der Archive in der Bibliothek. Als eigener Bibliotheksordner ist es keine Inbox."""
        from .archive import store
        roots, result = self.roots(), {}
        for entry in store.archives(self):
            folder = os.path.join(entry.root, *store.sorting(self, entry.id)[0].split("/"))
            if folder not in roots and self.in_library(entry.root):
                result[folder] = entry.root
        return result

    def _gallery(self) -> tuple[str, list[str]]:
        """Bibliothek ohne die Inbox: Dort liegt vieles, was es im Archiv schon gibt."""
        scope, args = self._library()
        for folder in self.inboxes():
            scope += " AND files.path NOT LIKE ? ESCAPE '!'"
            args.append(_like(folder))
        return scope, args

    def in_archive(self, root: str) -> list[tuple[str, int, int, str | None, str | None, int]]:
        """[(Pfad, Größe, Zeit in ns, Aufnahmezeit, Kamera, eingelesen?), …] unter einem Ordner, nach Pfad."""
        return self._all("SELECT path,size,mtime_ns,taken,camera,meta_done FROM files "
                         "WHERE missing_since IS NULL AND path LIKE ? ESCAPE '!' ORDER BY path", (_like(root),))

    def gallery_paths(self) -> list[str]:
        """Was „Alle Medien“ zeigt."""
        return self.library_paths(*self._gallery())

    def count_gallery(self) -> int:
        """Wie viele Dateien „Alle Medien“ zeigt."""
        scope, args = self._gallery()
        return self._all(f"SELECT COUNT(*) FROM files WHERE {scope}", args)[0][0]

    def library_paths(self, where: str = "1", args: Iterable = ()) -> list[str]:
        scope, scope_args = self._library()
        return [r[0] for r in self._all(
            f"SELECT path FROM files WHERE {scope} AND ({where}) ORDER BY taken DESC, path",
            [*scope_args, *args])]

    def in_folder(self, folder: str) -> list[str]:
        """Alles in einem Ordner und seinen Unterordnern."""
        return self.library_paths("files.path LIKE ? ESCAPE '!'", (_like(folder),))

    def folders(self) -> dict[str, dict[str, int]]:
        """Je Bibliotheksordner: Pfad -> Anzahl samt Unterordnern, übergeordnete zuerst."""
        direct = Counter(os.path.dirname(p) for p in self.library_paths())
        result = {}
        for root in self.roots():
            counts = {root: 0}
            for folder, number in direct.items():
                if folder != root and not folder.startswith(root.rstrip(os.sep) + os.sep):
                    continue
                while True:
                    counts[folder] = counts.get(folder, 0) + number
                    if folder == root:
                        break
                    folder = os.path.dirname(folder)
            result[root] = dict(sorted(counts.items(), key=lambda c: c[0].casefold().split(os.sep)))
        return result

    def months(self) -> list[tuple[str, int]]:
        """[('2026-12', Anzahl), …], neueste zuerst. Ohne die Inbox."""
        scope, args = self._gallery()
        return self._all(f"SELECT substr(taken,1,7) m, COUNT(*) FROM files WHERE {scope} "
                         "AND taken IS NOT NULL GROUP BY m ORDER BY m DESC", args)

    def in_period(self, prefix: str) -> list[str]:
        scope, args = self._gallery()
        return self.library_paths(f"{scope} AND substr(taken,1,?)=?", (*args, len(prefix), prefix))

    def on_this_day(self, month_day: str, year: str) -> list[str]:
        return self.library_paths("substr(taken,6,5)=? AND substr(taken,1,4)<?", (month_day, year))

    def places(self) -> list[tuple[str, str, str, int]]:
        """[(Land, Stadt, Stadtteil oder leer, Anzahl), …]"""
        scope, args = self._library()
        return self._all("SELECT country, city, ifnull(district,'') part, COUNT(*) FROM files "
                         f"WHERE {scope} AND country<>'' "
                         "GROUP BY country, city, part ORDER BY country, city, part", args)

    def at_place(self, country: str, city: str | None = None, district: str | None = None) -> list[str]:
        if city is None:
            return self.library_paths("country=?", (country,))
        if district is None:
            return self.library_paths("country=? AND city=?", (country, city))
        return self.library_paths("country=? AND city=? AND district=?", (country, city, district))

    def gear(self) -> list[tuple[str, str, int]]:
        """[(Kamera, Objektiv, Anzahl), …]; leer heißt „keine Angabe“."""
        scope, args = self._library()
        rows = self._all("SELECT camera, lens, COUNT(*) FROM files "
                         f"WHERE {scope} AND camera IS NOT NULL GROUP BY camera, lens", args)

        def order(text: str) -> tuple:  # „9 mm“ vor „16,9 mm“, Leeres ans Ende
            number = re.match(r"\d+(,\d+)?", text)
            return not text, float(number[0].replace(",", ".")) if number else 0, text.casefold()
        return sorted(rows, key=lambda row: (order(row[0]), order(row[1])))

    def count_files(self) -> int:
        """Wie viele Dateien in der Bibliothek sind, auch in der Inbox."""
        scope, args = self._library()
        return self._all(f"SELECT COUNT(*) FROM files WHERE {scope}", args)[0][0]

    def profiles(self) -> list[tuple[str, int]]:
        """[(Bildprofil der Kamera, Anzahl), …], etwa Filmsimulationen von Fujifilm."""
        scope, args = self._library()
        return self._all(f"SELECT profile, COUNT(*) FROM files WHERE {scope} AND profile<>'' "
                         "GROUP BY profile ORDER BY profile COLLATE NOCASE", args)

    def with_profile(self, profile: str) -> list[str]:
        return self.library_paths("profile=?", (profile,))

    def taken_with(self, camera: str, lens: str | None = None) -> list[str]:
        if lens is None:
            return self.library_paths("camera=?", (camera,))
        return self.library_paths("camera=? AND lens=?", (camera, lens))

    def located(self, folder: str = "") -> list[tuple[str, float, float]]:
        """(Pfad, Breite, Länge), neueste zuerst; auf Wunsch nur aus einem Ordner."""
        scope, args = self._library()
        if folder:
            scope, args = f"{scope} AND files.path LIKE ? ESCAPE '!'", [*args, _like(folder)]
        return self._all(f"SELECT path,lat,lon FROM files WHERE {scope} AND lat IS NOT NULL "
                         "ORDER BY taken DESC, path", args)

    # --- Index -------------------------------------------------------------

    def index_state(self, file_id: int) -> tuple[bool, bool, bool, bool, bool, bool, bool]:
        """Was schon erfasst ist: Metadaten, Gesichter, Bildinhalt, Kamera, Vorschläge, Schärfe, Augen."""
        row = self._all("SELECT meta_done,faces_done,clip IS NOT NULL,camera IS NOT NULL,tags_done>=?,"
                        "sharpness IS NOT NULL,NOT EXISTS(SELECT 1 FROM faces WHERE file_id=files.id AND score>0 "
                        "AND eyes IS NULL) FROM files WHERE id=?", (keywords.VERSION, file_id))[0]
        return tuple(map(bool, row))

    def save_sharpness(self, file_id: int, value: float) -> None:
        with self._write() as db:
            db.execute("UPDATE files SET sharpness=? WHERE id=?", (value, file_id))

    def face_boxes(self, file_id: int) -> list[tuple[float, float, float, float]]:
        """Erkannte Gesichter als (x, y, Breite, Höhe) relativ zum Bild."""
        return self._all("SELECT x,y,w,h FROM faces WHERE file_id=? AND score>0", (file_id,))

    def faces_without_eyes(self, file_id: int) -> list[tuple[int, float, float, float, float]]:
        return self._all("SELECT id,x,y,w,h FROM faces WHERE file_id=? AND score>0 AND eyes IS NULL", (file_id,))

    def save_eyes(self, values: list[tuple[int, float]]) -> None:
        with self._write() as db:
            db.executemany("UPDATE faces SET eyes=? WHERE id=?", [(v, i) for i, v in values])

    def blurry_paths(self) -> list[str]:
        return self.library_paths("sharpness>=0 AND sharpness<?", (quality.BLURRY,))

    def closed_eyes_paths(self) -> list[str]:
        return self.library_paths(_CLOSED_EYES, (quality.EYES_CLOSED,))

    def review_counts(self) -> tuple[int, int]:
        """Wie viele Dateien vermutlich unscharf sind und auf wie vielen jemand die Augen zu hat."""
        scope, args = self._library()
        return self._all(f"SELECT COALESCE(SUM(sharpness>=0 AND sharpness<?),0),COALESCE(SUM({_CLOSED_EYES}),0) "
                         f"FROM files WHERE {scope}", (quality.BLURRY, quality.EYES_CLOSED, *args))[0]

    def review_notes(self, path: str) -> tuple[bool, list[str]]:
        """(vermutlich unscharf, Namen derer mit geschlossenen Augen; leer heißt unbenannt)."""
        rows = self._all("SELECT id,sharpness FROM files WHERE path=?", (path,))
        if not rows:
            return False, []
        file_id, value = rows[0]
        names = [r[0] or "" for r in self._all(
            "SELECT persons.name FROM faces LEFT JOIN persons ON persons.id=person_id "
            f"WHERE faces.file_id=? AND {_COUNTED_FACE} ORDER BY x", (file_id, quality.EYES_CLOSED))]
        return quality.is_blurry(value), names

    def save_metadata(self, file_id: int, taken: str, lat, lon, dhash: bytes | None) -> None:
        with self._write() as db:
            if lat is not None:  # GPS aus der Datei ersetzt einen von Hand gesetzten Ort
                db.execute("DELETE FROM placed WHERE file_id=?", (file_id,))
            elif row := db.execute("SELECT lat,lon FROM placed WHERE file_id=?", (file_id,)).fetchone():
                lat, lon = row
            if row := db.execute("SELECT taken,original FROM retimed WHERE file_id=?", (file_id,)).fetchone():
                if taken in row:  # Datei unverändert oder schon korrigiert: Korrektur gilt weiter
                    taken = row[0]
                else:  # anderswo geändert: Die Datei hat recht
                    db.execute("DELETE FROM retimed WHERE file_id=?", (file_id,))
            db.execute("UPDATE files SET taken=?,lat=?,lon=?,dhash=?,district=NULL,city=NULL,region=NULL,"
                       "country=NULL,meta_done=1 WHERE id=?", (taken, lat, lon, dhash, file_id))

    def save_file_texts(self, file_id: int, texts: dict[str, str]) -> None:
        """Bildtexte aus der Datei merken; hier geänderte bleiben."""
        with self._write() as db:
            db.execute("DELETE FROM texts WHERE file_id=? AND edited=0", (file_id,))
            db.executemany("INSERT OR IGNORE INTO texts(file_id,field,value) VALUES(?,?,?)",
                           [(file_id, key, value) for key, value in texts.items() if value])

    def texts(self, paths: list[str]) -> dict[str, dict[str, str]]:
        """Bildtexte je Datei. Was hier geändert wurde, gilt vor dem aus der Datei.

        Ein leerer Wert heißt: hier gelöscht, auch wenn die Datei einen hat.
        """
        result: dict[str, dict[str, str]] = {}
        for part in _chunks(paths):
            for path, key, value in self._all(
                    "SELECT path,field,value FROM texts JOIN files ON files.id=file_id "
                    f"WHERE (value<>'' OR edited=1) AND path IN ({_marks(part)})", part):
                result.setdefault(path, {})[key] = value
        return result

    def set_text(self, paths: list[str], key: str, value: str) -> None:
        """Einen Bildtext setzen; leer löscht ihn, auch wenn er in der Datei steht."""
        value = value.strip()

        def save(db, ids):
            if key == "imageRating" and value in ("", "0", "1", "2", "3", "4", "5"):
                for file_id in ids:
                    self._rate(db, file_id, int(value or 0))
            db.executemany("INSERT INTO texts VALUES(?,?,?,1) ON CONFLICT DO UPDATE SET value=excluded.value,edited=1",
                           [(file_id, key, value) for file_id in ids])
        self._with_ids(paths, save)

    def apply_iptc_template(self, changes, found: dict[str, _Seen] | None = None) -> None:
        """Die bestätigten Felder zusammen speichern. Bei Änderungen seit der Vorschau alles abbrechen."""
        paths = list(dict.fromkeys(change.path for change in changes))

        def save(db, ids):
            numbers = dict(zip(paths, ids))
            wanted, seen, current = {}, {}, {}
            for change in changes:
                key = numbers[change.path], change.field
                wanted[key] = change.after
                seen.setdefault(key, []).append(change.catalog_value)
                row = db.execute("SELECT value FROM texts WHERE file_id=? AND field=? AND (value<>'' OR edited=1)",
                                 key).fetchone()
                current[key] = row[0] if row else None
            # Abbrechen, wenn etwas ungesehen ersetzt würde. Bei zwei Pfaden für denselben Eintrag reicht es, wenn die
            # Vorschau den Stand bei einem gezeigt hat. Steht schon der neue Wert da, geht nichts verloren.
            for key, value in current.items():
                if value not in seen[key] and value != wanted[key]:
                    return False
            db.executemany("INSERT INTO texts VALUES(?,?,?,1) ON CONFLICT DO UPDATE SET value=excluded.value,edited=1",
                           [(*key, value) for key, value in wanted.items()])
            return True

        # Erst eintragen, dann vergleichen: Ein mitgewanderter oder kopierter Eintrag bringt Bildtexte mit. Die
        # dürfen nicht ungesehen ersetzt werden. Der Eintrag bleibt, damit die neu geöffnete Vorschau sie zeigt.
        if not self._with_ids(paths, save, found):
            raise ValueError(tr("Die Bildtexte haben sich geändert. Öffne die Vorschau erneut."))

    def text_values(self, key: str) -> list[str]:
        """Alle bisher vergebenen Werte eines Bildtexts, zum Vervollständigen."""
        return [r[0] for r in self._all("SELECT DISTINCT value FROM texts WHERE field=? AND value<>'' "
                                        "ORDER BY value COLLATE NOCASE", (key,))]

    def save_gear(self, file_id: int, camera: str, lens: str, profile: str = "") -> None:
        with self._write() as db:
            db.execute("UPDATE files SET camera=?,lens=?,profile=? WHERE id=?", (camera, lens, profile, file_id))

    def save_clip(self, file_id: int, vector: np.ndarray) -> None:
        with self._write() as db:
            db.execute("UPDATE files SET clip=? WHERE id=?",
                       (vector.astype(np.float16).tobytes(), file_id))

    def face_number(self, file_id: int) -> int:
        """Zahl der erkannten Gesichter, ohne Einträge von Hand."""
        return self._all("SELECT COUNT(*) FROM faces WHERE file_id=? AND score>0", (file_id,))[0][0]

    def save_faces(self, file_id: int, faces) -> None:
        """Erkannte Gesichter ersetzen. Wer auf der Datei schon zugeordnet war, bleibt es."""
        with self._write() as db:
            old = db.execute("SELECT embedding,person_id,rejected FROM faces WHERE file_id=? AND score>0 "
                             "AND (person_id IS NOT NULL OR rejected=1)", (file_id,)).fetchall()
            known: dict[int, tuple] = {}
            if old and faces:
                similarity = (np.stack([f.embedding for f in faces])
                              @ np.stack([np.frombuffer(row[0], dtype=np.float32) for row in old]).T)
                while similarity.max() >= SAME_PERSON:  # ähnlichste Paare zuerst, jedes Gesicht einmal
                    new, before = np.unravel_index(similarity.argmax(), similarity.shape)
                    known[int(new)] = old[before][1:]
                    similarity[new, :] = similarity[:, before] = -1
            # Von Hand eingetragene Personen (score 0) bleiben
            db.execute("DELETE FROM faces WHERE file_id=? AND score>0", (file_id,))
            db.executemany(
                "INSERT INTO faces(file_id,x,y,w,h,score,embedding,person_id,rejected) "
                "VALUES(?,?,?,?,?,?,?,?,?)",
                [(file_id, *f.box, f.score, f.embedding.astype(np.float32).tobytes(),
                  *known.get(n, (None, 0))) for n, f in enumerate(faces)])
            db.execute("UPDATE files SET faces_done=1 WHERE id=?", (file_id,))

    def unlocated(self, folder: str = "") -> list[str]:
        """Lesbare Fotos und Videos ohne Ort, nach Aufnahmezeit; auf Wunsch nur aus einem Ordner."""
        scope, args = self._library()
        if folder:
            scope, args = f"{scope} AND files.path LIKE ? ESCAPE '!'", [*args, _like(folder)]
        return [path for path, in self._all(f"SELECT path FROM files WHERE {scope} AND lat IS NULL "
                                             "AND meta_done=1 AND dhash IS NOT NULL ORDER BY taken IS NULL, taken, path", args)]

    def placed(self, paths: list[str]) -> set[str]:
        """Welche dieser Dateien einen von Hand gesetzten Ort haben."""
        found = set()
        for part in _chunks(paths):
            found.update(path for path, in self._all(
                f"SELECT path FROM placed JOIN files ON files.id=file_id WHERE path IN ({_marks(part)})", part))
        return found

    def set_location(self, paths: list[str], lat: float, lon: float) -> list[str]:
        """Ort von Hand setzen. Dateien mit GPS aus der Kamera bleiben, wie sie sind. Liefert die geänderten."""
        changed = []
        with self._write() as db:
            for path in paths:
                row = db.execute("SELECT id,lat IS NULL OR id IN (SELECT file_id FROM placed) FROM files "
                                 "WHERE path=?", (path,)).fetchone()
                if row and row[1]:
                    db.execute("INSERT OR REPLACE INTO placed VALUES(?,?,?)", (row[0], lat, lon))
                    db.execute("UPDATE files SET lat=?,lon=?,district=NULL,city=NULL,region=NULL,country=NULL WHERE id=?",
                               (lat, lon, row[0]))
                    changed.append(path)
        return changed

    def clear_location(self, paths: list[str]) -> list[str]:
        """Von Hand gesetzten Ort wieder entfernen; GPS aus der Kamera bleibt. Liefert die geänderten."""
        changed = []
        with self._write() as db:
            for path in paths:
                row = db.execute("SELECT id FROM files WHERE path=? AND id IN (SELECT file_id FROM placed)",
                                 (path,)).fetchone()
                if row:
                    db.execute("DELETE FROM placed WHERE file_id=?", row)
                    db.execute("UPDATE files SET lat=NULL,lon=NULL,district=NULL,city=NULL,region=NULL,country=NULL "
                               "WHERE id=?", row)
                    changed.append(path)
        return changed

    # --- Eingelesene Speicherkarten ------------------------------------------------------------------------------------

    def imported(self, card: str) -> set[tuple[str, int, int]]:
        """(Pfad auf der Karte, Größe, Zeit) der schon eingelesenen Dateien dieser Karte."""
        return {tuple(row) for row in self._all("SELECT path,size,mtime_ns FROM imports WHERE card=?", (card,))}

    def import_sums(self, folder: str) -> dict[str, tuple[int, int, str]]:
        """{Ziel: (Größe, Zeit in ns, SHA-256)} der von Karten in diesen Ordner kopierten Dateien."""
        return {row[0]: tuple(row[1:]) for row in self._all(
            "SELECT target,size,mtime_ns,sha256 FROM imports WHERE target LIKE ? ESCAPE '!' ORDER BY at", (_like(folder),))}

    def record_import(self, card: str, path: str, size: int, mtime_ns: int, sha256: str, target: str) -> None:
        with self._write() as db:
            db.execute("INSERT OR REPLACE INTO imports VALUES(?,?,?,?,?,?,?)",
                       (card, path, size, mtime_ns, sha256, target, time.time()))

    def open_imports(self, card: str) -> dict[tuple[str, int, int], OpenImport]:
        """Begonnene Dateien dieser Karte: (Pfad, Größe, Zeit) → Stand."""
        return {tuple(row[:3]): OpenImport(*row[3:6], bool(row[6])) for row in self._all(
            "SELECT path,size,mtime_ns,target,mount,relative,copied FROM imports_open WHERE card=?", (card,))}

    def open_import(self, card: str, key: tuple[str, int, int], target: str, relative: str, copied: bool) -> None:
        with self._write() as db:
            db.execute("INSERT OR REPLACE INTO imports_open VALUES(?,?,?,?,?,?,?,?)",
                       (card, *key, target, mount_of(target), relative, copied))

    def close_imports(self, card: str, keys: list[tuple[str, int, int]]) -> None:
        with self._write() as db:
            db.executemany("DELETE FROM imports_open WHERE card=? AND path=? AND size=? AND mtime_ns=?",
                           [(card, *key) for key in keys])

    # --- Korrigierte Aufnahmezeiten ------------------------------------------------------------------------------------

    def retime(self, changes: dict[str, tuple[datetime, str]]) -> list[str]:
        """Aufnahmezeit im Katalog korrigieren: Pfad → (neue Ortszeit, Abstand). Liefert die geänderten.

        Die erste ursprüngliche Zeit bleibt für die Rücknahme, auch nach mehreren Korrekturen.
        """
        changed = []
        with self._write() as db:
            for path, (taken, offset) in changes.items():
                row = db.execute("SELECT id,taken FROM files WHERE path=? AND taken IS NOT NULL", (path,)).fetchone()
                if not row:
                    continue
                value = taken.isoformat(" ", "seconds")
                db.execute("INSERT INTO retimed(file_id,taken,original,offset) VALUES(?,?,?,?) "
                           "ON CONFLICT(file_id) DO UPDATE SET taken=excluded.taken,offset=excluded.offset",
                           (row[0], value, row[1], offset))
                db.execute("UPDATE files SET taken=? WHERE id=?", (value, row[0]))
                changed.append(path)
        return changed

    def retimed(self, paths: list[str]) -> dict[str, Retimed]:
        result = {}
        for part in _chunks(paths):
            for path, taken, original, offset, written, file_offset in self._all(
                    "SELECT path,r.taken,original,offset,written,file_offset FROM retimed r "
                    f"JOIN files ON files.id=file_id WHERE path IN ({_marks(part)})", part):
                result[path] = Retimed(datetime.fromisoformat(taken), datetime.fromisoformat(original), offset,
                                       bool(written), file_offset)
        return result

    def mark_written(self, path: str, written: bool, file_offset: str = "") -> None:
        with self._write() as db:
            db.execute("UPDATE retimed SET written=?,file_offset=? WHERE file_id=(SELECT id FROM files WHERE path=?)",
                       (int(written), file_offset, path))

    def undo_retime(self, paths: list[str]) -> list[str]:
        """Korrektur zurücknehmen; die ursprüngliche Zeit gilt wieder. Dateien zurückschreiben muss der Aufrufer vorher."""
        changed = []
        with self._write() as db:
            for path in paths:
                row = db.execute("SELECT file_id,original FROM retimed JOIN files ON files.id=file_id WHERE path=?",
                                 (path,)).fetchone()
                if row:
                    db.execute("UPDATE files SET taken=? WHERE id=?", (row[1], row[0]))
                    db.execute("DELETE FROM retimed WHERE file_id=?", (row[0],))
                    changed.append(path)
        return changed

    def corrected(self, sources: list) -> list:
        """`batch.Source` mit korrigierten Aufnahmezeiten, damit Ordnen und Einsortieren sie nutzen."""
        from dataclasses import replace
        fixed = self.retimed([s.path for s in sources])
        return [replace(s, taken=fixed[s.path].taken, has_time=True, dated=True) if s.path in fixed else s
                for s in sources]

    def location(self, path: str) -> tuple[float, float] | None:
        rows = self._all("SELECT lat,lon FROM files WHERE path=? AND lat IS NOT NULL", (path,))
        return rows[0] if rows else None

    def without_place(self, renew: bool = True) -> list[tuple[int, float, float]]:
        """Dateien mit Koordinaten ohne Ort. Mit ``renew`` auch solche, deren Ort vor 0.40.0 bestimmt wurde."""
        return self._all("SELECT id,lat,lon FROM files WHERE lat IS NOT NULL "
                         f"AND (country IS NULL{' OR district IS NULL' if renew else ''})")

    def save_place(self, file_id: int, city: str, region: str, country: str, district: str = "",
                   at: tuple[float, float] | None = None) -> None:
        """Mit ``at`` nur, wenn die Datei noch dort liegt: Der Ort kann inzwischen geändert oder entfernt sein."""
        with self._write() as db:
            db.execute("UPDATE files SET city=?,region=?,country=?,district=? WHERE id=?"
                       + (" AND lat=? AND lon=?" if at else ""),
                       (city, region, country, district, file_id, *(at or ())))

    def hashes(self) -> list[tuple[str, bytes]]:
        scope, args = self._library()
        return self._all(f"SELECT path,dhash FROM files WHERE {scope} AND dhash IS NOT NULL "
                         "ORDER BY path", args)

    def video_prints(self) -> dict[str, tuple[bytes | None, bytes | None]]:
        """Je Datei die Fingerabdrücke für den Videovergleich: Schlüsselbilder, dichte Folge."""
        scope, args = self._library()
        return {path: (keys, frames) for path, keys, frames in self._all(
            f"SELECT path,video_keys,video_frames FROM files WHERE {scope}", args)}

    def save_video_print(self, path: str, *, keys: bytes | None = None, frames: bytes | None = None) -> None:
        with self._write() as db:
            db.execute("UPDATE files SET video_keys=COALESCE(?,video_keys),"
                       "video_frames=COALESCE(?,video_frames) WHERE path=?", (keys, frames, path))

    def fingerprints(self) -> list[tuple]:
        """(id, path, size, mtime_ns, probe, digest) aller nicht leeren Dateien."""
        scope, args = self._library()
        return self._all("SELECT id,path,size,mtime_ns,probe,digest FROM files "
                         f"WHERE {scope} AND size>0 ORDER BY path", args)

    def save_fingerprint(self, file_id: int, size: int, mtime_ns: int, *,
                         probe: bytes | None = None, digest: bytes | None = None) -> None:
        """Nur speichern, wenn der Eintrag noch denselben Dateistand beschreibt."""
        with self._write() as db:
            db.execute("UPDATE files SET probe=COALESCE(?,probe),digest=COALESCE(?,digest) "
                       "WHERE id=? AND size=? AND mtime_ns=?",
                       (probe, digest, file_id, size, mtime_ns))

    def notes(self, paths: list[str]) -> dict[str, set[tuple]]:
        """Von Hand vergebene Angaben je Datei: Bewertung, Farbe, Schlagwörter, Alben, geänderte Bildtexte, Ort."""
        result: dict[str, set[tuple]] = {}
        for path, info in self.info(paths).items():
            result[path] = {("tag", tag.casefold()) for tag in info.tags}
            if info.rating:
                result[path].add(("rating", info.rating))
            if info.label:
                result[path].add(("label", info.label))
        for part in _chunks(paths):
            for path, album_id in self._all(
                    "SELECT path,album_id FROM album_files JOIN files ON files.id=file_id "
                    f"WHERE path IN ({_marks(part)})", part):
                result[path].add(("album", album_id))
            for path, key, value in self._all(
                    "SELECT path,field,value FROM texts JOIN files ON files.id=file_id "
                    f"WHERE edited=1 AND value<>'' AND path IN ({_marks(part)})", part):
                result[path].add(("text", key, value.casefold()))
            for path, lat, lon in self._all(
                    "SELECT path,placed.lat,placed.lon FROM placed JOIN files ON files.id=file_id "
                    f"WHERE path IN ({_marks(part)})", part):
                result[path].add(("place", round(lat, 5), round(lon, 5)))
        return result

    def keep_all(self, paths: list[str]) -> None:
        """Diese ähnlichen Dateien nicht mehr gemeinsam als Duplikate melden."""
        def save(db, ids):
            ids = sorted(set(ids))
            db.executemany("INSERT OR IGNORE INTO kept_pairs VALUES(?,?)",
                           [(a, b) for i, a in enumerate(ids) for b in ids[i + 1:]])
        self._with_ids(paths, save)

    def kept_pairs(self) -> set[frozenset[str]]:
        return {frozenset(row) for row in self._all(
            "SELECT x.path,y.path FROM kept_pairs JOIN files x ON x.id=a JOIN files y ON y.id=b")}

    def forget_kept_pairs(self) -> None:
        with self._write() as db:
            db.execute("DELETE FROM kept_pairs")

    def inherit_notes(self, target: str, sources: list[str]) -> None:
        """Angaben gelöschter Kopien übernehmen, ohne vorhandene zu ersetzen."""
        def save(db, ids):
            file_id = ids[0]
            for path in sources:
                row = db.execute("SELECT id,rating,label FROM files WHERE path=?", (path,)).fetchone()
                if not row or row[0] == file_id:
                    continue
                db.execute("UPDATE files SET rating=CASE rating WHEN 0 THEN ? ELSE rating END,"
                           "label=CASE label WHEN 0 THEN ? ELSE label END WHERE id=?",
                           (row[1], row[2], file_id))
                db.execute("INSERT OR IGNORE INTO tags SELECT ?,tag FROM tags WHERE file_id=?",
                           (file_id, row[0]))
                self._decide(file_id, [r[0] for r in db.execute("SELECT tag FROM tags WHERE file_id=?", (file_id,)).fetchall()])
                db.execute("INSERT OR IGNORE INTO album_files SELECT album_id,? FROM album_files "
                           "WHERE file_id=?", (file_id, row[0]))
                # Bildtexte nur übernehmen, wo hier noch keiner steht
                # als hier geändert, sonst verschwänden sie beim nächsten Einlesen der behaltenen Datei
                db.execute("INSERT OR IGNORE INTO texts SELECT ?,field,value,1 FROM texts "
                           "WHERE file_id=? AND value<>''", (file_id, row[0]))
                # Von Hand gesetzten Ort nur, wo hier noch keiner ist
                if db.execute("SELECT lat IS NULL FROM files WHERE id=?", (file_id,)).fetchone()[0]:
                    db.execute("INSERT OR IGNORE INTO placed SELECT ?,lat,lon FROM placed WHERE file_id=?",
                               (file_id, row[0]))
                    db.execute("UPDATE files SET lat=(SELECT lat FROM placed WHERE file_id=?),"
                               "lon=(SELECT lon FROM placed WHERE file_id=?),district=NULL,city=NULL,region=NULL,country=NULL "
                               "WHERE id=? AND EXISTS(SELECT 1 FROM placed WHERE file_id=?)",
                               (file_id, file_id, file_id, file_id))
        self._with_ids([target], save)

    def find(self, query) -> list[str]:
        """Dateien, auf die alle Felder einer Suche (`query.Query`) passen, neueste zuerst."""
        from . import formats, query as search
        condition, args = search.where(query)
        wanted, unwanted = search.kinds(query)
        folders = search.folders(query)
        roots = self.roots()

        def inside(path: str) -> set[str]:
            """Ordnernamen unterhalb des Bibliotheksordners, in dem die Datei liegt."""
            root = max((r for r in roots if path.startswith(r.rstrip(os.sep) + os.sep)), key=len, default="")
            return {_fold(part) for part in os.path.relpath(os.path.dirname(path), root or "/").split(os.sep)}
        return [path for path in self.library_paths(condition, args)
                if (not wanted or formats.kind(path) in wanted) and formats.kind(path) not in unwanted
                and all((name in inside(path)) != negated for name, negated in folders)]

    def search_vector(self, vector: np.ndarray, limit: int = 200, among: Iterable[str] | None = None) -> list[str]:
        """Pfade nach Ähnlichkeit zum CLIP-Vektor, beste zuerst; auf Wunsch nur unter `among`."""
        scope, args = self._library()
        rows = self._all(f"SELECT path,clip FROM files WHERE {scope} AND clip IS NOT NULL", args)
        if among is not None:
            among = set(among)
            rows = [row for row in rows if row[0] in among]
        if not rows:
            return []
        matrix = np.frombuffer(b"".join(r[1] for r in rows), dtype=np.float16)
        scores = matrix.reshape(len(rows), -1).astype(np.float32) @ vector
        return [rows[i][0] for i in np.argsort(-scores)[:limit]]

    def clip_vector(self, path: str) -> np.ndarray | None:
        rows = self._all("SELECT clip FROM files WHERE path=? AND clip IS NOT NULL", (path,))
        return np.frombuffer(rows[0][0], dtype=np.float16).astype(np.float32) if rows else None

    # --- Alben -------------------------------------------------------------

    def album_tree(self) -> list[Album]:
        """Alle Sammlungen, übergeordnete vor ihren Unterordnungen, je Ebene nach Namen.

        `count` zählt die Dateien der Sammlung samt aller darin liegenden, jede nur einmal."""
        rows = self._all("SELECT id,name,parent FROM albums")
        members: dict[int, set[int]] = {}
        for album_id, file_id in self._all("SELECT album_id,file_id FROM album_files JOIN files ON files.id=file_id "
                                           "WHERE missing_since IS NULL"):
            members.setdefault(album_id, set()).add(file_id)
        children: dict[int | None, list[tuple[int, str]]] = {}
        for album_id, name, parent in rows:
            children.setdefault(parent, []).append((album_id, name))
        result: list[Album] = []

        def walk(parent: int | None, path: str, depth: int) -> set[int]:
            below: set[int] = set()
            for album_id, name in sorted(children.get(parent, []), key=lambda c: (c[1].casefold(), c[1])):
                full = f"{path} › {name}" if path else name
                album = Album(album_id, name, parent, full, depth)
                result.append(album)
                files = members.get(album_id, set()) | walk(album_id, full, depth + 1)
                album.count = len(files)
                below |= files
            return below
        walk(None, "", 0)
        return result

    def albums(self) -> list[tuple[int, str, int]]:
        """Alle Sammlungen als (Nummer, ganzer Name wie „Thailand › Bangkok“, Anzahl samt Unterordnungen)."""
        return [(a.id, a.path, a.count) for a in self.album_tree()]

    def create_album(self, name: str, parent: int | None = None) -> int:
        """Sammlung anlegen, gibt es den Namen auf dieser Ebene schon, die vorhandene nehmen."""
        with self._write() as db:
            db.execute("INSERT OR IGNORE INTO albums(name,parent) VALUES(?,?)", (name, parent))
            return db.execute("SELECT id FROM albums WHERE name=? AND parent IS ?", (name, parent)).fetchone()[0]

    def rename_album(self, album_id: int, name: str) -> bool:
        """Umbenennen; False, wenn es auf derselben Ebene schon eine Sammlung mit dem Namen gibt."""
        with self._write() as db:
            try:
                db.execute("UPDATE albums SET name=? WHERE id=?", (name, album_id))
            except sqlite3.IntegrityError:
                return False
            return True

    def move_album(self, album_id: int, parent: int | None) -> bool:
        """In eine andere Sammlung oder mit None nach oben legen. False, wenn das nicht geht:
        in sich selbst oder eine eigene Unterordnung, oder dort gibt es den Namen schon."""
        if parent is not None and parent in self._album_subtree(album_id):
            return False
        with self._write() as db:
            try:
                db.execute("UPDATE albums SET parent=? WHERE id=?", (parent, album_id))
            except sqlite3.IntegrityError:
                return False
            return True

    def delete_album(self, album_id: int) -> None:
        """Sammlung samt der darin liegenden löschen. Die Dateien bleiben."""
        with self._write() as db:
            db.execute("DELETE FROM albums WHERE id=?", (album_id,))

    def add_to_album(self, album_id: int, paths: list[str], found: dict[str, _Seen] | None = None) -> None:
        self._with_ids(paths, lambda db, ids: db.executemany(
            "INSERT OR IGNORE INTO album_files VALUES(?,?)", [(album_id, i) for i in ids]), found)

    def remove_from_album(self, album_id: int, paths: list[str]) -> None:
        """Aus der Sammlung und allen darin liegenden nehmen, sonst blieben sie in ihr sichtbar."""
        subtree = self._album_subtree(album_id)
        with self._write() as db:
            for path in paths:
                db.execute(f"DELETE FROM album_files WHERE album_id IN ({_marks(subtree)}) AND file_id="
                           "(SELECT id FROM files WHERE path=?)", (*subtree, path))

    def album_paths(self, album_id: int) -> list[str]:
        """Dateien der Sammlung samt aller darin liegenden."""
        subtree = self._album_subtree(album_id)
        return [r[0] for r in self._all(
            "SELECT path FROM files WHERE missing_since IS NULL AND id IN "
            f"(SELECT file_id FROM album_files WHERE album_id IN ({_marks(subtree)})) "
            "ORDER BY taken, path", subtree)]

    def _album_subtree(self, album_id: int) -> list[int]:
        return [r[0] for r in self._all(
            "WITH RECURSIVE sub(id) AS (SELECT ? UNION SELECT albums.id FROM albums JOIN sub ON albums.parent=sub.id) "
            "SELECT id FROM sub", (album_id,))]

    # --- Workflows ---------------------------------------------------------

    def workflows(self) -> list[tuple[int, str]]:
        return self._all("SELECT id,name FROM workflows ORDER BY name COLLATE NOCASE,id")

    def workflow_steps(self, workflow_id: int) -> tuple[Step, ...]:
        return tuple(Step(kind, album if kind == "album" else value)
                     for kind, value, album in self._all(
                         "SELECT kind,value,album_id FROM workflow_steps WHERE workflow_id=? ORDER BY position",
                         (workflow_id,)))

    def save_workflow(self, workflow_id: int | None, name: str, steps: tuple[Step, ...]) -> int:
        with self._write() as db:
            if workflow_id is None:
                workflow_id = db.execute("INSERT INTO workflows(name) VALUES(?)", (name,)).lastrowid
            elif not db.execute("UPDATE workflows SET name=? WHERE id=?", (name, workflow_id)).rowcount:
                raise ValueError(tr("Der gespeicherte Workflow fehlt."))
            db.execute("DELETE FROM workflow_steps WHERE workflow_id=?", (workflow_id,))
            db.executemany("INSERT INTO workflow_steps VALUES(?,?,?,?,?)",
                           [(workflow_id, i, step.kind, None if step.kind == "album" else step.value,
                             step.value if step.kind == "album" else None) for i, step in enumerate(steps)])
            return workflow_id

    def delete_workflow(self, workflow_id: int) -> None:
        with self._write() as db:
            db.execute("DELETE FROM workflows WHERE id=?", (workflow_id,))

    def preview_workflow(self, selected: tuple[str, ...], steps: tuple[Step, ...]) -> Preview:
        available = [path for path in dict.fromkeys(selected) if os.path.isfile(path)]
        self._read_for_steps(available, steps)
        planned = self._plan_templates(available, steps) | self._plan_archive(available, steps)
        with self._lock:
            return self._workflow_preview(selected, available, steps, planned)

    def execute_workflow(self, selected: tuple[str, ...], steps: tuple[Step, ...], preview: Preview) -> bool:
        available = [path for path in dict.fromkeys(selected) if os.path.isfile(path)]
        if any(step.kind == "iptc" for step in steps):
            # Vor der Sperre eintragen, wie in `apply_iptc_template`: Weicht dann etwas ab, ist die Vorschau überholt.
            self._with_ids(available, lambda db, ids: None)
        self._read_for_steps(available, steps)
        planned = self._plan_templates(available, steps) | self._plan_archive(available, steps)
        found = self._look_up(available)  # vor der Sperre: Unter ihr wird keine Datei abgefragt
        try:
            with self._write():
                if self._workflow_preview(selected, available, steps, planned) != preview:
                    return False
                for effect in preview.effects:
                    if effect.step.kind == "album" and effect.paths:
                        self.add_to_album(effect.step.value, list(effect.paths), found)
                    elif effect.step.kind == "tag" and effect.paths:
                        self.add_tags(list(effect.paths), [effect.step.value], found)
                    elif effect.step.kind == "iptc" and effect.changes:
                        self.apply_iptc_template(list(effect.changes), found)
        except _Stale:
            return False  # Katalog inzwischen anders: wie bei geänderter Vorschau
        return True

    def _plan_templates(self, paths: list[str], steps: tuple[Step, ...]) -> dict[Step, list]:
        """Änderungen jeder IPTC-Vorlage für alle Dateien, vorab und außerhalb der Sperre: Sie liest Dateien."""
        from . import iptc_templates
        return {step: iptc_templates.plan(self, paths, workflows.load_template(step.value)[1])
                for step in steps if step.kind == "iptc" and step.valid()}

    def _plan_archive(self, paths: list[str], steps: tuple[Step, ...]) -> dict[Step, object]:
        """Einsortier-Plan je Baustein „Ins Archiv einsortieren“, vorab und außerhalb der Sperre: Er liest Dateien."""
        from .archive import checks
        from .remediation import sorting
        result = {}
        for step in steps:
            if step.kind == "archive" and step.valid():
                try:
                    result[step] = sorting.plan(self, step.value, paths, [str(self.path.parent)])
                except (checks.ArchiveError, KeyError, OSError) as error:
                    raise ValueError(tr("Archiv nicht bereit: {problem}",
                                        problem=error.args[0] if error.args else str(error))) from error
        return result

    def _workflow_preview(self, selected: tuple[str, ...], available: list[str], steps: tuple[Step, ...],
                          planned: dict[Step, list] | None = None) -> Preview:
        if not all(step.valid() for step in steps):
            raise ValueError(tr("Vervollständige zuerst alle Bausteine."))
        if sum(step.kind in workflows.MOVES for step in steps) > 1:
            raise ValueError(tr("Ein Workflow kann nur einmal verschieben."))
        info = self.info(available)
        facts = self._facts(available, info) if any(s.kind in ("filter", "move") for s in steps) else {}
        ratings = {path: item.rating for path, item in info.items()}
        effects = []
        paths = available
        additions: dict[Step, set[str]] = {}
        # SQLite vergleicht Schlagwörter mit NOCASE nur bei ASCII ohne Groß- und Kleinschreibung.
        ascii_lower = str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz")
        for step in steps:
            if step.kind == "rating":
                paths = [path for path in paths if ratings.get(path, 0) >= step.value]
                effects.append(Effect(step, tuple(paths)))
                continue
            if step.kind == "filter":
                conditions = workflows.load_conditions(step.value)
                paths = [path for path in paths if workflows.matches(conditions, facts[path])]
                effects.append(Effect(step, tuple(paths)))
                continue
            if step.kind == "move":
                effects.append(_move_effect(self, step, paths, facts))
                continue
            if step.kind == "archive":
                effects.append(_archive_effect(step, paths, (planned or {})[step]))
                continue
            if step.kind == "iptc":
                current = set(paths)
                changes = tuple(c for c in (planned or {}).get(step, ()) if c.path in current)
                changed = tuple(dict.fromkeys(c.path for c in changes))
                effects.append(Effect(step, changed, len(paths) - len(changed), changes=changes))
                continue
            key = step
            if step.kind == "album":
                if not self._all("SELECT 1 FROM albums WHERE id=?", (step.value,)):
                    raise ValueError(tr("Die gewählte Sammlung fehlt."))
                existing = {row[0] for part in _chunks(paths) for row in self._all(
                    "SELECT path FROM album_files JOIN files ON files.id=file_id "
                    f"WHERE album_id=? AND path IN ({_marks(part)})", (step.value, *part))}
            else:
                tag = step.value.strip().translate(ascii_lower)
                key = Step("tag", tag)
                existing = {path for path in paths if path in info and
                            any(value.translate(ascii_lower) == tag for value in info[path].tags)}
            earlier = additions.setdefault(key, set())
            added = tuple(path for path in paths if path not in existing and path not in earlier)
            earlier.update(added)
            effects.append(Effect(step, added, len(paths) - len(added)))
        return Preview(len(selected), len(set(selected)) - len(available), tuple(effects))

    def _read_for_steps(self, paths: list[str], steps: tuple[Step, ...]) -> None:
        """Aufnahmedaten vorab lesen, außerhalb der Katalogsperre: Das dauert beim ersten Mal.

        „Verschieben“ braucht sie für alle Dateien, Bedingungen nur für noch nicht erfasste.
        """
        from . import organize
        if any(step.kind == "move" for step in steps):
            organize.sources(paths)
        elif any(step.kind == "filter" for step in steps):
            organize.sources(self._unread(paths))

    def _unread(self, paths: list[str]) -> list[str]:
        known = {row[0] for part in _chunks(paths) for row in self._all(
            f"SELECT path FROM files WHERE meta_done=1 AND camera IS NOT NULL AND path IN ({_marks(part)})", part)}
        return [path for path in paths if path not in known]

    def _facts(self, paths: list[str], info: dict[str, Info]) -> dict[str, workflows.Facts]:
        """Angaben für Bedingungen aus dem Katalog; noch nicht erfasste Dateien liest `_read_for_steps` vorab."""
        from . import formats, organize
        gear = {path: (camera or "", lens or "") for part in _chunks(paths) for path, camera, lens in self._all(
            f"SELECT path,camera,lens FROM files WHERE path IN ({_marks(part)})", part)}
        unread = self._unread(paths)
        read = {source.path: source for source in organize.sources(unread)}
        texts = self.texts(paths)
        result = {}
        for path in paths:
            item = info.get(path, Info())
            year = int(item.taken[:4]) if item.taken and item.taken[:4].isdigit() else 0
            camera, lens = gear.get(path, ("", ""))
            own = texts.get(path, {})
            if source := read.get(path):
                file_texts, lens = organize.details(path)
                year, camera, own = source.taken.year, source.camera, {**file_texts, **own}
            result[path] = workflows.Facts(workflows.kind_of(formats.kind(path)), item.rating, item.label,
                                           camera, year, item.tags, os.path.basename(path), lens,
                                           tuple(sorted(own.items())))
        return result

    # --- Personen ----------------------------------------------------------

    def persons(self, hidden: int = 0) -> list[Person]:
        """Personen dieses Zustands, normalerweise die sichtbaren; benannte und häufige zuerst, mit dem besten Gesicht."""
        rows = self._all(
            "SELECT p.id,p.name,COUNT(DISTINCT f.file_id),"
            "(SELECT b.id FROM faces b JOIN files c ON c.id=b.file_id WHERE b.person_id=p.id "
            "AND c.missing_since IS NULL ORDER BY b.score*b.w*b.h DESC LIMIT 1) "
            "FROM persons p JOIN faces f ON f.person_id=p.id "
            "JOIN files d ON d.id=f.file_id AND d.missing_since IS NULL WHERE p.hidden=? "
            "GROUP BY p.id ORDER BY p.name='', 3 DESC", (hidden,))
        result = []
        for person_id, name, count, face_id in rows:
            path, *box = self._all("SELECT path,x,y,w,h FROM faces JOIN files ON files.id=file_id "
                                   "WHERE faces.id=?", (face_id,))[0]
            result.append(Person(person_id, name, count, path, tuple(box)))
        return result

    def loose_faces(self) -> list[Person]:
        """Gesichter ohne Person, ähnliche zusammengefasst; häufige und große zuerst.

        Auch von einer Person gelöste Gesichter sind dabei: Nur automatisch werden sie
        nicht mehr zugeordnet.
        """
        rows = self._all("SELECT faces.id,path,x,y,w,h,score,embedding FROM faces "
                         "JOIN files ON files.id=file_id WHERE person_id IS NULL "
                         "AND missing_since IS NULL ORDER BY score*w*h DESC")
        if not rows:
            return []
        vectors = np.frombuffer(b"".join(r[7] for r in rows), dtype=np.float32).reshape(len(rows), -1)
        free = np.ones(len(rows), dtype=bool)
        groups = []
        for i, similarity in _similar(vectors, np.arange(len(rows))):
            if free[i]:
                close = free & (similarity >= SAME_PERSON)
                close[i] = True
                free &= ~close
                groups.append(np.flatnonzero(close))
        result = []
        for group in sorted(groups, key=len, reverse=True):
            best = rows[group[0]]
            result.append(Person(0, "", len({rows[j][1] for j in group}), best[1], tuple(best[2:6]),
                                 tuple(rows[j][0] for j in group)))
        return result

    def faces_in(self, path: str) -> list[Person]:
        """Erkannte Gesichter eines Fotos ohne Ausgeblendete und Ignorierte, von links."""
        return [Person(person or 0, name or "", 1, path, tuple(box), (face,))
                for face, person, name, *box in self._all(
                    "SELECT f.id,p.id,p.name,x,y,w,h FROM faces f JOIN files ON files.id=f.file_id "
                    "LEFT JOIN persons p ON p.id=f.person_id "
                    "WHERE path=? AND score>0 AND coalesce(p.hidden,0)=0 ORDER BY x", (path,))]

    def loose_count(self) -> int:
        return self._all("SELECT COUNT(*) FROM faces JOIN files ON files.id=file_id "
                         "WHERE person_id IS NULL AND missing_since IS NULL")[0][0]

    def loose_faces_in(self, path: str) -> list[Person]:
        """Erkannte, aber noch keiner Person zugeordnete Gesichter eines Fotos, von links."""
        return [Person(0, "", 1, path, tuple(box), (face,)) for face, *box in self._all(
            "SELECT faces.id,x,y,w,h FROM faces JOIN files ON files.id=file_id "
            "WHERE path=? AND person_id IS NULL ORDER BY x", (path,))]

    def add_person_to(self, path: str, name: str) -> int:
        """Person von Hand eintragen, wenn kein Gesicht erkannt wurde. Liefert ihre Nummer."""
        name = name.strip()

        def save(db, ids):
            file_id = ids[0]
            row = db.execute("SELECT id FROM persons WHERE name=?", (name,)).fetchone()
            person = row[0] if row else db.execute("INSERT INTO persons(name) VALUES(?)", (name,)).lastrowid
            db.execute("UPDATE persons SET hidden=0 WHERE id=?", (person,))  # wieder sichtbar
            if not db.execute("SELECT 1 FROM faces WHERE file_id=? AND person_id=?",
                              (file_id, person)).fetchone():
                # Ohne Gesicht gibt es nichts zu vergleichen: Ein leerer Vektor ähnelt niemandem.
                db.execute("INSERT INTO faces(file_id,x,y,w,h,score,embedding,person_id) "
                           "VALUES(?,.2,.2,.6,.6,0,?,?)",
                           (file_id, np.zeros(512, dtype=np.float32).tobytes(), person))
            return person
        return self._with_ids([path], save)

    def face_paths(self, faces: Iterable[int]) -> list[str]:
        found = {}
        for part in _chunks(list(faces)):
            found.update(self._all("SELECT path,taken FROM files JOIN faces ON file_id=files.id "
                                   f"WHERE faces.id IN ({_marks(part)}) AND missing_since IS NULL", part))
        return sorted(found, key=lambda path: (found[path] or "", path), reverse=True)

    def create_person(self, faces: Iterable[int]) -> int:
        """Person aus noch freien Gesichtern anlegen. Liefert 0, wenn keines mehr frei ist."""
        with self._write() as db:
            person = db.execute("INSERT INTO persons DEFAULT VALUES").lastrowid
            number = sum(db.execute("UPDATE faces SET person_id=?,rejected=0 WHERE id=? AND "
                                    "person_id IS NULL", (person, face)).rowcount for face in faces)
            if not number:
                db.execute("DELETE FROM persons WHERE id=?", (person,))
                return 0
            return person

    def person_paths(self, person_id: int) -> list[str]:
        return [r[0] for r in self._all(
            "SELECT DISTINCT path,taken FROM files JOIN faces ON file_id=files.id "
            "WHERE person_id=? AND missing_since IS NULL ORDER BY taken DESC, path", (person_id,))]

    def persons_in(self, path: str) -> list[tuple[int, str]]:
        return self._all("SELECT DISTINCT persons.id,persons.name FROM persons "
                         "JOIN faces ON person_id=persons.id JOIN files ON files.id=file_id "
                         "WHERE path=? AND hidden=0 ORDER BY persons.name", (path,))

    def rename_person(self, person_id: int, name: str) -> None:
        """Benennen; gibt es den Namen schon, werden beide Personen zusammengelegt."""
        name = name.strip()
        with self._write() as db:
            other = name and db.execute("SELECT id FROM persons WHERE name=? AND id<>?",
                                        (name, person_id)).fetchone()
            if other:
                self.merge_persons(other[0], [person_id])
                db.execute("UPDATE persons SET hidden=0 WHERE id=?", (other[0],))  # wieder sichtbar
            else:
                db.execute("UPDATE persons SET name=?,hidden=CASE ? WHEN '' THEN hidden ELSE 0 END "
                           "WHERE id=?", (name, name, person_id))

    def merge_persons(self, target: int, others: list[int]) -> None:
        with self._write() as db:
            for other in others:
                if other != target:
                    db.execute("UPDATE faces SET person_id=? WHERE person_id=?", (target, other))
                    db.execute("DELETE FROM persons WHERE id=?", (other,))

    def hide_person(self, person_id: int) -> None:
        with self._write() as db:
            db.execute("UPDATE persons SET hidden=1 WHERE id=?", (person_id,))

    def show_all_persons(self) -> None:
        with self._write() as db:
            db.execute("UPDATE persons SET hidden=0 WHERE hidden=?", (HIDDEN,))

    def ignore(self, groups: Iterable[Person]) -> int:
        """Fremde dauerhaft ausblenden. Ähnliche Gesichter auf neuen Fotos folgen ihnen."""
        number = 0
        with self._write() as db:
            for group in groups:
                if person := group.id or self.create_person(group.faces):
                    db.execute("UPDATE persons SET hidden=? WHERE id=?", (IGNORED, person))
                    number += 1
        return number

    def unignore(self, persons: Iterable[int]) -> None:
        """Wieder zu unbekannten Gesichtern machen."""
        with self._write() as db:
            for person in persons:
                db.execute("UPDATE faces SET person_id=NULL WHERE person_id=? AND "
                           "(SELECT hidden FROM persons WHERE id=person_id)=?", (person, IGNORED))
            self._drop_empty_persons()

    def ignored_count(self) -> int:
        return self._all("SELECT COUNT(*) FROM persons WHERE hidden=?", (IGNORED,))[0][0]

    def reject_faces(self, person_id: int, paths: list[str]) -> None:
        """„Das ist nicht diese Person“: Gesichter lösen und nicht neu zuordnen."""
        with self._write() as db:
            for path in paths:
                db.execute("DELETE FROM faces WHERE person_id=? AND score=0 AND "
                           "file_id=(SELECT id FROM files WHERE path=?)", (person_id, path))
                db.execute("UPDATE faces SET person_id=NULL,rejected=1 WHERE person_id=? AND "
                           "file_id=(SELECT id FROM files WHERE path=?)", (person_id, path))
            self._drop_empty_persons()

    def _drop_empty_persons(self) -> None:
        self._db.execute("DELETE FROM persons WHERE id NOT IN "
                         "(SELECT person_id FROM faces WHERE person_id IS NOT NULL)")

    def assign_persons(self) -> int:
        """Noch offene Gesichter Personen zuordnen. Liefert die Zahl der Zuordnungen."""
        rows = self._all("SELECT id,person_id,embedding FROM faces WHERE rejected=0 ORDER BY id")
        if not rows:
            return 0
        vectors = np.frombuffer(b"".join(r[2] for r in rows), dtype=np.float32)
        vectors = vectors.reshape(len(rows), -1)
        owner = np.array([r[1] or 0 for r in rows])
        # Erst rechnen, dann schreiben: Solange bleibt der Katalog für die Oberfläche frei.
        # Neue Personen haben bis dahin negative Nummern.
        changes: dict[int, int] = {}
        created = 0
        for i, similarity in _similar(vectors, np.flatnonzero(owner == 0)):
            if owner[i]:
                continue  # kam in diesem Lauf schon mit einer neuen Person dazu
            close = similarity >= SAME_PERSON
            known = close & (owner != 0)
            if known.any():
                owner[i] = owner[np.argmax(np.where(known, similarity, -1))]
                changes[int(i)] = int(owner[i])
            elif close.sum() >= MIN_FACES:
                created -= 1
                for j in np.flatnonzero(close):
                    owner[j] = created
                    changes[int(j)] = created
        if not changes:
            return 0
        with self._write() as db:
            numbers = {n: db.execute("INSERT INTO persons DEFAULT VALUES").lastrowid
                       for n in range(-1, created - 1, -1)}
            for i, person in changes.items():
                person = numbers.get(person, person)
                # Zwischenzeitlich gelöschte Personen nicht wiederbeleben.
                db.execute("UPDATE faces SET person_id=? WHERE id=? AND person_id IS NULL AND rejected=0 "
                           "AND EXISTS(SELECT 1 FROM persons WHERE id=?)",
                           (person, rows[i][0], person))
            self._drop_empty_persons()
        return len(changes)


def _archive_effect(step: Step, paths: list[str], plan) -> Effect:
    """Was „Ins Archiv einsortieren“ mit den Dateien macht, die bis hier übrig sind."""
    current = set(paths)
    rows = [row for row in plan.rows if row.path in current]
    ready = [row for row in rows if row.reason == "ready"]
    correct = sum(row.reason == "correct" for row in rows)
    return Effect(step, tuple(r.path for r in ready), correct, tuple(r.target for r in ready),
                  len(rows) - len(ready) - correct)


def _move_effect(catalog: Catalog, step: Step, paths: list[str], facts: dict[str, workflows.Facts]) -> Effect:
    from . import organize
    from .archive import kept
    move = workflows.load_move(step.value)
    spared = kept.protected(catalog, paths)  # „So lassen“: zählt wie schon richtig einsortiert
    paths = [path for path in paths if path not in spared]
    sources = catalog.corrected(organize.sources(paths))
    unmatched = sum(not workflows.pattern_for(move, facts[s.path]) for s in sources)
    planned, staying = organize.plan(sources, lambda source: workflows.pattern_for(move, facts[source.path]),
                                     move.root)
    moving = [m for m in planned if not m.missing]
    return Effect(step, tuple(m.source for m in moving), staying + len(spared), tuple(m.target for m in moving),
                  len(planned) - len(moving), unmatched)
