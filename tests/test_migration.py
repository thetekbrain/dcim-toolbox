"""Daten aus DIP Workbench und Revisor übernehmen (Phase 7). Beide liegen nachgebaut in tmp_path."""

import json
import os
import sqlite3
from contextlib import closing

from dip_workbench import backup
from dip_workbench.archive import store
from dip_workbench.catalog import Catalog
from dip_workbench.migration import dip, revisor
from test_backup import fill
from test_core import photo
from test_ui import folder, window  # noqa: F401


def checksum(folder):
    return {p: (p.stat().st_mtime_ns, p.read_bytes()) for p in sorted(folder.rglob("*")) if p.is_file()}


def test_dip_catalog_is_packed_read_only_and_restored(tmp_path):
    home = tmp_path / "home"
    (home / "Pictures/DIP Workbench").mkdir(parents=True)
    old, files = fill(home / "Pictures/DIP Workbench/catalog.db", tmp_path / "Fotos")
    old.close()
    data = dip.data_folder(home)
    data.mkdir(parents=True)
    (data / "settings.ini").write_text("[General]\nthumb_size=222\n")
    assert dip.find("", tmp_path / "leer") is None
    source = dip.find("", home)
    assert source == dip.Source(home / "Pictures/DIP Workbench/catalog.db", data / "settings.ini")
    before = checksum(home)
    target = tmp_path / "uebernahme.dipcat"
    summary = dip.package(source, target)
    assert (summary.files, summary.albums) == (3, 1)
    assert checksum(home) == before  # nur gelesen
    work = tmp_path / "arbeit"
    work.mkdir()
    found = backup.open_backup(target, work)
    assert found.version == "DIP Workbench" and found.settings
    (tmp_path / "neu").mkdir()
    mine = Catalog(tmp_path / "neu/catalog.db")
    backup.restore(mine, found, tmp_path / "neu/settings.ini", tmp_path / "neu/backups", "0.38.1")
    assert sorted(mine.all_paths()) == sorted(files)
    assert list((tmp_path / "neu/backups").iterdir())  # der bisherige Katalog wurde vorher gesichert
    mine.close()
    # Ein angegebener Katalogordner geht vor
    (tmp_path / "anderswo").mkdir()
    other, _ = fill(tmp_path / "anderswo/catalog.db", tmp_path / "Fotos2")
    other.close()
    assert dip.find(str(tmp_path / "anderswo"), home).catalog == tmp_path / "anderswo/catalog.db"


def revisor_data(tmp_path):
    """~/.revisor und den Datenordner der Desktop-App so anlegen, wie Revisor sie schreibt."""
    home, desktop, archive = tmp_path / ".revisor", tmp_path / "Revisor-Test", tmp_path / "Archiv"
    home.mkdir(), desktop.mkdir()
    folder = archive / "Nikon/2024/05/17"
    folder.mkdir(parents=True)
    photo(folder / "2024-05-17-143000.jpg")
    photo(folder / "2024-05-17-150000.jpg", "green")
    (home / "settings.json").write_text(json.dumps(
        {"homeZone": "Europe/Lisbon", "nightStart": 1, "nightEnd": 6, "clusterGap": 90}))
    (home / "cameras.json").write_text(json.dumps([
        {"make": "NIKON CORPORATION", "model": "NIKON Z 6", "folder": "Nikon"},
        {"make": "FUJIFILM", "model": "", "folder": "Fujifilm"}]))
    stat = os.lstat(archive)
    identity = f"{stat.st_dev}:{stat.st_ino}"
    with closing(sqlite3.connect(home / "index.sqlite")) as db, db:
        db.execute("CREATE TABLE archives(id TEXT PRIMARY KEY,root TEXT UNIQUE NOT NULL,identity TEXT UNIQUE NOT NULL)")
        db.execute("INSERT INTO archives VALUES('test',?,?)", (str(archive), identity))
        db.execute("CREATE TABLE live_archive(id TEXT PRIMARY KEY,root TEXT NOT NULL,volume TEXT NOT NULL,"
                   "inode TEXT NOT NULL,registered INTEGER NOT NULL)")
        db.execute("INSERT INTO live_archive VALUES('archiv',?,'UUID-1',?,0)", (str(archive), str(stat.st_ino)))
    placed = folder / "2024-05-17-143000.jpg"
    file = placed.stat()
    key = revisor._digest(["test", identity, "Nikon/2024/05/17/2024-05-17-143000.jpg", file.st_size,
                           str(file.st_mtime_ns)])
    with closing(sqlite3.connect(desktop / "locations.sqlite")) as db, db:
        db.execute("CREATE TABLE overrides(id TEXT PRIMARY KEY,lat REAL NOT NULL,lon REAL NOT NULL)")
        db.execute("INSERT INTO overrides VALUES(?,?,?)", (key, 38.7, -9.1))
        db.execute("INSERT INTO overrides VALUES(?,?,?)", ("0" * 64, 1.0, 2.0))  # Datei gibt es nicht mehr
    return home, desktop, archive, placed


