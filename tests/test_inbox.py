"""Import-Seite: Inbox aufteilen in Neu, Schon im Archiv und Zu klären."""
import os

import pytest
from PySide6.QtCore import Qt

from dcim_toolbox.archive import store
from dcim_toolbox.catalog import Catalog
from dcim_toolbox.remediation import inbox, sorting
from test_ui import folder, names, wait_for, window  # noqa: F401


class Setup:
    """Archiv mit Dateien, die nur im Katalog erfasst sind. Der Inhalt bestimmt die Prüfsumme."""

    def __init__(self, tmp_path, profile="dip", pattern="{jahr}/{monat}"):
        self.catalog = Catalog(tmp_path / "catalog.db")
        self.root = tmp_path.resolve() / "Archiv"
        self.root.mkdir()
        self.catalog.add_root(str(self.root))
        self.id = store.register(self.catalog, str(self.root), "U", "1", profile, pattern).id
        store.set_sorting(self.catalog, self.id, "_import", "")

    def add(self, name, content, taken="2024-05-17 14:30:00", camera="Kamera X"):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
        number = self.catalog.ensure(str(path))
        if taken:
            self.catalog.save_gear(number, camera, "", "")
            self.catalog.save_metadata(number, taken, None, None, None)
        return str(path)

    def check(self):
        entries = []
        for path, size, mtime, *_ in self.catalog.in_archive(str(self.root)):
            entries.append(store.Entry(os.path.relpath(path, self.root), size, mtime, open(path).read(), ()))
        store.save(self.catalog, self.id, 1.0, "dip", [], True, True, {}, entries)

    def split(self):
        result = inbox.split(self.catalog, self.id)
        return {os.path.relpath(row.path, self.root / "_import"): (row.tab, row.reason, row.detail)
                for rows in result.tabs.values() for row in rows}


def test_split_sorts_the_inbox_into_three(tmp_path):
    s = Setup(tmp_path)
    s.add("2020/01/alt.jpg", "gleich")
    s.add("_import/neu.jpg", "ganz neu")
    s.add("_import/kopie.jpg", "gleich")
    s.add("_import/a.jpg", "zweimal")
    s.add("_import/b.jpg", "zweimal")
    s.add("_import/roh.jpg", "noch nicht gelesen", taken=None)
    s.add("_import/IMG_1.raf", "RAW dazu")  # das JPG liegt schon im Archiv, die Aufnahme bleibt zusammen
    s.add("2020/01/IMG_1.jpg", "JPG dazu!")
    s.add("_import/IMG_1.jpg", "JPG dazu!")
    undated = s.add("_import/scan.jpg", "ohne Datum", camera="")
    changed = os.stat(undated).st_mtime
    from datetime import datetime
    s.catalog.save_metadata(s.catalog.ensure(undated), datetime.fromtimestamp(changed).isoformat(" ", "seconds"),
                            None, None, None)
    s.check()
    assert s.split() == {
        "neu.jpg": (inbox.NEW, sorting.READY, "2024/05"),
        "kopie.jpg": (inbox.KNOWN, sorting.ARCHIVED, "2020/01/alt.jpg"),
        "a.jpg": (inbox.NEW, sorting.READY, "2024/05"),
        "b.jpg": (inbox.UNCLEAR, sorting.DUPLICATE, "a.jpg"),
        "roh.jpg": (inbox.NEW, inbox.UNREAD, ""),
        "IMG_1.jpg": (inbox.KNOWN, sorting.ARCHIVED, "2020/01/IMG_1.jpg"),
        "IMG_1.raf": (inbox.UNCLEAR, sorting.HELD, "IMG_1.jpg"),
        "scan.jpg": (inbox.UNCLEAR, sorting.NO_DATE, "")}
    row = next(r for r in inbox.split(s.catalog, s.id).tabs[inbox.KNOWN] if r.path.endswith("kopie.jpg"))
    assert row.note == "2020/01" and "alt.jpg" in row.hint


def test_checksums_count_only_for_unchanged_files(tmp_path):
    s = Setup(tmp_path)
    old = s.add("2020/01/alt.jpg", "gleich")
    s.add("_import/kopie.jpg", "gleich")
    assert not inbox.split(s.catalog, s.id).compared
    assert s.split()["kopie.jpg"][:2] == (inbox.UNCLEAR, inbox.UNCOMPARED)  # gleich groß, noch nie verglichen
    s.check()
    assert s.split()["kopie.jpg"][0] == inbox.KNOWN
    os.utime(old, (1, 1))  # im Archiv verändert: Die Prüfsumme gilt nicht mehr
    s.catalog.ensure(old)
    assert s.split()["kopie.jpg"][:2] == (inbox.UNCLEAR, inbox.UNCOMPARED)
    s.add("_import/danach.jpg", "kam nach dem Prüflauf dazu")  # keine Datei im Archiv ist so groß
    assert s.split()["danach.jpg"][:2] == (inbox.NEW, sorting.READY)


