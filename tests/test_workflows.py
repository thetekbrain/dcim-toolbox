from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from dip_workbench.catalog import Catalog
from dip_workbench.workflows import Step
from test_core import photo
from test_ui import folder, wait_for, window  # noqa: F401


def test_workflow_preview_and_execution(tmp_path):
    image = photo(tmp_path / "bild.jpg")
    video = tmp_path / "film.mp4"
    video.write_bytes(b"Video")
    files = (image, str(video), str(tmp_path / "fehlt.jpg"))
    catalog = Catalog(tmp_path / "catalog.db")
    album = catalog.create_album("Portfolio")
    catalog.set_rating(list(files[:2]), 4)
    catalog.add_to_album(album, [image])
    catalog.add_tags([image], ["Ausgewählt"])
    steps = (Step("rating", 4), Step("album", album), Step("tag", "Ausgewählt"))
    preview = catalog.preview_workflow(files, steps)
    assert (preview.selected, preview.unavailable) == (3, 1)
    assert [effect.paths for effect in preview.effects] == [files[:2], files[1:2], files[1:2]]
    assert [effect.existing for effect in preview.effects] == [0, 1, 1]
    assert catalog.album_paths(album) == [image]
    assert catalog.info([str(video)])[str(video)].tags == ()

    catalog.set_rating([str(video)], 3)
    assert not catalog.execute_workflow(files, steps, preview)
    assert catalog.album_paths(album) == [image]
    catalog.set_rating([str(video)], 4)
    assert catalog.execute_workflow(files, steps, preview)
    assert set(catalog.album_paths(album)) == set(files[:2])
    assert catalog.info([str(video)])[str(video)].tags == ("Ausgewählt",)
    assert not catalog.preview_workflow(files, steps).paths
    assert video.read_bytes() == b"Video"
    catalog.close()


def test_saved_steps_survive_backup_and_missing_album(tmp_path):
    database = tmp_path / "catalog.db"
    catalog = Catalog(database)
    album = catalog.create_album("Portfolio")
    steps = (Step("album", album), Step("rating", 4), Step("tag", "Ausgewählt"))
    workflow = catalog.save_workflow(None, "Portfolio sammeln", steps)
    catalog.close()

    catalog = Catalog(database)
    catalog.copy_to(tmp_path / "backup.db")
    catalog.delete_album(album)
    assert catalog.workflow_steps(workflow) == (Step("album", None), *steps[1:])
    catalog.replace_with(tmp_path / "backup.db")
    assert catalog.workflows() == [(workflow, "Portfolio sammeln")]
    assert catalog.workflow_steps(workflow) == steps
    catalog.delete_workflow(workflow)
    assert not catalog.workflows()
    assert not catalog.workflow_steps(workflow)
    catalog.close()


