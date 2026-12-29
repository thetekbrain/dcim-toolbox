"""Prüfbericht mit Vergleich (aus Revisor, `report.ts` und `render.ts`), ausgegeben als Text, Markdown, HTML, CSV oder JSON.

Verglichen wird mit der bestätigten Baseline, sonst mit dem vorigen Lauf. Fehlt eine Datei an einem Ort und taucht
eine gleiche an einem anderen auf (gleiche Prüfsumme, ohne Prüfsummen gleiche Größe, Zeit und gleicher Name), gilt sie
als verschoben. Gleiche Größe und Zeit bei anderer Prüfsumme heißt: Der Inhalt hat sich ohne Spur verändert.
"""

from __future__ import annotations

import csv
import html
import io
import json
import os
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, field
from datetime import datetime

from ..catalog import Catalog
from ..i18n import tr, when
from . import findings as found, kept as exceptions, rules as profile_rules, store

FOLDERS = 15  # so viele Ordner nennt die Übersicht
FORMATS = ("text", "markdown", "html", "csv", "json")
SUFFIX = {"text": ".txt", "markdown": ".md", "html": ".html", "csv": ".csv", "json": ".json"}


@dataclass
class Finding:
    path: str
    rule: str
    reason: str
    change: str  # "current" ohne Vergleich, sonst "new" oder "ongoing"
    detail: str = ""  # Dublette: die gleiche Datei; Datum: das Datum im Namen
    size: int = 0


@dataclass
class Closed:
    path: str
    rule: str
    reason: str
    change: str  # "resolved", "moved" oder "gone"


@dataclass
class Files:
    added: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    moved: list[tuple[str, str]] = field(default_factory=list)
    modified: list[str] = field(default_factory=list)  # Größe oder Zeit anders
    silent: list[str] | None = None  # gleiche Größe und Zeit, anderer Inhalt; None ohne Prüfsummen auf beiden Seiten


@dataclass
class Comparison:
    run: str
    started: float
    confirmed: bool
    comparable: bool  # gleiche Regeln: Befunde lassen sich vergleichen
    files: Files
    new: int = 0
    resolved: int = 0
    findings_before: int = 0


@dataclass
class KeptEntry:
    """Datei oder Ordner, den du so lässt."""
    path: str
    files: int  # so viele Dateien wären dort sonst ein Befund


@dataclass
class Report:
    run: str
    root: str
    profile: str
    rules: list[str]
    started: float
    finished: float
    complete: bool
    hashed: bool
    summary: dict
    comparison: Comparison | None
    findings: list[Finding]
    closed: list[Closed]
    recommendations: list[str]
    kept: list[KeptEntry] = field(default_factory=list)

    @property
    def problems(self) -> bool:
        """Gibt es etwas zu tun? Für den Rückgabewert der CLI."""
        files = self.comparison.files if self.comparison else None
        return bool(self.findings or (files and (files.missing or files.modified or files.silent)))


def _moves(missing: list[str], added: list[str], old: dict[str, store.Entry], new: dict[str, store.Entry],
           ) -> list[tuple[str, str]]:
    def key(entry: store.Entry, hashed: bool):
        return entry.sha256 if hashed else (entry.size, entry.mtime_ns, os.path.basename(entry.path))
    hashed = all(old[p].sha256 for p in missing) and all(new[p].sha256 for p in added)
    targets: dict[object, list[str]] = defaultdict(list)
    for path in added:
        targets[key(new[path], hashed)].append(path)
    pairs = []
    for path in missing:
        found = targets.get(key(old[path], hashed))
        if found:
            pairs.append((path, found.pop(0)))
    return pairs


def _compare_files(old: dict[str, store.Entry], new: dict[str, store.Entry]) -> Files:
    added = sorted(new.keys() - old.keys())
    missing = sorted(old.keys() - new.keys())
    moved = _moves(missing, added, old, new)
    gone = {a for a, _ in moved}
    arrived = {b for _, b in moved}
    both = sorted(old.keys() & new.keys())
    modified = [p for p in both if (old[p].size, old[p].mtime_ns) != (new[p].size, new[p].mtime_ns)]
    hashed = all(e.sha256 for e in old.values()) and all(e.sha256 for e in new.values())
    changed = set(modified)
    silent = [p for p in both if p not in changed and old[p].sha256 != new[p].sha256] if hashed else None
    return Files([p for p in added if p not in arrived], [p for p in missing if p not in gone], moved, modified,
                 silent)


