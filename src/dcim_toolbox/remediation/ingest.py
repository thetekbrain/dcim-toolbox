"""Speicherkarten einlesen (Phase 6): kopieren mit Prüfsumme, auf Wunsch zweites Laufwerk, Fortsetzen nach Abbruch.

- Karten erkennt `is_card` am Ordner DCIM oder an den Videoordnern von Sony und Canon.
- `plan` legt Ziele nach dem Ordnermuster von „Dateien organisieren“ an, auf Wunsch umbenannt nach den Vorlagen von
  „Umbenennen“. Was die Tabelle `imports` schon kennt (gleiche Karte, Datei, Größe und Zeit), und was mit gleichem
  Inhalt schon am Ziel liegt, wird nicht noch einmal kopiert.
- `run` kopiert jede Datei unter einem Zwischennamen, vergleicht die Kopie per SHA-256 mit dem Original und benennt sie
  erst dann exklusiv um: Nie wird etwas überschrieben. Dasselbe für die Sicherung.
- Vor dem Kopieren kommt jede Datei in `imports_open` und erst wieder heraus, wenn Kopie, gewählte Sicherung und
  Begleitdateien stehen. Ein neuer Lauf nach Abbruch, Absturz oder Fehler holt nach, was davon fehlt. Wählt der Benutzer
  dabei keine Sicherung mehr, zählt sie nicht.
- `plan_inbox` nimmt die Inbox eines Archivs als Ziel, mit einem Unterordner je Karte und den Namen der Kamera. Die
  Aufnahmedaten braucht es dafür nicht, deshalb ist auch eine volle Karte schnell gezählt.
- Auf der Karte wird nichts verändert oder gelöscht.
"""

from __future__ import annotations

import errno
import hashlib
import os
import shutil
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path

from .. import batch, formats, organize, sidecars
from ..archive import checks, registry, store
from ..catalog import Catalog, OpenImport
from ..i18n import tr
from . import moves as safe_moves

READY, IMPORTED, PRESENT, UNREADABLE = "ready", "imported", "present", "unreadable"
_CARD_FOLDERS = ("DCIM", "PRIVATE/M4ROOT", "PRIVATE/AVCHD", "CONTENTS/CLIPS001", "XDROOT")
_SKIP = {".Trashes", ".Spotlight-V100", ".fseventsd", ".TemporaryItems", "System Volume Information"}
_TEMP = ".{name}.einlesen"  # Zwischenname neben dem Ziel; bleibt er nach einem Abbruch liegen, ersetzt ihn der nächste
_BLOCK = 1024 * 1024


def is_card(mount: str) -> bool:
    return any(os.path.isdir(os.path.join(mount, folder)) for folder in _CARD_FOLDERS)


def files(root: str) -> list[str]:
    """Fotos und Videos auf der Karte, ohne versteckte Ordner und Systemdateien. Begleitdateien gehen beim Kopieren mit."""
    found = []
    for folder, subfolders, names in os.walk(root):
        subfolders[:] = sorted(d for d in subfolders if not d.startswith(".") and d not in _SKIP)
        found += [os.path.join(folder, n) for n in sorted(names)
                  if not n.startswith(".") and formats.kind(n) in ("image", "raw", "video")]
    return found


@dataclass(frozen=True)
class Row:
    source: str
    target: str | None
    reason: str
    detail: str = ""
    size: int = 0  # bei READY
    copied: bool = False  # bei READY: Die Kopie steht schon, es fehlen nur Sicherung oder Begleitdateien
    relative: str = ""  # dann der Pfad unter Ziel und Sicherung, auch wenn die Kopie inzwischen umgezogen ist


@dataclass
class Plan:
    card: str  # Kennung der Karte (Volume-UUID oder Name)
    root: str  # Einhängepunkt oder gewählter Ordner
    target_root: str
    backup_root: str | None
    rows: list[Row] = field(default_factory=list)

    @property
    def ready(self) -> list[Row]:
        return [row for row in self.rows if row.reason == READY]

    def size(self) -> int:
        return sum(os.path.getsize(row.source) for row in self.ready if os.path.exists(row.source))


