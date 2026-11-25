from __future__ import annotations

import sqlite3
from pathlib import Path

import orjson
import polars as pl
import pytest

from visverity.projects.project import Project


def _create_legacy_assets_db(path: Path) -> None:
    connection = sqlite3.connect(path)
    connection.execute(
        """
        CREATE TABLE assets (
            id INTEGER PRIMARY KEY,
            storage_mode TEXT NOT NULL,
            rel_path TEXT,
            source_path TEXT,
            width INTEGER,
            height INTEGER,
            checksum TEXT,
            discovered_at TEXT
        )
        """
    )
    connection.commit()
    connection.close()


def test_migrate_legacy_project_derives_annotation_state_and_class_counts(
    tmp_path: Path,
) -> None:
    project_path = tmp_path / "legacy-project"
    project_path.mkdir()
    (project_path / "annotations").mkdir()
    (project_path / "media").mkdir()
    (project_path / ".oxen").mkdir()
    (project_path / "metadata.json").write_text(
        orjson.dumps(
            {
                "name": "Legacy",
                "description": "Old project",
                "categories": [{"id": 1, "name": "car"}],
            }
        ).decode("utf-8"),
        encoding="utf-8",
    )
    (project_path / "media" / "car.png").write_bytes(b"image")
    (project_path / "annotations" / "car.png.json").write_text(
        orjson.dumps(
            [{"id": 1, "category_id": 1}, {"id": 2, "category_id": 1}, "ignored"]
        ).decode("utf-8"),
        encoding="utf-8",
    )

    legacy_path = project_path / "index.sqlite"
    _create_legacy_assets_db(legacy_path)
    connection = sqlite3.connect(legacy_path)
    connection.execute(
        "INSERT INTO assets VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            7,
            "copied",
            "images/car.png",
            None,
            640,
            480,
            "sha256",
            "2026-09-18T10:00:00+00:00",
        ),
    )
    connection.commit()
    connection.close()

    project = Project(path=project_path)
    assert project.migrate_legacy_project() is True
    assert not legacy_path.exists()
    assert (project_path / "index.sqlite.migrated").exists()
    assert (project_path / "annotations" / "car.png.jsonl").read_text(
        encoding="utf-8"
    ).count("\n") == 2

    index = project.get_index()
    try:
        media = index.get_media(7)
        assert media is not None
        assert media.rel_path == "media/car.png"
        assert media.annotation_status == "done"
        assert media.object_count == 2

        count = (
            index._get_connection()
            .execute(
                "SELECT count FROM media_class_counts WHERE media_id = 7 AND class_id = 1"
            )
            .fetchone()
        )
        assert count is not None and count[0] == 2
        summary = (
            index._get_connection()
            .execute(
                "SELECT total_media, total_active_media, total_annotations, done_count "
                "FROM dataset_summary_stats WHERE id = 1"
            )
            .fetchone()
        )
        assert summary is not None
        assert tuple(summary) == (1, 1, 2, 1)
        metadata = (
            index._get_connection()
            .execute("SELECT extra_metadata FROM media WHERE id = 7")
            .fetchone()
        )
        assert metadata is not None
        assert orjson.loads(metadata[0])["discovered_at"] == "2026-09-18T10:00:00+00:00"
    finally:
        index.close()

    assert project.metadata_dir.is_dir()
    media_csv = pl.read_csv(project.metadata_dir / "media.csv", separator="|")
    assert (
        media_csv.filter(pl.col("id") == 7).select("rel_path").item() == "media/car.png"
    )


def test_migrate_legacy_project_preserves_database_when_reference_is_missing(
    tmp_path: Path,
) -> None:
    project_path = tmp_path / "legacy-project"
    project_path.mkdir()
    (project_path / "annotations").mkdir()
    (project_path / "media").mkdir()
    (project_path / ".oxen").mkdir()
    (project_path / "metadata.json").write_text("{}", encoding="utf-8")

    legacy_path = project_path / "index.sqlite"
    _create_legacy_assets_db(legacy_path)
    connection = sqlite3.connect(legacy_path)
    connection.execute(
        "INSERT INTO assets VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (3, "reference", None, str(tmp_path / "missing.png"), None, None, None, None),
    )
    connection.commit()
    connection.close()

    with pytest.raises(FileNotFoundError, match="Legacy asset 3"):
        Project(path=project_path).migrate_legacy_project()

    assert legacy_path.exists()
    assert not (project_path / "index.sqlite.migrated").exists()
