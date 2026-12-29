# Plan: DIP Workbench und Revisor zusammenführen

**Abgeschlossen.** Plan der Entwicklungsfassung DIP Revisor, die mit 0.39.0 in DIP Workbench aufging (`docs/zusammenfuehrung.md`).
Er bleibt wegen der Entscheidungen E1 bis E10 erhalten, auf die der Code verweist. `dip_revisor` heißt heute `dip_workbench`, der dort genannte
`docs/abgleich.md` ist entfallen.

Stand: Entwurf vom 21.12.2026. Alle Grundsatzentscheidungen getroffen, nur der Name (E1) folgt vor der ersten Veröffentlichung. „DIP Revisor“ ist nur ein Arbeitstitel.

## Ziel

Eine App, die beides kann: Fotos und Videos ansehen, ordnen, verschlagworten, exportieren und drucken wie DIP
Workbench, und das Archiv so sicher und nachvollziehbar einsortieren und prüfen wie Revisor. Originale bleiben
unverändert, alles läuft lokal.

Die beiden bisherigen Projekte bleiben eigenständig und werden hier nur gelesen. Code wird kopiert und angepasst,
nicht verlinkt.

## Ausgangslage

| | DIP Workbench | Revisor |
|---|---|---|
| Stand | 0.38.1, öffentlich, GPL 3.0 | privat, kein Release |
| Technik | Python 3.13, PySide6, SQLite, onnxruntime | TypeScript, Node 24, Electron, React, node:sqlite |
| Umfang | rund 22.000 Zeilen, 36 Testdateien | rund 15.500 Zeilen, 104 Tests |
| Daten | `catalog.db` im Katalogordner, Sicherung und Rückspielen | Index, Ortsangaben, Sichturteile, Journale unter `~/.revisor` und `~/Library/Application Support/Revisor-Test` |
| Verteilung | DMG über GitHub-Releases, PyInstaller | `Revisor.command`, lokaler Electron-Build |
| Metadaten | `redate.py` schreibt ein fehlendes Aufnahmedatum in die Datei | schreibt nie in Mediendateien |

### Was nur DIP Workbench kann

Betrachter mit Zoom, Vergleich und Diashow · Sterne, Farben, Schlagwörter, verschachtelte Sammlungen · IPTC-Bildtexte
und Vorlagen · Workflows aus Bausteinen mit Vorschau · Personen, Inhaltssuche, vorgeschlagene Schlagwörter ·
Zeitleiste, Karte, Verorten · Unschärfe und geschlossene Augen · Export mit Vorlagen, Hochladen per rclone, Apple
Fotos · Drucken · Katalogsicherung.

### Was nur Revisor kann

Namensmuster im Bestand erkennen und als Regeln vorschlagen (nur nach Freigabe aktiv) · wiederholbare Prüfläufe mit
Befunden, Verlauf und Berichten (Terminal, JSON, Markdown, HTML, CSV) · Integritätsprüfung mit SHA-256 und bestätigter
Baseline · Inbox und frei gewählte Ordner einsortieren, direkt im Archiv · exklusives Verschieben mit Quellprüfung,
Journal, Wiederanlauf und Rücknahme · Zeitzonen für Videos, „Zeit korrigieren“ je Kamera und Zeitraum, Zeitcluster
mit Ortsübernahme, Hinweis auf ungewöhnliche Aufnahmezeiten · Kamera aus EXIF oder Encoder · viele Begleitdateiformate
(XMP, AAE, DxO, RawTherapee, ON1, Takeout-JSON, DJI-SRT, Sony-XML) · leere Ordner nach Freigabe entfernen ·
Archivregistrierung mit Identität und Dateisystemprüfung · CLI.

### Was beide haben, unterschiedlich gelöst

| Thema | DIP Workbench | Revisor |
|---|---|---|
| Verschieben | `shutil.move` nach `lexists`, kann bei gleichzeitigem Zugriff überschreiben | exklusives Umbenennen, Prüfung von Identität, Größe, Zeit und SHA-256 |
| Ordnermuster | frei, Vorlage `{jahr}/{jahr}-{monat}-{tag}` | fest `Kamera/JJJJ/MM/TT/JJJJ-MM-TT-HHmmss.ext` |
| Namenskonflikte | „ (2)“ | Zähler „-01“ |
| Duplikate | bitgleich und fast gleich, auch Videos | bitgleich (Größe, SHA-256, Bytes) und ähnliche Bildpaare |
| Orte | im Katalog, Karte | eigene `locations.sqlite`, Offline-Karte |
| Uhrzeit | offen in TODO („Uhrzeit korrigieren“) | fertig |
| Speicherkarten | offen in TODO („Speicherkarten einlesen“) | Inbox-Ablauf fertig |

