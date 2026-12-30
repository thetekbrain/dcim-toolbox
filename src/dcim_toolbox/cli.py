"""Kleine Kommandozeile für Prüfen, Berichte und Integrität (PLAN.md, E9). Einsortieren gibt es nur in der App.

Liest das Archiv nur. Rückgabe: 0 ohne Befund, 1 mit Befunden oder Abweichungen, 2 bei einem Fehler oder einem
unvollständigen Lauf.
"""

from __future__ import annotations

import argparse
import os
import sys
from datetime import datetime
from pathlib import Path

from .identity import APP_NAME, DIST_NAME, FORMER_NAMES

OK, FINDINGS, FAILED = 0, 1, 2


def default_data_dir() -> Path:
    """Datenordner wie in der App. Vor deren erstem Start unter dem neuen Namen gilt noch der frühere."""
    folder = _app_data()
    if (folder / "settings.ini").exists():
        return folder
    return next((old for name in FORMER_NAMES if ((old := folder.with_name(name)) / "settings.ini").exists()), folder)


def _app_data() -> Path:
    """Wie QStandardPaths.AppDataLocation in der App, aber ohne Qt."""
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / APP_NAME
    if sys.platform == "win32":
        return Path(os.environ.get("APPDATA", Path.home())) / APP_NAME
    return Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share")) / APP_NAME