def test_workflow_from_navigation(window, folder):
    w = window
    page = w.workflows
    picture = str(folder / "Bild 5.jpg")
    film = str(folder / "film.mp4")
    w.catalog.set_rating([picture, film], 4)
    album = w.catalog.create_album("Portfolio")
    for path in (picture, film):
        index = w.proxy.mapFromSource(w.model.index(w.model.row_of(path), 0))
        w.grid.scrollTo(index)
        point = w.grid._delegate.check_rect(w.grid.visualRect(index)).center()
        QTest.mouseClick(w.grid.viewport(), Qt.MouseButton.LeftButton, pos=point)
    assert set(w.targets()) == {picture, film}
    w._side_choice.button(2).click()
    assert w.pages.currentWidget() is page
    wait_for(lambda: page._editor.isEnabled())
    assert page._steps == [] and page._name.text() == ""  # leer: Bausteine fügt man selbst hinzu
    assert not page._save.isEnabled() and not page._run.isEnabled()
    for position, step in enumerate((Step("rating", 4), Step("album", None), Step("tag", ""))):
        page._insert(position, step)
    page._name.setText("Portfolio sammeln")
    page._change_value(1, album)
    page._change_value(2, "Ausgewählt")
    page._save.click()
    assert w.catalog.workflows() == [(page._id, "Portfolio sammeln")]
    wait_for(page._run.isEnabled)
    assert set(page._model.paths()) == {picture, film}
    video_index = page._model.index(page._model.row_of(film), 0)
    point = page.grid._delegate.check_rect(page.grid.visualRect(video_index)).center()
    QTest.mouseClick(page.grid.viewport(), Qt.MouseButton.LeftButton, pos=point)
    wait_for(lambda: page._preview is not None and page._preview.paths == (picture,))
    assert video_index.data(Qt.ItemDataRole.CheckStateRole) == Qt.CheckState.Unchecked
    assert film in page._model.paths()
    page._run.click()
    wait_for(lambda: not page.running and page._preview is not None)
    assert w.catalog.album_paths(album) == [picture]
    assert not page._preview.paths
    assert not page._run.isEnabled()
    video_index = page._model.index(page._model.row_of(film), 0)
    QTest.mouseClick(page.grid.viewport(), Qt.MouseButton.LeftButton,
                     pos=page.grid._delegate.check_rect(page.grid.visualRect(video_index)).center())
    wait_for(lambda: page._preview is not None and page._preview.paths == (film,))
    page._run.click()
    wait_for(lambda: not page.running and page._preview is not None)
    assert set(w.catalog.album_paths(album)) == {picture, film}
    assert not page._run.isEnabled()

    page._new.click()
    saved = page._saved.topLevelItem(0)
    page._saved.itemClicked.emit(saved, 0)
    assert page._name.text() == "Portfolio sammeln"
    assert page._steps == [Step("rating", 4), Step("album", album), Step("tag", "Ausgewählt")]
    page.can_discard = lambda: True  # sonst fragt das Schließen nach dem Entwurf
    page._insert(3, Step("tag", "Entwurf"))  # nicht gespeichert
    w._side_choice.button(0).click()
    assert w.pages.currentWidget() is w._browser
    # Beim nächsten Betreten ist die Seite wieder leer, gespeicherte Workflows stehen links
    w._side_choice.button(2).click()
    wait_for(lambda: page._editor.isEnabled())
    assert page._steps == [] and page._name.text() == "" and page._id is None
    assert page._saved.topLevelItemCount() == 1
    w._side_choice.button(0).click()


def test_folder_and_album_menu_start_workflow_and_organize(window, folder, monkeypatch):
    from PySide6.QtWidgets import QMenu

    from dip_workbench.ui import main_window
    w = window
    w.catalog.add_root(str(folder))
    w.start_index()
    wait_for(lambda: not w._indexing)
    album = w.catalog.create_album("Reise")
    w.catalog.add_to_album(album, [str(folder / "Bild 5.jpg")])
    w._load_library_tree()
    menus = []

    class Recording(QMenu):
        def exec(self, *args):
            menus.append({action.text(): action for action in self.actions()})

    monkeypatch.setattr(main_window, "QMenu", Recording)

    def menu_of(view):
        item = next(item for item in _tree_items(w._library) if tuple(item.data(0, Qt.ItemDataRole.UserRole)) == view)
        w._library.scrollToItem(item)
        w._library_menu(w._library.visualItemRect(item).center())
        return menus[-1]

    opened = []
    monkeypatch.setattr(main_window, "OrganizeDialog", lambda paths, roots, tasks, settings, parent, root, **_: (
        opened.append((sorted(paths), root)), type("Rejected", (), {"exec": lambda self: 0, "moves": []})())[1])
    menu_of(("folder", str(folder)))["Dateien organisieren …"].trigger()
    assert opened[-1] == (sorted(w.catalog.in_folder(str(folder))), str(folder)) and len(opened[-1][0]) == 7
    menu_of(("folder", str(folder)))["Workflow für diesen Ordner …"].trigger()
    assert w.pages.currentWidget() is w.workflows
    wait_for(lambda: w.workflows._editor.isEnabled())
    assert set(w.workflows._selected) == set(w.catalog.in_folder(str(folder)))
    w.show_library(("all",))
    view = next(tuple(i.data(0, Qt.ItemDataRole.UserRole)) for i in _tree_items(w._library)
                if (i.data(0, Qt.ItemDataRole.UserRole) or [None])[0] == "album")
    actions = menu_of(view)
    actions["Dateien organisieren …"].trigger()
    assert opened[-1] == ([str(folder / "Bild 5.jpg")], "")
    actions["Workflow für diese Sammlung …"].trigger()
    assert w.workflows._selected == (str(folder / "Bild 5.jpg"),)


