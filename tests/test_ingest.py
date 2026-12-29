"""Speicherkarten einlesen (Phase 6). Die Karte ist ein Ordner in tmp_path."""

import os
import shutil

import pytest

from dip_workbench.catalog import Catalog
from dip_workbench.remediation import ingest
from test_core import photo
from test_ui import folder, window  # noqa: F401


@pytest.fixture
def catalog(tmp_path):
    db = Catalog(tmp_path / "catalog.db")
    yield db
    db.close()


@pytest.fixture
def card(tmp_path):
    root = tmp_path / "KARTE"
    folder = root / "DCIM" / "100FUJI"
    folder.mkdir(parents=True)
    photo(folder / "DSCF0001.JPG", taken="2024:05:17 14:30:00")
    shutil.copy(folder / "DSCF0001.JPG", folder / "DSCF0001.RAF")  # RAW und JPG einer Aufnahme
    (folder / "DSCF0001.WAV").write_bytes(b"Sprachnotiz")
    photo(folder / "DSCF0002.JPG", "green", taken="2024:05:18 09:00:00")
    (root / ".Trashes").mkdir()
    photo(root / ".Trashes" / "weg.jpg")
    (root / "DCIM" / "100FUJI" / "._DSCF0001.JPG").write_bytes(b"AppleDouble")
    return root


def rel(root, path):
    return os.path.relpath(path, root) if path else None


def test_cards_are_recognised_by_their_folders(tmp_path, card):
    assert ingest.is_card(str(card)) and not ingest.is_card(str(tmp_path))
    (tmp_path / "Sony" / "PRIVATE" / "M4ROOT").mkdir(parents=True)
    assert ingest.is_card(str(tmp_path / "Sony"))
    assert [os.path.basename(p) for p in ingest.files(str(card))] == ["DSCF0001.JPG", "DSCF0001.RAF", "DSCF0002.JPG"]


def test_import_copies_verified_to_target_and_backup_and_never_twice(tmp_path, catalog, card):
    target, backup = tmp_path / "Fotos", tmp_path / "Sicherung"
    target.mkdir(), backup.mkdir()
    before = {p: open(p, "rb").read() for p in ingest.files(str(card))}
    result = ingest.plan(catalog, "CARD-1", str(card), str(target), backup_root=str(backup))
    assert {os.path.basename(r.source): (r.reason, rel(target, r.target)) for r in result.rows} == {
        "DSCF0001.JPG": ("ready", "2024/2024-05-17/DSCF0001.JPG"),
        "DSCF0001.RAF": ("ready", "2024/2024-05-17/DSCF0001.RAF"),
        "DSCF0002.JPG": ("ready", "2024/2024-05-18/DSCF0002.JPG")}
    outcome = ingest.run(catalog, result)
    assert len(outcome.done) == 3 and not outcome.errors
    for root in (target, backup):
        assert (root / "2024/2024-05-17/DSCF0001.WAV").read_bytes() == b"Sprachnotiz"  # Begleitdatei geht mit
        assert (root / "2024/2024-05-18/DSCF0002.JPG").read_bytes() == before[str(card / "DCIM/100FUJI/DSCF0002.JPG")]
    assert {p: open(p, "rb").read() for p in ingest.files(str(card))} == before  # Karte unverändert
    assert not list(target.rglob(".*.einlesen"))
    again = ingest.plan(catalog, "CARD-1", str(card), str(target), backup_root=str(backup))
    assert {r.reason for r in again.rows} == {"imported"} and not ingest.run(catalog, again).done
    # Andere Karte, gleicher Inhalt schon am Ziel: nicht doppelt; anderer Inhalt bekommt „ (2)“
    other = ingest.plan(catalog, "CARD-2", str(card), str(target))
    assert {r.reason for r in other.rows} == {"present"}
    (target / "2024/2024-05-18/DSCF0002.JPG").write_bytes(b"anders")
    other = ingest.plan(catalog, "CARD-2", str(card), str(target))
    assert [rel(target, r.target) for r in other.ready] == ["2024/2024-05-18/DSCF0002 (2).JPG"]


