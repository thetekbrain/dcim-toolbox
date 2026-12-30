"""Aufnahmezeiten auf Plausibilität prüfen (aus Revisor `media/src/time-check.ts` und `clock-fix.ts`).

Jede bekannte Ortszeit wird verglichen mit der Zeitzone am Aufnahmeort, mit der UTC-Zeit des GPS-Empfängers und mit
dem Nachtfenster. Kameras ohne Angabe zum Abstand gegen UTC gelten als in der Heimatzone gestellt.

Alle Geräte zusammen bilden Zeitgruppen: Eine Pause länger als `cluster_gap` beginnt eine neue. Geräte mit
verlässlicher Zeit (GPS-Zeit, oder Abstand passt zum GPS-Ort) markieren die Gruppen. Passt die Reihe einer Kamera erst
nach einem Versatz um ganze oder halbe Stunden dazu, wird dieser Versatz als falsche Zeitzone vorgeschlagen. Aufnahmen
ohne Ort leihen sich den Ort der Gruppe, in die sie fallen, oder eines anderen Geräts am selben Tag.

Hinweise:
- „zone“: Der Abstand der Kamera passt nicht zur Zeitzone am Aufnahmeort.
- „clock“: Die Kamerauhr weicht von der UTC-Zeit des GPS-Empfängers ab.
- „night“: Die Ortszeit liegt im Nachtfenster.
- „missing“: kein Ort, auch nicht von einem anderen Gerät.
- „shift“: Die Reihe passt erst nach einem Versatz zu den verlässlichen Geräten.
"""

from __future__ import annotations

import math
import os
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta

from ..geo import Zone
from . import zones

KINDS = ("shift", "zone", "clock", "night", "missing")
_TOLERANCE = timedelta(minutes=10)  # so weit darf die Kamerauhr von der GPS-Zeit abweichen


@dataclass(frozen=True)
class Settings:
    home_zone: str = "Europe/Berlin"
    night_start: int = 0  # Nachtfenster, Stunden der Ortszeit: von (einschließlich) bis (ausschließlich)
    night_end: int = 5
    cluster_gap: int = 120  # Minuten ohne Aufnahme, nach denen eine neue Zeitgruppe beginnt


@dataclass(frozen=True)
class Capture:
    """Was die Prüfung über eine Aufnahme wissen muss."""
    path: str
    camera: str
    local: datetime  # Uhrzeit, wie die Kamera sie aufschrieb
    offset: str = ""  # Abstand der Kamera zu UTC, leer ohne Angabe
    point: tuple[float, float] | None = None  # eigener Ort: GPS oder von Hand
    manual: bool = False  # `point` ist von Hand gesetzt
    gps_time: datetime | None = None  # UTC-Zeit des GPS-Empfängers


@dataclass(frozen=True)
class Hint:
    path: str
    kind: str
    camera: str
    day: str
    local: datetime
    offset: str  # Abstand der Kamera, angenommen, wenn `assumed`
    assumed: bool
    place: Zone | None = None
    # Woher der Ort stammt: gps, manual, pair (Datei derselben Aufnahme), cluster (Zeitgruppe), device (Gerät am Tag)
    source: str = ""
    lender: str = ""  # Gerät, von dem der Ort oder die Vergleichszeit stammt
    expected: str = ""  # Abstand, der am Ort gilt
    hours: float | None = None  # Versatz der Uhr
    point: tuple[float, float] | None = None  # geliehener Ort, zum Übernehmen


@dataclass(frozen=True)
class Series:
    """Hinweise einer Art für eine Kamera an einem Tag: So zeigt sich eine Reise als eine Zeile."""
    camera: str
    day: str
    kind: str
    count: int
    total: int  # Aufnahmen dieser Kamera an diesem Tag
    paths: tuple[str, ...]
    offset: str
    assumed: bool
    place: Zone | None = None
    source: str = ""
    lender: str = ""
    expected: str = ""
    hours: float | None = None


@dataclass
class Result:
    series: list[Series] = field(default_factory=list)
    hints: list[Hint] = field(default_factory=list)
    counts: dict[str, int] = field(default_factory=dict)
    # Pfad → (neue Ortszeit, Abstand) für Reihen mit Zeitzonenfehler
    corrections: dict[str, tuple[datetime, str]] = field(default_factory=dict)
    # Pfad → geliehener Ort für Dateien ohne eigenen Ort
    borrowed: dict[str, tuple[float, float]] = field(default_factory=dict)