def test_revisor_digest_matches_node():
    # Wert aus Node: createHash("sha256").update(JSON.stringify([…])).digest("hex")
    assert revisor._digest(["test", "16777234:42", "Fuji/2024/05/17/Grüße é.jpg", 1234, "1715950000123456789"]) \
        == "c4399d709493edbb089b8d0f959d8aee1c355a872f6cb284c36e3a7f96701164"


def test_revisor_data_is_read_and_applied(tmp_path):
    home, desktop, archive, placed = revisor_data(tmp_path)
    before = checksum(tmp_path)
    assert revisor.read(tmp_path / "nichts", tmp_path / "nichts").empty
    plan = revisor.read(home, desktop)
    assert checksum(tmp_path) == before  # nur gelesen
    assert plan.settings == revisor.Settings("Europe/Lisbon", 1, 6, 90)
    assert plan.cameras == [("NIKON Z 6", "Nikon")] and plan.makes_only == ["FUJIFILM"]
    assert plan.archive == revisor.LiveArchive(str(archive), "UUID-1", str(os.lstat(archive).st_ino))
    assert plan.places == [(str(placed), 38.7, -9.1)] and plan.unplaced == 1

    catalog = Catalog(tmp_path / "catalog.db")
    store.set_camera(catalog, "NIKON Z 6", "Eigener")  # schon eingestellt: bleibt
    result = revisor.apply(catalog, plan)
    assert (result.cameras, result.archive, result.places, result.outside) == (0, True, 0, 1)
    assert store.cameras(catalog) == {"NIKON Z 6": "Eigener"}
    [registered] = store.archives(catalog)
    assert (registered.root, registered.profile) == (str(archive), "revisor")

    catalog.ensure(str(placed))  # jetzt in der Bibliothek
    store.set_camera(catalog, "NIKON Z 6", None)
    again = revisor.apply(catalog, plan)
    assert (again.cameras, again.archive, again.places) == (1, False, 1)
    assert catalog.location(str(placed)) == (38.7, -9.1)
    catalog.close()
    assert checksum(home) == {k: v for k, v in before.items() if str(k).startswith(str(home))}


def test_takeover_dialog_reads_both_and_applies_revisor(tmp_path, app):
    from PySide6.QtCore import QSettings
    from dip_workbench.ui.common import Tasks
    from dip_workbench.ui.takeover_dialog import TakeoverDialog
    home, desktop, archive, placed = revisor_data(tmp_path)
    (tmp_path / "home/Pictures/DIP Workbench").mkdir(parents=True)
    old, _ = fill(tmp_path / "home/Pictures/DIP Workbench/catalog.db", tmp_path / "Fotos")
    old.close()
    (tmp_path / "neu").mkdir()
    catalog = Catalog(tmp_path / "neu/catalog.db")
    catalog.ensure(str(placed))
    tasks = Tasks()
    settings = QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat)

    def settle():
        for _ in range(5):
            tasks.pool.waitForDone()
            app.processEvents()

    dialog = TakeoverDialog(catalog, tasks, settings, home=tmp_path / "home", revisor_home=home, desktop=desktop)
    settle()
    assert "Dateien: 3, Personen: 1, Alben: 1" in dialog._dip_text.text()
    assert "Europe/Lisbon" in dialog._revisor_text.text() and "1 Ort von Hand" in dialog._revisor_text.text()
    dialog._revisor_button.click()
    settle()
    assert settings.value("timing/home_zone") == "Europe/Lisbon"
    assert catalog.location(str(placed)) == (38.7, -9.1)
    assert dialog._revisor_text.text().startswith("Übernommen: 1 Kamera, 1 Ort, das Archiv.")
    dialog._dip_button.click()
    assert dialog.package and dialog.package.is_file()
    dialog.cleanup()
    assert not dialog.package.exists()
    catalog.close()


def test_takeover_menu_restores_the_package(window, monkeypatch, tmp_path):
    from dip_workbench.migration import dip
    from dip_workbench.ui import takeover_dialog
    monkeypatch.setattr(dip, "data_folder", lambda home=None: tmp_path / "keine")
    package = tmp_path / "paket.dipcat"
    package.write_text("x")
    seen = {}

    class Fake:
        def __init__(self, *args, **kwargs):
            seen["folder"] = kwargs["dip_folder"]
            self.package = package

        def exec(self):
            return 1

        def cleanup(self):
            seen["cleaned"] = True
    monkeypatch.setattr(takeover_dialog, "TakeoverDialog", Fake)
    monkeypatch.setattr(window, "restore_from", lambda path, title="": seen.update(path=path, title=title))
    window.take_over()
    assert seen == {"folder": "", "path": str(package), "title": "Katalog von DIP Workbench übernehmen",
                    "cleaned": True}
