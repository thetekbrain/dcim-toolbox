# Abgleich mit DIP Workbench und Revisor

Beide alten Projekte werden weiterentwickelt (PLAN.md, E10). Hier steht, bis wohin ihre Änderungen übernommen sind.
Vor jeder Phase die neuen Commits durchgehen und die Tabelle nachführen.

| Projekt | Ordner | Übernommen bis | Datum |
|---|---|---|---|
| DIP Workbench | `../dip-workbench` | `767bf1d` (0.38.1: Videos im Filmstreifen mit Wiedergabe-Abzeichen) | 21.12.2026 |
| Revisor | `../revisor` | `00842c2` (Doku: alte Testkopien gelöscht), noch keine Logik übertragen | 21.12.2026 |

Neue Commits anzeigen:

```bash
git -C ../dip-workbench log --oneline 767bf1d..HEAD
git -C ../revisor log --oneline 00842c2..HEAD
```

## So wird übernommen

- **DIP Workbench:** gleiche Technik, Änderungen meist direkt übertragbar. Beim Übernehmen `dip_workbench` durch
  `dip_revisor` ersetzen und den Namen der App in Texten als `{app}` schreiben (`identity.py`).
- **Revisor:** nur übertragen, wenn die betroffene Logik schon nach Python übertragen ist. Sonst beim Übertragen der
  jeweiligen Phase mitnehmen. Maßstab sind die Revisor-Tests, nicht der TypeScript-Code Zeile für Zeile.
- Teile, die die neue App grundlegend ersetzt (etwa `organize.run` in Phase 2), nicht mehr übernehmen, sondern notieren.

## Unterschiede zu DIP Workbench 0.38.1

- Paket `dip_revisor`, Programm `dip-revisor`, Umgebungsvariablen `DIP_REVISOR_LANG` usw.
- Name der App nur in `src/dip_revisor/identity.py`. `i18n.tr` setzt `{app}` ein, `english.py` ebenso.
  `packaging/quelltexte.txt` und `packaging/licenses.py` füllen `{app}` beim Bauen.
- Eigene Daten- und Katalogordner („DIP Revisor“). `backup.adopt` (Übernahme des Bildwerk-Ordners) wird beim Start
  nicht aufgerufen.
- `README.md` und `CHANGELOG.md` neu. Die alten liegen unter `docs/dip-0.38.1/`. Benutzerhandbuch, Entwicklerhandbuch,
  Testplan und Layoutregeln nennen noch DIP Workbench.

- Phase 2: `organize.run` und das Verschieben in `batch.transfer` laufen über `remediation/moves.py`, mit Pflichtangabe
  `journal_dir`. Änderungen an diesen Stellen in DIP Workbench nicht mehr übernehmen, sondern hier nachziehen.
  `backup.adopt` wird nicht aufgerufen.

- Phase 3: aus Revisor übertragen nach `archive/`: `persistence/src/live-archive.ts` (registry), `scanner/src/scan.ts`
  (scan), `rules/src/registry.ts` (rules, nur Ordner- und Namensmuster), `audit/src/indexed.ts`,
  `persistence/src/store.ts` und `reports.ts` (checks, store), `reporting/src/report.ts` und `render.ts` (report),
  CLI-Teile aus `apps/cli/src/index.ts` und `report.ts` (cli.py). Änderungen dort in Revisor hier nachziehen.

- Phase 4: aus Revisor übertragen nach `remediation/sorting.py`: `core/src/plan.ts`, `organize.ts`, `cameras.ts`,
  `direct.ts` (Einsortieren ohne Sitzung), `media/src/sidecar.ts` (Endungen der Begleitdateien). Geändert gegenüber DIP
  Workbench: `sidecars.py` (mehr Endungen), `remediation/moves.py` (Schritt `rmdir`), `workflows.py` und `catalog.py`
  (Baustein `archive`). Änderungen an diesen Stellen in DIP Workbench hier von Hand nachziehen.
- Phase 5: aus Revisor übertragen nach `timing/`: `media/src/time-check.ts` (hints), `remediation/src/time-zone.ts`
  und `clock-fix.ts` (zones, Korrekturvorschläge), `media/src/gps.ts` (GPS-Zeit in `metadata.py`). Geändert gegenüber
  DIP Workbench: `metadata.py` (Abstand, GPS-Zeit, UTC bei Videos), `geo.py` (Zeitzone am Ort), `redate.py`
  (`correct`), `catalog.py` (Tabelle `retimed`), `ui/organize_dialog.py` (korrigierte Zeiten).
- Phase 6: neu, nicht aus Revisor (das kein Einlesen hat), nach dem DIP-TODO „Speicherkarten einlesen“. Geändert
  gegenüber DIP Workbench: `catalog.py` (Tabelle `imports`), `ui/main_window.py` (Menü und Knopf in der
  Statusleiste). Den TODO-Punkt in DIP Workbench nicht doppelt umsetzen, ohne hier abzugleichen.
- Phase 7: Übernahme der Daten nach E7. Liest aus DIP Workbench `catalog.db` und `settings.ini` (Schlüssel
  `catalog_folder`), aus Revisor `~/.revisor/settings.json`, `cameras.json`, `index.sqlite` (Tabellen `archives`,
  `live_archive`) und `locations.sqlite` (Tabelle `overrides`, Schlüssel wie `locationKey` in
  `packages/remediation/src/annotations.ts`). Ändern sich diese Formate in den alten Apps, `migration/` nachziehen.
  Geändert gegenüber DIP Workbench: `ui/main_window.py` (Menü), `ui/backup_dialogs.py` (Fenstertitel wählbar).

## Offene Übernahmen

Keine. Stand 21.12.2026: keine neuen Commits in DIP Workbench (`767bf1d`) und Revisor (`00842c2`).
