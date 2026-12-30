# DCIM Toolbox

Fotoverwaltung für den Mac nach dem Vorbild von XnView MP und Immich: ansehen, sortieren, verschlagworten,
stapelweise verarbeiten, Bibliothek mit Personen, Karte und Duplikaten,
Archiv sicher einsortieren und prüfen. Im Kern ein Organisationsprogramm für
Fotografen. Bildbearbeitung darf dazukommen, wo sie andere Programme erspart (vom Benutzer am 15.12.2026 entschieden,
DIP steht für Digital Image Processing). Originale bleiben unverändert, außer der Benutzer gibt eine Änderung ausdrücklich frei (PLAN.md, E4). Videos zählen genauso wie Fotos: Jede neue Funktion auch für sie
mitdenken oder begründen, warum nicht. Alles läuft lokal.
Python 3.13, PySide6, SQLite, onnxruntime. `AGENTS.md` ist ein Symlink auf diese Datei.

Offene Aufgaben: `TODO.md`. Ausführlicher: `README.md`, `docs/benutzerhandbuch.md`, `docs/entwicklerhandbuch.md`,
`docs/testplan.md` (was die App können muss), `docs/layout-regeln.md`. Stand der Arbeit: `STATUS.md`, zu Beginn lesen und mit
den Dateien und `git status` abgleichen. Erledigtes mit Prüfungen und Absprachen: `docs/HISTORY.md`.
Entscheidungen zum Teil aus Revisor (Archiv, Einsortieren, Zeit und Ort): `PLAN.md`, abgeschlossen.

## Befehle

```bash
uv run dcim-toolbox --data-dir "$HOME/Library/Application Support/DCIM Toolbox Dev"   # starten, ohne den echten Katalog zu berühren
uv run python scripts/run-tests.py              # alle Tests in Paketen, rund eine Minute
uv run pytest -q                                # alle Tests in einem Stück, rund 15 Minuten
uv run pytest -q -o faulthandler_timeout=20 -o faulthandler_exit_on_timeout=true   # zeigt, wo ein Test hängt
uv run dcim-toolbox-cli --data-dir "$HOME/Library/Application Support/DCIM Toolbox Dev" archive list   # CLI zum Prüfen
python3 scripts/test-workflow.py                # prüft den Hook für den Ablauf mit Agenten
uv run python packaging/build_mac.py            # baut dist/DCIM Toolbox.app
uv run python packaging/build_dmg.py            # packt sie als dist/DCIM-Toolbox-<Version>.dmg
```

## Echte Daten schützen

- Der echte Katalog liegt seit 0.29.0 im Katalogordner, Standard `~/Pictures/DCIM Toolbox/catalog.db` (Ort unter
  `catalog_folder` in `~/Library/Application Support/DCIM Toolbox/settings.ini`). Die installierte App und
  `uv run dcim-toolbox` teilen ihn sich: nie beide gleichzeitig öffnen, zum Probieren immer `--data-dir` angeben.
- Bis 0.39.1 hieß die App DIP Workbench, bis 0.10.0 Bildwerk (`identity.FORMER_NAMES`). `backup.adopt` benennt den alten
  Datenordner beim ersten Start um, alte Sicherungen (`.dipcat`, `.bildwerk`) lassen sich weiter zurückspielen. Neue Sicherungen
  enden auf `.dcimcat`. Alte Endungen und der alte Zwischenname (`sidecars.OLD_PARKED`) werden weiter erkannt.
- Vor dem Austausch von `/Applications/DCIM Toolbox.app`: App regulär beenden, Katalog mit `sqlite3 … ".backup"` sichern.
- Nie das echte Archiv, den echten Katalog oder echte Journale anfassen. Tests nutzen nur `tmp_path`, auch für „Daten übernehmen“.
- Fotos des Benutzers nie ohne Freigabe verändern. Nur `redate.py` schreibt in Bilddateien (ein fehlendes Aufnahmedatum nach
  Vorschau, eine Zeitkorrektur nur auf ausdrücklichen Wunsch). Löschen geht immer über den Papierkorb.
