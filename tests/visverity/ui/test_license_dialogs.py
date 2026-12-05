from __future__ import annotations

from PySide6.QtWidgets import QLabel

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
    assert by_component[
        "Qt, PySide6 Essentials, and Shiboken6"
    ].license_label == "6.12.0; LGPLv3 option selected"
    assert "LGPLv3" in by_component["Qt, PySide6 Essentials, and Shiboken6"].text
    assert "GNU LESSER GENERAL PUBLIC LICENSE" in by_component[
        "GNU Lesser General Public License"
    ].text
    assert "GNU GENERAL PUBLIC LICENSE" in by_component[
        "GNU General Public License"
    ].text
    assert "Segment Anything Model 2" in by_component
    assert "Segment Anything Model 3" in by_component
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
    assert "LGPLv3 option selected" in text
    assert "Qt 6.12.0 full source archive" in dialog.license_details.toHtml()


def test_about_dialog_opens_license_browser(qtbot, monkeypatch) -> None:
    dialog = AboutDialog()
    qtbot.addWidget(dialog)
    assert dialog.width() <= 500
    assert dialog.mit_notice_label.wordWrap()
    assert dialog.qt_notice_label.wordWrap()
    opened: list[bool] = []

    def fake_exec(_dialog: OpenSourceLicensesDialog) -> int:
        opened.append(True)
        return 0

    monkeypatch.setattr(OpenSourceLicensesDialog, "exec", fake_exec)
    dialog.open_licenses_button.click()

    labels = " ".join(label.text() for label in dialog.findChildren(QLabel))
    assert "licensed under the MIT License" in labels
    assert "LGPLv3" in labels
    assert opened == [True]
