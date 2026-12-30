"""Fotos und Videos sicher verschieben, mit Journal, Wiederanlauf und Rücknahme.

Übertragen aus Revisor (`live.py`, `transfer.ts`):

- Am Ziel wird nie etwas überschrieben. Das Umbenennen ist exklusiv (`renameatx_np` mit `RENAME_EXCL` auf dem Mac,
  `renameat2` mit `RENAME_NOREPLACE` unter Linux), es gibt also keine Lücke zwischen Prüfen und Verschieben. Kann das
  Dateisystem das nicht (exFAT, manche Netzlaufwerke), belegt eine leere Datei den Namen, bis die richtige ihn bekommt.
- Vor jedem Schritt muss die Quelle noch dieselbe sein wie beim Start des Laufs: Gerät, Dateinummer, Größe und
  Änderungszeit. Sonst bleibt sie liegen.
- Über Laufwerksgrenzen wird kopiert. Die Kopie entsteht unter einem Zwischennamen, wird gegen die SHA-256 der Quelle
  geprüft und erst dann umbenannt. Das Original wird zuletzt gelöscht.
- Jeder Schritt steht vorher und nachher im Journal, einer SQLite-Datei je Lauf. Bricht die App mitten im Schritt ab,
  entscheidet beim nächsten Start das Dateisystem, ob er angekommen ist (`recover`). Der Stand der Begleitdateien vor dem
  Lauf steht auch darin, damit sie dann noch zum richtigen Foto nachziehen.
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

from .. import sidecars
from ..i18n import tr
from ..sidecars import name_key

log = logging.getLogger(__name__)

TEMP_PREFIX = sidecars.PARKED  # Zwischenname einer Kopie über Laufwerksgrenzen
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

    def like_copy(self, other: Identity | None) -> bool:
        """Wie `same_content`, für eine Kopie auf ein Laufwerk, das Zeiten gröber speichert (exFAT, HFS+)."""
        return other is not None and self.size == other.size and abs(self.mtime_ns - other.mtime_ns) < 2_000_000_000


def _identity(data: str | None) -> Identity | None:
    return Identity(**json.loads(data)) if data else None


# --- Exklusiv umbenennen ---------------------------------------------------------------------------------------------

# Antworten von Dateisystemen, die exklusives Umbenennen nicht kennen (macOS: ENOTSUP, Linux: EINVAL)
_NOT_EXCLUSIVE = {errno.ENOTSUP, errno.EOPNOTSUPP, errno.EINVAL, errno.ENOSYS}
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
                if code not in _NOT_EXCLUSIVE:
                    raise OSError(code, os.strerror(code), target)
                _rename_reserved(old_dir, os.path.basename(source), new_dir, os.path.basename(target))
            for directory in {old_dir, new_dir}:
                _sync(directory)
        finally:
            os.close(new_dir)
    finally:
        os.close(old_dir)


def _rename_reserved(old_dir: int, source: str, new_dir: int, target: str) -> None:
    """Ersatz ohne exklusives Umbenennen: Das Ziel exklusiv als leere Datei anlegen und nur diese ersetzen."""
    if os.fstat(old_dir).st_dev != os.fstat(new_dir).st_dev:
        raise OSError(errno.EXDEV, os.strerror(errno.EXDEV), target)
    os.stat(source, dir_fd=old_dir, follow_symlinks=False)  # fehlt die Quelle, gar nicht erst etwas anlegen
    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=new_dir)
    os.close(fd)
    try:
        # Hat inzwischen jemand in die leere Datei geschrieben, gehört sie nicht mehr uns
        if os.stat(target, dir_fd=new_dir, follow_symlinks=False).st_size:
            raise FileExistsError(errno.EEXIST, os.strerror(errno.EEXIST), target)
        os.rename(source, target, src_dir_fd=old_dir, dst_dir_fd=new_dir)
    except OSError:
        _drop_reserved(old_dir, source, new_dir, target)
        raise


def _drop_reserved(old_dir: int, source: str, new_dir: int, target: str) -> None:
    """Die leere Datei wieder entfernen, aber nur, wenn die Quelle noch da und das Ziel wirklich leer ist."""
    try:
        os.stat(source, dir_fd=old_dir, follow_symlinks=False)
        if not os.stat(target, dir_fd=new_dir, follow_symlinks=False).st_size:
            os.unlink(target, dir_fd=new_dir)
    except OSError as error:
        log.warning("Platzhalter %s nicht entfernt: %s", target, error)


def _sync(directory: int) -> None:
    """Ordner auf die Platte schreiben. Manche Laufwerke können das nicht; der Schritt davor gilt trotzdem."""
    try:
        os.fsync(directory)
    except OSError as error:
        log.info("Ordner nicht festgeschrieben: %s", error)


def _fsync_dir(path: str) -> None:
    try:
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    except OSError as error:
        log.info("%s nicht festgeschrieben: %s", path, error)
        return
    try:
        _sync(fd)
    finally:
        os.close(fd)


def _gone(path: str) -> bool:
    """Sicher weg, nicht nur gerade nicht erreichbar."""
    try:
        os.lstat(path)
    except FileNotFoundError:
        return os.path.isdir(os.path.dirname(path) or ".")
    except OSError:
        return False
    return False


def _sha256(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as file:
        while block := file.read(_BLOCK):
            digest.update(block)
    return digest.hexdigest()


def _copy_across(source: str, target: str, temp: str, expected: Identity) -> str:
    """Über Laufwerksgrenzen verschieben: kopieren, Kopie prüfen, exklusiv umbenennen, Original löschen.

    Liefert die SHA-256. Scheitert ein Teil, bleibt das Original unberührt und die Kopie wird entfernt. Die fertige Kopie
    verschwindet nur, wenn das Original nachweislich noch unverändert da ist.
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
    _drop_original(source, target, expected)
    return digest.hexdigest()


