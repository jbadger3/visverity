from collections import Counter
import csv
import os
from pathlib import Path
import sqlite3

import orjson
import pytest


@pytest.fixture
def advance_dataset_format(monkeypatch):
    """Simulate a future format while exercising the current upgrade workflow."""
    from visverity.dataset import dataset as dataset_module
    from visverity.dataset import dataset_controller as dataset_controller
    from visverity.dataset.format_versions import ComponentVersions, DATASET_FORMATS
    from visverity.dataset.migrations import dataset as dataset_migrations

    def advance() -> None:
        monkeypatch.setitem(DATASET_FORMATS, 5, ComponentVersions(3, 1, (3,)))
        monkeypatch.setitem(
            dataset_migrations.DATASET_MIGRATIONS, 4, lambda _path: None
        )
        monkeypatch.setattr(dataset_module, "DATASET_FORMAT_VERSION", 5)
        monkeypatch.setattr(dataset_controller, "DATASET_FORMAT_VERSION", 5)

    return advance


@pytest.fixture
def legacy_archive():
    """Convert a current test archive to a genuine format-1 or format-2 archive."""
    from visverity.dataset.index_archive import file_record
    from visverity.dataset.versions import index_v1

    def convert(metadata: Path, version: int) -> None:
        assert version in (1, 2)
        tables = {}
        for table in index_v1.TABLE_NAMES:
            with (metadata / f"{table}.csv").open(
                newline="", encoding="utf-8"
            ) as handle:
                tables[table] = list(csv.DictReader(handle, delimiter="|"))

        totals: Counter[str] = Counter()
        class_counts: Counter[tuple[str, str]] = Counter()
        for row in tables["media_class_counts"]:
            totals[row["media_id"]] += int(row["count"])
            if row["annotation_type"] != "caption":
                class_counts[(row["media_id"], row["class_id"])] += int(row["count"])
        for row in tables["media"]:
            row["object_count"] = str(totals[row["id"]])
            row["has_annotations"] = str(int(totals[row["id"]] > 0))
        tables["media_class_counts"] = [
            {"media_id": media_id, "class_id": class_id, "count": str(count)}
            for (media_id, class_id), count in class_counts.items()
        ]
        files = {}
        with sqlite3.connect(":memory:") as connection:
            connection.executescript(index_v1.CREATE_SQL)
            for table, rows in tables.items():
                columns = [
                    row[1]
                    for row in connection.execute(f'PRAGMA table_xinfo("{table}")')
                ]
                path = metadata / f"{table}.csv"
                with path.open("w", newline="", encoding="utf-8") as handle:
                    writer = csv.DictWriter(
                        handle, fieldnames=columns, delimiter="|", extrasaction="ignore"
                    )
                    writer.writeheader()
                    writer.writerows(rows)
                files[path.name] = file_record(path)
        manifest = metadata / "manifest.jsonl"
        if version == 1:
            manifest.unlink(missing_ok=True)
        else:
            manifest.write_bytes(
                orjson.dumps(
                    {
                        "project_format_version": 2,
                        "index_schema_version": 2,
                        "files": files,
                    }
                )
                + b"\n"
            )

    return convert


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
