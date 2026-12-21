from __future__ import annotations

from contextlib import closing
import os
from pathlib import Path
import sqlite3
from uuid import UUID

import orjson
import pytest

from visverity.annotation.types import CaptionAnnotation
from visverity.dataset import dataset as dataset_module
from visverity.dataset.format_versions import (
    ComponentVersions,
    INDEX_SCHEMA_VERSION,
    DATASET_FORMATS,
)
from visverity.dataset.index_archive import validate_archive
from visverity.dataset.index_version import IndexVersionError
from visverity.dataset.dataset import (
    DATASET_FORMAT_VERSION,
    Dataset,
    DatasetAccessError,
    DatasetAccessMode,
    DatasetRecoveryRequired,
    DatasetUpgradeRequired,
    UnsupportedDatasetVersionError,
)
from visverity.dataset.dataset_index import DatasetIndex
from visverity.dataset.schema import TABLE_NAMES
from visverity.dataset.versions import index_v1, index_v2


def _new_dataset(tmp_path: Path) -> Dataset:
    dataset_path = tmp_path / "demo"
    return Dataset.create(dataset_path)


def test_previous_release_rejects_new_dataset_descriptor(tmp_path: Path) -> None:
    dataset = _new_dataset(tmp_path)
    descriptor_path = dataset.dataset_descriptor_path
    descriptor = descriptor_path.read_bytes()

    # Frozen descriptor check and format registry from release commit 2fa27a8.
    PROJECT_FORMATS = {1, 2, 3}

    class UnsupportedProjectVersionError(ValueError):
        pass

    class PreviousRelease:
        project_descriptor_path = descriptor_path

        def _read_project_descriptor(self) -> dict:
            try:
                descriptor = orjson.loads(self.project_descriptor_path.read_bytes())
            except (OSError, orjson.JSONDecodeError) as exc:
                raise ValueError(
                    f"Invalid VisVerity project descriptor: {self.project_descriptor_path}"
                ) from exc
            if (
                not isinstance(descriptor, dict)
                or type(descriptor.get("version")) is not int
                or descriptor["version"] < 1
            ):
                raise ValueError(
                    f"Invalid or unsupported VisVerity project descriptor: {self.project_descriptor_path}"
                )
            if descriptor["version"] not in PROJECT_FORMATS:
                raise UnsupportedProjectVersionError(
                    f"Unsupported VisVerity project version {descriptor['version']}: "
                    f"{self.project_descriptor_path}. Please update VisVerity to the latest version."
                )
            if "uuid" in descriptor:
                value = descriptor["uuid"]
                try:
                    if not isinstance(value, str) or str(UUID(value)) != value:
                        raise ValueError("project UUID must be a canonical UUID string")
                except ValueError as exc:
                    raise ValueError(
                        f"Invalid project UUID in {self.project_descriptor_path}"
                    ) from exc
            return descriptor

    previous_release = PreviousRelease()
    with pytest.raises(UnsupportedProjectVersionError, match="project version 4"):
        previous_release._read_project_descriptor()
    assert descriptor_path.read_bytes() == descriptor

    previous_descriptor = tmp_path / "previous.visverity"
    previous_descriptor.write_bytes(b'{"version":3}')
    previous_release.project_descriptor_path = previous_descriptor
    assert previous_release._read_project_descriptor()["version"] == 3


@pytest.mark.parametrize("compatible", [False, True])
def test_editable_index_uses_registered_format_compatibility(
    tmp_path: Path, monkeypatch, compatible: bool
) -> None:
    dataset = _new_dataset(tmp_path)
    dataset.dataset_descriptor_path.write_bytes(b'{"version":5}')
    monkeypatch.setitem(
        DATASET_FORMATS,
        5,
        ComponentVersions(3, 1, (3,)) if compatible else ComponentVersions(4, 1, (4,)),
    )
    monkeypatch.setattr(dataset_module, "DATASET_FORMAT_VERSION", 5)
    before = dataset.index_path.read_bytes()

    if compatible:
        index = dataset.get_index()
        try:
            assert (
                index._get_connection().execute("PRAGMA user_version").fetchone()[0]
                == 3
            )
        finally:
            index.close()
    else:
        with pytest.raises(
            UnsupportedDatasetVersionError,
            match="Dataset format 5 is incompatible with index schema 3",
        ):
            dataset.get_index()
        assert dataset.index_path.read_bytes() == before


@pytest.mark.parametrize("compatible", [False, True])
def test_registered_legacy_index_still_requires_annotation_rebuild(
    tmp_path: Path, monkeypatch, compatible: bool
) -> None:
    dataset = Dataset(tmp_path)
    dataset.dataset_descriptor_path.write_bytes(b'{"version":4}')
    with sqlite3.connect(dataset.index_path) as connection:
        connection.executescript(index_v2.CREATE_SQL)
        connection.execute("PRAGMA user_version = 2")
    if compatible:
        monkeypatch.setitem(DATASET_FORMATS, 4, ComponentVersions(3, 1, (2, 3)))
    before = dataset.index_path.read_bytes()

    if compatible:
        with pytest.raises(DatasetRecoveryRequired, match="annotation rebuild"):
            dataset.get_index()
    else:
        with pytest.raises(
            UnsupportedDatasetVersionError,
            match="Dataset format 4 is incompatible with index schema 2",
        ):
            dataset.get_index()
    assert dataset.index_path.read_bytes() == before


@pytest.mark.parametrize("failure", ["write", "replace"])
def test_annotation_save_failure_preserves_existing_file(
    tmp_path, monkeypatch, failure
):
    dataset = _new_dataset(tmp_path)
    path = dataset.annotations_dir / "a.jsonl"
    original = b'{"id":1,"caption":"original"}\n'
    path.write_bytes(original)
    annotations = [
        CaptionAnnotation(id=1, caption="new"),
        CaptionAnnotation(id=2, caption="new"),
    ]

    if failure == "write":
        serialize = dataset_module.annotation_to_json
        calls = 0

        def fail_second(annotation):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise OSError("disk full")
            return serialize(annotation)

        monkeypatch.setattr(dataset_module, "annotation_to_json", fail_second)
    else:
        monkeypatch.setattr(
            Path, "replace", lambda *_args: (_ for _ in ()).throw(OSError("disk full"))
        )

    result = dataset.save_annotations(path, annotations)

    assert not result.ok
    assert "disk full" in result.error
    assert path.read_bytes() == original
    assert sorted(dataset.annotations_dir.iterdir()) == [path]


def test_annotation_save_replaces_existing_file_and_preserves_mode(tmp_path):
    dataset = _new_dataset(tmp_path)
    path = dataset.annotations_dir / "a.jsonl"
    path.write_text("original")
    path.chmod(0o640)
    original_mode = path.stat().st_mode & 0o777
    if os.name != "nt":
        assert original_mode == 0o640
    annotation = CaptionAnnotation(id=1, caption="saved")

    result = dataset.save_annotations(path, [annotation])

    assert result.ok
    assert dataset.load_annotations_for_image(dataset.media_dir / "a").annotations == [
        annotation
    ]
    assert path.stat().st_mode & 0o777 == original_mode
    assert sorted(dataset.annotations_dir.iterdir()) == [path]


def test_annotation_save_follows_existing_symlink(tmp_path):
    dataset = _new_dataset(tmp_path)
    target = tmp_path / "target.jsonl"
    target.write_text("original")
    path = dataset.annotations_dir / "a.jsonl"
    path.symlink_to(target)
    annotation = CaptionAnnotation(id=1, caption="saved")

    assert dataset.save_annotations(path, [annotation]).ok
    assert path.is_symlink()
    assert orjson.loads(target.read_bytes())["caption"] == "saved"