@pytest.mark.parametrize("known", [False, True])
def test_profile_revisor_needs_a_folder_for_the_camera(tmp_path, known):
    s = Setup(tmp_path, "revisor", "")
    s.add("_import/neu.jpg", "ganz neu")
    if known:
        store.set_camera(s.catalog, "Kamera X", "X")
    assert s.split()["neu.jpg"] == ((inbox.NEW, sorting.READY, "X/2024/05/17") if known else
                                    (inbox.UNCLEAR, sorting.UNKNOWN_CAMERA, "Kamera X"))


def archive_in(w, tmp_path, files):
    """Echtes kleines Archiv mit Inbox in der Bibliothek, eingelesen und mit Prüfsummen. files: {Ziel: Quelle}."""
    from dcim_toolbox.archive.checks import sha256
    root = tmp_path.resolve() / "Archiv"
    for target, source in files.items():
        (root / target).parent.mkdir(parents=True, exist_ok=True)
        (root / target).write_bytes(source.read_bytes())
    entry = store.register(w.catalog, str(root), "U", "1", "dip", "{jahr}/{monat}")
    store.set_sorting(w.catalog, entry.id, "_import", "")
    w.catalog.add_root(str(root))
    w.start_index()
    wait_for(lambda: not w._indexing)
    store.save(w.catalog, entry.id, 1.0, "dip", [], True, True, {}, [
        store.Entry(os.path.relpath(p, root), size, mtime, sha256(p, size, mtime), ())
        for p, size, mtime, *_ in w.catalog.in_archive(str(root))])
    return root, entry


def test_import_page_shows_tabs(window, folder, tmp_path):  # noqa: F811
    w = window
    root, entry = archive_in(w, tmp_path, {
        "2021/05/a.jpg": folder / "Bild 5.jpg", "_import/kopie.jpg": folder / "Bild 5.jpg",
        "_import/neu.jpg": folder / "Bild 10.jpg"})

    section = w._library.topLevelItem(1)
    assert section.data(0, Qt.ItemDataRole.UserRole)[0] == "import"
    w._library_clicked(section)
    wait_for(lambda: names(w) == ["neu.jpg"])
    assert w._import_bar.isVisibleTo(w) and w._heading.text() == "Import"
    assert [b.text().split()[-1] for b in w._import_tabs.values()] == ["1", "1", "0"]
    assert w.model.items[0].note == "2022/05"
    w._import_tabs[inbox.KNOWN].click()
    wait_for(lambda: names(w) == ["kopie.jpg"])
    assert "2021/05/a.jpg" in w.model.items[0].hint
    w._import_tabs[inbox.UNCLEAR].click()
    wait_for(lambda: not names(w) and "nichts zu klären" in w.grid.empty_text)
    w._import_tabs[inbox.KNOWN].toggle()  # so schalten die Bedienungshilfen um, ohne Klick
    wait_for(lambda: names(w) == ["kopie.jpg"])
    os.remove(root / "2021/05/a.jpg")  # nach dem Abgleich zählt die Kopie im Archiv nicht mehr
    w.start_index()
    wait_for(lambda: not w._indexing and w._loading == 0 and not names(w))
    store.set_sorting(w.catalog, entry.id, "Woanders", "")
    w.reload()  # keine Inbox mehr: gewöhnlicher Ordner
    wait_for(lambda: sorted(names(w)) == ["kopie.jpg", "neu.jpg"])
    assert not w._import_bar.isVisibleTo(w)


def test_whole_shots_stay_together(tmp_path):
    s = Setup(tmp_path)
    raw, jpg, other = (s.add(f"_import/{name}", name) for name in ("A.raf", "A.jpg", "B.jpg"))
    s.check()
    assert sorted(inbox.whole_shots(inbox.split(s.catalog, s.id), [raw])) == sorted([raw, jpg])


