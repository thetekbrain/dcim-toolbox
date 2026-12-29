"""Ins Archiv einsortieren (Phase 4; aus Revisor `plan.ts`, `organize.ts`, `cameras.ts`, `direct.ts`).

Ein Plan entsteht für eine Liste von Dateien: die Inbox des Archivs, einen Ordner darin (Ordnerlauf) oder die Dateien
eines Workflows. Er liest nur. Ausgeführt wird über `moves.run` mit Journal, Rücknahme und Begleitdateien.

- Das Ziel folgt dem Profil des Archivs (PLAN.md, E5). DIP-Standard: Ordner nach dem Muster, der Name bleibt, bei
  belegtem Namen „ (2)“. Revisor: `Kamera/JJJJ/MM/TT`, Name `JJJJ-MM-TT-HHmmss`, bei belegtem Namen „-01“ usw.
- Die Kamera bestimmt den Ordner über eine Zuordnung, die du der App beibringst. Ohne Zuordnung bleibt die Datei im
  Profil Revisor liegen, im Profil DIP-Standard gilt der Name der Kamera.
- Liegt eine Datei bitgleich schon im Archiv (SHA-256), bleibt sie, wo sie ist („Bereits im Archiv“). Die Kopie im Archiv
  wird nicht angefasst. Prüfsummen eines früheren Prüflaufs zählen mit, wenn Größe und Zeit gleich sind.
- Was so bleiben soll (`archive/kept.py`), bleibt liegen, bevor die App es liest.
- Aufnahmen mit mehreren Dateien (RAW und JPG mit gleichem Namen) gehen zusammen oder gar nicht.
"""

from __future__ import annotations

import os
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path

from .. import batch, organize, sidecars
from ..archive import checks, kept, registry, rules, scan as scanning, store
from ..catalog import Catalog
from ..i18n import tr
from . import moves as safe_moves

READY, CORRECT = "ready", "correct"
NO_DATE, NO_TIME, UNKNOWN_CAMERA = "no_date", "no_time", "unknown_camera"
ARCHIVED, DUPLICATE, HELD, UNREADABLE, NOT_MEDIA = "archived", "duplicate", "held", "unreadable", "not_media"
KEPT = "kept"

_HASHES: dict[tuple[str, int, int], str] = {}  # (Pfad, Größe, Zeit) → SHA-256, für wiederholte Vorschauen


@dataclass(frozen=True)
class Row:
    path: str
    target: str | None
    reason: str
    detail: str = ""  # bei ARCHIVED und DUPLICATE die andere Datei, bei HELD die Ursache, sonst die Kamera


@dataclass
class Plan:
    archive: store.Archive
    rows: list[Row] = field(default_factory=list)

    @property
    def moves(self) -> list[tuple[str, str]]:
        return [(r.path, r.target) for r in self.rows if r.reason == READY and r.target]

    def count(self, reason: str) -> int:
        return sum(r.reason == reason for r in self.rows)

    def unknown_cameras(self) -> dict[str, int]:
        """Kamera → Zahl der Dateien, die auf eine Zuordnung warten. Leer heißt: ohne Angabe zur Kamera."""
        found: dict[str, int] = defaultdict(int)
        for row in self.rows:
            if row.reason == UNKNOWN_CAMERA:
                found[row.detail] += 1
        return dict(found)


def reason_label(reason: str) -> str:
    return {READY: tr("Wird einsortiert"), CORRECT: tr("Liegt schon richtig"), NO_DATE: tr("Ohne Aufnahmedatum"),
            NO_TIME: tr("Ohne Uhrzeit"), UNKNOWN_CAMERA: tr("Kamera ohne Ordner"),
            ARCHIVED: tr("Bereits im Archiv"), DUPLICATE: tr("Doppelt in dieser Auswahl"),
            HELD: tr("Wartet auf eine Datei derselben Aufnahme"), UNREADABLE: tr("Nicht lesbar"),
            NOT_MEDIA: tr("Kein Foto oder Video"), KEPT: tr("Soll so bleiben")}.get(reason, reason)


