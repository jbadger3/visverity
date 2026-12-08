import pytest


@pytest.fixture(autouse=True)
def reject_unexpected_message_boxes(monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    def unexpected(*args, **kwargs):
        pytest.fail(f"Unexpected QMessageBox; stub the dialog in this test: {args[1:]}")

    for method in ("question", "information", "warning", "critical"):
        monkeypatch.setattr(QMessageBox, method, unexpected)


def pytest_addoption(parser):
    parser.addoption(
        "--run-large-data",
        action="store_true",
        default=False,
        help="run tests that exercise large datasets",
    )


def pytest_configure(config):
    config.addinivalue_line(
        "markers", "large_data: exercise large datasets (opt in with --run-large-data)"
    )


def pytest_collection_modifyitems(config, items):
    if config.getoption("--run-large-data"):
        return
    skip = pytest.mark.skip(reason="requires --run-large-data")
    for item in items:
        if "large_data" in item.keywords:
            item.add_marker(skip)
