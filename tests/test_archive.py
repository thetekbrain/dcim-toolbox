"""Archiv registrieren und prüfen (Phase 3). Nur Testordner in tmp_path; das Laufwerk wird vorgetäuscht."""

import csv
import io
import json
import os
import re
import shutil

import pytest

from dip_workbench import cli
from dip_workbench.archive import checks, detect, registry, report, rules, store
from dip_workbench.catalog import Catalog
from dip_workbench.workflows import Step


def write(path, content="foto"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content)
    return path


@pytest.fixture
def disk(tmp_path):
    """Ein vorgetäuschtes APFS-Laufwerk, eingehängt bei tmp_path."""
    state = {"uuid": "UUID-1", "filesystem": "apfs", "writable": True}

    def probe(root):
        return registry.Volume("/dev/disk9s1", state["filesystem"], str(tmp_path), state["uuid"], state["writable"])
    probe.state = state
    return probe


@pytest.fixture
def catalog(tmp_path):
    db = Catalog(tmp_path / "Daten" / "catalog.db") if (tmp_path / "Daten").mkdir() is None else None
    yield db
    db.close()


def registered(catalog, root, disk, profile="dip", pattern=rules.DEFAULT, apart=()):
    status, volume, inode = registry.identify(str(root), list(apart), disk)
    assert status.ok, status.problems()
    return store.register(catalog, status.root, volume, inode, profile, pattern)


def test_registration_recognises_the_same_folder_only(tmp_path, disk):
    root = tmp_path / "Archiv"
    root.mkdir()
    status, volume, inode = registry.identify(str(root), [str(tmp_path / "Daten")], disk)
    assert status.ok and volume == "UUID-1"

    def check(apart=()):
        return {c.name: c.ok for c in registry.evaluate(str(root), volume, inode, list(apart), disk).checks}
    assert all(check().values())
    disk.state["uuid"] = "UUID-2"  # andere Platte mit gleichem Ordnernamen
    assert not check()["Identität"]
    disk.state.update(uuid="UUID-1", filesystem="exfat")
    assert not check()["Dateisystem"]
    disk.state.update(filesystem="apfs", writable=False)
    assert not check()["Schreibrecht"]
    disk.state["writable"] = True
    assert not check([str(root / "Katalog")])["Abgrenzung"]
    root.rename(tmp_path / "alt")
    root.mkdir()  # gleicher Pfad, anderer Ordner
    assert not check()["Identität"]
    root.rmdir()
    status = registry.evaluate(str(root), volume, inode, [], disk)
    assert not status.ok and "angeschlossen" in status.problems()
    os.symlink(tmp_path / "alt", tmp_path / "Verknüpfung")
    with pytest.raises(ValueError):
        registry.identify(str(tmp_path / "Verknüpfung"), [], disk)


@pytest.mark.parametrize("path, reason", [
    ("2024/2024-05-01/a.jpg", ""),
    ("Captures/2024/2024-05-01/a.MOV", ""),
    ("2024/2023-05-01/a.jpg", "inconsistent"),
    ("2024/2024-02-30/a.jpg", "invalid_date"),
    ("2024/2024-05-01x/a.jpg", "pattern_mismatch"),
    ("2024/2024-05-01/Auswahl/a.jpg", "pattern_mismatch"),
    ("a.jpg", "too_shallow"),
    ("2024/a.xmp", "outside_scope"),
    ("2024/LIESMICH", "outside_scope"),
])
def test_dip_profile_checks_folders_against_the_organize_pattern(path, reason):
    (rule,) = rules.for_profile("dip")
    result = rule.evaluate(path)
    assert result.reason == reason and result.status == (
        rules.PASSED if not reason else rules.NOT_APPLICABLE if reason == "outside_scope" else rules.FAILED)


def test_profiles_follow_their_own_pattern():
    (english,) = rules.for_profile("dip", "{camera}/{year}/{month}")
    assert english.evaluate("Nikon/2024/05/a.jpg").status == rules.PASSED
    assert english.evaluate("Nikon/2024/13/a.jpg").reason == "invalid_date"
    folders, names = rules.for_profile("revisor")
    assert folders.evaluate("Captures/Nikon/2024/05/01/x.jpg").status == rules.PASSED
    assert folders.evaluate("X/Nikon/2024/2024-05-01/x.jpg").reason == "pattern_mismatch"
    assert names.evaluate("a/2024-05-01-120000.jpg").status == rules.PASSED
    assert names.evaluate("a/2024-05-01-120000-01.raf").status == rules.PASSED
    assert names.evaluate("a/2024-05-01-120000-00.jpg").reason == "pattern_mismatch"
    assert names.evaluate("a/2024-05-01-250000.jpg").reason == "invalid_time"
    assert names.evaluate("a/2024-13-01-120000.jpg").reason == "invalid_date"
    assert names.evaluate("a/DSC_0001.JPG").reason == "pattern_mismatch"
    with pytest.raises(ValueError):
        rules.for_profile("dip", "../x")


