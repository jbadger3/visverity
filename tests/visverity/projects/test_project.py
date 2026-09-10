from __future__ import annotations

from pathlib import Path

import duckdb

from visverity.projects.project import Project
from visverity.projects.project_index import ProjectIndex


def _new_project(tmp_path: Path) -> Project:
    project_path = tmp_path / "demo.slproj"
    return Project.create(project_path, name="Demo")


def test_migrate_legacy_media_folder_renames_and_rewrites_rel_paths(tmp_path: Path) -> None:
    project = _new_project(tmp_path)
    legacy_dir = project.path / "images"
    project.media_dir.rmdir()
    legacy_dir.mkdir()
    legacy_image = legacy_dir / "sub" / "a.png"
    legacy_image.parent.mkdir(parents=True, exist_ok=True)
    legacy_image.write_bytes(b"img")

    index = project.get_index()
    try:
        index.upsert_media(storage_mode="copied", rel_path="images/sub/a.png")
    finally:
        index.close()

    migrated = project.migrate_legacy_media_folder()

    assert migrated is True
    assert not legacy_dir.exists()
    assert (project.media_dir / "sub" / "a.png").exists()

    index = project.get_index()
    try:
        assert index.find_media_by_rel_path("images/sub/a.png") is None
        media = index.find_media_by_rel_path("media/sub/a.png")
        assert media is not None
    finally:
        index.close()


def test_migrate_legacy_media_folder_is_noop_when_media_already_exists(tmp_path: Path) -> None:
    project = _new_project(tmp_path)
    legacy_dir = project.path / "images"
    legacy_dir.mkdir()

    migrated = project.migrate_legacy_media_folder()

    assert migrated is False
    assert legacy_dir.exists()


def test_project_index_migrates_legacy_assets_table_to_media(tmp_path: Path) -> None:
    db_path = tmp_path / "project.duckdb"
    conn = duckdb.connect(str(db_path))
    try:
        conn.execute(
            """
            CREATE TABLE assets (
                id INTEGER PRIMARY KEY,
                storage_mode TEXT NOT NULL,
                rel_path TEXT,
                source_path TEXT,
                width INTEGER,
                height INTEGER,
                checksum TEXT,
                discovered_at TEXT NOT NULL
            );
            CREATE TABLE annotation_state (
                asset_id INTEGER PRIMARY KEY REFERENCES assets(id),
                status TEXT NOT NULL,
                has_annotations BOOLEAN NOT NULL,
                object_count INTEGER NOT NULL,
                updated_at TEXT NOT NULL
            );
            INSERT INTO assets VALUES (1, 'reference', NULL, '/tmp/image.png', 10, 20, NULL, 'now');
            INSERT INTO annotation_state VALUES (1, 'done', TRUE, 1, 'now');
            """
        )
    finally:
        conn.close()

    index = ProjectIndex(db_path)
    try:
        index.initialize()
        media = index.get_media(1)
        annotation_state = index.get_annotation_state(1)
        assert media is not None
        assert media.source_path == "/tmp/image.png"
        assert annotation_state is not None
        assert annotation_state.media_id == 1
        assert index.total_media() == 1
    finally:
        index.close()


def test_delete_image_removes_reference_media_and_annotation_file(tmp_path: Path) -> None:
    project = _new_project(tmp_path)
    source_image = (tmp_path / "image_a.png").resolve()
    source_image.write_bytes(b"image")

    index = project.get_index()
    try:
        media_id = index.upsert_media(
            storage_mode="reference",
            source_path=str(source_image),
        )
        index.set_annotation_state(
            media_id,
            status="unstarted",
            has_annotations=False,
            object_count=0,
        )
    finally:
        index.close()

    annotation_path = project.annotations_dir / f"{source_image.name}.jsonl"
    annotation_path.write_text("", encoding="utf-8")

    project.delete_image(source_image)

    index = project.get_index()
    try:
        assert index.find_media_by_source_path(str(source_image)) is None
    finally:
        index.close()
    assert not annotation_path.exists()


def test_delete_image_removes_copied_media_and_legacy_annotation_file(tmp_path: Path) -> None:
    project = _new_project(tmp_path)
    copied_image_rel = Path("media") / "sub" / "image_b.jpg"
    copied_image_abs = (project.path / copied_image_rel).resolve()
    copied_image_abs.parent.mkdir(parents=True, exist_ok=True)
    copied_image_abs.write_bytes(b"image")

    index = project.get_index()
    try:
        media_id = index.upsert_media(
            storage_mode="copied",
            rel_path=copied_image_rel.as_posix(),
            source_path=str(copied_image_abs),
        )
        index.set_annotation_state(
            media_id,
            status="unstarted",
            has_annotations=False,
            object_count=0,
        )
    finally:
        index.close()

    legacy_annotation_path = project.annotation_path(copied_image_abs.name)
    legacy_annotation_path.write_text("[]", encoding="utf-8")

    project.delete_image(copied_image_abs)

    index = project.get_index()
    try:
        assert index.find_media_by_rel_path(copied_image_rel.as_posix()) is None
    finally:
        index.close()
    assert not legacy_annotation_path.exists()
