# DIP Revisor (Arbeitstitel)

Fotoverwaltung für den Mac: Fotos und Videos ansehen, ordnen, verschlagworten, exportieren und drucken wie mit
DIP Workbench, dazu das sichere Einsortieren und Prüfen eines Archivs wie mit Revisor. Alles läuft lokal.

Stand: Phase 8 von 8 begonnen, noch ohne Version. Auf Basis von DIP Workbench 0.38.1 mit eigenem Namen und eigenen Datenordnern, dazu aus Revisor:
sicheres Verschieben mit Journal und Rücknahme (Phase 2) und das Prüfen eines Archivs mit Baseline und Berichten
(Phase 3, **Bearbeiten → Archiv prüfen …** und `uv run dip-revisor-cli`) und das Einsortieren der Inbox ins Archiv
(Phase 4, **Bearbeiten → Ins Archiv einsortieren …** und als Workflow-Baustein), dazu das Prüfen und Korrigieren von
Aufnahmezeit und Ort (Phase 5, **Bearbeiten → Zeit und Ort prüfen …**) und das Einlesen von Speicherkarten mit
Prüfsumme und Sicherung (Phase 6, **Datei → Speicherkarte einlesen …**). Daten aus DIP Workbench und Revisor
übernimmst du mit **Datei → Daten übernehmen …** (Phase 7). Der Rest folgt, siehe [PLAN.md](PLAN.md).

## Starten

```bash
uv sync
uv run dip-revisor --data-dir "$HOME/Library/Application Support/DIP Revisor Dev"
```

Ohne `--data-dir` legt die App ihre Daten unter `~/Library/Application Support/DIP Revisor` und den Katalog unter
`~/Pictures/DIP Revisor` an. Die Daten einer installierten DIP Workbench bleiben unberührt.

## Weiteres

- Plan und Entscheidungen: [PLAN.md](PLAN.md)
- Abgleich mit DIP Workbench und Revisor: [docs/abgleich.md](docs/abgleich.md)
- Benutzerhandbuch (noch unter dem Namen DIP Workbench): [docs/benutzerhandbuch.md](docs/benutzerhandbuch.md)
- README und Änderungsliste von DIP Workbench 0.38.1: [docs/dip-0.38.1/](docs/dip-0.38.1/)

## Lizenz

GPL 3.0 oder neuer, siehe [LICENSE](LICENSE).
