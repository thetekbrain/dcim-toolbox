"""Koordinaten offline in Ort, Region und Land übersetzen (GeoNames, CC BY 4.0)."""

from __future__ import annotations

import csv
import io
import unicodedata
import zipfile
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import numpy as np
from babel import Locale

MAX_DISTANCE_KM = 50
_CITY = 100_000  # ab so vielen Einwohnern kann eine Stadt Stadtteile haben
_PER_KM2 = 1500  # angenommene Einwohnerdichte, daraus folgt, wie weit eine Stadt reicht
_FARTHEST_KM = 30.9  # weiter draußen liegen eigene Städte, auch neben New York
_MUNICIPAL = ("BR", "GR", "IR", "JP")  # hier sind schon die Kreise eigene Gemeinden, etwa Hachiōji neben Tokio
_EARTH_RADIUS_KM = 6371.0


@dataclass(frozen=True)
class Place:
    city: str
    region: str
    country: str
    district: str = ""  # Stadtteil, wenn der nächste Eintrag zu einer größeren Stadt gehört


@dataclass(frozen=True)
class Found:
    """Treffer der Ortssuche."""
    name: str
    region: str
    country: str
    lat: float
    lon: float


def _fold(text: str) -> str:
    return unicodedata.normalize("NFC", text).casefold().strip()


@lru_cache(maxsize=1)
def _names(cities_zip: Path) -> list[tuple[frozenset[str], str, str, str, float, float, int]]:
    """Alle Orte mit ihren Namen in allen Sprachen, einmal gelesen."""
    places = []
    with zipfile.ZipFile(cities_zip) as archive, archive.open("cities500.txt") as raw:
        for row in csv.reader(io.TextIOWrapper(raw, encoding="utf-8"), delimiter="\t", quoting=csv.QUOTE_NONE):
            if row[7] in ("PPLH", "PPLQ", "PPLW"):
                continue
            names = frozenset(_fold(n) for n in (row[1], row[2], *row[3].split(",")) if n)
            places.append((names, row[1], row[8], row[10], float(row[4]), float(row[5]), int(row[14] or 0)))
    return places


def search(cities_zip: Path, admin1_file: Path, text: str, limit: int = 8, language: str = "de") -> list[Found]:
    """Orte, deren Name (in irgendeiner Sprache) mit `text` beginnt; genaue Treffer und große Orte zuerst."""
    wanted = _fold(text)
    if len(wanted) < 2:
        return []
    hits = []
    for names, name, country, admin1, lat, lon, people in _names(cities_zip):
        if wanted in names:
            hits.append((0, -people, name, country, admin1, lat, lon))
        elif any(n.startswith(wanted) for n in names):
            hits.append((1, -people, name, country, admin1, lat, lon))
    hits.sort(key=lambda hit: hit[:2])
    regions = _regions(admin1_file)
    countries = Locale(language).territories
    return [Found(name, regions.get(f"{country}.{admin1}", ""), countries.get(country, country), lat, lon)
            for _, _, name, country, admin1, lat, lon in hits[:limit]]


@lru_cache(maxsize=1)
def _regions(admin1_file: Path) -> dict[str, str]:
    with open(admin1_file, encoding="utf-8") as f:
        return {row[0]: row[1] for row in csv.reader(f, delimiter="\t", quoting=csv.QUOTE_NONE)}


def _unit_vectors(lat, lon) -> np.ndarray:
    lat, lon = np.radians(lat), np.radians(lon)
    return np.stack([np.cos(lat) * np.cos(lon), np.cos(lat) * np.sin(lon), np.sin(lat)], axis=-1)


@dataclass(frozen=True)
class Zone:
    """Land und Zeitzone an einem Ort, für die Zeitprüfung."""
    country: str  # ISO-Code wie „DE“
    country_name: str
    zone: str  # IANA wie „Europe/Berlin“


ZONE_DISTANCE_KM = 300  # weiter weg (auf See) bleibt die Zeitzone offen