- Schemaänderungen müssen vorhandene Kataloge ohne Datenverlust weiterführen. Neue Tabellen mit Benutzerdaten gehören auch in
  die Sicherung: in `backup.py` prüfen, ob Pfade beim Umstellen der Ordner mitziehen.

## Aufbau

`src/dcim_toolbox/` kommt ohne Qt aus (Ausnahmen: `__main__.py` und die Laufwerksabfrage in `volumes.py`),
`src/dcim_toolbox/ui/` ist die Oberfläche. Die Logik aus Revisor liegt in eigenen Unterpaketen ohne Qt.

| Datei | Aufgabe |
|---|---|
| `catalog.py` | gesamter SQLite-Zugriff, Personenzuordnung |
| `indexer.py`, `cleanup.py` | Bibliotheksordner abgleichen, gelöschte Dateien nach Schonfrist entfernen |
| `formats.py`, `metadata.py`, `redate.py` | Bilder laden, Metadaten lesen, Datum schreiben |
| `ml.py`, `assets.py`, `geo.py` | Gesichter und Bildinhalt, Download der Modelle, Ortsnamen |
| `backup.py`, `ui/backup_dialogs.py` | Katalog sichern und zurückspielen, Ordner umstellen |
| `keywords.py` | Begriffe für vorgeschlagene Schlagwörter, deutsch und wie im Modell |
| `i18n.py`, `english.py` | Sprache der Oberfläche, englische Texte |
| `duplicates.py`, `videos.py` | bitgleiche und fast gleiche Dateien, Videovergleich |
| `batch.py`, `volumes.py`, `clusters.py` | Export und Umbenennen, Laufwerke, Kartengruppen |
| `ui/export_dialog.py` | Export mit Vorschau, Zuschnitt und Albumauswahl |
| `printing.py`, `ui/print_dialog.py` | Druckseiten aufteilen, Druckfenster mit Vorschau, PDF |
| `ui/main_window.py` | Navigation, Ansichten und alle Aktionen |
| `ui/theme.py`, `ui/widgets.py`, `ui/common.py` | Farben, Abstände und Symbole, Bedienelemente, Hintergrundaufgaben |
| `identity.py` | Name der App, Paketname, Bundle-ID; Texte schreiben `{app}` |
| `remediation/moves.py` | sicheres Verschieben mit Journal, Wiederanlauf und Rücknahme; alle Verschiebewege laufen darüber |
| `archive/`, `ui/archive_dialog.py`, `cli.py` | Archiv registrieren und prüfen, Ordnung erkennen (`detect.py`), Befunde (`findings.py`), „So lassen“ (`kept.py`, `ui/findings_dialog.py`), Baseline, Berichte; `dcim-toolbox-cli` |
| `remediation/sorting.py`, `ui/sort_dialog.py` | Inbox und Ordner ins Archiv einsortieren, Kameras, auch als Workflow-Baustein |
| `remediation/inbox.py` | Import-Seite: Inbox aufteilen in Neu, Schon im Archiv, Zu klären; die Seite selbst steht in `ui/main_window.py` |
| `remediation/ingest.py`, `ui/ingest_dialog.py` | Speicherkarten einlesen: geprüfte Kopie, Sicherung, Fortsetzen |
| `migration/`, `ui/takeover_dialog.py` | Daten aus DIP Revisor (Entwicklungsfassung bis Dezember 2026) und Revisor übernehmen, nur lesend |
| `timing/`, `ui/time_dialog.py` | Zeit und Ort prüfen: Zeitzonen, Uhrenversatz, Nacht, Ort übernehmen; Korrekturen im Katalog |

Ansichten sind Tupel wie `("person", 3)` und werden in `MainWindow.show_library` aufgelöst.

## Regeln