def test_a_check_reads_only_and_records_findings(tmp_path, catalog, disk):
    root = tmp_path / "Archiv"
    write(root / "2024" / "2024-05-01" / "a.jpg")
    write(root / "2024" / "2024-05-01" / "a.xmp")
    write(root / "2024" / "falsch" / "b.jpg")
    write(root / ".DS_Store")
    (root / "leer").mkdir()
    os.symlink(root / "2024", root / "Verknüpfung")
    before = {p: p.stat().st_mtime_ns for p in root.rglob("*") if not p.is_symlink()}
    archive = registered(catalog, root, disk)
    run_id = checks.run(catalog, archive.id, [], probe=disk)
    assert before == {p: p.stat().st_mtime_ns for p in root.rglob("*") if not p.is_symlink()}
    summary = store.run(catalog, run_id).summary
    assert (summary["files"], summary["evaluated"], summary["findings"], summary["excluded"]) == (3, 2, 1, 1)
    assert summary["empty_folders"] == ["leer"] and summary["links"] == ["Verknüpfung"]
    result = report.build(catalog, run_id)
    assert [(f.path, f.reason, f.change) for f in result.findings] == [("2024/falsch/b.jpg", "pattern_mismatch",
                                                                         "current")]
    assert result.comparison is None and result.problems


def test_a_check_refuses_an_archive_that_is_not_ready(tmp_path, catalog, disk):
    root = tmp_path / "Archiv"
    root.mkdir()
    archive = registered(catalog, root, disk)
    disk.state["uuid"] = "fremd"
    with pytest.raises(checks.ArchiveError, match="Identität"):
        checks.run(catalog, archive.id, [], probe=disk)
    assert store.runs(catalog, archive.id) == []


def test_baseline_reveals_moved_changed_missing_and_silently_altered_files(tmp_path, catalog, disk):
    root = tmp_path / "Archiv"
    day = root / "2024" / "2024-05-01"
    for name in "abcde":
        write(day / f"{name}.jpg", name * 10)
    write(root / "2024" / "falsch" / "f.jpg", "f")
    write(root / "2024" / "falsch" / "g.jpg", "gg")
    archive = registered(catalog, root, disk)
    plain = checks.run(catalog, archive.id, [], probe=disk)
    with pytest.raises(ValueError):
        store.confirm(catalog, plain)  # ohne Prüfsummen keine Baseline
    first = checks.run(catalog, archive.id, [], hashes=True, probe=disk)
    store.confirm(catalog, first)
    assert report.build(catalog, first).comparison.confirmed is False  # vor sich selbst: voriger Lauf

    (day / "a.jpg").rename(day.parent / "2024-05-02" / "a.jpg") if (day.parent / "2024-05-02").mkdir() is None else 0
    stat = (day / "b.jpg").stat()
    (day / "b.jpg").write_text("x" * 10)  # gleiche Größe, Zeit zurückgesetzt: Fehler des Laufwerks
    os.utime(day / "b.jpg", ns=(stat.st_atime_ns, stat.st_mtime_ns))
    (day / "c.jpg").write_text("anders und länger")
    (day / "d.jpg").unlink()
    write(day / "neu.jpg", "neu")
    (root / "2024" / "falsch" / "f.jpg").rename(day / "f.jpg")  # Befund behoben
    write(root / "2024" / "auch falsch" / "h.jpg", "hhhh")

    second = checks.run(catalog, archive.id, [], hashes=True, probe=disk)
    result = report.build(catalog, second)
    c = result.comparison
    assert c.confirmed and c.run == first and c.comparable
    files = c.files
    assert files.moved == [("2024/2024-05-01/a.jpg", "2024/2024-05-02/a.jpg"),
                           ("2024/falsch/f.jpg", "2024/2024-05-01/f.jpg")]
    assert files.silent == ["2024/2024-05-01/b.jpg"] and files.modified == ["2024/2024-05-01/c.jpg"]
    assert files.missing == ["2024/2024-05-01/d.jpg"] and files.added == ["2024/2024-05-01/neu.jpg", "2024/auch falsch/h.jpg"]
    assert {(f.path, f.change) for f in result.findings} == {("2024/auch falsch/h.jpg", "new"),
                                                             ("2024/falsch/g.jpg", "ongoing")}
    assert [(f.path, f.change) for f in result.closed] == [("2024/falsch/f.jpg", "moved")]
    assert c.new == 1 and any("Sicherung" in tip for tip in result.recommendations)
    assert report.build(catalog, second, compare="none").comparison is None
    assert report.build(catalog, second, compare=plain).comparison.files.silent is None  # ohne Prüfsummen