def folder_suggestion(camera: str) -> str:
    """Ordnername für eine Kamera ohne Zuordnung (wie Revisor): „Apple iPhone 13 Pro“ → „iPhone“, „NIKON Z 6“ →
    „Nikon“."""
    words = camera.split()
    if not words:
        return ""
    brand = words[0]
    word = words[1] if len(words) > 1 else ""
    if word and not any(c.isdigit() for c in word) and not word.upper().startswith(brand.upper()) \
            and word[0].islower():
        name = word
    else:
        name = brand.capitalize() if brand.isupper() else brand
    return name.replace("/", "").replace("\\", "").replace(":", "").lstrip(".")


def _inside(folder: str, path: str) -> bool:
    return path == folder or path.startswith(folder.rstrip(os.sep) + os.sep)


def scope_files(catalog: Catalog, archive: store.Archive, scope: str) -> tuple[str, list[str]]:
    """(Ordner, Dateien darin) für „inbox“ oder einen Ordner relativ zum Archiv. Versteckte Dateien zählen nicht."""
    inbox = store.sorting(catalog, archive.id)[0]
    relative = inbox if scope == "inbox" else store._folder_name(scope)
    if not relative:
        raise ValueError(tr("Bitte einen Ordner im Archiv wählen, nicht das ganze Archiv."))
    if scope != "inbox" and (relative == inbox or relative.startswith(inbox + "/")):
        raise ValueError(tr("Für die Inbox den Inbox-Lauf verwenden."))
    if scope != "inbox" and inbox.startswith(relative + "/"):
        raise ValueError(tr("Der Ordner enthält die Inbox: {folder}", folder=relative))
    folder = os.path.join(archive.root, relative)
    if not os.path.isdir(folder) or os.path.islink(folder):
        raise FileNotFoundError(tr("Den Ordner gibt es im Archiv nicht: {folder}", folder=relative))
    found = scanning.scan(folder)
    return folder, [os.path.join(folder, f.path) for f in found.files
                    if not any(part.startswith(".") for part in f.path.split("/"))]


def _hash(path: str) -> str | None:
    try:
        info = os.stat(path)
    except OSError:
        return None
    key = (path, info.st_size, info.st_mtime_ns)
    if key not in _HASHES:
        try:
            _HASHES[key] = checks.sha256(path, info.st_size, info.st_mtime_ns)
        except OSError:
            return None
    return _HASHES[key]


def _archived(catalog: Catalog, archive: store.Archive, candidates: list[str], progress: Callable[[int, int], None],
              cancelled: Callable[[], bool]) -> dict[str, str] | None:
    """Kandidat → gleiche Datei im Archiv (relativ). None nach Abbruch."""
    own = set(candidates)
    sizes: dict[int, list[str]] = defaultdict(list)
    for path in candidates:
        try:
            sizes[os.stat(path).st_size].append(path)
        except OSError:
            pass
    known: dict[tuple[str, int, int], str] = {}  # Prüfsummen des jüngsten Laufs mit Prüfsummen
    hashed = next((r for r in store.runs(catalog, archive.id) if r.hashed), None)
    if hashed:
        known = {(e.path, e.size, e.mtime_ns): e.sha256 for e in store.entries(catalog, hashed.id).values()
                 if e.sha256 and e.size in sizes}
    others = [f for f in scanning.scan(archive.root, cancelled=cancelled).files
              if f.size in sizes and os.path.join(archive.root, f.path) not in own]
    if cancelled():
        return None
    by_hash: dict[str, str] = {}
    total = len(others) + sum(len(v) for v in sizes.values())
    done = 0
    for file in others:
        if cancelled():
            return None
        done += 1
        progress(done, total)
        digest = known.get((file.path, file.size, file.mtime_ns)) or _hash(os.path.join(archive.root, file.path))
        if digest:
            by_hash.setdefault(digest, file.path)
    result = {}
    present = {f.size for f in others}
    for path in candidates:
        if cancelled():
            return None
        done += 1
        progress(done, total)
        try:
            size = os.stat(path).st_size
        except OSError:
            continue
        if size in present and (digest := _hash(path)) and digest in by_hash:
            result[path] = by_hash[digest]
    return result


