"""Ins Archiv einsortieren (Phase 4). Nur Testordner in tmp_path; das Laufwerk wird vorgetäuscht."""

import os
import shutil
import unicodedata

import pytest

from dip_workbench.archive import checks, registry, store
from dip_workbench.catalog import Catalog
from dip_workbench.remediation import moves, sorting
from test_core import photo


@pytest.fixture
def disk(tmp_path):
    return lambda root: registry.Volume("/dev/disk9s1", "apfs", str(tmp_path), "UUID-1", True)


@pytest.fixture
def catalog(tmp_path):
    (tmp_path / "Daten").mkdir()
    db = Catalog(tmp_path / "Daten" / "catalog.db")
    yield db
    db.close()


def archive(catalog, root, disk, profile="dip"):
    root.mkdir(parents=True, exist_ok=True)
    status, volume, inode = registry.identify(str(root), [], disk)
    return store.register(catalog, status.root, volume, inode, profile, "{jahr}/{jahr}-{monat}-{tag}")


def shot(path, taken="2024:05:17 14:30:00", color="red"):
    path.parent.mkdir(parents=True, exist_ok=True)
    return photo(path, color, taken=taken)


def rel(root, path):
    return os.path.relpath(path, root) if path else None


def test_inbox_run_sorts_by_profile_and_cleans_up_and_undoes(tmp_path, catalog, disk):
    root = tmp_path / "Archiv"
    entry = archive(catalog, root, disk)
    inbox = root / "Inbox"
    shot(inbox / "Karte" / "DSC_1.jpg")
    os.rename(shot(inbox / "Karte" / "roh.jpg", color="green"), inbox / "Karte" / "DSC_1.raf")  # RAW und JPG
    (inbox / "Karte" / "DSC_1.xmp").write_text("<x/>")
    (inbox / "Karte" / "DSC_1.aae").write_text("<plist/>")  # Bearbeitung vom iPhone
    (inbox / "Karte" / ".DS_Store").write_text("")
    (inbox / "Karte" / "LIESMICH.txt").write_text("text")
    (inbox / "ohne.jpg").write_bytes(b"kein exif")
    folder, files = sorting.scope_files(catalog, entry, "inbox")
    result = sorting.plan(catalog, entry.id, files, [], disk)
    reasons = {rel(root, r.path): (r.reason, rel(root, r.target)) for r in result.rows}
    assert reasons == {
        "Inbox/Karte/DSC_1.jpg": ("ready", "2024/2024-05-17/DSC_1.jpg"),
        "Inbox/Karte/DSC_1.raf": ("ready", "2024/2024-05-17/DSC_1.raf"),
        "Inbox/Karte/LIESMICH.txt": ("not_media", None), "Inbox/ohne.jpg": ("no_date", None)}
    (inbox / "Karte" / "LIESMICH.txt").unlink()
    moved = []
    outcome = sorting.run(result, lambda a, b: moved.append((a, b)), tmp_path / "Journale", folder, kind="inbox")
    assert not outcome.errors and len(outcome.done) == 2
    assert (root / "2024/2024-05-17/DSC_1.xmp").exists() and (root / "2024/2024-05-17/DSC_1.aae").exists()
    assert outcome.removed == [str(inbox / "Karte")] and inbox.is_dir()  # die Inbox selbst bleibt
    restored, skipped = moves.undo(outcome.journal, lambda a, b: None)
    assert not skipped and len(restored) == 2
    assert (inbox / "Karte" / "DSC_1.raf").exists() and (inbox / "Karte" / "DSC_1.xmp").exists()
    assert not (root / "2024").exists()


def test_art_development_and_umlauts_follow_into_the_archive_and_back(tmp_path, catalog, disk):
    root = tmp_path / "Archiv"
    entry = archive(catalog, root, disk)
    name, other = unicodedata.normalize("NFC", "Übung"), unicodedata.normalize("NFD", "Übung")
    card = root / "Inbox" / "Karte"
    shot(card / f"{name}.jpg")
    (card / f"{other}.jpg.arp").write_text("Entwicklung")  # Mac-Programme schreiben Umlaute teils zerlegt
    (card / f"{other}.xmp").write_text("<x/>")
    folder, files = sorting.scope_files(catalog, entry, "inbox")
    outcome = sorting.run(sorting.plan(catalog, entry.id, files, [], disk), lambda a, b: None,
                          tmp_path / "Journale", folder, kind="inbox")
    day = root / "2024/2024-05-17"
    assert not outcome.errors and len(outcome.done) == 1
    assert (day / f"{name}.jpg.arp").read_text() == "Entwicklung" and (day / f"{name}.xmp").exists()
    restored, skipped = moves.undo(outcome.journal, lambda a, b: None)
    assert len(restored) == 1 and not skipped
    assert (card / f"{name}.jpg.arp").read_text() == "Entwicklung" and (card / f"{name}.xmp").exists()


