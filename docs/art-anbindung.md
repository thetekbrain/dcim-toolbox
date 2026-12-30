# Plan: ART als RAW-Editor anbinden

Stand 29.12.2026. Schritt 1 ist fertig (0.38.2). Der Rest ist ein Entwurf und optional, erst nach den Hauptfunktionen.

DIP Workbench bleibt die Bibliothek, [ART](https://artraweditor.github.io/) entwickelt die RAW-Dateien. Beide bleiben eigene
Programme und tauschen sich über Begleitdateien und die Befehle von ART aus. Kein Fork und keine eigenen Entwicklungsregler.

**Ziel:** Fotos in DIP Workbench auswählen, in ART entwickeln und danach in der Bibliothek sehen, was bearbeitet ist und wie es
aussieht.

## Was schon feststeht

Geprüft am Quellcode beider Programme und an ART 1.26.12. Mit laufendem ART ist noch nichts ausprobiert.

| Thema | Befund |
|---|---|
| Voraussetzung | Die Fernsteuerung gibt es laut ART seit 1.26.12. `ART` und `ART-cli` liegen in `ART.app/Contents/MacOS` |
| Öffnen | `ART -So DATEI…` startet ART bei Bedarf, ergänzt die Session und öffnet die erste Datei. Die Session ist eine vorübergehende Dateiliste, ART leert sie beim Beenden |
| Entwicklung | ART speichert sie als `DSC_1234.NEF.arp` neben dem Foto, auf Wunsch als `DSC_1234.arp`. Geschrieben wird beim Schließen des Bildes |
| Sterne, Farben | Beide lesen und schreiben `xmp:Rating` und `xmp:Label` mit denselben englischen Farbnamen. In ART ist XMP dafür der Standard |
| Schlagwörter | ART pflegt keine, sie bleiben Sache von DIP Workbench |
| Vorschau | `ART-cli --cmd thumbnail DATEI ZIEL GRÖSSE` rendert mit der Entwicklung, in sRGB. Dafür muss `ART-cli --server` laufen |

**Lücke bis 0.38.1:** Beim Umbenennen und Verschieben blieb die `.arp` am alten Ort zurück und ART fand die Entwicklung nicht mehr.
Das behebt Schritt 1.

## Regeln

- Originale und `.arp` schreibt DIP Workbench nie, `.arp` wird nur mit dem Foto verschoben, kopiert oder in den Papierkorb gelegt.
- ART ist freiwillig. Fehlt es, verhält sich DIP Workbench wie bisher. Es lädt und installiert ART nicht.
- Gesichter, Schärfe, Bildinhalt und Duplikate werden weiter am Original berechnet. Sonst passten nach einem Zuschnitt in ART die
  Gesichtsrahmen nicht mehr.
- ART bearbeitet keine Videos. Sie werden beim Öffnen übersprungen, mit Hinweis. Verschieben und Bewerten bleiben gleich.

## Schritte

Jeder Schritt ist allein nützlich und wird eine eigene Version.

### 0. Versuch mit ART, ohne Code in der App

Mit Kopien von Testfotos und eigenem Einstellungsordner (`ART_SETTINGS`), nicht mit den Einstellungen des Benutzers.

- [ ] Öffnet `-So` mit einem und mit 200 Fotos, bei geschlossenem und bei laufendem ART? Kommt das Fenster nach vorn?
- [ ] Vergleichen: Start über `ART.app/Contents/MacOS/ART` und über `open -na ART --args -So …`. Läuft ART weiter, wenn DIP
      Workbench endet? Welches Programm fragt macOS nach Zugriff auf Ordner und Laufwerke?
- [ ] Findet das zweite Programm das laufende ART auch aus der gebauten App heraus? Beide brauchen dasselbe `TMPDIR`
- [ ] Wie lange dauert `thumbnail` mit 512 und 2048 Pixeln, wie viel Speicher braucht der Server?
- [ ] Wann genau erscheinen `.arp` und `.xmp`, und was steht nach dem Entfernen von Stern oder Farbe darin?

**Weiter, wenn** das Öffnen zuverlässig klappt. Ist nur die Vorschau zu langsam, entfällt Schritt 4 und der Rest bleibt.

### 1. Entwicklungen mitnehmen

- [x] `.arp` in `sidecars.SUFFIXES` aufnehmen. Umbenennen, Verschieben, Kopieren, Organisieren und Papierkorb nutzen die Liste schon
- [x] Beide Namensformen testen, auch RAW und JPG mit gemeinsamer `DSC_1234.arp`
- [x] Texte in Benutzerhandbuch und Testplan, die nur Sprachnotizen und XMP nennen

**Fertig, wenn** ein bearbeitetes Foto nach jedem dieser Vorgänge in ART noch bearbeitet ist. Braucht Schritt 0 nicht.
Geprüft sind Name und Ort der Dateien, mit laufendem ART noch nichts.

### 2. „In ART öffnen“

- [ ] Neue Datei `art.py` ohne Qt: ART finden (`/Applications`, `~/Applications` oder gewählter Ort), Version prüfen, Befehl bauen
- [ ] Eintrag im Menü **Bearbeiten** und im Rechtsklick des Rasters für ausgewählte RAW-Dateien und Fotos. Fehlt ART oder ist es zu
      alt, sagt ein Hinweis, was nötig ist
- [ ] Viele Fotos in Portionen übergeben: zuerst `-So`, den Rest mit `ART --cmd session add`
- [ ] Starten im Hintergrund, Argumente als Liste ohne Shell. Tests mit einem Platzhalterprogramm statt ART

**Fertig, wenn** die Auswahl in ART als Session erscheint und das erste Foto offen ist.

### 3. Bearbeitungsstand und Bewertungen zurückholen

- [ ] Kennzeichen „In ART bearbeitet“ im Raster und im Info-Bereich, Filter und Suchfeld dazu. Es gilt, sobald eine `.arp`
      da ist. ART kann sie auch ohne sichtbare Änderung anlegen, etwa nur beim Öffnen; in Schritt 0 mit prüfen
- [ ] Stand der `.arp` im Katalog merken (neue Spalten, vorhandene Kataloge ohne Verlust weiterführen). Geprüft wird beim Abgleich
      und, für gerade geöffnete Fotos, wenn DIP Workbench wieder nach vorn kommt. Der vorhandene Ordnerwächter reicht nicht, weil
      er das Überschreiben einer Datei nicht sicher meldet
- [ ] Sterne und Farben aus geänderten XMP-Dateien übernehmen. Hat sich nur eine Seite geändert, ohne Frage. Haben sich beide
      geändert, mit der vorhandenen Rückfrage. Dafür den zuletzt abgeglichenen Stand merken
- [ ] Beim Öffnen in ART Sterne und Farben vorher schreiben, wenn sie in der XMP-Datei fehlen oder abweichen
- [ ] Sonderfälle: ART schreibt für „Papierkorb“ die Bewertung -1, das darf Sterne nicht still löschen. Eine in ART entfernte Farbe
      übergeht DIP Workbench beim Einlesen bisher

**XMP-Namen angleichen:** ART nutzt auf dem Mac `Hafen.xmp` für RAW und JPG zugleich. DIP Workbench schreibt bei einem Paar
`Hafen.NEF.xmp` und liest diese Datei zuerst. Änderungen aus ART an `Hafen.xmp` blieben dann unbemerkt.

| Fall | Standard in ART | ART auf `DATEI.ext.xmp` umgestellt |
|---|---|---|
| Einzelnes RAW | passt | nur, wenn DIP Workbench auch hier den vollen Namen schreibt |
| Einzelnes JPG | passt nur, wenn `Hafen.xmp` schon da ist | passt |
| RAW und JPG | passt nicht | passt |

Vorschlag: ART umstellen, und DIP Workbench schreibt mit eingeschalteter Anbindung immer den vollen Namen. Eine vorhandene
`Hafen.xmp` wird dabei wie heute bei Paaren als Vorlage übernommen und bleibt unverändert. Die Umstellung macht der Benutzer in
ART selbst. DIP Workbench liest die Einstellung nur und weist auf eine Abweichung hin.

**Fertig, wenn** ein Stern aus ART ohne Handgriff in DIP Workbench ankommt und umgekehrt, auch bei RAW und JPG.

### 4. Entwickeltes Bild zeigen

- [ ] Eigener `ART-cli --server` mit eigenem Socket, erst bei Bedarf gestartet, beim Beenden gestoppt. Er arbeitet einen Befehl nach
      dem anderen ab, deshalb zuerst das Sichtbare rendern
- [ ] Miniaturen aus ART nur für bearbeitete Fotos. Änderungszeit und Größe der `.arp` gehören in den Schlüssel des Zwischenspeichers.
      Bis das Bild fertig ist und bei Fehlern bleibt die bisherige Miniatur
- [ ] Im Betrachter zwischen Entwicklung und Kamerabild umschalten. Gesichtsrahmen nur beim Kamerabild
- [ ] Mit der Drehung aus dem Katalog abstimmen, damit nichts doppelt gedreht wird
- [ ] Grenze nennen: Die Vorschau ist sRGB und kann leicht vom Export aus ART abweichen

**Fertig, wenn** eine Änderung nach dem Schließen des Bildes in ART von selbst im Raster erscheint.

### Später, nicht Teil dieses Plans

- Beim Export und Drucken die Entwicklung aus ART verwenden. Bis dahin muss DIP Workbench dort darauf hinweisen, dass es bearbeitete
  Fotos ohne die Entwicklung ausgibt. Der Hinweis gehört zu Schritt 4
- Eigene Regler auf Basis von libART

## Zu entscheiden

| Frage | Vorschlag |
|---|---|
| Session in ART beim Öffnen ergänzen oder ersetzen? | Ergänzen, damit keine eigene Session verloren geht |
| ART auf `DATEI.ext.xmp` umstellen? | Ja, erst mit Schritt 3 |
| Sterne und Farben ohne Rückfrage übernehmen, wenn nur ART etwas geändert hat? | Ja |

## Risiken

- **ART ändert seine Befehle:** Die Fernsteuerung ist neu. Alle Aufrufe stehen deshalb nur in `art.py`, mit Mindestversion.
- **Foto ist in ART offen und wird hier verschoben:** ART könnte beim Schließen eine neue `.arp` am alten Ort anlegen. Vor dem
  Verschieben `ART --cmd get-files` fragen und warnen.
- **Gleichzeitiges Schreiben der XMP-Datei:** DIP Workbench bricht bei einer zwischenzeitlichen Änderung schon ab. Ob ART fremde
  Angaben wie Schlagwörter in der Datei erhält, in Schritt 0 mit einer gefüllten Datei prüfen.
