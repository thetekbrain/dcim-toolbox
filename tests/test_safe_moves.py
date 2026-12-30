"""Sicheres Verschieben mit Journal, Wiederanlauf und Rücknahme (remediation.moves), übertragen aus Revisor."""

import errno
import os
import unicodedata
from dataclasses import replace

import pytest

from dcim_toolbox import sidecars
from dcim_toolbox.remediation import moves
from dcim_toolbox.remediation.moves import Identity, Journal


class Log:
    def __init__(self):
        self.calls = []

    def __call__(self, old, new):
        self.calls.append((old, new))


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return str(path)


@pytest.fixture
def across(monkeypatch):
    """Simuliert ein anderes Laufwerk: Umbenennen zwischen verschiedenen Ordnern scheitert mit EXDEV."""
    real = moves.rename_exclusive

    def rename(source, target):
        if os.path.dirname(source) != os.path.dirname(target):
            raise OSError(errno.EXDEV, os.strerror(errno.EXDEV))
        real(source, target)

    monkeypatch.setattr(moves, "rename_exclusive", rename)


def test_moves_create_folders_and_never_overwrite(tmp_path):
    journal_dir = tmp_path / "Journale"
    a = write(tmp_path / "in" / "a.jpg", "a")
    b = write(tmp_path / "in" / "b.jpg", "b")
    taken = write(tmp_path / "out" / "2025" / "b.jpg", "schon da")
    log = Log()
    done, errors, path = moves.run([(a, str(tmp_path / "out/2025/03/a.jpg")), (b, taken)], log, journal_dir)
    assert done == [(a, str(tmp_path / "out/2025/03/a.jpg"))] and log.calls == done
    assert [p for p, _ in errors] == [b] and "existiert bereits" in errors[0][1]
    assert (tmp_path / "out/2025/03/a.jpg").read_text() == "a"
    assert (tmp_path / "out/2025/b.jpg").read_text() == "schon da" and os.path.exists(b)
    with Journal(path) as journal:
        steps = [(s.op, os.path.relpath(s.target, tmp_path), s.state) for s in journal.steps()]
    assert steps == [("mkdir", "out/2025/03", "done"), ("move", "out/2025/03/a.jpg", "done")]
    assert oct(journal_dir.stat().st_mode & 0o777) == "0o700"


def test_exclusive_rename_refuses_an_existing_target(tmp_path):
    source, target = write(tmp_path / "a.jpg", "neu"), write(tmp_path / "b.jpg", "alt")
    with pytest.raises(FileExistsError):
        moves.rename_exclusive(source, target)
    assert (tmp_path / "b.jpg").read_text() == "alt" and os.path.exists(source)


def test_a_source_that_changes_during_the_run_stays(tmp_path):
    a, b = write(tmp_path / "a.jpg", "a"), write(tmp_path / "b.jpg", "b")

    def progress(number, _total):
        if number == 2:  # nach dem ersten Schritt ändert jemand die zweite Datei
            with open(b, "a") as file:
                file.write(" geändert")

    done, errors, _ = moves.run([(a, str(tmp_path / "x/a.jpg")), (b, str(tmp_path / "x/b.jpg"))], Log(),
                                tmp_path / "J", progress)
    assert [old for old, _ in done] == [a]
    assert [p for p, _ in errors] == [b] and "verändert" in errors[0][1]
    assert (tmp_path / "b.jpg").read_text() == "b geändert" and not (tmp_path / "x/b.jpg").exists()


def test_a_replaced_source_with_the_same_size_and_time_stays(tmp_path):
    """Dieselbe Größe und Zeit, aber eine andere Datei (neue Dateinummer)."""
    a = write(tmp_path / "a.jpg", "aaaa")
    os.utime(a, ns=(1_700_000_000_000_000_000,) * 2)

    def progress(*_):
        os.unlink(a)
        write(tmp_path / "a.jpg", "bbbb")
        os.utime(a, ns=(1_700_000_000_000_000_000,) * 2)

    done, errors, _ = moves.run([(a, str(tmp_path / "x/a.jpg"))], Log(), tmp_path / "J", progress)
    assert not done and "verändert" in errors[0][1]
    assert (tmp_path / "a.jpg").read_text() == "bbbb"


