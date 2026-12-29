# Plan: Zurück zu DIP Workbench

Stand 29.12.2026, Entwurf. Noch nichts umgesetzt.

**Entschieden am 29.12.2026:** Der Code von DIP Revisor wird die Basis, die App heißt weiter **DIP Workbench**. Damit ist E1 in
`PLAN.md` geklärt, und E10 (beide Apps weiterentwickeln) endet mit DIP Workbench 0.38.2.

**Ziel:** eine App, ein Repository, ein Katalog. DIP Workbench bekommt alles aus DIP Revisor, die Korrekturen aus 0.38.2 bleiben
erhalten, und vorhandene Kataloge laufen ohne Datenverlust weiter.

## Weg

Zusammengeführt wird im Repository `dip-workbench` auf einem eigenen Branch, nicht hier. DIP Revisor ist eine Kopie von
DIP Workbench 0.38.1 (`767bf1d`). Nimmt man diesen Commit als gemeinsamen Ursprung und benennt das Paket vorher zurück, führt Git
beide Stände selbst zusammen.

**Probe am 29.12.2026** in einer Wegwerfkopie, 0.38.2 gegen DIP Revisor `75cd11e`: Im Code blieben 7 Konfliktstellen in 4 Dateien,
dazu 9 Dokumente. Die Konflikte wurden gezählt und angesehen, nicht gelöst. Tests liefen mit dem Ergebnis noch keine.

| Datei | Stellen | Lösung |
|---|---|---|
| `batch.py` | 2 | Fassung aus DIP Revisor: Verschieben läuft über `remediation/moves.py`, hier bleibt nur das Kopieren |
| `organize.py` | 1 | Fassung aus DIP Revisor, die Korrekturen aus 0.38.2 kommen nach `remediation/moves.py` |
| `sidecars.py` | 3 | beides: alle Endungen samt `.arp`, `remember` und `drop`. `drop` muss auch `_key` nutzen (Umlaute) |
| `ui/main_window.py` | 1 | Fassung aus DIP Revisor (`_to_trash`) |

## Was Git nicht merkt

Diese Stellen ergeben keinen Konflikt, wären aber falsch:

- **Katalogfehler beim Verschieben:** `moves.run` trägt eine Datei erst nach dem Katalog in `done` ein. Scheitert der Katalog, bleiben
  ihre Begleitdateien zurück. In 0.38.2 ist das für `organize.run` behoben, hier noch nicht.
- **Gleichnamige Aufnahmen:** `moves.run` liest die Ordner für Begleitdateien erst nach dem Verschieben. Nötig ist der Stand davor
  (`Finder.remember`). Das gilt für Organisieren, Verschieben, Workflows und Einsortieren.
- **Belegte Ziele:** 0.38.2 löst in `sidecars.move`, wenn Begleitdateien aufeinander warten. `moves.run` bewegt sie einzeln und
  braucht einen Test dafür, auch für die Rücknahme.
- **Übernahme aus DIP Workbench:** `migration/dip.py` sucht nach dem Umbenennen den eigenen Katalog. Der Teil entfällt, die Übernahme
  aus Revisor bleibt.
- **Alter Datenordner:** DIP Revisor ruft `backup.adopt` beim Start nicht auf. Unter dem Namen DIP Workbench muss der Aufruf zurück,
  sonst finden Umsteiger von Bildwerk ihre Daten nicht.

## Kataloge

- **DIP Workbench:** Die neue Version öffnet den vorhandenen Katalog direkt. Neue Tabellen kommen dazu, die Schemanummer ist in beiden
  Apps gleich. Eine Sicherung vor dem ersten Öffnen gibt es noch nicht, sie entsteht in Schritt 4.
- **DIP Revisor:** Gibt es dort schon einen benutzten Katalog, wird er über „Katalog sichern“ und „Katalog zurückspielen“ übernommen.
  Das ersetzt den Katalog von DIP Workbench, zusammenführen lassen sich zwei Kataloge nicht. Journale liegen im Datenordner und
  ziehen nicht mit: Vorher zurücknehmen, was zurückgenommen werden soll.