def test_a_file_that_changes_while_hashing_does_not_count(tmp_path):
    path = write(tmp_path / "a.jpg")
    info = path.stat()
    assert len(checks.sha256(str(path), info.st_size, info.st_mtime_ns)) == 64
    with pytest.raises(checks.FileChanged):
        checks.sha256(str(path), info.st_size, info.st_mtime_ns + 1)


def test_old_runs_are_pruned_but_the_baseline_stays(tmp_path, catalog, disk, monkeypatch):
    root = tmp_path / "Archiv"
    write(root / "2024" / "2024-05-01" / "a.jpg")
    archive = registered(catalog, root, disk)
    monkeypatch.setattr(store, "KEEP", 2)
    first = checks.run(catalog, archive.id, [], hashes=True, probe=disk)
    store.confirm(catalog, first)
    later = [checks.run(catalog, archive.id, [], probe=disk) for _ in range(3)]
    assert {r.id for r in store.runs(catalog, archive.id)} == {first, *later[1:]}
    assert store.entries(catalog, later[0]) == {}


def test_reports_render_in_every_format(tmp_path, catalog, disk):
    root = tmp_path / "Archiv"
    for n in range(5):
        write(root / "falsch" / f"{n}|x.jpg")
    archive = registered(catalog, root, disk)
    result = report.build(catalog, checks.run(catalog, archive.id, [], probe=disk))
    for kind in report.FORMATS:
        assert report.render(result, kind)
    assert "… und 3 weitere" in report.render(result, "text", limit=2)
    assert "<td>falsch/0|x.jpg</td>" in report.render(result, "html")
    assert "falsch/0\\|x.jpg" in report.render(result, "markdown")
    assert len(list(csv.reader(io.StringIO(report.render(result, "csv"))))) == 6
    assert len(json.loads(report.render(result, "json"))["findings"]) == 5


def test_command_line_registers_checks_and_reports(tmp_path, monkeypatch, capsys, disk):
    data = tmp_path / "Daten"
    data.mkdir()
    Catalog(data / "catalog.db").close()
    root = tmp_path / "Archiv"
    write(root / "2024" / "2024-05-01" / "a.jpg")
    monkeypatch.setattr(registry, "system_probe", disk)
    base = ["--data-dir", str(data)]
    assert cli.main([*base, "archive", "register", str(root)]) == cli.OK
    assert cli.main([*base, "archive", "status"]) == cli.OK
    assert cli.main([*base, "check", "--hash"]) == cli.OK
    run_id = re.search(r"^Lauf\s+(\w+)$", capsys.readouterr().out, re.M)[1]
    assert cli.main([*base, "baseline", "confirm", run_id]) == cli.OK
    write(root / "falsch" / "b.jpg")
    assert cli.main([*base, "check"]) == cli.FINDINGS
    assert cli.main([*base, "archive", "register", str(root), "--pattern", "{jahr}/{monat}"]) == cli.OK
    assert cli.main([*base, "archive", "register", str(root)]) == cli.OK  # ohne Angabe bleibt das Muster
    capsys.readouterr()
    assert cli.main([*base, "archive", "list"]) == cli.OK and "{jahr}/{monat}" in capsys.readouterr().out
    assert cli.main([*base, "archive", "names", "on"]) == cli.OK
    capsys.readouterr()
    assert cli.main([*base, "report"]) == cli.FINDINGS and "Abweichender Name" in capsys.readouterr().out
    out = tmp_path / "bericht.md"
    assert cli.main([*base, "report", "--format", "markdown", "--output", str(out)]) == cli.FINDINGS
    assert "falsch/b.jpg" in out.read_text()
    assert cli.main([*base, "report", "--output", str(out)]) == cli.FAILED  # nie überschreiben
    assert cli.main(["--data-dir", str(tmp_path / "leer"), "history"]) == cli.FAILED
    assert not (tmp_path / "leer" / "catalog.db").exists()