def build(catalog: Catalog, run_id: str | None = None, compare: str | None = None, archive_id: int | None = None,
          ) -> Report:
    """Bericht zu einem Lauf, ohne Angabe zum jüngsten des Archivs. `compare`: Lauf, „none“ oder None für die
    Baseline, sonst den vorigen Lauf."""
    if run_id is None:
        if archive_id is None:
            raise ValueError("archive_id")
        latest = store.runs(catalog, archive_id)
        if not latest:
            raise KeyError(tr("Für dieses Archiv gibt es noch keinen Prüflauf."))
        run_id = latest[0].id
    checked = store.run(catalog, run_id)
    archive = store.archive(catalog, checked.archive)
    current = store.entries(catalog, run_id)
    base = store.baseline(catalog, checked.archive)
    reference = None
    if compare != "none":
        if compare:
            reference = store.run(catalog, compare)
            if reference.archive != checked.archive:
                raise ValueError(tr("Der Vergleichslauf gehört zu einem anderen Archiv."))
        elif base and base[0] != run_id and store.run(catalog, base[0]).started < checked.started:
            reference = store.run(catalog, base[0])
        else:
            reference = next((r for r in store.runs(catalog, checked.archive) if r.started < checked.started), None)
    names = store.names_checked(catalog, archive.id)
    now_inbox = store.sorting(catalog, archive.id)[0]
    inbox = checked.summary.get("inbox", now_inbox)  # ältere Läufe haben sie nicht vermerkt
    kept = exceptions.load(catalog, archive.id)
    everything = found.find(checked, current, inbox, names, kept)
    findings = [Finding(f.path, f.rule, f.reason, "current", f.detail, current[f.path].size)
                for f in everything if not f.kept]
    closed: list[Closed] = []
    comparison = None
    if reference:
        before = store.entries(catalog, reference.id)
        files = _compare_files(before, current)
        comparable = reference.rules == checked.rules
        # Dubletten lassen sich nur vergleichen, wenn beide Läufe Prüfsummen haben
        known = [f for f in found.find(reference, before, reference.summary.get("inbox", now_inbox), names, kept)
                 if not f.kept and (f.rule != "duplicate" or checked.hashed)]
        comparison = Comparison(reference.id, reference.started, bool(base and base[0] == reference.id), comparable,
                                files, findings_before=len(known))
        if comparable:
            earlier = {(f.path, f.rule) for f in known}
            for finding in findings:
                if finding.rule == "duplicate" and not reference.hashed:
                    continue
                finding.change = "ongoing" if (finding.path, finding.rule) in earlier else "new"
            now = {(f.path, f.rule) for f in findings}
            moved = dict(files.moved)
            for f in known:
                if (f.path, f.rule) not in now:
                    change = "resolved" if f.path in current else "moved" if f.path in moved else "gone"
                    closed.append(Closed(f.path, f.rule, f.reason, change))
            comparison.new = sum(f.change == "new" for f in findings)
            comparison.resolved = sum(c.change == "resolved" for c in closed)
    affected = {f.path for f in findings}
    spared = {f.path: f.kept for f in everything if f.kept}
    outside = {path for path in affected | spared.keys() if not path.startswith(inbox + "/")}
    counts = Counter(spared.values())
    summary = {**checked.summary, "findings": len(findings), "affected": len(affected),
               "passed": max(0, checked.summary["evaluated"] - len(outside)), "kept": len(spared),
               "by_rule": {rule: sum(f.rule == rule for f in findings) for rule in found.KINDS}}
    report = Report(run_id, archive.root, checked.profile, checked.rules, checked.started, checked.finished,
                    checked.complete, checked.hashed, summary, comparison, findings, closed, [],
                    [KeptEntry(path, counts[path]) for path in kept.paths])
    report.recommendations = _recommend(report)
    return report


def _recommend(report: Report) -> list[str]:
    tips = []
    files = report.comparison.files if report.comparison else None
    if files and files.silent:
        tips.append(tr("Dateien mit verändertem Inhalt bei gleicher Größe und Zeit aus einer Sicherung "
                       "wiederherstellen: Das deutet auf einen Fehler des Laufwerks."))
    if files and files.missing:
        tips.append(tr("Fehlende Dateien mit Verschiebungen und Sicherungen abgleichen."))
    if files and files.modified:
        tips.append(tr("Geänderte Dateien anhand einer vertrauenswürdigen Kopie prüfen."))
    if not report.complete:
        tips.append(tr("Der Lauf ist unvollständig: unlesbare Ordner und Dateien prüfen, dann erneut prüfen."))
    kinds = {f.rule for f in report.findings}
    if "duplicate" in kinds:
        tips.append(tr("Dubletten ansehen: Sie haben denselben Inhalt wie eine andere Datei. Gelöscht wird nichts von "
                       "allein."))
    if "folder" in kinds:
        tips.append(tr("Abweichende Dateien mit „Ins Archiv einsortieren“ an ihren Platz bringen, vorher die Vorschau "
                       "ansehen."))
    if report.complete and report.hashed and not (report.comparison and report.comparison.confirmed):
        tips.append(tr("Diesen Lauf als Baseline bestätigen, wenn der Bestand so stimmt."))
    return tips