def test_moving_across_drives_copies_checks_and_removes_the_original(tmp_path, across):
    source = write(tmp_path / "Karte" / "a.jpg", "foto" * 1000)
    os.utime(source, ns=(1_700_000_000_123_456_789,) * 2)
    target = tmp_path / "Archiv" / "a.jpg"
    done, errors, path = moves.run([(source, str(target))], Log(), tmp_path / "J")
    assert done and not errors and not os.path.exists(source)
    assert target.read_text() == "foto" * 1000 and target.stat().st_mtime_ns == 1_700_000_000_123_456_789
    assert not [p for p in target.parent.iterdir() if p.name.startswith(moves.TEMP_PREFIX)]
    with Journal(path) as journal:
        step = journal.steps()[-1]
    assert step.state == "done" and len(step.detail["sha256"]) == 64

    # Zurück geht es genauso über die Laufwerksgrenze.
    restored, skipped = moves.undo(path, Log())
    assert restored == [(str(target), source)] and not skipped
    assert (tmp_path / "Karte/a.jpg").read_text() == "foto" * 1000 and not target.exists()


def test_a_faulty_copy_leaves_the_original(tmp_path, across, monkeypatch):
    source = write(tmp_path / "Karte" / "a.jpg", "foto")
    monkeypatch.setattr(moves, "_sha256", lambda path: "0" * 64)
    done, errors, path = moves.run([(source, str(tmp_path / "Archiv/a.jpg"))], Log(), tmp_path / "J")
    assert not done and "weicht vom Original ab" in errors[0][1]
    assert (tmp_path / "Karte/a.jpg").read_text() == "foto"
    assert [p.name for p in (tmp_path / "Archiv").iterdir()] == []
    with Journal(path) as journal:
        assert journal.steps()[-1].state == "failed"


def test_a_read_only_source_is_not_copied_twice(tmp_path, across, monkeypatch):
    """Über Laufwerksgrenzen von einer schreibgeschützten Karte: lieber gar nicht verschieben als doppelt."""
    source = write(tmp_path / "Karte" / "a.jpg", "foto")
    real = os.unlink

    def unlink(path, *args, **kwargs):
        if str(path) == source:
            raise PermissionError(errno.EROFS, "Read-only file system")
        real(path, *args, **kwargs)

    monkeypatch.setattr(moves.os, "unlink", unlink)
    done, errors, _ = moves.run([(source, str(tmp_path / "Archiv/a.jpg"))], Log(), tmp_path / "J")
    assert not done and "nicht löschen" in errors[0][1]
    assert os.path.exists(source) and [p.name for p in (tmp_path / "Archiv").iterdir()] == []
    assert moves.run([], Log(), tmp_path / "Leer") == ([], [], None) and not (tmp_path / "Leer").exists()


def test_undo_restores_files_and_removes_only_empty_new_folders(tmp_path):
    a = write(tmp_path / "in" / "a.jpg", "a")
    b = write(tmp_path / "in" / "b.jpg", "b")
    c = write(tmp_path / "in" / "c.jpg", "c")
    plan = [(a, str(tmp_path / "out/1/a.jpg")), (b, str(tmp_path / "out/2/b.jpg")), (c, str(tmp_path / "out/2/c.jpg"))]
    done, _, path = moves.run(plan, Log(), tmp_path / "J")
    assert len(done) == 3
    write(tmp_path / "out/1/.DS_Store", "finder")  # Finder-Daten halten einen Ordner nicht auf
    write(tmp_path / "out/2/fremd.txt", "nicht von uns")  # eine fremde Datei schon
    with open(tmp_path / "out/2/c.jpg", "a") as file:
        file.write(" bearbeitet")  # eine seitdem veränderte Datei bleibt liegen

    preview = moves.undo_plan(path)
    assert {(os.path.relpath(b.path, tmp_path), b.problem) for b in preview if b.problem} == {
        ("out/2/c.jpg", "Datei wurde seitdem verändert"), ("out/2", "Ordner ist nicht leer"),
        ("out", "Ordner ist nicht leer")}
    assert os.path.exists(tmp_path / "out/1/a.jpg")  # die Vorschau ändert nichts

    log = Log()
    restored, skipped = moves.undo(path, log)
    assert sorted(restored) == sorted([(new, old) for old, new in plan[:2]]) and log.calls == restored
    assert {os.path.relpath(p, tmp_path) for p, _ in skipped} == {"out/2/c.jpg", "out/2", "out"}
    assert (tmp_path / "in/a.jpg").read_text() == "a" and (tmp_path / "in/b.jpg").read_text() == "b"
    assert not (tmp_path / "out/1").exists() and (tmp_path / "out/2/c.jpg").exists()
    assert moves.summary(path) == ("move", 1, 2)
    assert moves.latest_undoable(tmp_path / "J") == path

    # Ist nur die fremde Datei weg, bleiben die Ordner trotzdem: Die veränderte Datei liegt noch darin.
    os.unlink(tmp_path / "out/2/fremd.txt")
    restored, skipped = moves.undo(path, Log())
    assert restored == [] and {os.path.relpath(p, tmp_path) for p, _ in skipped} == {"out/2/c.jpg", "out/2", "out"}


