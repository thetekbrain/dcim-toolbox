"""„So lassen“: Ausnahmen gelten beim Prüfen, Einsortieren, Organisieren und in Workflows. Nur Testordner in tmp_path."""

import os
import time

import pytest
from PySide6.QtCore import QSettings

from dip_workbench import cli, workflows
from dip_workbench.archive import checks, kept, report, store
from dip_workbench.remediation import sorting
from dip_workbench.workflows import Step
from test_archive import catalog, disk, registered, write  # noqa: F401
from test_core import photo


def settle(app, condition, seconds=10):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        app.processEvents()
        if condition():
            return
        time.sleep(0.01)
    raise AssertionError("Zeit abgelaufen")


@pytest.fixture
def entry(tmp_path, catalog, disk):  # noqa: F811
    root = tmp_path / "Archiv"
    root.mkdir()
    return registered(catalog, root, disk, pattern="{jahr}/{monat}")


def shot(path, taken="2024:05:17 14:30:00", color="red"):
    path.parent.mkdir(parents=True, exist_ok=True)
    return photo(path, color, taken=taken)


def test_entries_cover_folders_shots_and_other_spellings():
    entries = kept.Kept(["2025/10/Hochzeit", "2024/a.jpg"])
    assert entries.covers("2025/10/Hochzeit/x/b.jpg") == entries.covers("2025/10/hochzeit/b.jpg") == "2025/10/Hochzeit"
    assert entries.covers("2024/a.jpg") == entries.covers("2024/a.raf") == "2024/a.jpg"  # RAW und JPG einer Aufnahme
    assert not entries.covers("2025/10/Hochzeitn/b.jpg") and not entries.covers("2024/a.txt")
    assert not entries.covers("2024/ab.jpg") and not kept.Kept().covers("a.jpg")
    assert kept.Kept(["U\u0308"]).covers("\u00dc/a.jpg")  # zerlegter Umlaut wie von macOS


def test_the_archive_and_its_inbox_cannot_be_kept(catalog, entry):  # noqa: F811
    store.set_sorting(catalog, entry.id, "Neu/Karten", "")
    for path in ("", "/", "..", "2024/../..", "Neu", "Neu/Karten", "neu/karten/a.jpg"):
        with pytest.raises(ValueError):
            kept.keep(catalog, entry.id, ["2024", path])
    assert not kept.load(catalog, entry.id).paths  # alles oder nichts
    kept.keep(catalog, entry.id, ["Neues", "2024"])
    kept.keep(catalog, entry.id, ["2024"])
    assert kept.load(catalog, entry.id).paths == ["2024", "Neues"]
    store.forget(catalog, entry.id)
    assert not catalog._all("SELECT 1 FROM archive_kept")


def test_kept_places_are_no_findings_but_duplicates_stay(tmp_path, catalog, entry, disk):  # noqa: F811
    root = tmp_path / "Archiv"
    write(root / "2024" / "05" / "Hochzeit" / "2024-05-17-143000.jpg", "eins")
    write(root / "2024" / "05" / "Hochzeit" / "2024-05-17-143001.jpg", "zwei")
    write(root / "2024" / "05" / "2024-05-17-143000.jpg", "eins")
    write(root / "Reise" / "x.jpg", "drei")
    run = checks.run(catalog, entry.id, [], hashes=True, probe=disk)
    before = report.build(catalog, run)
    assert before.summary["by_rule"]["folder"] == 3 and before.summary["passed"] == 1 and not before.kept
    kept.keep(catalog, entry.id, ["2024/05/Hochzeit"])
    after = report.build(catalog, run)
    assert [f.path for f in after.findings if f.rule == "folder"] == ["Reise/x.jpg"]
    # Die Kopie im geschützten Ordner ist der Bezug, nie die überzählige
    assert [(f.path, f.detail) for f in after.findings if f.rule == "duplicate"] == [
        ("2024/05/2024-05-17-143000.jpg", "2024/05/Hochzeit/2024-05-17-143000.jpg")]
    assert [(k.path, k.files) for k in after.kept] == [("2024/05/Hochzeit", 2)]
    assert after.summary["kept"] == 2 and after.summary["passed"] == 0
    for kind in report.FORMATS:
        assert "2024/05/Hochzeit" in report.render(after, kind)
    assert "So gelassen" in report.render(after, "text")
    again = report.build(catalog, checks.run(catalog, entry.id, [], probe=disk), compare=run)
    assert not [c for c in again.closed if c.rule == "folder"]  # nichts davon gilt als behoben
    kept.release(catalog, entry.id, ["2024/05/Hochzeit"])
    assert report.build(catalog, run).findings == before.findings


