"""Zeit und Ort prüfen (Phase 5). Nach den Revisor-Tests `time-check.test.mjs`, ohne echte Dateien."""

from datetime import datetime

import pytest

from dip_workbench.geo import Zone
from dip_workbench.timing import zones
from dip_workbench.timing.hints import Capture, Settings, check

THAI, BERLIN = (13.75, 100.5), (52.52, 13.4)
SETTINGS = Settings(home_zone="Europe/Berlin", night_start=0, night_end=5, cluster_gap=120)


def zone_of(lat, lon):
    return Zone("TH", "Thailand", "Asia/Bangkok") if lat < 30 else Zone("DE", "Deutschland", "Europe/Berlin")


def at(text):
    return datetime.strptime(text, "%Y-%m-%d %H:%M:%S")


def test_zones_convert_and_refuse_daylight_saving_gaps():
    assert zones.offset_at("Asia/Bangkok", at("2025-03-07 02:48:58")) == "+07:00"
    assert zones.wall_offset("Europe/Berlin", at("2025-07-01 12:00:00")) == "+02:00"
    assert zones.offset_zone("+07:00") == "Etc/GMT-7" and zones.offset_zone("-03:00") == "Etc/GMT+3"
    assert zones.offset_zone("+05:30") is None and zones.offset_zone("+00:00") == "UTC"
    assert zones.convert(at("2025-03-07 03:48:58"), "Etc/GMT-1", "Asia/Bangkok") == at("2025-03-07 09:48:58")
    with pytest.raises(ValueError, match="doppeldeutig"):
        zones.to_utc(at("2025-10-26 02:30:00"), "Europe/Berlin")
    with pytest.raises(ValueError, match="nicht"):
        zones.to_utc(at("2025-03-30 02:30:00"), "Europe/Berlin")
    with pytest.raises(ValueError):
        zones.offset_at("Mond/Basis", at("2025-01-01 00:00:00"))
    assert zones.valid(zones.system_zone())


def test_a_camera_left_on_home_time_abroad_is_flagged_per_series():
    result = check([
        # Das JPEG hat GPS, das RAF derselben Aufnahme nicht
        Capture("a/x.jpg", "Fuji", at("2025-03-07 03:48:58"), "+01:00", THAI),
        Capture("a/x.raf", "Fuji", at("2025-03-07 03:48:58"), "+01:00"),
        Capture("a/y.jpg", "Fuji", at("2025-03-07 13:00:00"), "+07:00", THAI),
        # GPS sagt 02:48:58 UTC, die Kamera 03:48:58 bei +07:00, also 20:48:58 UTC am Vortag: die Uhr geht falsch
        Capture("b/x.jpg", "Ricoh", at("2025-03-07 03:48:58"), "+07:00", THAI, gps_time=at("2025-03-07 02:48:58")),
        Capture("c/x.jpg", "Leica", at("2025-03-08 12:00:00"), "", BERLIN),  # zu Hause mittags: nichts
    ], SETTINGS, zone_of)
    assert result.counts["zone"] == 2 and result.counts["clock"] == 1
    assert result.counts["night"] == 1  # 03:48 bei +01:00 ist 09:48 in Bangkok: Die Zone erklärt es
    zone = next(s for s in result.series if s.kind == "zone")
    assert (zone.count, zone.total, zone.expected, zone.offset) == (2, 3, "+07:00", "+01:00")
    assert zone.place.country_name == "Thailand" and zone.paths == ("a/x.jpg", "a/x.raf")
    assert result.corrections["a/x.raf"] == (at("2025-03-07 09:48:58"), "+07:00")
    assert next(s for s in result.series if s.kind == "clock").hours == -6
    none = check([Capture("e.jpg", "Fuji", at("2025-07-01 12:00:00"), "", THAI)], SETTINGS, zone_of)
    assert (none.series[0].offset, none.series[0].assumed) == ("+02:00", True)
    assert none.corrections["e.jpg"] == (at("2025-07-01 17:00:00"), "+07:00")
    # Gleicher Anfang und gleiches Ende schalten den Nachthinweis ab, das Fenster darf über Mitternacht gehen
    night = Capture("f.jpg", "Fuji", at("2025-03-08 03:00:00"), "+01:00")
    assert check([night], Settings(night_start=3, night_end=3), zone_of).counts["night"] == 0
    late = Capture("g.jpg", "Fuji", at("2025-03-08 23:30:00"), "+01:00")
    assert check([late], Settings(night_start=23, night_end=5), zone_of).counts["night"] == 1