def test_rename_and_pattern_and_checks(tmp_path, catalog, card):
    target = tmp_path / "Fotos"
    target.mkdir()
    result = ingest.plan(catalog, "CARD", str(card), str(target), "{jahr}-{monat}", "{datum}_{zeit}")
    assert sorted(rel(target, r.target) for r in result.ready) == [
        "2024-05/2024-05-17_14-30-00.JPG", "2024-05/2024-05-17_14-30-00.RAF", "2024-05/2024-05-18_09-00-00.JPG"]
    ingest.run(catalog, result)
    assert (target / "2024-05/2024-05-17_14-30-00.WAV").exists()
    with pytest.raises(ValueError, match="Karte"):
        ingest.plan(catalog, "CARD", str(card), str(card / "DCIM"))
    with pytest.raises(ValueError, match="verschieden"):
        ingest.plan(catalog, "CARD", str(card), str(target), backup_root=str(target))
    with pytest.raises(ValueError):
        ingest.plan(catalog, "CARD", str(card), str(tmp_path / "fehlt"))


def test_an_aborted_or_failing_import_continues_where_it_stopped(tmp_path, catalog, card, monkeypatch):
    target = tmp_path / "Fotos"
    target.mkdir()
    result = ingest.plan(catalog, "CARD", str(card), str(target))
    calls = []
    outcome = ingest.run(catalog, result, cancelled=lambda: calls.append(1) or len(calls) > 1)
    assert len(outcome.done) == 1 and outcome.remaining == 2
    # Rest eines abgebrochenen Kopierens liegt noch da; ein Lesefehler der Karte trifft eine Datei
    folder = target / "2024/2024-05-17"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / ".DSCF0001.RAF.einlesen").write_bytes(b"halb")
    real_copy = ingest._copy

    def failing(source, path):
        if source.endswith("DSCF0002.JPG"):
            raise OSError(5, "Eingabe-/Ausgabefehler")
        return real_copy(source, path)
    monkeypatch.setattr(ingest, "_copy", failing)
    resumed = ingest.plan(catalog, "CARD", str(card), str(target))
    assert [r.reason for r in resumed.rows].count("imported") == 1
    outcome = ingest.run(catalog, resumed)
    assert [os.path.basename(p) for p, _ in outcome.errors] == ["DSCF0002.JPG"] and len(outcome.done) == 1
    assert not (folder / ".DSCF0001.RAF.einlesen").exists()
    monkeypatch.setattr(ingest, "_copy", real_copy)
    last = ingest.plan(catalog, "CARD", str(card), str(target))
    assert [os.path.basename(r.source) for r in last.ready] == ["DSCF0002.JPG"]
    assert len(ingest.run(catalog, last).done) == 1


def test_copy_never_overwrites_other_content(tmp_path):
    source = tmp_path / "a.jpg"
    source.write_bytes(b"neu")
    target = tmp_path / "Ziel" / "a.jpg"
    target.parent.mkdir()
    target.write_bytes(b"alt")
    with pytest.raises(OSError, match="andere Datei"):
        ingest._copy(str(source), str(target))
    assert target.read_bytes() == b"alt" and len(list(target.parent.iterdir())) == 1
    target.write_bytes(b"neu")
    assert ingest._copy(str(source), str(target))  # gleicher Inhalt: erledigt


def test_ingest_dialog_previews_imports_and_resumes(tmp_path, app, catalog, card, monkeypatch):
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication
    from dip_workbench.archive import registry
    from dip_workbench.ui.common import Tasks
    from dip_workbench.ui.ingest_dialog import IngestDialog, card_id

    probe = lambda root: registry.Volume("/dev/disk9s1", "msdos", str(card), "CARD-UUID", True)
    assert card_id(str(card), probe) == "CARD-UUID"
    assert card_id(str(card / "DCIM"), probe) == "ordner:" + str(card / "DCIM")
    target, backup = tmp_path / "Fotos", tmp_path / "Sicherung"
    target.mkdir(), backup.mkdir()
    settings = QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat)
    tasks = Tasks()

    def settle():
        for _ in range(4):
            tasks.pool.waitForDone()
            QApplication.processEvents()

    dialog = IngestDialog([("KARTE", str(card))], catalog, tasks, settings, str(target), probe=probe)
    settle()
    assert dialog._rows.topLevelItemCount() == 3 and dialog._run.text() == "3 Dateien einlesen"
    dialog.set_folder(True, str(backup))
    settle()
    real_copy = ingest._copy
    monkeypatch.setattr(ingest, "_copy", lambda s, t: (_ for _ in ()).throw(OSError(5, "Lesefehler"))
                        if s.endswith("DSCF0002.JPG") else real_copy(s, t))
    dialog.execute()
    settle()
    assert "2 von 3 eingelesen" in dialog._status.text() and "1 Datei fehlt noch" in dialog._status.text()
    assert "Lesefehler" in dialog._error.text() and dialog._run.text() == "1 Datei einlesen"
    monkeypatch.setattr(ingest, "_copy", real_copy)
    dialog.execute()
    settle()
    assert len(dialog.imported) == 3 and not dialog._run.isEnabled()
    assert (backup / "2024/2024-05-18/DSCF0002.JPG").exists()
    assert settings.value("ingest/backup") == str(backup)
    for mode in ("light", "dark"):
        dialog.show()
        QApplication.processEvents()
        assert not dialog.grab().isNull()
    dialog.close()
    tasks.shutdown()