def test_kept_places_are_not_sorted(tmp_path, catalog, entry, disk):  # noqa: F811
    root = tmp_path / "Archiv"
    a = shot(root / "2025" / "10" / "Hochzeit" / "a.jpg")
    b = shot(root / "2025" / "10" / "b.jpg", color="green")
    c = shot(root / "2025" / "10" / "c.jpg", color="blue")
    raw = root / "2025" / "10" / "c.raf"
    os.rename(shot(root / "2025" / "10" / "d.jpg", color="white"), raw)
    kept.keep(catalog, entry.id, ["2025/10/Hochzeit", "2025/10/c.jpg"])
    _, files = sorting.scope_files(catalog, entry, "2025")
    rows = {r.path: r.reason for r in sorting.plan(catalog, entry.id, files, [], disk).rows}
    assert rows == {str(a): sorting.KEPT, str(b): sorting.READY, str(c): sorting.KEPT, str(raw): sorting.KEPT}
    assert kept.protected(catalog, [str(a), str(b), str(tmp_path / "2025/10/Hochzeit/a.jpg")]) == {str(a)}


def test_kept_places_stay_when_organizing_and_in_workflows(tmp_path, app, catalog, entry):  # noqa: F811
    from dip_workbench.ui.common import Tasks
    from dip_workbench.ui.organize_dialog import OrganizeDialog
    root = tmp_path / "Archiv"
    a, b = str(shot(root / "Hochzeit" / "a.jpg")), str(shot(root / "b.jpg", color="green"))
    kept.keep(catalog, entry.id, ["Hochzeit"])
    tasks, settings = Tasks(app), QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat)
    dialog = OrganizeDialog([a, b], [], tasks, settings, catalog=catalog)
    settle(app, lambda: dialog.moves)
    assert [m[0] for m in dialog.moves] == [b] and "So lassen" in dialog._hint.text()
    only = OrganizeDialog([a], [], tasks, settings, catalog=catalog)
    settle(app, lambda: "So lassen" in only._hint.text())
    assert not only.moves and not only._ok.isEnabled()
    tasks.shutdown()
    for path in (a, b):
        catalog.ensure(path)
    move = Step("move", workflows.dump_move(workflows.Move(str(root), otherwise="{jahr}/{monat}")))
    (effect,) = catalog.preview_workflow([a, b], [move]).effects
    assert effect.paths == (b,)


def test_findings_window_keeps_and_releases(tmp_path, app, catalog, entry, disk, monkeypatch):  # noqa: F811
    from dip_workbench.ui import archive_dialog
    from dip_workbench.ui.common import Tasks
    root = tmp_path / "Archiv"
    for name in ("Reise/a.jpg", "Reise/b.jpg", "2024/05/Hochzeit/c.jpg", "oben.jpg"):
        write(root / name, name)
    write(root / "2024" / "05" / "d.jpg", "Reise/a.jpg")
    checks.run(catalog, entry.id, [], hashes=True, probe=disk)
    tasks, settings = Tasks(app), QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat)
    behind = archive_dialog.ArchiveDialog(catalog, settings, tasks, [], probe=disk)
    settle(app, lambda: behind._shown)
    assert behind._findings.isEnabled()

    def use(dialog):
        tree = dialog._tree
        assert dialog._kind.currentData() == "folder" and not dialog._apply.isEnabled()
        assert [tree.topLevelItem(i).text(0) for i in range(3)] == ["Reise", "/", "2024/05/Hochzeit"]
        first = tree.topLevelItem(0)
        assert first.childCount() == 0
        first.setExpanded(True)
        assert [first.child(i).text(0) for i in range(2)] == ["a.jpg", "b.jpg"]
        tree.topLevelItem(1).setSelected(True)  # oberste Ebene: nur ihre Dateien
        tree.topLevelItem(2).setSelected(True)
        dialog.apply()
        settle(app, lambda: not dialog._busy)
        assert kept.load(catalog, entry.id).paths == ["2024/05/Hochzeit", "oben.jpg"]
        assert tree.topLevelItemCount() == 1
        dialog._kind.setCurrentIndex(dialog._kind.findData("duplicate"))
        tree.topLevelItem(0).setSelected(True)
        assert not dialog._apply.isEnabled()
        dialog._kind.setCurrentIndex(dialog._kind.findData("kept"))
        tree.topLevelItem(1).setSelected(True)
        dialog.apply()
        settle(app, lambda: not dialog._busy)
        assert kept.load(catalog, entry.id).paths == ["2024/05/Hochzeit"]
        return 0

    monkeypatch.setattr(archive_dialog.FindingsDialog, "exec", use)
    behind._show_findings()
    settle(app, lambda: behind._shown and behind._shown.kept)
    assert "So gelassen" in behind._view.toPlainText()
    tasks.shutdown()


def test_command_line_keeps_and_releases(tmp_path, catalog, entry, capsys):  # noqa: F811
    root = tmp_path / "Archiv"
    write(root / "Reise" / "a.jpg")
    catalog.close()
    base = ["--data-dir", str(tmp_path / "Daten"), "archive"]
    assert cli.main([*base, "keep", str(root / "Reise")]) == cli.OK
    capsys.readouterr()
    assert cli.main([*base, "kept"]) == cli.OK and capsys.readouterr().out == "Reise\n"
    for path in ("fehlt", str(tmp_path), ".", "Inbox"):
        assert cli.main([*base, "keep", path]) == cli.FAILED
    assert cli.main([*base, "unkeep", "Reise"]) == cli.OK
    assert cli.main([*base, "unkeep", "Reise"]) == cli.FAILED
