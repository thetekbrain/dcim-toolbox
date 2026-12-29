import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


@pytest.fixture(scope="session")
def app():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def library_only(monkeypatch):
    """„Ist das dein Archiv?“ beim Hinzufügen beantworten Tests mit „Nur Bibliothek“, sonst bliebe der Lauf hängen."""
    from dip_workbench.ui.archive_dialog import AddDialog
    monkeypatch.setattr(AddDialog, "exec", lambda self: self._only.click() or self.result())