def test_archive_in_the_library_tree(window, folder, monkeypatch, tmp_path):
    from PySide6.QtWidgets import QMenu, QMessageBox

    from dip_workbench.archive import registry, store
    from dip_workbench.ui import archive_dialog, main_window
    w = window
    root = tmp_path / "Archiv"
    for name in ("2024/05", "_import/Kamera"):
        (root / name).mkdir(parents=True)
    for source, target in (("Bild 5.jpg", "2024/05/a.jpg"), ("Bild 10.jpg", "_import/Kamera/b.jpg")):
        (root / target).write_bytes((folder / source).read_bytes())
    root = root.resolve()
    menus = []

    class Recording(QMenu):
        def exec(self, *args):
            menus.append({action.text(): action for action in self.actions() if action.text()})

    monkeypatch.setattr(main_window, "QMenu", Recording)

    def node(view):
        return next((item for item in _tree_items(w._library)
                     if tuple(item.data(0, Qt.ItemDataRole.UserRole)) == view), None)

    def menu_of(view):
        w._library.scrollToItem(node(view))
        w._library_menu(w._library.visualItemRect(node(view)).center())
        return menus[-1]

    # Registriert, aber nicht in der Bibliothek: steht trotzdem da und lässt sich bedienen
    entry = store.register(w.catalog, str(root), "U", "1", "dip", "{jahr}/{monat}")
    store.set_sorting(w.catalog, entry.id, "_import", "")
    w._load_library_tree()
    assert node(("archive", str(root))).text(0) == "Archiv"
    assert "Nicht in der Bibliothek" in node(("archive", str(root))).toolTip(0)
    opened = []
    monkeypatch.setattr(w, "check_archive", lambda archive_id=None: opened.append(("check", archive_id)))
    monkeypatch.setattr(w, "sort_archive", lambda archive_id=None: opened.append(("sort", archive_id)))
    w._library_clicked(node(("archive", str(root))))
    assert opened.pop() == ("check", entry.id)
    w._library.setCurrentItem(node(("archive", str(root))))
    w._side_choice.button(2).click()
    w._side_choice.button(1).click()  # zurück zur Bibliothek: keine stehen gebliebene Workflow-Seite
    assert w._view == ("all",)
    empty = tmp_path.resolve() / "Bilder" / "Leer"
    empty.mkdir(parents=True)
    second = store.register(w.catalog, str(empty), "U", "2")
    w.catalog.add_root(str(empty.parent))
    w._load_library_tree()
    assert "Noch nichts erfasst" in node(("archive", str(empty))).toolTip(0)
    assert "Zur Bibliothek hinzufügen" not in menu_of(("archive", str(empty)))
    w.catalog.remove_root(str(empty.parent))
    store.forget(w.catalog, second.id)
    w._load_library_tree()
    menu_of(("archive", str(root)))["Zur Bibliothek hinzufügen"].trigger()
    wait_for(lambda: not w._indexing and node(("folder", str(root / "2024" / "05"))))

    # In der Bibliothek: Kennzeichen, die Inbox ist der eigene Abschnitt „Import“
    top = node(("folder", str(root)))
    assert node(("archive", str(root))) is None and not top.icon(0).isNull() and "{jahr}/{monat}" in top.toolTip(0)
    assert [top.child(i).text(0) for i in range(top.childCount())] == ["2024"]
    inbox = w._library.topLevelItem(1)
    assert inbox is node(("import", str(root / "_import"))) and inbox.text(0) == "Import" and inbox.text(1) == "1"
    assert "Inbox des Archivs" in inbox.toolTip(0) and not inbox.icon(0).isNull()
    assert inbox.child(0).text(0) == "Kamera"
    # „Alle Medien“ und Zeitleiste lassen sie aus, der Abschnitt selbst zeigt sie
    inside, waiting = str(root / "2024/05/a.jpg"), str(root / "_import/Kamera/b.jpg")
    assert w.catalog.count_files() == 2 and w.catalog.count_gallery() == 1
    assert sum(count for _, count in w.catalog.months()) == 1
    assert [p for month, _ in w.catalog.months() for p in w.catalog.in_period(month)] == [inside]
    w.show_library(("all",))
    wait_for(lambda: w.model.paths() == [inside])
    w._library_clicked(inbox)
    wait_for(lambda: w.model.paths() == [waiting])
    w.show_library(("all",))
    wait_for(lambda: w.model.paths() == [inside])
    actions = menu_of(("folder", str(root)))
    assert "Zur Bibliothek hinzufügen" not in actions and "Als Archiv führen …" not in actions
    actions["Archiv prüfen …"].trigger()
    actions["Ins Archiv einsortieren …"].trigger()
    menu_of(("import", str(root / "_import")))["Ins Archiv einsortieren …"].trigger()
    assert opened == [("check", entry.id), ("sort", entry.id), ("sort", entry.id)]
    assert not {"Archiv prüfen …", "Als Archiv führen …"} & menu_of(("folder", str(root / "2024"))).keys()

    # Einstellen, entfernen und wieder zum Archiv machen
    monkeypatch.setattr(archive_dialog.OrderDialog, "exec", lambda self: self._inbox.setText("2024") or 1)
    actions["Archiv einstellen …"].trigger()
    assert store.sorting(w.catalog, entry.id) == ("2024", "") and node(("folder", str(root / "_import"))).text(0) == "_import"
    wait_for(lambda: w.model.paths() == [waiting])  # „Alle Medien“ folgt der neuen Inbox
    monkeypatch.setattr(archive_dialog, "ask_forget", lambda root, parent: True)
    menu_of(("folder", str(root)))["Nicht mehr als Archiv führen …"].trigger()
    wait_for(lambda: not store.archives(w.catalog) and node(("folder", str(root))).icon(0).isNull())
    wait_for(lambda: sorted(w.model.paths()) == sorted([inside, waiting]))
    warned = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: warned.append(args[-1]))
    monkeypatch.setattr(registry, "system_probe", lambda r: registry.Volume("/dev/x", "exfat", str(tmp_path), "U", True))
    menu_of(("folder", str(root)))["Als Archiv führen …"].trigger()
    wait_for(lambda: warned)
    assert "EXFAT" in warned[0].upper() and not store.archives(w.catalog)
    monkeypatch.setattr(registry, "system_probe", lambda r: registry.Volume("/dev/x", "apfs", str(tmp_path), "U", True))
    menu_of(("folder", str(root)))["Als Archiv führen …"].trigger()
    wait_for(lambda: store.archives(w.catalog))
    assert store.sorting(w.catalog, store.archives(w.catalog)[0].id)[0] == "2024"
    assert (root / "2024" / "05" / "a.jpg").exists()