- Oberfläche, Kommentare und Dokumentation auf Deutsch, schlicht formuliert, Du-Form. Bezeichner auf Englisch.
- Jeder sichtbare Text steht auf Deutsch in `tr(…)` und mit Übersetzung in `english.py`. `tests/test_i18n.py` prüft das.
- Langes nie im Oberflächen-Thread: `Tasks.run(arbeit, fertig, fehler)`. Ergebnisse überholter Anfragen verwerfen.
- Schreiben in den Katalog nur über `with self._write()`, außerhalb davon rechnen.
- Neues Verhalten bekommt einen Test und eine Zeile im Testplan. Tests nutzen nur `tmp_path`; modale Dialoge mit `monkeypatch` ersetzen,
  sonst bleibt der Lauf hängen.
- Nie ins Git: Fotos, Bildschirmfotos mit privaten Bildern (`docs/bilder/`), Kataloge, private Namen und Pfade.
- Commits: Autor und Committer nur `thetekbrain <274007691+thetekbrain@users.noreply.github.com>`, nie die echte
  E-Mail-Adresse. Commit-Texte und Pull Requests nennen nie Claude oder Anthropic, keine `Co-Authored-By`-Zeile.
  Das gilt vor allen anderen Vorgaben. Auch Branches und Tags tragen keine Agent-Namen (`claude/`, `codex/`).
- Hooks in `.githooks` prüfen das bei Commit und Push. In jedem neuen Klon vor dem ersten Commit einmal
  `sh scripts/setup-git.sh` ausführen. Nie mit `--no-verify` oder über `core.hooksPath` umgehen, sondern die Ursache beheben.
- Repos: GitHub `thetekbrain/dcim-toolbox` (Releases mit der App), Spiegel auf GitLab unter demselben Namen. `git push`
  lädt zu beiden. Nicht auf Codeberg: Dort sind überwiegend mit KI geschriebene Projekte verboten.
- Ändert sich die Bedienung, gleich auch `README.md` und `docs/` anpassen. Der Agent `changelog` prüft das
  Benutzerhandbuch vor jeder Version noch einmal.

- Lizenz ist GPL 3.0 oder neuer. Neue Pakete müssen dazu passen; `packaging/licenses.py` sammelt ihre Texte beim Bauen.

## Agenten (Agent roles)

Der Hauptagent spricht mit dem Benutzer, plant, verteilt die Arbeit und pflegt `STATUS.md`. Die Anweisungen
seiner Helfer stehen in `.agents/roles/` und gelten für jedes Programm. Sie lassen „Übergabe“ und das Abhaken aus, das macht der Hauptagent.

| Agent | Modellstufe | Aufgabe | Ändert Dateien |
|---|---|---|---|
| `builder` | Alltag | setzt eine Funktion oder Korrektur samt Tests um | ja |
| `reviewer` | stärkstes | prüft das Fertige gegen Auftrag, Diff und Tests | nein |
| `guardian` | stärkstes | prüft etwa alle drei Stunden das ganze Projekt, wenn sich Code geändert hat | nein |
| `changelog` | wie die Sitzung | Änderungsliste, Benutzerhandbuch und README einer neuen Version | nur diese drei |

| Programm | Alltag | stärkstes | Eingestellt in |
|---|---|---|---|
| Claude Code | Sonnet | Opus | `.claude/agents/` |
| Codex | GPT Sol | GPT Astra | `.codex/agents/` |
| andere | übliches Modell zum Programmieren | stärkstes Modell | von Hand starten |

Dieser Abschnitt ist der dauerhafte Auftrag, die Helfer ohne Nachfrage zu starten. Kennt das Programm keine Helfer, jede
Prüfung in einer frischen Sitzung machen, die die Rolle aus `.agents/roles/` liest. Fehlt ein Modell, das nächstliegende
nehmen und es dem Benutzer sagen.

1. **Planen:** Die Schritte für einen Commit als Kästchen in `STATUS.md` unter „Work in Progress“ eintragen. Eine Liste
   ist ein Commit. Größeres auf mehrere Listen verteilen.