def test_places_come_from_manual_positions_or_other_devices_else_missing():
    fuji = Capture("f.jpg", "Fuji", at("2025-03-07 09:48:58"), "+01:00")
    drone = Capture("d.jpg", "DJI FC3582", at("2025-03-07 15:00:00"), "+07:00", THAI)
    lent = check([fuji, drone], SETTINGS, zone_of)
    zone = next(s for s in lent.series if s.kind == "zone")
    assert (zone.source, zone.lender, zone.expected) == ("device", "DJI FC3582", "+07:00")
    assert lent.counts["missing"] == 0 and lent.borrowed == {"f.jpg": THAI}
    alone = check([fuji], SETTINGS, zone_of)
    assert alone.counts["missing"] == 1 and alone.series[0].kind == "missing" and not alone.borrowed
    manual = check([Capture("f.jpg", "Fuji", fuji.local, "+01:00", THAI, manual=True)], SETTINGS, zone_of)
    assert manual.counts["missing"] == 0 and (manual.series[0].kind, manual.series[0].source) == ("zone", "manual")


def test_time_clusters_lend_places_and_reveal_a_shifted_camera():
    phone = [Capture(f"p/{t}.heic", "Apple iPhone 13", at(f"2023-05-19 {t}"), "+07:00", THAI)
             for t in ("09:30:00", "10:00:00", "10:30:00", "11:00:00")]
    # Drohne ohne Abstand, Uhr auf Ortszeit: als +02:00 gelesen fünf Stunden zu spät
    drone = [Capture(f"d/{t}.jpg", "DJI FC3582", at(f"2023-05-19 {t}")) for t in ("09:45:00", "10:15:00", "10:45:00")]
    # Fuji auf Berliner Zeit: UTC stimmt, sie liegt in der Gruppe des Telefons und leiht sich dessen Ort
    fuji = [Capture(f"f/{t}.raf", "FUJIFILM X-T3", at(f"2023-05-19 {t}"), "+02:00") for t in ("04:40:00", "05:10:00")]
    result = check(phone + drone + fuji, SETTINGS, zone_of)
    shift = next(s for s in result.series if s.kind == "shift")
    assert (shift.camera, shift.count, shift.hours, shift.offset, shift.expected, shift.lender) == (
        "DJI FC3582", 3, -5, "+02:00", "+07:00", "Apple iPhone 13")
    fuji_zone = next(s for s in result.series if s.kind == "zone" and s.camera == "FUJIFILM X-T3")
    assert (fuji_zone.source, fuji_zone.lender, fuji_zone.expected) == ("cluster", "Apple iPhone 13", "+07:00")
    assert not any(s.kind == "shift" and s.camera == "FUJIFILM X-T3" for s in result.series)
    assert result.counts["missing"] == 0
    assert not any(s.camera == "Apple iPhone 13" for s in result.series)
    # Die Fuji wird umgerechnet, die Drohne behält ihre Uhrzeit und bekommt nur den richtigen Abstand
    assert result.corrections["f/04:40:00.raf"] == (at("2023-05-19 09:40:00"), "+07:00")
    assert result.corrections["d/09:45:00.jpg"] == (at("2023-05-19 09:45:00"), "+07:00")
    assert result.borrowed["f/04:40:00.raf"] == THAI


