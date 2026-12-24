# Stand

Kurze Übergabe zwischen Sitzungen. Offene Wünsche stehen in `TODO.md`, Erledigtes je Commit in `docs/HISTORY.md`.
Das Repository ist öffentlich: keine privaten Namen, Pfade oder Angaben zu Fotos eintragen.

Zuletzt geändert: 24.12.2026

## Jetzt

Version 0.38.1 ist veröffentlicht. Dazugekommen ist der Ablauf mit Builder, Reviewer und Guardian, beschrieben in
`CLAUDE.md` und im Entwicklerhandbuch. An der App selbst hat sich nichts geändert.

## Work in Progress

Keine laufende Arbeit. Hier stehen die Punkte für den nächsten Commit als Kästchen. Der Hook sucht genau diese
englische Überschrift, deshalb nicht umbenennen.

## Nächster Schritt

Offen: Mit dem Benutzer den nächsten Punkt aus `TODO.md` auswählen.

## Offene Probleme

- Ein vollständiger Testlauf in einem Stück wird gegen Ende sehr langsam, statt der üblichen etwa 30 Sekunden dauert er
  mehrere Minuten. Die Ursache ist nicht untersucht. DIP Revisor, mit weitgehend gleichen Tests, nennt rund 10 Minuten,
  die Angabe von 30 Sekunden ist also vielleicht nur veraltet.

## Geprüft

Am 24.12.2026, nach dem Einbau des Ablaufs:

- `python3 scripts/test-workflow.py`: alle 31 Tests grün.
- `uv run pytest`: alle 388 Tests grün, aber auf zwei Läufe verteilt. Der erste wurde nach 323 bestandenen Tests und mehr
  als sechs Minuten beendet, die übrigen 65 liefen getrennt in etwa 13 Sekunden durch.
- Der Ablauf selbst lief in diesem Projekt noch nicht in einer echten Sitzung.
