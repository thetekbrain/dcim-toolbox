# Verlauf der erledigten Aufgaben

Abgehakte Listen aus `STATUS.md`, neueste oben. Ein Eintrag gehört zu einem Commit und wird direkt davor angelegt. Er hält
fest, wie geprüft und was abgesprochen wurde. Was Benutzer merken, steht in `CHANGELOG.md`, offene Wünsche in `TODO.md`.

So sieht ein Eintrag aus:

```md
## TT.MM.JJJJ: Kurzer Titel (Version, falls es eine neue gibt)

- [x] Erledigter Punkt

**Geprüft:** Befehle mit Ergebnis und das Urteil des Reviewers.
**Entschieden:** Absprachen mit dem Benutzer, die später wichtig sind. Weglassen, wenn es keine gibt.
**Verschoben:** Was nicht fertig wurde, warum und wo es jetzt steht. Weglassen, wenn es nichts gibt.
```

Absprachen in eigenen Worten zusammenfassen. Nie Gesprächsverläufe, Zugangsdaten, private Namen, Pfade oder Angaben zu Fotos
eintragen, das Repository ist öffentlich. Alte Einträge nicht umschreiben.

## Einträge

## 29.12.2026: Entwicklungen aus ART mitnehmen (0.38.2)

- [x] `.arp` geht beim Umbenennen, Verschieben, Kopieren, Organisieren und Löschen mit, als `DSC_1.NEF.arp` und als `DSC_1.arp`
- [x] Tests für beide Namensformen, auch RAW und JPG mit gemeinsamer Datei
- [x] Beim Tauschen und Nachrücken im Stapel behält jedes Foto seine Begleitdateien (Fund des Reviewers, galt auch für XMP und Sprachnotizen)
- [x] Hinweistext beim Verschieben, Benutzerhandbuch und Testplan angepasst
- [x] Version, Änderungsliste und Prüfung durch den Reviewer
- [x] Umlaute: Begleitdateien werden gefunden, egal ob der Name zerlegt (NFD) oder zusammengesetzt (NFC) gespeichert ist
- [x] Organisieren: Zuordnung nach dem Stand vor dem Verschieben, auch bei gleichnamigen Aufnahmen und nach einem Abbruch
- [x] Scheitert der Katalog nach dem Verschieben oder Umbenennen, ziehen die Begleitdateien trotzdem mit

**Geprüft:** `uv run --locked python -m pytest -q` mit 395 Tests grün, `python3 scripts/test-workflow.py` mit 65 Tests grün, `reviewer` in
der fünften Prüfung mit PASS. Dazu 6000 Zufallsläufe des Reviewers zu Umbenennen und Organisieren ohne Verlust.
**Entschieden:** DIP Revisor und DIP Workbench werden wieder eine App, mit dem Code von DIP Revisor und dem Namen DIP Workbench.
**Verschoben:** Doppelte Endungen und Nachrücken neben verwaisten Begleitdateien, beide in `TODO.md`. Mit laufendem ART ist nichts getestet.