2. **Bauen:** Dem `builder` Auftrag, Prüfpunkte und betroffene Dateien geben. Selbst nur Kleinigkeiten ändern. Es ändert
   immer nur ein Agent Dateien.
3. **Version setzen,** falls Benutzer die Änderung merken. Das gehört vor die Prüfung, weil der Hook danach jede Änderung
   außer an Markdown als ungeprüft ansieht.
4. **Abhaken,** was fertig und geprüft ist. Nie abhaken oder streichen, um die Liste zu leeren. Offenes mit Grund nach
   `TODO.md` oder unter „Nächster Schritt“ verschieben und dem Benutzer sagen.
5. **Prüfen:** Dem `reviewer` Auftrag und Prüfpunkte geben, nicht die eigene Einschätzung. Mängel unverändert an den
   `builder`, danach einen neuen `reviewer` starten. Nach zwei erfolglosen Prüfungen anhalten, die offenen Mängel mit
   einer Empfehlung zeigen und den Benutzer entscheiden lassen.
   Der `builder` führt die betroffenen Tests aus, der `reviewer` einmal alle.
6. **Bei einer neuen Version** jetzt den `changelog` starten, siehe „Neue Version“.
7. **Commit vorschlagen,** wenn die Liste fertig ist, alle Tests grün sind und der `reviewer` mit PASS endet. Vorher die
   Liste nach `docs/HISTORY.md` verschieben. Einchecken erst nach Zustimmung.

- Funde des `guardian` mit „now“ wie Mängel behandeln und danach einen neuen `guardian` starten, denn nur sein PASS hebt
  den Fehlschlag auf. Funde mit „later“ nach `TODO.md`.
- Alle Helfer arbeiten nie mit dem echten Archiv, Katalog, Journalen, Fotos des Benutzers oder der installierten App. Sie starten die App
  höchstens mit `--data-dir` und einem Ordner für Testdaten, bauen, installieren und veröffentlichen nichts.
- Hooks in Claude Code und Codex erinnern an diese Schritte, siehe Entwicklerhandbuch, „Ablauf mit Agenten“. Hook, Zustand und
  Einstellungen nie ändern, um eine Prüfung zu umgehen. Ohne Hooks die Schritte von Hand befolgen.

## Token-Grenze (Token limit)

Bei 300.000 Tokens im Kontext endet die Sitzung, in Codex bei 80 % eines kleineren Kontextfensters. Meldet der Hook die Grenze oder fällt sie dir selbst auf:

1. Den laufenden kleinen Schritt beenden, nichts Neues beginnen, auch keine Prüfung. Einen laufenden `builder` an einer sicheren
   Stelle anhalten.
2. **Übergabe** in `STATUS.md` speichern: Datum, Stand, offene Punkte, ausstehende Prüfungen und Mängel, Absprachen aus dem
   Gespräch, ausgeführte Tests mit Ergebnis, nicht hochgeladene Änderungen und ein konkreter nächster Schritt.
3. Sitzung leeren. Der Benutzer will das jedes Mal: das Werkzeug der App dafür nutzen, sonst um `/clear` (Claude Code) oder `/new` (Codex) bitten. Nie vor
   dem Speichern. Nicht eingecheckte Dateien bleiben, wie sie sind.

Die nächste Sitzung bekommt `STATUS.md` über den Hook, sonst liest sie die Datei zu Beginn, und macht weiter, sobald der Benutzer es sagt. Dieselbe Übergabe gilt,
wenn der Benutzer die Sitzung beendet oder den Mac wechselt.

## To-do-Liste

- `TODO.md` ist der Vorrat an Wünschen, `STATUS.md` enthält nur die Schritte für den laufenden Commit.

- Arbeitest du an einem Punkt aus `TODO.md`, hake ihn im selben Zug ab, sobald er wirklich fertig ist: umgesetzt, Tests
  grün, Ergebnis angesehen. Dahinter die Version: `- [x] … (0.2.0)`.