@pytest.mark.parametrize(
    "mode, detail",
    [
        (DatasetAccessMode.HISTORICAL_READ_ONLY, None),
        (DatasetAccessMode.UPGRADE_REQUIRED, None),
        (DatasetAccessMode.BLOCKED, "Checkout failed"),
    ],
)
def test_dataset_access_blocks_direct_persistent_mutations(tmp_path, mode, detail):
    dataset = _new_dataset(tmp_path)
    dataset.save_classes([{"id": 1, "name": "car", "color": "#123456"}])
    index = dataset.get_index()
    try:
        media_id = index.upsert_media(rel_path="media/a.png")
    finally:
        index.close()
    annotation = dataset.annotation_path_for_image(dataset.media_dir / "a.png")
    annotation.write_text("existing\n")
    before_classes = dataset.load_classes()
    dataset.set_access_mode(mode, reason=detail)
    reason = dataset.write_block_reason
    assert reason

    result = dataset.save_annotations(annotation, [])
    assert not result.ok and result.error == reason
    with pytest.raises(DatasetAccessError, match=reason):
        dataset.save_classes([{"id": 1, "name": "changed"}])
    with pytest.raises(DatasetAccessError, match=reason):
        dataset.save_class_colors({1: "#ffffff"})
    with pytest.raises(DatasetAccessError, match=reason):
        dataset.set_class_archived(1, True)
    with pytest.raises(DatasetAccessError, match=reason):
        dataset.delete_image(dataset.media_dir / "a.png")

    assert annotation.read_text() == "existing\n"
    assert dataset.load_classes() == before_classes
    index = dataset.get_index()
    try:
        assert index.get_media(media_id) is not None
        assert index.list_classes()[0].name == "car"
    finally:
        index.close()


def test_access_requires_explicit_block_reason(tmp_path):
    dataset = _new_dataset(tmp_path)
    with pytest.raises(ValueError, match="reason"):
        dataset.set_access_mode(DatasetAccessMode.BLOCKED)
    with pytest.raises(ValueError, match="reason"):
        dataset.set_access_mode(DatasetAccessMode.BLOCKED, reason="  ")
    assert dataset.access_mode is DatasetAccessMode.EDITABLE
    assert dataset.write_block_reason is None


@pytest.mark.parametrize(
    "mode, detail",
    [
        (DatasetAccessMode.HISTORICAL_READ_ONLY, None),
        (DatasetAccessMode.UPGRADE_REQUIRED, None),
        (DatasetAccessMode.BLOCKED, "Checkout failed"),
    ],
)
@pytest.mark.parametrize("operation", ["archive", "oxenignore", "rehydrate"])
def test_non_editable_dataset_rejects_maintenance_writes(
    tmp_path, mode, detail, operation
):
    dataset = _new_dataset(tmp_path)
    dataset.save_classes([{"id": 1, "name": "unarchived"}])
    dataset.oxenignore_path.write_text("custom-rule\n")
    dataset.set_access_mode(mode, reason=detail)
    source_before = _dataset_source_state(dataset)
    index_before = dataset.index_path.read_bytes()

    with pytest.raises(DatasetAccessError, match=dataset.write_block_reason):
        if operation == "archive":
            dataset.archive_dataset_index()
        elif operation == "oxenignore":
            dataset.write_oxenignore()
        else:
            dataset.rehydrate_dataset_index()

    assert _dataset_source_state(dataset) == source_before
    assert dataset.index_path.read_bytes() == index_before


def test_blocked_dataset_permits_historical_index_rehydration(tmp_path):
    dataset = _new_dataset(tmp_path)
    dataset.save_classes([{"id": 1, "name": "archived"}])
    dataset.archive_dataset_index()
    dataset.save_classes([{"id": 2, "name": "local"}])
    dataset.set_access_mode(DatasetAccessMode.BLOCKED, reason="Checkout failed")
    source_before = _dataset_source_state(dataset)

    dataset.rehydrate_dataset_index(historical=True)

    index = DatasetIndex(dataset.index_path)
    try:
        assert [record.name for record in index.list_classes()] == ["archived"]
    finally:
        index.close()
    assert _dataset_source_state(dataset) == source_before


def test_create_writes_versioned_descriptor_without_creating_oxen(
    tmp_path: Path,
) -> None:
    dataset = _new_dataset(tmp_path)

    assert dataset.dataset_descriptor_path == dataset.path / ".visverity"
    descriptor = orjson.loads(dataset.dataset_descriptor_path.read_bytes())
    assert descriptor["version"] == DATASET_FORMAT_VERSION == 4
    manifest = orjson.loads((dataset.metadata_dir / "manifest.jsonl").read_bytes())
    assert manifest["dataset_format_version"] == 4
    assert "project_format_version" not in manifest
    assert str(UUID(descriptor["uuid"])) == descriptor["uuid"]
    assert dataset.uuid == UUID(descriptor["uuid"])
    assert not (dataset.path / ".oxen").exists()
    assert dataset.index_path.name == "dataset_index.sqlite"
    assert not (dataset.path / "project_index.sqlite").exists()
    assert dataset.oxenignore_path.is_file()
    assert dataset.is_dataset_folder
    reopened = Dataset.open(dataset.path)
    assert reopened.path == dataset.path
    assert reopened.uuid == dataset.uuid
    with sqlite3.connect(dataset.index_path) as connection:
        assert (
            connection.execute("PRAGMA user_version").fetchone()[0]
            == INDEX_SCHEMA_VERSION
        )


def test_invalid_dataset_uuid_is_rejected_without_changing_the_dataset(tmp_path: Path):
    dataset = _new_dataset(tmp_path)
    dataset.dataset_descriptor_path.write_bytes(b'{"version":4,"uuid":"invalid"}')
    before_index = dataset.index_path.read_bytes()

    with pytest.raises(ValueError, match="Invalid dataset UUID"):
        Dataset.open(dataset.path)

    assert dataset.index_path.read_bytes() == before_index


@pytest.mark.parametrize("tracked", [False, True])
def test_legacy_dataset_with_unversioned_index_preserves_live_data(
    tmp_path: Path, tracked: bool, legacy_archive
) -> None:
    dataset = _new_dataset(tmp_path)
    if tracked:
        (dataset.path / ".oxen").mkdir()
    legacy_archive(dataset.metadata_dir, 1)
    dataset.dataset_descriptor_path.write_bytes(b'{"version":1}\n')
    dataset.index_path.unlink()
    with sqlite3.connect(dataset.index_path) as connection:
        connection.executescript(index_v1.CREATE_SQL)
        connection.execute(
            "INSERT INTO classes(id, name, color) VALUES (7, 'local', '#123456')"
        )

    before = dataset.index_path.read_bytes()
    with pytest.raises(UnsupportedDatasetVersionError, match="Legacy"):
        Dataset.open(dataset.path, allow_upgrade=True)
    assert dataset.index_path.read_bytes() == before
    with sqlite3.connect(dataset.index_path) as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 0
        assert connection.execute("SELECT id, name FROM classes").fetchall() == [
            (7, "local")
        ]


def test_legacy_dataset_with_checksum_column_is_not_modified(
    tmp_path: Path, legacy_archive
) -> None:
    dataset = _new_dataset(tmp_path)
    legacy_archive(dataset.metadata_dir, 1)
    dataset.dataset_descriptor_path.write_bytes(b'{"version":1}\n')
    dataset.index_path.unlink()
    with sqlite3.connect(dataset.index_path) as connection:
        connection.executescript(index_v1.CREATE_SQL)
        connection.execute("ALTER TABLE media ADD COLUMN checksum TEXT")

    before = dataset.index_path.read_bytes()
    with pytest.raises(UnsupportedDatasetVersionError, match="Legacy"):
        Dataset.open(dataset.path, allow_upgrade=True)
    assert dataset.index_path.read_bytes() == before


@pytest.mark.parametrize("version", [-1, 4, 999])
def test_unsupported_index_is_never_opened_or_replaced(
    tmp_path: Path, version: int
) -> None:
    dataset = _new_dataset(tmp_path)
    dataset.save_classes([{"id": 7, "name": "local", "color": "#123456"}])
    with sqlite3.connect(dataset.index_path) as connection:
        connection.execute(f"PRAGMA user_version = {version}")
    before = dataset.index_path.read_bytes()

    with pytest.raises(IndexVersionError, match="Unsupported dataset index version"):
        Dataset.open(dataset.path, allow_recovery=True)
    with pytest.raises(IndexVersionError, match="Unsupported dataset index version"):
        dataset.get_index()
    with pytest.raises(IndexVersionError, match="Unsupported dataset index version"):
        DatasetIndex(dataset.index_path).rehydrate(dataset.metadata_dir)

    assert dataset.index_path.read_bytes() == before


