# Stand

Kurze Übergabe zwischen Sitzungen. Offene Wünsche stehen in `TODO.md`, Erledigtes je Commit in `docs/HISTORY.md`.
Das Repository ist öffentlich: keine privaten Namen, Pfade oder Angaben zu Fotos eintragen.

Zuletzt geändert: 29.12.2026

## Jetzt

0.38.1 ist veröffentlicht. 0.38.2 ist fertig und geprüft: Entwicklungen aus ART (`.arp`) ziehen mit ihrem Foto mit.

Am 29.12.2026 entschieden: DIP Revisor und DIP Workbench werden wieder eine App. Basis ist der Code von DIP Revisor, der Name bleibt
DIP Workbench. Bis dahin kommt hier nichts Neues dazu, auch die weiteren Schritte aus `docs/art-anbindung.md` warten.

## Work in Progress

Keine laufende Arbeit. Hier stehen die Punkte für den nächsten Commit als Kästchen. Der Hook sucht genau diese
englische Überschrift, deshalb nicht umbenennen.

## Nächster Schritt

Zusammenführung auf einem eigenen Branch, nach `docs/zusammenfuehrung.md` im Projekt DIP Revisor.

Nicht hochgeladen: 0.38.2 und zwei ältere Commits auf `main`. Auf einem anderen Mac fehlen sie.
Bewusst verschoben: doppelte Endungen und Nachrücken neben verwaisten Begleitdateien (`TODO.md`), dazu Umbenennen nur in Groß- und
Kleinschreibung, wobei Begleitdateien die alte Schreibweise behalten. Mit laufendem ART ist nichts getestet.

## Offene Probleme

- Ein vollständiger Testlauf in einem Stück dauert rund 15 Minuten statt der früher genannten 30 Sekunden. Viel Zeit kostet der Aufbau
  des Hauptfensters, gegen Ende bis zu 20 Sekunden je Test. Die Ursache ist nicht untersucht.
- Nach dem Verschieben des Projektordners startet `uv run pytest` nicht, weil die Startskripte in `.venv` noch den alten Ort nennen.
  `uv run python -m pytest` geht.

## Geprüft

Am 29.12.2026, Stand 0.38.2: alle 395 Tests grün, `python3 scripts/test-workflow.py` mit 65 Tests grün, `reviewer` mit PASS.
