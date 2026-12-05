from __future__ import annotations

from dataclasses import dataclass
import html
from importlib.metadata import Distribution, distributions
from pathlib import Path
import re
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QTextBrowser,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
)

from visverity import __version__


_LICENSING_DIR = Path(__file__).resolve().parents[1] / "licensing"
_QT_SOURCE_URLS = (
    (
        "Qt 6.12.0 full source archive",
        "https://download.qt.io/official_releases/qt/6.12/6.12.0/single/qt-everywhere-src-6.12.0.tar.xz",
    ),
    (
        "Qt 6.12.0 component source archives",
        "https://download.qt.io/official_releases/qt/6.12/6.12.0/submodules/",
    ),
    (
        "Qt for Python 6.12.0 source archive",
        "https://download.qt.io/official_releases/QtForPython/pyside6/PySide6-6.12.0-src/pyside-setup-everywhere-src-6.12.0.tar.xz",
    ),
)


@dataclass(frozen=True, slots=True)
class _LicenseDocument:
    category: str
    component: str
    version: str
    license_label: str
    filename: str
    text: str
    source_urls: tuple[tuple[str, str], ...] = ()


def _read_license_file(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except OSError as error:
        return f"Unable to read the bundled license text: {error}"


def _application_license_path() -> Path:
    for parent in Path(__file__).resolve().parents:
        candidate = parent / "LICENSE"
        if candidate.is_file():
            return candidate
    return Path(__file__).resolve().parents[2] / "LICENSE"


def _license_source_urls(metadata: Any) -> tuple[tuple[str, str], ...]:
    links: list[tuple[str, str]] = []
    for value in metadata.get_all("Project-URL", []):
        label, separator, url = value.partition(",")
        if separator and url.strip().startswith("https://"):
            links.append((label.strip() or "Project", url.strip()))
    homepage = metadata.get("Home-page", "")
    if homepage.startswith("https://"):
        links.append(("Project homepage", homepage))
    return tuple(dict.fromkeys(links))


def _runtime_distributions() -> list[Distribution]:
    installed = list(distributions())
    by_name = {
        re.sub(r"[-_.]+", "-", dist.metadata.get("Name", "")).lower(): dist
        for dist in installed
        if dist.metadata.get("Name")
    }
    application = by_name.get("visverity") or by_name.get("visverity-pro")
    if application is None:
        return installed

    included = {application}
    pending = [application]
    while pending:
        current = pending.pop()
        for requirement in current.requires or ():
            dependency, separator, marker = requirement.partition(";")
            if separator and "extra" in marker:
                continue
            match = re.match(r"\s*([A-Za-z0-9][A-Za-z0-9._-]*)", dependency)
            if match is None:
                continue
            normalized = re.sub(r"[-_.]+", "-", match.group(1)).lower()
            candidate = by_name.get(normalized)
            if candidate is not None and candidate not in included:
                included.add(candidate)
                pending.append(candidate)
    return [dist for dist in included if dist is not application]


def _license_documents() -> list[_LicenseDocument]:
    application_license = _application_license_path()
    documents = [
        _LicenseDocument(
            category="Application",
            component="VisVerity",
            version=__version__,
            license_label="MIT",
            filename=application_license.name,
            text=_read_license_file(application_license),
            source_urls=(("VisVerity source", "https://github.com/jbadger3/visverity"),),
        )
    ]
    bundled = (
        (
            "Libraries and runtimes",
            "Qt, PySide6 Essentials, and Shiboken6",
            "6.12.0; LGPLv3 option selected",
            "qt_pyside_notice.txt",
            _QT_SOURCE_URLS,
        ),
        (
            "Libraries and runtimes",
            "GNU Lesser General Public License",
            "LGPL-3.0-only",
            "LGPL-3.0-only.txt",
            (("GNU LGPLv3 text", "https://www.gnu.org/licenses/lgpl-3.0.txt"),),
        ),
        (
            "Libraries and runtimes",
            "GNU General Public License",
            "GPL-3.0-only (incorporated by LGPLv3)",
            "GPL-3.0-only.txt",
            (("GNU GPLv3 text", "https://www.gnu.org/licenses/gpl-3.0.txt"),),
        ),
        (
            "Libraries and runtimes",
            "cctorch",
            "See bundled license text",
            "LICENSE_cctorch",
            (),
        ),
        (
            "Libraries and runtimes",
            "pycocotools",
            "FreeBSD license",
            "pycocotools_license.txt",
            (("COCO API source", "https://github.com/cocodataset/cocoapi"),),
        ),
        (
            "Libraries and runtimes",
            "NumPy notice",
            "BSD and bundled third-party notices",
            "numpy_license.txt",
            (("NumPy source", "https://github.com/numpy/numpy"),),
        ),
        (
            "Libraries and runtimes",
            "Colorcet attribution",
            "CC-BY-4.0 and third-party attribution",
            "colorcet_attribution.txt",
            (("Colorcet source", "https://github.com/holoviz/colorcet"),),
        ),
        (
            "Models",
            "Segment Anything Model 2",
            "Model terms",
            "sam_2_license.txt",
            (("SAM 2 source", "https://github.com/facebookresearch/sam2"),),
        ),
        (
            "Models",
            "Segment Anything Model 3",
            "Model terms",
            "sam_3_license.txt",
            (("SAM 3 source", "https://github.com/facebookresearch/sam3"),),
        ),
    )
    for category, component, license_label, filename, source_urls in bundled:
        path = _LICENSING_DIR / filename
        documents.append(
            _LicenseDocument(
                category=category,
                component=component,
                version="",
                license_label=license_label,
                filename=filename,
                text=_read_license_file(path),
                source_urls=source_urls,
            )
        )

    for distribution in _runtime_distributions():
        metadata = distribution.metadata
        name = metadata.get("Name")
        version = distribution.version
        if not name or name.lower().replace("_", "-") in {
            "visverity",
            "pyside6-essentials",
            "shiboken6",
        }:
            continue
        license_label = metadata.get("License-Expression") or metadata.get(
            "License", "Not specified in package metadata"
        )
        license_files = [
            file
            for file in distribution.files or ()
            if len(file.parts) >= 2 and file.parts[-2].lower() == "licenses"
        ]
        source_urls = _license_source_urls(metadata)
        if license_files:
            for license_file in license_files:
                path = Path(distribution.locate_file(license_file))
                if path.is_file():
                    documents.append(
                        _LicenseDocument(
                            category="Libraries and runtimes",
                            component=name,
                            version=version,
                            license_label=license_label,
                            filename=Path(license_file).name,
                            text=_read_license_file(path),
                            source_urls=source_urls,
                        )
                    )
        else:
            documents.append(
                _LicenseDocument(
                    category="Libraries and runtimes",
                    component=name,
                    version=version,
                    license_label=license_label,
                    filename="No bundled license file detected",
                    text=(
                        "No license text file was detected in this distribution. "
                        "The license value below is package metadata and has not "
                        "been independently reviewed.\n\n"
                        f"Reported license metadata: {license_label}"
                    ),
                    source_urls=source_urls,
                )
            )
    documents.sort(key=lambda item: (item.category, item.component.casefold(), item.filename))
    return documents


class AboutDialog(QDialog):
    """Show application identity and provide access to bundled licenses."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("About VisVerity")
        self.setMinimumSize(390, 300)
        self.setMaximumWidth(500)
        self.resize(450, 340)

        layout = QVBoxLayout(self)
        heading = QLabel("VisVerity", self)
        heading.setStyleSheet("font-size: 20px; font-weight: 600")
        layout.addWidget(heading)
        layout.addWidget(QLabel(f"Version {__version__}", self))
        layout.addWidget(QLabel("Copyright (c) 2026 DabblingBadger LLC", self))
        self.mit_notice_label = QLabel(
            "VisVerity is licensed under the MIT License. Bundled libraries "
            "and model weights retain their own licenses and terms.",
            self,
        )
        self.mit_notice_label.setWordWrap(True)
        layout.addWidget(self.mit_notice_label)
        self.qt_notice_label = QLabel(
            "This application uses Qt, PySide6 Essentials, and Shiboken6. "
            "The LGPLv3 licensing option applies to these components; "
            "individual Qt modules and third-party components may have "
            "separate terms.",
            self,
        )
        self.qt_notice_label.setWordWrap(True)
        layout.addWidget(self.qt_notice_label)

        self.open_licenses_button = QPushButton("Open Source Licenses…", self)
        self.open_licenses_button.clicked.connect(self._open_licenses)
        layout.addWidget(self.open_licenses_button)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, parent=self)
        buttons.rejected.connect(self.reject)
        buttons.accepted.connect(self.accept)
        layout.addWidget(buttons)

    def _open_licenses(self) -> None:
        dialog = OpenSourceLicensesDialog(self)
        dialog.exec()


class OpenSourceLicensesDialog(QDialog):
    """Browse bundled license texts, package metadata, and upstream links."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Open Source Licenses")
        self.resize(960, 640)

        layout = QVBoxLayout(self)
        splitter = QSplitter(Qt.Orientation.Horizontal, self)
        self.license_tree = QTreeWidget(splitter)
        self.license_tree.setHeaderHidden(True)
        self.license_tree.setMinimumWidth(250)
        self.license_details = QTextBrowser(splitter)
        self.license_details.setOpenExternalLinks(True)
        splitter.addWidget(self.license_tree)
        splitter.addWidget(self.license_details)
        splitter.setStretchFactor(1, 1)
        layout.addWidget(splitter)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, parent=self)
        buttons.rejected.connect(self.reject)
        buttons.accepted.connect(self.accept)
        layout.addWidget(buttons)

        self._documents = _license_documents()
        self.license_tree.currentItemChanged.connect(self._show_document)
        self._populate_tree()

    def _populate_tree(self) -> None:
        categories: dict[str, QTreeWidgetItem] = {}
        first_document: QTreeWidgetItem | None = None
        for index, document in enumerate(self._documents):
            category = categories.get(document.category)
            if category is None:
                category = QTreeWidgetItem([document.category])
                categories[document.category] = category
                self.license_tree.addTopLevelItem(category)
            label = document.component
            if document.version:
                label = f"{label} {document.version}"
            if document.filename not in ("LICENSE", ""):
                label = f"{label} — {document.filename}"
            item = QTreeWidgetItem([label])
            item.setData(0, Qt.ItemDataRole.UserRole, index)
            category.addChild(item)
            first_document = first_document or item
        self.license_tree.expandAll()
        if first_document is not None:
            self.license_tree.setCurrentItem(first_document)

    def _show_document(
        self, current: QTreeWidgetItem | None, _previous: QTreeWidgetItem | None
    ) -> None:
        if current is None:
            return
        index = current.data(0, Qt.ItemDataRole.UserRole)
        if not isinstance(index, int):
            return
        document = self._documents[index]
        source_links = "<br>".join(
            f'<a href="{html.escape(url, quote=True)}">{html.escape(label)}</a>'
            for label, url in document.source_urls
        )
        version = f"Version: {html.escape(document.version)}<br>" if document.version else ""
        self.license_details.setHtml(
            "<html><body>"
            f"<h2>{html.escape(document.component)}</h2>"
            f"{version}"
            f"License: {html.escape(document.license_label)}"
            f"<p>{source_links}</p>"
            "<hr><pre style='white-space: pre-wrap'>"
            f"{html.escape(document.text)}"
            "</pre></body></html>"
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
