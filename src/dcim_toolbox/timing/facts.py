"""Aufnahmen für die Zeitprüfung aus Dateien und Katalog lesen; Korrekturen anwenden und zurücknehmen."""

from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime

from .. import formats, metadata, redate
from ..catalog import Catalog
from . import zones
from .hints import Capture


def captures(catalog: Catalog, paths: list[str], progress: Callable[[int, int], None] = lambda *a: None,
             cancelled: Callable[[], bool] = lambda: False) -> list[Capture] | None:
    """Fotos und Videos mit Aufnahmedatum. Korrekturen aus dem Katalog gelten, von Hand gesetzte Orte zählen mit.

    Videos, die nur einen UTC-Zeitpunkt tragen, hat DIP in die Zone dieses Rechners umgerechnet; die Prüfung sieht
    diesen Abstand als den der Kamera.
    """
    media = [p for p in paths if formats.kind(p) in ("image", "raw", "video")]
    placed = catalog.placed(media)
    fixed = catalog.retimed(media)
    system = zones.system_zone()
    result = []
    for number, path in enumerate(media, 1):
        if cancelled():
            return None
        progress(number, len(media))
        if not os.path.isfile(path):
            continue
        meta = metadata.read(path)
        if meta.taken is None:
            continue
        taken, offset = meta.taken, meta.offset
        if not offset and meta.utc:
            offset = zones.offset_at(system, meta.utc)
        if path in fixed:
            taken, offset = fixed[path].taken, fixed[path].offset or offset
        point, manual = None, False
        if meta.lat is not None and meta.lon is not None:
            point = meta.lat, meta.lon
        elif path in placed and (where := catalog.location(path)):
            point, manual = where, True
        result.append(Capture(path, meta.fields.get("Kamera", ""), taken, offset, point, manual, meta.gps_time))
    return result


@dataclass
class Applied:
    changed: list[str] = field(default_factory=list)  # im Katalog korrigiert
    written: list[str] = field(default_factory=list)  # auch in der Datei
    errors: list[tuple[str, str]] = field(default_factory=list)


def apply(catalog: Catalog, corrections: dict[str, tuple[datetime, str]], write: bool = False,
          progress: Callable[[int, int], None] = lambda *a: None) -> Applied:
    """Korrekturen in den Katalog; mit `write` auch in JPEG- und TIFF-Dateien, die ein Datumsfeld haben."""
    result = Applied(changed=catalog.retime(corrections))
    if not write:
        return result
    for number, path in enumerate(result.changed, 1):
        progress(number, len(result.changed))
        if not redate.correctable(path):
            continue
        before = catalog.retimed([path])[path]
        try:
            file_offset = redate.correct(path, *corrections[path])
        except (ValueError, OSError) as error:
            result.errors.append((path, str(error)))
            continue
        # Bei einer zweiten Korrektur bleibt der Abstand, der ursprünglich in der Datei stand
        catalog.mark_written(path, True, before.file_offset if before.written else file_offset)
        result.written.append(path)
    return result


def undo(catalog: Catalog, paths: list[str]) -> Applied:
    """Korrekturen zurücknehmen; was in Dateien geschrieben wurde, wird dort zuerst zurückgeschrieben."""
    result = Applied()
    for path, entry in catalog.retimed(paths).items():
        if entry.written:
            try:
                redate.correct(path, entry.original, entry.file_offset)
            except (ValueError, OSError) as error:
                result.errors.append((path, str(error)))
                continue
            result.written.append(path)
        result.changed += catalog.undo_retime([path])
    return result