@dataclass
class _Item:
    capture: Capture
    day: str
    offset: str
    assumed: bool
    utc: datetime
    point: tuple[float, float] | None
    source: str
    place: Zone | None
    drift: timedelta | None
    reliable: bool
    instant: datetime


@dataclass
class _Lend:
    place: Zone
    lender: str
    count: int = 0
    points: list[tuple[datetime, tuple[float, float]]] = field(default_factory=list)


@dataclass
class _Window:
    start: datetime
    end: datetime
    places: dict[str, _Lend] = field(default_factory=dict)
    cameras: set[str] = field(default_factory=set)


def _pair(path: str) -> str:
    """Dateien einer Aufnahme (RAW und JPG) teilen sich den Ort."""
    stem = os.path.splitext(os.path.basename(path))[0]
    return os.path.join(os.path.dirname(path), unicodedata.normalize("NFC", stem).casefold())


def _night(hour: int, start: int, end: int) -> bool:
    if start == end:
        return False
    return start <= hour < end if start < end else hour >= start or hour < end


def check(captures: list[Capture], settings: Settings,
          zone_of: Callable[[float, float], Zone | None]) -> Result:
    zones.offset_at(settings.home_zone, datetime(2000, 1, 1))  # prüft die Heimatzone vorab
    places: dict[tuple[float, float], Zone | None] = {}

    def place_of(point):
        if point not in places:
            places[point] = zone_of(*point)
        return places[point]

    shared: dict[str, tuple[float, float]] = {}
    for c in captures:
        if c.point:
            shared.setdefault(_pair(c.path), c.point)
    gap = timedelta(minutes=settings.cluster_gap)
    items: list[_Item] = []
    for c in captures:
        assumed = not c.offset
        offset = zones.wall_offset(settings.home_zone, c.local) if assumed else c.offset
        utc = c.local - timedelta(minutes=zones.minutes(offset))
        point = c.point or shared.get(_pair(c.path))
        source = ("manual" if c.manual else "gps") if c.point else ("pair" if point else "")
        place = place_of(point) if point else None
        fits = not assumed and place is not None and zones.offset_at(place.zone, utc) == offset
        drift = utc - c.gps_time if c.gps_time else None
        reliable = abs(drift) <= _TOLERANCE if drift is not None else fits
        items.append(_Item(c, c.local.strftime("%Y-%m-%d"), offset, assumed, utc, point, source, place, drift,
                           reliable, c.gps_time or utc))

    # Zeitfenster der verlässlichen Aufnahmen, mit den Orten darin
    windows: list[_Window] = []
    for item in sorted((i for i in items if i.reliable), key=lambda i: i.instant):
        if not windows or item.instant - windows[-1].end > gap:
            windows.append(_Window(item.instant, item.instant))
        last = windows[-1]
        last.end = item.instant
        last.cameras.add(item.capture.camera)
        if item.place:
            lend = last.places.setdefault(f"{item.capture.camera}|{item.place.zone}",
                                          _Lend(item.place, item.capture.camera))
            lend.count += 1
            lend.points.append((item.instant, item.point))
    margin = min(gap / 2, timedelta(minutes=30))

    def window_at(instant: datetime) -> _Window | None:
        return next((w for w in windows if w.start - margin <= instant <= w.end + margin), None)

    # Eine Reihe (Kamera und Tag), die erst nach einem Versatz zu den verlässlichen Fenstern passt
    groups: dict[str, list[_Item]] = {}
    for item in items:
        if not item.reliable:
            groups.setdefault(f"{item.capture.camera}|{item.day}", []).append(item)
    shifts: dict[str, tuple[timedelta, str]] = {}
    for key, group in groups.items() if windows else ():
        def score(shift: timedelta) -> int:
            return sum(1 for i in group
                       if (w := window_at(i.utc + shift)) and i.capture.camera not in w.cameras)
        base = score(timedelta())
        # Liegt die Reihe schon überwiegend bei den verlässlichen Geräten, stimmt ihre Uhr.
        if base * 2 >= len(group):
            continue
        best, found = base, []
        for step in range(-28, 29):
            if not step:
                continue
            value = score(timedelta(minutes=30 * step))
            if value > best:
                best, found = value, [step]
            elif value == best and value > base:
                found.append(step)
        if not found or best < max(2, math.ceil(len(group) * 0.6)) or max(found) - min(found) > 2:
            continue  # zu wenig Treffer oder mehrere weit auseinanderliegende Versätze
        step = next((f for f in found if f % 2 == 0), found[len(found) // 2])
        shift = timedelta(minutes=30 * step)
        w = window_at(group[0].utc + shift) or window_at(group[-1].utc + shift)
        shifts[key] = shift, ", ".join(sorted(w.cameras)) if w else ""

    # Orte je Tag, falls eine Aufnahme in kein Fenster fällt
    daily: dict[str, dict[str, _Lend]] = {}
    for item in items:
        if item.capture.point and not item.capture.manual and item.place:
            lend = daily.setdefault(item.day, {}).setdefault(
                f"{item.capture.camera}|{item.place.zone}", _Lend(item.place, item.capture.camera))
            lend.count += 1
            lend.points.append((item.instant, item.point))

    def most(entries: dict[str, _Lend], camera: str) -> _Lend | None:
        found = None
        for lend in entries.values():
            if lend.lender != camera and (found is None or lend.count > found.count):
                found = lend
        return found

    def nearest(lend: _Lend, instant: datetime) -> tuple[float, float]:
        return min(lend.points, key=lambda p: abs(p[0] - instant))[1]

    result = Result()
    totals: dict[str, int] = {}
    for item in items:
        c = item.capture
        key = f"{c.camera}|{item.day}"
        totals[key] = totals.get(key, 0) + 1
        base = Hint(c.path, "", c.camera, item.day, c.local, item.offset, item.assumed)
        shift, reference = shifts.get(key, (timedelta(), ""))
        place, source, lender, borrowed = item.place, item.source, "", None
        if not place:
            instant = item.utc + shift
            w = window_at(instant)
            if lend := (most(w.places, c.camera) if w else most(daily.get(item.day, {}), c.camera)):
                place, source, lender = lend.place, "cluster" if w else "device", lend.lender
                borrowed = nearest(lend, instant)
                result.borrowed[c.path] = borrowed
        hints = []
        if key in shifts:
            corrected = zones.minutes(item.offset) - int(shift.total_seconds()) // 60
            hints.append(replace(base, kind="shift", expected=zones.text(corrected),
                                 hours=shift.total_seconds() / 3600, lender=reference, place=place))
        hour = c.local.hour
        if place:
            expected = zones.offset_at(place.zone, item.utc + shift)
            if expected != item.offset:
                hints.append(replace(base, kind="zone", place=place, expected=expected, source=source,
                                     lender=lender, point=borrowed))
                hour = (item.utc + shift + timedelta(minutes=zones.minutes(expected))).hour
                result.corrections[c.path] = _correction(item, settings, place, expected, key in shifts)
        elif not item.point:
            hints.append(replace(base, kind="missing"))
        if item.drift is not None and abs(item.drift) > _TOLERANCE:
            hints.append(replace(base, kind="clock", hours=round(item.drift / timedelta(minutes=15)) / 4,
                                 place=place))
        # Eine Nachtaufnahme, die die falsche Zone erklärt, braucht keinen eigenen Hinweis.
        if _night(hour, settings.night_start, settings.night_end):
            hints.append(replace(base, kind="night", place=place))
        result.hints += hints

    grouped: dict[str, list[Hint]] = {}
    for hint in result.hints:
        grouped.setdefault(f"{hint.camera}|{hint.day}|{hint.kind}", []).append(hint)
    for group in grouped.values():
        first = group[0]
        result.series.append(Series(
            first.camera, first.day, first.kind, len(group), totals[f"{first.camera}|{first.day}"],
            tuple(sorted(h.path for h in group)), first.offset, first.assumed, first.place, first.source,
            first.lender, first.expected, first.hours))
    result.series.sort(key=lambda s: s.camera)
    result.series.sort(key=lambda s: s.day, reverse=True)
    result.series.sort(key=lambda s: KINDS.index(s.kind))
    result.counts = {kind: sum(h.kind == kind for h in result.hints) for kind in KINDS}
    return result


def _correction(item: _Item, settings: Settings, place: Zone, expected: str,
                shifted: bool) -> tuple[datetime, str]:
    """Neue Ortszeit und Abstand einer Aufnahme mit Zeitzonenfehler.

    Mit Versatz lief die Uhr schon in Ortszeit, nur die Zone fehlte: Dann bleibt die Uhrzeit und nur der Abstand ändert
    sich. Sonst wird die Uhrzeit aus der Zone der Kamera in die Zone des Orts umgerechnet (Revisor `clockDates`).
    """
    if shifted:
        return item.capture.local, expected
    device = settings.home_zone if item.assumed else zones.offset_zone(item.offset) or settings.home_zone
    try:
        local = zones.convert(item.capture.local, device, place.zone)
    except ValueError:
        return item.capture.local, item.offset  # bei der Zeitumstellung doppeldeutig: nichts vorschlagen
    return local, zones.wall_offset(place.zone, local)