def test_main_window_offers_a_connected_card(window, card, monkeypatch):
    from dip_workbench import volumes
    from dip_workbench.ui import ingest_dialog
    monkeypatch.setattr(volumes, "drives", lambda system: [volumes.Volume("/", "Mac", "internal"),
                                                           volumes.Volume(str(card), "KARTE", "external")])
    window._load_drives()
    assert window._card_button.isVisibleTo(window) and window._card_button.text() == "„KARTE“ einlesen …"
    opened = []

    class Recording:
        def __init__(self, cards, *args, **kwargs):
            opened.append(cards)
            self.imported = []

        def exec(self):
            return 0
    monkeypatch.setattr(ingest_dialog, "IngestDialog", Recording)
    window._card_button.click()
    assert opened == [[("KARTE", str(card))]]
    monkeypatch.setattr(volumes, "drives", lambda system: [volumes.Volume("/", "Mac", "internal")])
    window._load_drives()
    assert not window._card_button.isVisibleTo(window)


@pytest.fixture
def archive(tmp_path):
    """Archiv, dessen Inbox es noch nicht gibt; die Laufwerksabfrage ist nachgestellt."""
    from dip_workbench.archive import registry, store
    root = tmp_path.resolve() / "Archiv"
    (root / "2020").mkdir(parents=True)

    def register(db):
        entry = store.register(db, str(root), "U", str(os.stat(root).st_ino), "dip", "{jahr}/{monat}")
        store.set_sorting(db, entry.id, "_import", "")
        return entry.id
    return root, register, lambda path: registry.Volume("/dev/x", "apfs", str(tmp_path.resolve()), "U", True)


def test_card_goes_to_the_inbox_with_its_checksums(tmp_path, catalog, card, archive, monkeypatch):
    from dip_workbench import organize
    from dip_workbench.archive import checks, store
    from dip_workbench.remediation import inbox, sorting
    root, register, probe = archive
    number = register(catalog)
    catalog.add_root(str(root))
    monkeypatch.setattr(organize, "sources", lambda paths: pytest.fail("Aufnahmedaten gelesen"))
    result = ingest.plan_inbox(catalog, number, "CARD", str(card), "EOS{x}/1", [], probe)
    folder = root / "_import/EOS x  1"
    assert {rel(folder, r.target) for r in result.ready} == {"DSCF0001.JPG", "DSCF0001.RAF", "DSCF0002.JPG"}
    assert not (root / "_import").exists()  # zählen legt nichts an
    assert all(row.size == os.path.getsize(row.source) for row in result.ready)
    outcome = ingest.run(catalog, result)
    assert len(outcome.done) == 3 and (folder / "DSCF0001.WAV").exists() and len(ingest.files(str(card))) == 3
    assert not ingest.plan_inbox(catalog, number, "CARD", str(card), "EOS", [], probe).ready

    # Die Prüfsummen vom Einlesen reichen für den Vergleich mit dem Archiv, auch bei gröber gespeicherter Zeit
    known = root / "2020/alt.jpg"
    shutil.copy(folder / "DSCF0002.JPG", known)
    whole = os.stat(folder / "DSCF0002.JPG").st_mtime_ns // 10**9 * 10**9
    os.utime(folder / "DSCF0002.JPG", ns=(whole, whole))
    for path in [known, *folder.glob("*.[JR]*")]:
        catalog.ensure(str(path))
    info = os.stat(known)
    store.save(catalog, number, 1.0, "dip", [], True, True, {}, [store.Entry(
        "2020/alt.jpg", info.st_size, info.st_mtime_ns, checks.sha256(str(known), info.st_size, info.st_mtime_ns), ())])
    rows = {os.path.basename(r.path): r for tab in inbox.split(catalog, number).tabs.values() for r in tab}
    assert rows["DSCF0002.JPG"].reason == sorting.ARCHIVED and rows["DSCF0002.JPG"].detail == "2020/alt.jpg"

    # Archiv nicht da: Fehler statt eines neuen Ordners unter dem alten Einhängepunkt
    os.rename(root, tmp_path / "weg")
    with pytest.raises(checks.ArchiveError):
        ingest.plan_inbox(catalog, number, "CARD", str(card), "EOS", [], probe)