def test_archive_dialog_registers_checks_confirms_and_saves(tmp_path, app, catalog, disk, monkeypatch):
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication, QFileDialog
    from dip_workbench.ui.archive_dialog import ArchiveDialog
    from dip_workbench.ui.common import Tasks

    def settle():
        for _ in range(3):  # Lauf, dann Bericht im Hintergrund
            tasks.pool.waitForDone()
            QApplication.processEvents()

    root = tmp_path / "Archiv"
    write(root / "2024" / "2024-05-01" / "a.jpg")
    write(root / "falsch" / "b.jpg")
    tasks = Tasks()
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    dialog = ArchiveDialog(catalog, settings, tasks, [str(tmp_path / "Daten")], probe=disk)
    assert not dialog._run.isEnabled() and "Noch kein Archiv" in dialog._state.text()
    dialog.register(str(root), "dip")
    settle()
    assert dialog._current().root == str(root) and dialog._run.isEnabled()
    dialog._check(True)
    settle()
    assert dialog._runs.count() == 1 and "falsch/b.jpg" in dialog._view.toPlainText()
    assert dialog._confirm.isEnabled()
    dialog._confirm_run()
    settle()
    assert "Baseline" in dialog._runs.item(0).text() and not dialog._confirm.isEnabled()
    target = tmp_path / "bericht"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: (str(target), "Tabelle (*.csv)"))
    dialog._save_report()
    assert "falsch/b.jpg" in (tmp_path / "bericht.csv").read_text()
    dialog.register(str(tmp_path / "fehlt"), "dip")
    settle()
    assert dialog._error.isVisibleTo(dialog) and dialog._archives.count() == 1
    for theme in ("light", "dark"):
        dialog.show()
        QApplication.processEvents()
        assert not dialog.grab().isNull()
    dialog.close()
    tasks.shutdown()

def test_registering_again_keeps_the_order_and_numbers_are_not_reused(tmp_path, catalog, disk):
    root = tmp_path / "Archiv"
    root.mkdir()
    first = registered(catalog, root, disk, pattern="{jahr}/{monat}")
    again = store.register(catalog, first.root, first.volume, first.inode)
    assert (again.id, again.profile, again.pattern) == (first.id, "dip", "{jahr}/{monat}")
    changed = store.change(catalog, first.id, "dip", "{jahr}")
    assert changed.pattern == "{jahr}" and store.archives(catalog) == [changed]
    write(root / "2024" / "a.jpg")
    checks.run(catalog, first.id, [], probe=disk)
    catalog.save_workflow(None, "Einsortieren", (Step("archive", first.id),))
    store.forget(catalog, first.id)
    assert not store.archives(catalog) and not catalog._all("SELECT 1 FROM check_files")
    assert (root / "2024" / "a.jpg").exists()
    other = tmp_path / "Anderes"
    other.mkdir()
    assert registered(catalog, other, disk).id > first.id  # der Workflow zeigt nie auf ein fremdes Archiv


def test_find_returns_the_innermost_archive(tmp_path, catalog, disk):
    outer, inner = tmp_path / "Archiv", tmp_path / "Archiv" / "Innen"
    inner.mkdir(parents=True)
    a, b = registered(catalog, outer, disk), registered(catalog, inner, disk)
    assert store.find(catalog, str(outer / "2024")) == a and store.find(catalog, str(inner)) == b
    assert store.find(catalog, str(tmp_path / "Archiv 2")) is None


