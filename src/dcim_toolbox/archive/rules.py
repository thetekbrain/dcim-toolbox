"""Prüfregeln für Ordner und Dateinamen (aus Revisor, `registry.ts`), abhängig vom gewählten Profil (PLAN.md, E5).

Das Profil „dip“ prüft die Ordner gegen das Muster von „Dateien organisieren“, voreingestellt
`{jahr}/{jahr}-{monat}-{tag}`; Dateinamen lässt es frei, wie DIP. Das Profil „revisor“ verlangt
`Kamera/JJJJ/MM/TT` und Namen wie `JJJJ-MM-TT-HHmmss.ext` mit Zähler `-01` usw.

Geprüft wird nur der Pfad. Das Muster muss am Ende des Ordnerpfads stehen; davor darf beliebiges liegen, etwa ein
Ordner „Captures“. Nur Fotos, Videos und Dokumente zählen, Begleitdateien (XMP, AAE …) sind nicht betroffen.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date

from .. import batch, formats
from ..organize import DEFAULT
from ..i18n import tr

PROFILES = ("dip", "revisor")
REVISOR_FOLDERS = "{kamera}/{jahr}/{monat}/{tag}"
MEDIA = formats.IMAGE_EXT | formats.RAW_EXT | formats.VIDEO_EXT | formats.DOC_EXT

# Status eines Ergebnisses wie in Revisor
PASSED, FAILED, NOT_APPLICABLE = "passed", "failed", "not_applicable"

_PLACES = {"jahr": r"\d{4}", "monat": r"\d{2}", "tag": r"\d{2}", "datum": r"\d{4}-\d{2}-\d{2}",
           "datum:kurz": r"\d{8}", "zeit": r"\d{2}-\d{2}-\d{2}|\d{3}", "zeit:kurz": r"\d{6}|\d{3}"}
_NAME = re.compile(r"^(?P<date>\d{4}-\d{2}-\d{2})-(?P<time>\d{6})(?:-(?:0[1-9]|[1-9]\d+))?\.[A-Za-z0-9]+$")
# Wie oben, dazu ein Buchstabe als Zähler und der Originalname dahinter: 2024-05-17-143000a_IMG_0332.jpg
_FREE_NAME = re.compile(r"^(?P<date>\d{4}-\d{2}-\d{2})-(?P<time>\d{6})(?:-(?:0[1-9]|[1-9]\d+)|[a-z]{1,2})?(?:_.+)?"
                        r"\.[A-Za-z0-9]+$")
_COUNTER = re.compile(r"^\d{4}-\d{2}-\d{2}-\d{6}(?:-\d{2,}|[a-z]{1,2})(?:_|$)")
# Datum in Namen aller Art. Ohne Trennzeichen nur mit Uhrzeit dahinter, sonst wären viele Nummern ein Datum.
_WRITTEN = re.compile(r"(?<!\d)(?:(\d{4})([-_.])(\d{2})\2(\d{2})(?!\d)|(\d{4})(\d{2})(\d{2})[-_ T]?\d{6}(?!\d))")


@dataclass(frozen=True)
class Result:
    rule: str
    status: str
    reason: str = ""


@dataclass(frozen=True)
class Rule:
    id: str
    kind: str  # "folder" oder "name"
    expected: str
    severity: str  # "warning" oder "error"
    _regex: re.Pattern
    _segments: int

    def evaluate(self, path: str) -> Result:
        if "." + path.rsplit(".", 1)[-1].lower() not in MEDIA or "." not in path.rsplit("/", 1)[-1]:
            return Result(self.id, NOT_APPLICABLE, "outside_scope")
        if self.kind == "name":
            match = self._regex.match(path.rsplit("/", 1)[-1])
            if not match:
                return Result(self.id, FAILED, "pattern_mismatch")
            if not _valid_date(match["date"].replace("-", "")):
                return Result(self.id, FAILED, "invalid_date")
            time = match["time"]
            if int(time[:2]) > 23 or int(time[2:4]) > 59 or int(time[4:]) > 59:
                return Result(self.id, FAILED, "invalid_time")
            return Result(self.id, PASSED)
        if path.count("/") < self._segments:
            return Result(self.id, FAILED, "too_shallow")
        match = self._match_folder(path)
        if not match:
            return Result(self.id, FAILED, "pattern_mismatch")
        values: dict[str, str] = {}
        for name, value in match.groupdict().items():
            key = name.rsplit("_", 1)[0]
            if values.setdefault(key, value) != value:
                return Result(self.id, FAILED, "inconsistent")
        if not _dates_valid(values):
            return Result(self.id, FAILED, "invalid_date")
        return Result(self.id, PASSED)

    def _match_folder(self, path: str) -> re.Match | None:
        parts = path.split("/")[:-1]
        return self._regex.match("/".join(parts[max(0, len(parts) - self._segments):]))

    def contradicts(self, path: str, day: date) -> bool:
        """Nennt der Ordner ein anderes Jahr, einen anderen Monat oder Tag? Nur, wenn er sonst zum Muster passt."""
        if self.evaluate(path).status != PASSED:
            return False
        expected = {"jahr": f"{day:%Y}", "monat": f"{day:%m}", "tag": f"{day:%d}", "datum": day.isoformat(),
                    "datum__kurz": f"{day:%Y%m%d}"}
        return any(expected.get(name.rsplit("_", 1)[0], value) != value
                   for name, value in self._match_folder(path).groupdict().items())


def _valid_date(digits: str) -> bool:
    try:
        date(int(digits[:4]), int(digits[4:6]), int(digits[6:8]))
        return True
    except ValueError:
        return False


def _dates_valid(values: dict[str, str]) -> bool:
    for key in ("datum", "datum__kurz"):
        if key in values and not _valid_date(values[key].replace("-", "")):
            return False
    if "jahr" in values and "monat" in values:
        if not _valid_date(values["jahr"] + values["monat"] + values.get("tag", "01")):
            return False
    elif "monat" in values and not 1 <= int(values["monat"]) <= 12:
        return False
    if "tag" in values and not 1 <= int(values["tag"]) <= 31:
        return False
    return True


def folder_rule(pattern: str) -> Rule:
    """Regel aus einem Ordnermuster von „Dateien organisieren“. Gleiche Platzhalter müssen gleiche Werte haben."""
    german = {v: k for k, v in batch._ENGLISH.items()}
    parts = [p.strip() for p in pattern.replace("\\", "/").split("/") if p.strip()]
    if not parts or any(p in (".", "..") for p in parts):
        raise ValueError(tr("Das Ordnermuster ergibt keinen Ordner."))
    used: dict[str, int] = {}

    def place(match: re.Match) -> str:
        word = german.get(match[1], match[1])
        key, _, form = word.partition(":")
        word = german.get(key, key) + (":" + form if form else "")
        group = word.replace(":", "__")
        used[group] = used.get(group, 0) + 1
        name = f"{group}_{used[group]}"
        return f"(?P<{name}>{_PLACES.get(word, r'[^/]+')})"

    source = "/".join(re.sub(r"\\\{([^{}]*)\\\}", place, re.escape(part)) for part in parts)
    return Rule("folder", "folder", "/".join(parts), "warning", re.compile(f"^{source}$"), len(parts))


def name_rule() -> Rule:
    return Rule("name", "name", "JJJJ-MM-TT-HHmmss[-01].ext", "warning", _NAME, 0)


def free_name_rule() -> Rule:
    """Namensregel fürs Profil DIP-Standard, wenn sie für das Archiv eingeschaltet ist."""
    return Rule("name", "name", "JJJJ-MM-TT-HHmmss[_Original].ext", "warning", _FREE_NAME, 0)


def has_counter(stem: str) -> bool:
    return bool(_COUNTER.match(stem))


def date_in_name(path: str) -> date | None:
    for match in _WRITTEN.finditer(path.rsplit("/", 1)[-1]):
        year, month, day = (match[1], match[3], match[4]) if match[1] else (match[5], match[6], match[7])
        if 1900 <= int(year) <= 2100 and _valid_date(year + month + day):
            return date(int(year), int(month), int(day))
    return None


def for_profile(profile: str, pattern: str = DEFAULT) -> list[Rule]:
    if profile == "revisor":
        return [folder_rule(REVISOR_FOLDERS), name_rule()]
    if profile == "dip":
        return [folder_rule(pattern or DEFAULT)]
    raise ValueError(profile)


def reason_label(reason: str) -> str:
    return {"pattern_mismatch": tr("Weicht vom Muster ab"), "invalid_date": tr("Ungültiges Datum"),
            "invalid_time": tr("Ungültige Uhrzeit"), "inconsistent": tr("Datumsteile passen nicht zusammen"),
            "too_shallow": tr("Liegt nicht tief genug für das Muster"),
            "other_date": tr("Datum im Namen passt nicht zum Ordner"),
            "in_archive": tr("Schon im Archiv"), "identical": tr("Doppelt"),
            "outside_scope": tr("Keine Foto- oder Videodatei")}.get(reason, reason)
