# Vorschlag: Aufräumen über die Befunde

Stand 22.12.2026. Die Schritte 1 und 2 sind umgesetzt, 3 und 4 sind offen.

## Ziel

Der Prüflauf sagt nicht nur, dass etwas nicht stimmt, sondern auch, was zu tun ist. Du siehst die Befunde nach Art
gruppiert, jeder mit einem Vorschlag, und gibst sie einzeln oder als Gruppe frei. Von allein ändert die App nichts.

## Vor Schritt 1

- Der Prüflauf meldet im Profil DIP-Standard nur Ordner, die nicht zum Muster passen. Ob das Datum im Namen zum Ordner
  passt, prüft er nicht. Namen lässt er frei.
- Dubletten findet die App an zwei anderen Stellen: beim Einsortieren („Bereits im Archiv“) und unter **Aufräumen →
  Bitgleiche Dateien**. Dort werden die Prüfsummen des Prüflaufs nicht benutzt.
- Befunde sind eine Liste ohne Handlung. Einsortieren gilt immer für einen ganzen Ordner und löst auch Ordner auf, die
  bewusst anders angelegt sind.

## Arten von Befunden

| Befund | Woran erkannt | Vorschlag |
|---|---|---|
| Falscher Ordner | Pfad passt nicht zum Muster (wie heute) | verschieben |
| Datum passt nicht zum Ordner | Jahr, Monat oder Tag im Namen weichen vom Ordner ab | verschieben, wenn das Aufnahmedatum den Namen bestätigt |
| Abweichender Name | Name folgt nicht der Namensregel | umbenennen |
| Dublette | gleiche Größe und gleiche SHA-256-Prüfsumme | überzählige in den Papierkorb |

Dubletten gibt es nur aus einem Lauf mit Prüfsummen. Alle vier Arten lassen sich aus einem gespeicherten Lauf berechnen,
ohne die Dateien noch einmal zu lesen. Erst für Verschieben und Umbenennen braucht es das Aufnahmedatum aus der
Bibliothek oder der Datei.

## Namensregel

Entschieden am 22.12.2026: `JJJJ-MM-TT-HHmmss`, der Originalname darf dahinter stehen bleiben.

| Name | Ergebnis |
|---|---|
| `2024-05-17-143000.jpg` | richtig |
| `2024-05-17-143000_IMG_0332.jpg` | richtig, Originalname dahinter |
| `2024-05-17-143000-01.jpg` | richtig, Zähler bei gleicher Sekunde |
| `2024-05-17-143000a.jpg` | richtig, Buchstabe als Zähler (siehe „Zu entscheiden“) |
| `2024-05-17 14.30.00.jpg`, `20240517_143000.jpg` | wird `2024-05-17-143000.jpg` |
| `IMG_0332.jpg` | wird `2024-05-17-143000_IMG_0332.jpg` |

- Die Zeit kommt aus der Aufnahme, eine Korrektur aus „Zeit und Ort prüfen“ geht vor. Das Dateidatum zählt nie.
- Ohne Aufnahmezeit gibt es keinen Vorschlag. Der Befund bleibt offen, mit dem Grund daneben.
- Weicht die Zeit im Namen von der Aufnahmezeit ab, schlägt die App nichts vor und zeigt beide.
- Ist der Name am Ziel belegt, kommt ein Zähler dazu. Überschrieben wird nie.
- RAW und JPG einer Aufnahme und ihre Begleitdateien bekommen denselben Namen oder bleiben zusammen, wie sie sind.
- Die Namensregel ist eine Einstellung des Archivs. Registrierte Archive behalten freie Namen, bis du sie einschaltest.

## Dubletten: welche bleibt?

In dieser Reihenfolge, bis eine übrig ist:

1. die im Archiv vor der in der Inbox (Schritt 1 nennt als „Gleich wie“ schon eine Datei nach dieser Liste, noch ohne Punkt 2; eine Datei unter
   „So lassen“ geht dabei allen vor)
2. die mit Angaben in der App (Bewertung, Schlagwörter, Sammlung, Person) oder mit Begleitdatei
3. die im richtigen Ordner
4. die mit richtigem Namen ohne Zähler
5. der kürzere Pfad

