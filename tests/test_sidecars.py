"""Sprachnotizen, XMP und Entwicklungen aus ART gehen mit, wenn Dateien umbenannt, verschoben, kopiert oder gelöscht werden."""

import unicodedata
from pathlib import Path

import pytest

from dip_workbench import batch, metadata, sidecars, xmp


def files(folder: Path, *names: str) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    for name in names:
        (folder / name).write_bytes(name.encode())


def names(folder: Path) -> list[str]:
    return sorted(p.name for p in folder.iterdir())


def test_rename_takes_companions(tmp_path):
    files(tmp_path, "DSC_1.NEF", "DSC_1.JPG", "DSC_1.WAV", "DSC_1.NEF.xmp", "DSC_2.JPG", "DSC_2.m4a")
    moves = [(str(tmp_path / "DSC_1.NEF"), str(tmp_path / "Strand.NEF")),
             (str(tmp_path / "DSC_1.JPG"), str(tmp_path / "Strand.JPG"))]
    batch.rename(moves, lambda *_: None)
    assert names(tmp_path) == ["DSC_2.JPG", "DSC_2.m4a", "Strand.JPG", "Strand.NEF", "Strand.NEF.xmp", "Strand.WAV"]
    assert (tmp_path / "Strand.WAV").read_bytes() == b"DSC_1.WAV"
    # Wird nur das JPG umbenannt, bleibt die geteilte Notiz beim RAW; die eigene XMP-Datei des RAW sowieso
    files(tmp_path, "DSC_3.NEF", "DSC_3.JPG", "DSC_3.WAV", "DSC_3.NEF.xmp")
    batch.rename([(str(tmp_path / "DSC_3.JPG"), str(tmp_path / "Allein.JPG"))], lambda *_: None)
    assert {"DSC_3.NEF", "DSC_3.WAV", "DSC_3.NEF.xmp", "Allein.JPG"} <= set(names(tmp_path))
    assert "Allein.WAV" not in names(tmp_path)


def test_swap_keeps_each_note(tmp_path):
    files(tmp_path, "a.jpg", "a.wav", "b.jpg")
    batch.rename([(str(tmp_path / "a.jpg"), str(tmp_path / "b.jpg")),
                  (str(tmp_path / "b.jpg"), str(tmp_path / "a.jpg"))], lambda *_: None)
    # Die Notiz von a hätte b.wav werden müssen; b.wav war frei, also zieht sie mit
    assert (tmp_path / "b.wav").read_bytes() == b"a.wav" and (tmp_path / "b.jpg").read_bytes() == b"a.jpg"


def test_swap_and_shift_keep_every_companion(tmp_path):
    def rename(*pairs):
        batch.rename([(str(tmp_path / old), str(tmp_path / new)) for old, new in pairs], lambda *_: None)

    def content(name):
        return (tmp_path / name).read_bytes().decode()

    endings = (".NEF.arp", ".arp", ".NEF.xmp", ".WAV")
    files(tmp_path, *(f"{n}{end}" for n in "123" for end in (".NEF", *endings)))
    rename(("1.NEF", "2.NEF"), ("2.NEF", "1.NEF"))  # tauschen
    assert all((content(f"1{end}"), content(f"2{end}")) == (f"2{end}", f"1{end}") for end in (".NEF", *endings))
    rename(("2.NEF", "3.NEF"), ("3.NEF", "1.NEF"), ("1.NEF", "2.NEF"))  # im Kreis
    assert all([content(f"{n}{end}") for n in "123"] == [f"3{end}", f"2{end}", f"1{end}"] for end in (".NEF", *endings))
    rename(("1.NEF", "2.NEF"), ("2.NEF", "3.NEF"), ("3.NEF", "4.NEF"))  # nachrücken
    assert all([content(f"{n}{end}") for n in "234"] == [f"3{end}", f"2{end}", f"1{end}"] for end in (".NEF", *endings))
    assert len(names(tmp_path)) == 15  # keine Zwischennamen übrig


