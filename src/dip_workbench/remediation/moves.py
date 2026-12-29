"""Fotos und Videos sicher verschieben, mit Journal, Wiederanlauf und Rücknahme.

Übertragen aus Revisor (`live.py`, `transfer.ts`):

- Am Ziel wird nie etwas überschrieben. Das Umbenennen ist exklusiv (`renameatx_np` mit `RENAME_EXCL` auf dem Mac,
  `renameat2` mit `RENAME_NOREPLACE` unter Linux), es gibt also keine Lücke zwischen Prüfen und Verschieben.
- Vor jedem Schritt muss die Quelle noch dieselbe sein wie beim Start des Laufs: Gerät, Dateinummer, Größe und
  Änderungszeit. Sonst bleibt sie liegen.
- Über Laufwerksgrenzen wird kopiert. Die Kopie entsteht unter einem Zwischennamen, wird gegen die SHA-256 der Quelle
  geprüft und erst dann umbenannt. Das Original wird zuletzt gelöscht.
- Jeder Schritt steht vorher und nachher im Journal, einer SQLite-Datei je Lauf. Bricht die App mitten im Schritt ab,
  entscheidet beim nächsten Start das Dateisystem, ob er angekommen ist (`recover`).
- Neue Ordner stehen als eigene Schritte im Journal. Die Rücknahme (`undo`) geht rückwärts, holt die Dateien zurück und
  entfernt nur Ordner, die der Lauf angelegt hat und die wieder leer sind. Eine einzelne `.DS_Store` geht mit.
- Ordner, die ein Lauf geleert hat, entfernt `remove_empty` als eigene Schritte im selben Journal („rmdir“). Die
  Rücknahme legt sie zuerst wieder an, damit die Dateien zurückkönnen.

Anders als in Revisor bildet die SHA-256 nur beim Kopieren den Maßstab. Innerhalb eines Laufwerks bleibt der Inhalt beim
Umbenennen derselbe, dort genügen Dateinummer, Größe und Zeit.
"""

from __future__ import annotations

import ctypes
import errno
import hashlib
import json
import logging
import os
import shutil
import sqlite3
import stat
import sys
import time
import uuid
from collections.abc import Callable
from contextlib import closing
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path

from ..i18n import tr

log = logging.getLogger(__name__)

TEMP_PREFIX = ".dip-workbench-"  # Zwischenname einer Kopie über Laufwerksgrenzen
SUFFIX = ".journal"
_FINDER = ".DS_Store"
_BLOCK = 1024 * 1024


class ChangedError(OSError):
    """Die Quelle ist nicht mehr dieselbe wie beim Start des Laufs."""


@dataclass(frozen=True)
class Identity:
    dev: int
    ino: int
    size: int
    mtime_ns: int

    @classmethod
    def of(cls, path: str | os.PathLike) -> Identity | None:
        """Kennung einer gewöhnlichen Datei; None, wenn es sie nicht gibt oder sie keine ist (auch Verknüpfungen)."""
        try:
            info = os.lstat(path)
        except OSError:
            return None
        if not stat.S_ISREG(info.st_mode):
            return None
        return cls(info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns)

    def same_content(self, other: Identity | None) -> bool:
        """Nach einer Kopie: gleiche Größe und Zeit, Gerät und Nummer dürfen anders sein."""
        return other is not None and (self.size, self.mtime_ns) == (other.size, other.mtime_ns)


def _identity(data: str | None) -> Identity | None:
    return Identity(**json.loads(data)) if data else None


# --- Exklusiv umbenennen ---------------------------------------------------------------------------------------------

_rename = None


def _exclusive():
    global _rename
    if _rename is None:
        libc = ctypes.CDLL(None, use_errno=True)
        if sys.platform == "darwin":
            function, flag = libc.renameatx_np, 4  # RENAME_EXCL
        elif sys.platform.startswith("linux") and hasattr(libc, "renameat2"):
            function, flag = libc.renameat2, 1  # RENAME_NOREPLACE
        else:
            raise OSError(errno.ENOTSUP, tr("Sicheres Verschieben gibt es auf diesem System nicht."))
        function.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
        function.restype = ctypes.c_int
        _rename = function, flag
    return _rename