def test_undo_refuses_an_occupied_old_place(tmp_path):
    a = write(tmp_path / "in" / "a.jpg", "a")
    _, _, path = moves.run([(a, str(tmp_path / "out/a.jpg"))], Log(), tmp_path / "J")
    write(tmp_path / "in" / "a.jpg", "neu hier")
    restored, skipped = moves.undo(path, Log())
    assert not restored and skipped[0][1] == "Der alte Platz ist belegt"
    assert (tmp_path / "in/a.jpg").read_text() == "neu hier" and (tmp_path / "out/a.jpg").read_text() == "a"


def test_companions_move_with_their_file_and_back(tmp_path):
    raw = write(tmp_path / "in" / "DSC_1.NEF", "raw")
    write(tmp_path / "in" / "DSC_1.NEF.xmp", "xmp")
    write(tmp_path / "in" / "DSC_1.WAV", "notiz")
    target = str(tmp_path / "out/DSC_1.NEF")
    done, _, path = moves.run([(raw, target)], Log(), tmp_path / "J", companions=sidecars.planner)
    assert done and sorted(p.name for p in (tmp_path / "out").iterdir()) == ["DSC_1.NEF", "DSC_1.NEF.xmp",
                                                                              "DSC_1.WAV"]
    restored, _ = moves.undo(path, Log())
    assert restored == [(target, raw)] and sorted(p.name for p in (tmp_path / "in").iterdir()) == [
        "DSC_1.NEF", "DSC_1.NEF.xmp", "DSC_1.WAV"]


def _interrupted(tmp_path, rename: bool):
    """Ein Lauf, der nach dem Eintrag „begonnen“ abbricht, auf Wunsch nach dem Umbenennen."""
    source = write(tmp_path / "in" / "a.jpg", "a")
    target = str(tmp_path / "in" / "b.jpg")
    with Journal.create(tmp_path / "J", "move") as journal:
        journal.begin("move", source, target, Identity.of(source))
    if rename:
        moves.rename_exclusive(source, target)
    return source, target


def test_recover_finishes_a_step_that_landed(tmp_path):
    source, target = _interrupted(tmp_path, rename=True)
    log = Log()
    assert moves.recover(tmp_path / "J", log) == []
    assert log.calls == [(source, target)]  # der Katalog zieht nach
    with Journal(moves.journals(tmp_path / "J")[0]) as journal:
        step = journal.steps()[0]
    assert step.state == "done" and step.after == Identity.of(target)
    # Danach lässt sich der Lauf normal zurücknehmen.
    assert moves.undo(moves.journals(tmp_path / "J")[0], Log())[0] == [(target, source)]


def test_recover_marks_an_untouched_step_and_reports_unclear_ones(tmp_path):
    source, _ = _interrupted(tmp_path, rename=False)
    assert moves.recover(tmp_path / "J", Log()) == []
    with Journal(moves.journals(tmp_path / "J")[0]) as journal:
        assert journal.steps()[0].state == "failed"
    assert os.path.exists(source)

    other = tmp_path / "anders"
    other.mkdir()
    source, target = _interrupted(other, rename=True)
    write(other / "in" / "a.jpg", "wieder da")  # beide Orte belegt: nicht eindeutig
    assert moves.recover(other / "J", Log()) == [source]
    with Journal(moves.journals(other / "J")[0]) as journal:
        assert journal.steps()[0].state == "unclear"


