# Vorschlag: Import als eigener Bereich

Stand 22.12.2026. Alle vier Schritte sind umgesetzt.

## Ziel

Alles, was neu ist, kommt an einer Stelle an und wird dort abgearbeitet: von der Karte in die Inbox, ansehen,
Dubletten aussortieren, ins Archiv. Am Ende ist die Inbox leer.

## Heute

- Der Weg ist auf drei Stellen verteilt: **Datei → Speicherkarte einlesen …**, die Inbox in der Seitenleiste und
  **Bearbeiten → Ins Archiv einsortieren …**. Dass die drei zusammengehören, sagt die App nicht.
- Speicherkarten gehen an einen frei gewählten Ordner mit eigenem Muster. Mit der Inbox hat das nichts zu tun, außer man
  stellt sie selbst als Ziel ein.
- Beide Fenster zeigen nur Listen aus Pfaden, keine Bilder. Solange sie offen sind, ist der Rest der App gesperrt.
- Einsortieren geht nur für die ganze Inbox oder einen ganzen Ordner, nicht für eine Auswahl.
- „Bereits im Archiv“ bleibt in der Inbox liegen. Wegräumen muss man es anderswo, unter **Aufräumen**.

## Der neue Bereich

Der Abschnitt der Inbox in der Seitenleiste wird zu **Import**. Ein Klick öffnet eine Seite statt des bloßen Rasters:

```
Import                                          _import · 42.642 Dateien

[Karte „X100V“ · 312 neue · Einlesen …]         nur, solange eine Karte steckt

 Neu 6.500 | Schon im Archiv 35.900 | Zu klären 240        Ordner ▾

 ┌────┐ ┌────┐ ┌────┐ ┌────┐
 │    │ │    │ │    │ │    │      Miniaturen, darunter das Ziel: 2024/05
 └────┘ └────┘ └────┘ └────┘

 12 ausgewählt                                 [12 einsortieren]
```

(Zahlen als Beispiel.)

| Reiter | Was darin liegt | Hauptknopf |
|---|---|---|
| **Neu** | nicht im Archiv, Ziel steht fest | **Einsortieren**, für die Auswahl oder alle |
| **Schon im Archiv** | bitgleich mit einer Datei im Archiv, daneben deren Ort | **In den Papierkorb** |
| **Zu klären** | kein Aufnahmedatum, unbekannte Kamera, doppelt in der Inbox, wartet auf RAW oder JPG derselben Aufnahme | je nach Grund |

- **Karte einlesen** hat die Inbox als festes Ziel. Danach stehen die Bilder gleich unter „Neu“. Ordnermuster und Umbenennen
  entfallen dabei: Das macht das Archiv beim Einsortieren. Die zweite Sicherung bleibt.
- **Ansehen und bewerten** geht wie in der Bibliothek, mit Betrachter, Sternen und Filtern, vor dem Einsortieren.
- **Alles läuft im Hintergrund.** Die App bleibt bedienbar.
- **Nichts geschieht von allein.** Einsortieren zeigt vorher eine Zusammenfassung und lässt sich zurücknehmen.
  Dubletten gehen in den Papierkorb, nie wird endgültig gelöscht. Vorher wird der Inhalt noch einmal verglichen.
- **Ohne Archiv** bietet die Seite an, eines einzurichten. **Speicherkarte einlesen …** mit freiem Ziel bleibt dafür im
  Menü.

## Schritte

1. **Seite und Reiter (umgesetzt am 22.12.2026).** Inbox mit Miniaturen, aufgeteilt in Neu, Schon im Archiv und Zu klären. Nur ansehen.
2. **Einsortieren aus der Seite (umgesetzt am 22.12.2026)**, für eine Auswahl oder alles, mit Zurücknehmen. Ersetzt das Fenster für die Inbox; für
   einzelne Ordner im Archiv bleibt es.
3. **Dubletten in den Papierkorb (umgesetzt am 22.12.2026).** Deckt für die Inbox Schritt 3 aus `vorschlag-befunde-beheben.md` ab.
4. **Karte in die Inbox einlesen (umgesetzt am 22.12.2026)**, in einen Unterordner mit dem Namen der Karte, von der Seite aus.

Planer und Kopieren (`remediation/sorting.py`, `remediation/ingest.py`) gibt es schon. Neu ist vor allem die Oberfläche.
Die Prüfsummen aus dem letzten Prüflauf können den Vergleich beschleunigen, solange Größe und Zeit der Datei noch stimmen.

## Zu entscheiden

1. **Wo steht der Bereich?** So umgesetzt: als Eintrag **Import** unter „Alle Medien“, an der Stelle der Inbox. Ein vierter
   Reiter neben Ordner, Bibliothek und Workflows wäre in der schmalen Leiste zu eng.
2. **Was ist beim Einsortieren mit dem Namen?** Heute bleibt er im Profil DIP-Standard. Vorschlag: nach der Namensregel des
   Archivs umbenennen, wenn sie eingeschaltet ist.

## Entschieden

- **Ähnliche Bilder (22.12.2026):** Der Import vergleicht nur bitgleich. Fast gleiche Bilder werden normal einsortiert und
  erst danach in der Bibliothek unter „Aufräumen“ aussortiert. Die Import-Seite bekommt dafür keinen eigenen Hinweis.
