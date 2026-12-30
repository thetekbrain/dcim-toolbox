"""Begleitdateien neben Fotos und Videos: Sprachnotizen, XMP und Entwicklungen aus ART.

Kameras wie die von Nikon legen eine Sprachnotiz mit demselben Namen neben das Foto (`DSC_1234.WAV` neben
`DSC_1234.NEF`), Lightroom und andere eine XMP-Datei (`DSC_1234.xmp` oder `DSC_1234.NEF.xmp`). Der RAW-Editor ART
speichert seine Entwicklung als `DSC_1234.NEF.arp` oder `DSC_1234.arp`. Die Verknüpfung ist nur der Name. Benennt,
verschiebt oder löscht die App eine Datei, gehen ihre Begleitdateien deshalb mit.

Eine Begleitdatei mit dem Namen ohne Endung (`DSC_1234.WAV`) teilen sich alle Dateien dieser Aufnahme, etwa RAW und
JPG. Sie geht erst mit, wenn keine Datei der Aufnahme im alten Ordner zurückbleibt. Eine mit dem vollen Namen
(`DSC_1234.NEF.xmp`) gehört nur zu dieser einen Datei, auch wenn daneben `DSC_1234.NEF.jpg` liegt. Überschrieben
wird nie etwas.
"""

from __future__ import annotations

import logging
import os
import shutil
import unicodedata
import uuid
from collections import Counter
from collections.abc import Callable
from pathlib import Path

from . import formats

log = logging.getLogger(__name__)

# Sprachnotizen und Metadaten; dazu wie in Revisor Bearbeitungen (Apple AAE, ART, DxO, RawTherapee, ON1) und die
# Beigaben von Videos (Untertitel und Flugdaten SRT, Vorschauen LRF, LRV, THM).
SUFFIXES = {".wav", ".m4a", ".xmp", ".aae", ".arp", ".dop", ".pp3", ".on1", ".srt", ".lrf", ".lrv", ".thm"}
PARKED = ".dcim-toolbox-"  # Zwischenname, wenn Begleitdateien im Kreis aufeinander warten
OLD_PARKED = ".dip-workbench-"  # bis 0.39.1, Reste eines Abbruchs von damals müssen erkennbar bleiben


class _Folder:
    """Inhalt eines Ordners, einmal gelesen: Name ohne Endung (in Vergleichsform) → Dateinamen."""

    def __init__(self, folder: Path, names: list[str] | None = None):
        self.by_stem: dict[str, list[str]] = {}
        try:
            names = os.listdir(folder) if names is None else names
        except OSError:
            names = []
        for name in names:
            self.by_stem.setdefault(name_key(Path(name).stem), []).append(name)


class Finder:
    """Findet Begleitdateien; liest jeden Ordner nur einmal."""

    def __init__(self):
        self._folders: dict[Path, _Folder] = {}

    def _folder(self, folder: Path) -> _Folder:
        if folder not in self._folders:
            self._folders[folder] = _Folder(folder)
        return self._folders[folder]

    def remember(self, paths: list[str]) -> None:
        """Die Ordner dieser Dateien jetzt lesen, bevor sich darin etwas ändert."""
        for path in paths:
            self._folder(Path(path).parent)

    def preset(self, folder: str | Path, names: list[str]) -> None:
        """Einen früher gemerkten Stand verwenden, statt den Ordner zu lesen."""
        self._folders[Path(folder)] = _Folder(Path(folder), names)

    def drop(self, path: str | Path) -> None:
        """Diese Datei ist weg; erspart das neue Lesen des Ordners."""
        path = Path(path)
        names = self._folder(path.parent).by_stem.get(name_key(path.stem), [])
        if path.name in names:
            names.remove(path.name)

    def at(self, path: str | Path) -> Path | None:
        """Die Datei, die unter diesem Namen liegt, gleich in welcher Schreibweise."""
        path = Path(path)
        names = self._folder(path.parent).by_stem.get(name_key(path.stem), [])
        return next((path.parent / n for n in names if name_key(n) == name_key(path.name)), None)

    def owner(self, path: str | Path) -> Path | None:
        """„x.NEF“ zu „x.NEF.jpg“, wenn beide da sind: Ihm gehören dann „x.NEF.arp“ und „x.NEF.xmp“."""
        path = Path(path)
        return self.at(path.with_name(path.stem)) if formats.kind(path.stem) else None

    def own(self, path: str | Path) -> list[Path]:
        """Begleitdateien nur dieser Datei, etwa „DSC_1234.NEF.xmp“."""
        path = Path(path)
        names = self._folder(path.parent).by_stem.get(name_key(path.name), [])
        return [path.parent / n for n in names if Path(n).suffix.casefold() in SUFFIXES]

    def shared(self, path: str | Path) -> list[Path]:
        """Begleitdateien der Aufnahme, etwa „DSC_1234.WAV“."""
        path = Path(path)
        if self.owner(path):
            return []
        names = self._folder(path.parent).by_stem.get(name_key(path.stem), [])
        return [path.parent / n for n in names if Path(n).suffix.casefold() in SUFFIXES]

    def media(self, path: str | Path) -> list[Path]:
        """Fotos und Videos derselben Aufnahme im selben Ordner, die Datei selbst eingeschlossen."""
        path = Path(path)
        names = self._folder(path.parent).by_stem.get(name_key(path.stem), [])
        return [path.parent / n for n in names if formats.kind(n)]