def test_adding_a_folder_asks_once_for_the_archive(window, folder, monkeypatch, tmp_path):
    from dip_workbench.archive import registry, store
    from dip_workbench.ui import dialogs, main_window
    from dip_workbench.ui.archive_dialog import AddDialog
    w = window
    root = tmp_path.resolve() / "Archiv"
    for name in ("2024/05", "_import"):
        (root / name).mkdir(parents=True)
        (root / name / "a.jpg").write_bytes((folder / "Bild 5.jpg").read_bytes())
    monkeypatch.setattr(registry, "system_probe", lambda r: registry.Volume("/dev/x", "apfs", str(tmp_path), "U", True))
    asked = []

    def answer(archive):
        def run(dialog):
            asked.append(dialog._root)
            if archive is None:
                dialog.reject()
                return dialog.result()
            wait_for(lambda: "erkannt:" in dialog._found.text())
            (dialog._ok if archive else dialog._only).click()
            return dialog.result()
        monkeypatch.setattr(AddDialog, "exec", run)

    answer(None)  # abgebrochen: nichts aufgenommen
    w._include_folder(str(root))
    assert asked == [str(root)] and not w.catalog.roots()
    answer(True)
    w._include_folder(str(root))
    wait_for(lambda: store.archives(w.catalog) and not w._indexing)
    entry = store.archives(w.catalog)[0]
    assert w.catalog.roots() == [str(root)] and entry.pattern == "{jahr}/{monat}"
    assert store.sorting(w.catalog, entry.id) == ("_import", "")

    # Schon Archiv: aus der Bibliothek genommen, bietet es die Begrüßung an, ohne noch einmal zu fragen
    w.catalog.remove_root(str(root))
    w._roots_changed()
    w.show_library(("all",))
    assert w.welcome.archive.isVisibleTo(w.welcome) and "Archiv" in w.welcome.archive.text()
    w.welcome.archive.click()
    assert w.catalog.roots() == [str(root)] and len(asked) == 2
    wait_for(lambda: not w._indexing)

    # „Bibliotheksordner …“ fragt genauso
    answer(False)
    monkeypatch.setattr(dialogs.QFileDialog, "getExistingDirectory", lambda *a: str(folder))
    monkeypatch.setattr(main_window.LibraryDialog, "exec", lambda self: self._add())
    monkeypatch.setattr(AddDialog, "exec", lambda self: asked.append(self._root) or self._only.click() or self.result())
    w.edit_library()
    assert asked[-1] == str(folder) and sorted(w.catalog.roots()) == sorted([str(root), str(folder)])
    assert len(store.archives(w.catalog)) == 1
    wait_for(lambda: not w._indexing)

    # … und prüft wie die anderen Wege: nichts doppelt, nicht das Startlaufwerk, ganze Laufwerke nur nach Rückfrage
    from PySide6.QtWidgets import QMessageBox
    from dip_workbench import volumes
    told, count, before = [], len(asked), w.catalog.roots()
    monkeypatch.setattr(QMessageBox, "information", lambda *a: told.append(a[2]))
    monkeypatch.setattr(QMessageBox, "question", lambda *a: told.append(a[2]) or QMessageBox.StandardButton.No)
    disk = tmp_path / "Platte"
    disk.mkdir()
    w._drives = [volumes.Volume(str(disk), "Platte", "external")]
    for path in (folder / "unter", "/", disk):
        monkeypatch.setattr(dialogs.QFileDialog, "getExistingDirectory", lambda *a, path=path: str(path))
        w.edit_library()
    assert ["schon" in told[0], "Startlaufwerk" in told[1], "aufnehmen?" in told[2]] == [True] * 3
    assert len(asked) == count and w.catalog.roots() == before