def rename_exclusive(source: str, target: str) -> None:
    """Umbenennen, das scheitert, wenn das Ziel schon existiert (FileExistsError) oder auf einem anderen Laufwerk liegt
    (OSError mit EXDEV). Danach sind beide Ordner auf der Platte."""
    function, flag = _exclusive()
    flags = os.O_RDONLY | os.O_DIRECTORY
    old_dir = os.open(os.path.dirname(source) or ".", flags)
    try:
        new_dir = os.open(os.path.dirname(target) or ".", flags)
        try:
            if function(old_dir, os.fsencode(os.path.basename(source)), new_dir,
                        os.fsencode(os.path.basename(target)), flag):
                code = ctypes.get_errno()
                raise OSError(code, os.strerror(code), target)
            for directory in {old_dir, new_dir}:
                os.fsync(directory)
        finally:
            os.close(new_dir)
    finally:
        os.close(old_dir)


def _fsync_dir(path: str) -> None:
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _sha256(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as file:
        while block := file.read(_BLOCK):
            digest.update(block)
    return digest.hexdigest()


def _copy_across(source: str, target: str, temp: str, expected: Identity) -> str:
    """Über Laufwerksgrenzen verschieben: kopieren, Kopie prüfen, exklusiv umbenennen, Original löschen.

    Liefert die SHA-256. Scheitert ein Teil, bleibt das Original unberührt und die Kopie wird entfernt.
    """
    digest = hashlib.sha256()
    try:
        with open(source, "rb") as src:
            info = os.fstat(src.fileno())
            if Identity(info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns) != expected:
                raise ChangedError(errno.ESTALE, tr("{path} hat sich verändert", path=source))
            out = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(out, "wb") as copy:
                while block := src.read(_BLOCK):
                    digest.update(block)
                    copy.write(block)
                copy.flush()
                os.fsync(copy.fileno())
        shutil.copystat(source, temp)
        if _sha256(temp) != digest.hexdigest():
            raise OSError(errno.EIO, tr("Die Kopie von {path} weicht vom Original ab", path=source))
        if Identity.of(source) != expected:
            raise ChangedError(errno.ESTALE, tr("{path} hat sich beim Kopieren verändert", path=source))
        rename_exclusive(temp, target)
    except BaseException:
        if os.path.lexists(temp):
            os.unlink(temp)
        raise
    try:
        os.unlink(source)
    except OSError as error:  # etwa eine schreibgeschützte Karte: dann lieber gar nicht verschieben als doppelt
        os.unlink(target)
        raise OSError(error.errno, tr("{path} lässt sich am alten Ort nicht löschen", path=source)) from error
    _fsync_dir(os.path.dirname(source) or ".")
    return digest.hexdigest()


# --- Journal ---------------------------------------------------------------------------------------------------------

# Zustände eines Schritts: intent (begonnen) → done | failed; Rücknahme: undoing → undone; unclear braucht einen Blick.
_SCHEMA = """
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS steps(
    seq INTEGER PRIMARY KEY, op TEXT NOT NULL, source TEXT, target TEXT NOT NULL, state TEXT NOT NULL,
    before TEXT, after TEXT, detail TEXT, at REAL NOT NULL);
"""


@dataclass(frozen=True)
class Step:
    seq: int
    op: str  # "move", "companion", "mkdir" oder "rmdir"
    source: str | None
    target: str
    state: str
    before: Identity | None
    after: Identity | None
    detail: dict


class Journal:
    """Eine Datei je Lauf. Jeder Zustandswechsel wird sofort festgeschrieben."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self._db = sqlite3.connect(self.path, isolation_level=None)
        self._db.execute("PRAGMA synchronous=FULL")
        self._db.executescript(_SCHEMA)

    @classmethod
    def create(cls, folder: str | Path, kind: str) -> Journal:
        folder = Path(folder)
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        name = f"{datetime.now():%Y-%m-%d-%H%M%S}-{uuid.uuid4().hex[:6]}{SUFFIX}"
        journal = cls(folder / name)
        journal._db.executemany("INSERT INTO meta VALUES(?,?)", [("kind", kind), ("created", str(time.time()))])
        return journal

    def close(self) -> None:
        self._db.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def meta(self, key: str) -> str | None:
        row = self._db.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return row[0] if row else None

    def begin(self, op: str, source: str | None, target: str, before: Identity | None = None,
              detail: dict | None = None) -> int:
        return self._db.execute(
            "INSERT INTO steps(op,source,target,state,before,detail,at) VALUES(?,?,?,?,?,?,?)",
            (op, source, target, "intent", json.dumps(asdict(before)) if before else None,
             json.dumps(detail or {}), time.time())).lastrowid

    def set(self, seq: int, state: str, after: Identity | None = None, detail: dict | None = None) -> None:
        sets, values = ["state=?", "at=?"], [state, time.time()]
        if after is not None:
            sets.append("after=?")
            values.append(json.dumps(asdict(after)))
        if detail is not None:
            sets.append("detail=?")
            values.append(json.dumps(detail))
        self._db.execute(f"UPDATE steps SET {','.join(sets)} WHERE seq=?", (*values, seq))

    def steps(self) -> list[Step]:
        return [Step(seq, op, source, target, state, _identity(before), _identity(after), json.loads(detail or "{}"))
                for seq, op, source, target, state, before, after, detail in self._db.execute(
                    "SELECT seq,op,source,target,state,before,after,detail FROM steps ORDER BY seq")]


def journals(folder: str | Path) -> list[Path]:
    """Alle Journale, das jüngste zuerst."""
    folder = Path(folder)
    return sorted(folder.glob("*" + SUFFIX), reverse=True) if folder.is_dir() else []


# --- Verschieben -----------------------------------------------------------------------------------------------------

def _make_parents(journal: Journal, folder: Path) -> None:
    """Fehlende Ordner anlegen, jeden als eigenen Schritt, damit die Rücknahme ihn wieder entfernen kann."""
    missing = []
    while not folder.is_dir():
        if os.path.lexists(folder):
            raise NotADirectoryError(errno.ENOTDIR, tr("{path} ist kein Ordner", path=str(folder)))
        missing.append(folder)
        if folder.parent == folder:
            break
        folder = folder.parent
    for path in reversed(missing):
        seq = journal.begin("mkdir", None, str(path))
        try:
            os.mkdir(path)
            _fsync_dir(str(path.parent))
        except OSError as error:
            journal.set(seq, "failed", detail={"error": str(error)})
            raise
        journal.set(seq, "done")


def _move(journal: Journal, source: str, target: str, expected: Identity | None, op: str = "move") -> None:
    """Eine Datei verschieben und im Journal festhalten. Wirft OSError mit einem Satz für die Oberfläche."""
    if expected is None:
        raise FileNotFoundError(errno.ENOENT, tr("{path} fehlt oder ist keine gewöhnliche Datei", path=source))
    if os.path.lexists(target):
        raise FileExistsError(errno.EEXIST, tr("{target} existiert bereits", target=target))
    if Identity.of(source) != expected:
        raise ChangedError(errno.ESTALE, tr("{path} hat sich seit dem Start verändert", path=source))
    _make_parents(journal, Path(target).parent)
    seq = journal.begin(op, source, target, expected)
    detail: dict = {}
    try:
        try:
            rename_exclusive(source, target)
        except OSError as error:
            if error.errno != errno.EXDEV:
                raise
            temp = os.path.join(os.path.dirname(target), TEMP_PREFIX + uuid.uuid4().hex)
            journal.set(seq, "intent", detail={"temp": temp})
            detail = {"temp": temp, "sha256": _copy_across(source, target, temp, expected)}
    except OSError as error:
        journal.set(seq, "failed", detail={**detail, "error": str(error)})
        if error.errno == errno.EEXIST:
            raise FileExistsError(errno.EEXIST, tr("{target} existiert bereits", target=target)) from error
        raise
    journal.set(seq, "done", after=Identity.of(target), detail=detail)


def run(moves: list[tuple[str, str]], moved: Callable[[str, str], None], journal_dir: str | Path,
        progress: Callable[[int, int], None] = lambda *a: None, cancelled: Callable[[], bool] = lambda: False,
        kind: str = "move", companions: Callable[[list[tuple[str, str]]], list[tuple[str, str]]] | None = None
        ) -> tuple[list[tuple[str, str]], list[tuple[str, str]], Path | None]:
    """Verschieben, nie überschreiben. Liefert (erledigt, [(Datei, Fehler), …], Journal oder None ohne Dateien).

    Die Quellen gelten so, wie sie beim Start des Laufs sind. Eine einzelne Datei, die scheitert, hält die anderen
    nicht auf. `companions` nennt Begleitdateien zu den erledigten Paaren; sie ziehen danach mit, auch nach einem
    Abbruch, und stehen ebenfalls im Journal.
    """
    snapshot = {old: Identity.of(old) for old, _ in moves}
    done, errors = [], []
    if not moves:
        return done, errors, None
    with Journal.create(journal_dir, kind) as journal:
        try:
            for number, (old, new) in enumerate(moves, 1):
                if cancelled():
                    break
                progress(number, len(moves))
                try:
                    _move(journal, old, new, snapshot[old])
                except OSError as error:
                    errors.append((old, error.strerror or str(error) or type(error).__name__))
                    continue
                moved(old, new)
                done.append((old, new))
        finally:
            for old, new in (companions(done) if companions else []):
                try:
                    _move(journal, old, new, Identity.of(old), "companion")
                except OSError as error:
                    log.warning("%s nicht mitgenommen: %s", old, error)
        return done, errors, journal.path


def remove_empty(journal_path: str | Path, folders: list[str], keep: set[str] = frozenset()) -> list[str]:
    """Leere Ordner entfernen, die tiefsten zuerst, je als Schritt im Journal eines Laufs. Ein Ordner mit nichts als
    einer `.DS_Store` zählt als leer; die Datei geht mit. Ordner in `keep` bleiben. Liefert die entfernten Ordner."""
    removed: list[str] = []
    with Journal(journal_path) as journal:
        for folder in sorted(set(folders) - set(keep), key=lambda f: f.count(os.sep), reverse=True):
            if not os.path.isdir(folder) or os.path.islink(folder) or not _empty(folder, set(removed)):
                continue
            seq = journal.begin("rmdir", None, folder)
            try:
                finder = os.path.join(folder, _FINDER)
                if os.path.lexists(finder):
                    os.unlink(finder)
                os.rmdir(folder)
                _fsync_dir(os.path.dirname(folder))
            except OSError as error:
                journal.set(seq, "failed", detail={"error": str(error)})
                continue
            journal.set(seq, "done")
            removed.append(folder)
    return removed


# --- Wiederanlauf ----------------------------------------------------------------------------------------------------

def _settle(journal: Journal, step: Step) -> str:
    """Zustand eines unterbrochenen Schritts aus dem Dateisystem ablesen und festschreiben."""
    forward = step.state == "intent"
    if step.op in ("mkdir", "rmdir"):
        exists = os.path.isdir(step.target)
        if step.op == "rmdir":
            exists = not exists  # vorwärts heißt hier: Ordner ist weg
        state = ("done" if exists else "failed") if forward else ("done" if exists else "undone")
        journal.set(step.seq, state)
        return state
    temp = step.detail.get("temp")
    # Vorwärts liegt die Datei vorher an source, rückwärts an target.
    old, new = (step.source, step.target) if forward else (step.target, step.source)
    expected = step.before if forward else step.after
    here, there = Identity.of(old), Identity.of(new)
    if expected is None:
        here = there = None  # ohne Kennung lässt sich nichts sicher sagen
    if there is not None and here is None and expected.same_content(there):
        state = "done" if forward else "undone"
    elif here is not None and there is None and expected.same_content(here):
        state = "failed" if forward else "done"
    elif here is not None and there is not None and temp and here == expected and expected.same_content(there) \
            and _sha256(old) == _sha256(new):
        # Kopie über Laufwerksgrenzen fertig und gleich, nur das Original war noch nicht gelöscht
        os.unlink(old)
        _fsync_dir(os.path.dirname(old) or ".")
        state = "done" if forward else "undone"
    else:
        journal.set(step.seq, "unclear")
        return "unclear"
    if temp and os.path.lexists(temp):
        os.unlink(temp)
    journal.set(step.seq, state, after=Identity.of(step.target) if state == "done" else None)
    return state


def recover(journal_dir: str | Path, moved: Callable[[str, str], None]) -> list[str]:
    """Unterbrochene Schritte nach einem Absturz klären. Liefert die Dateien, bei denen das nicht eindeutig geht.

    Ist ein Schritt angekommen, zieht der Katalog nach.
    """
    unclear = []
    for path in journals(journal_dir):
        with Journal(path) as journal:
            for step in journal.steps():
                if step.state not in ("intent", "undoing"):
                    continue
                state = _settle(journal, step)
                if step.op == "move" and step.state == "intent" and state == "done":
                    moved(step.source, step.target)
                elif step.op == "move" and step.state == "undoing" and state == "undone":
                    moved(step.target, step.source)
                elif state == "unclear":
                    unclear.append(step.source or step.target)
    return unclear


# --- Rücknahme -------------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Back:
    """Ein Schritt der Rücknahme: `path` kommt nach `to` zurück; bei Ordnern wird `path` entfernt."""
    seq: int
    op: str
    path: str
    to: str | None
    problem: str = ""


def _empty(folder: str, leaving: set[str]) -> bool:
    try:
        names = os.listdir(folder)
    except OSError:
        return False
    return all(os.path.join(folder, n) in leaving or
               (n == _FINDER and stat.S_ISREG(os.lstat(os.path.join(folder, n)).st_mode)) for n in names)


def undo_plan(journal_path: str | Path) -> list[Back]:
    """Was die Rücknahme täte, rückwärts, ohne etwas zu ändern. Ein Schritt mit `problem` bleibt, wie er ist."""
    with Journal(journal_path) as journal:
        steps = [s for s in journal.steps() if s.state == "done"]
    plan, leaving, arriving, folders = [], set(), set(), set()
    for step in reversed(steps):
        if step.op == "rmdir":
            problem = tr("Der Ordner ist wieder da") if os.path.lexists(step.target) else ""
            if not problem:
                folders.add(step.target)
            plan.append(Back(step.seq, step.op, step.target, None, problem))
            continue
        if step.op == "mkdir":
            problem = "" if _empty(step.target, leaving) and not any(
                a.startswith(step.target + os.sep) for a in arriving) else tr("Ordner ist nicht leer")
            if not problem:
                leaving.add(step.target)
            plan.append(Back(step.seq, step.op, step.target, None, problem))
            continue
        now = Identity.of(step.target)
        if now is None:
            problem = tr("Datei fehlt")
        elif now != step.after:
            problem = tr("Datei wurde seitdem verändert")
        elif os.path.lexists(step.source) or step.source in arriving:
            problem = tr("Der alte Platz ist belegt")
        elif not os.path.isdir(os.path.dirname(step.source)) and os.path.dirname(step.source) not in folders:
            problem = tr("Der alte Ordner fehlt")
        else:
            problem = ""
        if not problem:
            leaving.add(step.target)
            arriving.add(step.source)
        plan.append(Back(step.seq, step.op, step.target, step.source, problem))
    return plan


def undo(journal_path: str | Path, moved: Callable[[str, str], None]) -> tuple[list[tuple[str, str]],
                                                                               list[tuple[str, str]]]:
    """Einen Lauf rückwärts zurücknehmen. Liefert ([(jetzt, zurück nach), …], [(Datei, Grund), …]).

    Die erste Liste nennt nur Fotos und Videos; ihre Begleitdateien gehen mit. Die zweite nennt alles, was bleibt.

    Was sich seit dem Lauf verändert hat, bleibt liegen und steht in den Gründen. Die Rücknahme steht im selben Journal.
    """
    restored, skipped = [], []
    plan = undo_plan(journal_path)
    with Journal(journal_path) as journal:
        by_seq = {s.seq: s for s in journal.steps()}
        for back in plan:
            step = by_seq[back.seq]
            if back.problem:
                skipped.append((back.path, back.problem))
                continue
            journal.set(step.seq, "undoing")
            try:
                if step.op == "rmdir":
                    os.mkdir(step.target)
                    _fsync_dir(os.path.dirname(step.target))
                elif step.op == "mkdir":
                    finder = os.path.join(step.target, _FINDER)
                    if os.path.lexists(finder):
                        os.unlink(finder)
                    os.rmdir(step.target)
                    _fsync_dir(os.path.dirname(step.target))
                else:
                    if Identity.of(step.target) != step.after:
                        raise ChangedError(errno.ESTALE, tr("Datei wurde seitdem verändert"))
                    try:
                        rename_exclusive(step.target, step.source)
                    except OSError as error:
                        if error.errno != errno.EXDEV:
                            raise
                        temp = os.path.join(os.path.dirname(step.source), TEMP_PREFIX + uuid.uuid4().hex)
                        journal.set(step.seq, "undoing", detail={**step.detail, "temp": temp})
                        _copy_across(step.target, step.source, temp, step.after)
            except OSError as error:
                journal.set(step.seq, "done")
                skipped.append((back.path, error.strerror or str(error)))
                continue
            journal.set(step.seq, "undone")
            if step.op == "move":  # Begleitdateien gehen still mit, wie beim Verschieben
                moved(step.target, step.source)
                restored.append((step.target, step.source))
    return restored, skipped


def summary(journal_path: str | Path) -> tuple[str, int, int]:
    """(Art des Laufs, erledigte Dateien, zurückgenommene Dateien), für die Auswahl in der Oberfläche."""
    with Journal(journal_path) as journal:
        steps = [s for s in journal.steps() if s.op not in ("mkdir", "rmdir")]
        return (journal.meta("kind") or "", sum(s.state == "done" for s in steps),
                sum(s.state == "undone" for s in steps))


def latest_undoable(journal_dir: str | Path) -> Path | None:
    """Das jüngste Journal mit Dateien, die sich zurücknehmen lassen."""
    for path in journals(journal_dir):
        with closing(sqlite3.connect(path)) as db:
            if db.execute("SELECT 1 FROM steps WHERE state='done' AND op IN ('move','companion') LIMIT 1").fetchone():
                return path
    return None