def name_key(path: str | Path) -> str:
    """Vergleichsform: Groß- und Kleinschreibung egal, Umlaute als ein Zeichen oder zerlegt ebenso."""
    return unicodedata.normalize("NFC", os.path.normcase(str(path))).casefold()


def plan(moves: list[tuple[str, str]], finder: Finder | None = None, copy: bool = False) -> list[tuple[str, str]]:
    """Begleitdateien, die mit diesen Umbenennungen oder Verschiebungen mitgehen: [(alt, neu), …].

    Geht auch, wenn die Dateien schon umgezogen sind: Was dann noch im alten Ordner liegt, bleibt dort. Können dabei neue
    Dateien in die alten Ordner kommen, muss ``finder`` sie vorher mit ``remember`` gelesen haben.
    Beim Kopieren gehen geteilte Begleitdateien immer mit, das Original behält seine ja.
    """
    finder = finder or Finder()
    leaving, coming = {name_key(old) for old, _ in moves}, {name_key(new) for _, new in moves}
    result, seen = [], set()
    # Erst was nur einer Datei gehört: Sind „x.NEF“ und „x.NEF.jpg“ schon weg, sähe „x.NEF.arp“ sonst wie geteilt aus
    for old, new in moves:
        new_path = Path(new)
        for companion in finder.own(old):
            if name_key(companion) not in seen:
                seen.add(name_key(companion))
                result.append((companion, new_path.with_name(new_path.name + companion.suffix)))
    # Bekommen RAW und JPG verschiedene Namen, folgt die gemeinsame Notiz dem RAW
    for old, new in sorted(moves, key=lambda move: formats.kind(move[0]) != "raw"):
        new_path = Path(new)
        for companion in finder.shared(old):
            if name_key(companion) in seen:
                continue
            if not copy and any(name_key(m) not in leaving for m in finder.media(old)):
                continue  # eine andere Datei der Aufnahme bleibt hier und behält sie
            seen.add(name_key(companion))
            # Heißt das Foto neu „y.NEF.jpg“ und liegt dort „y.NEF“, sähe „y.NEF.arp“ aus wie dessen Entwicklung
            there = finder.owner(new)
            stays = there and (copy or name_key(there) not in leaving)
            taken = stays or name_key(new_path.with_name(new_path.stem)) in coming
            name = new_path.name if taken and formats.kind(new_path.stem) else new_path.stem
            result.append((companion, new_path.with_name(name + companion.suffix)))
    return [(str(a), str(b)) for a, b in result if name_key(a) != name_key(b)]


def blocked(moves: list[tuple[str, str]], finder: Finder | None = None) -> list[str]:
    """Begleitdateien, die diesen Umbenennungen im Weg liegen, vor dem ersten Schritt geprüft.

    Entweder belegen sie den Platz einer Begleitdatei, die mitgeht, oder sie sind von einem früheren Foto übrig und
    gälten danach für das falsche. Was selbst mit umzieht, stört nicht, außer zwei bekämen denselben neuen Namen.
    """
    finder = finder or Finder()
    companions = plan(moves, finder)
    leaving = {name_key(old) for old, _ in [*moves, *companions]}
    result = {str(there): None for _, new in companions if (there := finder.at(new)) and name_key(there) not in leaving}
    names = Counter(name_key(new) for _, new in companions)
    result |= {old: None for old, new in companions if names[name_key(new)] > 1}
    for old, new in moves:
        if name_key(old) == name_key(new):
            continue
        # Bleibt dort ein Foto der Aufnahme, gehört ihm die geteilte Begleitdatei
        used = any(name_key(p) not in leaving for p in finder.media(new))
        for path in finder.own(new) + ([] if used else finder.shared(new)):
            if name_key(path) not in leaving:
                result[str(path)] = None
    return list(result)