@pytest.mark.parametrize("version", [0, 1])
@pytest.mark.parametrize("damage", ["missing_table", "extra_column", "missing_unique"])
def test_unrecognized_schema_is_not_modified(
    tmp_path: Path, damage: str, version: int
) -> None:
    dataset = _new_dataset(tmp_path)
    with sqlite3.connect(dataset.index_path) as connection:
        connection.execute(f"PRAGMA user_version = {version}")
        if damage == "missing_table":
            connection.execute("DROP TABLE dataset_splits")
        elif damage == "extra_column":
            connection.execute("ALTER TABLE classes ADD COLUMN annotation_domain TEXT")
        else:
            connection.execute("ALTER TABLE classes RENAME TO old_classes")
            connection.execute(
                "CREATE TABLE classes (id INTEGER PRIMARY KEY, name TEXT NOT NULL, "
                "color TEXT, sort_order INTEGER NOT NULL DEFAULT 0, jsondata JSONB)"
            )
    before = dataset.index_path.read_bytes()

    with pytest.raises(IndexVersionError, match="Unrecognized dataset index"):
        Dataset.open(dataset.path)
    with pytest.raises(IndexVersionError, match="Unrecognized dataset index"):
        DatasetIndex(dataset.index_path).rehydrate(dataset.metadata_dir)

    assert dataset.index_path.read_bytes() == before


def test_rehydrated_index_is_stamped_current(tmp_path: Path) -> None:
    dataset = _new_dataset(tmp_path)
    dataset.index_path.unlink()
    Dataset.open(dataset.path, allow_recovery=True)
    with sqlite3.connect(dataset.index_path) as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == (
            INDEX_SCHEMA_VERSION
        )


@pytest.mark.parametrize(
    "contents",
    [
        b"",
        b"not json",
        b"[]",
        b"null",
        b"{}",
        b'{"version":true}',
        b'{"version":"1"}',
        b'{"version":1.0}',
        b'{"version":0}',
        b'{"version":999}',
    ],
)
def test_invalid_descriptors_are_rejected_without_modifying_dataset(
    tmp_path: Path, contents: bytes
) -> None:
    dataset = _new_dataset(tmp_path)
    dataset.dataset_descriptor_path.write_bytes(contents)
    dataset.index_path.unlink()

    assert not dataset.is_dataset_folder
    with pytest.raises(ValueError, match="dataset (descriptor|version)"):
        Dataset.open(dataset.path)
    assert not dataset.index_path.exists()
    with pytest.raises(FileExistsError):
        Dataset.create(dataset.path)
    assert dataset.dataset_descriptor_path.read_bytes() == contents


@pytest.mark.parametrize("index_exists", [False, True])
@pytest.mark.parametrize("version", [1, 2, 3, None])
@pytest.mark.parametrize(
    "operation",
    [
        "open",
        "open_with_recovery",
        "open_with_upgrade",
        "open_historical",
        "open_deferred_upgrade",
        "get_index",
        "rehydrate",
        "rehydrate_historical",
        "upgrade",
    ],
)
def test_unsupported_format_never_modifies_existing_data(
    tmp_path: Path, index_exists: bool, version: int | None, operation: str
) -> None:
    dataset = _new_dataset(tmp_path)
    dataset.dataset_descriptor_path.write_bytes(
        orjson.dumps(
            {"version": DATASET_FORMAT_VERSION + 1 if version is None else version}
        )
    )
    if not index_exists:
        dataset.index_path.unlink()
    recovery = dataset.path / ".visverity-recovery" / "upgrade"
    recovery.mkdir(parents=True)
    (recovery / "ready.json").write_bytes(b"existing recovery data")

    def snapshot() -> dict[Path, bytes | None]:
        return {
            path.relative_to(dataset.path): None if path.is_dir() else path.read_bytes()
            for path in dataset.path.rglob("*")
        }

    before = snapshot()
    with pytest.raises(UnsupportedDatasetVersionError):
        if operation == "open":
            Dataset.open(dataset.path)
        elif operation == "open_with_recovery":
            Dataset.open(dataset.path, allow_recovery=True)
        elif operation == "open_with_upgrade":
            Dataset.open(dataset.path, allow_upgrade=True, allow_recovery=True)
        elif operation == "open_historical":
            Dataset.open(dataset.path, historical=True)
        elif operation == "open_deferred_upgrade":
            Dataset.open(dataset.path, defer_upgrade=True)
        elif operation == "get_index":
            dataset.get_index()
        elif operation == "rehydrate":
            dataset.rehydrate_dataset_index()
        elif operation == "rehydrate_historical":
            dataset.rehydrate_dataset_index(historical=True)
        else:
            dataset.upgrade()

    assert snapshot() == before


@pytest.mark.parametrize(
    "operation",
    [
        "open",
        "open_with_recovery",
        "open_with_upgrade",
        "open_historical",
        "get_index",
        "rehydrate",
        "rehydrate_historical",
        "upgrade",
    ],
)
def test_legacy_index_is_not_reinterpreted_or_modified(
    tmp_path: Path, operation: str
) -> None:
    dataset = _new_dataset(tmp_path)
    legacy_index = dataset.path / "project_index.sqlite"
    dataset.index_path.replace(legacy_index)

    def snapshot() -> dict[Path, bytes | None]:
        return {
            path.relative_to(dataset.path): None if path.is_dir() else path.read_bytes()
            for path in dataset.path.rglob("*")
        }

    before = snapshot()
    with pytest.raises(DatasetRecoveryRequired, match="legacy project index"):
        if operation == "open":
            Dataset.open(dataset.path)
        elif operation == "open_with_recovery":
            Dataset.open(dataset.path, allow_recovery=True)
        elif operation == "open_with_upgrade":
            Dataset.open(dataset.path, allow_upgrade=True, allow_recovery=True)
        elif operation == "open_historical":
            Dataset.open(dataset.path, historical=True)
        elif operation == "get_index":
            dataset.get_index()
        elif operation == "rehydrate":
            dataset.rehydrate_dataset_index()
        elif operation == "rehydrate_historical":
            dataset.rehydrate_dataset_index(historical=True)
        else:
            dataset.upgrade()

    assert snapshot() == before


def test_create_does_not_replace_legacy_index_without_descriptor(
    tmp_path: Path,
) -> None:
    legacy_index = tmp_path / "project_index.sqlite"
    legacy_index.write_bytes(b"existing index")

    with pytest.raises(DatasetRecoveryRequired, match="legacy project index"):
        Dataset.create(tmp_path)

    assert legacy_index.read_bytes() == b"existing index"
    assert list(tmp_path.iterdir()) == [legacy_index]


def test_get_index_rejects_dangling_descriptor_without_writes(tmp_path: Path) -> None:
    dataset = Dataset(tmp_path)
    descriptor = dataset.dataset_descriptor_path
    descriptor.symlink_to(tmp_path / "missing-descriptor")

    with pytest.raises(ValueError, match="dataset descriptor"):
        dataset.get_index()

    assert descriptor.is_symlink()
    assert list(tmp_path.iterdir()) == [descriptor]


def test_descriptor_is_required_even_for_legacy_folder_layout(tmp_path: Path) -> None:
    path = tmp_path / "old.slproj"
    path.mkdir()
    for folder in (".oxen", "annotations", "media"):
        (path / folder).mkdir()
    dataset = Dataset(path)

    assert not dataset.is_dataset_folder
    with pytest.raises(ValueError, match="dataset descriptor"):
        Dataset.open(path)
    assert not dataset.index_path.exists()


@pytest.mark.parametrize("missing", ["annotations", "media"])
def test_descriptor_alone_does_not_validate_missing_directories(
    tmp_path: Path, missing: str
) -> None:
    dataset = _new_dataset(tmp_path)
    (dataset.path / missing).rmdir()

    assert not dataset.is_dataset_folder
    with pytest.raises(ValueError, match="required VisVerity dataset directories"):
        Dataset.open(dataset.path)


def test_create_does_not_overwrite_existing_descriptor(tmp_path: Path) -> None:
    dataset = _new_dataset(tmp_path)
    descriptor = dataset.dataset_descriptor_path.read_bytes()

    with pytest.raises(FileExistsError):
        Dataset.create(dataset.path)
    assert dataset.dataset_descriptor_path.read_bytes() == descriptor


@pytest.mark.parametrize("damage", ["missing", "corrupt"])
def test_open_rehydrates_unavailable_index(tmp_path: Path, damage: str) -> None:
    dataset = _new_dataset(tmp_path)
    dataset.save_classes([{"id": 1, "name": "Archived", "color": "#123456"}])
    dataset.archive_dataset_index()
    if damage == "missing":
        dataset.index_path.unlink()
    else:
        dataset.index_path.write_bytes(b"corrupt")

    assert not dataset.dataset_index_valid()
    opened = Dataset.open(dataset.path, allow_recovery=True)
    assert opened.dataset_index_valid()
    assert opened.load_classes() == [
        {
            "id": 1,
            "name": "Archived",
            "color": "#123456",
            "sort_order": 0,
            "is_archived": False,
        }
    ]


