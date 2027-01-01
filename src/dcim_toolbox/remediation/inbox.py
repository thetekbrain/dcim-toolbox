"""Die Inbox eines Archivs für die Import-Seite aufteilen: neu, schon im Archiv, zu klären.

Rechnet nur mit dem Katalog und den Prüfsummen des jüngsten Prüflaufs und liest keine Datei. Deshalb steht die Seite auch
bei Zehntausenden Dateien gleich da. Verbindlich ist erst der Plan beim Einsortieren (`sorting.plan`), der die Dateien
selbst liest; die Gründe heißen hier wie dort.

- Eine Prüfsumme zählt nur, wenn Größe und Zeit der Datei noch dieselben sind, bei der Datei in der Inbox wie bei der im
  Archiv.
- Bei Dateien, die von einer Karte in die Inbox kamen, gilt auch die Prüfsumme vom Einlesen.
- Fehlt auf einer Seite die Prüfsumme, gilt eine Datei als neu, wenn keine im Archiv gleich groß ist. Sonst ist sie zu
  klären.
- Der Katalog merkt sich nicht, ob das Aufnahmedatum nur das Änderungsdatum ist. Ist es dasselbe und nennt weder der Name
  ein Datum noch die Datei eine Kamera, gilt sie als undatiert.
"""

from __future__ import annotations

import os
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import datetime

from .. import batch, metadata, organize, sidecars
from ..archive import checks, kept, registry, rules, store
from ..catalog import Catalog
from ..i18n import tr
from . import sorting

NEW, KNOWN, UNCLEAR = "new", "known", "unclear"  # die Reiter
UNREAD, UNCOMPARED = "unread", "uncompared"
# Warum eine Dublette beim Aufräumen liegen bleibt
CHANGED, SAME_FILE, COMPANION, NO_TRASH = "changed", "same_file", "companion", "no_trash"


@dataclass(frozen=True)
class Row:
    path: str
    reason: str
    detail: str = ""  # Zielordner, Kopie im Archiv (beide relativ zu ihm) oder die andere Datei
    size: int = 0  # nur bei Dubletten

    @property
    def tab(self) -> str:
        if self.reason in (sorting.READY, UNREAD):
            return NEW
        return KNOWN if self.reason == sorting.ARCHIVED else UNCLEAR

    @property
    def note(self) -> str:
        """Kurz unter der Miniatur."""
        if self.reason == sorting.READY:
            return self.detail
        return os.path.dirname(self.detail) if self.reason == sorting.ARCHIVED else reason_label(self.reason)

    @property
    def hint(self) -> str:
        """Ausführlich als Tooltip."""
        if self.reason == sorting.READY:
            return tr("Kommt nach: {folder}", folder=self.detail)
        return reason_label(self.reason) + (f": {self.detail}" if self.detail else "")


@dataclass
class Split:
    folder: str
    compared: bool  # gibt es überhaupt Prüfsummen?
    tabs: dict[str, list[Row]] = field(default_factory=lambda: {NEW: [], KNOWN: [], UNCLEAR: []})

    def count(self, reason: str) -> int:
        return sum(row.reason == reason for rows in self.tabs.values() for row in rows)


def reason_label(reason: str) -> str:
    return {UNREAD: tr("Noch nicht eingelesen"), UNCOMPARED: tr("Noch nicht mit dem Archiv verglichen"),
            sorting.DUPLICATE: tr("Doppelt in der Inbox"),
            CHANGED: tr("Nicht mehr gleich oder nicht lesbar"), SAME_FILE: tr("Dieselbe Datei wie im Archiv"),
            COMPANION: tr("XMP oder andere Begleitdatei fehlt im Archiv"),
            NO_TRASH: tr("Ließ sich nicht in den Papierkorb legen")}.get(reason) or sorting.reason_label(reason)


def _source(path: str, taken: str, camera: str, mtime_ns: int) -> batch.Source:
    when, named = datetime.fromisoformat(taken), metadata.date_from_name(path)
    changed = datetime.fromtimestamp(mtime_ns / 1e9).replace(microsecond=0)
    return batch.Source(path, when, has_time=not (named and not named[1] and when == named[0]), camera=camera or "",
                        dated=bool(named or camera or when != changed))


def _shot(path: str) -> str:
    """Dateien derselben Aufnahme (RAW und JPG) heißen bis auf die Endung gleich."""
    return batch._key(os.path.splitext(path)[0])


