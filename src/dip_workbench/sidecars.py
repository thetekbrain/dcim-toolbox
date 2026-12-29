"""Begleitdateien neben Fotos und Videos: Sprachnotizen, XMP und Entwicklungen aus ART.

Kameras wie die von Nikon legen eine Sprachnotiz mit demselben Namen neben das Foto (`DSC_1234.WAV` neben
`DSC_1234.NEF`), Lightroom und andere eine XMP-Datei (`DSC_1234.xmp` oder `DSC_1234.NEF.xmp`). Der RAW-Editor ART
speichert seine Entwicklung als `DSC_1234.NEF.arp` oder `DSC_1234.arp`. Die Verknüpfung ist nur der Name. Benennt,
verschiebt oder löscht DIP Workbench eine Datei, gehen ihre Begleitdateien deshalb mit.

Eine Begleitdatei mit dem Namen ohne Endung (`DSC_1234.WAV`) teilen sich alle Dateien dieser Aufnahme, etwa RAW und
JPG. Sie geht erst mit, wenn keine Datei der Aufnahme im alten Ordner zurückbleibt. Eine mit dem vollen Namen
(`DSC_1234.NEF.xmp`) gehört nur zu dieser einen Datei. Überschrieben wird nie etwas.
"""

from __future__ import annotations

import logging
import os
import shutil
import unicodedata
import uuid
from pathlib import Path

from . import formats

log = logging.getLogger(__name__)

SUFFIXES = {".wav", ".m4a", ".xmp", ".arp"}  # Sprachnotizen, Metadaten und Entwicklungen aus ART


class _Folder:
    """Inhalt eines Ordners, einmal gelesen: Name ohne Endung (in Vergleichsform) → Dateinamen."""

    def __init__(self, folder: Path):
        self.by_stem: dict[str, list[str]] = {}
        try:
            names = os.listdir(folder)
        except OSError:
            names = []
        for name in names:
            self.by_stem.setdefault(_key(Path(name).stem), []).append(name)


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

    def own(self, path: str | Path) -> list[Path]:
        """Begleitdateien nur dieser Datei, etwa „DSC_1234.NEF.xmp“."""
        path = Path(path)
        names = self._folder(path.parent).by_stem.get(_key(path.name), [])
        return [path.parent / n for n in names if Path(n).suffix.casefold() in SUFFIXES]

    def shared(self, path: str | Path) -> list[Path]:
        """Begleitdateien der Aufnahme, etwa „DSC_1234.WAV“."""
        path = Path(path)
        names = self._folder(path.parent).by_stem.get(_key(path.stem), [])
        return [path.parent / n for n in names if Path(n).suffix.casefold() in SUFFIXES]

    def media(self, path: str | Path) -> list[Path]:
        """Fotos und Videos derselben Aufnahme im selben Ordner, die Datei selbst eingeschlossen."""
        path = Path(path)
        names = self._folder(path.parent).by_stem.get(_key(path.stem), [])
        return [path.parent / n for n in names if formats.kind(n)]


def _key(path: str | Path) -> str:
    """Vergleichsform: Groß- und Kleinschreibung egal, Umlaute als ein Zeichen oder zerlegt ebenso."""
    return unicodedata.normalize("NFC", os.path.normcase(str(path))).casefold()


def plan(moves: list[tuple[str, str]], finder: Finder | None = None, copy: bool = False) -> list[tuple[str, str]]:
    """Begleitdateien, die mit diesen Umbenennungen oder Verschiebungen mitgehen: [(alt, neu), …].

    Geht auch, wenn die Dateien schon umgezogen sind: Was dann noch im alten Ordner liegt, bleibt dort. Können dabei neue
    Dateien in die alten Ordner kommen, muss ``finder`` sie vorher mit ``remember`` gelesen haben.
    Beim Kopieren gehen geteilte Begleitdateien immer mit, das Original behält seine ja.
    """
    finder = finder or Finder()
    leaving = {_key(old) for old, _ in moves}
    result, seen = [], set()
    # Bekommen RAW und JPG verschiedene Namen, folgt die gemeinsame Notiz dem RAW
    for old, new in sorted(moves, key=lambda move: formats.kind(move[0]) != "raw"):
        new_path = Path(new)
        for companion in finder.own(old):
            result.append((companion, new_path.with_name(new_path.name + companion.suffix)))
        for companion in finder.shared(old):
            if _key(companion) in seen:
                continue
            if not copy and any(_key(m) not in leaving for m in finder.media(old)):
                continue  # eine andere Datei der Aufnahme bleibt hier und behält sie
            seen.add(_key(companion))
            result.append((companion, new_path.with_name(new_path.stem + companion.suffix)))
    return [(str(a), str(b)) for a, b in result if _key(a) != _key(b)]


def orphaned(paths: list[str], finder: Finder | None = None) -> list[str]:
    """Begleitdateien, die übrig blieben, wenn diese Dateien weg sind; sie gehen mit in den Papierkorb."""
    return [old for old, _ in plan([(p, os.path.join(os.path.dirname(p), "\0gone")) for p in paths], finder)]


def move(moves: list[tuple[str, str]], copy: bool = False) -> list[str]:
    """Begleitdateien mitnehmen, nachdem die Dateien selbst schon umgezogen sind. Liefert die Ziele.

    Klappt es bei einer nicht oder ist das Ziel schon belegt, bleibt sie, wo sie ist: Die Datei selbst ist dann trotzdem
    umbenannt, und nichts geht verloren. Belegt eine andere Begleitdatei das Ziel, die selbst noch umzieht, kommt diese
    zuerst dran. Warten sie im Kreis aufeinander, etwa beim Tauschen, weicht eine auf einen Zwischennamen aus.
    """
    if copy:
        return [new for old, new in moves if _transfer(old, new, shutil.copy2)]
    done = []
    waiting: dict[str, tuple[str, str]] = {}
    for old, new in moves:
        waiting.setdefault(_key(old), (old, new))
    while waiting:
        # Von einer Datei zu der, die ihr Ziel belegt, und so weiter bis zum freien Ende oder im Kreis
        chain, key = {}, next(iter(waiting))
        while key in waiting:
            chain[key] = waiting.pop(key)
            key = _key(chain[key][1])
        parked = None
        if key in chain:
            old = chain[key][0]
            parked = str(Path(old).with_name(f".{uuid.uuid4().hex}{Path(old).suffix}"))
            if not _transfer(old, parked, shutil.move):
                parked = None
        for step, (old, new) in reversed(chain.items()):
            source = parked if parked and step == key else old
            if _transfer(source, new, shutil.move):
                done.append(new)
            elif source != old:
                _unpark(source, old)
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


def _unpark(parked: str, home: str) -> None:
    """Vom Zwischennamen zurück zum alten Namen; ist der inzwischen vergeben, bekommt die Datei eine Nummer."""
    path, target, number = Path(home), Path(home), 2
    while os.path.lexists(target):
        target = path.with_name(f"{path.stem} ({number}){path.suffix}")
        number += 1
    try:
        os.rename(parked, target)
        log.warning("%s heißt jetzt %s", home, target)
    except OSError as error:
        log.error("%s liegt noch unter %s: %s", home, parked, error)