@pytest.mark.parametrize("damage", ["missing", "corrupt", "invalid_row"])
def test_open_does_not_read_metadata_with_valid_index(
    tmp_path: Path, damage: str
) -> None:
    dataset = _new_dataset(tmp_path)
    path = dataset.metadata_dir / "classes.csv"
    if damage == "missing":
        path.unlink()
    elif damage == "corrupt":
        path.write_text("invalid\n", encoding="utf-8")
    else:
        with path.open("a", encoding="utf-8") as file:
            file.write('1|"unterminated\n')

    assert Dataset.open(dataset.path).path == dataset.path


def test_save_class_colors_updates_persisted_colors(tmp_path: Path) -> None:
    dataset = Dataset(tmp_path)
    dataset.save_classes(
        [
            {"id": 1, "name": "First", "color": "#123456", "extra": "retained"},
            {"id": 3, "name": "Third", "color": "#654321"},
        ]
    )

    dataset.save_class_colors({1: "#FF0000", 3: "#00FF00"})

    classes = dataset.load_classes()
    assert classes[0]["extra"] == "retained"
    assert [(entry["id"], entry["color"]) for entry in classes] == [
        (1, "#FF0000"),
        (3, "#00FF00"),
    ]


def test_load_classes_returns_independent_snapshot(tmp_path: Path) -> None:
    dataset = Dataset(tmp_path)
    dataset.save_classes([{"id": 1, "name": "Original", "extra": "retained"}])

    snapshot = dataset.load_classes()
    snapshot[0]["name"] = "Unsaved"

    assert not hasattr(dataset, "classes")
    assert dataset.load_classes()[0]["name"] == "Original"
    assert dataset.load_classes()[0]["extra"] == "retained"


def test_delete_image_retains_annotation_file(tmp_path: Path) -> None:
    dataset = _new_dataset(tmp_path)
    image_path = (dataset.media_dir / "image_a.png").resolve()
    image_path.write_bytes(b"image")
    rel_path = image_path.relative_to(dataset.path).as_posix()

    index = dataset.get_index()
    try:
        media_id = index.upsert_media(rel_path=rel_path)
        index.set_annotation_state(
            media_id,
            status="unstarted",
        )
    finally:
        index.close()

    annotation_path = dataset.annotations_dir / f"{image_path.name}.jsonl"
    annotation_path.write_text("", encoding="utf-8")

    dataset.delete_image(image_path)

    index = dataset.get_index()
    try:
        assert index.find_media_by_rel_path(rel_path) is None
    finally:
        index.close()
    assert annotation_path.exists()


def test_delete_image_retains_nested_annotation_file(
    tmp_path: Path,
) -> None:
    dataset = _new_dataset(tmp_path)
    copied_image_rel = Path("media") / "sub" / "image_b.jpg"
    copied_image_abs = (dataset.path / copied_image_rel).resolve()
    copied_image_abs.parent.mkdir(parents=True, exist_ok=True)
    copied_image_abs.write_bytes(b"image")

    index = dataset.get_index()
    try:
        media_id = index.upsert_media(rel_path=copied_image_rel.as_posix())
        index.set_annotation_state(
            media_id,
            status="unstarted",
        )
    finally:
        index.close()

    annotation_path = dataset.annotation_path_for_image(copied_image_abs)
    annotation_path.parent.mkdir(parents=True, exist_ok=True)
    annotation_path.write_text("", encoding="utf-8")

    dataset.delete_image(copied_image_abs)

    index = dataset.get_index()
    try:
        assert index.find_media_by_rel_path(copied_image_rel.as_posix()) is None
    finally:
        index.close()
    assert annotation_path.exists()


def test_list_annotations_finds_nested_files(tmp_path: Path) -> None:
    dataset = _new_dataset(tmp_path)
    ann1 = dataset.annotations_dir / "root.jsonl"
    ann2 = dataset.annotations_dir / "batch_1" / "nested.jsonl"
    ann1.write_text("", encoding="utf-8")
    ann2.parent.mkdir(parents=True, exist_ok=True)
    ann2.write_text("", encoding="utf-8")

    listed = dataset.list_annotations()
    assert listed == sorted([ann1, ann2])


def test_dataset_index_jsonb_unknown_fields_preservation(tmp_path: Path) -> None:
    dataset = _new_dataset(tmp_path)
    index = dataset.get_index()
    try:
        # Inject unknown media fields directly into the stored JSON document.
        media_id = index.upsert_media(
            rel_path="media/test.png", width=1920, height=1080
        )
        connection = index._get_connection()
        connection.execute(
            "UPDATE media SET jsondata = json_set(jsondata, '$.custom_tag', ?, '$.camera_id', ?) WHERE id = ?",
            ("test_tag", 42, media_id),
        )

        # Updating a known field preserves unknown fields in storage.
        index.upsert_media(rel_path="media/test.png", width=2048)
        payload = connection.execute(
            "SELECT jsondata FROM media WHERE id = ?", (media_id,)
        ).fetchone()
        assert payload is not None
        stored_media = orjson.loads(payload[0])
        assert stored_media["custom_tag"] == "test_tag"
        assert stored_media["camera_id"] == 42
        assert index.get_media(media_id).width == 2048  # type: ignore[union-attr]

        # The public record remains explicit and does not expose unknown fields.
        assert not hasattr(index.get_media(media_id), "extra")

        # Class unknown fields survive class updates too.
        index.replace_classes(
            [
                {
                    "id": 1,
                    "name": "car",
                    "color": "#FF0000",
                    "description": "Automobile class",
                    "tags": ["vehicle"],
                },
            ]
        )
        index.upsert_class(class_id=1, name="vehicle", color="#00FF00")
        classes = index.list_classes()
        assert len(classes) == 1
        assert classes[0].name == "vehicle"
        assert not hasattr(classes[0], "extra")
        class_payload = connection.execute(
            "SELECT jsondata FROM classes WHERE id = 1"
        ).fetchone()
        assert class_payload is not None
        assert orjson.loads(class_payload[0])["description"] == "Automobile class"
    finally:
        index.close()


def test_create_initializes_metadata_dir_and_archives_index(tmp_path: Path) -> None:
    dataset = _new_dataset(tmp_path)

    assert dataset.metadata_dir.is_dir()
    assert {path.stem for path in dataset.metadata_dir.glob("*.csv")} == set(
        TABLE_NAMES
    )


def test_oxenignore_does_not_ignore_metadata_dir(tmp_path: Path) -> None:
    dataset = _new_dataset(tmp_path)

    contents = dataset.oxenignore_path.read_text(encoding="utf-8")
    assert "metadata" not in contents


def test_write_oxenignore_creates_defaults_if_missing(tmp_path: Path) -> None:
    dataset = Dataset(tmp_path)

    dataset.write_oxenignore()

    assert dataset.oxenignore_path.read_bytes() == (
        b"dataset_index.sqlite\ndataset_index.sqlite-*\n*.sqlite\n*.sqlite-*\n"
        b".visverity-recovery/\n"
    )


@pytest.mark.parametrize("ending", [b"", b"\n", b"\r\n"])
def test_write_oxenignore_preserves_existing_rules_and_adds_missing_once(
    tmp_path: Path, ending: bytes
) -> None:
    dataset = Dataset(tmp_path)
    original = b"# User rules\r\nmedia/private/\r\n*.sqlite" + ending
    dataset.oxenignore_path.write_bytes(original)

    dataset.write_oxenignore()

    expected = (
        original
        + (b"\n" if not ending else b"")
        + (b"dataset_index.sqlite\ndataset_index.sqlite-*\n*.sqlite-*\n")
        + b".visverity-recovery/\n"
    )
    assert dataset.oxenignore_path.read_bytes() == expected

    dataset.write_oxenignore()
    assert dataset.oxenignore_path.read_bytes() == expected


def test_archive_and_rehydrate_dataset_index_round_trip(tmp_path: Path) -> None:
    dataset = _new_dataset(tmp_path)
    index = dataset.get_index()
    try:
        index.upsert_class(class_id=1, name="car", color="#ff0000")
        index.upsert_media(rel_path="media/a.png", width=640, height=480)
    finally:
        index.close()

    dataset.archive_dataset_index()
    assert (dataset.metadata_dir / "media.csv").exists()
    assert (dataset.metadata_dir / "classes.csv").exists()

    dataset.rehydrate_dataset_index()

    index = dataset.get_index()
    try:
        media = index.find_media_by_rel_path("media/a.png")
        assert media is not None and media.width == 640
        classes = {record.id: record.name for record in index.list_classes()}
        assert classes == {1: "car"}
    finally:
        index.close()


