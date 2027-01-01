"""Angaben ohne erreichbare Datei, auch für eine Kopie neben dem Original auf einem fehlenden Laufwerk."""

import os
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image

from dcim_toolbox import catalog as catalog_module
from dcim_toolbox import indexer, iptc_templates, metadata, volumes, workflows
from dcim_toolbox.catalog import Catalog
from dcim_toolbox.ml import Face
from dcim_toolbox.workflows import Step

# Ordnen fragt nur Größe und Zeit ab: Der Inhalt ist hier gleichgültig.
NAMES = ["a.jpg", "film.mp4"]

XMP = """<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">
<rdf:Description xmlns:xmp="http://ns.adobe.com/xap/1.0/" xmlns:dc="http://purl.org/dc/elements/1.1/" xmp:Rating="4">
<dc:creator><rdf:Seq><rdf:li>Anna Muster</rdf:li></rdf:Seq></dc:creator></rdf:Description></rdf:RDF></x:xmpmeta>"""


def exif():
    found = Image.Exif()
    found[0x010F], found[0x0110] = "FUJIFILM", "X-T5"
    return found.tobytes()


@pytest.fixture
def catalog(tmp_path):
    c = Catalog(tmp_path / "catalog.db")
    # Bei einem Rückfall in die Endlosschleife soll der Test fehlschlagen, nicht hängen.
    real, calls = c._look_up, []

    def look_up(*args, **kwargs):
        calls.append(args)
        if len(calls) > 200:
            pytest.fail("Endlosschleife beim Eintragen")
        return real(*args, **kwargs)
    c._look_up = look_up
    yield c
    c.close()


@pytest.fixture
def drive(tmp_path, monkeypatch):
    """Ein nachgestelltes Laufwerk: „Abziehen“ benennt den Ordner um und nimmt es aus der Liste."""
    mount = tmp_path / "platte"
    mount.mkdir()
    away = tmp_path / "abgezogen"
    state = SimpleNamespace(mount=str(mount), connected=True, asked=0)

    def mounted():
        return {"/": ("apfs", "disk1")} | ({str(mount): ("exfat", "disk9")} if state.connected else {})

    def locate(path, mounts, system=""):
        if path.startswith(str(mount) + os.sep):
            return volumes.Volume(str(mount), "Platte", "external", connected=str(mount) in mounts)
        return volumes.Volume("/", "System", "internal")

    def connected(path, system):
        state.asked += 1
        return not path.startswith(str(mount) + os.sep) or state.connected

    def unplug():
        mount.rename(away)
        state.connected = False

    def plug():
        away.rename(mount)
        state.connected = True

    monkeypatch.setattr(volumes, "mounted", mounted)
    monkeypatch.setattr(volumes, "locate", locate)
    monkeypatch.setattr(volumes, "connected", connected)
    state.unplug, state.plug = unplug, plug
    return state


def make(path, content=b"bild", stamp=1_700_000_000):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    os.utime(path, (stamp, stamp))
    return str(path)


def row(catalog, path):
    found = catalog._all("SELECT id,rating,label,turn,missing_since FROM files WHERE path=?", (path,))
    return found[0] if found else None


def template(catalog, path):
    changes = iptc_templates.plan(catalog, [path], {"creator": "Anna Muster"})
    assert changes
    catalog.apply_iptc_template(changes)