Die offenen DIP-Punkte „Speicherkarten einlesen“ und „Uhrzeit korrigieren“ deckt Revisor weitgehend ab.

## Grundsatzentscheidungen

Am 21.12.2026 geklärt bis auf den Namen. Die Umsetzung kann mit Phase 1 beginnen.

### E1 Name

**Entschieden am 29.12.2026:** Die App heißt weiter DIP Workbench, der Code von DIP Revisor wird die Basis. Der Weg dorthin steht in
`docs/zusammenfuehrung.md`. Davor galt:

**Am 21.12.2026 vertagt:** Bis zur ersten Veröffentlichung bleibt „DIP Revisor“ der Arbeitstitel. Möglich ist auch,
dass die neue App die nächste große Version von DIP Workbench wird. Weil der Name in Paket, Datenordner und
Oberfläche steckt, liegt er in Phase 1 an einer Stelle (Konstante), damit das Umbenennen später einfach bleibt.

### E2 Technik

**Entschieden am 21.12.2026: A, Python und PySide6 wie DIP Workbench.**

- **A (gewählt): Python und PySide6 auf Basis von DIP Workbench.** Der größere und ausgereiftere Teil, die
  Oberfläche und die Verteilung als DMG bleiben. Die Revisor-Logik wird nach Python übertragen. Der Sicherheitskern
  (`live.py`) ist schon Python.
- B: TypeScript und Electron auf Basis von Revisor. Dann müssten Betrachter, ML (onnxruntime), RAW, Video und Druck
  neu entstehen. Deutlich mehr Arbeit.
- C: Zwei Programme, DIP ruft Revisor als CLI auf. Jede Installation bräuchte Node 24. Passt nicht zu einem DMG.

### E3 Startpunkt

**Entschieden am 21.12.2026: Kopie von DIP Workbench 0.38.1.**

- **Gewählt:** Kopie von DIP Workbench 0.38.1 als Ausgangsstand, ohne dessen Git-Verlauf. Danach Revisor-Teile
  einzeln übernehmen.
- Alternativ: leerer Start und beide Projekte Stück für Stück übernehmen. Sauberer, aber monatelang ohne
  benutzbare App.

### E4 Metadaten in Dateien

**Entschieden am 21.12.2026: auf Wunsch auch in die Datei.**

Standard bleibt: Zeitkorrekturen wirken auf Katalog, Dateiname und Ordner. Auf ausdrücklichen Wunsch darf die App das
Aufnahmedatum auch in der Datei ändern, nach Vorschau und Freigabe. Daraus folgt:

- Vor dem Schreiben Identität und SHA-256 prüfen wie beim Verschieben. Das Journal hält den alten Wert und beide
  Prüfsummen fest, die Rücknahme schreibt den alten Wert zurück.
- Die Integritätsprüfung meldet eine Änderung, die im Journal steht, als erwartet, nicht als Befund.
- Je Format prüfen, ob sicher geschrieben werden kann (JPEG, HEIC, RAW, MP4, MOV). Wo nicht, Datei nicht anfassen und
  das sagen. Ausgangspunkt ist `redate.py` aus DIP.
- Der Grundsatz „Originale bleiben unverändert“ gilt damit nur noch ohne diese Freigabe. README und Handbuch müssen
  das deutlich sagen.

### E5 Ordnung im Archiv

**Entschieden am 21.12.2026: Profil, Standard bleibt DIPs Muster.**

Voreingestellt bleibt `{jahr}/{jahr}-{monat}-{tag}` aus DIP. Das Revisor-Muster
`Kamera/JJJJ/MM/TT/JJJJ-MM-TT-HHmmss.ext` ist ein wählbares Profil. Die Prüfregeln (Befunde), die Inbox und der
Ordnerlauf lesen das gewählte Profil. Dafür muss die Revisor-Logik, die heute fest auf das eigene Muster rechnet
(Zielpfad, Zähler „-01“, Jahresordner beim Aufräumen), vom Profil abhängen. Namenskonflikte folgen dem Profil:
„ (2)“ bei DIP, „-01“ bei Revisor.

