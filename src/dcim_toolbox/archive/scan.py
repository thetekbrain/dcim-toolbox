"""Bestand eines Ordners einlesen (aus Revisor, `scan.ts`). Folgt keinen Verknüpfungen und liest keine Inhalte."""

from __future__ import annotations

import fnmatch
import os
import stat
from collections.abc import Callable
from dataclasses import dataclass, field

# Wie in Revisor: Spuren des Finders zählen nicht zum Bestand.
IGNORE = (".DS_Store", "._*")


@dataclass(frozen=True)
class File:
    path: str  # relativ zum Archiv, mit „/“
    size: int
    mtime_ns: int


@dataclass
class Inventory:
    files: list[File] = field(default_factory=list)
    folders: list[str] = field(default_factory=list)
    empty_folders: list[str] = field(default_factory=list)
    links: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)  # weder Datei noch Ordner noch Verknüpfung
    excluded: int = 0
    errors: list[tuple[str, str]] = field(default_factory=list)  # (Pfad, Fehler)
    cancelled: bool = False

    @property
    def complete(self) -> bool:
        return not self.errors and not self.cancelled

    @property
    def bytes(self) -> int:
        return sum(f.size for f in self.files)


def scan(root: str, ignore: tuple[str, ...] = IGNORE, cancelled: Callable[[], bool] = lambda: False,
         progress: Callable[[int], None] = lambda n: None) -> Inventory:
    """Alle Dateien unter `root`, sortiert. Ein unlesbarer Ordner landet in `errors`, der Rest wird weiter gelesen."""
    if os.path.realpath(root) != root or not os.path.isdir(root):
        raise NotADirectoryError(root)
    found = Inventory()

    def visit(folder: str, relative: str) -> None:
        if cancelled():
            found.cancelled = True
            return
        try:
            names = sorted(os.listdir(folder))
        except OSError as error:
            found.errors.append((relative or ".", error.strerror or str(error)))
            return
        if relative and not names:
            found.empty_folders.append(relative)
        for name in names:
            if found.cancelled:
                return
            path = f"{relative}/{name}" if relative else name
            if any(fnmatch.fnmatchcase(name, pattern) for pattern in ignore):
                found.excluded += 1
                continue
            absolute = os.path.join(folder, name)
            try:
                info = os.lstat(absolute)
            except OSError as error:
                found.errors.append((path, error.strerror or str(error)))
                continue
            if stat.S_ISREG(info.st_mode):
                found.files.append(File(path, info.st_size, info.st_mtime_ns))
                if len(found.files) % 1000 == 0:
                    progress(len(found.files))
            elif stat.S_ISDIR(info.st_mode):
                found.folders.append(path)
                visit(absolute, path)
            elif stat.S_ISLNK(info.st_mode):
                found.links.append(path)
            else:
                found.skipped.append(path)

    visit(root, "")
    return found