def test_sorting_from_the_import_page(window, folder, tmp_path, monkeypatch):  # noqa: F811
    from PySide6.QtWidgets import QMessageBox
    from dcim_toolbox.archive import registry
    w = window
    root, entry = archive_in(w, tmp_path, {
        "2021/05/a.jpg": folder / "Bild 5.jpg", "_import/kopie.jpg": folder / "Bild 5.jpg",
        "_import/Karte/neu.jpg": folder / "Bild 10.jpg", "_import/drei.jpg": folder / "Bild 15.jpg"})
    w.show()
    monkeypatch.setattr(registry, "system_probe", lambda r: registry.Volume("/dev/x", "apfs", str(tmp_path), "U", True))
    with w.catalog._write() as db:  # die echte Kennung des Ordners
        db.execute("UPDATE archives SET inode=?", (str(os.stat(root).st_ino),))
    asked, answer = [], [False]
    monkeypatch.setattr(QMessageBox, "exec", lambda box: asked.append((box.text(), box.informativeText())))
    monkeypatch.setattr(QMessageBox, "clickedButton", lambda box: box.defaultButton() if answer[0] else None)
    w.show_library(("import", str(root / "_import")))
    wait_for(lambda: sorted(names(w)) == ["drei.jpg", "neu.jpg"])
    assert w._sort_in.isVisibleTo(w) and w._sort_in.text() == "Alle einsortieren …"
    w.grid.select_paths([str(root / "_import/Karte/neu.jpg")])
    assert w._sort_in.text() == "1 einsortieren …"

    # Abgelehnt: nichts passiert
    w._sort_in.click()
    assert w._sorting_in == "plan" and w._sort_in.text() == "Abbrechen"
    w.undo_move()  # wartet, solange einsortiert wird
    assert not asked
    wait_for(lambda: asked and not w._sorting_in)
    assert asked[0][0].startswith("1 Datei ") and "2022/05: 1" in asked[0][1]
    assert (root / "_import/Karte/neu.jpg").exists() and w._sort_in.text() == "1 einsortieren …"

    # Zugestimmt: verschoben, leerer Ordner weg, die Inbox bleibt, Angaben ziehen mit
    answer[0] = True
    w.catalog.set_rating([str(root / "_import/Karte/neu.jpg")], 4)
    w._sort_in.click()
    wait_for(lambda: not w._sorting_in and (root / "2022/05/neu.jpg").exists() and names(w) == ["drei.jpg"])
    assert not (root / "_import/Karte").exists() and (root / "_import/kopie.jpg").exists()
    moved = str(root / "2022/05/neu.jpg")
    assert w.catalog.info([moved])[moved].rating == 4 and moved in w.catalog.gallery_paths()

    # Zurücknehmen bringt sie zurück auf die Seite
    w.undo_move()
    wait_for(lambda: sorted(names(w)) == ["drei.jpg", "neu.jpg"])
    assert (root / "_import/Karte/neu.jpg").exists() and not (root / "2022/05/neu.jpg").exists()

    # Abbrechen beim Lesen: keine Rückfrage, nichts verschoben
    w.grid.clearSelection()
    before = len(asked)
    w._sort_in.click()
    w._sort_in.click()
    wait_for(lambda: not w._sorting_in)
    assert len(asked) == before and (root / "_import/drei.jpg").exists()
    # Unter „Zu klären“ gibt es den Knopf nicht
    w._import_tabs[inbox.UNCLEAR].click()
    wait_for(lambda: names(w) == [])
    assert not w._sort_in.isVisibleTo(w)


def test_sorting_reports_what_stays(window, folder, tmp_path, monkeypatch):  # noqa: F811
    """Was der Plan erst beim Lesen erkennt, steht in der Zusammenfassung; geht gar nichts, wird nur gemeldet."""
    from PySide6.QtWidgets import QMessageBox
    w = window
    root, entry = archive_in(w, tmp_path, {"_import/neu.jpg": folder / "Bild 10.jpg"})
    asked = []
    monkeypatch.setattr(QMessageBox, "exec", lambda box: asked.append((box.text(), box.informativeText())))
    plan = sorting.Plan(entry, [sorting.Row(str(root / "_import/neu.jpg"), None, sorting.NO_DATE)])
    assert not w._confirm_sort_in(plan)
    assert "nichts einsortieren" in asked[0][0] and "Ohne Aufnahmedatum: 1" in asked[0][1]