ACTIONS = {
    "rating": (lambda c, p: c.set_rating([p], 4), lambda c, p: c.info([p])[p].rating == 4),
    "label": (lambda c, p: c.set_label([p], 2), lambda c, p: c.info([p])[p].label == 2),
    "turn": (lambda c, p: c.turn([p], "right"), lambda c, p: p in c.turns()),
    "tags": (lambda c, p: c.add_tags([p], ["Reise"]), lambda c, p: c.info([p])[p].tags == ("Reise",)),
    "text": (lambda c, p: c.set_text([p], "title", "Meer"), lambda c, p: c.texts([p])[p]["title"] == "Meer"),
    "stars_as_text": (lambda c, p: c.set_text([p], "imageRating", "3"), lambda c, p: c.info([p])[p].rating == 3),
    "template": (template, lambda c, p: c.texts([p])[p]["creator"] == "Anna Muster"),
    "xmp": (lambda c, p: c.apply_xmp(p, {"imageRating": "5", "keywords": ["Reise"]}),
            lambda c, p: c.info([p])[p].rating == 5 and c.info([p])[p].tags == ("Reise",)),
    "keep": (lambda c, p: c.keep_all([p, p + ".2"]), lambda c, p: frozenset((p, p + ".2")) in c.kept_pairs()),
    "album": (lambda c, p: c.add_to_album(c.create_album("Urlaub"), [p]), lambda c, p: c.info([p])[p].in_album),
    "person": (lambda c, p: c.add_person_to(p, "Anna"), lambda c, p: [n for _, n in c.persons_in(p)] == ["Anna"]),
    "inherit": (lambda c, p: c.inherit_notes(p, [p + ".2"]), lambda c, p: c.info([p])[p].rating == 1),
}


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize("action", ACTIONS)
@pytest.mark.parametrize("hidden", [False, True])
def test_notes_without_the_file(tmp_path, catalog, drive, name, action, hidden):
    path = make(tmp_path / "platte" / name)
    other = make(tmp_path / "platte" / (name + ".2"), b"anderes")
    catalog.ensure(path)
    catalog.ensure(other)
    if action == "inherit":
        catalog.set_rating([other], 1)
    drive.unplug()
    if hidden:
        catalog.set_missing([path])
    do, done = ACTIONS[action]
    do(catalog, path)
    assert done(catalog, path)
    assert (row(catalog, path)[4] is not None) == hidden  # ohne Datei bleibt er ausgeblendet


def test_notes_reveal_a_hidden_file_that_is_back(tmp_path, catalog):
    path = make(tmp_path / "a.jpg")
    catalog.ensure(path)
    catalog.set_missing([path])
    catalog.set_rating([path], 2)
    assert row(catalog, path)[4] is None


def test_unknown_missing_file_writes_nothing(tmp_path, catalog):
    known = make(tmp_path / "a.jpg")
    catalog.ensure(known)
    with pytest.raises(OSError):
        catalog.set_rating([known, str(tmp_path / "fehlt.jpg")], 5)
    assert row(catalog, known)[1] == 0
    with pytest.raises(OSError):
        catalog.add_person_to(str(tmp_path / "fehlt.jpg"), "Anna")
    assert not catalog._all("SELECT 1 FROM persons")


def test_no_file_access_under_the_lock(tmp_path, catalog, drive, monkeypatch):
    original = make(tmp_path / "platte" / "a.jpg")
    catalog.set_rating([original], 3)
    known = make(tmp_path / "b.jpg", b"b")
    catalog.ensure(known)
    hidden = make(tmp_path / "c.jpg", b"cc")
    catalog.ensure(hidden)
    catalog.set_missing([hidden])
    drive.unplug()
    copy = make(tmp_path / "kopie" / "a.jpg")
    new = make(tmp_path / "d.jpg", b"ddd")
    album = catalog.create_album("Urlaub")
    steps = (Step("album", album), Step("tag", "Ablauf"))

    inside = []

    def watch(module, name):
        real = getattr(module, name)

        def wrapper(*args, **kwargs):
            if catalog._depth:
                inside.append((name, args))
            return real(*args, **kwargs)
        monkeypatch.setattr(module, name, wrapper)

    for module, name in ((os, "stat"), (os, "lstat"), (volumes, "mounted"), (volumes, "system_name"),
                         (volumes, "connected"), (os.path, "ismount")):
        watch(module, name)
    paths = [copy, known, hidden, new]
    catalog.set_rating(paths, 1)
    catalog.set_label(paths, 1)
    catalog.turn(paths, "left")
    catalog.add_tags(paths, ["x"])
    catalog.set_text(paths, "title", "t")
    catalog.apply_xmp(copy, {"keywords": ["y"]})
    catalog.keep_all(paths)
    catalog.add_to_album(album, paths)
    catalog.add_person_to(new, "Anna")
    catalog.inherit_notes(known, [copy])
    template(catalog, new)
    fresh = make(tmp_path / "e.jpg", b"eeee")
    preview = catalog.preview_workflow((fresh,), steps)
    assert catalog.execute_workflow((fresh,), steps, preview)
    second = make(tmp_path / "kopie2" / "a.jpg")
    catalog.ensure(second)
    assert inside == []
    assert catalog.info([fresh])[fresh].tags == ("Ablauf",)