def _tree_items(tree):
    stack = [tree.topLevelItem(i) for i in range(tree.topLevelItemCount())]
    while stack:
        item = stack.pop()
        item.setExpanded(True)
        yield item
        stack += [item.child(i) for i in range(item.childCount())]


def test_move_step_in_the_workflow_page(window, folder, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QPushButton
    window.workflows.can_discard = lambda: True  # sonst fragt das Schließen nach dem Entwurf

    from dip_workbench import workflows
    from dip_workbench.ui.workflow_rules import ConditionsEditor, MoveEditor
    w, page = window, window.workflows
    paths = [str(folder / name) for name in ("Bild 5.jpg", "Bild 10.jpg", "film.mp4")]
    w.catalog.set_rating(paths[:1], 5)
    w.open_workflows(paths)
    wait_for(lambda: page._editor.isEnabled())
    target = tmp_path / "Ziel"
    page._load_draft(None, "", (Step("move", workflows.dump_move(workflows.Move(str(target), (), ""))),))
    def shown(kind):  # die neu gezeichnete Karte; die alte wird erst später gelöscht
        return next(widget for widget in page.findChildren(kind) if not widget.isHidden())

    editor = shown(MoveEditor)
    assert "Vervollständige" in page._counts.text()  # weder Regel noch SONST
    next(b for b in editor.findChildren(QPushButton) if b.text() == "Regel hinzufügen").click()
    editor = shown(MoveEditor)
    conditions = shown(ConditionsEditor)
    assert conditions.conditions() == (workflows.Condition(),)  # mindestens 4 Sterne
    move = workflows.load_move(page._steps[0].value)
    assert [rule.pattern for rule in move.rules] == ["{jahr}"]
    editor._otherwise.setText("Rest")
    wait_for(lambda: page._run.isEnabled())
    assert "Verschieben · 3 Dateien" in page._effects.text() and page._targets.isVisible()
    assert set(dict(page._preview.moves).values()) == {
        str(target / "2021" / "Bild 5.jpg"), str(target / "Rest" / "Bild 10.jpg"), str(target / "Rest" / "film.mp4")}
    page._run.click()
    wait_for(lambda: (target / "2021" / "Bild 5.jpg").exists() and not page.running)
    moved = str(target / "2021" / "Bild 5.jpg")
    assert moved in page._selected and w.catalog.info([moved])[moved].rating == 5
    assert "Workflow ausgeführt." in page._footer.text() or page._preview is None


def test_iptc_template_step_in_the_workflow_page(window, folder, monkeypatch):
    import json
    from PySide6.QtWidgets import QComboBox
    from dip_workbench import workflows
    from dip_workbench.ui import workflow_page
    from dip_workbench.ui.workflow_rules import ConditionsEditor, TemplateEditor
    window.workflows.can_discard = lambda: True  # sonst fragt das Schließen nach dem Entwurf
    w, page = window, window.workflows
    w.settings.setValue("iptc/templates", json.dumps({"Studio": {"creator": "Ada", "copyright": "© Ada"}}))
    paths = [str(folder / name) for name in ("Bild 5.jpg", "Bild 10.jpg", "film.mp4")]
    w.catalog.set_text(paths[:1], "copyright", "© Bea")
    w.catalog.add_tags(paths[:1], ["Hund"])
    written = []
    monkeypatch.setattr(w, "_write_xmp", lambda affected, fields: written.append((sorted(affected), fields)))
    w.open_workflows(paths)
    wait_for(lambda: page._editor.isEnabled())
    missing = (workflows.Condition("iptc", "present", "", negate=True, key="copyright"),)
    page._load_draft(None, "", (Step("filter", workflows.dump_conditions(missing)), Step("iptc", "")))

    def shown(kind):
        return next(widget for widget in page.findChildren(kind) if not widget.isHidden())

    # Bedingungen bieten bisher vergebene Werte zur Auswahl an
    shown(ConditionsEditor)._set(0, True, field="tag", op="has", value="", key="")
    def editable():
        return [b for e in page.findChildren(ConditionsEditor) if not e.isHidden()
                for b in e.findChildren(QComboBox) if b.isEditable()]
    wait_for(editable)
    values = editable()[0]
    assert [values.itemText(i) for i in range(values.count())] == ["Hund"]
    page._load_draft(None, "", (Step("filter", workflows.dump_conditions(missing)), Step("iptc", "")))
    assert "Vervollständige" in page._counts.text()
    shown(TemplateEditor).box.setCurrentIndex(shown(TemplateEditor).box.findData("Studio"))
    assert workflows.load_template(page._steps[1].value) == ("Studio", {"creator": "Ada", "copyright": "© Ada"})
    wait_for(lambda: page._run.isEnabled())
    assert "IPTC „Studio“ · 2 Dateien ändern sich" in page._effects.text() and page._changes.isVisible()
    shown_dialogs = []
    monkeypatch.setattr(workflow_page.PreviewDialog, "exec", lambda self: shown_dialogs.append(self) or 0)
    page._changes.click()
    assert shown_dialogs
    page._run.click()
    wait_for(lambda: not page.running and written)
    texts = w.catalog.texts(paths)
    assert texts[paths[0]]["copyright"] == "© Bea" and "creator" not in texts[paths[0]]
    assert texts[paths[2]] == {"copyright": "© Ada", "creator": "Ada"}
    assert written == [(sorted(paths[1:]), ("creator", "copyright"))] or \
        written == [(sorted(paths[1:]), ("copyright", "creator"))]


def test_archive_step_sorts_the_remaining_files_into_the_archive(tmp_path, monkeypatch):
    """Baustein „Ins Archiv einsortieren“ (Phase 4): Ziel nach dem Profil des Archivs, Rest bleibt liegen."""
    from dip_workbench import organize
    from dip_workbench.archive import registry, store
    monkeypatch.setattr(registry, "system_probe",
                        lambda root: registry.Volume("/dev/disk9s1", "apfs", str(tmp_path), "UUID", True))
    (tmp_path / "Daten").mkdir(), (tmp_path / "Archiv").mkdir(), (tmp_path / "Karte").mkdir()
    catalog = Catalog(tmp_path / "Daten" / "catalog.db")
    status, volume, inode = registry.identify(str(tmp_path / "Archiv"), [])
    entry = store.register(catalog, status.root, volume, inode, "dip", "{jahr}/{jahr}-{monat}-{tag}")
    good = photo(tmp_path / "Karte" / "gut.jpg")
    plain = tmp_path / "Karte" / "ohne.jpg"
    plain.write_bytes(b"ohne Datum")
    other = photo(tmp_path / "Karte" / "schlecht.jpg", "green")
    files = (good, str(plain), other)
    catalog.set_rating([good, str(plain)], 4)
    steps = (Step("rating", 4), Step("archive", entry.id))
    assert not Step("archive", None).valid()
    assert catalog.workflow_steps(catalog.save_workflow(None, "Archiv", steps)) == steps
    preview = catalog.preview_workflow(files, steps)
    effect = preview.effects[1]
    assert effect.paths == (good,) and effect.skipped == 1
    assert preview.moves == ((good, str(tmp_path / "Archiv/2024/2024-05-17/gut.jpg")),)
    assert catalog.execute_workflow(files, steps, preview)
    done, errors = organize.run(list(preview.moves), catalog.moved, tmp_path / "Journale")
    assert not errors and (tmp_path / "Archiv/2024/2024-05-17/gut.jpg").exists()
    assert catalog.info([done[0][1]])[done[0][1]].rating == 4
    import pytest
    with pytest.raises(ValueError):
        catalog.preview_workflow(files, (Step("archive", entry.id), Step("move", "{}")))
    catalog.close()
