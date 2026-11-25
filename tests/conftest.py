import pytest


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