def fill(catalog, path, other):
    """Jede Art von Angabe einmal."""
    catalog.set_rating([path], 5)
    catalog.set_label([path], 3)
    catalog.turn([path], "right")
    catalog.add_tags([path], ["Reise"])
    catalog.remove_tag([path], "fort")
    catalog.set_text([path], "title", "Meer")
    album = catalog.create_album("Urlaub")
    catalog.add_to_album(album, [path])
    file_id = catalog.ensure(path)
    catalog.save_suggestions(file_id, [("dog", .9), ("cat", .8)])
    catalog.reject_suggestion([path], "cat")
    catalog.save_place(file_id, "Rom", "Latium", "Italien")
    with catalog._write() as db:
        db.execute("INSERT INTO placed VALUES(?,41.9,12.5)", (file_id,))
        db.execute("INSERT INTO retimed VALUES(?,?,?,?,0,'')",
                   (file_id, "2025-03-07 10:00:00", "2025-03-07 03:00:00", "+07:00"))
        db.execute("UPDATE files SET taken='2025-03-07 10:00:00',lat=41.9,lon=12.5 WHERE id=?", (file_id,))
    vectors = np.eye(512, dtype=np.float32)
    catalog.save_faces(file_id, [Face((.1, .1, .2, .2), .9, vectors[0]), Face((.5, .1, .2, .2), .9, vectors[1])])
    faces = [r[0] for r in catalog._all("SELECT id FROM faces WHERE file_id=? ORDER BY x", (file_id,))]
    person = catalog.create_person(faces[:1])
    catalog.rename_person(person, "Anna")
    rejected = catalog.create_person(faces[1:])
    catalog.reject_faces(rejected, [path])
    catalog.add_person_to(path, "Ben")  # von Hand
    catalog.keep_all([path, other])


def everything(catalog, path):
    """Alle Angaben eines Eintrags ohne seine Nummer und seinen Pfad."""
    file_id = catalog._all("SELECT id FROM files WHERE path=?", (path,))[0][0]
    columns = [r[1] for r in catalog._all("PRAGMA table_info(files)") if r[1] not in ("id", "path")]
    result = {"files": catalog._all(f"SELECT {','.join(columns)} FROM files WHERE id=?", (file_id,))}
    for (table,) in catalog._all("SELECT name FROM sqlite_master WHERE type='table'"):
        names = [r[1] for r in catalog._all(f"PRAGMA table_info({table})")]
        if "file_id" in names:
            names = [n for n in names if n not in ("id", "file_id")]
            result[table] = sorted(catalog._all(f"SELECT {','.join(names)} FROM {table} WHERE file_id=?", (file_id,)),
                                   key=repr)
    result["kept"] = {next(iter(pair - {path})) for pair in catalog.kept_pairs() if path in pair}
    return result


