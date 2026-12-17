from __future__ import annotations

import sqlite3
from collections.abc import Iterator

import orjson
import pytest

from visverity.projects.index_models import (
    AnnotationRunRecord,
    ClassRecord,
    DatasetSplitRecord,
    DatasetSummaryStatsRecord,
    DatasetTraceabilityLogRecord,
    MediaClassCountRecord,
    MediaRecord,
    MediaTagRecord,
    TagRecord,
)


@pytest.fixture
def database() -> Iterator[sqlite3.Connection]:
    connection = sqlite3.connect(":memory:")
    connection.row_factory = sqlite3.Row
    try:
        yield connection
    finally:
        connection.close()


def test_media_record_round_trips_all_fields_through_json() -> None:
    record = MediaRecord(
        id=7,
        rel_path="media/frame.png",
        width=1920,
        height=1080,
        media_type="image",
        annotation_status="done",
        current_run_id=3,
        annotator_id="annotator-1",
        annotation_count=4,
        is_deleted=True,
        deleted_at="2026-09-18T10:00:00+00:00",
        deleted_in_run_id=3,
        deleted_commit_hash="abc123",
        deletion_reason="user_deleted",
        updated_at="2026-09-18T10:00:00+00:00",
    )

    payload = orjson.loads(orjson.dumps(record.to_dict()))

    assert MediaRecord.from_dict(None, payload) == record
    assert MediaRecord.from_dict(99, payload).id == 99


def test_media_record_to_dict_merges_unknown_fields() -> None:
    record = MediaRecord(1, "media/a.png", 10, 20, "image")

    payload = record.to_dict({"checksum": "sha256", "custom": {"camera": "A"}})

    assert payload["checksum"] == "sha256"
    assert payload["custom"] == {"camera": "A"}
    assert payload["id"] == 1
    assert payload["annotation_count"] == 0
    assert payload["has_annotations"] is False


def test_media_record_from_row_converts_sqlite_values(
    database: sqlite3.Connection,
) -> None:
    row = database.execute(
        """
        SELECT 7, 'media/frame.png', 1920, 1080, 'image', 'review', 2,
               'annotator-1', 5, 1, '2026-09-18T10:00:00+00:00', 2,
               'commit', 'user_deleted', '2026-09-18T10:00:00+00:00',
               'import-1', 'images/frame.png', 1
        """
    ).fetchone()

    record = MediaRecord.from_row(row)

    assert record is not None
    assert record.id == 7
    assert record.annotation_status == "review"
    assert record.current_run_id == 2
    assert record.annotation_count == 5
    assert record.is_deleted is True
    assert record.deleted_commit_hash == "commit"
    assert record.import_id == "import-1"
    assert record.logical_path == "images/frame.png"
    assert record.is_linked is True


def test_media_record_from_row_accepts_null() -> None:
    assert MediaRecord.from_row(None) is None


def test_class_record_round_trips_through_json() -> None:
    record = ClassRecord(12, "vehicle", "#ff0000", 2)

    payload = orjson.loads(orjson.dumps(record.to_dict()))

    assert ClassRecord.from_dict(None, payload) == record
    assert ClassRecord.from_dict(99, payload).id == 99


def test_class_record_from_row_converts_sqlite_values(
    database: sqlite3.Connection,
) -> None:
    row = database.execute("SELECT 12, 'vehicle', '#ff0000', 2").fetchone()

    assert ClassRecord.from_row(row) == ClassRecord(12, "vehicle", "#ff0000", 2)
    assert ClassRecord.from_row(None) is None


def test_tag_record_from_row_converts_sqlite_values(
    database: sqlite3.Connection,
) -> None:
    row = database.execute("SELECT 3, 'vehicle', '#00ff00'").fetchone()

    assert TagRecord.from_row(row) == TagRecord(3, "vehicle", "#00ff00")
    assert TagRecord.from_row(None) is None


def test_tag_record_from_row_allows_null_color(database: sqlite3.Connection) -> None:
    row = database.execute("SELECT 3, 'vehicle', NULL").fetchone()

    assert TagRecord.from_row(row) == TagRecord(3, "vehicle", None)


def test_media_tag_record_from_row_converts_sqlite_values(
    database: sqlite3.Connection,
) -> None:
    row = database.execute("SELECT 7, 3").fetchone()

    assert MediaTagRecord.from_row(row) == MediaTagRecord(7, 3)
    assert MediaTagRecord.from_row(None) is None


