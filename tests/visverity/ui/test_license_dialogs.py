from __future__ import annotations

import json
from importlib.metadata import PathDistribution
from zipfile import Path as ZipPath, ZipFile

from PySide6.QtWidgets import QLabel

import visverity.resources.resources_rc  # noqa: F401
import visverity.ui.about_dialog as about_module
from visverity.ui.about_dialog import (
    AboutDialog,
    OpenSourceLicensesDialog,
    _license_documents,
)


def test_license_catalog_contains_application_qt_and_model_terms() -> None:
    documents = _license_documents()
    by_component = {document.component: document for document in documents}
    runtime_components = {document.component.lower() for document in documents}

    assert by_component["VisVerity"].license_label == "MIT"
    assert "MIT License" in by_component["VisVerity"].text
    assert (
        by_component["Qt, PySide6 Essentials, and Shiboken6"].license_label
        == "GNU LGPLv3"
    )
    qt_notice = by_component["Qt, PySide6 Essentials, and Shiboken6"].text
    assert "are distributed under the GNU Lesser General" in qt_notice
    assert "different license terms" in qt_notice
    assert "must be verified" not in qt_notice
    assert (
        "GNU LESSER GENERAL PUBLIC LICENSE"
        in by_component["GNU Lesser General Public License"].text
    )
    assert (
        "GNU GENERAL PUBLIC LICENSE" in by_component["GNU General Public License"].text
    )
    icu = by_component["ICU 73.2"]
    assert icu.license_label == "Unicode ICU license and third-party notices"
    assert "Copyright © 1991-2023 Unicode, Inc." in icu.text
    assert "Third-Party Software Licenses" in icu.text
    assert "Segment Anything Model 2" in by_component
    assert "Segment Anything Model 3" in by_component
    assert by_component["Phosphor Icons"].license_label == "MIT"
    assert "Copyright (c) 2023 Phosphor Icons" in by_component["Phosphor Icons"].text
    hotcoco_documents = [
        document for document in documents if document.component.lower() == "hotcoco"
    ]
    assert len(hotcoco_documents) == 1
    hotcoco = by_component["Hotcoco"]
    assert hotcoco.version == "1.6.1"
    assert hotcoco.license_label == "MIT and SIL Open Font License 1.1"
    assert "Copyright (c) 2026 derekallman" in hotcoco.text
    assert "SIL OPEN FONT LICENSE Version 1.1" in hotcoco.text
    assert "cyclonedx-bom" not in runtime_components
    assert "pyright" not in runtime_components


def test_license_browser_displays_selected_document_and_links(qtbot) -> None:
    dialog = OpenSourceLicensesDialog()
    qtbot.addWidget(dialog)

    assert "VisVerity" in dialog.license_details.toPlainText()

    qt_item = None
    for category_index in range(dialog.license_tree.topLevelItemCount()):
        category = dialog.license_tree.topLevelItem(category_index)
        for item_index in range(category.childCount()):
            item = category.child(item_index)
            if "Qt, PySide6 Essentials, and Shiboken6" in item.text(0):
                qt_item = item
                break
    assert qt_item is not None
    dialog.license_tree.setCurrentItem(qt_item)

    text = dialog.license_details.toPlainText()
    assert "License: GNU LGPLv3" in text
    assert "Qt 6.12.0 full source archive" in dialog.license_details.toHtml()


def test_release_specific_source_links_are_available(tmp_path, monkeypatch) -> None:
    links_file = tmp_path / "qt_release_sources.json"
    links = {
        "qt-everywhere": "https://github.com/example/app/releases/download/v1/qt.tar.xz",
        "pyside-setup": "https://github.com/example/app/releases/download/v1/pyside.tar.xz",
    }
    links_file.write_text(json.dumps(links), encoding="utf-8")
    monkeypatch.setattr(about_module, "_RELEASE_SOURCE_LINKS", links_file)

    urls = dict(about_module._qt_source_urls())
    assert urls["Qt source for this VisVerity release"] == links["qt-everywhere"]
    assert (
        urls["Qt for Python source for this VisVerity release"] == links["pyside-setup"]
    )
    links_file.write_text("invalid json", encoding="utf-8")
    assert about_module._qt_source_urls() == about_module._QT_SOURCE_URLS


def test_license_catalog_reads_zip_backed_distributions(tmp_path, monkeypatch) -> None:
    archive_path = tmp_path / "example.zip"
    metadata_dir = "example-1.0.dist-info"
    license_path = f"{metadata_dir}/licenses/LICENSE.txt"
    with ZipFile(archive_path, "w") as archive:
        archive.writestr(f"{metadata_dir}/METADATA", "Name: example\nVersion: 1.0\n")
        archive.writestr(f"{metadata_dir}/RECORD", f"{license_path},,\n")
        archive.writestr(license_path, "Example license text")
    with ZipFile(archive_path) as archive:
        distribution = PathDistribution(ZipPath(archive, f"{metadata_dir}/"))
        monkeypatch.setattr(
            about_module, "_runtime_distributions", lambda: [distribution]
        )
        documents = _license_documents()

    example = next(
        document for document in documents if document.component == "example"
    )
    assert example.filename == "LICENSE.txt"
    assert example.text == "Example license text"


def test_about_dialog_opens_license_browser(qtbot, monkeypatch) -> None:
    dialog = AboutDialog()
    qtbot.addWidget(dialog)
    assert dialog.width() <= 500
    assert dialog.mit_notice_label.wordWrap()
    assert dialog.qt_notice_label.wordWrap()
    assert not dialog.icon_label.pixmap().isNull()
    assert dialog.open_licenses_button.text() == "Licenses…"
    dialog.show()
    heading = next(
        label for label in dialog.findChildren(QLabel) if label.text() == "VisVerity"
    )
    assert dialog.icon_label.geometry().right() < heading.geometry().left()
    opened: list[bool] = []

    def fake_exec(_dialog: OpenSourceLicensesDialog) -> int:
        opened.append(True)
        return 0

    monkeypatch.setattr(OpenSourceLicensesDialog, "exec", fake_exec)
    dialog.open_licenses_button.click()

    labels = " ".join(label.text() for label in dialog.findChildren(QLabel))
    assert "licensed under the MIT License" in labels
    assert "GNU LGPL version 3" in labels
    assert "See Licenses for notices, license texts, and source information." in labels
    assert opened == [True]