def test_umlauts_in_either_form(tmp_path):
    """macOS liefert Umlaute auch zerlegt (NFD), neue Namen haben sie meist als ein Zeichen (NFC)."""
    def nfc(text):
        return unicodedata.normalize("NFC", text)

    def nfd(text):
        return unicodedata.normalize("NFD", text)

    endings = (".NEF", ".NEF.arp", ".arp", ".NEF.xmp", ".WAV", ".m4a")
    for case, targets in {"nachrücken": {1: 2, 2: 3, 3: 4}, "tauschen": {1: 2, 2: 1}}.items():
        folder = tmp_path / case
        files(folder, *(nfd(f"Küste {n}{end}") for n in targets for end in endings))
        batch.rename([(str(folder / nfd(f"Küste {old}.NEF")), str(folder / nfc(f"Küste {new}.NEF")))
                      for old, new in targets.items()], lambda *_: None)
        assert {nfc(p.name): nfc(p.read_bytes().decode()) for p in folder.iterdir()} == {
            nfc(f"Küste {new}{end}"): nfc(f"Küste {old}{end}") for old, new in targets.items() for end in endings}

    # Foto und Begleitdatei in verschiedener Schreibweise
    folder = tmp_path / "gemischt"
    files(folder, nfc("Küste.NEF"), nfd("Küste.NEF.arp"), nfd("Küste.WAV"))
    batch.rename([(str(folder / nfc("Küste.NEF")), str(folder / "See.NEF"))], lambda *_: None)
    assert names(folder) == ["See.NEF", "See.NEF.arp", "See.WAV"]


def test_companions_follow_even_if_the_catalog_fails(tmp_path):
    import sqlite3

    import pytest

    from dip_workbench import organize

    def locked(old, new):
        raise sqlite3.OperationalError("database is locked")

    source, target = tmp_path / "Karte", tmp_path / "Ziel"
    target.mkdir()
    files(source, *(f"{n}{end}" for n in "1234" for end in (".NEF", ".NEF.arp", ".arp")))
    path = {n: str(source / f"{n}.NEF") for n in "1234"}
    with pytest.raises(sqlite3.OperationalError):
        batch.rename([(path["1"], path["2"]), (path["2"], path["1"])], locked)
    assert all((source / f"{a}{end}").read_bytes() == f"{b}{end}".encode()
               for a, b in ("12", "21") for end in (".NEF", ".NEF.arp", ".arp"))
    with pytest.raises(sqlite3.OperationalError):
        batch.transfer([path["3"]], target, True, locked, tmp_path / "Journale")
    with pytest.raises(sqlite3.OperationalError):
        organize.run([(path["4"], str(target / "4.NEF"))], locked, tmp_path / "Journale")
    assert names(target) == ["3.NEF", "3.NEF.arp", "3.arp", "4.NEF", "4.NEF.arp", "4.arp"]


def test_blocked_shift_loses_nothing(tmp_path):
    files(tmp_path, "1.jpg", "1.jpg.arp", "2.jpg", "2.jpg.arp", "3.jpg.arp")
    moves = [(str(tmp_path / "1.jpg"), str(tmp_path / "2.jpg")), (str(tmp_path / "2.jpg"), str(tmp_path / "3.jpg"))]
    with pytest.raises(FileExistsError, match="3.jpg.arp"):
        batch.rename(moves, lambda *_: None)
    assert (tmp_path / "1.jpg").exists() and not (tmp_path / "3.jpg").exists()
    # Kommt die fremde 3.jpg.arp erst nach der Prüfung dazu, bleibt sie, also auch alles, was dahinter wartet
    sidecars.move(sidecars.plan(moves))
    assert all((tmp_path / f"{n}.jpg.arp").read_bytes() == f"{n}.jpg.arp".encode() for n in "123")


def test_failed_swap_loses_nothing(tmp_path, monkeypatch):
    real = sidecars.shutil.move
    for broken in (1, 2, 3):
        folder, calls = tmp_path / str(broken), []
        files(folder, "1.arp", "2.arp")

        def move(old, new):
            calls.append(new)
            if len(calls) == broken:
                raise OSError("Laufwerk weg")
            return real(old, new)
        monkeypatch.setattr(sidecars.shutil, "move", move)
        sidecars.move([(str(folder / "1.arp"), str(folder / "2.arp")), (str(folder / "2.arp"), str(folder / "1.arp"))])
        assert sorted(p.read_bytes() for p in folder.iterdir()) == [b"1.arp", b"2.arp"]
        assert not any(name.startswith(".") for name in names(folder))