def _drop_original(source: str, target: str, expected: Identity) -> None:
    """Das Original löschen, dessen geprüfte Kopie am Ziel liegt. Geht das nicht, die Kopie wieder entfernen."""
    try:
        os.unlink(source)
    except OSError as error:  # etwa eine schreibgeschützte Karte: dann lieber gar nicht verschieben als doppelt
        if Identity.of(source) == expected:
            os.unlink(target)
        elif _gone(source):  # Netzlaufwerke melden manchmal einen Fehler, obwohl das Löschen geklappt hat
            log.info("%s ist trotz Fehlermeldung gelöscht: %s", source, error)
            return
        raise OSError(error.errno, tr("{path} lässt sich am alten Ort nicht löschen", path=source)) from error
    _fsync_dir(os.path.dirname(source) or ".")


def _device(folder: str) -> int | None:
    """Gerätenummer des Ordners oder, wenn es ihn nicht gibt, des nächsten Ordners darüber."""
    while True:
        try:
            return os.stat(folder).st_dev
        except (FileNotFoundError, NotADirectoryError):
            if os.path.dirname(folder) == folder:
                return None
            folder = os.path.dirname(folder)
        except OSError:
            return None


def _offline(path: str, device: int | None) -> bool:
    """Liegt der Ordner dieser Datei auf einem Laufwerk, das gerade fehlt? Ein nur gelöschter Ordner zählt nicht."""
    folder = os.path.dirname(path) or "."
    return not os.path.isdir(folder) and (device is None or _device(folder) != device)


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

    def set_meta(self, key: str, value: str | None) -> None:
        self._db.execute("DELETE FROM meta WHERE key=?", (key,)) if value is None else self._db.execute(
            "INSERT OR REPLACE INTO meta VALUES(?,?)", (key, value))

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
    # Ohne „._Name“, die macOS auf exFAT danebenlegt
    found = [p for p in folder.glob("*" + SUFFIX) if not p.name.startswith(".")] if folder.is_dir() else []
    return sorted(found, reverse=True)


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
        seq = journal.begin("mkdir", None, str(path), detail={"device": _device(str(path.parent))})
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
    detail: dict = {"device": _device(os.path.dirname(target))}  # sagt dem Wiederanlauf, ob das Laufwerk fehlt
    seq = journal.begin(op, source, target, expected, detail)
    try:
        try:
            rename_exclusive(source, target)
        except OSError as error:
            if error.errno != errno.EXDEV:
                raise
            temp = os.path.join(os.path.dirname(target), TEMP_PREFIX + uuid.uuid4().hex)
            detail["temp"] = temp
            journal.set(seq, "intent", detail=detail)
            detail["sha256"] = _copy_across(source, target, temp, expected)
    except OSError as error:
        journal.set(seq, "failed", detail={**detail, "error": str(error)})
        if error.errno == errno.EEXIST:
            raise FileExistsError(errno.EEXIST, tr("{target} existiert bereits", target=target)) from error
        raise
    journal.set(seq, "done", after=Identity.of(target), detail=detail)