@pytest.mark.parametrize("name", NAMES)
def test_copy_beside_a_missing_drive_gets_its_own_entry(tmp_path, catalog, drive, name):
    original = make(tmp_path / "platte" / name)
    other = make(tmp_path / "platte" / "x.jpg", b"x")
    catalog.ensure(other)
    fill(catalog, original, other)
    before = everything(catalog, original)
    assert all(before.values())
    drive.unplug()
    copy = make(tmp_path / "bibliothek" / name)
    catalog.ensure(copy)
    assert everything(catalog, original) == before
    assert everything(catalog, copy) == before
    assert row(catalog, copy)[4] is None

    catalog.set_rating([copy], 1)
    catalog.add_tags([copy], ["Neu"])
    catalog.set_text([copy], "title", "Berg")
    assert everything(catalog, original) == before
    catalog.set_label([original], 4)
    assert row(catalog, copy)[2] == 3

    drive.plug()
    original_id = row(catalog, original)[0]
    assert catalog.ensure(original) == original_id != row(catalog, copy)[0]
    assert catalog.info([original])[original].rating == 5
    assert catalog.info([original])[original].tags == ("Reise",)


def test_rating_a_new_copy_keeps_the_original(tmp_path, catalog, drive):
    original = make(tmp_path / "platte" / "a.jpg")
    catalog.set_rating([original], 5)
    drive.unplug()
    copies = [make(tmp_path / folder / "a.jpg") for folder in ("eins", "zwei")]
    catalog.add_tags(copies, ["neu"])
    assert [row(catalog, p)[1] for p in (original, *copies)] == [5, 5, 5]
    assert catalog.info([original])[original].tags == ()


def test_unreadable_mount_list_keeps_the_original(tmp_path, catalog, monkeypatch):
    # Echte Bestimmung des Laufwerks: ein Pfad unter /Volumes, den es nicht gibt, und eine unlesbare Liste
    source = make(tmp_path / "a.jpg")
    catalog.set_rating([source], 5)
    gone = "/Volumes/DCIM Toolbox Test nicht vorhanden/a.jpg"
    catalog.moved(source, gone)
    monkeypatch.setattr(volumes, "mounted", dict)
    copy = make(tmp_path / "kopie" / "a.jpg")
    catalog.ensure(copy)
    assert row(catalog, gone)[1] == row(catalog, copy)[1] == 5


def test_other_errors_keep_the_original(tmp_path, catalog, monkeypatch):
    original = make(tmp_path / "gesperrt" / "a.jpg")
    catalog.set_rating([original], 5)
    real = os.lstat

    def lstat(path, *args, **kwargs):
        if str(path) == original:
            raise PermissionError(path)
        return real(path, *args, **kwargs)
    monkeypatch.setattr(os, "lstat", lstat)
    copy = make(tmp_path / "kopie" / "a.jpg")
    catalog.ensure(copy)
    assert row(catalog, original)[1] == row(catalog, copy)[1] == 5


def test_which_entry_moves(tmp_path, catalog, drive):
    original = make(tmp_path / "platte" / "a.jpg")
    catalog.set_rating([original], 5)
    # Original da: ein leerer neuer Eintrag, nach Laufwerken wird dafür nicht gefragt
    local = make(tmp_path / "lokal" / "a.jpg")
    drive.asked = 0
    catalog.ensure(local)
    assert row(catalog, local)[1] == 0 and drive.asked == 0
    catalog.set_label([local], 2)
    # Nachweislich verschoben geht vor fehlendem Laufwerk
    drive.unplug()
    target = make(tmp_path / "neu" / "a.jpg")
    old_id = row(catalog, local)[0]
    os.remove(local)
    assert catalog.ensure(target) == old_id
    assert row(catalog, local) is None and row(catalog, original)[1] == 5
    # Als fehlend Vermerktes wandert auch ohne Laufwerk
    os.remove(target)
    catalog.forget_kept_pairs()
    catalog.set_missing([original, target])
    catalog.set_present([target])
    with catalog._write() as db:
        db.execute("DELETE FROM files WHERE path=?", (target,))
    again = make(tmp_path / "wieder" / "a.jpg")
    original_id = row(catalog, original)[0]
    assert catalog.ensure(again) == original_id
    assert row(catalog, original) is None