### E6 Eine Datenbank oder mehrere

**Entschieden am 21.12.2026: Vorschlag übernommen.**

Ein Katalog (`catalog.db`) mit neuen Tabellen für Prüfläufe, Befunde, Baselines und Sichturteile.
Journale bleiben eigene Dateien je Lauf, damit ein beschädigter Katalog die Rücknahme nicht verhindert. Beides muss in
die Katalogsicherung.

### E7 Übernahme vorhandener Daten

Was soll aus den echten Daten werden? DIP-Katalog unter `~/Pictures/DIP Workbench`, Revisor-Journale der 8
übertragenen Läufe, Ortsangaben, Sichturteile.

**Entschieden am 21.12.2026: Vorschlag übernommen.**

Einmaliger Import mit Vorschau, die alten Dateien bleiben
liegen.

### E8 Lizenz und Veröffentlichung

DIP ist GPL 3.0 und öffentlich, Revisor privat. Wird Revisor-Code übernommen, wird er mit der neuen App GPL.

**Entschieden am 21.12.2026: Vorschlag übernommen.**

Neues Repo zunächst privat, öffentlich erst nach deiner Freigabe.

### E9 CLI

Revisor hat eine vollständige CLI, DIP keine.

**Entschieden am 21.12.2026: Vorschlag übernommen.**

Eine kleine CLI für Prüfen, Berichte und Integrität
behalten, Einsortieren nur in der App.

### E10 Alte Apps während der Entwicklung

**Entschieden am 21.12.2026: Beide werden weiterentwickelt.** Seit dem 29.12.2026 überholt: DIP Workbench bekommt nach 0.38.2 bis zur
Zusammenführung nichts Neues mehr (`docs/zusammenfuehrung.md`).

DIP Workbench und Revisor bekommen weiter neue Funktionen. Damit die neue App nicht zurückfällt:

- `docs/abgleich.md` führt je altem Projekt den zuletzt übernommenen Commit und die offenen Änderungen.
- Vor jeder Phase den Abgleich durchgehen: DIP-Änderungen meist direkt übernehmen (gleiche Technik), Revisor-Änderungen
  nur, wenn die betroffene Logik schon übertragen ist, sonst beim Übertragen mitnehmen.
- Teile, die die neue App grundlegend ersetzt (etwa `organize.run`), sollten in DIP nicht mehr groß umgebaut werden.

## Aufbau

```
src/dip_revisor/
  *.py           ohne Qt: Katalog, Metadaten, Formate (aus DIP, flach wie dort)
  archive/       ohne Qt: Registrierung, Scanner, Regeln, Befunde, Integrität (aus Revisor)
  remediation/   ohne Qt: Plan, Vorschau, Freigabe, Journal, sicheres Verschieben, Rücknahme (aus Revisor)
  ui/            PySide6 (aus DIP), neue Ansichten Prüfen, Einsortieren, Verlauf
  cli.py
```

Alle Verschiebungen der App, auch Drag & Drop und Workflows, laufen über `remediation`.

## Phasen

Jede Phase endet mit einer benutzbaren App und grünen Tests. Nur Testarchive, nie das echte Archiv ohne Auftrag.

1. **Grundlage.** DIP 0.38.1 übernehmen, umbenennen, eigener Datenordner, damit nichts mit der installierten DIP
   Workbench kollidiert. Tests laufen.
   **Erledigt am 21.12.2026.** Paket `dip_revisor`, Name nur in `identity.py`, eigene Daten- und Katalogordner, keine
   Übernahme alter Datenordner beim Start. 388 Tests grün, Start mit `--data-dir` geprüft. App-Paket (`build_mac.py`)
   noch nicht gebaut. Die DIP-Dateien bleiben vorerst flach in `src/dip_revisor/`, damit Änderungen aus DIP Workbench
   leicht übertragbar bleiben (E10); nur die neue Revisor-Logik kommt in eigene Unterpakete.