def test_card_dialog_checks_the_backup(tmp_path, app, catalog, card):
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QDialog, QPushButton
    from dip_workbench.ui.ingest_dialog import CardDialog
    result = ingest.plan(catalog, "CARD", str(card), str(tmp_path / "Inbox"), "KARTE", inbox=True)
    settings = QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat)
    dialog = CardDialog("KARTE", result, settings)
    dialog.show()
    app.processEvents()
    assert [b.text() for b in dialog.findChildren(QPushButton) if b.isDefault()] == ["Einlesen"]
    dialog._backup_on.setChecked(True)
    dialog.accept()
    assert dialog._error.text() and dialog.result() != QDialog.DialogCode.Accepted
    dialog.set_backup(str(card / "DCIM"))
    dialog.accept()
    assert "Karte" in dialog._error.text() and result.backup_root is None
    (tmp_path / "Sicherung").mkdir()
    dialog.set_backup(str(tmp_path / "Sicherung"))
    dialog.accept()
    assert dialog.result() == QDialog.DialogCode.Accepted and result.backup_root == str(tmp_path / "Sicherung")
    ingest.run(catalog, result)
    assert (tmp_path / "Inbox/KARTE/DSCF0002.JPG").exists() and (tmp_path / "Sicherung/KARTE/DSCF0002.JPG").exists()


def test_import_page_reads_a_card(window, card, archive, monkeypatch):  # noqa: F811
    from PySide6.QtWidgets import QDialog, QMessageBox
    from dip_workbench import volumes
    from dip_workbench.archive import registry
    from dip_workbench.remediation import inbox
    from dip_workbench.ui import ingest_dialog
    from test_ui import names, wait_for
    w = window
    with open(card / "DCIM/100FUJI/DSCF0001.RAF", "ab") as raw:
        raw.write(b"RAW")  # sonst wäre es bitgleich mit dem JPG und damit doppelt in der Inbox
    root, register, probe = archive
    monkeypatch.setattr(registry, "system_probe", probe)
    register(w.catalog)
    w.catalog.add_root(str(root))
    w.show()
    drives = [volumes.Volume("/", "Mac", "internal"), volumes.Volume(str(card), "KARTE", "external")]
    monkeypatch.setattr(volumes, "drives", lambda system: drives)
    w._load_drives()
    w._card_button.click()  # mit Inbox führt der Knopf auf die Seite
    assert w._view == ("import", str(root / "_import"))
    line = lambda: w._card_lines[str(card)]
    wait_for(lambda: line()[1].isEnabled())
    assert w._card_rows.isVisibleTo(w) and "3 neu" in line()[0].text()

    answer, warned = [QDialog.DialogCode.Rejected], []
    monkeypatch.setattr(ingest_dialog.CardDialog, "exec", lambda self: answer[0])
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: warned.append(args[2]))
    line()[1].click()
    assert not w._sorting_in and not (root / "_import").exists()

    # Ein Lesefehler: Der Rest kommt trotzdem, ein zweiter Klick holt die Datei nach
    answer[0] = QDialog.DialogCode.Accepted
    real = ingest._copy
    monkeypatch.setattr(ingest, "_copy", lambda s, t: (_ for _ in ()).throw(OSError(5, "Lesefehler"))
                        if s.endswith("DSCF0002.JPG") else real(s, t))
    w._import_tabs[inbox.UNCLEAR].click()
    line()[1].click()
    assert w._sorting_in == "card" and w._sort_in.text() == "Abbrechen" and w._wait_for_moves()
    wait_for(lambda: not w._sorting_in and sorted(names(w)) == ["DSCF0001.JPG", "DSCF0001.RAF"])
    assert "Lesefehler" in warned[0] and w._import_tab == inbox.NEW
    wait_for(lambda: line()[1].isEnabled())
    assert "1 neu" in line()[0].text() and "2 schon eingelesen" in line()[0].text()
    monkeypatch.setattr(ingest, "_copy", real)
    line()[1].click()
    wait_for(lambda: not w._sorting_in and len(names(w)) == 3)
    wait_for(lambda: "nichts Neues" in line()[0].text())
    assert not line()[1].isEnabled() and len(ingest.files(str(card))) == 3

    # Karte weg oder andere Ansicht: keine Zeile
    w.show_library(("all",))
    assert not w._card_rows.isVisibleTo(w)
    w.show_library(("import", str(root / "_import")))
    assert w._card_rows.isVisibleTo(w)
    drives.pop()
    w._load_drives()
    assert not w._card_rows.isVisibleTo(w) and not w._card_lines
    wait_for(lambda: not w._indexing)