def camera_jpeg(path, taken="2025:03:07 03:48:58", offset="+01:00", suffix_bytes=b"Herstellerdaten"):
    """JPEG wie aus der Kamera: mit Herstellerdaten und Abstand zu UTC."""
    from PIL import Image
    exif = Image.Exif()
    exif[0x010F], exif[0x0110] = "FUJIFILM", "X-T5"
    details = {0x9003: taken, 0x9004: taken, 0x927C: suffix_bytes}
    if offset:
        details[0x9011] = details[0x9012] = offset
    exif[0x8769] = details
    exif[0x8825] = {1: "N", 2: (13.0, 45.0, 0.0), 3: "E", 4: (100.0, 30.0, 0.0), 7: (2.0, 48.0, 58.0),
                    29: "2025:03:07"}  # GPS-Zeit in UTC
    Image.new("RGB", (40, 30), "red").save(path, exif=exif.tobytes())
    return str(path)


def test_correct_replaces_only_the_date_fields_in_place(tmp_path):
    from dip_workbench import metadata, redate
    path = camera_jpeg(tmp_path / "a.jpg")
    before = open(path, "rb").read()
    assert redate.correct(path, at("2025-03-07 09:48:58"), "+07:00") == "+01:00"
    after = open(path, "rb").read()
    meta = metadata.read(path)
    assert (meta.taken, meta.offset) == (at("2025-03-07 09:48:58"), "+07:00")
    assert len(after) == len(before) and b"Herstellerdaten" in after  # nichts verschoben, Herstellerdaten heil
    assert sum(a != b for a, b in zip(before, after)) <= 2 * 19 + 2 * 6
    redate.correct(path, at("2025-03-07 03:48:58"), "+01:00")
    assert open(path, "rb").read() == before  # zurückgeschrieben: Byte für Byte wie vorher
    tiff = tmp_path / "b.tif"
    from PIL import Image
    exif = Image.Exif()
    exif[0x8769] = {0x9003: "2025:03:07 03:48:58"}
    Image.new("RGB", (8, 8)).save(tiff, exif=exif.tobytes())
    assert redate.correct(str(tiff), at("2025-03-07 09:48:58"), "+07:00") == ""  # ohne Feld für den Abstand
    assert metadata.read(tiff).taken == at("2025-03-07 09:48:58")
    plain = tmp_path / "c.jpg"
    Image.new("RGB", (8, 8)).save(plain)
    with pytest.raises(ValueError, match="kein Aufnahmedatum"):
        redate.correct(str(plain), at("2025-03-07 09:48:58"))
    with pytest.raises(ValueError):
        redate.correct(str(tmp_path / "d.mov"), at("2025-03-07 09:48:58"))


def test_corrections_live_in_the_catalog_and_reach_the_files_only_on_request(tmp_path):
    from dip_workbench import batch, metadata
    from dip_workbench.catalog import Catalog
    from dip_workbench.timing import facts
    catalog = Catalog(tmp_path / "catalog.db")
    path, raw = camera_jpeg(tmp_path / "a.jpg"), tmp_path / "a.raf"
    raw.write_bytes(b"roh")
    for p in (path, str(raw)):
        catalog.save_metadata(catalog.ensure(p), "2025-03-07 03:48:58", None, None, None)
    found = facts.captures(catalog, [path, str(raw)])
    assert [(c.path, c.offset, c.point is not None, c.gps_time) for c in found] == [
        (path, "+01:00", True, at("2025-03-07 02:48:58"))]
    fix = {path: (at("2025-03-07 09:48:58"), "+07:00"), str(raw): (at("2025-03-07 09:48:58"), "+07:00")}
    done = facts.apply(catalog, fix)
    assert sorted(done.changed) == sorted(fix) and not done.written
    assert metadata.read(path).taken == at("2025-03-07 03:48:58")  # Datei unverändert
    assert catalog.info([path])[path].taken.startswith("2025-03-07 09:48:58")
    # Erneutes Einlesen der unveränderten Datei behält die Korrektur
    catalog.save_metadata(catalog.ensure(path), "2025-03-07 03:48:58", None, None, None)
    assert catalog.info([path])[path].taken.startswith("2025-03-07 09:48:58")
    assert catalog.corrected([batch.Source(path, at("2025-03-07 03:48:58"))])[0].taken == at("2025-03-07 09:48:58")
    assert facts.captures(catalog, [path])[0].local == at("2025-03-07 09:48:58")
    # Auf Wunsch in die Datei; die RAW-Datei bleibt im Katalog korrigiert
    done = facts.apply(catalog, fix, write=True)
    assert done.written == [path] and not done.errors
    assert metadata.read(path).offset == "+07:00" and catalog.retimed([path])[path].file_offset == "+01:00"
    catalog.save_metadata(catalog.ensure(path), "2025-03-07 09:48:58", None, None, None)  # neu eingelesen
    assert catalog.retimed([path])[path].original == at("2025-03-07 03:48:58")
    undone = facts.undo(catalog, [path, str(raw)])
    assert sorted(undone.changed) == sorted(fix) and undone.written == [path]
    assert (metadata.read(path).taken, metadata.read(path).offset) == (at("2025-03-07 03:48:58"), "+01:00")
    assert catalog.info([path])[path].taken.startswith("2025-03-07 03:48:58") and not catalog.retimed([path])
    # Anderswo geänderte Datei: Die Datei hat recht, die Korrektur fällt weg
    facts.apply(catalog, {path: fix[path]})
    catalog.save_metadata(catalog.ensure(path), "2025-01-01 10:00:00", None, None, None)
    assert not catalog.retimed([path])
    catalog.close()