2. **Sicheres Verschieben.** `live.py` und das Journal übertragen, `organize.run` ersetzen. Dateien organisieren,
   Workflow-Baustein und Drag & Drop bekommen Quellprüfung, Rücknahme und Wiederanlauf. Die Revisor-Tests für
   Übertragung und Rücknahme nach pytest übersetzen.
   **Umgesetzt am 21.12.2026** in `remediation/moves.py`: exklusives Umbenennen, Prüfung der Quelle gegen den Stand beim
   Start des Laufs, Kopie über Laufwerksgrenzen mit SHA-256-Prüfung, Journal je Lauf unter `Journale/` im Datenordner,
   Wiederanlauf beim Start, „Bearbeiten → Letztes Verschieben zurücknehmen …“. Gilt für „Dateien organisieren“,
   „Verschieben nach …“, Workflows und Drag & Drop, Begleitdateien eingeschlossen. Bewusste Abweichungen von Revisor:
   - Die Quelle wird gegen den Stand beim Start des Laufs geprüft, nicht gegen den der Vorschau. Die Vorschau in DIP
     liest keine Dateikennungen.
   - SHA-256 nur über Laufwerksgrenzen. Innerhalb eines Laufwerks bleibt der Inhalt beim Umbenennen gleich, dort genügen
     Gerät, Dateinummer, Größe und Zeit.
   - Eine gescheiterte Datei hält die übrigen nicht auf, wie bisher in DIP. Revisor bricht dagegen den ganzen Lauf ab.
   Noch offen: Umbenennen (`batch.rename`) läuft weiter ohne Journal; die Journale gehören noch nicht zur
   Katalogsicherung (E6); Rücknahme nur des jüngsten Laufs, keine Liste aller Läufe.
3. **Archiv registrieren und prüfen.** Identität, Dateisystem, Prüfläufe, Befunde, Integrität mit Baseline, Berichte.
   **Umgesetzt am 21.12.2026** in `archive/` (ohne Qt), `ui/archive_dialog.py` und `cli.py`: Registrierung mit
   Volume-UUID und Ordnernummer, Prüfung von Einhängepunkt, Identität, Dateisystem, Schreibrecht und Abstand zum
   Katalog; Bestandsaufnahme ohne Verknüpfungen; Regeln je Profil (E5): DIP-Standard prüft die Ordner gegen das Muster
   aus „Dateien organisieren“, Revisor `Kamera/JJJJ/MM/TT` und Zeitstempelnamen; SHA-256 auf Wunsch; Baseline;
   Bericht mit Vergleich in fünf Formaten; CLI `dip-revisor-cli` (E9). Läufe liegen im Katalog (E6) und ziehen beim
   Zurückspielen mit. Bewusste Abweichungen von Revisor:
   - Regeln sind fest je Profil, keine eigene YAML-Regeldatei und keine Ausnahmen mit Ablaufdatum.
   - Kein inkrementeller Lauf (`--changed`): Jeder Lauf liest den ganzen Bestand, Prüfsummen nur auf Wunsch.
   - Verschobene Dateien erkennt der Bericht an gleicher Prüfsumme (ohne Prüfsummen: Größe, Zeit, Name) statt sie als
     fehlend und neu zu melden.
   - Mehrere Archive sind möglich, nicht nur eines.
   Noch offen: Musterentdeckung (Revisor `discover`) und eigene Regeln; Befunde aus Metadaten (Ordnerdatum gegen
   Aufnahmezeit) kommen mit Phase 4 und 5; Journale der App gelten im Vergleich noch nicht als erwartete Änderung.
4. **Einsortieren.** Inbox und Ordnerlauf als Ansicht und als Workflow-Baustein, Begleitdateien, Kameras, „Bereits
   im Archiv“, leere Ordner aufräumen.
   **Umgesetzt am 21.12.2026** in `remediation/sorting.py` (ohne Qt), `ui/sort_dialog.py` und dem Workflow-Baustein
   „Ins Archiv einsortieren“: ein Planer für Inbox, Ordnerlauf und Workflow. Ziel nach dem Profil des Archivs (DIP:
   Muster aus „Dateien organisieren“, Namen bleiben, Zähler „ (2)“; Revisor: `Kamera/JJJJ/MM/TT` und
   `JJJJ-MM-TT-HHmmss`, Zähler `-01` über alle Endungen einer Aufnahme). Kameras ohne Ordner warten, bis du ihnen im
   Fenster einen Ordner gibst (Tabelle `archive_cameras`). „Bereits im Archiv“ und „Doppelt in dieser Auswahl“ per
   SHA-256, nur bei gleicher Größe; Prüfsummen aus dem letzten Prüflauf zählen mit. Eine Datei, die nicht kann, hält
   ihre ganze Aufnahme (gleicher Name, andere Endung) zurück. Begleitdateien ziehen mit, die Liste ist um `.aae`,
   `.dop`, `.pp3`, `.on1`, `.srt`, `.lrf`, `.lrv`, `.thm` länger. Leere Ordner räumt der Lauf im Journal auf
   (Schritt `rmdir`), die Rücknahme legt sie wieder an. Die Archivprüfung lässt die Inbox aus. Bewusste Abweichungen
   von Revisor:
   - Keine Sitzung mit Testkopie und Freigabe, sondern Vorschau und dann verschieben, wie sonst in DIP. Sicherheit
     kommt aus dem Journal (Phase 2).
   - Kein Datum aus dem Dateinamen oder der Dateizeit: Ohne Aufnahmedatum bleibt die Datei liegen.
   - Kameras werden nach dem Namen aus Hersteller und Modell zugeordnet, wie ihn DIP liest.
   Noch offen: Revisor-Profil nimmt keine Zeitzone und keine Zeitkorrektur (Phase 5); kein eigener Ansichtsbereich in
   der Seitenleiste, das Fenster öffnet über das Menü und „Archiv prüfen“.