@pytest.mark.parametrize("tracked", [False, True])
def test_future_upgrade_requires_consent_and_preserves_unarchived_data(
    tmp_path, tracked, advance_dataset_format
):
    dataset = _new_dataset(tmp_path)
    if tracked:
        (dataset.path / ".oxen").mkdir()
    dataset.save_classes([{"id": 7, "name": "unarchived", "color": "#123456"}])
    advance_dataset_format()
    before = dataset.index_path.read_bytes()

    with pytest.raises(DatasetUpgradeRequired, match="Commit the update changes"):
        Dataset.open(dataset.path)
    with pytest.raises(DatasetUpgradeRequired):
        dataset.get_index()
    assert dataset.index_path.read_bytes() == before
    upgraded = Dataset.open(dataset.path, allow_upgrade=True)

    assert upgraded.was_upgraded
    assert upgraded.load_classes() == [
        {
            "id": 7,
            "name": "unarchived",
            "color": "#123456",
            "sort_order": 0,
            "is_archived": False,
        }
    ]
    descriptor = orjson.loads(dataset.dataset_descriptor_path.read_bytes())
    assert descriptor["version"] == 5
    assert str(UUID(descriptor["uuid"])) == descriptor["uuid"]
    assert (
        orjson.loads((dataset.metadata_dir / "manifest.jsonl").read_bytes())[
            "dataset_format_version"
        ]
        == 5
    )
    assert not (dataset.path / ".visverity-recovery").exists()
    assert not Dataset.open(dataset.path).was_upgraded


def test_upgrade_refreshes_same_size_archive_corruption(
    tmp_path, advance_dataset_format
):
    dataset = _new_dataset(tmp_path)
    dataset.save_classes([{"id": 1, "name": "car"}])
    dataset.archive_dataset_index()
    path = dataset.metadata_dir / "classes.csv"
    path.write_bytes(path.read_bytes().replace(b"car", b"bus"))
    advance_dataset_format()

    upgraded = Dataset.open(dataset.path, allow_upgrade=True)

    assert upgraded.load_classes()[0]["name"] == "car"
    validate_archive(dataset.metadata_dir, allow_legacy=False)
    assert b"car" in path.read_bytes()


@pytest.mark.parametrize("damage", [None, "live_index", "backup"])
def test_interrupted_upgrade_is_gated_and_resumes_with_temporary_copies(
    tmp_path, monkeypatch, damage, advance_dataset_format
):
    dataset = _new_dataset(tmp_path)
    dataset.save_classes([{"id": 7, "name": "live"}])
    advance_dataset_format()

    def interrupt(*args, **kwargs):
        raise OSError("upgrade interrupted")

    with monkeypatch.context() as patch:
        patch.setattr(DatasetIndex, "archive", interrupt)
        with pytest.raises(OSError, match="upgrade interrupted"):
            Dataset.open(dataset.path, allow_upgrade=True)
    copies = dataset.path / ".visverity-recovery" / "upgrade"
    assert (copies / "ready.json").is_file()
    assert orjson.loads((copies / "marker").read_bytes())["version"] == 4
    with closing(sqlite3.connect(copies / "index.sqlite")) as saved:
        assert saved.execute("SELECT name FROM classes").fetchone()[0] == "live"
    with pytest.raises(DatasetUpgradeRequired):
        Dataset.open(dataset.path)
    with pytest.raises(DatasetUpgradeRequired):
        dataset.get_index()
    if damage == "live_index":
        dataset.index_path.write_bytes(b"corrupt")
    elif damage == "backup":
        (copies / "index.sqlite").unlink()
        with pytest.raises(ValueError, match="Cannot resume dataset upgrade"):
            Dataset.open(dataset.path, allow_upgrade=True)
        assert copies.exists()
        return

    upgraded = Dataset.open(
        dataset.path, allow_upgrade=True, allow_recovery=damage == "live_index"
    )

    assert upgraded.load_classes()[0]["name"] == "live"
    assert not copies.parent.exists()


def test_deferred_upgrade_keeps_pending_upgrade_index_copy(
    tmp_path, monkeypatch, advance_dataset_format
):
    dataset = _new_dataset(tmp_path)
    dataset.save_classes([{"id": 7, "name": "live"}])
    advance_dataset_format()
    with monkeypatch.context() as patch:
        patch.setattr(
            DatasetIndex, "archive", lambda *a, **k: (_ for _ in ()).throw(OSError())
        )
        with pytest.raises(OSError):
            Dataset.open(dataset.path, allow_upgrade=True)

    viewed = Dataset.open(dataset.path, defer_upgrade=True)
    assert viewed.access_mode is DatasetAccessMode.UPGRADE_REQUIRED
    assert viewed.load_classes()[0]["name"] == "live"
    assert viewed.upgrade_pending

    dataset.index_path.unlink()
    with pytest.raises(DatasetRecoveryRequired, match="Update the dataset"):
        Dataset.open(dataset.path, defer_upgrade=True)
    assert not dataset.index_path.exists()
    upgraded = Dataset.open(dataset.path, allow_upgrade=True, allow_recovery=True)
    assert upgraded.load_classes()[0]["name"] == "live"


def test_future_upgrade_and_recovery_require_separate_permissions(
    tmp_path, advance_dataset_format
):
    dataset = _new_dataset(tmp_path)
    descriptor = dataset.dataset_descriptor_path.read_bytes()
    advance_dataset_format()
    dataset.index_path.unlink()
    with pytest.raises(DatasetRecoveryRequired):
        Dataset.open(dataset.path, allow_upgrade=True)
    assert dataset.dataset_descriptor_path.read_bytes() == descriptor
    assert not dataset.index_path.exists()
    restored = Dataset.open(
        dataset.path,
        allow_upgrade=True,
        allow_recovery=True,
    )
    assert restored.dataset_index_valid()
    assert not restored.upgrade_pending


@pytest.mark.parametrize("damage", ["missing_manifest", "missing_csv", "hash_mismatch"])
def test_incomplete_current_archive_never_replaces_live_index(tmp_path, damage):
    dataset = _new_dataset(tmp_path)
    if damage == "missing_manifest":
        (dataset.metadata_dir / "manifest.jsonl").unlink()
    elif damage == "missing_csv":
        (dataset.metadata_dir / "tags.csv").unlink()
    else:
        (dataset.metadata_dir / "classes.csv").write_bytes(b"id|name\n")
    # A healthy live index remains usable without a recovery archive.
    Dataset.open(dataset.path)
    dataset.index_path.write_bytes(b"corrupt")
    with pytest.raises(ValueError, match="(manifest|archive file)"):
        Dataset.open(dataset.path, allow_recovery=True)
    assert dataset.index_path.read_bytes() == b"corrupt"


def _annotated_archive(dataset):
    index = dataset.get_index()
    try:
        index.upsert_class(class_id=1, name="car", color=None)
        media_id = index.upsert_media(rel_path="media/nested/a.png")
        index.set_annotation_state(
            media_id,
            status="done",
            annotator_id="original",
        )
        index.replace_media_class_counts(media_id, {("bbox", 1): 2})
    finally:
        index.close()
    annotation = dataset.annotations_dir / "nested" / "a.png.jsonl"
    annotation.parent.mkdir()
    annotation.write_bytes(
        orjson.dumps(
            {
                "id": 1,
                "image_id": 50000,
                "annotation_type": "bbox",
                "class_id": 1,
                "bbox": [1, 2, 3, 4],
                "area": 12,
                "iscrowd": False,
            }
        )
        + b"\n"
    )
    dataset.archive_dataset_index()
    return media_id, annotation


def _dataset_source_state(dataset):
    return {
        path.relative_to(dataset.path).as_posix(): (
            path.read_bytes(),
            path.stat().st_ino,
            path.stat().st_mtime_ns,
        )
        for path in dataset.path.rglob("*")
        if path.is_file() and not path.name.startswith(dataset.index_path.name)
    }


@pytest.mark.parametrize("index_missing", [False, True])
def test_current_format_history_rebuilds_without_modifying_sources(
    tmp_path: Path, index_missing: bool
) -> None:
    dataset = _new_dataset(tmp_path)
    media_id, _annotation = _annotated_archive(dataset)
    dataset.save_classes([{"id": 1, "name": "unarchived"}])
    if index_missing:
        dataset.index_path.unlink()
    before = _dataset_source_state(dataset)

    opened = Dataset.open(dataset.path, historical=True)

    assert opened.access_mode is DatasetAccessMode.HISTORICAL_READ_ONLY
    assert [item["name"] for item in opened.load_classes()] == ["car"]
    index = opened.get_index()
    try:
        media = index.get_media(media_id)
        assert media is not None
        assert (media.annotation_count, media.annotation_status) == (2, "done")
    finally:
        index.close()
    with pytest.raises(DatasetAccessError):
        opened.save_classes([{"id": 1, "name": "changed"}])
    assert _dataset_source_state(dataset) == before


