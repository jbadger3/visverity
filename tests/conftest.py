import os

import pytest


@pytest.fixture(scope="session", autouse=True)
def isolated_oxen_config(tmp_path_factory):
    from oxen.user import config_user

    previous = os.environ.get("OXEN_CONFIG_DIR")
    os.environ["OXEN_CONFIG_DIR"] = str(tmp_path_factory.mktemp("oxen-config"))
    try:
        config_user("VisVerity CI", "ci@example.invalid")
        yield
    finally:
        if previous is None:
            os.environ.pop("OXEN_CONFIG_DIR", None)
        else:
            os.environ["OXEN_CONFIG_DIR"] = previous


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