def _duplicates(candidates: list[str]) -> dict[str, str]:
    """Spätere Datei → erste Datei mit gleichem Inhalt in dieser Auswahl."""
    sizes: dict[int, list[str]] = defaultdict(list)
    for path in sorted(candidates):
        try:
            sizes[os.stat(path).st_size].append(path)
        except OSError:
            pass
    result, first = {}, {}
    for paths in sizes.values():
        if len(paths) < 2:
            continue
        for path in paths:
            if digest := _hash(path):
                if digest in first:
                    result[path] = first[digest]
                else:
                    first[digest] = path
    return result


def plan(catalog: Catalog, archive_id: int, paths: list[str], keep_apart: list[str],
         probe: registry.Probe | None = None, progress: Callable[[str, int, int], None] = lambda *a: None,
         cancelled: Callable[[], bool] = lambda: False) -> Plan | None:
    """Was mit jeder Datei geschähe. Liest nur. None nach Abbruch; checks.ArchiveError, wenn das Archiv fehlt."""
    archive = store.archive(catalog, archive_id)
    status = registry.evaluate(archive.root, archive.volume, archive.inode, keep_apart, probe)
    if not status.ok:
        raise checks.ArchiveError(status.problems())
    result = Plan(archive)
    rows: dict[str, Row] = {}
    paths = list(dict.fromkeys(paths))
    media = []
    for path in paths:
        suffix = os.path.splitext(path)[1].lower()
        if suffix in sidecars.SUFFIXES:
            continue  # gehen mit ihrer Datei
        if suffix in rules.MEDIA:
            media.append(path)
        else:
            rows[path] = Row(path, None, NOT_MEDIA)
    spared = kept.protected(catalog, media)
    rows |= {path: Row(path, None, KEPT) for path in spared}
    media = [path for path in media if path not in spared]
    progress("read", 0, len(media))
    read = {s.path: s for s in catalog.corrected(organize.sources(media))}
    if cancelled():
        return None
    revisor = archive.profile == "revisor"
    pattern = rules.REVISOR_FOLDERS if revisor else archive.pattern
    uses_camera = "{kamera}" in pattern or "{camera}" in pattern
    known_cameras = store.cameras(catalog)
    usable: dict[str, batch.Source] = {}
    for path in media:
        source = read.get(path)
        if source is None:
            rows[path] = Row(path, None, UNREADABLE)
        elif not source.dated:
            rows[path] = Row(path, None, NO_DATE)
        elif revisor and not source.has_time:
            rows[path] = Row(path, None, NO_TIME)
        elif uses_camera and source.camera not in known_cameras and (revisor or not source.camera):
            if revisor:
                rows[path] = Row(path, None, UNKNOWN_CAMERA, source.camera)
            else:
                usable[path] = source
        else:
            camera = known_cameras.get(source.camera, source.camera)
            usable[path] = replace(source, camera=camera) if uses_camera else source
    archived = _archived(catalog, archive, list(usable), lambda d, t: progress("hash", d, t), cancelled)
    if archived is None:
        return None
    for path, copy in archived.items():
        rows[path] = Row(path, None, ARCHIVED, copy)
        usable.pop(path)
    for path, first in _duplicates(list(usable)).items():
        rows[path] = Row(path, None, DUPLICATE, first)
        usable.pop(path)
    # Eine Aufnahme geht ganz oder gar nicht
    groups: dict[str, list[str]] = defaultdict(list)
    for path in media:
        groups[batch._key(os.path.splitext(path)[0])].append(path)
    for members in groups.values():
        cause = next((p for p in members if p in rows), None)
        if cause:
            for path in members:
                if path not in rows:
                    rows[path] = Row(path, None, HELD, cause)
                    usable.pop(path, None)
    base = os.path.join(archive.root, store.sorting(catalog, archive_id)[1])
    targets = _revisor_targets(list(usable.values()), base) if revisor else \
        dict(organize_targets(list(usable.values()), pattern, base))
    for path in usable:
        target = targets.get(path)
        rows[path] = Row(path, target, READY) if target else Row(path, None, CORRECT)
    result.rows = sorted(rows.values(), key=lambda r: batch._key(r.path))
    return result