def run(moves: list[tuple[str, str]], moved: Callable[[str, str], None], journal_dir: str | Path,
        progress: Callable[[int, int], None] = lambda *a: None, cancelled: Callable[[], bool] = lambda: False,
        kind: str = "move", companions: type[sidecars.planner] | None = None
        ) -> tuple[list[tuple[str, str]], list[tuple[str, str]], Path | None]:
    """Verschieben, nie überschreiben. Liefert (erledigt, [(Datei, Fehler), …], Journal oder None ohne Dateien).

    Die Quellen gelten so, wie sie beim Start des Laufs sind. Eine einzelne Datei, die scheitert, hält die anderen
    nicht auf. `companions` (`sidecars.planner`) sieht vor dem ersten Schritt alle Paare und nennt danach die
    Begleitdateien zu den erledigten. Sie ziehen mit, auch nach einem Abbruch oder wenn der Katalog in `moved` scheitert,
    und stehen ebenfalls im Journal.
    """
    snapshot = {old: Identity.of(old) for old, _ in moves}
    done, errors = [], []
    if not moves:
        return done, errors, None
    follow = companions(moves) if companions else None
    with Journal.create(journal_dir, kind) as journal:
        if follow:
            _remember(journal, follow)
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
                done.append((old, new))  # vor dem Katalog: Scheitert der, ziehen die Begleitdateien trotzdem nach
                moved(old, new)
        finally:
            if follow:
                sidecars.carry(follow(done), lambda old, new: _companion(journal, old, new))
                journal.set_meta(_PENDING, None)
        return done, errors, journal.path


def _companion(journal: Journal, old: str, new: str) -> bool:
    try:
        _move(journal, old, new, Identity.of(old), "companion")
        return True
    except OSError as error:
        log.warning("%s nicht mitgenommen: %s", old, error)
        return False


_PENDING = "companions"  # Stand der Begleitdateien vor dem Lauf; steht im Journal, bis sie alle nachgezogen sind


def _remember(journal: Journal, follow: sidecars.planner) -> None:
    files = {path: asdict(identity) for path in follow.companions() if (identity := Identity.of(path))}
    if files:
        journal.set_meta(_PENDING, json.dumps({"folders": follow.state(), "files": files}))