def test_change_between_look_up_and_lock(tmp_path, catalog, monkeypatch):
    old = make(tmp_path / "a.jpg")
    catalog.set_rating([old], 3)
    elsewhere = str(tmp_path / "b.jpg")
    real = catalog._look_up
    calls = []

    def look_up(paths, always=False):
        found = real(paths, always)
        if not calls:
            os.rename(old, elsewhere)
            catalog.moved(old, elsewhere)
        calls.append(found)
        return found
    monkeypatch.setattr(catalog, "_look_up", look_up)
    with pytest.raises(OSError):  # unter der Sperre nicht mehr da: noch einmal nachgesehen
        catalog.set_label([old], 2)
    assert len(calls) == 1
    assert row(catalog, elsewhere)[1:3] == (3, 0)


def test_workflow_refuses_when_an_entry_vanishes_before_the_lock(tmp_path, catalog, monkeypatch):
    path = make(tmp_path / "a.jpg")
    catalog.ensure(path)
    steps = (Step("tag", "Ablauf"),)
    preview = catalog.preview_workflow((path,), steps)
    real = catalog._look_up

    def look_up(paths, always=False):
        found = real(paths, always)
        catalog.moved(path, str(tmp_path / "b.jpg"))
        return found
    monkeypatch.setattr(catalog, "_look_up", look_up)
    monkeypatch.setattr(catalog, "_workflow_preview", lambda *args: preview)
    assert not catalog.execute_workflow((path,), steps, preview)
    assert catalog.all_tags() == []


def test_ensure_needs_the_file(tmp_path, catalog):
    path = make(tmp_path / "a.jpg")
    catalog.ensure(path)
    os.remove(path)
    with pytest.raises(OSError):
        catalog.ensure(path)
    catalog.set_missing([path])
    with pytest.raises(OSError):
        catalog.ensure(path)
    assert row(catalog, path)[4] is not None


@pytest.mark.parametrize("moment", ["before reading", "while reading"])
def test_drive_pulled_during_indexing_loses_nothing(tmp_path, catalog, drive, monkeypatch, moment):
    library = tmp_path / "platte"
    names = ["a.jpg", "20200102_030405.jpg", "alt.jpg"]
    paths = []
    for number, name in enumerate(names):
        paths.append(str(library / name))
        Image.new("RGB", (40 + number, 30), "red").save(paths[-1], exif=exif())
        Path(paths[-1]).with_suffix(".xmp").write_text(XMP)
    old = paths[2]  # schon erfasst, Kameradaten noch einmal zu lesen, Bildtexte aus der Datei vorhanden
    catalog.save_file_texts(catalog.ensure(old), {"creator": "Anna Muster"})
    catalog.add_root(str(library))

    if moment == "before reading":  # nach dem Prüfen aller Dateien, vor dem Einlesen
        real = indexer._index_file

        def index_file(*args):
            if drive.connected:
                drive.unplug()
            return real(*args)
        monkeypatch.setattr(indexer, "_index_file", index_file)
    else:
        real = metadata.read

        def read(path):
            if drive.connected:
                drive.unplug()
            return real(path)
        monkeypatch.setattr(metadata, "read", read)

    def run():
        indexer.run(catalog, tmp_path / "models", lambda *a: None, lambda: False)

    run()
    assert catalog.texts([old])[old]["creator"] == "Anna Muster"
    assert not catalog._all("SELECT 1 FROM files WHERE camera IS NOT NULL OR meta_done=1 OR xmp_flags!=0")

    monkeypatch.undo()
    drive.plug()
    run()
    for path in paths:
        assert catalog.info([path])[path].rating == 4, path
        assert catalog.texts([path])[path]["creator"] == "Anna Muster", path
        assert catalog._all("SELECT camera,meta_done FROM files WHERE path=?", (path,)) == [("FUJIFILM X-T5", 1)]
        assert catalog._all("SELECT dhash FROM files WHERE path=?", (path,))[0][0] is not None