def test_recover_finishes_a_copy_whose_original_was_not_yet_removed(tmp_path, across):
    source = write(tmp_path / "Karte" / "a.jpg", "foto")
    target = str(tmp_path / "Archiv" / "a.jpg")
    os.makedirs(os.path.dirname(target))
    with Journal.create(tmp_path / "J", "move") as journal:
        seq = journal.begin("move", source, target, Identity.of(source))
        journal.set(seq, "intent", detail={"temp": target + ".tmp"})
    # Abbruch nach dem Umbenennen der geprüften Kopie, vor dem Löschen des Originals
    write(tmp_path / "Archiv" / "a.jpg", "foto")
    os.utime(target, ns=(os.stat(source).st_atime_ns, os.stat(source).st_mtime_ns))
    log = Log()
    assert moves.recover(tmp_path / "J", log) == [] and log.calls == [(source, target)]
    assert not os.path.exists(source) and open(target).read() == "foto"


# --- Begleitdateien aus 0.38.2 im Lauf mit Journal -------------------------------------------------------------------

def content(root):
    return {str(p.relative_to(root)): p.read_text() for p in sorted(root.rglob("*")) if p.is_file()}


def crossing(tmp_path):
    """Gleichnamige Aufnahmen in zwei Ordnern, die ihre Plätze so wechseln, dass ihre Begleitdateien im Kreis warten."""
    root = tmp_path / "Fotos"
    raw = write(root / "a/x.NEF", "raw")
    jpg = write(root / "b/x.jpg", "jpg")
    for folder, owner in (("a", "raw"), ("b", "jpg")):
        write(root / folder / "x.arp", f"arp {owner}")
        write(root / folder / "x.xmp", f"xmp {owner}")
    return root, [(raw, str(root / "b/x.NEF")), (jpg, str(root / "a/x.jpg"))]


@pytest.mark.parametrize("drives", [False, True])
def test_companions_of_equal_names_swap_and_come_back(tmp_path, drives, request):
    root, pairs = crossing(tmp_path)
    before = content(root)
    if drives:
        request.getfixturevalue("across")
    done, errors, path = moves.run(pairs, Log(), tmp_path / "J", companions=sidecars.planner)
    assert done == pairs and not errors
    assert content(root) == {"b/x.NEF": "raw", "b/x.arp": "arp raw", "b/x.xmp": "xmp raw",
                             "a/x.jpg": "jpg", "a/x.arp": "arp jpg", "a/x.xmp": "xmp jpg"}
    assert moves.summary(path)[1] == 6  # Zwischennamen zählen nicht
    log = Log()
    restored, skipped = moves.undo(path, log)
    assert not skipped and content(root) == before
    assert sorted(restored) == sorted((new, old) for old, new in pairs) == sorted(log.calls)


def test_undo_of_files_that_moved_up(tmp_path):
    root = tmp_path / "Fotos"
    first, second = write(root / "a/x.jpg", "1"), write(root / "b/x.jpg", "2")
    write(root / "a/x.xmp", "xmp 1")
    write(root / "b/x.xmp", "xmp 2")
    before = content(root)
    pairs = [(second, str(root / "c/x.jpg")), (first, second)]
    done, errors, path = moves.run(pairs, Log(), tmp_path / "J", companions=sidecars.planner)
    assert done == pairs and not errors
    assert content(root) == {"b/x.jpg": "1", "b/x.xmp": "xmp 1", "c/x.jpg": "2", "c/x.xmp": "xmp 2"}
    _, skipped = moves.undo(path, Log())
    assert not skipped and content(root) == before and not (root / "c").exists()


def test_companions_follow_when_the_catalog_fails(tmp_path):
    photo = write(tmp_path / "a/x.NEF", "raw")
    write(tmp_path / "a/x.NEF.arp", "arp")

    def fails(old, new):
        raise RuntimeError("Katalog")
    with pytest.raises(RuntimeError):
        moves.run([(photo, str(tmp_path / "b/x.NEF"))], fails, tmp_path / "J", companions=sidecars.planner)
    assert (tmp_path / "b/x.NEF.arp").read_text() == "arp" and not (tmp_path / "a/x.NEF.arp").exists()


def test_cancel_keeps_the_shared_companion(tmp_path):
    raw, jpg = write(tmp_path / "a/x.NEF", "raw"), write(tmp_path / "a/x.jpg", "jpg")
    write(tmp_path / "a/x.arp", "arp")
    steps = iter([False, True])
    done, _, _ = moves.run([(raw, str(tmp_path / "b/x.NEF")), (jpg, str(tmp_path / "b/x.jpg"))], Log(), tmp_path / "J",
                           cancelled=lambda: next(steps), companions=sidecars.planner)
    assert len(done) == 1 and (tmp_path / "a/x.arp").exists()