def whole_shots(result: Split, paths: list[str]) -> list[str]:
    """Ausgewählte Dateien und dazu, was unter „Neu“ zur selben Aufnahme gehört: Sie soll zusammenbleiben."""
    chosen = {_shot(path) for path in paths}
    return [row.path for row in result.tabs[NEW] if _shot(row.path) in chosen]


def split(catalog: Catalog, archive_id: int) -> Split:
    archive = store.archive(catalog, archive_id)
    inbox, base = store.sorting(catalog, archive_id)
    root = archive.root.rstrip("/") + "/"
    folder = root + inbox
    hashed = next((run for run in store.runs(catalog, archive_id) if run.hashed), None)
    result = Split(folder, hashed is not None)
    sums = {} if hashed is None else {path: (size, mtime, digest) for path, size, mtime, digest in catalog._all(
        "SELECT path,size,mtime_ns,sha256 FROM check_files WHERE run=? AND sha256 IS NOT NULL", (hashed.id,))}

    copied = catalog.import_sums(folder)  # beim Einlesen von einer Karte schon berechnet

    def digest(path: str, size: int, mtime_ns: int) -> str | None:
        known = sums.get(path[len(root):])
        if known and known[:2] == (size, mtime_ns):
            return known[2]
        # Die Zeit stammt von der Karte; HFS+ und exFAT speichern sie gröber
        known = copied.get(path)
        return known[2] if known and known[0] == size and abs(known[1] - mtime_ns) < 2_000_000_000 else None

    copies: dict[str, str] = {}
    sizes: set[int] = set()  # von Dateien im Archiv
    unsure: set[int] = set()  # dasselbe, nur von Dateien ohne gültige Prüfsumme
    waiting = []
    for row in catalog.in_archive(archive.root):
        path, size, mtime_ns = row[:3]
        if path.startswith(folder + "/"):
            waiting.append(row)
            continue
        sizes.add(size)
        if found := digest(path, size, mtime_ns):
            copies.setdefault(found, path[len(root):])
        else:
            unsure.add(size)

    cameras = store.cameras(catalog)
    revisor = archive.profile == "revisor"
    pattern = rules.REVISOR_FOLDERS if revisor else archive.pattern
    corrected = catalog.retimed([row[0] for row in waiting])
    rows: dict[str, Row] = {}
    first: dict[str, str] = {}
    for path, size, mtime_ns, taken, camera, read in waiting:
        found = digest(path, size, mtime_ns)
        if found in copies:
            rows[path] = Row(path, sorting.ARCHIVED, copies[found], size)
        elif found and first.setdefault(found, path) != path:
            rows[path] = Row(path, sorting.DUPLICATE, first[found][len(folder) + 1:])
        elif size in (unsure if found else sizes):
            rows[path] = Row(path, UNCOMPARED)
        elif os.path.splitext(path)[1].lower() not in rules.MEDIA:
            rows[path] = Row(path, sorting.NOT_MEDIA)
        elif not read or not taken:
            rows[path] = Row(path, UNREAD)
        else:
            source = _source(path, taken, camera, mtime_ns)
            if path in corrected:
                source = replace(source, taken=corrected[path].taken, has_time=True, dated=True)
            if not source.dated:
                rows[path] = Row(path, sorting.NO_DATE)
            elif revisor and not source.has_time:
                rows[path] = Row(path, sorting.NO_TIME)
            elif revisor and source.camera not in cameras:
                rows[path] = Row(path, sorting.UNKNOWN_CAMERA, source.camera)
            else:
                source = replace(source, camera=cameras.get(source.camera, source.camera))
                rows[path] = Row(path, sorting.READY, os.path.join(base, organize.folder(pattern, source)))
    # Eine Aufnahme geht ganz oder gar nicht, wie beim Einsortieren
    shots: dict[str, list[str]] = defaultdict(list)
    for path in rows:
        shots[_shot(path)].append(path)
    for members in shots.values():
        if cause := next((p for p in members if rows[p].tab != NEW), None):
            for path in members:
                if rows[path].tab == NEW:
                    rows[path] = Row(path, sorting.HELD, os.path.basename(cause))
    for path in sorted(rows, key=batch._key):
        result.tabs[rows[path].tab].append(rows[path])
    return result