def _follow_up(journal: Journal) -> list[str]:
    """Nach einem Absturz die Begleitdateien der angekommenen Fotos nachziehen. Liefert, was nicht eindeutig ist.

    Maßstab ist der Stand vor dem Lauf. Eine Begleitdatei zieht nur nach, wenn sie seitdem unverändert ist und ihr Foto
    noch dort liegt, wohin der Lauf es gebracht hat. Sonst bleibt sie, wo sie ist. Fehlt ein Laufwerk oder ist ein Schritt
    noch offen, bleibt der Stand für den nächsten Start im Journal.
    """
    data = journal.meta(_PENDING)
    if data is None:
        return []
    state = json.loads(data)
    follow = sidecars.planner.restore(state["folders"])
    steps = journal.steps()
    later = any(s.op in ("move", "companion") and s.state == "intent" for s in steps)
    went: dict[str, str] = {}
    arrived, present, elsewhere = [], [], []
    for step in steps:
        if step.state != "done":
            continue
        if step.op == "companion":
            went.setdefault(name_key(step.source), step.target)
        elif step.op == "move":
            pair = (step.source, step.target)
            if step.after and step.after.same_content(Identity.of(step.target)):
                arrived.append(pair)
                present.append(pair)
            elif _offline(step.target, step.after.dev if step.after else None):
                later = True  # noch nichts zu dieser Aufnahme entscheiden
            else:
                arrived.append(pair)
                if not (step.after and step.after.same_content(Identity.of(step.source))):
                    elsewhere.append(pair)  # weder am neuen noch am alten Ort

    def now(old: str) -> str:
        """Wo die Begleitdatei nach dem Stand des Journals liegt."""
        place = went.get(name_key(old), old)
        return went.get(name_key(place), place) if _parked(place) else place

    planned = follow(present)
    pairs, unclear = [], []
    for old, new in planned:
        place = now(old)
        if place != old and not _parked(place):
            continue  # schon angekommen
        known = Identity(**state["files"][old]) if old in state["files"] else None
        if known is not None and _offline(place, known.dev):
            later = True
        elif known is None or not known.same_content(Identity.of(place)):
            unclear.append(old)
        else:
            pairs.append((place, new))
    ready = {name_key(old) for old, _ in planned}
    lost = {name_key(path) for path in follow.companions([photo for photo, _ in elsewhere])}
    unclear += [old for old, _ in follow(arrived)
                if name_key(old) not in ready and name_key(old) in lost
                and now(old) == old and Identity.of(old)]
    # Ist das Ziel belegt, bleibt sie still liegen, wie in einem ungestörten Lauf
    moved = set(sidecars.carry(pairs, lambda old, new: _companion(journal, old, new)))
    unclear += [old for old, new in pairs if new not in moved and not _parked(old) and not os.path.lexists(new)]
    if not later:
        journal.set_meta(_PENDING, None)
    return unclear


def _parked(path: str) -> bool:
    return os.path.basename(path).startswith((TEMP_PREFIX, sidecars.OLD_PARKED))


def _free_parked(journal: Journal) -> None:
    """Begleitdateien, die nach einem Abbruch noch unter ihrem Zwischennamen liegen, zurück zum alten Namen bringen."""
    for step in journal.steps():
        if step.op == "companion" and step.state == "done" and _parked(step.target) and Identity.of(step.target):
            sidecars.unpark(step.target, step.source, lambda old, new: _companion(journal, old, new))


def remove_empty(journal_path: str | Path, folders: list[str], keep: set[str] = frozenset()) -> list[str]:
    """Leere Ordner entfernen, die tiefsten zuerst, je als Schritt im Journal eines Laufs. Ein Ordner mit nichts als
    einer `.DS_Store` zählt als leer; die Datei geht mit. Ordner in `keep` bleiben. Liefert die entfernten Ordner."""
    removed: list[str] = []
    with Journal(journal_path) as journal:
        for folder in sorted(set(folders) - set(keep), key=lambda f: f.count(os.sep), reverse=True):
            if not os.path.isdir(folder) or os.path.islink(folder) or not _empty(folder, {name_key(r) for r in removed}):
                continue
            seq = journal.begin("rmdir", None, folder, detail={"device": _device(os.path.dirname(folder))})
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
    """Zustand eines unterbrochenen Schritts aus dem Dateisystem ablesen und festschreiben.

    Fehlt ein Laufwerk, ändert sich nichts („offline“); der nächste Start versucht es wieder. OSError, wenn sich ein Rest
    nicht wegräumen lässt; auch dann bleibt der Schritt offen.
    """
    forward = step.state == "intent"
    if _offline(step.target, step.detail.get("device")) or (
            step.source and _offline(step.source, step.before.dev if step.before else None)):
        return "offline"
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
    if there is not None and here is None and (expected.same_content(there) or temp and expected.like_copy(there)):
        state = "done" if forward else "undone"
    elif here is not None and there is None and expected.same_content(here):
        state = "failed" if forward else "done"
    elif here is not None and there is not None and temp and expected.same_content(here) \
            and expected.like_copy(there) and (here.dev, here.ino) != (there.dev, there.ino) \
            and _sha256(old) == _sha256(new):
        # Kopie über Laufwerksgrenzen fertig und gleich, nur das Original war noch nicht gelöscht
        state = "done" if forward else "undone"
        try:
            _drop_original(old, new, here)  # `here`: Die Gerätenummer kann nach dem Anstecken neu sein
        except OSError:
            if os.path.lexists(new):
                raise
            state = "failed" if forward else "done"  # das Original blieb, die Kopie ist wieder weg
    elif here is not None and there is not None and there.size == 0 and expected.same_content(here):
        os.unlink(new)  # nur der leere Platzhalter: Vor dem Schritt war das Ziel frei
        state = "failed" if forward else "done"
    else:
        journal.set(step.seq, "unclear")
        return "unclear"
    if temp and os.path.lexists(temp):
        os.unlink(temp)
    journal.set(step.seq, state, after=Identity.of(step.target) if state == "done" else None)
    return state