5. **Zeit und Ort.** Zeitzonen, Zeit korrigieren, Zeitcluster, Ortsübernahme, ungewöhnliche Aufnahmezeiten. Ortsangaben
   mit der DIP-Karte zusammenlegen.
   **Umgesetzt am 21.12.2026** in `timing/` (ohne Qt) und `ui/time_dialog.py` („Bearbeiten → Zeit und Ort prüfen …“):
   DIP liest jetzt den Abstand zu UTC (`OffsetTimeOriginal`, bei Videos aus der Apple-Zeitangabe oder dem
   UTC-Zeitpunkt) und die UTC-Zeit des GPS-Empfängers. Die Prüfung aus Revisor meldet je Kamera und Tag falsche
   Zeitzone, versetzte Uhr (Zeitgruppen mit verlässlichen Geräten), Abweichung von der GPS-Zeit, Nachtaufnahmen und
   fehlende Orte. Die Zeitzone am Ort kommt aus den GeoNames-Ortsdaten, die DIP schon für Ortsnamen lädt (Spalte
   Zeitzone, bis 300 km); `geo.Geocoder.zone` ersetzt Revisors `zone.tab`-Schätzung. Korrekturen gehen in die neue
   Katalogtabelle `retimed` und gelten für Bibliothek, Organisieren, Einsortieren und Workflows. In Dateien nur auf
   Wunsch (E4) und nur JPEG und TIFF: `redate.correct` ersetzt die vorhandenen Datumsfelder an Ort und Stelle,
   Herstellerdaten bleiben heil, die Rücknahme schreibt Byte für Byte zurück. „Ort übernehmen“ setzt geliehene Orte
   als Ort von Hand (Tabelle `placed`), also gemeinsam mit der Karte. Die Sicherung braucht nichts Neues: `retimed`
   hängt an der Datei-ID und zieht beim Umstellen der Ordner mit. Bewusste Abweichungen von Revisor:
   - Die Prüfung läuft über die Auswahl oder die angezeigten Dateien, nicht über einen Archivlauf.
   - Kameras werden nach dem Namen aus Hersteller und Modell gruppiert, ohne „Unbekannt“ als gemeinsame Kamera.
   - Bei versetzter Uhr bleibt die Uhrzeit; nur der Abstand wird korrigiert, weil die Uhr schon in Ortszeit lief.
   Noch offen: in RAW-Dateien und Videos wird nicht geschrieben (nur im Katalog); fehlt ein Feld für den Abstand,
   kommt keines dazu; die Uhrzeit nach GPS-Zeit („Uhr weicht ab“) ist nur ein Hinweis ohne Korrektur; Revisors
   Ortsangaben von Hand kommen mit dem Import in Phase 7.