@pytest.mark.parametrize("unplugged", [False, True])
@pytest.mark.parametrize("through_workflow", [False, True])
def test_template_never_replaces_unseen_texts(tmp_path, catalog, drive, unplugged, through_workflow):
    original = make(tmp_path / "platte" / "a.jpg")
    catalog.set_text([original], "creator", "Eigene")
    copy = str(tmp_path / "neu" / "a.jpg")
    if unplugged:
        drive.unplug()
        make(Path(copy))
    else:
        os.renames(original, copy)
        make(tmp_path / "platte" / "bleibt.jpg", b"x")
    values = {"creator": "Vorlage"}
    steps = (Step("iptc", workflows.dump_template("T", values)),)
    if through_workflow:
        preview = catalog.preview_workflow((copy,), steps)
        assert preview.effects[0].changes[0].before == ""
        assert not catalog.execute_workflow((copy,), steps, preview)
        again = catalog.preview_workflow((copy,), steps)
        assert again.effects[0].changes[0].before == "Eigene"
        assert catalog.texts([copy])[copy]["creator"] == "Eigene"
        assert catalog.execute_workflow((copy,), steps, again)
    else:
        changes = iptc_templates.plan(catalog, [copy], values)
        assert changes[0].before == ""
        with pytest.raises(ValueError):
            catalog.apply_iptc_template(changes)
        assert catalog.texts([copy])[copy]["creator"] == "Eigene"
        again = iptc_templates.plan(catalog, [copy], values)
        assert again[0].before == "Eigene"
        catalog.apply_iptc_template(again)
    assert catalog.texts([copy])[copy]["creator"] == "Vorlage"


WAYS = {
    "rating": lambda c, p: c.set_rating(p, 3),
    "label": lambda c, p: c.set_label(p, 2),
    "turn": lambda c, p: c.turn(p, "right"),
    "tags": lambda c, p: c.add_tags(p, ["x"]),
    "text": lambda c, p: c.set_text(p, "title", "Meer"),
    "stars_as_text": lambda c, p: c.set_text(p, "imageRating", "3"),
    "album": lambda c, p: c.add_to_album(c.create_album("Urlaub"), p),
    "keep": lambda c, p: c.keep_all(p),
}


def moved_away(tmp_path, catalog, hidden):
    old = make(tmp_path / "alt" / "a.jpg")
    catalog.set_label([old], 5)
    new = make(tmp_path / "neu" / "a.jpg")
    os.remove(old)
    if hidden:
        catalog.set_missing([old])
    return old, new, row(catalog, old)[0]


def assert_one_entry(catalog, new, file_id):
    assert catalog._all("SELECT id,path,missing_since FROM files") == [(file_id, new, None)]


@pytest.mark.parametrize("hidden", [False, True])
@pytest.mark.parametrize("order", [1, -1])
@pytest.mark.parametrize("way", WAYS)
def test_old_and_new_path_together(tmp_path, catalog, way, order, hidden):
    old, new, file_id = moved_away(tmp_path, catalog, hidden)
    paths = [new, old][::order]
    result = WAYS[way](catalog, paths)
    assert_one_entry(catalog, new, file_id)
    info = catalog.info([new])[new]
    if way == "turn":
        assert result == {old: 1, new: 1} and catalog.turns() == {new: 1}
    elif way in ("rating", "stars_as_text"):
        assert info.rating == 3
    elif way == "label":
        assert info.label == 2
    elif way == "tags":
        assert info.tags == ("x",)
    elif way == "text":
        assert catalog.texts([new])[new]["title"] == "Meer"
    elif way == "album":
        assert info.in_album and catalog._all("SELECT COUNT(*) FROM album_files") == [(1,)]
    else:
        assert catalog.kept_pairs() == set()


def test_same_path_twice_turns_once(tmp_path, catalog):
    path = make(tmp_path / "a.jpg")
    assert catalog.turn([path, path], "right") == {path: 1}
    assert catalog.turns() == {path: 1}