def test_archive_dialog_changes_the_order_and_removes(tmp_path, app, catalog, disk, monkeypatch):
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox
    from dip_workbench.ui import archive_dialog
    from dip_workbench.ui.common import Tasks

    def settle():
        for _ in range(3):
            tasks.pool.waitForDone()
            QApplication.processEvents()

    root = tmp_path / "Archiv"
    write(root / "2024" / "05" / "a.jpg")
    tasks = Tasks()
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    dialog = archive_dialog.ArchiveDialog(catalog, settings, tasks, [str(tmp_path / "Daten")], probe=disk)
    assert not dialog._order.isEnabled() and not dialog._remove.isEnabled()
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *a, **k: str(root))
    seen = []

    def answer(pattern):
        def run(order):
            seen.append(order.order())
            if pattern:
                order._pattern.setText(pattern)
            return 1
        monkeypatch.setattr(archive_dialog.OrderDialog, "exec", run)

    answer("{jahr}/{monat}")
    dialog._choose()
    settle()
    assert dialog._current().pattern == "{jahr}/{monat}" and seen[-1] == ("dip", rules.DEFAULT)
    answer("")  # noch einmal registrieren: das bisherige Muster steht schon da und bleibt
    dialog._choose()
    settle()
    assert seen[-1] == ("dip", "{jahr}/{monat}") and dialog._current().pattern == "{jahr}/{monat}"
    answer("{jahr}")
    monkeypatch.setattr(archive_dialog.OrderDialog, "sorting", lambda self: ("Neu", "Sortiert"))
    dialog._change_order()
    assert store.sorting(catalog, dialog._current().id) == ("Neu", "Sortiert")
    assert dialog._current().pattern == "{jahr}" and dialog._archives.count() == 1

    pressed = []
    monkeypatch.setattr(QMessageBox, "exec", lambda self: 0)
    monkeypatch.setattr(QMessageBox, "clickedButton", lambda self: next(
        b for b in self.buttons() if b.text() == pressed[-1]))
    pressed.append("Abbrechen")
    dialog._forget()
    settle()
    assert store.archives(catalog)
    pressed.append("Entfernen")
    dialog._forget()
    settle()
    assert not store.archives(catalog) and (root / "2024" / "05" / "a.jpg").exists()
    assert dialog._archives.count() == 0 and not dialog._remove.isEnabled()
    dialog.close()
    tasks.shutdown()


def test_order_dialog_shows_an_example_and_refuses_bad_patterns(app):
    from dip_workbench.ui.archive_dialog import OrderDialog
    dialog = OrderDialog("/Archiv", "dip", "{jahr}/{monat}")
    assert "2024/05/" in dialog._example.text() and dialog._template.currentText() == "Jahr / Monat"
    for wrong in ("", "../{jahr}", "{quatsch}"):
        dialog._pattern.setText(wrong)
        assert not dialog._ok.isEnabled() and dialog._error.text(), wrong
    dialog._pattern.setText("{jahr}")
    dialog._target.setText("Sortiert")
    assert dialog._example.text() == "Beispiel: Sortiert/2024/DSCF0001.jpg" and dialog.sorting() == ("Inbox", "Sortiert")
    for wrong in ("", "Sortiert/../x"):
        dialog._inbox.setText(wrong)
        assert not dialog._ok.isEnabled() and dialog._error.text(), wrong
    dialog._inbox.setText("_import")
    dialog._profile.setCurrentIndex(1)
    assert dialog._ok.isEnabled() and not dialog._pattern.isEnabled() and dialog.order()[0] == "revisor"


def test_organizing_follows_the_archive(tmp_path, app, catalog, disk, monkeypatch):
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication, QFileDialog
    from test_core import photo
    from dip_workbench.ui.common import Tasks
    from dip_workbench.ui.organize_dialog import OrganizeDialog

    def settle():
        for _ in range(3):
            tasks.pool.waitForDone()
            QApplication.processEvents()

    root = tmp_path / "Archiv"
    (root / "falsch").mkdir(parents=True)
    path = str(photo(root / "falsch" / "a.jpg"))
    entry = registered(catalog, root, disk, pattern="{jahr}/{monat}")
    tasks = Tasks()
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    settings.setValue("organize/root", str(tmp_path / "Woanders"))
    dialog = OrganizeDialog([path], [], tasks, settings, root=str(root / "falsch"), catalog=catalog)
    settle()
    assert dialog._root.text() == str(root) and dialog._pattern.text() == "{jahr}/{monat}"
    assert "deinem Archiv" in dialog._note_archive.text()
    dialog._pattern.setText("{jahr}")
    assert "Achtung" in dialog._note_archive.text()
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *a, **k: str(tmp_path / "Woanders"))
    dialog._choose_root()  # außerhalb gilt wieder das eigene Muster
    assert dialog._pattern.text() == rules.DEFAULT and not dialog._note_archive.isVisibleTo(dialog)
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *a, **k: str(root))
    dialog._choose_root()
    assert dialog._pattern.text() == "{jahr}/{monat}"
    dialog.accept()  # das Muster des Archivs wird nicht zur Vorgabe für alles andere
    assert settings.value("organize/pattern") is None
    assert settings.value("organize/root") == str(tmp_path / "Woanders")

    store.change(catalog, entry.id, "revisor", "{jahr}/{monat}")
    dialog = OrganizeDialog([path], [], tasks, settings, catalog=catalog)
    settle()
    assert "Profil Revisor" in dialog._note_archive.text() and not dialog._ok.isEnabled() and not dialog.moves
    tasks.shutdown()