@pytest.mark.parametrize("prefix", [sidecars.PARKED, sidecars.OLD_PARKED])
def test_recover_frees_a_parked_companion(tmp_path, prefix):
    parked = write(tmp_path / f"a/{prefix}1.xmp", "xmp")
    home = str(tmp_path / "a/x.xmp")
    with Journal.create(tmp_path / "J", "move") as journal:
        seq = journal.begin("companion", home, parked, Identity.of(parked))
        journal.set(seq, "done", after=Identity.of(parked))
    assert moves.recover(tmp_path / "J", Log()) == []
    assert content(tmp_path / "a") == {"x.xmp": "xmp"}
    assert moves.recover(tmp_path / "J", Log()) == [] and content(tmp_path / "a") == {"x.xmp": "xmp"}


# --- Laufwerke, die weniger können oder Falsches melden --------------------------------------------------------------

@pytest.fixture
def plain(monkeypatch):
    """Ein Dateisystem ohne exklusives Umbenennen, wie exFAT."""
    def refuse(*args):
        moves.ctypes.set_errno(errno.ENOTSUP)
        return -1
    monkeypatch.setattr(moves, "_rename", (refuse, 4))


def test_drives_without_exclusive_rename_still_never_overwrite(tmp_path, plain):
    a, b = write(tmp_path / "in/a.jpg", "a"), write(tmp_path / "in/b.jpg", "b")
    write(tmp_path / "in/a.xmp", "xmp")
    taken = write(tmp_path / "out/b.jpg", "schon da")
    done, errors, path = moves.run([(a, str(tmp_path / "out/a.jpg")), (b, taken)], Log(), tmp_path / "J",
                                   companions=sidecars.planner)
    assert len(done) == 1 and [p for p, _ in errors] == [b]
    with pytest.raises(FileExistsError):
        moves.rename_exclusive(b, taken)
    with pytest.raises(FileNotFoundError):
        moves.rename_exclusive(str(tmp_path / "in/fehlt.jpg"), str(tmp_path / "out/neu.jpg"))
    assert content(tmp_path / "out") == {"a.jpg": "a", "a.xmp": "xmp", "b.jpg": "schon da"}
    assert not moves.undo(path, Log())[1] and content(tmp_path / "in") == {"a.jpg": "a", "a.xmp": "xmp", "b.jpg": "b"}


def test_a_failed_rename_leaves_no_empty_file(tmp_path, plain, monkeypatch):
    source = write(tmp_path / "a.jpg", "a")

    def fails(*args, **kwargs):
        raise OSError(errno.EIO, "Lesefehler")
    monkeypatch.setattr(moves.os, "rename", fails)
    with pytest.raises(OSError):
        moves.rename_exclusive(source, str(tmp_path / "b.jpg"))
    assert content(tmp_path) == {"a.jpg": "a"}


def test_recover_removes_the_empty_file_that_held_the_name(tmp_path):
    source, target = _interrupted(tmp_path, rename=False)
    write(tmp_path / "in/b.jpg", "")
    assert moves.recover(tmp_path / "J", Log()) == []
    assert content(tmp_path / "in") == {"a.jpg": "a"}


def _faulty_unlink(monkeypatch, source, before):
    real = os.unlink

    def unlink(path, *args, **kwargs):
        if str(path) == source:
            before(real, path)
            raise FileNotFoundError(errno.ENOENT, "No such file or directory")
        real(path, *args, **kwargs)
    monkeypatch.setattr(moves.os, "unlink", unlink)


def test_the_copy_stays_when_deleting_worked_despite_an_error(tmp_path, across, monkeypatch):
    source, target = write(tmp_path / "Netz/a.jpg", "foto"), tmp_path / "Archiv/a.jpg"
    _faulty_unlink(monkeypatch, source, lambda real, path: real(path))
    log = Log()
    done, errors, _ = moves.run([(source, str(target))], log, tmp_path / "J")
    assert done == log.calls and len(done) == 1 and not errors
    assert target.read_text() == "foto" and not os.path.exists(source)