def test_shared_note_follows_the_raw(tmp_path):
    files(tmp_path, "DSC_1.JPG", "DSC_1.NEF", "DSC_1.WAV")
    batch.rename([(str(tmp_path / "DSC_1.JPG"), str(tmp_path / "1.JPG")),
                  (str(tmp_path / "DSC_1.NEF"), str(tmp_path / "2.NEF"))], lambda *_: None)
    assert names(tmp_path) == ["1.JPG", "2.NEF", "2.WAV"]


def test_never_overwrites(tmp_path):
    files(tmp_path, "a.jpg", "a.wav", "b.wav")
    sidecars.move(sidecars.plan([(str(tmp_path / "a.jpg"), str(tmp_path / "b.jpg"))]))
    assert (tmp_path / "b.wav").read_bytes() == b"b.wav" and (tmp_path / "a.wav").exists()


def test_move_and_copy(tmp_path):
    source, target = tmp_path / "Karte", tmp_path / "Ziel"
    files(source, "DSC_1.NEF", "DSC_1.JPG", "DSC_1.WAV", "DSC_2.JPG", "DSC_2.xmp")
    files(target, "DSC_2.JPG")
    batch.transfer([str(source / "DSC_1.JPG")], target, False, lambda *_: None)
    assert names(target) == ["DSC_1.JPG", "DSC_1.WAV", "DSC_2.JPG"] and "DSC_1.WAV" in names(source)
    batch.transfer([str(source / "DSC_1.NEF"), str(source / "DSC_2.JPG")], target, True, lambda *_: None,
                   tmp_path / "Journale")
    # Das kopierte JPG liegt dort schon mit Notiz; DSC_2 bekommt einen neuen Namen, die XMP-Datei auch
    assert names(target) == ["DSC_1.JPG", "DSC_1.NEF", "DSC_1.WAV", "DSC_2 (2).JPG", "DSC_2 (2).xmp", "DSC_2.JPG"]
    assert names(source) == ["DSC_1.JPG", "DSC_1.WAV"]  # das JPG bleibt, also auch die Notiz


def test_art_development_goes_along(tmp_path):
    source, target = tmp_path / "Karte", tmp_path / "Ziel"
    # ART schreibt „DSC_1.NEF.arp“, nach einer Einstellung dort „DSC_2.arp“ für alle Dateien der Aufnahme
    files(source, "DSC_1.NEF", "DSC_1.JPG", "DSC_1.NEF.arp", "DSC_2.NEF", "DSC_2.JPG", "DSC_2.arp")
    batch.rename([(str(source / "DSC_1.NEF"), str(source / "Strand.NEF"))], lambda *_: None)
    assert (source / "Strand.NEF.arp").read_bytes() == b"DSC_1.NEF.arp" and not (source / "DSC_1.NEF.arp").exists()

    files(target, "Strand.NEF", "Strand.NEF.arp")
    batch.transfer([str(source / "Strand.NEF")], target, False, lambda *_: None)
    assert (target / "Strand (2).NEF.arp").read_bytes() == b"DSC_1.NEF.arp"
    assert (target / "Strand.NEF.arp").read_bytes() == b"Strand.NEF.arp" and (source / "Strand.NEF.arp").exists()

    batch.transfer([str(source / "DSC_2.JPG")], target, True, lambda *_: None, tmp_path / "Journale")
    assert (source / "DSC_2.arp").exists() and not (target / "DSC_2.arp").exists()  # das RAW ist noch hier
    batch.transfer([str(source / "DSC_2.NEF")], target, True, lambda *_: None, tmp_path / "Journale")
    assert (target / "DSC_2.arp").read_bytes() == b"DSC_2.arp" and not (source / "DSC_2.arp").exists()


def test_orphaned_go_to_the_trash(tmp_path):
    files(tmp_path, "a.NEF", "a.JPG", "a.WAV", "a.NEF.arp", "a.NEF.xmp", "b.JPG", "b.WAV")
    assert sorted(Path(p).name for p in sidecars.orphaned([str(tmp_path / "a.NEF")])) == ["a.NEF.arp", "a.NEF.xmp"]
    both = [str(tmp_path / "a.NEF"), str(tmp_path / "a.JPG"), str(tmp_path / "b.JPG")]
    assert sorted(Path(p).name for p in sidecars.orphaned(both)) == ["a.NEF.arp", "a.NEF.xmp", "a.WAV", "b.WAV"]