def recover(journal_dir: str | Path, moved: Callable[[str, str], None]) -> list[str]:
    """Unterbrochene Schritte nach einem Absturz klären. Liefert die Dateien, bei denen das nicht eindeutig geht.

    Ist ein Schritt angekommen, zieht der Katalog nach. Danach folgen die Begleitdateien, zu denen der Lauf nicht mehr kam.
    Ein Fehler hält die übrigen Schritte und Journale nicht auf. Was offen bleibt, versucht der nächste Start noch einmal.
    """
    unclear: list[str] = []
    for path in journals(journal_dir):
        try:
            with Journal(path) as journal:
                _recover(journal, moved, unclear)
        except Exception as error:
            log.warning("Journal %s nicht geprüft: %s", path, error)
            unclear.append(str(path))
            if isinstance(error, sqlite3.DatabaseError) and not isinstance(error, sqlite3.OperationalError):
                _set_aside(path)
    return list(dict.fromkeys(unclear))


def _recover(journal: Journal, moved: Callable[[str, str], None], unclear: list[str]) -> None:
    for step in journal.steps():
        if step.state not in ("intent", "undoing"):
            continue
        try:
            state = _settle(journal, step)
            if step.op == "move" and step.state == "intent" and state == "done":
                moved(step.source, step.target)
            elif step.op == "move" and step.state == "undoing" and state == "undone":
                moved(step.target, step.source)
            elif state == "unclear":
                unclear.append(step.source or step.target)
        except Exception as error:  # auch ein Fehler im Katalog; der Schritt bleibt offen
            log.warning("%s nicht geklärt: %s", step.source or step.target, error)
            journal.set(step.seq, step.state)
            unclear.append(step.source or step.target)
    unclear += _follow_up(journal)
    _free_parked(journal)


def _set_aside(path: Path) -> None:
    """Ein kaputtes Journal beiseitelegen, damit es nicht bei jedem Start und jeder Rücknahme wieder stört."""
    try:
        path.rename(path.with_name(path.name + ".defekt"))
    except OSError as error:
        log.warning("%s nicht beiseitegelegt: %s", path, error)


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
    # „._Name“ legt macOS auf exFAT und Netzlaufwerken neben eine Datei; es geht mit ihr
    return all(name_key(os.path.join(folder, n.removeprefix("._"))) in leaving or
               (n == _FINDER and stat.S_ISREG(os.lstat(os.path.join(folder, n)).st_mode)) for n in names)


def undo_plan(journal_path: str | Path) -> list[Back]:
    """Was die Rücknahme täte, rückwärts, ohne etwas zu ändern. Ein Schritt mit `problem` bleibt, wie er ist."""
    with Journal(journal_path) as journal:
        steps = [s for s in journal.steps() if s.state == "done"]
    # Pfade in Vergleichsform: Derselbe Platz kann einmal mit zerlegten Umlauten oder anderer Großschreibung vorkommen
    plan, leaving, arriving, folders = [], set(), set(), set()
    for step in reversed(steps):
        target, source = name_key(step.target), name_key(step.source or "")
        if step.op == "rmdir":
            problem = tr("Der Ordner ist wieder da") if os.path.lexists(step.target) else ""
            if not problem:
                folders.add(target)
            plan.append(Back(step.seq, step.op, step.target, None, problem))
            continue
        if step.op == "mkdir":
            problem = "" if _empty(step.target, leaving) and not any(
                a.startswith(target + os.sep) for a in arriving) else tr("Ordner ist nicht leer")
            if not problem:
                leaving.add(target)
            plan.append(Back(step.seq, step.op, step.target, None, problem))
            continue
        # Auf einen frei gewordenen Platz kann im selben Lauf die nächste Datei gerückt sein: Die geht vorher zurück.
        now = step.after if target in arriving else Identity.of(step.target)
        if now is None:
            problem = tr("Datei fehlt")
        elif now != step.after:
            problem = tr("Datei wurde seitdem verändert")
        elif source in arriving or (os.path.lexists(step.source) and source not in leaving):
            problem = tr("Der alte Platz ist belegt")
        elif not os.path.isdir(os.path.dirname(step.source)) and os.path.dirname(source) not in folders:
            problem = tr("Der alte Ordner fehlt")
        else:
            problem = ""
        if not problem:
            arriving.discard(target)
            leaving.add(target)
            leaving.discard(source)
            arriving.add(source)
        plan.append(Back(step.seq, step.op, step.target, step.source, problem))
    return plan