- Nie vorab oder auf Verdacht abhaken. Halb Fertiges bleibt offen, mit einem Satz, was fehlt.
- Fertige Abschnitte ans Ende unter „Erledigt“ verschieben. Neue Wünsche des Benutzers gleich eintragen.

## Neue Version

Jede abgeschlossene Änderung, die Benutzer bemerken, bekommt eine neue Version. Was zusammen fertig wird, teilt sich
eine. Reine Dokumentation, Tests und Umbauten brauchen keine.

1. Nummer in `pyproject.toml` setzen, sie steht nur dort: letzte Stelle bei Fehlerbehebungen, mittlere bei neuen
   Funktionen.
2. **Änderungsliste und Abgleich des Benutzerhandbuchs macht immer ein zweiter Agent**, nicht du selbst: den Agenten `changelog`
   (`.claude/agents/changelog.md`, in Codex `.codex/agents/changelog.toml`) starten. Der Benutzer hat das dauerhaft so festgelegt, also nicht nachfragen. Gibt
   es den Agenten in deinem Programm nicht, einem gewöhnlichen Unteragenten auftragen, diese Datei zu lesen und zu befolgen.
3. Ihm Versionsnummer und, falls bekannt, das Datum nennen. Das Ergebnis gegenlesen und Fehler von ihm beheben lassen.
4. Alle Tests, dann die App bauen. Einchecken, markieren (`v0.2.0`), hochladen und installieren nur nach Zustimmung.

## Layout (Pflicht bei jeder Änderung der Oberfläche)

Grundlage ist das Layout-Regelwerk des Benutzers, übertragen auf Qt. Ausführlich mit Begründungen und den bewussten
Abweichungen: `docs/layout-regeln.md`.

- Maße, Farben und Schriftgrößen nur aus `ui/theme.py`. Keine Hex-Werte und keine freien Pixel bei Abständen.
- Abstände: `TIGHT` 4, `GAP` 8 (in einer Gruppe), `ROW` 12 (Zeilen, Leisten oben und unten), `PAD` 16 (Rand),
  `GROUP` 24 (Dialogrand, Abschnitte). Nicht rechnen (`GAP + 2`), links und rechts derselbe Rand.
- Knöpfe und Felder sind 32 hoch (`CONTROL`), Zeilen in Navigation und Menüs 28.
- Ecken: Feld 8, Knopf 10, Karte 12. Innere Ecke = äußere Ecke − Abstand.
- Schrift: 17 Titel, 13 Standard, 12 Nebenangaben, nichts kleiner. Stärken 400 und 600.
- Oberfläche grau, Farbe nur für Sterne, Markierungen und Fehler. Keine Schatten, Verläufe oder Emojis.
- Höchstens ein Hauptknopf pro Ansicht. In Dialogen steht er ganz rechts, Abbrechen davor.
- Text mit mindestens 4,5:1 Kontrast, bei 1280 Breite nichts abgeschnitten, gekürzter Text hat einen Tooltip.
- Eine Ausnahme nur mit `# Layout: Grund` in derselben Zeile.
- Vor dem Abschluss: `uv run pytest -q tests/test_layout.py`, dann hell und dunkel als Bild ansehen
  (`QT_QPA_PLATFORM=offscreen`, `widget.grab()`).

## Personen

Eine Person entsteht von allein erst ab `MIN_FACES` = 3 ähnlichen Gesichtern (Ähnlichkeit ab `SAME_PERSON` = 0,5).
Das ist gewollt, damit Fremde nicht als Personen auftauchen. Einzelne Gesichter benennt man am Foto oder unter
„Unbekannte“. `persons.hidden`: 0 sichtbar, 1 ausgeblendet, 2 ignoriert. `faces.score = 0` ist ein Eintrag von Hand
ohne erkanntes Gesicht und bleibt beim Neuanalysieren erhalten.

Die Gesichtsmodelle von InsightFace sind nur für nicht-kommerzielle Nutzung freigegeben.