def test_rename_one(tmp_path):
    import pytest
    files(tmp_path, "a.nef", "b.nef", "a.xmp", "c.xmp")
    source = str(tmp_path / "a.nef")
    for bad in ("", " ", ".unsichtbar", "../a", "a:b", "a/b"):
        with pytest.raises(ValueError):
            batch.rename_one(source, bad, lambda *_: None)
    for conflict in ("b", "c"):
        with pytest.raises(FileExistsError):
            batch.rename_one(source, conflict, lambda *_: None)
    assert names(tmp_path) == ["a.nef", "a.xmp", "b.nef", "c.xmp"]
    batch.rename_one(source, "See {n}", lambda *_: None)
    assert names(tmp_path) == ["See {n}.nef", "See {n}.xmp", "b.nef", "c.xmp"]


def test_double_extension_leaves_the_raw_its_companions(tmp_path):
    """„x.NEF.jpg“ neben „x.NEF“: Was „x.NEF.…“ heißt, gehört dem RAW, nicht dem JPG."""
    raw, jpg = tmp_path / "x.NEF", tmp_path / "x.NEF.jpg"
    files(tmp_path, "x.NEF", "x.NEF.jpg", "x.nef.arp", "x.NEF.xmp", "x.NEF.jpg.xmp", "x.WAV")
    assert [Path(p).name for p in sidecars.orphaned([str(jpg)])] == ["x.NEF.jpg.xmp"]
    assert metadata.sidecar(jpg) == tmp_path / "x.NEF.jpg.xmp"
    (tmp_path / "x.NEF.jpg.xmp").unlink()
    assert metadata.sidecar(jpg) is None and metadata.sidecar(raw) == tmp_path / "x.NEF.xmp"
    # Gehen beide, geht jede Begleitdatei genau einmal mit, auch wenn die Fotos schon weg sind
    both = [str(jpg), str(raw)]
    assert sorted(Path(p).name for p in sidecars.orphaned(both)) == ["x.NEF.xmp", "x.WAV", "x.nef.arp"]
    state = sidecars.planner([(p, p) for p in both]).state()
    raw.unlink(), jpg.unlink()
    assert sorted(Path(p).name for p in sidecars.orphaned(both)) == ["x.NEF.xmp", "x.WAV", "x.nef.arp"]
    # Nach einem Absturz: Nur das JPG ist umgezogen
    assert not sidecars.planner.restore(state)([(str(jpg), str(tmp_path / "neu" / jpg.name))])
    files(tmp_path, "x.NEF", "x.NEF.jpg")
    batch.rename([(str(jpg), str(tmp_path / "Strand.jpg"))], lambda *_: None)
    assert names(tmp_path) == ["Strand.jpg", "x.NEF", "x.NEF.xmp", "x.WAV", "x.nef.arp"]
    # Ohne das RAW gehören sie weiter zum JPG, sonst blieben sie allein zurück
    files(tmp_path / "ohne", "y.NEF.jpg", "y.NEF.arp")
    assert [Path(p).name for p in sidecars.orphaned([str(tmp_path / "ohne/y.NEF.jpg")])] == ["y.NEF.arp"]


@pytest.mark.parametrize("left", ["b.arp", "b.NEF.arp", "B.nef.ARP"])
@pytest.mark.parametrize("own", [[], ["a.arp", "a.NEF.arp"]])
def test_rename_stops_before_a_leftover_companion(tmp_path, left, own):
    """Eine übrig gebliebene Entwicklung am Ziel gälte sonst für das falsche Foto."""
    files(tmp_path, "a.NEF", "c.NEF", left, *own)
    before = names(tmp_path)
    pair = str(tmp_path / "a.NEF"), str(tmp_path / "b.NEF")
    assert [Path(p).name for p in sidecars.blocked([pair])] == [left]
    for action in (lambda: batch.rename([(str(tmp_path / "c.NEF"), str(tmp_path / "d.NEF")), pair], lambda *_: None),
                   lambda: batch.rename_one(pair[0], "b", lambda *_: None)):
        with pytest.raises(FileExistsError, match=left):
            action()
        assert names(tmp_path) == before


