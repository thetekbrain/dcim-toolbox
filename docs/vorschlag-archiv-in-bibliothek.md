# Vorschlag: Archiv und Bibliothek zusammenlegen

Stand: 22.12.2026, Entwurf. Die Schritte 1 bis 3 sind umgesetzt, offen sind die Entscheidungen am Ende. Wunsch in `TODO.md` („Wünsche vom 21.12.2026“).

## Was heute stört

Derselbe Ordner muss an zwei Stellen angemeldet werden, und keine weiß von der anderen:

- Die Bibliothek (aus DIP Workbench) nimmt Ordner über Begrüßung, Ordnerbaum oder „Bibliotheksordner …“ auf.
- Das Archiv (aus Revisor) wird unter „Bearbeiten → Archiv prüfen …“ registriert. In der Seitenleiste ist davon nichts
  zu sehen.

Beim Durchsehen des Codes fielen weitere Lücken auf (mit Schritt 1 behoben):

1. **Ordnermuster nicht direkt wählbar.** Das Fenster „Archiv prüfen“ nimmt das Muster, das gerade bei „Dateien
   organisieren“ eingestellt ist. Ein eigenes Feld dafür gibt es nur in der CLI (`--pattern`).
2. **Muster geht verloren.** Registrierst du im Fenster denselben Ordner noch einmal, ersetzt das dort eingestellte
   Muster das bisherige ohne Rückfrage.
3. **Zwei Muster für einen Ordner.** „Dateien organisieren“ kennt das Muster des Archivs nicht. Auf einen Archivordner
   angewendet, kann es richtig einsortierte Dateien woandershin verschieben. Der Prüfbericht empfiehlt es trotzdem.
4. **Registrierung nicht entfernbar.** `store.forget` gibt es, aber keinen Knopf dafür.

## Die Idee

Ein Ordner wird einmal hinzugefügt. „Archiv“ ist eine Eigenschaft, die ein Bibliotheksordner haben kann. Weitere Ordner
ohne diese Eigenschaft bleiben möglich.

### Ordner hinzufügen

Nach der Auswahl fragt die App einmal, überall gleich (Begrüßung, Ordnerbaum, „Bibliotheksordner …“):

> **Ist das dein Archiv?**
> Ein Archiv hat eine feste Ordnung. Die App prüft, ob alles richtig liegt, und sortiert Neues ein.
>
> Ordnung: `Jahr/Monat` (erkannt, 95 % der Dateien passen)  ▾
> Inbox: `Inbox`  ▾
>
> [Nur Bibliothek]  [Als Archiv hinzufügen]

Die Ordnung erkennt die App aus den vorhandenen Ordnern: Sie probiert die bekannten Muster durch und schlägt das mit den
meisten Treffern vor. Passt keines gut, steht dort „bitte wählen“. Die Inbox schlägt sie nur vor, wenn ein Ordner
`Inbox` oder `Import` (auch mit Unterstrich davor) direkt im Archiv liegt. Sonst steht dort `Inbox`.

### Seitenleiste

```
Ordner
  Fotos            Archiv      12.480
    Unsortiert                    310
    2019
    …
  Handy-Sicherung               1.204
```

Der Archivordner trägt ein Kennzeichen. „Unsortiert“ ist die Inbox und steht oben. Ein Klick zeigt ihre Fotos,
damit du vor dem Einsortieren hineinsehen kannst.

### Kontextmenü des Archivs

- Archiv prüfen …
- Einsortieren …
- Archiv einstellen … (Ordnung, Inbox, Zielordner)
- Nicht mehr als Archiv führen (Dateien bleiben; Prüfläufe und Baseline werden nach Rückfrage gelöscht)

Bei Ordnern ohne Archiv steht dort nur „Als Archiv führen …“. Die Einträge unter „Bearbeiten“ bleiben als zweiter Weg.

### Organisieren

Für Dateien im Archiv nimmt „Dateien organisieren“ das Muster des Archivs statt des voreingestellten. Der Prüfbericht
verweist auf „Einsortieren“.

## Was gleich bleibt

- `roots` und `archives` bleiben getrennte Tabellen, verbunden über den Pfad. Keine Schemaänderung, die Sicherung zieht
  schon beide mit.
- Prüfen, Einsortieren und Journal arbeiten wie bisher. Die CLI bleibt.
- Registrierte Archive samt Prüfläufen, Prüfsummen und Baseline gelten weiter.
- Ist ein Archiv registriert, aber nicht in der Bibliothek, bietet die Begrüßung es an, solange die Bibliothek leer ist, sonst
  steht es grau in der Seitenleiste. Von
  allein nimmt sie es nicht auf, weil das Erfassen lange dauern kann.
- Umgekehrt: Entfernst du einen Archivordner aus der Bibliothek, fragt die App, ob er Archiv bleiben soll.

## Schritte

Jeder Schritt ist für sich benutzbar und bekommt Tests, Testplan, Handbuch und englische Texte.

1. **Lücken schließen (umgesetzt am 22.12.2026).** Muster beim Registrieren wählbar, erneutes Registrieren behält das Muster, Registrierung
   entfernbar, „Dateien organisieren“ und Prüfbericht richten sich nach dem Archiv.
   (`ui/archive_dialog.py`, `archive/store.py`, `archive/report.py`, `ui/organize_dialog.py`)
2. **Seitenleiste (umgesetzt am 22.12.2026).** Kennzeichen, Kontextmenü. Die Inbox ist abweichend
   vom Bild oben ein eigener Abschnitt unter „Alle Medien“, mit ihrem Ordnernamen statt „Unsortiert“. Zusätzlich stehen
   registrierte Archive, die nicht in der Bibliothek sind, dort in grauer Schrift. (`ui/main_window.py`)
3. **Ein Weg beim Hinzufügen (umgesetzt am 22.12.2026).** Gemeinsame Abfrage mit erkannter Ordnung und Inbox, Angebot für schon registrierte
   Archive. (neues Fenster in `ui/`, Erkennung ohne Qt in `archive/`)

## Zu entscheiden

1. **Inbox in „Alle Medien“?** Entschieden und umgesetzt am 22.12.2026: nein, auch nicht in der Zeitleiste. Unsortiertes erscheint nur unter „Unsortiert“, sonst tauchen
   Fotos doppelt auf, die es im Archiv schon gibt. Erfasst wird die Inbox trotzdem.
2. **Bewusst anders sortierte Ordner?** Etwa eine Reise, nach Person und Gerät unterteilt. Vorschlag: im Bericht
   „So lassen“ je Ordner. Er zählt dann nicht mehr als Befund, und „Einsortieren“ fasst ihn nicht an. Ausgearbeitet in
   `vorschlag-befunde-beheben.md`, Schritt 2.
3. **Mehrere Archive?** Technisch gehen sie heute schon. Vorschlag: so lassen, die Oberfläche aber auf eines auslegen.
