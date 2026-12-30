"""Befunde, die sich aus einem gespeicherten Lauf berechnen lassen, ohne die Dateien noch einmal zu lesen.

Der Prüflauf selbst speichert nur die Regeln des Profils. Hier kommen dazu: Datum im Namen passt nicht zum Ordner,
abweichender Name (nur wenn für das Archiv eingeschaltet) und Dubletten (nur aus einem Lauf mit Prüfsummen).
Weil alles aus Pfad, Größe und Prüfsumme folgt, gilt es auch für Läufe, die älter sind als diese Prüfungen.
"""

from __future__ import annotations

import os
from collections import defaultdict
from dataclasses import dataclass, replace

from . import rules, store
from .kept import Kept

KINDS = ("duplicate", "folder", "date", "name")  # Reihenfolge in Fenster und Bericht


@dataclass(frozen=True)
class Found:
    path: str
    rule: str
    reason: str
    detail: str = ""  # Dublette: die gleiche Datei; Datum: das Datum im Namen
    kept: str = ""  # der Eintrag „So lassen“, der für die Datei gilt: dann nichts zu tun


def find(run: store.Run, entries: dict[str, store.Entry], inbox: str, names: bool, kept: Kept = Kept()) -> list[Found]:
    """Alle Befunde eines Laufs, nach Pfad geordnet. In der Inbox zählen nur Dubletten.

    Was so bleiben soll, ist mit `kept` gekennzeichnet; Dubletten sind es nie.
    """
    result = [Found(path, rule, reason) for path, entry in entries.items() for rule, reason in entry.failed]
    folder = rules.folder_rule(run.rules[0]) if run.rules else None
    name = rules.free_name_rule() if names and run.profile == "dip" else None
    waiting = inbox + "/"
    for path in entries:
        if path.startswith(waiting) or not _media(path):
            continue
        if folder and (written := rules.date_in_name(path)) and folder.contradicts(path, written):
            result.append(Found(path, "date", "other_date", written.isoformat()))
        if name and (checked := name.evaluate(path)).status == rules.FAILED:
            result.append(Found(path, "name", checked.reason))
    if kept.paths:
        result = [replace(f, kept=kept.covers(f.path)) for f in result]
    if run.hashed:
        result += _duplicates(entries, waiting, folder, kept)
    return sorted(result, key=lambda f: (f.path, f.rule))


def _media(path: str) -> bool:
    return os.path.splitext(path)[1].lower() in rules.MEDIA


def _duplicates(entries: dict[str, store.Entry], waiting: str, folder: rules.Rule | None, kept: Kept) -> list[Found]:
    """Je Gruppe gleicher Dateien gilt eine als Bezug, die übrigen sind Befunde."""
    same: dict[tuple[str, int], list[str]] = defaultdict(list)
    for path, entry in entries.items():
        if entry.sha256 and entry.size and _media(path):
            same[entry.sha256, entry.size].append(path)
    plain = rules.free_name_rule()

    def rank(path: str) -> tuple:
        stem = os.path.splitext(os.path.basename(path))[0]
        return (not kept.covers(path), path.startswith(waiting), bool(folder) and folder.evaluate(path).status != rules.PASSED,
                plain.evaluate(path).status != rules.PASSED, rules.has_counter(stem), len(path), path)

    result = []
    for paths in same.values():
        if len(paths) < 2:
            continue
        first, *others = sorted(paths, key=rank)
        archived = not first.startswith(waiting)
        result += [Found(path, "duplicate", "in_archive" if archived and path.startswith(waiting) else "identical",
                         first) for path in others]
    return result