class Geocoder:
    def __init__(self, cities_zip: Path, admin1_file: Path, language: str = "de"):
        self._countries = Locale(language).territories
        self._regions = {}
        with open(admin1_file, encoding="utf-8") as f:
            for row in csv.reader(f, delimiter="\t", quoting=csv.QUOTE_NONE):
                self._regions[row[0]] = row[1]
        self._cities: list[tuple[str, str, str]] = []
        self._zones: list[str] = []  # IANA-Zone je Ort, Spalte 18 von GeoNames
        self._kinds: list[tuple[str, tuple[str, ...]]] = []  # Art und Verwaltungscodes: Kreis, Gemeinde, Ortsteil
        coords, people = [], []
        with zipfile.ZipFile(cities_zip) as archive, archive.open("cities500.txt") as raw:
            lines = io.TextIOWrapper(raw, encoding="utf-8")
            for row in csv.reader(lines, delimiter="\t", quoting=csv.QUOTE_NONE):
                # Stadtteile (PPLX) und aufgegebene Orte würden den Ortsnamen verfälschen.
                if row[7] in ("PPLX", "PPLH", "PPLQ", "PPLW"):
                    continue
                self._cities.append((row[1], row[8], row[10]))
                self._zones.append(row[17] if len(row) > 17 else "")
                self._kinds.append((row[7], tuple(code if code.strip("0") else "" for code in row[11:14])))
                people.append(int(row[14]) if len(row) > 14 and row[14] else 0)
                coords.append((float(row[4]), float(row[5])))
        self._people = np.array(people, dtype=np.int64)
        self._large = np.flatnonzero(self._people >= _CITY)
        self._parents: dict[int, int] = {}
        points = np.array(coords, dtype=np.float64)
        self._vectors = _unit_vectors(points[:, 0], points[:, 1]).astype(np.float32)

    def _nearest(self, lat: float, lon: float) -> tuple[int, float]:
        target = _unit_vectors(lat, lon).astype(np.float32)
        delta = self._vectors - target
        squared = np.einsum("ij,ij->i", delta, delta)
        best = int(np.argmin(squared))
        return best, float(np.sqrt(squared[best])) * _EARTH_RADIUS_KM

    def _belongs(self, part: int, city: int) -> bool:
        """Ob ein Ort nach den Verwaltungscodes Teil dieser Stadt ist und keine Gemeinde daneben."""
        if self._cities[part][1:] != self._cities[city][1:]:
            return False
        (kind, (county, town, quarter)), (_, (city_county, city_town, city_quarter)) = \
            self._kinds[part], self._kinds[city]
        if any(a and b and a != b for a, b in ((county, city_county), (town, city_town))):
            return False
        if quarter and city_quarter and quarter != city_quarter and kind != "PPLA5":
            return False
        if town and town == city_town:
            return True
        # Sitz eines Bezirks wie in Bangkok, London und New York: feiner eingeteilt als die Stadt selbst
        finer = county and not city_county or town and not city_town or quarter and not city_quarter
        return (bool(finer) or kind == "PPLA5") and kind in ("PPLA2", "PPLA3", "PPLA4", "PPLA5") \
            and self._cities[part][1] not in _MUNICIPAL

    def _city_of(self, part: int) -> int:
        """Größte Stadt, in deren Umkreis dieser Ort liegt und zu der er gehört, sonst er selbst."""
        if part not in self._parents:
            large = self._large[self._people[self._large] > self._people[part]]
            km = np.linalg.norm(self._vectors[large] - self._vectors[part], axis=1) * _EARTH_RADIUS_KM
            near = large[km < np.minimum(_FARTHEST_KM, np.sqrt(self._people[large] / (_PER_KM2 * np.pi)))]
            cities = [int(city) for city in near if self._belongs(part, int(city))]
            largest = max(cities, key=lambda city: self._people[city], default=part)
            # Ein Viertel kann zu einem Bezirk gehören und erst der zur Stadt
            self._parents[part] = part if largest == part else self._city_of(largest)
        return self._parents[part]

    def zone(self, lat: float, lon: float) -> Zone | None:
        """Zeitzone des nächsten Orts bis 300 km, sonst None."""
        best, km = self._nearest(lat, lon)
        if km > ZONE_DISTANCE_KM or not self._zones[best]:
            return None
        country = self._cities[best][1]
        return Zone(country, self._countries.get(country, country), self._zones[best])

    def lookup(self, lat: float, lon: float) -> Place | None:
        """Nächstgelegener Ort, oder None weitab jeder Siedlung (z. B. auf See)."""
        best, km = self._nearest(lat, lon)
        if km > MAX_DISTANCE_KM:
            return None
        name, country, admin1 = self._cities[city := self._city_of(best)]
        return Place(name, self._regions.get(f"{country}.{admin1}", ""), self._countries.get(country, country),
                     self._cities[best][0] if city != best else "")