# --- Dubletten wegräumen ---------------------------------------------------------------------------------------------

@dataclass
class Discarded:
    done: list[str] = field(default_factory=list)
    stayed: list[tuple[str, str]] = field(default_factory=list)  # (Datei, Grund)


def _identity(path: str) -> tuple[int, int, int, int]:
    info = os.lstat(path)
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def _same(first: str, second: str) -> bool:
    """Beide Dateien jetzt ganz lesen und vergleichen."""
    sizes = [_identity(path)[2:] for path in (first, second)]
    return sizes[0][0] == sizes[1][0] and checks.sha256(first, *sizes[0]) == checks.sha256(second, *sizes[1])


def _companions_known(path: str, copy: str, companions: list[str], finder: sidecars.Finder) -> bool:
    """Liegt jede Begleitdatei, die mitginge, mit gleichem Inhalt neben der Kopie im Archiv?"""
    there = [str(p) for p in finder.own(copy) + finder.shared(copy)]
    return all(any(os.path.splitext(other)[1].casefold() == os.path.splitext(companion)[1].casefold()
                   and _same(companion, other) for other in there) for companion in companions)


def _obstacle(path: str, copy: str, folder: str, finder: sidecars.Finder) -> tuple[str, list[str]]:
    """(Grund, warum die Datei bleiben muss, oder leer; Begleitdateien, die mitgehen)."""
    try:
        real, box = os.path.realpath(copy, strict=True), os.path.realpath(folder, strict=True)
        # Über eine Verknüpfung könnte beides dieselbe Datei sein: Dann ginge die einzige verloren
        if os.path.samefile(path, copy) or real.startswith(box + os.sep) \
                or not os.path.realpath(path, strict=True).startswith(box + os.sep):
            return SAME_FILE, []
        before = _identity(path), _identity(copy)
        if not _same(path, copy):
            return CHANGED, []
        companions = sidecars.orphaned([path], finder)
        if not _companions_known(path, copy, companions, finder):
            return COMPANION, []
        return ("" if (_identity(path), _identity(copy)) == before else CHANGED), companions
    except OSError:
        return CHANGED, []


def discard(catalog: Catalog, archive_id: int, rows: list[Row], keep_apart: list[str], trash: Callable[[str], bool],
            progress: Callable[[int, int], None] = lambda *a: None, cancelled: Callable[[], bool] = lambda: False,
            probe: registry.Probe | None = None) -> Discarded:
    """Dubletten der Inbox in den Papierkorb legen, eine nach der anderen; die Datei im Archiv bleibt immer.

    Vor jeder Datei liest die App sie und ihre Kopie im Archiv noch einmal ganz. Angaben wie Sterne und Schlagwörter
    gehen auf die Kopie über. ArchiveError, wenn das Archiv nicht bereit ist. Nimmt der Papierkorb gleich die erste Datei
    nicht an, gibt es wohl keinen, und der Lauf endet.
    """
    archive = store.archive(catalog, archive_id)
    status = registry.evaluate(archive.root, archive.volume, archive.inode, keep_apart, probe)
    if not status.ok:
        raise checks.ArchiveError(status.problems())
    folder = os.path.join(archive.root, store.sorting(catalog, archive_id)[0])
    rows = [row for row in rows if row.reason == sorting.ARCHIVED]
    spared = kept.protected(catalog, [row.path for row in rows])
    result, finder = Discarded(), sidecars.Finder()
    for number, row in enumerate(rows, 1):
        if cancelled():
            break
        progress(number, len(rows))
        if row.path in spared:
            result.stayed.append((row.path, sorting.KEPT))
            continue
        copy = os.path.join(archive.root, row.detail)
        reason, companions = _obstacle(row.path, copy, folder, finder)
        if reason:
            result.stayed.append((row.path, reason))
            continue
        catalog.ensure(copy)  # OSError, wenn die Kopie inzwischen fehlt: Dann darf nichts in den Papierkorb
        catalog.inherit_notes(copy, [row.path])  # vorher: Bricht der Lauf danach ab, ist nichts verloren
        if not trash(row.path):
            result.stayed.append((row.path, NO_TRASH))
            if not result.done:
                break
            continue
        catalog.set_missing([row.path])
        finder.drop(row.path)
        result.done.append(row.path)
        for companion in companions:
            if trash(companion):
                finder.drop(companion)
    return result