def test_recovery_rejects_old_manifest_key_without_replacing_index(
    tmp_path: Path,
) -> None:
    dataset = _new_dataset(tmp_path)
    manifest_path = dataset.metadata_dir / "manifest.jsonl"
    manifest = orjson.loads(manifest_path.read_bytes())
    manifest["project_format_version"] = manifest.pop("dataset_format_version")
    manifest_path.write_bytes(orjson.dumps(manifest) + b"\n")
    before_index = dataset.index_path.read_bytes()
    before_manifest = manifest_path.read_bytes()

    with pytest.raises(ValueError, match="Unsupported archive versions"):
        dataset.rehydrate_dataset_index()

    assert dataset.index_path.read_bytes() == before_index
    assert manifest_path.read_bytes() == before_manifest


def test_upgrade_journal_uses_dataset_version_and_resumes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dataset = _new_dataset(tmp_path)
    dataset.save_classes([{"id": 7, "name": "unarchived"}])
    with monkeypatch.context() as patch:
        patch.setattr(
            DatasetIndex,
            "archive",
            lambda *args, **kwargs: (_ for _ in ()).throw(OSError("interrupted")),
        )
        with pytest.raises(OSError, match="interrupted"):
            dataset.upgrade()

    journal_path = dataset.path / ".visverity-recovery" / "upgrade" / "ready.json"
    journal = orjson.loads(journal_path.read_bytes())
    assert journal["dataset_format_version"] == 4
    assert "project_format_version" not in journal
    assert journal["source_version"] == journal["completed_version"] == 4

    reopened = Dataset.open(dataset.path, allow_upgrade=True)

    assert reopened.load_classes()[0]["name"] == "unarchived"
    assert not journal_path.exists()


def test_upgrade_rejects_pre_rename_journal_without_modifying_data(
    tmp_path: Path,
) -> None:
    dataset = _new_dataset(tmp_path)
    workspace = dataset.path / ".visverity-recovery" / "upgrade"
    workspace.mkdir(parents=True)
    journal_path = workspace / "ready.json"
    backup_path = workspace / "index.sqlite"
    backup_path.write_bytes(b"previous upgrade backup")
    journal_path.write_bytes(
        orjson.dumps(
            {
                "project_format_version": 3,
                "source_version": 2,
                "completed_version": 2,
                "index": None,
            }
        )
    )
    before_index = dataset.index_path.read_bytes()
    before_journal = journal_path.read_bytes()
    before_descriptor = dataset.dataset_descriptor_path.read_bytes()

    with pytest.raises(ValueError, match="Cannot resume dataset upgrade"):
        Dataset.open(dataset.path, allow_upgrade=True)

    assert dataset.index_path.read_bytes() == before_index
    assert backup_path.read_bytes() == b"previous upgrade backup"
    assert journal_path.read_bytes() == before_journal
    assert dataset.dataset_descriptor_path.read_bytes() == before_descriptor


@pytest.mark.parametrize("version", [1, 2])
@pytest.mark.parametrize("index_missing", [False, True])
def test_legacy_historical_open_rejects_without_changing_sources(
    tmp_path, version, index_missing, legacy_archive
):
    dataset = _new_dataset(tmp_path)
    _media_id, _annotation = _annotated_archive(dataset)
    legacy_archive(dataset.metadata_dir, version)
    dataset.save_classes([{"id": 1, "name": "stale"}])
    dataset.dataset_descriptor_path.write_bytes(orjson.dumps({"version": version}))
    if index_missing:
        dataset.index_path.unlink()
    before = _dataset_source_state(dataset)
    index_before = (
        dataset.index_path.read_bytes() if dataset.index_path.exists() else None
    )
    with pytest.raises(UnsupportedDatasetVersionError, match="Legacy"):
        Dataset.open(dataset.path, historical=True)
    assert (
        dataset.index_path.read_bytes() if dataset.index_path.exists() else None
    ) == index_before
    assert _dataset_source_state(dataset) == before


@pytest.mark.parametrize("version", [1, 2])
def test_legacy_historical_open_rejects_missing_jsonl_without_modification(
    tmp_path, version, legacy_archive
):
    dataset = _new_dataset(tmp_path)
    _media_id, annotation = _annotated_archive(dataset)
    legacy_archive(dataset.metadata_dir, version)
    dataset.dataset_descriptor_path.write_bytes(orjson.dumps({"version": version}))
    annotation.unlink()
    sources = _dataset_source_state(dataset)

    before_index = dataset.index_path.read_bytes()
    with pytest.raises(UnsupportedDatasetVersionError, match="Legacy"):
        Dataset.open(dataset.path, historical=True)
    assert dataset.index_path.read_bytes() == before_index
    assert _dataset_source_state(dataset) == sources


@pytest.mark.parametrize("version", [1, 2])
@pytest.mark.parametrize("damage", ["invalid", "orphan"])
def test_legacy_historical_open_rejects_bad_jsonl_without_replacing_index(
    tmp_path, version, damage, legacy_archive
):
    dataset = _new_dataset(tmp_path)
    _, annotation = _annotated_archive(dataset)
    legacy_archive(dataset.metadata_dir, version)
    dataset.dataset_descriptor_path.write_bytes(orjson.dumps({"version": version}))
    if damage == "invalid":
        annotation.write_bytes(b"not-json\n")
    else:
        (dataset.annotations_dir / "orphan.jsonl").write_bytes(b"{}\n")
    sources = _dataset_source_state(dataset)
    database = dataset.index_path.read_bytes()

    with pytest.raises(UnsupportedDatasetVersionError, match="Legacy"):
        Dataset.open(dataset.path, historical=True)

    assert dataset.index_path.read_bytes() == database
    assert _dataset_source_state(dataset) == sources


def test_historical_open_preserves_pending_archive_rollback(tmp_path, monkeypatch):
    dataset, journal = _dataset_with_pending_archive_rollback(tmp_path, monkeypatch)
    before = _dataset_source_state(dataset)

    opened = Dataset.open(dataset.path, historical=True)

    assert [entry["name"] for entry in opened.load_classes()] == ["selected-revision"]
    assert journal.exists()
    assert _dataset_source_state(dataset) == before


def test_historical_open_skips_jsonl_and_pending_upgrade(tmp_path):
    dataset = _new_dataset(tmp_path)
    _media_id, annotation = _annotated_archive(dataset)
    annotation.write_bytes(b"invalid JSONL\n")
    pending = dataset.path / ".visverity-recovery" / "upgrade"
    pending.mkdir(parents=True)
    (pending / "marker").write_text("pending upgrade")
    before = _dataset_source_state(dataset)

    opened = Dataset.open(dataset.path, historical=True)

    assert [entry["name"] for entry in opened.load_classes()] == ["car"]
    assert _dataset_source_state(dataset) == before


@pytest.mark.parametrize("failure", ["corrupt_archive", "cancelled"])
def test_failed_historical_open_preserves_index_and_sources(tmp_path, failure):
    dataset = _new_dataset(tmp_path)
    _annotated_archive(dataset)
    if failure == "corrupt_archive":
        path = dataset.metadata_dir / "classes.csv"
        path.write_bytes(path.read_bytes().replace(b"car", b"bus"))
    before = _dataset_source_state(dataset)
    index_before = dataset.index_path.read_bytes()

    def progress(_done, _total, message):
        if failure == "cancelled" and message == "Publishing rebuilt dataset index...":
            raise RuntimeError("cancelled")

    with pytest.raises(
        (ValueError, RuntimeError), match="mismatched archive file|cancelled"
    ):
        Dataset.open(dataset.path, historical=True, progress=progress)

    assert dataset.index_path.read_bytes() == index_before
    assert _dataset_source_state(dataset) == before


@pytest.mark.parametrize("flag", ["allow_upgrade", "allow_recovery"])
def test_historical_open_rejects_editable_open_flags(tmp_path, flag):
    dataset = _new_dataset(tmp_path)
    before = _dataset_source_state(dataset)
    index_before = dataset.index_path.read_bytes()

    with pytest.raises(ValueError, match="historical"):
        Dataset.open(dataset.path, historical=True, **{flag: True})

    assert dataset.index_path.read_bytes() == index_before
    assert _dataset_source_state(dataset) == before