def test_the_copy_stays_when_the_original_is_not_the_same_any_more(tmp_path, across, monkeypatch):
    source, target = write(tmp_path / "Netz/a.jpg", "foto"), tmp_path / "Archiv/a.jpg"
    _faulty_unlink(monkeypatch, source, lambda real, path: open(path, "w").write("etwas anderes"))
    done, errors, _ = moves.run([(source, str(target))], Log(), tmp_path / "J")
    assert not done and len(errors) == 1 and target.read_text() == "foto"


def test_a_folder_that_cannot_be_synced_does_not_undo_the_step(tmp_path, monkeypatch):
    source, target = write(tmp_path / "a/x.jpg", "1"), str(tmp_path / "b/x.jpg")
    real = os.fsync

    def fsync(fd):
        if moves.stat.S_ISDIR(os.fstat(fd).st_mode):
            raise OSError(errno.EINVAL, "Invalid argument")
        real(fd)
    monkeypatch.setattr(moves.os, "fsync", fsync)
    log = Log()
    done, errors, _ = moves.run([(source, target)], log, tmp_path / "J")
    assert done == log.calls == [(source, target)] and not errors


# --- Schreibweisen und Absturz ---------------------------------------------------------------------------------------

@pytest.mark.parametrize("first, second", [
    (unicodedata.normalize("NFD", "Übung.xmp"), unicodedata.normalize("NFC", "Übung.xmp")), ("X.XMP", "x.xmp")])
def test_undo_knows_the_same_place_in_another_spelling(tmp_path, first, second):
    root = tmp_path / "Fotos"
    raw = write(root / "a" / first.replace("xmp", "NEF").replace("XMP", "NEF"), "1")
    jpg = write(root / "b" / second.replace("xmp", "jpg"), "2")
    write(root / "a" / first, "xmp 1")
    write(root / "b" / second, "xmp 2")
    before = content(root)
    pairs = [(raw, raw.replace("/a/", "/c/")), (jpg, jpg.replace("/b/", "/a/"))]
    done, errors, path = moves.run(pairs, Log(), tmp_path / "J", companions=sidecars.planner)
    assert done == pairs and not errors
    _, skipped = moves.undo(path, Log())
    assert not skipped and content(root) == before and not (root / "c").exists()


class Crash(BaseException):
    pass


def _crash(monkeypatch, after):
    """Der Prozess endet nach so vielen Umbenennungen, ohne dass danach noch etwas läuft."""
    real, count = moves.rename_exclusive, iter(range(1000))

    def rename(source, target):
        if next(count) >= after:
            raise Crash
        real(source, target)
    monkeypatch.setattr(moves, "rename_exclusive", rename)


@pytest.mark.parametrize("after", range(7))
def test_recover_brings_companions_to_their_photo(tmp_path, monkeypatch, after):
    root, pairs = crossing(tmp_path)
    before, log = content(root), Log()
    with monkeypatch.context() as patch:
        _crash(patch, after)
        with pytest.raises(Crash):
            moves.run(pairs, log, tmp_path / "J", companions=sidecars.planner)
    assert moves.recover(tmp_path / "J", log) == []
    after_restart = content(root)
    assert sorted(after_restart.values()) == sorted(before.values())
    for old, new in log.calls:
        folder, owner = os.path.basename(os.path.dirname(new)), "raw" if new.endswith("NEF") else "jpg"
        if len(log.calls) == 2:
            assert after_restart[f"{folder}/x.arp"] == f"arp {owner}" and after_restart[f"{folder}/x.xmp"] == f"xmp {owner}"
    assert moves.recover(tmp_path / "J", log) == [] and content(root) == after_restart
    _, skipped = moves.undo(moves.journals(tmp_path / "J")[0], Log())
    assert not skipped and content(root) == before


def test_recover_leaves_a_companion_that_changed_since(tmp_path, monkeypatch):
    photo = write(tmp_path / "a/x.NEF", "raw")
    companion = write(tmp_path / "a/x.xmp", "alt")
    with monkeypatch.context() as patch:
        _crash(patch, 1)
        with pytest.raises(Crash):
            moves.run([(photo, str(tmp_path / "b/x.NEF"))], Log(), tmp_path / "J", companions=sidecars.planner)
    write(tmp_path / "a/x.xmp", "neu bearbeitet")
    assert moves.recover(tmp_path / "J", Log()) == [companion]
    assert content(tmp_path / "a") == {"x.xmp": "neu bearbeitet"}