@pytest.mark.parametrize("hidden", [False, True])
@pytest.mark.parametrize("order", [1, -1])
@pytest.mark.parametrize("own", ["", "Eigene", "Vorlage"])
def test_template_with_old_and_new_path(tmp_path, catalog, own, order, hidden):
    old = make(tmp_path / "alt" / "a.jpg")
    catalog.set_text([old], "creator", own) if own else catalog.ensure(old)
    new = make(tmp_path / "neu" / "a.jpg")
    os.remove(old)
    if hidden:
        catalog.set_missing([old])
    file_id = row(catalog, old)[0]
    changes = iptc_templates.plan(catalog, [new, old][::order], {"creator": "Vorlage"})
    catalog.apply_iptc_template(changes)
    assert_one_entry(catalog, new, file_id)
    assert catalog.texts([new])[new]["creator"] == "Vorlage"


@pytest.mark.parametrize("hidden", [False, True])
@pytest.mark.parametrize("order", [1, -1])
def test_workflow_with_old_and_new_path(tmp_path, catalog, order, hidden):
    old, new, file_id = moved_away(tmp_path, catalog, hidden)
    album = catalog.create_album("Urlaub")
    steps = (Step("album", album), Step("tag", "x"),
             Step("iptc", workflows.dump_template("T", {"creator": "Vorlage"})))
    paths = (new, old)[::order]
    preview = catalog.preview_workflow(paths, steps)
    assert catalog.execute_workflow(paths, steps, preview)
    assert_one_entry(catalog, new, file_id)
    info = catalog.info([new])[new]
    assert info.tags == ("x",) and info.in_album and catalog.texts([new])[new]["creator"] == "Vorlage"


@pytest.mark.parametrize("order", [(0, 1, 2), (2, 0, 1), (0, 2, 1), (2, 1, 0)])
def test_several_new_files_for_one_entry(tmp_path, catalog, order):
    old, first, file_id = moved_away(tmp_path, catalog, False)
    second = make(tmp_path / "neu2" / "a.jpg")
    paths = [[first, second, old][i] for i in order]
    result = catalog.turn(paths, "right")
    assert result == {first: 1, second: 1, old: 1}
    # Der alte Eintrag wandert zur ersten neuen Datei der Liste, die andere bekommt einen eigenen
    winner = next(p for p in paths if p != old)
    assert row(catalog, winner)[:3] == (file_id, 0, 5)
    assert sorted(catalog._all("SELECT path,turn FROM files")) == sorted([(first, 1), (second, 1)])


def test_retries_are_limited(tmp_path, catalog, monkeypatch):
    first, second = make(tmp_path / "a.jpg"), make(tmp_path / "b.jpg", b"bb")
    real, attempts = catalog._file_id, []

    def file_id(db, path, found, listed):
        if path == second:
            attempts.append(path)
            raise catalog_module._Stale
        return real(db, path, found, listed)
    monkeypatch.setattr(catalog, "_file_id", file_id)
    with pytest.raises(OSError, match="mehrmals geändert"):
        catalog.set_rating([first, second], 3)
    assert len(attempts) == catalog_module.ATTEMPTS
    assert not catalog._all("SELECT 1 FROM files")


def test_a_brief_change_by_another_thread_passes(tmp_path, catalog, monkeypatch):
    path = make(tmp_path / "a.jpg")
    catalog.ensure(path)
    real = catalog._look_up
    calls = []

    def look_up(paths, always=False):
        found = real(paths, always)
        if not calls:  # der Eintrag verschwindet zwischen Nachsehen und Sperre
            with catalog._write() as db:
                db.execute("DELETE FROM files")
        calls.append(found)
        return found
    monkeypatch.setattr(catalog, "_look_up", look_up)
    catalog.set_rating([path], 3)
    assert len(calls) == 2 and row(catalog, path)[1] == 3