def test_revisor_profile_names_by_time_and_waits_for_unknown_cameras(tmp_path, catalog, disk):
    root = tmp_path / "Archiv"
    entry = archive(catalog, root, disk, "revisor")
    store.set_sorting(catalog, entry.id, "Inbox", "Captures")
    existing = shot(root / "Captures/Fuji/2024/05/17/2024-05-17-143000.jpg", color="blue")
    first = shot(root / "Inbox/a.jpg", color="green")
    second = shot(root / "Inbox/b.jpg", color="white", taken="2024:05:17 14:31:00")
    _, files = sorting.scope_files(catalog, entry, "inbox")
    result = sorting.plan(catalog, entry.id, files, [], disk)
    assert result.unknown_cameras() == {"FUJIFILM X-T5": 2} and not result.moves
    assert sorting.folder_suggestion("FUJIFILM X-T5") == "Fujifilm"
    store.set_camera(catalog, "FUJIFILM X-T5", "Fuji")
    result = sorting.plan(catalog, entry.id, files, [], disk)
    assert {rel(root, a): rel(root, b) for a, b in result.moves} == {
        "Inbox/a.jpg": "Captures/Fuji/2024/05/17/2024-05-17-143000-01.jpg",  # der Name ist schon vergeben
        "Inbox/b.jpg": "Captures/Fuji/2024/05/17/2024-05-17-143100.jpg"}
    sorting.run(result, lambda a, b: None, tmp_path / "Journale")
    # Ein Ordnerlauf über das Archiv findet alles richtig
    _, files = sorting.scope_files(catalog, entry, "Captures")
    again = sorting.plan(catalog, entry.id, files, [], disk)
    assert {r.reason for r in again.rows} == {"correct"} and len(again.rows) == 3
    assert existing and first and second
    with pytest.raises(ValueError):
        store.set_camera(catalog, "X", "a/b")


def test_files_already_in_the_archive_stay_in_the_inbox(tmp_path, catalog, disk):
    root = tmp_path / "Archiv"
    entry = archive(catalog, root, disk)
    kept = shot(root / "2024/2024-05-17/alt.jpg")
    shutil.copy(kept, root / "Inbox" / "neu.jpg") if (root / "Inbox").mkdir() is None else None
    shutil.copy(kept, root / "Inbox" / "auch neu.jpg")
    shot(root / "Inbox" / "anders.jpg", color="green")
    shutil.copy(root / "Inbox" / "anders.jpg", root / "Inbox" / "anders kopie.jpg")
    checks.run(catalog, entry.id, [], hashes=True, probe=disk)  # Prüfsummen aus dem Prüflauf zählen mit
    _, files = sorting.scope_files(catalog, entry, "inbox")
    result = sorting.plan(catalog, entry.id, files, [], disk)
    reasons = {rel(root, r.path): (r.reason, r.detail) for r in result.rows}
    assert reasons["Inbox/neu.jpg"] == ("archived", "2024/2024-05-17/alt.jpg")
    assert reasons["Inbox/auch neu.jpg"][0] == "archived"
    assert reasons["Inbox/anders.jpg"] == ("duplicate", str(root / "Inbox/anders kopie.jpg"))
    assert reasons["Inbox/anders kopie.jpg"][0] == "ready"


def test_a_blocked_file_holds_back_its_whole_capture(tmp_path, catalog, disk):
    root = tmp_path / "Archiv"
    entry = archive(catalog, root, disk)
    shot(root / "2024/2024-05-17/DSC_2.jpg")
    shutil.copy(root / "2024/2024-05-17/DSC_2.jpg", root / "Inbox/DSC_2.jpg") \
        if (root / "Inbox").mkdir() is None else None
    (root / "Inbox/DSC_2.raf").write_bytes(b"raw ohne datum")
    _, files = sorting.scope_files(catalog, entry, "inbox")
    reasons = {os.path.basename(r.path): r.reason for r in sorting.plan(catalog, entry.id, files, [], disk).rows}
    assert reasons == {"DSC_2.jpg": "archived", "DSC_2.raf": "no_date"}
    (root / "Inbox/DSC_2.jpg").unlink()
    shot(root / "Inbox/DSC_2.jpg", color="green")
    reasons = {os.path.basename(r.path): r.reason for r in sorting.plan(catalog, entry.id, files, [], disk).rows}
    assert reasons == {"DSC_2.jpg": "held", "DSC_2.raf": "no_date"}