@pytest.mark.parametrize("paths, expected", [
    (("2023/11/a.jpg", "2024/05/b.jpg", "2024/06/c.mov"), ("dip", "{jahr}/{monat}")),
    (("2024/2024-05-17/a.jpg", "2024/2024-05-18/b.raf"), ("dip", rules.DEFAULT)),
    (("2024/05/17/a.jpg",), ("dip", "{jahr}/{monat}/{tag}")),
    (("2024-05-17/a.jpg",), ("dip", "{datum}")),
    (("2024/a.jpg", "2023/b.jpg"), ("dip", "{jahr}")),
    (("Fuji/2024/05/17/2024-05-17-143000.jpg",), ("revisor", rules.REVISOR_FOLDERS)),
    (("Urlaub/a.jpg", "Hochzeit/b.jpg", "2024/05/c.jpg"), ("dip", "")),
    (("Reise/2024/05/a.jpg",), ("dip", "")),  # Einsortieren beginnt am Ordner selbst und risse das auseinander
    (("2024/05/notizen.txt", ".versteckt/2024/05/a.jpg"), ("dip", "")),
])
def test_order_is_detected(tmp_path, paths, expected):
    for path in paths:
        write(tmp_path / "A" / path)
    found = detect.suggest(str(tmp_path / "A"))
    assert (found.profile, found.pattern) == expected and found.inbox == "Inbox"


def test_detection_finds_the_inbox_and_tolerates_strays(tmp_path):
    for number in range(9):
        write(tmp_path / "2024" / "05" / f"{number}.jpg")
        write(tmp_path / "_import" / "Kamera" / f"{number}.jpg")  # die Inbox zählt nicht mit
        write(tmp_path / "_import" / "Handy" / f"{number}.jpg")
    write(tmp_path / "2024" / "Feier" / "x.jpg")
    found = detect.suggest(str(tmp_path))
    assert (found.pattern, found.inbox, found.files) == ("{jahr}/{monat}", "_import", 10) and found.share == 0.9
    assert detect.suggest(str(tmp_path), lambda: True) is None
    with pytest.raises(OSError):
        detect.suggest(str(tmp_path / "fehlt"))


def test_large_folders_are_sampled_across_all_top_folders(tmp_path, monkeypatch):
    for number in range(50):  # ein alter Ordner mit vielen Unterordnern verdrängt die übrigen nicht
        write(tmp_path / "1990" / f"Film {number:02}" / "a.jpg")
    for year in range(2000, 2010):
        write(tmp_path / str(year) / "05" / "a.jpg")
    monkeypatch.setattr(detect, "FOLDERS", 22)
    assert detect.suggest(str(tmp_path)).pattern == "{jahr}/{monat}"


def test_detected_order_does_not_overwrite_manual_changes(tmp_path, app):
    from PySide6.QtWidgets import QApplication
    from dip_workbench.ui.archive_dialog import AddDialog
    from dip_workbench.ui.common import Tasks
    write(tmp_path / "2024" / "05" / "a.jpg")
    write(tmp_path / "import" / "b.jpg")
    tasks = Tasks()

    def run(change=lambda dialog: None):
        dialog = AddDialog(str(tmp_path), rules.DEFAULT)
        dialog.detect(tasks)
        change(dialog)
        for _ in range(3):
            tasks.pool.waitForDone()
            QApplication.processEvents()
        return dialog

    found = run()
    assert found.order() == ("dip", "{jahr}/{monat}") and found.sorting() == ("import", "") and "100" in found._found.text()
    manual = run(lambda dialog: (dialog._pattern.setText("{jahr}"), dialog._pattern.textEdited.emit("")))
    assert manual.order() == ("dip", "{jahr}") and manual.sorting() == ("import", "")
    inbox = run(lambda dialog: (dialog._inbox.setText("Neu"), dialog._inbox.textEdited.emit("")))
    assert inbox.order() == ("dip", "{jahr}/{monat}") and inbox.sorting() == ("Neu", "")
    closed = run(lambda dialog: dialog.reject())
    assert closed.order() == ("dip", rules.DEFAULT)
    manual._pattern.setText("")  # ohne gültige Ordnung geht es weiterhin nur in die Bibliothek
    assert not manual._ok.isEnabled() and manual._only.isEnabled()
    tasks.shutdown()