@pytest.fixture
def real(tmp_path):
    """Archiv mit echten Prüfsummen; discard(…) legt in einen Ordner statt in den Papierkorb."""
    from dcim_toolbox.archive import registry
    from dcim_toolbox.archive.checks import sha256
    s = Setup(tmp_path)
    with s.catalog._write() as db:
        db.execute("UPDATE archives SET inode=?", (str(os.stat(s.root).st_ino),))
    s.trashed = []

    def check():
        store.save(s.catalog, s.id, 1.0, "dip", [], True, True, {}, [
            store.Entry(os.path.relpath(p, s.root), size, mtime, sha256(p, size, mtime), ())
            for p, size, mtime, *_ in s.catalog.in_archive(str(s.root))])

    def trash(path):
        os.remove(path)
        s.trashed.append(os.path.basename(path))
        return True

    def discard(rows=None, trash=trash, **kw):
        rows = inbox.split(s.catalog, s.id).tabs[inbox.KNOWN] if rows is None else rows
        result = inbox.discard(s.catalog, s.id, rows, [], trash, probe=lambda r: registry.Volume(
            "/dev/x", "apfs", str(tmp_path), "U", True), **kw)
        return [os.path.basename(p) for p in result.done], {os.path.basename(p): why for p, why in result.stayed}

    s.check, s.trash, s.discard = check, trash, discard
    return s


def test_discard_only_what_is_still_the_same(real):
    s = real
    kept = s.add("2020/01/a.jpg", "gleich")
    copy = s.add("_import/a.jpg", "gleich")
    s.add("2020/01/b.jpg", "vorher1")
    changed = s.add("_import/b.jpg", "vorher1")
    lost = s.add("2020/01/c.jpg", "geht weg")
    s.add("_import/c.jpg", "geht weg")
    s.add("_import/neu.jpg", "nur hier")
    s.catalog.set_rating([copy], 4)
    s.catalog.add_tags([copy], ["Stadt"])
    s.check()
    rows = inbox.split(s.catalog, s.id)
    # Gleiche Größe und Zeit, anderer Inhalt: Das merkt nur das neue Lesen
    before = os.stat(changed)
    open(changed, "w").write("nachher")
    os.utime(changed, ns=(before.st_atime_ns, before.st_mtime_ns))
    os.remove(lost)  # die Kopie im Archiv fehlt inzwischen
    done, stayed = s.discard([row for tab in rows.tabs.values() for row in tab])
    assert done == ["a.jpg"] == s.trashed and stayed == {"b.jpg": inbox.CHANGED, "c.jpg": inbox.CHANGED}
    assert os.path.exists(kept) and not os.path.exists(copy)
    info = s.catalog.info([kept])[kept]
    assert info.rating == 4 and info.tags == ("Stadt",)
    assert copy in s.catalog.missing()


def test_discard_keeps_the_file_when_the_copy_vanishes_meanwhile(real, monkeypatch):
    s = real
    copy = s.add("2020/01/a.jpg", "gleich")
    single = s.add("_import/a.jpg", "gleich")
    s.check()
    rows = [inbox.Row(single, sorting.ARCHIVED, "2020/01/a.jpg")]
    obstacle = inbox._obstacle

    def vanish(*args):
        result = obstacle(*args)
        os.remove(copy)  # nach dem Vergleich, etwa durch ein abgezogenes Laufwerk
        return result
    monkeypatch.setattr(inbox, "_obstacle", vanish)
    with pytest.raises(OSError):
        s.discard(rows)
    assert os.path.exists(single) and not s.trashed


def test_discard_never_takes_the_only_file(real):
    """Über eine Verknüpfung oder einen harten Link wäre die „Kopie“ dieselbe Datei."""
    s = real
    kept = s.add("2020/01/a.jpg", "gleich")
    (s.root / "_import").mkdir()
    os.symlink(s.root / "2020", s.root / "_import/Link")
    os.link(kept, s.root / "_import/hart.jpg")
    box = s.add("_import/Karte/b.jpg", "gleich")
    os.symlink(s.root / "_import/Karte", s.root / "Zeiger")
    rows = [inbox.Row(str(s.root / "_import/Link/01/a.jpg"), sorting.ARCHIVED, "2020/01/a.jpg"),
            inbox.Row(str(s.root / "_import/hart.jpg"), sorting.ARCHIVED, "2020/01/a.jpg"),
            inbox.Row(box, sorting.ARCHIVED, "Zeiger/b.jpg")]
    done, stayed = s.discard(rows)
    assert not done and set(stayed.values()) == {inbox.SAME_FILE} and not s.trashed and os.path.exists(kept)