@pytest.mark.parametrize(
    "annotation_state",
    [None, "missing", "invalid", "orphan"],
)
def test_historical_rehydrate_preserves_csv_counts_without_reading_annotations(
    tmp_path, monkeypatch, annotation_state
):
    dataset = _new_dataset(tmp_path)
    media_id, annotation = _annotated_archive(dataset)
    if annotation_state == "missing":
        annotation.unlink()
    elif annotation_state == "invalid":
        annotation.write_bytes(b"not-json\n")
    elif annotation_state == "orphan":
        (dataset.annotations_dir / "orphan.jsonl").write_bytes(b"{}\n")
    dataset.set_access_mode(DatasetAccessMode.HISTORICAL_READ_ONLY)
    before = _dataset_source_state(dataset)
    open_file = Path.open
    rglob = Path.rglob

    def checked_open(path, *args, **kwargs):
        assert not path.is_relative_to(dataset.annotations_dir)
        return open_file(path, *args, **kwargs)

    def checked_rglob(path, *args, **kwargs):
        assert not path.is_relative_to(dataset.annotations_dir)
        return rglob(path, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "open", checked_open)
        patch.setattr(Path, "rglob", checked_rglob)
        dataset.rehydrate_dataset_index(historical=True)

    index = dataset.get_index()
    try:
        assert index.list_classes()[0].name == "car"
        media = index.get_media(media_id)
        assert media is not None
        assert (
            media.annotation_count,
            media.annotation_status,
            media.annotator_id,
        ) == (
            2,
            "done",
            "original",
        )
        assert (
            index._get_connection()
            .execute(
                "SELECT count FROM media_class_counts WHERE media_id = ? AND class_id = 1",
                (media_id,),
            )
            .fetchone()[0]
            == 2
        )
        assert index._get_connection().execute("PRAGMA user_version").fetchone()[0] == (
            INDEX_SCHEMA_VERSION
        )
    finally:
        index.close()
    assert _dataset_source_state(dataset) == before
    assert not dataset.was_upgraded
    assert dataset.access_mode is DatasetAccessMode.HISTORICAL_READ_ONLY


def test_historical_index_access_requires_existing_index(tmp_path):
    dataset = _new_dataset(tmp_path)
    dataset.index_path.unlink()
    dataset.set_access_mode(DatasetAccessMode.HISTORICAL_READ_ONLY)
    before = _dataset_source_state(dataset)

    with pytest.raises(DatasetRecoveryRequired, match="historical.*index"):
        dataset.get_index()

    assert not dataset.index_path.exists()
    assert _dataset_source_state(dataset) == before


@pytest.mark.parametrize("version", [0, 1, 2])
@pytest.mark.parametrize(
    "mode", [DatasetAccessMode.HISTORICAL_READ_ONLY, DatasetAccessMode.UPGRADE_REQUIRED]
)
def test_read_only_index_access_requires_legacy_rebuild_without_modifying_index(
    tmp_path, monkeypatch, version, mode
):
    dataset = _new_dataset(tmp_path)
    dataset.index_path.unlink()
    with sqlite3.connect(dataset.index_path) as connection:
        connection.executescript((index_v1 if version < 2 else index_v2).CREATE_SQL)
        connection.execute(f"PRAGMA user_version = {version}")
        connection.execute("INSERT INTO classes(id, name) VALUES (7, 'legacy')")
    dataset.set_access_mode(mode)
    before = _dataset_source_state(dataset)
    index_before = dataset.index_path.read_bytes()
    monkeypatch.setattr(
        DatasetIndex,
        "rebuild_legacy_annotations",
        lambda *_args, **_kwargs: pytest.fail("Direct access must not rebuild"),
    )

    with pytest.raises(DatasetRecoveryRequired, match="annotation rebuild"):
        dataset.get_index()

    assert dataset.index_path.read_bytes() == index_before
    with sqlite3.connect(dataset.index_path) as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == version
        assert connection.execute("SELECT id, name FROM classes").fetchall() == [
            (7, "legacy")
        ]
    assert _dataset_source_state(dataset) == before


def test_historical_index_access_leaves_pending_upgrade_untouched(tmp_path):
    dataset = _new_dataset(tmp_path)
    dataset.save_classes([{"id": 1, "name": "archived"}])
    dataset.archive_dataset_index()
    pending = dataset.path / ".visverity-recovery" / "upgrade"
    pending.mkdir(parents=True)
    (pending / "marker").write_text("pending upgrade")
    dataset.set_access_mode(DatasetAccessMode.HISTORICAL_READ_ONLY)
    before = _dataset_source_state(dataset)
    dataset.rehydrate_dataset_index(historical=True)

    index = dataset.get_index()
    try:
        assert [record.name for record in index.list_classes()] == ["archived"]
    finally:
        index.close()
    assert _dataset_source_state(dataset) == before


def test_historical_index_access_rejects_unsupported_dataset_format(tmp_path):
    dataset = _new_dataset(tmp_path)
    dataset.dataset_descriptor_path.write_bytes(b'{"version":999}\n')
    dataset.set_access_mode(DatasetAccessMode.HISTORICAL_READ_ONLY)
    before = _dataset_source_state(dataset)
    index_before = dataset.index_path.read_bytes()

    with pytest.raises(ValueError, match="Unsupported VisVerity dataset version"):
        dataset.get_index()

    assert _dataset_source_state(dataset) == before
    assert dataset.index_path.read_bytes() == index_before


def test_historical_index_access_rejects_corrupt_index(tmp_path):
    dataset = _new_dataset(tmp_path)
    dataset.index_path.write_bytes(b"not a sqlite database")
    dataset.set_access_mode(DatasetAccessMode.HISTORICAL_READ_ONLY)
    before = _dataset_source_state(dataset)

    with pytest.raises(sqlite3.DatabaseError):
        dataset.get_index()

    assert dataset.index_path.read_bytes() == b"not a sqlite database"
    assert _dataset_source_state(dataset) == before


@pytest.mark.parametrize(
    "damage, message",
    [
        ("unsupported_dataset", "Unsupported VisVerity dataset version"),
        ("manifest_version", "does not match dataset descriptor version"),
        ("missing_manifest", "Missing archive manifest"),
        ("checksum", "mismatched archive file"),
    ],
)
def test_failed_historical_rehydrate_preserves_index_and_source(
    tmp_path, monkeypatch, damage, message
):
    dataset = _new_dataset(tmp_path)
    _annotated_archive(dataset)
    if damage == "unsupported_dataset":
        dataset.dataset_descriptor_path.write_bytes(b'{"version":999}\n')
    elif damage == "manifest_version":
        monkeypatch.setitem(DATASET_FORMATS, 5, ComponentVersions(3, 1, (3,)))
        dataset.dataset_descriptor_path.write_bytes(b'{"version":5}\n')
    elif damage == "missing_manifest":
        (dataset.metadata_dir / "manifest.jsonl").unlink()
    elif damage == "checksum":
        path = dataset.metadata_dir / "classes.csv"
        path.write_bytes(path.read_bytes().replace(b"car", b"bus"))
    before = _dataset_source_state(dataset)
    database = dataset.index_path.read_bytes()

    with pytest.raises(ValueError, match=message):
        dataset.rehydrate_dataset_index(historical=True)

    assert dataset.index_path.read_bytes() == database
    assert _dataset_source_state(dataset) == before


def _dataset_with_pending_archive_rollback(tmp_path, monkeypatch):
    from visverity.dataset.index_archive import recovery_dir

    dataset = _new_dataset(tmp_path)
    dataset.save_classes([{"id": 1, "name": "previous"}])
    dataset.archive_dataset_index()
    dataset.save_classes([{"id": 1, "name": "selected-revision"}])
    journal = recovery_dir(dataset.metadata_dir) / "journal.json"
    unlink = Path.unlink

    def interrupt(path, *args, **kwargs):
        if path == journal:
            raise OSError("interrupted after publication")
        return unlink(path, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "unlink", interrupt)
        with pytest.raises(OSError, match="interrupted after publication"):
            dataset.archive_dataset_index()
    return dataset, journal