@pytest.mark.parametrize("name, fits", [
    ("2024-05-17-143000.jpg", True), ("2024-05-17-143000_IMG_0332.jpg", True), ("2024-05-17-143000-01.jpg", True),
    ("2024-05-17-143000a.jpg", True), ("2024-05-17-143000b_IMG 1.JPG", True), ("IMG_0332.jpg", False),
    ("2024-05-17 14.30.00.jpg", False), ("20240517_143000.jpg", False), ("2024-05-17-143000IMG.jpg", False),
    ("2024-02-30-143000.jpg", False), ("2024-05-17-246000.jpg", False), ("2024-05-17.jpg", False)])
def test_free_names_allow_counter_and_original_name(name, fits):
    assert (rules.free_name_rule().evaluate("2024/05/" + name).status == rules.PASSED) == fits


@pytest.mark.parametrize("name, expected", [
    ("2024-05-17-143000.jpg", "2024-05-17"), ("2024.05.17 14.30.jpg", "2024-05-17"), ("IMG_20240517_143000.jpg", "2024-05-17"),
    ("20240517143000.jpg", "2024-05-17"), ("20240517.jpg", None), ("1995-06-0014.heic", None), ("DSC_2024.jpg", None),
    ("2024-13-17-143000.jpg", None), ("99992024-05-17.jpg", None), ("3024-05-17-143000.jpg", None)])
def test_dates_are_read_from_many_kinds_of_names(name, expected):
    found = rules.date_in_name(name)
    assert (found and found.isoformat()) == expected


def test_all_kinds_of_findings_come_from_the_stored_run(tmp_path, catalog, disk):
    root = tmp_path / "Archiv"
    may = root / "2024" / "05"
    write(may / "2024-05-17-143000.jpg", "eins")
    write(may / "2024-05-17-143000a.jpg", "eins")  # gleicher Inhalt: der Name ohne Zähler ist der Bezug
    write(root / "Inbox" / "a.jpg", "eins")
    write(root / "Inbox" / "x" / "b.jpg", "neu")
    write(root / "Inbox" / "x" / "c.jpg", "neu")  # nur in der Inbox doppelt
    write(root / "2024" / "06" / "2024-03-14-115115.jpg", "März")
    write(root / "2024" / "06" / "IMG_1.jpg", "ohne Datum")
    write(root / "Reise" / "2024-03-14-115115.jpg", "woanders")
    write(may / "leer.jpg", "")
    write(may / "2024-05-17-150000.jpg", "")  # leere Dateien sind keine Dubletten
    write(may / "a.xmp", "gleich")
    write(may / "b.xmp", "gleich")  # Begleitdateien auch nicht
    archive = registered(catalog, root, disk, pattern="{jahr}/{monat}")
    plain = checks.run(catalog, archive.id, [], probe=disk)
    hashed = checks.run(catalog, archive.id, [], hashes=True, probe=disk)
    shutil.rmtree(root)  # ab hier zählt nur noch der gespeicherte Lauf

    def found(run):
        return {(f.path, f.rule, f.reason, f.detail) for f in report.build(catalog, run).findings}

    folder = {("Reise/2024-03-14-115115.jpg", "folder", "too_shallow", "")}
    day = {("2024/06/2024-03-14-115115.jpg", "date", "other_date", "2024-03-14")}
    first = "2024/05/2024-05-17-143000.jpg"
    double = {("2024/05/2024-05-17-143000a.jpg", "duplicate", "identical", first),
              ("Inbox/a.jpg", "duplicate", "in_archive", first),
              ("Inbox/x/c.jpg", "duplicate", "identical", "Inbox/x/b.jpg")}
    assert found(plain) == folder | day
    assert found(hashed) == folder | day | double
    store.check_names(catalog, archive.id, True)  # gilt sofort, auch für vorhandene Läufe
    names = {("2024/05/leer.jpg", "name", "pattern_mismatch", ""), ("2024/06/IMG_1.jpg", "name", "pattern_mismatch", "")}
    assert found(hashed) == folder | day | double | names

    result = report.build(catalog, hashed)
    assert result.summary["by_rule"] == {"duplicate": 3, "folder": 1, "date": 1, "name": 2}
    assert result.summary["findings"] == 7 and result.summary["affected"] == 7
    assert result.summary["evaluated"] == 7 and result.summary["passed"] == 2
    # Der vorige Lauf hatte keine Prüfsummen: Dubletten sind dann nicht „neu“
    assert {f.change for f in result.findings if f.rule == "duplicate"} == {"current"}
    assert {f.change for f in result.findings if f.rule != "duplicate"} == {"ongoing"}
    assert result.comparison.new == 0 and not result.closed
    text = report.render(result, "text")
    for title in ("Befunde nach Art", "Dubletten", "Falscher Ordner", "Datum passt nicht zum Ordner", "Abweichender Name"):
        assert title in text
    assert f"Inbox/a.jpg  {first}  Schon im Archiv" in text
    rows = list(csv.reader(io.StringIO(report.render(result, "csv"))))
    assert ["finding", "current", "Inbox/a.jpg", "duplicate", "in_archive", first] in rows