def test_time_dialog_corrects_writes_on_request_takes_places_and_undoes(tmp_path, app, monkeypatch):
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication, QMessageBox
    from dip_workbench import metadata
    from dip_workbench.catalog import Catalog
    from dip_workbench.ui import time_dialog
    from dip_workbench.ui.common import Tasks
    from dip_workbench.ui.time_dialog import TimeDialog
    from PIL import Image

    monkeypatch.setattr(time_dialog, "_zone_lookup", lambda model_dir: zone_of)
    catalog = Catalog(tmp_path / "catalog.db")
    path = camera_jpeg(tmp_path / "a.jpg")
    # Zweites Gerät ohne GPS kurz danach, in Berliner Zeit: leiht sich den Ort
    exif = Image.Exif()
    exif[0x0110] = "Ricoh"
    exif[0x8769] = {0x9003: "2025:03:07 03:58:58", 0x9011: "+01:00"}
    other = tmp_path / "b.jpg"
    Image.new("RGB", (8, 8)).save(other, exif=exif.tobytes())
    for p in (path, str(other)):
        catalog.save_metadata(catalog.ensure(p), "2025-03-07 03:48:58", None, None, None)
    settings = QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat)
    settings.setValue("timing/home_zone", "Europe/Berlin")
    tasks = Tasks()

    def settle():
        for _ in range(4):
            tasks.pool.waitForDone()
            QApplication.processEvents()

    dialog = TimeDialog([path, str(other)], catalog, tasks, settings)
    settle()
    kinds = [dialog._rows.topLevelItem(i).text(0) for i in range(dialog._rows.topLevelItemCount())]
    assert kinds.count("Falsche Zeitzone") == 2 and "Nachts aufgenommen" not in kinds
    dialog._rows.selectAll()
    assert dialog._fix.text() == "2 Zeiten korrigieren" and dialog._place.isEnabled()
    assert "03:48:58 (+01:00) → 07.03.2025 09:48:58 (+07:00)" in dialog._example.text()
    dialog.take_places()
    settle()
    assert catalog.location(str(other)) == (13.75, 100.5)
    dialog._rows.selectAll()
    dialog._write.setChecked(True)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    dialog.correct()
    settle()
    assert dialog.changed and "2 Zeiten korrigiert · 2 Dateien geändert" in dialog._status.text()
    assert metadata.read(path).taken == at("2025-03-07 09:48:58")
    assert not any(dialog._rows.topLevelItem(i).text(0) == "Falsche Zeitzone"
                   for i in range(dialog._rows.topLevelItemCount()))
    assert dialog._undo.isEnabled()
    dialog.undo()
    settle()
    assert metadata.read(path).taken == at("2025-03-07 03:48:58") and not catalog.retimed([path, str(other)])
    for mode in ("light", "dark"):
        dialog.show()
        QApplication.processEvents()
        assert not dialog.grab().isNull()
    dialog.close()
    tasks.shutdown()
    catalog.close()