def organize_targets(sources: list[batch.Source], pattern: str, base: str) -> list[tuple[str, str]]:
    moves, _ = organize.plan(sources, pattern, base)
    return [(m.source, m.target) for m in moves]


def _revisor_targets(sources: list[batch.Source], base: str) -> dict[str, str]:
    """Ziele im Profil Revisor: `Kamera/JJJJ/MM/TT/JJJJ-MM-TT-HHmmss[-01].ext`. Ein Name gehört ganz einer Aufnahme,
    auch über Endungen hinweg: Fremde RAW- und JPG-Dateien bekommen nie denselben Namen."""
    groups: dict[str, list[batch.Source]] = defaultdict(list)
    for source in sources:
        groups[batch._key(os.path.splitext(source.path)[0])].append(source)
    taken: dict[str, set[str]] = {}  # Ordner → belegte Namen ohne Endung (klein)

    def stems(folder: str) -> set[str]:
        if folder not in taken:
            try:
                names = os.listdir(folder)
            except OSError:
                names = []
            taken[folder] = {os.path.splitext(n)[0].casefold() for n in names}
        return taken[folder]

    result = {}
    for group in sorted(groups.values(), key=lambda g: (g[0].taken, g[0].path)):
        best = group[0]
        folder = os.path.join(base, organize.folder(rules.REVISOR_FOLDERS, best))
        stem = best.taken.strftime("%Y-%m-%d-%H%M%S")
        current = {os.path.splitext(os.path.basename(s.path))[0] for s in group}
        if all(os.path.dirname(s.path) == folder for s in group) and len(current) == 1:
            name = current.pop()
            if name == stem or (name.startswith(stem + "-") and name[len(stem) + 1:].isdigit()
                                and name[len(stem) + 1:] != "00"):
                continue  # liegt schon richtig, auch mit Zähler
        used = stems(folder)
        number = 0
        while True:
            candidate = stem + (f"-{number:02d}" if number else "")
            if candidate.casefold() not in used:
                break
            number += 1
        used.add(candidate.casefold())
        for source in group:
            result[source.path] = os.path.join(folder, candidate + os.path.splitext(source.path)[1])
    return result


@dataclass
class Outcome:
    done: list[tuple[str, str]]
    errors: list[tuple[str, str]]
    removed: list[str]  # leere Ordner, die das Aufräumen entfernt hat
    journal: Path | None


def run(result: Plan, moved: Callable[[str, str], None], journal_dir: str | Path, clean: str | None = None,
        progress: Callable[[int, int], None] = lambda *a: None, cancelled: Callable[[], bool] = lambda: False,
        kind: str = "sort") -> Outcome:
    """Plan ausführen: verschieben mit Begleitdateien und Journal. `clean` ist der Ordner des Laufs (Inbox oder
    Ordnerlauf): Was darin leer wurde, entfernt die App im selben Journal; `clean` selbst bleibt bei der Inbox."""
    done, errors, journal = safe_moves.run(result.moves, moved, journal_dir, progress, cancelled, kind,
                                           sidecars.planner)
    removed = []
    if journal and clean and done:
        folders = set()
        for old, _ in done:
            folder = os.path.dirname(old)
            while _inside(clean, folder):
                folders.add(folder)
                if folder == clean:
                    break
                folder = os.path.dirname(folder)
        keep = {clean} if kind == "inbox" else {result.archive.root}
        removed = safe_moves.remove_empty(journal, sorted(folders), keep)
    return Outcome(done, errors, removed, journal)