@pytest.mark.parametrize(
    "mode, detail",
    [
        (DatasetAccessMode.HISTORICAL_READ_ONLY, None),
        (DatasetAccessMode.UPGRADE_REQUIRED, None),
        (DatasetAccessMode.BLOCKED, "Checkout failed"),
    ],
)
def test_non_editable_index_access_preserves_pending_archive_rollback(
    tmp_path, monkeypatch, mode, detail
):
    dataset, journal = _dataset_with_pending_archive_rollback(tmp_path, monkeypatch)
    dataset.set_access_mode(mode, reason=detail)
    before = _dataset_source_state(dataset)

    index = dataset.get_index()
    try:
        assert index.list_classes()[0].name == "selected-revision"
    finally:
        index.close()

    assert _dataset_source_state(dataset) == before
    assert journal.exists()


def test_editable_index_access_applies_pending_archive_rollback(tmp_path, monkeypatch):
    dataset, journal = _dataset_with_pending_archive_rollback(tmp_path, monkeypatch)
    classes_csv = dataset.metadata_dir / "classes.csv"
    assert b"selected-revision" in classes_csv.read_bytes()

    index = dataset.get_index()
    try:
        assert index.list_classes()[0].name == "selected-revision"
    finally:
        index.close()

    assert b"previous" in classes_csv.read_bytes()
    assert not journal.exists()


def test_historical_rehydrate_does_not_apply_pending_archive_rollback(
    tmp_path, monkeypatch
):
    dataset, journal = _dataset_with_pending_archive_rollback(tmp_path, monkeypatch)
    before = _dataset_source_state(dataset)

    dataset.rehydrate_dataset_index(historical=True)

    index = DatasetIndex(dataset.index_path)
    try:
        assert index.list_classes()[0].name == "selected-revision"
    finally:
        index.close()
    assert _dataset_source_state(dataset) == before
    assert journal.exists()


def test_cancelled_historical_rehydrate_keeps_existing_index(tmp_path):
    dataset = _new_dataset(tmp_path)
    _annotated_archive(dataset)
    before = _dataset_source_state(dataset)
    database = dataset.index_path.read_bytes()

    def cancel(_done, _total, message):
        if message == "Publishing rebuilt dataset index...":
            raise RuntimeError("cancelled")

    with pytest.raises(RuntimeError, match="cancelled"):
        dataset.rehydrate_dataset_index(historical=True, progress=cancel)

    assert dataset.index_path.read_bytes() == database
    assert _dataset_source_state(dataset) == before


@pytest.mark.parametrize("directory", ["annotations", "media"])
def test_historical_rehydrate_does_not_recreate_missing_directories(
    tmp_path, directory
):
    dataset = _new_dataset(tmp_path)
    missing = dataset.path / directory
    missing.rmdir()
    database = dataset.index_path.read_bytes()

    with pytest.raises(ValueError, match="required VisVerity dataset directories"):
        dataset.rehydrate_dataset_index(historical=True)

    assert not missing.exists()
    assert dataset.index_path.read_bytes() == database


def test_recovery_reconciles_jsonl_counts_without_changing_annotations_or_workflow(
    tmp_path, caplog
):
    dataset = _new_dataset(tmp_path)
    media_id, annotation = _annotated_archive(dataset)
    before = annotation.read_bytes()
    dataset.index_path.unlink()

    restored = Dataset.open(dataset.path, allow_recovery=True)

    index = restored.get_index()
    try:
        row = (
            index._get_connection()
            .execute(
                "SELECT m.annotation_status, m.annotator_id, "
                "COALESCE((SELECT SUM(count) FROM media_class_counts WHERE media_id = m.id), 0) "
                "FROM media m WHERE m.id = ?",
                (media_id,),
            )
            .fetchone()
        )
        assert tuple(row) == ("done", "original", 1)
        assert (
            index._get_connection()
            .execute(
                "SELECT count FROM media_class_counts WHERE media_id = ?", (media_id,)
            )
            .fetchone()[0]
            == 1
        )
        assert "media_class_counts" in index.dirty_archive_tables()
    finally:
        index.close()
    assert annotation.read_bytes() == before
    assert "corrected annotation counts" in caplog.text


def test_recovery_treats_missing_annotation_file_as_empty(tmp_path):
    dataset = _new_dataset(tmp_path)
    media_id, annotation = _annotated_archive(dataset)
    other_annotation = annotation.with_name("b.png.jsonl")
    other_annotation.write_bytes(annotation.read_bytes())
    index = dataset.get_index()
    try:
        run_id = index.create_annotation_run(name="test run")
        index.set_annotation_state(
            media_id, status="done", run_id=run_id, annotator_id="original"
        )
        other_id = index.upsert_media(rel_path="media/nested/b.png")
        index.replace_media_class_counts(other_id, {("bbox", 1): 1})
    finally:
        index.close()
    dataset.archive_dataset_index()
    annotation.unlink()
    dataset.index_path.write_bytes(b"corrupt")

    restored = Dataset.open(dataset.path, allow_recovery=True)

    index = restored.get_index()
    try:
        media = index.get_media(media_id)
        assert media.annotation_count == 0
        assert media.annotation_status == "done"
        assert media.annotator_id == "original"
        assert media.current_run_id == run_id
        assert index.get_media(other_id).annotation_count == 1
        assert index.summary_stats().total_annotations == 1
        assert "media_class_counts" in index.dirty_archive_tables()
    finally:
        index.close()
    assert not annotation.exists()
    assert other_annotation.exists()


@pytest.mark.parametrize(
    "damage", ["invalid_jsonl", "unreadable_jsonl", "unknown_class", "orphan_jsonl"]
)
def test_invalid_annotation_recovery_preserves_previous_index(tmp_path, damage):
    dataset = _new_dataset(tmp_path)
    _media_id, annotation = _annotated_archive(dataset)
    if damage == "unreadable_jsonl":
        annotation.unlink()
        annotation.mkdir()
    elif damage == "invalid_jsonl":
        annotation.write_bytes(b"not-json\n")
    elif damage == "unknown_class":
        payload = orjson.loads(annotation.read_bytes())
        payload["class_id"] = 999
        annotation.write_bytes(orjson.dumps(payload) + b"\n")
    else:
        (dataset.annotations_dir / "orphan.png.jsonl").write_bytes(b"{}\n")
    dataset.index_path.write_bytes(b"corrupt")
    with pytest.raises(ValueError, match="(JSONL|recover media)"):
        Dataset.open(dataset.path, allow_recovery=True)
    assert dataset.index_path.read_bytes() == b"corrupt"


def test_deleted_media_without_jsonl_restores_with_zero_counts(tmp_path):
    dataset = _new_dataset(tmp_path)
    media_id, annotation = _annotated_archive(dataset)
    annotation.unlink()
    with closing(sqlite3.connect(dataset.index_path)) as connection, connection:
        connection.execute("UPDATE media SET is_deleted = 1 WHERE id = ?", (media_id,))
    dataset.archive_dataset_index()
    dataset.index_path.unlink()

    restored = Dataset.open(dataset.path, allow_recovery=True)
    index = restored.get_index()
    try:
        row = (
            index._get_connection()
            .execute(
                "SELECT m.is_deleted, "
                "COALESCE((SELECT SUM(count) FROM media_class_counts WHERE media_id = m.id), 0), "
                "m.annotation_status FROM media m WHERE m.id = ?",
                (media_id,),
            )
            .fetchone()
        )
        assert tuple(row) == (1, 0, "done")
        assert (
            index._get_connection()
            .execute(
                "SELECT COUNT(*) FROM media_class_counts WHERE media_id = ?",
                (media_id,),
            )
            .fetchone()[0]
            == 0
        )
    finally:
        index.close()


def test_deleted_media_survives_archive_recovery_and_restore(tmp_path):
    dataset = _new_dataset(tmp_path)
    media_id, annotation = _annotated_archive(dataset)
    original = annotation.read_bytes()
    index = dataset.get_index()
    try:
        image = dataset.resolve_media_path(index.get_media(media_id))
    finally:
        index.close()
    dataset.delete_image(image, media_id=media_id)
    dataset.archive_dataset_index()
    dataset.index_path.unlink()

    reopened = Dataset.open(dataset.path, allow_recovery=True)
    index = reopened.get_index()
    try:
        deleted = index.get_media(media_id, include_deleted=True)
        assert deleted is not None
        assert deleted.is_deleted
        assert deleted.annotation_count == 1
        assert deleted.annotation_status == "done"
        assert index.summary_stats().total_active_media == 0
    finally:
        index.close()
    assert annotation.read_bytes() == original
    assert reopened.restore_deleted_media(media_id) is False
    assert annotation.read_bytes() == original
    index = reopened.get_index()
    try:
        restored = index.get_media(media_id)
        assert restored is not None
        assert restored.annotation_count == 1
        assert restored.annotation_status == "done"
    finally:
        index.close()