class planner:
    """Merkt sich den Stand vor dem Verschieben und nennt danach ``plan`` für die Paare, die wirklich umgezogen sind.

    Nötig, weil in einem Lauf eine gleichnamige Datei in den Ordner kommen kann, den eine andere gerade verlässt.
    ``state`` hält den Stand fest, damit ihn auch der Wiederanlauf nach einem Absturz kennt (``restore``).
    """

    def __init__(self, moves: list[tuple[str, str]]):
        self._finder = Finder()
        self._finder.remember([old for old, _ in moves])
        self._olds = [old for old, _ in moves]

    def __call__(self, done: list[tuple[str, str]]) -> list[tuple[str, str]]:
        return plan(done, self._finder)

    def companions(self, olds: list[str] | None = None) -> list[str]:
        """Alle Begleitdateien, die zu diesen Dateien (Vorgabe: allen des Laufs) gehören können, jede einmal."""
        return list(dict.fromkeys(str(p) for old in (self._olds if olds is None else olds)
                                  for p in (*self._finder.own(old), *self._finder.shared(old))))

    def state(self) -> dict[str, list[str]]:
        """Ordner → Namen, nur soweit sie zu den Dateien des Laufs gehören."""
        result: dict[str, dict[str, None]] = {}
        for old in self._olds:
            for path in (*self._finder.own(old), *self._finder.shared(old), *self._finder.media(old)):
                result.setdefault(str(path.parent), {})[path.name] = None
        return {folder: list(names) for folder, names in result.items()}

    @classmethod
    def restore(cls, state: dict[str, list[str]]) -> planner:
        result = cls([])
        for folder, names in state.items():
            result._finder.preset(folder, names)
        return result


def orphaned(paths: list[str], finder: Finder | None = None) -> list[str]:
    """Begleitdateien, die übrig blieben, wenn diese Dateien weg sind; sie gehen mit in den Papierkorb."""
    return [old for old, _ in plan([(p, os.path.join(os.path.dirname(p), "\0gone")) for p in paths], finder)]


def move(moves: list[tuple[str, str]], copy: bool = False) -> list[str]:
    """Begleitdateien mitnehmen, nachdem die Dateien selbst schon umgezogen sind. Liefert die Ziele.

    Klappt es bei einer nicht oder ist das Ziel schon belegt, bleibt sie, wo sie ist: Die Datei selbst ist dann trotzdem
    umbenannt, und nichts geht verloren.
    """
    if copy:
        return [new for old, new in moves if _transfer(old, new, shutil.copy2)]
    return carry(moves, lambda old, new: _transfer(old, new, shutil.move))


def carry(moves: list[tuple[str, str]], transfer: Callable[[str, str], bool]) -> list[str]:
    """Begleitdateien in einer Reihenfolge verschieben, in der sie sich nicht im Weg stehen. Liefert die Ziele.

    ``transfer`` verschiebt eine Datei, ohne zu überschreiben, und sagt, ob es geklappt hat. Belegt eine andere
    Begleitdatei das Ziel, die selbst noch umzieht, kommt diese zuerst dran. Warten sie im Kreis aufeinander, etwa beim
    Tauschen, weicht eine auf einen Zwischennamen aus.
    """
    done = []
    waiting: dict[str, tuple[str, str]] = {}
    for old, new in moves:
        waiting.setdefault(name_key(old), (old, new))
    while waiting:
        # Von einer Datei zu der, die ihr Ziel belegt, und so weiter bis zum freien Ende oder im Kreis
        chain, key = {}, next(iter(waiting))
        while key in waiting:
            chain[key] = waiting.pop(key)
            key = name_key(chain[key][1])
        parked = None
        if key in chain:
            old = chain[key][0]
            parked = str(Path(old).with_name(f"{PARKED}{uuid.uuid4().hex}{Path(old).suffix}"))
            if not transfer(old, parked):
                parked = None
        for step, (old, new) in reversed(chain.items()):
            source = parked if parked and step == key else old
            if transfer(source, new):
                done.append(new)
            elif source != old:
                unpark(source, old, transfer)
    return done


def _transfer(old: str, new: str, action) -> bool:
    if os.path.lexists(new):
        log.info("%s bleibt, %s gibt es schon", old, new)
        return False
    try:
        action(old, new)
        return True
    except OSError as error:
        log.warning("%s nicht mitgenommen: %s", old, error)
        return False


def unpark(parked: str, home: str, transfer: Callable[[str, str], bool]) -> None:
    """Vom Zwischennamen zurück zum alten Namen; ist der inzwischen vergeben, bekommt die Datei eine Nummer."""
    path, target, number = Path(home), Path(home), 2
    while os.path.lexists(target):
        target = path.with_name(f"{path.stem} ({number}){path.suffix}")
        number += 1
    if transfer(parked, str(target)):
        log.warning("%s heißt jetzt %s", home, target)
    else:
        log.error("%s liegt noch unter %s", home, parked)
