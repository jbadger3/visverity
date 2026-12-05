from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
)


class OxenUserConfigInputDialog(QDialog):
    """Collect the Oxen name and email; the user ID comes from the system login."""

    def __init__(self, *, name: str = "", email: str = "", parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Configure Oxen User")
        self.setMinimumWidth(480)
        layout = QFormLayout(self)

        self._name_edit = QLineEdit(name)
        self._email_edit = QLineEdit(email)
        layout.addRow("Name:", self._name_edit)
        layout.addRow("Email:", self._email_edit)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self._validate_and_accept)
        buttons.rejected.connect(self.reject)
        layout.addRow(buttons)

    def _validate_and_accept(self) -> None:
        if not all((self.name, self.email)):
            QMessageBox.warning(
                self, "Configure Oxen User", "Name and email are required."
            )
            return
        self.accept()

    @property
    def name(self) -> str:
        return self._name_edit.text().strip()

    @property
    def email(self) -> str:
        return self._email_edit.text().strip()

    def get_data(self) -> tuple[str, str]:
        return self.name, self.email


class NewProjectDialog(QDialog):
    """Single dialog for naming and locating a new project."""

    def __init__(self, parent=None, *, version_using_oxen: bool = False) -> None:
        super().__init__(parent)
        self.setWindowTitle("New Project")
        self.setMinimumWidth(480)

        layout = QFormLayout(self)

        self._name_edit = QLineEdit()
        layout.addRow("Project name:", self._name_edit)

        location_row = QHBoxLayout()
        self._location_edit = QLineEdit(str(Path.home()))
        self._location_edit.setReadOnly(True)
        self._browse_btn = QPushButton("Browse...")
        self._browse_btn.clicked.connect(self._browse)
        location_row.addWidget(self._location_edit)
        location_row.addWidget(self._browse_btn)
        layout.addRow("Location:", location_row)

        self._version_using_oxen_checkbox = QCheckBox("Version dataset using Oxen")
        self._version_using_oxen_checkbox.setChecked(version_using_oxen)
        layout.addRow(self._version_using_oxen_checkbox)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self._validate_and_accept)
        buttons.rejected.connect(self.reject)
        layout.addRow(buttons)

    def _browse(self) -> None:
        directory = QFileDialog.getExistingDirectory(
            self, "Choose Project Location", self._location_edit.text()
        )
        if directory:
            self._location_edit.setText(directory)

    def _validate_and_accept(self) -> None:
        if not self._name_edit.text().strip():
            QMessageBox.warning(self, "New Project", "Project name cannot be empty.")
            return
        self.accept()

    @property
    def project_name(self) -> str:
        return self._name_edit.text().strip()

    @property
    def project_location(self) -> Path:
        return Path(self._location_edit.text().strip())

    @property
    def version_using_oxen(self) -> bool:
        return self._version_using_oxen_checkbox.isChecked()


class LicenseAgreementDialog(QDialog):
    def __init__(self, title: str, license_text: str, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(720, 640)

        layout = QVBoxLayout(self)

        license_view = QPlainTextEdit(self)
        license_view.setReadOnly(True)
        license_view.setPlainText(license_text)
        layout.addWidget(license_view)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
            parent=self,
        )
        agree_button = buttons.button(QDialogButtonBox.StandardButton.Ok)
        if agree_button is not None:
            agree_button.setText("I Agree")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