def catalog_dir(data_dir: Path, development: bool) -> Path:
    """Katalogordner wie beim Start der App: aus den Einstellungen, mit --data-dir der Datenordner selbst."""
    from . import catalog_folder
    if stored := catalog_folder.stored(data_dir / "settings.ini"):
        return stored
    return data_dir if development else catalog_folder.default_folder()


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog=f"{DIST_NAME}-cli", description=f"{APP_NAME}: Archiv prüfen")
    parser.add_argument("--data-dir", type=Path, help="Datenordner wie beim Start der App mit --data-dir")
    parser.add_argument("--archive", help="Ordner oder Nummer des Archivs, wenn mehrere registriert sind")
    commands = parser.add_subparsers(dest="command", required=True)
    archive = commands.add_parser("archive", help="Archive registrieren und anzeigen")
    actions = archive.add_subparsers(dest="action", required=True)
    register = actions.add_parser("register", help="Ordner als Archiv registrieren")
    register.add_argument("path")
    register.add_argument("--profile", choices=("dip", "revisor"),
                          help="neu: dip; bei einem registrierten Archiv bleibt sonst das bisherige")
    register.add_argument("--pattern", help="Ordnermuster für das Profil dip, sonst das bisherige oder voreingestellte")
    actions.add_parser("list", help="registrierte Archive")
    actions.add_parser("status", help="prüft, ob das Archiv bereit ist")
    names = actions.add_parser("names", help="Dateinamen im Bericht prüfen (Profil dip)")
    names.add_argument("state", choices=("on", "off"))
    for action, text in (("keep", "Datei oder Ordner so lassen: kein Befund, wird nicht einsortiert"),
                         ("unkeep", "wieder prüfen und einsortieren")):
        actions.add_parser(action, help=text).add_argument("path", help="ganzer Pfad oder relativ zum Archiv")
    actions.add_parser("kept", help="was so bleiben soll")
    check = commands.add_parser("check", help="Prüflauf")
    check.add_argument("--hash", action="store_true", help="SHA-256 jeder Datei bilden (dauert)")
    commands.add_parser("history", help="Prüfläufe, der jüngste zuerst")
    report = commands.add_parser("report", help="Bericht zum jüngsten oder einem bestimmten Lauf")
    report.add_argument("--run")
    report.add_argument("--compare", help="Vergleichslauf oder none; sonst Baseline oder voriger Lauf")
    report.add_argument("--format", choices=("text", "markdown", "html", "csv", "json"), default="text")
    report.add_argument("--output", type=Path, help="in diese Datei schreiben, nie über eine vorhandene")
    baseline = commands.add_parser("baseline", help="Baseline bestätigen")
    baseline.add_argument("confirm", choices=("confirm",))
    baseline.add_argument("run")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    from .catalog import Catalog
    from .archive import checks, kept, registry, report, store, rules
    from .i18n import tr, when
    data_dir = args.data_dir or default_data_dir()
    folder = catalog_dir(data_dir, args.data_dir is not None)
    path = folder / "catalog.db"
    if not path.is_file():  # keinen leeren Katalog anlegen
        print(tr("Kein Katalog unter {path}. Starte die App einmal oder gib --data-dir an.", path=str(path)),
              file=sys.stderr)
        return FAILED
    keep_apart = [str(data_dir), str(folder)]
    catalog = Catalog(path)
    try:
        def chosen() -> store.Archive:
            known = store.archives(catalog)
            if args.archive:
                match = [a for a in known if args.archive in (str(a.id), a.root, os.path.realpath(args.archive))]
                if not match:
                    raise KeyError(tr("Unbekanntes Archiv"))
                return match[0]
            if len(known) != 1:
                raise KeyError(tr("Kein Archiv registriert.") if not known else
                               tr("Mehrere Archive registriert: bitte --archive angeben."))
            return known[0]

        if args.command == "archive" and args.action == "register":
            status, volume, inode = registry.identify(os.path.abspath(args.path), keep_apart)
            if not status.ok:
                print(tr("Archiv nicht registriert: {problems}", problems=status.problems()), file=sys.stderr)
                return FAILED
            rules.for_profile(args.profile or "dip", args.pattern or "")  # Muster vorab prüfen
            entry = store.register(catalog, status.root, volume, inode, args.profile, args.pattern)
            print(tr("Registriert: {root} (Nummer {id})", root=entry.root, id=entry.id))
            return OK
        if args.command == "archive" and args.action == "list":
            for entry in store.archives(catalog):
                print(f"{entry.id}\t{entry.root}\t{entry.profile}\t{entry.pattern}")
            return OK
        if args.command == "archive" and args.action == "status":
            entry = chosen()
            status = registry.evaluate(entry.root, entry.volume, entry.inode, keep_apart)
            for item in status.checks:
                print(f"{'ok' if item.ok else '--'}  {item.name}: {item.detail}")
            return OK if status.ok else FAILED
        if args.command == "archive" and args.action == "names":
            entry = chosen()
            if entry.profile == "revisor":
                raise ValueError(tr("Beim Profil Revisor werden Dateinamen immer geprüft."))
            store.check_names(catalog, entry.id, args.state == "on")
            print(tr("Dateinamen werden geprüft") if args.state == "on" else tr("Dateinamen werden nicht geprüft"))
            return OK
        if args.command == "archive" and args.action in ("keep", "unkeep", "kept"):
            entry = chosen()
            if args.action == "kept":
                print("\n".join(kept.load(catalog, entry.id).paths))
                return OK
            wanted = args.path
            if os.path.isabs(wanted):
                wanted = os.path.relpath(os.path.realpath(wanted), entry.root)
            wanted = os.path.normpath(wanted)
            if args.action == "unkeep":
                if wanted not in kept.load(catalog, entry.id).paths:
                    raise KeyError(tr("Nicht unter „So lassen“: {path}", path=wanted))
                kept.release(catalog, entry.id, [wanted])
                print(tr("Wird wieder geprüft: {path}", path=wanted))
                return OK
            if not wanted.startswith("..") and not os.path.lexists(os.path.join(entry.root, wanted)):
                raise KeyError(tr("Im Archiv nicht gefunden: {path}", path=wanted))
            kept.keep(catalog, entry.id, [wanted])
            print(tr("Bleibt so: {path}", path=wanted))
            return OK
        if args.command == "check":
            entry = chosen()

            def progress(phase: str, done: int, total: int) -> None:
                if phase == "hash" and done % 500 == 0:
                    print(tr("Prüfsummen: {done} von {total}", done=done, total=total), file=sys.stderr)
            run_id = checks.run(catalog, entry.id, keep_apart, args.hash, progress)
            result = report.build(catalog, run_id)
            print(report.render(result, "text", limit=50))
            return OK if result.complete and not result.problems else FAILED if not result.complete else FINDINGS
        if args.command == "history":
            entry = chosen()
            base = store.baseline(catalog, entry.id)
            for item in store.runs(catalog, entry.id):
                marks = ("B" if base and base[0] == item.id else " ") + ("#" if item.hashed else " ")
                print(f"{item.id}  {marks}  {when(datetime.fromtimestamp(item.started))}  "
                      f"{item.summary['files']}")
            return OK
        if args.command == "report":
            entry = chosen() if not args.run else None
            result = report.build(catalog, args.run, args.compare, entry.id if entry else None)
            text = report.render(result, args.format)
            if args.output:
                with open(args.output, "x", encoding="utf-8") as out:
                    out.write(text)
            else:
                print(text)
            return OK if result.complete and not result.problems else FAILED if not result.complete else FINDINGS
        if args.command == "baseline":
            store.confirm(catalog, args.run)
            print(tr("Baseline bestätigt: {run}", run=args.run))
            return OK
    except (checks.ArchiveError, KeyError, ValueError, OSError) as error:
        print(error.args[0] if isinstance(error, KeyError) and error.args else str(error), file=sys.stderr)
        return FAILED
    finally:
        catalog.close()
    return FAILED


if __name__ == "__main__":
    sys.exit(main())