- Beides zuerst mit Kopien und `--data-dir` ausprobieren.

## Schritte

Jeder Schritt endet mit grünen Tests, Prüfung durch den `reviewer` und eigenem Commit nach Zustimmung.

### 1. Ausgangspunkt sichern

- [ ] DIP Workbench 0.38.2 fertig prüfen und einchecken
- [ ] Offene Commits beider Repositories hochladen
- [ ] Alle Tests von DIP Revisor laufen lassen und das Ergebnis festhalten, damit neue Fehler erkennbar sind

### 2. Zusammenführen

- [ ] Branch `zusammenfuehrung` in `dip-workbench` ab 0.38.2
- [ ] Stand von DIP Revisor auf `767bf1d` setzen, Paket, Programme, Umgebungsvariablen und App-Namen zurückbenennen
- [ ] Zusammenführen, Konflikte nach der Tabelle oben lösen
- [ ] Bundle-ID, Datenordner und Katalogordner mit denen von 0.38.1 vergleichen, sie müssen gleich sein

**Fertig, wenn** alle Tests beider Projekte im gemeinsamen Stand grün sind und die App mit leerem `--data-dir` startet.

### 3. Lücken schließen

- [ ] Die fünf Punkte aus „Was Git nicht merkt“, je mit Test
- [ ] `.arp` und Umlaute auch beim Einsortieren, Einlesen von Speicherkarten und bei der Rücknahme testen

### 4. Kataloge erproben

- [ ] Sicherung vor dem ersten Öffnen eines Katalogs aus 0.38.x
- [ ] Kopie eines Katalogs aus 0.38.1 öffnen: Sterne, Schlagwörter, Sammlungen, Personen und Orte vorher und nachher zählen
- [ ] Sicherung aus DIP Revisor zurückspielen, ebenfalls mit einer Kopie

**Fertig, wenn** alle Zahlen übereinstimmen und der Weg zurück mit der Sicherung einmal geklappt hat.

### 5. Dokumente

- [ ] `CLAUDE.md`, `TODO.md`, `docs/HISTORY.md` und die Handbücher zusammenführen, Verweise auf zwei Apps entfernen
- [ ] `PLAN.md` und die `docs/vorschlag-*.md` nach `dip-workbench` übernehmen. Das Repository ist öffentlich: vorher auf private
      Namen, Pfade und Angaben prüfen
- [ ] `CHANGELOG.md` und Benutzerhandbuch durch den Agenten `changelog`

### 6. Veröffentlichen, nur nach Freigabe

- [ ] App bauen, neben der bisherigen Version mit eigenem Datenordner ausprobieren
- [ ] In `main` übernehmen, markieren, Release erstellen
- [ ] `dip-revisor` mit Verweis auf DIP Workbench auf GitHub archivieren, nicht löschen
- [ ] Lokalen Ordner `dip-revisor` löschen, damit nur eine Variante bleibt. Vorher prüfen: alles hochgeladen, Katalog übernommen,
      neue Version im Alltag benutzt. Nur nach ausdrücklicher Zustimmung

## Noch zu entscheiden

| Frage | Vorschlag |
|---|---|
| Versionsnummer | **0.39.0**, wie es die Regel für neue Funktionen vorsieht. 1.0 erst, wenn sich die App im Alltag bewährt hat |
| Verlauf von DIP Revisor | Als ein Commit übernehmen. Das Repository war privat, die Einzelschritte bleiben im Archiv nachlesbar |
| ART-Anbindung, Schritte 2 bis 4 | Erst nach 0.39.0, damit nicht wieder zwei Stände entstehen |
| Das ältere Projekt Revisor (TypeScript) | Nicht weiterentwickeln, sobald 0.39.0 seine Aufgaben im Alltag übernimmt |

## Risiken

- **Verschieben von Originalen** ist der heikelste Teil. Bis Schritt 3 fertig ist, das Ergebnis nur mit Testdaten benutzen.
- **Rückweg:** Ob 0.38.1 einen Katalog noch richtig öffnet, den die neue Version benutzt hat, ist nicht geprüft. Darum die Sicherung
  in Schritt 4.