def test_discard_keeps_sidecars_and_protected(real):
    from dcim_toolbox.archive import kept
    s = real
    for name in ("a", "b", "c"):
        s.add(f"2020/01/{name}.jpg", name * 5)
        s.add(f"_import/{name}.jpg", name * 5)
    s.add("_import/a.raf", "RAW nur hier")
    (s.root / "2020/01/b.xmp").write_text("gleich")
    (s.root / "_import/b.xmp").write_text("gleich")
    (s.root / "2020/01/c.xmp").write_text("alt")
    (s.root / "_import/c.xmp").write_text("neu")
    (s.root / "_import/a.xmp").write_text("gehört auch zum RAW")
    s.check()
    assert s.split()["a.raf"][1] == sorting.HELD
    done, stayed = s.discard()
    assert done == ["a.jpg", "b.jpg"] and stayed == {"c.jpg": inbox.COMPANION}
    assert s.trashed == ["a.jpg", "b.jpg", "b.xmp"]
    assert s.split()["a.raf"][0] == inbox.NEW  # das RAW wartet nicht mehr auf sein JPG
    s.add("_import/fest/b.jpg", "b" * 5)
    s.check()
    # Schützen geht nur außerhalb der Inbox; der Ordner kann aber erst danach zur Inbox geworden sein
    store.set_sorting(s.catalog, s.id, "Inbox", "")
    kept.keep(s.catalog, s.id, ["_import/fest"])
    store.set_sorting(s.catalog, s.id, "_import", "")
    done, stayed = s.discard()
    assert not done and stayed["b.jpg"] == sorting.KEPT


def test_discard_stops(real):
    s = real
    for name in ("a", "b"):
        s.add(f"2020/01/{name}.jpg", name * 5)
        s.add(f"_import/{name}.jpg", name * 5)
    s.check()
    # Kein Papierkorb: nach der ersten Datei ist Schluss
    assert s.discard(trash=lambda path: False) == ([], {"a.jpg": inbox.NO_TRASH})
    assert s.discard(cancelled=lambda: bool(s.trashed)) == (["a.jpg"], {})
    assert (s.root / "_import/b.jpg").exists()


def test_discarding_from_the_import_page(window, folder, tmp_path, monkeypatch):  # noqa: F811
    from PySide6.QtCore import QFile
    from PySide6.QtWidgets import QMessageBox
    from dcim_toolbox.archive import registry
    w = window
    root, entry = archive_in(w, tmp_path, {
        "2021/05/a.jpg": folder / "Bild 5.jpg", "_import/kopie.jpg": folder / "Bild 5.jpg",
        "2021/05/b.jpg": folder / "Bild 10.jpg", "_import/zwei.jpg": folder / "Bild 10.jpg"})
    (root / ".stfolder").mkdir()
    w.show()
    monkeypatch.setattr(registry, "system_probe", lambda r: registry.Volume("/dev/x", "apfs", str(tmp_path), "U", True))
    with w.catalog._write() as db:
        db.execute("UPDATE archives SET inode=?", (str(os.stat(root).st_ino),))
    monkeypatch.setattr(QFile, "moveToTrash", staticmethod(lambda p: (os.remove(p), True)[1]))
    asked, answer = [], [False]
    monkeypatch.setattr(QMessageBox, "exec", lambda box: asked.append((box.text(), box.informativeText(), box.defaultButton().text())))
    monkeypatch.setattr(QMessageBox, "clickedButton", lambda box: next(
        b for b in box.buttons() if (b.text() == "In den Papierkorb") == answer[0]))
    w.show_library(("import", str(root / "_import")))
    w._import_tabs[inbox.KNOWN].click()
    wait_for(lambda: sorted(names(w)) == ["kopie.jpg", "zwei.jpg"])
    assert w._sort_in.isVisibleTo(w) and w._sort_in.text() == "Alle in den Papierkorb …"
    w.grid.select_paths([str(root / "_import/kopie.jpg")])
    assert w._sort_in.text() == "1 in den Papierkorb …"
    w._sort_in.click()
    assert asked[0][0].startswith("1 Datei ") and "Syncthing" in asked[0][1] and asked[0][2] != "In den Papierkorb"
    assert not w._sorting_in and (root / "_import/kopie.jpg").exists()
    answer[0] = True
    w._sort_in.click()
    assert w._sorting_in == "trash" and w._sort_in.text() == "Abbrechen" and w._wait_for_moves()
    wait_for(lambda: not w._sorting_in and names(w) == ["zwei.jpg"])
    assert not (root / "_import/kopie.jpg").exists() and (root / "2021/05/a.jpg").exists()
    assert (root / "_import/zwei.jpg").exists() and w._import_tabs[inbox.KNOWN].text().endswith("1")