def test_duplicates_without_checksums_do_not_count_as_resolved(tmp_path, catalog, disk):
    root = tmp_path / "Archiv"
    for name in ("a.jpg", "b.jpg"):
        write(root / "2024" / "05" / name)
    archive = registered(catalog, root, disk, pattern="{jahr}/{monat}")
    first = checks.run(catalog, archive.id, [], hashes=True, probe=disk)
    result = report.build(catalog, checks.run(catalog, archive.id, [], probe=disk), compare=first)
    assert not result.findings and not result.closed and result.comparison.findings_before == 0
    (root / "2024" / "05" / "b.jpg").unlink()
    result = report.build(catalog, checks.run(catalog, archive.id, [], hashes=True, probe=disk), compare=first)
    assert [(c.path, c.rule, c.change) for c in result.closed] == [("2024/05/b.jpg", "duplicate", "gone")]


def test_a_run_keeps_the_inbox_it_was_checked_with(tmp_path, catalog, disk):
    root = tmp_path / "Archiv"
    write(root / "Inbox" / "a.jpg")
    write(root / "Neu" / "b.jpg", "b")
    archive = registered(catalog, root, disk, pattern="{jahr}/{monat}")
    run = checks.run(catalog, archive.id, [], probe=disk)
    before = report.build(catalog, run)
    store.set_sorting(catalog, archive.id, "Neu", "")
    after = report.build(catalog, run)
    assert before.findings == after.findings and before.summary == after.summary
    assert after.summary["passed"] == 0 and [f.path for f in after.findings] == ["Neu/b.jpg"]
    again = report.build(catalog, checks.run(catalog, archive.id, [], probe=disk))
    assert [f.path for f in again.findings] == ["Inbox/a.jpg"]


def test_name_check_is_an_option_of_the_archive(tmp_path, app, catalog, disk, monkeypatch):
    from dip_workbench.ui import archive_dialog
    root = tmp_path / "Archiv"
    root.mkdir()
    entry = registered(catalog, root, disk, pattern="{jahr}/{monat}")
    assert not store.names_checked(catalog, entry.id)
    monkeypatch.setattr(archive_dialog.OrderDialog, "exec", lambda self: self._names.setChecked(True) or 1)
    assert archive_dialog.configure(catalog, entry, None) and store.names_checked(catalog, entry.id)
    assert not archive_dialog.configure(catalog, entry, None)  # nichts geändert
    dialog = archive_dialog.OrderDialog(str(root), "revisor", "{jahr}")
    assert not dialog._names.isEnabled() and dialog._names.isChecked()  # dort gehört die Namensprüfung immer dazu
    dialog._profile.setCurrentIndex(dialog._profile.findData("dip"))
    assert dialog._names.isEnabled() and not dialog._names.isChecked() and not dialog.names()
    dialog._names.setChecked(True)
    assert dialog.names() and "2024-05-17-143000_DSCF0001.jpg" in dialog._example.text()
    store.forget(catalog, entry.id)
    assert not catalog._all("SELECT 1 FROM archive_names")