def test_apple_double_files_on_exfat_do_not_get_in_the_way(tmp_path):
    """Auf exFAT legt macOS „._Name“ neben Dateien. Sie zählen nicht als Journal und halten keinen Ordner fest."""
    photo = write(tmp_path / "a/x.jpg", "1")
    _, _, path = moves.run([(photo, str(tmp_path / "b/x.jpg"))], Log(), tmp_path / "J")
    write(tmp_path / "J" / f"._{path.name}", "AppleDouble")
    write(tmp_path / "b/._x.jpg", "AppleDouble")
    assert moves.journals(tmp_path / "J") == [path] and moves.recover(tmp_path / "J", Log()) == []
    assert not [b for b in moves.undo_plan(path) if b.problem]


# --- Wiederanlauf unter erschwerten Umständen -----------------------------------------------------------------------

def _crashed(tmp_path, monkeypatch, pairs, after, journal="J", log=None):
    with monkeypatch.context() as patch:
        _crash(patch, after)
        with pytest.raises(Crash):
            moves.run(pairs, log or Log(), tmp_path / journal, companions=sidecars.planner)


@pytest.fixture
def drive(tmp_path, monkeypatch):
    """Ordner „Platte“, der sich wie ein externes Laufwerk abziehen und anstecken lässt."""
    disk, away, real = tmp_path / "Platte", tmp_path / "abgezogen", moves._device
    disk.mkdir()
    monkeypatch.setattr(moves, "_device",
                        lambda folder: -1 if str(folder).startswith(str(disk)) and not disk.exists() else real(folder))
    return lambda there: away.rename(disk) if there else disk.rename(away)


@pytest.mark.parametrize("home", ["Platte", "Mac"])
def test_recover_waits_for_a_missing_drive(tmp_path, monkeypatch, drive, home):
    photo, target = write(tmp_path / home / "in/x.NEF", "raw"), tmp_path / "Platte/out/x.NEF"
    write(tmp_path / home / "in/x.xmp", "xmp")
    _crashed(tmp_path, monkeypatch, [(photo, str(target))], 1)
    drive(False)
    assert moves.recover(tmp_path / "J", Log()) == [] == moves.recover(tmp_path / "J", Log())
    drive(True)
    assert moves.recover(tmp_path / "J", Log()) == []
    assert content(tmp_path / "Platte/out") == {"x.NEF": "raw", "x.xmp": "xmp"}
    assert not moves.undo(moves.journals(tmp_path / "J")[0], Log())[1]
    assert content(tmp_path / home / "in") == {"x.NEF": "raw", "x.xmp": "xmp"}


def test_recover_settles_an_open_step_once_the_drive_is_back(tmp_path, drive):
    source, target = write(tmp_path / "Platte/in/a.jpg", "a"), str(tmp_path / "Platte/in/b.jpg")
    with Journal.create(tmp_path / "J", "move") as journal:
        journal.begin("move", source, target, Identity.of(source), {"device": moves._device(os.path.dirname(target))})
    os.rename(source, target)
    drive(False)
    log = Log()
    assert moves.recover(tmp_path / "J", log) == [] == log.calls
    drive(True)
    assert moves.recover(tmp_path / "J", log) == [] and log.calls == [(source, target)]


def test_a_deleted_folder_is_not_a_missing_drive(tmp_path):
    source = write(tmp_path / "in/a.jpg", "a")
    with Journal.create(tmp_path / "J", "move") as journal:
        journal.begin("move", source, str(tmp_path / "out/a.jpg"), Identity.of(source),
                      {"device": moves._device(str(tmp_path))})
    os.unlink(source)
    os.rmdir(tmp_path / "in")
    assert moves.recover(tmp_path / "J", Log()) == [source] and moves.recover(tmp_path / "J", Log()) == []


@pytest.mark.parametrize("foreign", [False, True])
def test_recover_leaves_companions_whose_photo_the_user_moved(tmp_path, monkeypatch, foreign):
    photo, target = write(tmp_path / "in/x.NEF", "raw"), tmp_path / "out/x.NEF"
    companion = write(tmp_path / "in/x.xmp", "xmp")
    _crashed(tmp_path, monkeypatch, [(photo, str(target))], 1)
    if foreign:
        os.rename(target, tmp_path / "anderswo.NEF")
        write(target, "ein anderes Foto")
    else:
        os.rename(target, photo)
    assert moves.recover(tmp_path / "J", Log()) == ([companion] if foreign else [])
    assert (tmp_path / "in/x.xmp").read_text() == "xmp" and not (tmp_path / "out/x.xmp").exists()


