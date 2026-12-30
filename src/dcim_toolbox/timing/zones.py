"""Zeitzonen: Abstand zu UTC, Umrechnen einer Kamerauhr in die Ortszeit (aus Revisor `time-zone.ts`)."""

from __future__ import annotations

import os
import re
from datetime import datetime, timezone
from functools import lru_cache
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError, available_timezones

from ..i18n import tr

_OFFSET = re.compile(r"([+-])(\d\d):(\d\d)")


@lru_cache(maxsize=256)
def _zone(name: str) -> ZoneInfo:
    if not re.fullmatch(r"UTC|[A-Za-z_]+(?:/[A-Za-z0-9_+-]+)+", name or ""):
        raise ValueError(tr("Bitte eine Zeitzone wie Europe/Berlin wählen."))
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError) as error:
        raise ValueError(tr("Bitte eine Zeitzone wie Europe/Berlin wählen.")) from error


def valid(name: str) -> bool:
    try:
        _zone(name)
    except ValueError:
        return False
    return True


def names() -> list[str]:
    """Alle Zonen zur Auswahl, ohne alte Kurznamen."""
    return sorted(z for z in available_timezones() if "/" in z and not z.startswith(("Etc/", "SystemV/")))


def system_zone() -> str:
    """Zeitzone dieses Rechners als IANA-Name; „UTC“, wenn er sich nicht bestimmen lässt."""
    try:
        target = os.path.realpath("/etc/localtime")
    except OSError:
        return "UTC"
    _, found, name = target.partition("zoneinfo/")
    return name if found and valid(name) else "UTC"


def minutes(offset: str) -> int:
    match = _OFFSET.fullmatch(offset or "")
    if not match:
        return 0
    return (-1 if match[1] == "-" else 1) * (int(match[2]) * 60 + int(match[3]))


def text(minutes_: int) -> str:
    sign = "-" if minutes_ < 0 else "+"
    return f"{sign}{abs(minutes_) // 60:02d}:{abs(minutes_) % 60:02d}"


def offset_at(zone: str, utc: datetime) -> str:
    """Abstand einer Zone zu UTC zu einem Zeitpunkt (UTC ohne tzinfo), etwa „+07:00“."""
    local = utc.replace(tzinfo=timezone.utc).astimezone(_zone(zone))
    return text(int(local.utcoffset().total_seconds()) // 60)


def wall_offset(zone: str, local: datetime) -> str:
    """Abstand zu UTC für eine Uhrzeit in dieser Zone; bei der Zeitumstellung die frühere Lesart."""
    return text(int(local.replace(tzinfo=_zone(zone), fold=0).utcoffset().total_seconds()) // 60)


def offset_zone(offset: str) -> str | None:
    """Fester Abstand als Zone, nur bei ganzen Stunden. Etc-Zonen tragen das Vorzeichen umgekehrt."""
    match = _OFFSET.fullmatch(offset or "")
    if not match or match[3] != "00":
        return None
    hours = int(match[2])
    return "UTC" if not hours else f"Etc/GMT{'-' if match[1] == '+' else '+'}{hours}"


def to_utc(local: datetime, zone: str) -> datetime:
    """Eine Uhrzeit dieser Zone als UTC-Zeitpunkt; Fehler, wenn sie doppelt oder gar nicht vorkommt."""
    info = _zone(zone)
    found = {local.replace(tzinfo=info, fold=fold).astimezone(timezone.utc).replace(tzinfo=None)
             for fold in (0, 1)}
    fits = [utc for utc in found
            if utc.replace(tzinfo=timezone.utc).astimezone(info).replace(tzinfo=None) == local]
    if len(fits) != 1:
        raise ValueError(tr("Die Uhrzeit ist bei der Zeitumstellung doppeldeutig.") if fits else
                         tr("Die Uhrzeit gibt es in dieser Zeitzone nicht."))
    return fits[0]


def convert(local: datetime, device_zone: str, capture_zone: str) -> datetime:
    """Uhrzeit einer Kamera, die in `device_zone` lief, als Ortszeit in `capture_zone`."""
    utc = to_utc(local, device_zone)
    return utc.replace(tzinfo=timezone.utc).astimezone(_zone(capture_zone)).replace(tzinfo=None)
