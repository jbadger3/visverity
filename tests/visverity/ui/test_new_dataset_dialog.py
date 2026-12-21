from PySide6.QtWidgets import QApplication, QCheckBox, QWidget
import pytest

from visverity.ui.dialogs import NewDatasetDialog


@pytest.mark.parametrize("initial", [False, True])
def test_version_using_oxen_defaults_and_user_choice(initial: bool) -> None:
    _app = QApplication.instance() or QApplication([])
    parent = QWidget()
    dialog = NewDatasetDialog(parent, version_using_oxen=initial)
    assert dialog.version_using_oxen is initial
    checkbox = dialog.findChild(QCheckBox)
    assert checkbox is not None
    checkbox.setChecked(not initial)
    assert dialog.version_using_oxen is (not initial)
    dialog.deleteLater()
    parent.deleteLater()


def test_version_using_oxen_defaults_to_false() -> None:
    _app = QApplication.instance() or QApplication([])
    dialog = NewDatasetDialog()
    assert dialog.version_using_oxen is False
    dialog.deleteLater()