def test_rename_next_to_a_companion_in_use(tmp_path):
    files(tmp_path, "a.JPG", "b.NEF", "b.xmp", "c.JPG", "c.xmp", "d.JPG", "d.xmp")
    pair = lambda old, new: (str(tmp_path / old), str(tmp_path / new))  # noqa: E731
    assert not sidecars.blocked([pair("a.JPG", "b.JPG")])  # kommt zur Aufnahme dazu, b.xmp gehört dem RAW
    assert sidecars.blocked([pair("c.JPG", "b.JPG")])  # c.xmp fände keinen Platz
    assert not sidecars.blocked([pair("c.JPG", "C.JPG")])  # nur Groß- und Kleinschreibung
    assert not sidecars.blocked([pair("c.JPG", "d.JPG"), pair("d.JPG", "e.JPG")])  # d.xmp zieht selbst weiter
    assert sidecars.blocked([pair("d.JPG", "e.JPG"), pair("a.JPG", "c.jpg"), pair("c.JPG", "b.JPG")])


def test_renamed_to_a_double_extension(tmp_path):
    """Die Begleitdatei eines JPG darf nicht zur Entwicklung des RAW daneben werden."""
    files(tmp_path, "a.jpg", "a.arp", "b.NEF")
    batch.rename([(str(tmp_path / "a.jpg"), str(tmp_path / "b.NEF.jpg"))], lambda *_: None)
    assert names(tmp_path) == ["b.NEF", "b.NEF.jpg", "b.NEF.jpg.arp"]
    files(tmp_path / "ohne", "y.NEF.jpg", "y.NEF.arp")
    pair = str(tmp_path / "ohne/y.NEF.jpg"), str(tmp_path / "neu/y.NEF.jpg")
    assert sidecars.plan([pair]) == [(str(tmp_path / "ohne/y.NEF.arp"), str(tmp_path / "neu/y.NEF.arp"))]


def test_companions_never_share_a_new_name(tmp_path):
    def rename(folder, *pairs):
        batch.rename([(str(folder / old), str(folder / new)) for old, new in pairs], lambda *_: None)

    one, two, three = tmp_path / "1", tmp_path / "2", tmp_path / "3"
    files(one, "x.NEF.jpg", "x.NEF.xmp", "x.NEF.jpg.xmp")  # das RAW fehlt
    rename(one, ("x.NEF.jpg", "Urlaub_x.NEF.jpg"))
    assert names(one) == ["Urlaub_x.NEF.jpg", "Urlaub_x.NEF.jpg.xmp", "Urlaub_x.NEF.xmp"]
    files(two, "a.NEF.jpg", "b.jpg", "b.wav", "b.jpg.wav")
    rename(two, ("a.NEF.jpg", "b.jpg"), ("b.jpg", "a.NEF.jpg"))
    assert names(two) == ["a.NEF.jpg", "a.NEF.jpg.wav", "a.NEF.wav", "b.jpg"]
    # Neben dem RAW bliebe nur ein Name für beide
    files(three, "a.jpg", "a.arp", "a.jpg.arp", "b.NEF")
    before = names(three)
    with pytest.raises(FileExistsError, match="a.arp"):
        rename(three, ("a.jpg", "b.NEF.jpg"))
    assert names(three) == before
    # Kommt das RAW im selben Lauf dazu, gilt dasselbe wie für eins, das schon da ist
    (three / "a.jpg.arp").unlink()
    rename(three, ("b.NEF", "c.NEF"), ("a.jpg", "c.NEF.jpg"))
    assert names(three) == ["c.NEF", "c.NEF.jpg", "c.NEF.jpg.arp"]


def test_xmp_of_two_raws_stays_apart(tmp_path):
    files(tmp_path, "x.NEF", "x.NEF.dng", "x.NEF.xmp")
    finder = sidecars.Finder()
    assert xmp._destination(tmp_path / "x.NEF.dng", finder) == tmp_path / "x.NEF.dng.xmp"
    assert xmp._destination(tmp_path / "x.NEF", finder) == tmp_path / "x.NEF.xmp"


def test_copy_next_to_a_raw_that_is_copied_too(tmp_path):
    source, target = tmp_path / "Karte", tmp_path / "Ziel"
    files(source, "a.NEF.jpg", "a.NEF.arp")
    files(target, "a.NEF")
    batch.transfer([str(source / "a.NEF.jpg"), str(target / "a.NEF")], target, False, lambda *_: None)
    assert names(target) == ["a (2).NEF", "a.NEF", "a.NEF.jpg", "a.NEF.jpg.arp"]
