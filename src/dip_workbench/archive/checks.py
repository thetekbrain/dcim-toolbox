"""Einen Prüflauf ausführen: Archiv prüfen, Bestand einlesen, Regeln anwenden, auf Wunsch SHA-256 bilden, speichern.

Liest nur. Ändert sich eine Datei während des Lesens (Größe oder Zeit), zählt ihre Prüfsumme nicht und der Lauf gilt
als unvollständig, wie in Revisor.
"""

from __future__ import annotations

import hashlib
import os
import time
from collections import Counter
from collections.abc import Callable

from ..catalog import Catalog
from ..i18n import tr
from . import registry, rules as profile_rules, scan as scanning, store

_BLOCK = 1024 * 1024


class ArchiveError(Exception):
    """Das Archiv ist nicht bereit: nicht angeschlossen, ein anderer Ordner, falsches Dateisystem …"""


class FileChanged(OSError):
    pass


def sha256(path: str, size: int, mtime_ns: int) -> str:
    """Prüfsumme einer Datei, die beim Einlesen so groß und so alt war. Sonst FileChanged."""
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
    try:
        def same() -> bool:
            info = os.fstat(fd)
            return info.st_size == size and info.st_mtime_ns == mtime_ns
        if not same():
            raise FileChanged(tr("Datei hat sich seit dem Einlesen verändert"))
        digest = hashlib.sha256()
        while block := os.read(fd, _BLOCK):
            digest.update(block)
        if not same():
            raise FileChanged(tr("Datei hat sich beim Lesen verändert"))
        return digest.hexdigest()
    finally:
        os.close(fd)


def run(catalog: Catalog, archive_id: int, keep_apart: list[str], hashes: bool = False,
        progress: Callable[[str, int, int], None] = lambda *a: None, cancelled: Callable[[], bool] = lambda: False,
        probe: registry.Probe | None = None) -> str | None:
    """Kennung des gespeicherten Laufs, None nach Abbruch. ArchiveError, wenn das Archiv nicht bereit ist."""
    archive = store.archive(catalog, archive_id)
    status = registry.evaluate(archive.root, archive.volume, archive.inode, keep_apart, probe)
    if not status.ok:
        raise ArchiveError(status.problems())
    started = time.time()
    inventory = scanning.scan(archive.root, cancelled=cancelled, progress=lambda n: progress("scan", n, 0))
    if inventory.cancelled:
        return None
    checks = profile_rules.for_profile(archive.profile, archive.pattern)
    inbox_name = store.sorting(catalog, archive_id)[0]
    inbox = inbox_name + "/"  # dort liegt Unsortiertes mit Absicht
    entries, by_rule, by_reason = [], Counter(), Counter()
    evaluated = passed = 0
    hash_errors: list[tuple[str, str]] = []
    for number, file in enumerate(inventory.files, 1):
        if cancelled():
            return None
        results = [] if file.path.startswith(inbox) else [rule.evaluate(file.path) for rule in checks]
        failed = tuple((r.rule, r.reason) for r in results if r.status == profile_rules.FAILED)
        if any(r.status != profile_rules.NOT_APPLICABLE for r in results):
            evaluated += 1
            passed += not failed
        by_rule.update(rule for rule, _ in failed)
        by_reason.update(reason for _, reason in failed)
        digest = None
        if hashes:
            progress("hash", number, len(inventory.files))
            try:
                digest = sha256(os.path.join(archive.root, file.path), file.size, file.mtime_ns)
            except OSError as error:
                hash_errors.append((file.path, error.strerror or str(error)))
        entries.append(store.Entry(file.path, file.size, file.mtime_ns, digest, failed))
    complete = inventory.complete and not hash_errors
    summary = {
        "files": len(inventory.files), "bytes": inventory.bytes, "folders": len(inventory.folders),
        "empty_folders": inventory.empty_folders, "links": inventory.links, "skipped": inventory.skipped,
        "excluded": inventory.excluded, "scan_errors": inventory.errors, "hash_errors": hash_errors,
        "evaluated": evaluated, "passed": passed, "affected": evaluated - passed,
        "findings": sum(by_rule.values()), "by_rule": dict(by_rule), "by_reason": dict(by_reason),
        "inbox": inbox_name,  # der Bericht wertet den Lauf mit der Inbox aus, die damals galt
        "volume": status.volume.filesystem if status.volume else "",
    }
    return store.save(catalog, archive_id, started, archive.profile, [r.expected for r in checks], complete, hashes,
                      summary, entries)