def reason_label(reason: str) -> str:
    return {READY: tr("Wird eingelesen"), IMPORTED: tr("Schon eingelesen"), PRESENT: tr("Liegt schon am Ziel"),
            UNREADABLE: tr("Nicht lesbar")}[reason]


def _sha256(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        while block := stream.read(_BLOCK):
            digest.update(block)
    return digest.hexdigest()


def _same(source: str, target: str) -> bool:
    try:
        return os.path.getsize(source) == os.path.getsize(target) and _sha256(source) == _sha256(target)
    except OSError:
        return False


def _relative(root: str, path: str) -> str:
    return os.path.relpath(path, root).replace(os.sep, "/")


def check_places(root: str, target_root: str, backup_root: str | None, new_target: bool = False) -> None:
    """ValueError, wenn Ziel oder Sicherung nicht taugen. `new_target`: Das Ziel darf noch fehlen."""
    for folder, name in ((target_root, tr("Ziel")), (backup_root, tr("Sicherung"))):
        if folder is None:
            continue
        if not os.path.isdir(folder) and not (new_target and folder == target_root):
            raise ValueError(tr("Den Ordner gibt es nicht: {folder}", folder=folder))
        if Path(folder).resolve().is_relative_to(Path(root).resolve()):
            raise ValueError(tr("{name} darf nicht auf der Karte liegen.", name=name))
    if backup_root and Path(backup_root).resolve() == Path(target_root).resolve():
        raise ValueError(tr("Ziel und Sicherung müssen verschieden sein."))


def plan_inbox(catalog: Catalog, archive_id: int, card: str, root: str, name: str, keep_apart: list[str],
               probe: registry.Probe | None = None, progress: Callable[[int, int], None] = lambda *a: None,
               cancelled: Callable[[], bool] = lambda: False) -> Plan | None:
    """Karte in die Inbox eines Archivs, in einen Unterordner mit ihrem Namen. ArchiveError, wenn es nicht bereit ist."""
    archive = store.archive(catalog, archive_id)
    status = registry.evaluate(archive.root, archive.volume, archive.inode, keep_apart, probe)
    if not status.ok:
        raise checks.ArchiveError(status.problems())
    folder = "".join(" " if c in "/\\{}:" else c for c in name).strip(" .") or tr("Karte")
    return plan(catalog, card, root, os.path.join(archive.root, store.sorting(catalog, archive_id)[0]), folder,
                progress=progress, cancelled=cancelled, inbox=True)


def _undated(path: str) -> batch.Source:
    return batch.Source(path, datetime.fromtimestamp(os.stat(path).st_mtime), False, "", False)


def plan(catalog: Catalog, card: str, root: str, target_root: str, pattern: str = organize.DEFAULT,
         rename: str = "", backup_root: str | None = None, progress: Callable[[int, int], None] = lambda *a: None,
         cancelled: Callable[[], bool] = lambda: False, inbox: bool = False) -> Plan | None:
    """Was eingelesen würde, None nach Abbruch. `inbox`: festes Ziel, die Aufnahmedaten werden nicht gelesen."""
    check_places(root, target_root, backup_root, new_target=inbox)
    result = Plan(card, root, target_root, backup_root)
    known, begun = catalog.imported(card), catalog.open_imports(card)
    waiting, sizes, unfinished = [], {}, set()
    for path in files(root):
        try:
            info = os.stat(path)
        except OSError as error:
            result.rows.append(Row(path, None, UNREADABLE, error.strerror or str(error)))
            continue
        key = (_relative(root, path), info.st_size, info.st_mtime_ns)
        if key in begun and begun[key].copied:
            result.rows.append(Row(path, begun[key].target, READY, tr("Sicherung oder Begleitdateien fehlen noch"),
                                   info.st_size, True, begun[key].relative))
        elif key in known and key not in begun:
            result.rows.append(Row(path, None, IMPORTED))
        else:
            if key in begun:
                unfinished.add(path)
            waiting.append(path)
            sizes[path] = info.st_size
    sources = []
    for number, path in enumerate(waiting, 1):
        if cancelled():
            return None
        progress(number, len(waiting))
        sources += [_undated(path)] if inbox else (
            organize.sources([path]) or [batch.Source(path, None, False, "", False)])
    unreadable = {s.path for s in sources if s.taken is None}
    result.rows += [Row(p, None, UNREADABLE, tr("Nicht lesbar")) for p in sorted(unreadable)]
    sources = [s for s in sources if s.path not in unreadable]
    # Umbenennen: Die Quellen bekommen ihren neuen Namen noch auf der Karte, dann plant das Organisieren die Ordner
    original = {s.path: s.path for s in sources}
    if rename:
        renamed = dict(batch.plan_rename(sources, rename))
        original = {renamed[s.path]: s.path for s in sources}
        sources = [replace(s, path=renamed[s.path]) for s in sources]
    # Erst ohne Blick auf die Platte: Liegt am vorgesehenen Ziel schon derselbe Inhalt, ist die Datei schon da.
    base, _ = organize.plan(sources, pattern, target_root, lambda target: False)
    present = {move.source for move in base if os.path.lexists(move.target)
               and _same(original[move.source], move.target)}
    # Fehlt sie aber in der Sicherung oder brach ein Lauf bei ihr ab, wird sie noch vervollständigt
    for move in base:
        if move.source in present:
            source, relative = original[move.source], os.path.relpath(move.target, target_root)
            whole = source not in unfinished and (
                not backup_root or _same(source, os.path.join(backup_root, relative)))
            result.rows.append(Row(source, move.target, PRESENT) if whole else Row(
                source, move.target, READY, tr("Sicherung oder Begleitdateien fehlen noch"), sizes.get(source, 0), True,
                relative))
    final, _ = organize.plan([s for s in sources if s.path not in present], pattern, target_root,
                             lambda target: os.path.lexists(target) and not _held(target))
    result.rows += [Row(original[m.source], m.target, READY, tr("Datum aus der Dateizeit") if m.missing else "",
                        sizes.get(original[m.source], 0)) for m in final]
    result.rows.sort(key=lambda row: row.source)
    return result


@dataclass
class Outcome:
    done: list[tuple[str, str]] = field(default_factory=list)
    errors: list[tuple[str, str]] = field(default_factory=list)
    remaining: int = 0  # wegen Abbruch nicht mehr versucht


def _temp(target: str) -> str:
    return os.path.join(os.path.dirname(target), _TEMP.format(name=os.path.basename(target)))


def _held(target: str) -> bool:
    """Leere Datei, die ein abgestürzter Lauf auf exFAT angelegt hat (`moves.rename_exclusive`), kein Foto: Daneben liegt
    noch die fertige Kopie unter ihrem Zwischennamen. Eine leere Datei ohne sie gehört dem Benutzer."""
    held, copy = safe_moves.Identity.of(target), safe_moves.Identity.of(_temp(target))
    return held is not None and copy is not None and held.size == 0 and copy.size > 0


def _copy(source: str, target: str) -> str:
    """Geprüft kopieren: Zwischenname, SHA-256 von Original und Kopie, exklusiv umbenennen. Liefert die SHA-256.

    Liegt am Ziel schon derselbe Inhalt, zählt das als erledigt; anderer Inhalt bleibt unberührt und ist ein Fehler.
    """
    os.makedirs(os.path.dirname(target), exist_ok=True)
    temp = _temp(target)
    there, original = safe_moves.Identity.of(target), safe_moves.Identity.of(source)
    if there and original and there.size == original.size and (known := _sha256(source)) == _sha256(target):
        if os.path.lexists(temp):
            os.unlink(temp)
        return known  # schon da: nicht noch einmal schreiben
    if _held(target):
        os.unlink(target)
    if os.path.lexists(temp):
        os.unlink(temp)  # Rest eines abgebrochenen Laufs
    digest = hashlib.sha256()
    try:
        with open(source, "rb") as src:
            out = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
            with os.fdopen(out, "wb") as copy:
                while block := src.read(_BLOCK):
                    digest.update(block)
                    copy.write(block)
                copy.flush()
                os.fsync(copy.fileno())
        shutil.copystat(source, temp)
        if _sha256(temp) != digest.hexdigest():
            raise OSError(errno.EIO, tr("Die Kopie von {path} weicht vom Original ab", path=source))
        try:
            safe_moves.rename_exclusive(temp, target)
        except FileExistsError:
            if _sha256(target) != digest.hexdigest():
                raise OSError(errno.EEXIST, tr("Am Ziel liegt schon eine andere Datei: {path}", path=target))
            os.unlink(temp)
    except BaseException:
        if os.path.lexists(temp):
            os.unlink(temp)
        raise
    return digest.hexdigest()


def _fits(source: str, target: str) -> bool:
    """Kann die Datei dort stehen: Der Platz ist frei, oder derselbe Inhalt liegt schon da."""
    return not os.path.lexists(target) or _held(target) or _same(source, target)


def _missing(source: str, target: str) -> int:
    """Bytes, die für diese Kopie noch gebraucht werden. Der Rest eines abgebrochenen Laufs wird vorher frei."""
    size, there, rest = (safe_moves.Identity.of(path) for path in (source, target, _temp(target)))
    if size is None or there is not None and there.size == size.size:
        return 0
    return max(0, size.size - (rest.size if rest else 0))


def _backup_places(result: Plan, rows: list[Row]) -> dict[str, str]:
    """Quelle → Platz in der Sicherung. Ist der Name dort schon anders vergeben, bekommt die ganze Aufnahme „ (2)“ usw.

    RAW, JPG und Begleitdateien behalten so einen gemeinsamen Namen, auch wenn ein Teil schon in einem früheren Lauf kam.
    """
    folder = result.backup_root
    if not folder:
        return {}
    shots: dict[tuple[str, str, str], list[Row]] = {}
    for row in rows:
        relative = Path(row.relative or os.path.relpath(row.target, result.target_root))
        shots.setdefault((*_shot(row.source), str(relative.with_suffix(""))), []).append(row)
    others: dict[tuple[str, str], list[str]] = {}
    for row in result.rows:
        if row.reason in (IMPORTED, PRESENT):
            others.setdefault(_shot(row.source), []).append(row.source)
    places, taken, finder = {}, set(), sidecars.Finder()
    for (*shot, stem), members in shots.items():
        # Beim Umbenennen kann sich die Endung unterscheiden, deshalb die vom Ziel
        family = {source: Path(source).suffix for source in others.get(tuple(shot), [])}
        family |= {row.source: Path(row.relative or row.target).suffix for row in members}
        number = 1
        while True:
            base = os.path.join(folder, stem + (f" ({number})" if number > 1 else ""))
            found = {source: base + suffix for source, suffix in family.items()}
            free = all(sidecars.name_key(p) not in taken and _fits(s, p) for s, p in found.items())
            # Fremde Begleitdateien stören nur, solange noch kein Foto dieser Aufnahme dort liegt
            if free and (any(os.path.lexists(p) and not _held(p) for p in found.values())
                         or all(_fits(s, p) for s, p in sidecars.plan(list(found.items()), finder, copy=True))):
                break
            number += 1
        places |= {row.source: found[row.source] for row in members}
        taken |= {sidecars.name_key(found[row.source]) for row in members}
    return places


def _shot(source: str) -> tuple[str, str]:
    return os.path.dirname(source), sidecars.name_key(Path(source).stem)


def run(catalog: Catalog, result: Plan, progress: Callable[[int, int], None] = lambda *a: None,
        cancelled: Callable[[], bool] = lambda: False) -> Outcome:
    outcome = Outcome()
    known, begun = catalog.imported(result.card), catalog.open_imports(result.card)
    rows, keys = [], {}
    for row in result.ready:
        try:
            info = os.stat(row.source)
        except OSError as error:
            outcome.errors.append((row.source, error.strerror or str(error)))
            continue
        key = keys[row.source] = _relative(result.root, row.source), info.st_size, info.st_mtime_ns
        if key in begun and begun[key].copied:  # der Plan kann älter sein als das Einsortieren
            row = replace(row, target=begun[key].target, relative=begun[key].relative, copied=True)
        elif key in known and key not in begun:  # inzwischen fertig geworden
            row = replace(row, copied=True)
        rows.append(row)
    places = _backup_places(result, rows)
    if rows:
        os.makedirs(result.target_root, exist_ok=True)  # die Inbox kann noch fehlen
        for folder, need in ((result.target_root, sum(_missing(r.source, r.target) for r in rows if not r.copied)),
                             (result.backup_root, sum(_missing(s, p) for s, p in places.items()))):
            if folder and shutil.disk_usage(folder).free < need:
                raise OSError(errno.ENOSPC, tr("Auf {folder} ist nicht genug Platz.", folder=folder))
    finished: dict[str, Row] = {}
    for number, row in enumerate(rows, 1):
        if cancelled():
            outcome.remaining = len(rows) - number + 1
            break
        progress(number, len(rows))
        key = keys[row.source]
        try:
            relative = row.relative or os.path.relpath(row.target, result.target_root)
            digest = ""
            if not row.copied:
                catalog.open_import(result.card, key, row.target, relative, False)
                digest = _copy(row.source, row.target)
                catalog.open_import(result.card, key, row.target, relative, True)
                catalog.record_import(result.card, *key, digest, row.target)
            elif key not in known:  # lag schon am Ziel, ohne dass der Katalog es weiß
                catalog.open_import(result.card, key, row.target, relative, True)
                catalog.record_import(result.card, *key, _sha256(row.source), row.target)
            if row.source in places:
                backup = _copy(row.source, places[row.source])
                if digest and backup != digest:
                    raise OSError(errno.EIO, tr("Die Sicherung von {path} weicht ab", path=row.source))
        except OSError as error:
            outcome.errors.append((row.source, error.strerror or str(error)))
            continue
        finished[row.source] = row
    waiting = _companions(catalog.open_imports(result.card), keys, places, finished, outcome)
    catalog.close_imports(result.card, [keys[source] for source in finished if source not in waiting])
    outcome.done = [(source, row.target) for source, row in finished.items()]
    return outcome


def _companions(begun: dict, keys: dict, places: dict[str, str], finished: dict[str, Row], outcome: Outcome) -> set[str]:
    """Sprachnotizen, XMP usw. kopieren; geteilte immer, die Karte behält ihre. Liefert die Fotos, bei denen eine fehlt."""
    follow = sidecars.planner([(source, source) for source in finished])
    waiting, pairs = set(), []
    for source, row in finished.items():
        if os.path.lexists(row.target):
            pairs.append((source, row.target))
        elif follow.companions([source]) and _away(begun.get(keys[source]), row.target):
            waiting.add(source)
            outcome.errors.append((source, tr("Die Kopie ist gerade nicht erreichbar: {path}", path=row.target)))
        # sonst hat der Benutzer die Kopie entfernt: Dann braucht sie auch keine Begleitdateien
    missing = set()
    for photos in (pairs, [(source, places[source]) for source in finished if source in places]):
        for source, target in sidecars.plan(photos, copy=True):
            try:
                _copy(source, target)
            except OSError as error:
                outcome.errors.append((source, error.strerror or str(error)))
                if error.errno != errno.EEXIST:  # eine andere Datei dort, etwa bearbeitet: einmal melden, nicht ewig warten
                    missing.add(source)
    if missing:
        waiting |= {source for source in finished if missing.intersection(follow.companions([source]))}
    return waiting


def _away(entry: OpenImport | None, target: str) -> bool:
    """Fehlt die Kopie nur, weil ihr Laufwerk nicht da ist? Ist es unbekannt, gilt das bei fehlendem Ordner."""
    if entry is None:
        return False
    if not entry.mount:
        return not os.path.isdir(os.path.dirname(target))
    return not os.path.ismount(entry.mount)