Trägt mehr als eine Kopie eigene Angaben, gehen sie wie unter „Bitgleiche Dateien“ auf die behaltene über. Bitgleich heißt:
Auch die Aufnahmedaten in der Datei sind gleich, es geht also kein Bildinhalt verloren.

## So sieht es aus

Im Fenster „Archiv prüfen“ stehen die Befunde nach Art, mit Zahl und Größe:

```
Dubletten                 1.240    18 GB    Ansehen …
Falscher Ordner             310             Ansehen …
Datum passt nicht            12             Ansehen …
Abweichender Name            96             Ansehen …
So gelassen                   2 Ordner      Ansehen …
```

**Ansehen …** zeigt je Datei „jetzt“ und „danach“, zusammengefasst nach Ordner. Du wählst einzelne, einen Ordner oder alle
und klickst auf **Verschieben**, **Umbenennen** oder **In den Papierkorb**. Bei Dubletten siehst du beide Pfade und kannst die
Wahl umdrehen.

**So lassen** gilt für eine Datei oder einen Ordner samt Inhalt. Dann zählen falscher Ordner, Datum und Name dort nicht mehr
als Befund, und weder „Einsortieren“ noch „Dateien organisieren“ fassen ihn an. Dubletten meldet die App dort weiter, schlägt
die Kopie in einem solchen Ordner aber nie zum Löschen vor.

## Sicherheit

- Verschieben und Umbenennen laufen über `remediation/moves.py`: Journal, Wiederanlauf, Rücknahme.
- Vor dem Papierkorb liest die App beide Dateien noch einmal und vergleicht die Prüfsummen. Stimmt etwas nicht, bleiben beide.
- Nie landen alle Kopien einer Gruppe im Papierkorb.
- Gibt es auf dem Laufwerk keinen Papierkorb, wird nicht gelöscht.
- Findet die App im Archiv `.stfolder`, warnt sie vor dem ersten Schritt: Syncthing überträgt Verschieben und Löschen auf
  andere Geräte.
- Nach dem Aufräumen gilt die alte Baseline weiter, bis du einen neuen Lauf bestätigst. Selbst verschobene Dateien stehen
  dort als „verschoben“, gelöschte Dubletten als „fehlend“.

## Umsetzung in Schritten

Jeder Schritt ist für sich benutzbar und bekommt Tests, Testplan, Handbuch und englische Texte.

1. **Erkennen (umgesetzt am 22.12.2026).** Alle vier Arten aus einem gespeicherten Lauf berechnen, nach Art gruppiert im Fenster, im Bericht und in
   der CLI. Namensregel als Einstellung. Nur lesend. (`archive/rules.py`, neues `archive/findings.py`, `archive/report.py`)
2. **So lassen (umgesetzt am 22.12.2026).** Fenster „Befunde“ mit Auswahl nach Ordner. Neue Tabelle für Ausnahmen, in der Sicherung mitgeführt, beachtet von Prüfen, Einsortieren,
   Organisieren und Workflows. (`archive/kept.py`, `ui/findings_dialog.py`)
3. **Dubletten.** Vorschau, Wahl der behaltenen Datei, erneuter Vergleich, Papierkorb. Inbox gegen Archiv ist auf der
   Import-Seite umgesetzt (22.12.2026), offen sind Dubletten im Archiv selbst.
4. **Verschieben und Umbenennen.** Pläne je Befund, Vorschau, Ausführung über das Journal.

Die Reihenfolge ist Absicht: „So lassen“ kommt vor allem, was etwas ändert. Dubletten kommen vor dem Umbenennen, weil danach
viel weniger umzubenennen ist und Zähler oft wegfallen.

## Zu entscheiden

1. **Buchstabe als Zähler?** Vorschlag, so umgesetzt: gilt als richtig. Sonst müssten sehr viele Dateien umbenannt werden, ohne dass etwas
   gewonnen ist. Bleibt nach dem Aufräumen der Dubletten nur eine Datei mit Buchstaben übrig, darf er stehen bleiben.
2. **Papierkorb oder Sammelordner?** Vorschlag: Papierkorb, wie überall in der App. Der Platz wird erst frei, wenn du ihn
   leerst.