def test_a_step_that_cannot_be_settled_does_not_stop_the_others(tmp_path, across, monkeypatch):
    other = write(tmp_path / "in/x.NEF", "raw")
    write(tmp_path / "in/x.xmp", "xmp")
    monkeypatch.undo()  # der andere Lauf bleibt auf einem Laufwerk
    _crashed(tmp_path, monkeypatch, [(other, str(tmp_path / "out/x.NEF"))], 1)
    source, target = write(tmp_path / "Karte/a.jpg", "foto"), str(tmp_path / "Archiv/a.jpg")
    write(tmp_path / "Archiv/a.jpg", "foto")
    os.utime(target, ns=(os.stat(source).st_mtime_ns,) * 2)
    with Journal.create(tmp_path / "J", "move") as journal:
        journal.set(journal.begin("move", source, target, Identity.of(source)), "intent", detail={"temp": target + ".tmp"})
    real = os.unlink

    def unlink(path, *args, **kwargs):
        if str(path) in (source, target):
            raise PermissionError(errno.EACCES, "Permission denied")
        real(path, *args, **kwargs)
    with monkeypatch.context() as patch:
        patch.setattr(moves.os, "unlink", unlink)
        assert moves.recover(tmp_path / "J", Log()) == [source]
    assert (tmp_path / "out/x.xmp").read_text() == "xmp"
    log = Log()
    assert moves.recover(tmp_path / "J", log) == [] and log.calls == [(source, target)]


def test_recover_drops_the_copy_when_the_original_cannot_go(tmp_path, monkeypatch):
    source, target = write(tmp_path / "Karte/a.jpg", "foto"), str(tmp_path / "Archiv/a.jpg")
    write(tmp_path / "Archiv/a.jpg", "foto")
    os.utime(target, ns=(os.stat(source).st_mtime_ns,) * 2)
    with Journal.create(tmp_path / "J", "move") as journal:
        journal.set(journal.begin("move", source, target, Identity.of(source)), "intent", detail={"temp": target + ".tmp"})
    real = os.unlink

    def unlink(path, *args, **kwargs):
        if str(path) == source:
            raise PermissionError(errno.EROFS, "Read-only file system")
        real(path, *args, **kwargs)
    monkeypatch.setattr(moves.os, "unlink", unlink)
    log = Log()
    assert moves.recover(tmp_path / "J", log) == [] == log.calls
    assert os.path.exists(source) and not os.path.exists(target)


def test_a_broken_journal_is_set_aside_and_a_failing_catalog_is_retried(tmp_path):
    source, target = _interrupted(tmp_path, rename=True)
    broken = tmp_path / "J" / f"9999{moves.SUFFIX}"
    broken.write_text("kein Journal, aber lang genug, um als kaputt zu gelten" * 20)

    def fails(old, new):
        raise RuntimeError("Katalog gesperrt")
    assert moves.recover(tmp_path / "J", fails) == [str(broken), source]
    log = Log()
    assert moves.recover(tmp_path / "J", log) == [] and log.calls == [(source, target)]
    assert not broken.exists() and len(list((tmp_path / "J").glob("*.defekt"))) == 1


def test_recover_accepts_a_new_device_number(tmp_path):
    """Nach dem Anstecken kann ein Laufwerk eine andere Gerätenummer haben; es zählt der geprüfte Inhalt."""
    source, target = write(tmp_path / "Karte/a.jpg", "foto"), str(tmp_path / "Archiv/a.jpg")
    write(tmp_path / "Archiv/a.jpg", "foto")
    os.utime(target, ns=(os.stat(source).st_mtime_ns,) * 2)
    before = replace(Identity.of(source), dev=4711)
    with Journal.create(tmp_path / "J", "move") as journal:
        journal.set(journal.begin("move", source, target, before), "intent", detail={"temp": target + ".tmp"})
    log = Log()
    assert moves.recover(tmp_path / "J", log) == [] and log.calls == [(source, target)] and not os.path.exists(source)