def undo(journal_path: str | Path, moved: Callable[[str, str], None]) -> tuple[list[tuple[str, str]],
                                                                               list[tuple[str, str]]]:
    """Einen Lauf rückwärts zurücknehmen. Liefert ([(jetzt, zurück nach), …], [(Datei, Grund), …]).

    Die erste Liste nennt nur Fotos und Videos; ihre Begleitdateien gehen mit. Die zweite nennt alles, was bleibt.

    Was sich seit dem Lauf verändert hat, bleibt liegen und steht in den Gründen. Die Rücknahme steht im selben Journal.
    """
    restored, skipped = [], []
    returned: dict[str, Identity | None] = {}  # was diese Rücknahme selbst dorthin gelegt hat, etwa als Kopie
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
                    if Identity.of(step.target) not in (step.after, returned.get(name_key(step.target), step.after)):
                        raise ChangedError(errno.ESTALE, tr("Datei wurde seitdem verändert"))
                    try:
                        rename_exclusive(step.target, step.source)
                    except OSError as error:
                        if error.errno != errno.EXDEV:
                            raise
                        temp = os.path.join(os.path.dirname(step.source), TEMP_PREFIX + uuid.uuid4().hex)
                        journal.set(step.seq, "undoing", detail={**step.detail, "temp": temp})
                        _copy_across(step.target, step.source, temp, Identity.of(step.target))
            except OSError as error:
                journal.set(step.seq, "done")
                skipped.append((back.path, error.strerror or str(error)))
                continue
            journal.set(step.seq, "undone")
            if step.op not in ("mkdir", "rmdir"):
                returned[name_key(step.source)] = Identity.of(step.source)
            if step.op == "move":  # Begleitdateien gehen still mit, wie beim Verschieben
                moved(step.target, step.source)
                restored.append((step.target, step.source))
        _free_parked(journal)
        # Zwischennamen sagen niemandem etwas: Was wieder am alten Platz ist, weglassen, den Rest beim alten Namen nennen
        homes = {s.target: s for s in by_seq.values() if s.op == "companion" and _parked(s.target)}
        skipped = [(homes[path].source if path in homes else path, reason) for path, reason in skipped
                   if path not in homes or not homes[path].after.same_content(Identity.of(homes[path].source))]
    return restored, skipped


def summary(journal_path: str | Path) -> tuple[str, int, int]:
    """(Art des Laufs, erledigte Dateien, zurückgenommene Dateien), für die Auswahl in der Oberfläche."""
    with Journal(journal_path) as journal:
        steps = [s for s in journal.steps() if s.op not in ("mkdir", "rmdir") and not _parked(s.target)]
        return (journal.meta("kind") or "", sum(s.state == "done" for s in steps),
                sum(s.state == "undone" for s in steps))


def latest_undoable(journal_dir: str | Path) -> Path | None:
    """Das jüngste Journal mit Dateien, die sich zurücknehmen lassen."""
    for path in journals(journal_dir):
        with closing(sqlite3.connect(path)) as db:
            if db.execute("SELECT 1 FROM steps WHERE state='done' AND op IN ('move','companion') LIMIT 1").fetchone():
                return path
    return None