def test_scopes_and_settings_are_checked(tmp_path, catalog, disk):
    root = tmp_path / "Archiv"
    entry = archive(catalog, root, disk)
    (root / "Inbox" / "Unter").mkdir(parents=True)
    (root / "Alt").mkdir()
    with pytest.raises(ValueError):
        sorting.scope_files(catalog, entry, "Inbox/Unter")
    with pytest.raises(FileNotFoundError):
        sorting.scope_files(catalog, entry, "Fehlt")
    with pytest.raises(ValueError):
        sorting.scope_files(catalog, entry, "")
    assert sorting.scope_files(catalog, entry, "Alt") == (str(root / "Alt"), [])
    with pytest.raises(ValueError):
        store.set_sorting(catalog, entry.id, "Inbox", "Inbox/Ziel")
    with pytest.raises(ValueError):
        store.set_sorting(catalog, entry.id, "../x", "")
    store.set_sorting(catalog, entry.id, "Eingang/", "Fotos")
    assert store.sorting(catalog, entry.id) == ("Eingang", "Fotos")
    store.set_camera(catalog, "A", "B")
    store.set_camera(catalog, "A", None)
    assert store.cameras(catalog) == {}


def test_the_archive_check_leaves_the_inbox_alone(tmp_path, catalog, disk):
    root = tmp_path / "Archiv"
    entry = archive(catalog, root, disk)
    shot(root / "Inbox" / "x.jpg")
    summary = store.run(catalog, checks.run(catalog, entry.id, [], probe=disk)).summary
    assert summary["findings"] == 0 and summary["files"] == 1


def test_emptied_folders_come_back_on_undo_even_when_nested(tmp_path):
    top = tmp_path / "Inbox" / "A"
    (top / "B").mkdir(parents=True)
    file = top / "B" / "x.jpg"
    file.write_text("x")
    (top / ".DS_Store").write_text("")
    done, _, journal = moves.run([(str(file), str(tmp_path / "Ziel" / "x.jpg"))], lambda a, b: None,
                                 tmp_path / "Journale")
    removed = moves.remove_empty(journal, [str(top), str(top / "B"), str(tmp_path / "Inbox")],
                                 keep={str(tmp_path / "Inbox")})
    assert removed == [str(top / "B"), str(top)] and (tmp_path / "Inbox").is_dir()
    assert [(b.op, b.problem) for b in moves.undo_plan(journal)][:2] == [("rmdir", ""), ("rmdir", "")]
    restored, skipped = moves.undo(journal, lambda a, b: None)
    assert file.exists() and not skipped and not (tmp_path / "Ziel").exists()


def test_sort_dialog_previews_teaches_cameras_and_sorts(tmp_path, app, catalog, disk, monkeypatch):
    from PySide6.QtWidgets import QApplication
    from dip_workbench.ui.common import Tasks
    from dip_workbench.ui.sort_dialog import SortDialog

    root = tmp_path / "Archiv"
    entry = archive(catalog, root, disk, "revisor")
    shot(root / "Inbox" / "a.jpg")
    (root / "Alt" / "x").mkdir(parents=True)
    tasks = Tasks()

    def settle():
        for _ in range(3):
            tasks.pool.waitForDone()
            QApplication.processEvents()

    moved = []
    dialog = SortDialog(catalog, tasks, [], str(tmp_path / "Journale"), lambda a, b: moved.append(b), probe=disk)
    assert dialog._inbox.text() == "Inbox" and not dialog._run.isEnabled()
    dialog.preview()
    settle()
    assert dialog._rows.topLevelItemCount() == 1 and dialog._cameras.isVisibleTo(dialog)
    dialog.teach("FUJIFILM X-T5", "Fuji")
    settle()
    assert dialog._run.isEnabled() and dialog._run.text() == "1 Datei einsortieren"
    dialog.execute()
    settle()
    assert moved == [str(root / "Fuji/2024/05/17/2024-05-17-143000.jpg")] and dialog.done_moves
    assert dialog._status.text() == "1 von 1 einsortiert" and not dialog._plan.moves
    dialog.choose_folder(str(tmp_path / "anderswo"))
    assert "nicht im Archiv" in dialog._error.text()
    dialog.choose_folder(str(root / "Alt"))
    settle()
    assert dialog._summary.text() == "Keine Dateien gefunden."
    dialog._target.setText("Inbox/x")
    dialog.preview()
    assert "Inbox" in dialog._error.text()
    for mode in ("light", "dark"):
        dialog.show()
        QApplication.processEvents()
        assert not dialog.grab().isNull()
    dialog.close()
    tasks.shutdown()
    assert entry
