"""About and bundled open-source license dialogs."""

from __future__ import annotations

from dataclasses import dataclass
import html
from importlib.metadata import Distribution, distributions
import json
from pathlib import Path
import re
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSplitter,
    QTextBrowser,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
)

from visverity import __version__


_LICENSING_DIR = Path(__file__).resolve().parents[1] / "licensing"
_RELEASE_SOURCE_LINKS = _LICENSING_DIR / "qt_release_sources.json"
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


def _qt_source_urls() -> tuple[tuple[str, str], ...]:
    try:
        links = json.loads(_RELEASE_SOURCE_LINKS.read_text(encoding="utf-8"))
        if not isinstance(links, dict):
            return _QT_SOURCE_URLS
        release_links = tuple(
            (label, links[key])
            for key, label in (
                ("qt-everywhere", "Qt source for this VisVerity release"),
                ("pyside-setup", "Qt for Python source for this VisVerity release"),
            )
            if isinstance(links.get(key), str)
            and links[key].startswith("https://github.com/")
        )
    except (OSError, ValueError):
        return _QT_SOURCE_URLS
    return release_links + _QT_SOURCE_URLS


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
            source_urls=(
                ("VisVerity source", "https://github.com/jbadger3/visverity"),
            ),
        )
    ]
    bundled = (
        (
            "Libraries and runtimes",
            "Qt, PySide6 Essentials, and Shiboken6",
            "GNU LGPLv3",
            "qt_pyside_notice.txt",
            _qt_source_urls(),
        ),
        (
            "Libraries and runtimes",
            "ICU 73.2",
            "Unicode ICU license and third-party notices",
            "icu_license.txt",
            (
                (
                    "ICU 73.2 license",
                    "https://github.com/unicode-org/icu/blob/release-73-2/icu4c/LICENSE",
                ),
            ),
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
            "Libraries and runtimes",
            "Phosphor Icons",
            "MIT",
            "phosphor_icons_license.txt",
            (("Phosphor Icons source", "https://github.com/phosphor-icons/core"),),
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

    hotcoco_filename = "hotcoco_license.txt"
    documents.append(
        _LicenseDocument(
            category="Libraries and runtimes",
            component="Hotcoco",
            version="1.6.1",
            license_label="MIT and SIL Open Font License 1.1",
            filename=hotcoco_filename,
            text=_read_license_file(_LICENSING_DIR / hotcoco_filename),
            source_urls=(("Hotcoco source", "https://github.com/derekallman/hotcoco"),),
        )
    )

    for distribution in _runtime_distributions():
        metadata = distribution.metadata
        name = metadata.get("Name")
        version = distribution.version
        if not name or name.lower().replace("_", "-") in {
            "hotcoco",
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
                try:
                    license_text = license_file.read_text(encoding="utf-8")
                except (FileNotFoundError, IsADirectoryError):
                    continue
                except OSError as error:
                    license_text = f"Unable to read the bundled license text: {error}"
                documents.append(
                    _LicenseDocument(
                        category="Libraries and runtimes",
                        component=name,
                        version=version,
                        license_label=license_label,
                        filename=license_file.name,
                        text=license_text,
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
                        "No license text was found in this distribution's "
                        "license directory.\n\n"
                        f"Reported license metadata: {license_label}"
                    ),
                    source_urls=source_urls,
                )
            )
    documents.sort(
        key=lambda item: (item.category, item.component.casefold(), item.filename)
    )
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
        identity_layout = QHBoxLayout()
        self.icon_label = QLabel(self)
        self.icon_label.setFixedSize(72, 72)
        self.icon_label.setPixmap(QIcon(":/icons/app.svg").pixmap(72, 72))
        identity_layout.addWidget(self.icon_label)

        identity_details = QVBoxLayout()
        heading = QLabel("VisVerity", self)
        heading.setStyleSheet("font-size: 20px; font-weight: 600")
        identity_details.addWidget(heading)
        identity_details.addWidget(QLabel(f"Version {__version__}", self))
        identity_details.addWidget(
            QLabel("Copyright (c) 2026 DabblingBadger LLC", self)
        )
        identity_layout.addLayout(identity_details, 1)
        layout.addLayout(identity_layout)
        self.mit_notice_label = QLabel(
            "VisVerity is licensed under the MIT License. Bundled libraries "
            "and model weights retain their own licenses and terms.",
            self,
        )
        self.mit_notice_label.setWordWrap(True)
        layout.addWidget(self.mit_notice_label)
        self.qt_notice_label = QLabel(
            "VisVerity uses Qt and Qt for Python (PySide6 and Shiboken6), "
            "including components licensed under the GNU LGPL version 3. "
            "See Licenses for notices, license texts, and source information.",
            self,
        )
        self.qt_notice_label.setWordWrap(True)
        layout.addWidget(self.qt_notice_label)

        self.open_licenses_button = QPushButton("Licenses…", self)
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
        version = (
            f"Version: {html.escape(document.version)}<br>" if document.version else ""
        )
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
