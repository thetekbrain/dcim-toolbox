"""Ordnung und Inbox eines Ordners erkennen, bevor er zum Archiv wird. Liest nur Ordnerlisten, keine Dateien.

Verglichen wird streng ab dem Ordner selbst, wie beim Einsortieren: `Reise/2024/05` spricht nicht für `{jahr}/{monat}`.
Große Bestände werden nicht ganz gelesen. Damit die Stichprobe trotzdem alle Jahre trifft, kommen die obersten Ordner
reihum dran.
"""

from __future__ import annotations

import os
import time
from collections import Counter, deque
from collections.abc import Callable
from dataclasses import dataclass

from ..organize import DEFAULT
from . import rules, store

# Genauere Muster zuerst: Bei Gleichstand gewinnt das vordere.
PATTERNS = (DEFAULT, "{jahr}/{monat}/{tag}", "{jahr}/{jahr}-{monat}", "{jahr}/{monat}", "{jahr}/{datum}", "{datum}",
            "{jahr}-{monat}", "{jahr}")
ENOUGH = 0.6  # so viele der geprüften Dateien müssen passen
FOLDERS, SECONDS = 3000, 8.0  # Grenzen der Stichprobe
_INBOXES = {"inbox", "import", "eingang"}


@dataclass(frozen=True)
class Suggestion:
    profile: str = "dip"
    pattern: str = ""  # leer: keine eindeutige Ordnung
    share: float = 0.0  # Anteil der geprüften Dateien, die passen
    files: int = 0  # geprüfte Fotos und Videos
    inbox: str = store.INBOX


def suggest(root: str, cancelled: Callable[[], bool] = lambda: False) -> Suggestion | None:
    """Vorschlag für einen Ordner, None nach Abbruch. OSError, wenn er nicht zu lesen ist."""
    folders, files = _list(root)
    inbox = next((name for name in folders if name.strip("_ -").casefold() in _INBOXES), "")
    queues = deque([(deque([name])) for name in folders if name != inbox])
    fits: Counter = Counter()
    checks = {pattern: rules.folder_rule(pattern) for pattern in PATTERNS}
    revisor = rules.for_profile("revisor")
    total = _media("", files)
    number, until = len(total), time.monotonic() + SECONDS
    seen = 0
    while queues and seen < FOLDERS and time.monotonic() < until:
        if cancelled():
            return None
        queue = queues.popleft()
        relative = queue.popleft()
        seen += 1
        try:
            inner, files = _list(os.path.join(root, relative))
        except OSError:
            inner, files = [], []
        queue.extend(f"{relative}/{name}" for name in inner)
        if queue:
            queues.append(queue)
        paths = _media(relative, files)
        if not paths:
            continue
        number += len(paths)
        depth = relative.count("/") + 1
        for pattern, rule in checks.items():
            if pattern.count("/") + 1 == depth and rule.evaluate(paths[0]).status == rules.PASSED:
                fits[pattern] += len(paths)
        if depth == 4:
            fits["revisor"] += sum(all(r.evaluate(p).status == rules.PASSED for r in revisor) for p in paths)
    best = max((*PATTERNS, "revisor"), key=lambda pattern: fits[pattern])
    share = fits[best] / number if number else 0.0
    inbox = inbox or store.INBOX
    if share < ENOUGH:
        return Suggestion(files=number, inbox=inbox)
    if best == "revisor":
        return Suggestion("revisor", rules.REVISOR_FOLDERS, share, number, inbox)
    return Suggestion("dip", best, share, number, inbox)


def _list(folder: str) -> tuple[list[str], list[str]]:
    """(Ordner, Dateien) ohne Verstecktes und Verknüpfungen, sortiert."""
    folders, files = [], []
    with os.scandir(folder) as entries:
        for entry in entries:
            if entry.name.startswith(".") or entry.is_symlink():
                continue
            (folders if entry.is_dir() else files).append(entry.name)
    return sorted(folders), sorted(files)


def _media(folder: str, names: list[str]) -> list[str]:
    return [f"{folder}/{name}" if folder else name for name in names
            if os.path.splitext(name)[1].lower() in rules.MEDIA]