def test_annotation_run_record_from_row_converts_sqlite_values(
    database: sqlite3.Connection,
) -> None:
    row = database.execute(
        "SELECT 5, 'QA pass', 'completed', 'commit-5', "
        "'2026-09-18T10:00:00+00:00', '2026-09-18T11:00:00+00:00'"
    ).fetchone()

    assert AnnotationRunRecord.from_row(row) == AnnotationRunRecord(
        5,
        "QA pass",
        "completed",
        "commit-5",
        "2026-09-18T10:00:00+00:00",
        "2026-09-18T11:00:00+00:00",
    )
    assert AnnotationRunRecord.from_row(None) is None


def test_annotation_run_record_from_row_allows_active_run(
    database: sqlite3.Connection,
) -> None:
    row = database.execute(
        "SELECT 5, 'QA pass', 'active', NULL, '2026-09-18T10:00:00+00:00', NULL"
    ).fetchone()

    assert AnnotationRunRecord.from_row(row) == AnnotationRunRecord(
        5, "QA pass", "active", None, "2026-09-18T10:00:00+00:00", None
    )


def test_media_class_count_record_from_row_converts_sqlite_values(
    database: sqlite3.Connection,
) -> None:
    row = database.execute("SELECT 7, 3, 12").fetchone()

    assert MediaClassCountRecord.from_row(row) == MediaClassCountRecord(7, 3, 12)
    assert MediaClassCountRecord.from_row(None) is None


def test_dataset_traceability_log_record_from_row_decodes_summary(
    database: sqlite3.Connection,
) -> None:
    row = database.execute(
        "SELECT 9, 'annotator-1', 'previous-commit', 'commit-9', "
        "'2026-09-18T10:00:00+00:00', '{\"box_count\": 2}', "
        "'previous-hash', 'entry-hash'"
    ).fetchone()

    assert DatasetTraceabilityLogRecord.from_row(row) == DatasetTraceabilityLogRecord(
        id=9,
        user_id="annotator-1",
        prev_oxen_commit_hash="previous-commit",
        oxen_commit_hash="commit-9",
        timestamp="2026-09-18T10:00:00+00:00",
        summary={"box_count": 2},
        previous_entry_hash="previous-hash",
        entry_hash="entry-hash",
    )
    assert DatasetTraceabilityLogRecord.from_row(None) is None


def test_dataset_traceability_log_record_from_row_allows_null_summary(
    database: sqlite3.Connection,
) -> None:
    row = database.execute(
        "SELECT 9, 'system', NULL, NULL, '2026-09-18T10:00:00+00:00', "
        "NULL, NULL, 'entry-hash'"
    ).fetchone()

    record = DatasetTraceabilityLogRecord.from_row(row)

    assert record is not None
    assert record.user_id == "system"
    assert record.prev_oxen_commit_hash is None
    assert record.summary is None
    assert record.entry_hash == "entry-hash"


def test_dataset_split_record_from_row_converts_sqlite_values(
    database: sqlite3.Connection,
) -> None:
    row = database.execute(
        "SELECT 7, 'validation', '2026-09-18T10:00:00+00:00'"
    ).fetchone()

    assert DatasetSplitRecord.from_row(row) == DatasetSplitRecord(
        7, "validation", "2026-09-18T10:00:00+00:00"
    )
    assert DatasetSplitRecord.from_row(None) is None


def test_dataset_summary_stats_record_from_row_converts_sqlite_values(
    database: sqlite3.Connection,
) -> None:
    row = database.execute(
        "SELECT 1, 20, 18, 42, 3, 4, 2, 8, 3, '2026-09-18T10:00:00+00:00'"
    ).fetchone()

    assert DatasetSummaryStatsRecord.from_row(row) == DatasetSummaryStatsRecord(
        1, 20, 18, 42, 3, 4, 2, 8, 3, "2026-09-18T10:00:00+00:00"
    )
    assert DatasetSummaryStatsRecord.from_row(None) is None


def test_jsonl_payload_can_contain_each_index_model() -> None:
    records = [
        MediaRecord(1, "media/a.png", 10, 20, "image"),
        ClassRecord(1, "car", None, 0),
    ]

    jsonl = "\n".join(
        orjson.dumps(record.to_dict()).decode("utf-8") for record in records
    )

    assert [orjson.loads(line)["id"] for line in jsonl.splitlines()[:1]] == [1]
    assert orjson.loads(jsonl.splitlines()[1])["name"] == "car"