# --- Ausgabe ---------------------------------------------------------------------------------------------------------

def _change(key: str) -> str:
    return {"current": tr("Aktuell"), "new": tr("Neu"), "ongoing": tr("Weiterhin offen"), "resolved": tr("Behoben"),
            "moved": tr("Verschoben"), "gone": tr("Datei fehlt")}.get(key, key)


def _kind(rule: str) -> str:
    return {"duplicate": tr("Dubletten"), "folder": tr("Falscher Ordner"), "date": tr("Datum passt nicht zum Ordner"),
            "name": tr("Abweichender Name")}[rule]


def _profile(key: str) -> str:
    return {"dip": tr("DIP-Standard"), "revisor": tr("Revisor")}.get(key, key)


def _size(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1000:
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1000
    return f"{n:.1f} TB"


def _moment(seconds: float) -> str:
    return when(datetime.fromtimestamp(seconds))


@dataclass
class _Table:
    title: str
    columns: list[str]
    rows: list[list[str]]
    more: int = 0  # weggelassene Zeilen


def _tables(r: Report, limit: int | None) -> list[_Table]:
    s = r.summary
    yes, no = tr("ja"), tr("nein")
    items: list[_Table] = []

    def add(title: str, columns: list[str], rows: list[list[str]]) -> None:
        if rows:
            shown = rows if limit is None else rows[:limit]
            items.append(_Table(title, columns, shown, len(rows) - len(shown)))

    add(tr("Prüflauf"), [tr("Merkmal"), tr("Wert")], [
        [tr("Archiv"), r.root], [tr("Profil"), _profile(r.profile)], [tr("Regeln"), ", ".join(r.rules)],
        [tr("Lauf"), r.run], [tr("Beginn"), _moment(r.started)], [tr("Ende"), _moment(r.finished)],
        [tr("Vollständig"), yes if r.complete else no], [tr("Mit Prüfsummen"), yes if r.hashed else no],
        [tr("Dateien"), str(s["files"])], [tr("Größe"), _size(s["bytes"])], [tr("Ordner"), str(s["folders"])],
        [tr("Leere Ordner"), str(len(s["empty_folders"]))], [tr("Geprüft"), str(s["evaluated"])],
        [tr("Ohne Befund"), str(s["passed"])], [tr("Betroffene Dateien"), str(s["affected"])],
        [tr("Befunde"), str(s["findings"])], *([[tr("So gelassene Dateien"), str(s["kept"])]] if r.kept else []),
        [tr("Verknüpfungen (nicht gelesen)"), str(len(s["links"]))],
        [tr("Unlesbar"), str(len(s["scan_errors"]) + len(s["hash_errors"]))]])
    c = r.comparison
    kinds = [(kind, [f for f in r.findings if f.rule == kind]) for kind in found.KINDS]
    add(tr("Befunde nach Art"), [tr("Art"), tr("Dateien"), tr("Größe")],
        [[_kind(kind), str(len(rows)), _size(sum(f.size for f in rows))] for kind, rows in kinds if rows])
    folders = Counter((os.path.dirname(f.path), f.rule) for f in r.findings)
    add(tr("Ordner mit den meisten Befunden"), [tr("Ordner"), tr("Art"), tr("Dateien")],
        [[folder or "/", _kind(kind), str(n)] for (folder, kind), n in
         sorted(folders.items(), key=lambda item: (-item[1], item[0]))[:FOLDERS]])
    add(tr("So gelassen"), [tr("Datei oder Ordner"), tr("Dateien, die sonst Befunde wären")],
        [[k.path, str(k.files)] for k in r.kept])
    if c:
        files = c.files
        add(tr("Vergleich"), [tr("Merkmal"), tr("Wert")], [
            [tr("Bestätigte Baseline") if c.confirmed else tr("Voriger Lauf"), c.run],
            [tr("Beginn"), _moment(c.started)], [tr("Befunde zuvor"), str(c.findings_before)],
            [tr("Neue Befunde"), str(c.new) if c.comparable else tr("andere Regeln, nicht vergleichbar")],
            [tr("Behobene Befunde"), str(c.resolved) if c.comparable else "–"],
            [tr("Neue Dateien"), str(len(files.added))], [tr("Fehlende Dateien"), str(len(files.missing))],
            [tr("Verschobene Dateien"), str(len(files.moved))], [tr("Geänderte Dateien"), str(len(files.modified))],
            [tr("Inhalt ohne Spur verändert"), "–" if files.silent is None else str(len(files.silent))]])
    add(tr("Empfehlungen"), [tr("Empfehlung")], [[t] for t in r.recommendations])
    if c:
        add(tr("Inhalt ohne Spur verändert"), [tr("Datei")], [[p] for p in c.files.silent or []])
        add(tr("Fehlende Dateien"), [tr("Datei")], [[p] for p in c.files.missing])
        add(tr("Geänderte Dateien"), [tr("Datei")], [[p] for p in c.files.modified])
    for kind in found.KINDS:
        rows = [f for f in r.findings if f.rule == kind]
        extra = {"duplicate": tr("Gleich wie"), "date": tr("Datum im Namen")}.get(kind)
        add(_kind(kind), [tr("Datei"), *([extra] if extra else []), tr("Grund"), tr("Stand")],
            [[f.path, *([f.detail] if extra else []), profile_rules.reason_label(f.reason), _change(f.change)]
             for f in rows])
    if c:
        add(tr("Verschobene Dateien"), [tr("Vorher"), tr("Jetzt")], [[a, b] for a, b in c.files.moved])
        add(tr("Neue Dateien"), [tr("Datei")], [[p] for p in c.files.added])
    add(tr("Erledigte Befunde"), [tr("Datei"), tr("Art"), tr("Grund"), tr("Stand")],
        [[f.path, _kind(f.rule), profile_rules.reason_label(f.reason), _change(f.change)] for f in r.closed])
    add(tr("Unlesbar"), [tr("Pfad"), tr("Fehler")], [[p, e] for p, e in s["scan_errors"] + s["hash_errors"]])
    add(tr("Leere Ordner"), [tr("Ordner")], [[p] for p in s["empty_folders"]])
    return items


def _more(table: _Table) -> str:
    return tr("… und {count} weitere", count=table.more)


def render(report: Report, kind: str, limit: int | None = None) -> str:
    """Bericht als Text. `limit` kürzt lange Listen (für die Anzeige); CSV und JSON sind immer vollständig."""
    if kind == "json":
        return json.dumps(asdict(report), ensure_ascii=False, indent=2)
    if kind == "csv":
        out = io.StringIO()
        writer = csv.writer(out)
        writer.writerow(["kind", "change", "path", "rule", "reason", "target"])
        for f in report.findings:
            writer.writerow(["finding", f.change, f.path, f.rule, f.reason, f.detail])
        for f in report.closed:
            writer.writerow(["finding", f.change, f.path, f.rule, f.reason, ""])
        writer.writerows(["kept", "", k.path, "", "", ""] for k in report.kept)
        if report.comparison:
            files = report.comparison.files
            for kind_, paths in (("added", files.added), ("missing", files.missing), ("modified", files.modified),
                                 ("silent", files.silent or [])):
                writer.writerows(["file", kind_, p, "", "", ""] for p in paths)
            writer.writerows(["file", "moved", a, "", "", b] for a, b in files.moved)
        return out.getvalue()
    tables = _tables(report, limit)
    title = tr("Prüfbericht {app}")
    if kind == "text":
        lines = [title, ""]
        for table in tables:
            lines += [table.title, "-" * len(table.title)]
            if table.columns == [tr("Merkmal"), tr("Wert")]:
                width = max(len(row[0]) for row in table.rows)
                lines += [f"{row[0]:<{width}}  {row[1]}" for row in table.rows]
            else:
                lines += ["  ".join(row) for row in table.rows]
            if table.more:
                lines.append(_more(table))
            lines.append("")
        return "\n".join(lines)
    if kind == "markdown":
        def cell(text: str) -> str:
            return text.replace("|", "\\|").replace("\n", " ")
        lines = [f"# {title}", ""]
        for table in tables:
            lines += [f"## {table.title}", "", "| " + " | ".join(table.columns) + " |",
                      "|" + "---|" * len(table.columns)]
            lines += ["| " + " | ".join(cell(c) for c in row) + " |" for row in table.rows]
            if table.more:
                lines += ["", _more(table)]
            lines.append("")
        return "\n".join(lines)
    if kind == "html":
        e = html.escape
        parts = [f"<!DOCTYPE html><html><head><meta charset='utf-8'><title>{e(title)}</title>"
                 "<style>body{font-family:-apple-system,sans-serif;font-size:13px;margin:24px}"
                 "table{border-collapse:collapse;margin-bottom:16px}"
                 "th,td{text-align:left;padding:4px 8px;border-bottom:1px solid #ccc}</style></head><body>",  # Layout: Berichtsdatei, nicht Qt
                 f"<h1>{e(title)}</h1>"]
        for table in tables:
            parts.append(f"<h2>{e(table.title)}</h2><table><tr>"
                         + "".join(f"<th>{e(c)}</th>" for c in table.columns) + "</tr>")
            parts += ["<tr>" + "".join(f"<td>{e(c)}</td>" for c in row) + "</tr>" for row in table.rows]
            parts.append("</table>")
            if table.more:
                parts.append(f"<p>{e(_more(table))}</p>")
        parts.append("</body></html>")
        return "".join(parts)
    raise ValueError(kind)
