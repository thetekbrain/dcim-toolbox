"""Sicheres Verschieben mit Journal, Wiederanlauf und Rücknahme (remediation.moves), übertragen aus Revisor."""

import errno
import os

import pytest

from dip_workbench import sidecars
from dip_workbench.remediation import moves
from dip_workbench.remediation.moves import Identity, Journal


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
    done, _, path = moves.run([(raw, target)], Log(), tmp_path / "J", companions=sidecars.plan)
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