6. **Speicherkarten einlesen.** Aus dem DIP-TODO, auf Basis von Phase 2 und 4: Kopie mit Prüfsumme, zweites Laufwerk,
   Fortsetzen nach Abbruch.
   **Umgesetzt am 21.12.2026** in `remediation/ingest.py` (ohne Qt) und `ui/ingest_dialog.py` („Datei → Speicherkarte
   einlesen …“, dazu ein Knopf in der Statusleiste, solange eine Karte steckt). Karten erkennt die App am Ordner DCIM
   und an den Videoordnern von Sony und Canon. Ziele nach dem Ordnermuster von „Dateien organisieren“, auf Wunsch
   umbenannt nach den Vorlagen von „Umbenennen“. Jede Kopie entsteht unter einem Zwischennamen, wird per SHA-256 mit
   dem Original verglichen und erst dann exklusiv umbenannt; dasselbe für die Sicherung auf einem zweiten Ordner. Die
   Katalogtabelle `imports` (Karte nach Volume-UUID, Pfad auf der Karte, Größe, Zeit, Prüfsumme) verhindert doppeltes
   Kopieren und macht einen neuen Lauf nach Abbruch oder Lesefehler zum Fortsetzen. Was mit gleichem Inhalt schon am
   Ziel liegt, wird nicht noch einmal kopiert. Auf der Karte ändert sich nichts. Die Sicherung des Katalogs nimmt
   `imports` mit; die Zielpfade darin sind nur zur Auskunft und werden beim Umstellen der Ordner nicht nachgeführt.
   Noch offen (TODO, „Speicherkarten einlesen“): Vorlage für Bildtexte und Schlagwörter beim Einlesen anwenden;
   während des Einlesens ansehen und nur markierte Fotos kopieren; das Fenster öffnet sich nicht von selbst, die
   Statusleiste bietet es an.
7. **Datenübernahme.** Import aus DIP-Katalog und Revisor-Daten nach E7.
   **Umgesetzt am 21.12.2026** in `migration/` (ohne Qt) und `ui/takeover_dialog.py` („Datei → Daten übernehmen …“).
   DIP Workbench: Katalog und Einstellungen werden kopiert, erst die Kopie wird geöffnet und als Sicherung verpackt;
   „Katalog zurückspielen“ zeigt die Vorschau, stellt Ordner um, sichert den bisherigen Katalog und ersetzt ihn.
   Revisor: Einstellungen für Zeit und Ort, Kameras mit Modell (Einträge nur mit Hersteller nicht, dafür gibt es hier
   kein „alle Modelle“), das registrierte Archiv (Profil Revisor) und die von Hand gesetzten Orte. Die Orte findet die
   App wie Revisor an Ordnerkennung, Pfad, Größe und Änderungszeit; sie gelten nur für Dateien in der Bibliothek.
   Hier Eingestelltes bleibt. Alles wird nur gelesen, SQLite-Dateien von Revisor unveränderlich geöffnet.
   Nicht übernommen: Journale der Übertragungen (die Rücknahme bleibt in Revisor möglich) und die Urteile der
   Sichtprüfung (ihre Paare hängen an Vorschauen, die es hier nicht gibt). Ändert DIP Workbench künftig sein
   Katalogschema unverträglich, muss `migration/dip.py` das prüfen (`docs/abgleich.md`).
8. **Veröffentlichung.** Nach E8.
   **Begonnen am 21.12.2026:** privates Repo `thetekbrain/dip-revisor` angelegt, Phase 1 bis 7 hochgeladen. Verlauf
   vorher geprüft (nur noreply-Autor, keine Bilder, Kataloge oder echten Pfade), App gebaut und gestartet. Noch
   offen, jeweils nach deiner Freigabe: Name (E1), erste Versionsnummer mit Änderungsliste durch den Agenten
   `changelog`, DMG und Repo öffentlich.

## Risiken

- Drei Codebasen gleichzeitig, weil beide alten Apps weiterentwickelt werden (E10). Ohne regelmäßigen Abgleich
  laufen sie auseinander.
- Schreiben in Dateien (E4) ist der riskanteste Teil. Erst nach Phase 2 (Journal, Prüfsummen) und nur mit Tests je
  Format.
- Die Revisor-Logik ist dicht (allein `session.ts` 1.376 Zeilen). Die Übertragung braucht die Tests als Maßstab, nicht
  den Code Zeile für Zeile.
- Echte Daten: Katalog, Journale und Archiv dürfen bei Versuchen nie angefasst werden. Eigener Datenordner ab Phase 1.
- ExifTool: Revisor nutzt es, DIP liest mit exifread, rawpy und av. Für Videos und Herstellerdaten ist ExifTool
  genauer, muss aber mit ins DMG oder vorausgesetzt werden.

## Offene Fragen an dich

Alle Grundsatzentscheidungen sind am 21.12.2026 getroffen. Offen ist nur der Name (E1), vor der ersten
Veröffentlichung.
