from __future__ import annotations

from pathlib import Path
from shutil import copyfile
import sqlite3

import pytest

from visverity.annotation.types import AnnotationType
from visverity.dataset.domain import (
    DatasetQuery,
    SortDirection,
    SortKey,
    SplitFilter,
)
from visverity.projects.project_index import ProjectIndex


@pytest.fixture(scope="module")
def initialized_index_path(tmp_path_factory: pytest.TempPathFactory) -> Path:
    path = tmp_path_factory.mktemp("initialized-index") / "index.db"
    idx = ProjectIndex(path)
    idx.initialize()
    idx.close()
    return path


@pytest.fixture
def index(tmp_path: Path, initialized_index_path: Path):
    path = tmp_path / "index.db"
    copyfile(initialized_index_path, path)
    idx = ProjectIndex(path)
    yield idx
    idx.close()


def _add_media(
    index: ProjectIndex, rel_path: str, *, status: str = "unstarted", objects: int = 0
) -> int:
    media_id = index.upsert_media(rel_path=rel_path, width=10, height=10)
    if objects:
        index.replace_media_class_counts(media_id, {("caption", -1): objects})
    if status != "unstarted":
        index.set_annotation_state(media_id, status=status)
    return media_id


def _tag(index: ProjectIndex, media_id: int, tag: str) -> None:
    conn = index._get_connection()
    conn.execute("INSERT OR IGNORE INTO tags(name) VALUES (?)", (tag,))
    tag_id = conn.execute("SELECT id FROM tags WHERE name = ?", (tag,)).fetchone()[0]
    conn.execute(
        "INSERT INTO media_tags(media_id, tag_id) VALUES (?, ?)", (media_id, tag_id)
    )


def _class(index: ProjectIndex, media_id: int, name: str, count: int = 1) -> None:
    conn = index._get_connection()
    conn.execute("INSERT OR IGNORE INTO classes(name) VALUES (?)", (name,))
    class_id = conn.execute(
        "SELECT id FROM classes WHERE name = ?", (name,)
    ).fetchone()[0]
    conn.execute(
        "INSERT INTO media_class_counts(media_id, annotation_type, class_id, count) VALUES (?, 'bbox', ?, ?)",
        (media_id, class_id, count),
    )


def _ids(index: ProjectIndex, query: DatasetQuery, **kwargs) -> list[int]:
    return [record.id for record in index.query_media(query, **kwargs)]


def test_empty_query_returns_all_active_media_in_id_order(index: ProjectIndex) -> None:
    a = _add_media(index, "media/a.png")
    b = _add_media(index, "media/b.png")
    index.delete_media(b)

    assert _ids(index, DatasetQuery()) == [a]
    assert index.count_media(DatasetQuery()) == 1


def test_tag_assignment_is_transactional_and_validates_definitions(
    index: ProjectIndex,
) -> None:
    media_id = _add_media(index, "media/tagged.png")
    night = index.create_tag("  Night  ", "#123456")
    rain = index.create_tag("Rain")
    index.set_media_tags(media_id, frozenset({night}))
    with pytest.raises(sqlite3.IntegrityError):
        index.set_media_tags(media_id, frozenset({rain, 99999}))
    assert index.media_tag_ids(media_id) == frozenset({night})
    assert _ids(index, DatasetQuery(tags=("Night",))) == [media_id]
    with pytest.raises(ValueError, match="already exists"):
        index.create_tag("nIgHt")
    with pytest.raises(ValueError, match="required"):
        index.create_tag("   ")
    with pytest.raises(ValueError, match="color"):
        index.update_tag(night, "Night", "red")
    assert index.get_tag(night).color == "#123456"
    index.delete_media(media_id)
    with pytest.raises(ValueError, match="deleted"):
        index.set_media_tags(media_id, frozenset({rain}))
    assert index.media_tag_ids(media_id) == frozenset({night})


def test_tag_delete_and_restore_refresh_search_and_preserve_deleted_assignments(
    index: ProjectIndex,
) -> None:
    active = _add_media(index, "media/active.png")
    deleted = _add_media(index, "media/deleted.png")
    tag_id = index.create_tag("Nocturnal")
    for media_id in (active, deleted):
        index.set_media_tags(media_id, frozenset({tag_id}))
    index.delete_media(deleted)
    tag = index.get_tag(tag_id)
    assert tag is not None
    assignments = index.tag_media_ids(tag_id)
    assert assignments == (active, deleted)
    index.delete_tag(tag_id)
    assert _ids(index, DatasetQuery(search_text="Nocturnal")) == []
    assert index.media_tag_ids(active) == index.media_tag_ids(deleted) == frozenset()
    index.restore_tag(tag, assignments)
    assert _ids(index, DatasetQuery(search_text="Nocturnal")) == [active]
    assert index.media_tag_ids(deleted) == frozenset({tag_id})


def test_split_filters_include_unassigned_and_combine_with_search(
    index: ProjectIndex,
) -> None:
    train = _add_media(index, "media/train-dog.png")
    shared = _add_media(index, "media/shared-dog.png")
    test = _add_media(index, "media/test-cat.png")
    unassigned = _add_media(index, "media/unassigned-dog.png")
    deleted = _add_media(index, "media/deleted-dog.png")
    index.assign_media_split(train, "train")
    index.assign_media_split(shared, "train")
    index.assign_media_split(shared, "val")
    index.assign_media_split(test, "test")
    index.assign_media_split(deleted, "train")
    index.delete_media(deleted)

    assert _ids(index, DatasetQuery()) == [train, shared, test, unassigned]
    assert _ids(index, DatasetQuery(split=SplitFilter.TRAIN)) == [train, shared]
    assert _ids(index, DatasetQuery(split=SplitFilter.VAL)) == [shared]
    assert _ids(index, DatasetQuery(split=SplitFilter.TEST)) == [test]
    assert _ids(index, DatasetQuery(split=SplitFilter.UNASSIGNED)) == [unassigned]
    assert _ids(index, DatasetQuery(splits=(SplitFilter.TRAIN, SplitFilter.VAL))) == [
        shared,
    ]
    assert (
        _ids(index, DatasetQuery(splits=(SplitFilter.TEST, SplitFilter.UNASSIGNED)))
        == []
    )
    query = DatasetQuery(split=SplitFilter.TRAIN, search_text="shared")
    assert _ids(index, query) == [shared]
    assert index.count_media(query) == 1
    with_deleted = DatasetQuery(split=SplitFilter.TRAIN, include_deleted=True)
    assert _ids(index, with_deleted) == [train, shared, deleted]
    assert index.count_media(with_deleted, active_only=True) == 2


def test_annotation_class_pairs_and_archived_types(
    index: ProjectIndex,
) -> None:
    index.replace_classes(
        [{"id": 1, "name": "dog"}, {"id": 2, "name": "car"}, {"id": 3, "name": "old"}]
    )
    same = _add_media(index, "media/same.png")
    separate = _add_media(index, "media/separate.png")
    caption = _add_media(index, "media/caption.png")
    archived = _add_media(index, "media/archived.png")
    index.replace_media_class_counts(same, {("bbox", 1): 1})
    index.replace_media_class_counts(separate, {("mask", 1): 1, ("bbox", 2): 1})
    index.replace_media_class_counts(caption, {("mask", 1): 1, ("caption", -1): 1})
    index.replace_media_class_counts(archived, {("bbox", 3): 1})
    index.set_class_archived(3, True)

    same_annotation = DatasetQuery(
        class_ids=(1,), annotation_types=(AnnotationType.BBOX,)
    )
    assert _ids(index, same_annotation) == [same]
    assert index.count_media(same_annotation) == 1
    assert _ids(
        index,
        DatasetQuery(class_names=("dog",), annotation_types=(AnnotationType.BBOX,)),
    ) == [same]
    captions = DatasetQuery(class_ids=(1,), annotation_types=(AnnotationType.CAPTION,))
    assert _ids(index, captions) == []
    assert _ids(index, DatasetQuery(annotation_types=(AnnotationType.CAPTION,))) == [
        caption
    ]
    assert _ids(index, DatasetQuery(annotation_types=(AnnotationType.BBOX,))) == [
        same,
        separate,
    ]
    assert _ids(index, DatasetQuery(class_ids=(3,))) == []
    assert _ids(index, DatasetQuery(class_names=("old",))) == []
    assert (
        _ids(
            index,
            DatasetQuery(
                class_ids=(1, 2),
                annotation_types=(AnnotationType.BBOX, AnnotationType.CAPTION),
            ),
        )
        == []
    )
    index.set_class_archived(3, False)
    assert _ids(index, DatasetQuery(class_ids=(3,))) == [archived]


def test_archived_class_search_is_refreshed_and_preserves_path_and_tag_matches(
    index: ProjectIndex,
) -> None:
    index.replace_classes([{"id": 1, "name": "elephant"}])
    class_only = _add_media(index, "media/one.png")
    path = _add_media(index, "media/elephant.png")
    tag = _add_media(index, "media/three.png")
    deleted = _add_media(index, "media/deleted.png")
    for media_id in (class_only, path, tag, deleted):
        index.replace_media_class_counts(media_id, {("bbox", 1): 1})
    _tag(index, tag, "elephant")
    index.delete_media(deleted)
    index.set_class_archived(1, True)
    assert _ids(index, DatasetQuery(search_text="elephant")) == [path, tag]
    assert _ids(index, DatasetQuery(search_text="elephant", include_deleted=True)) == [
        path,
        tag,
    ]
    index.set_class_archived(1, False)
    assert set(_ids(index, DatasetQuery(search_text="elephant"))) == {
        class_only,
        path,
        tag,
    }
    assert _ids(index, DatasetQuery(search_text="elephant", deleted_only=True)) == [
        deleted
    ]


def test_deleted_only_and_active_export_are_disjoint(index: ProjectIndex) -> None:
    active = _add_media(index, "media/active.png")
    deleted = _add_media(index, "media/deleted.png")
    index.delete_media(deleted)
    assert _ids(index, DatasetQuery(deleted_only=True)) == [deleted]
    assert _ids(index, DatasetQuery(include_deleted=True)) == [active, deleted]
    assert index.count_media(DatasetQuery(deleted_only=True), active_only=True) == 0


def test_existing_index_rebuilds_legacy_fts_without_changing_tracked_data(
    index: ProjectIndex,
) -> None:
    index.replace_classes([{"id": 1, "name": "elephant"}])
    media_id = _add_media(index, "media/image.png")
    index.replace_media_class_counts(media_id, {("bbox", 1): 1})
    index.set_class_archived(1, True)
    conn = index._get_connection()
    for name in ("trg_media_fts_after_insert", "trg_media_fts_after_update"):
        sql = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'trigger' AND name = ?", (name,)
        ).fetchone()[0]
        conn.execute(f"DROP TRIGGER {name}")
        conn.execute(sql.replace(" AND c.is_archived = 0", ""))
    conn.execute("DROP TRIGGER trg_classes_after_archive_update")
    conn.execute("UPDATE media SET updated_at = updated_at WHERE id = ?", (media_id,))
    assert _ids(index, DatasetQuery(search_text="elephant")) == [media_id]
    dirty_before = index.dirty_archive_tables()

    index.close()
    index.initialize()

    assert _ids(index, DatasetQuery(search_text="elephant")) == []
    assert index.dirty_archive_tables() == dirty_before
    index.set_class_archived(1, False)
    assert _ids(index, DatasetQuery(search_text="elephant")) == [media_id]


def test_available_annotation_types_ignore_deleted_media_and_archived_classes(
    index: ProjectIndex,
) -> None:
    index.replace_classes([{"id": 1, "name": "active"}, {"id": 2, "name": "archived"}])
    active = _add_media(index, "media/active.png")
    deleted = _add_media(index, "media/deleted.png")
    index.replace_media_class_counts(
        active, {("bbox", 1): 1, ("caption", -1): 1, ("polygon", 2): 1}
    )
    index.replace_media_class_counts(deleted, {("keypoints", 1): 1})
    index.set_class_archived(2, True)
    index.delete_media(deleted)

    assert index.available_annotation_types() == {
        AnnotationType.BBOX,
        AnnotationType.CAPTION,
    }

    index.set_class_archived(2, False)
    assert index.available_annotation_types() == {
        AnnotationType.BBOX,
        AnnotationType.CAPTION,
        AnnotationType.POLYGON,
    }


@pytest.mark.parametrize("show_deleted", [False, True])
def test_active_only_preserves_search_semantics_and_scopes_export_tasks(
    index: ProjectIndex, show_deleted: bool
) -> None:
    index.replace_classes([{"id": 1, "name": "vehicle"}])
    match = _add_media(index, "media/first.png")
    deleted = _add_media(index, "media/second.png")
    excluded = _add_media(index, "media/third.png")
    for media_id in (match, deleted, excluded):
        _tag(index, media_id, "street")
    index.replace_media_class_counts(match, {("bbox", 1): 1})
    index.replace_media_class_counts(deleted, {("caption", -1): 1})
    index.replace_media_class_counts(excluded, {("polygon", 1): 1})
    index.delete_media(deleted)
    query = DatasetQuery(
        search_text="street",
        media_ids=(match, deleted),
        include_deleted=show_deleted,
    )

    assert index.count_media(query, active_only=True) == 1
    assert [row.id for row in index.query_media(query, active_only=True)] == [match]
    assert index.available_annotation_types(query) == {AnnotationType.BBOX}


def test_logical_path_conflicts_include_archived_media_across_batches(
    index: ProjectIndex,
) -> None:
    _add_media(index, "media/train/images/dog.jpg")
    archived = _add_media(index, "media/val/images/cat.jpg")
    index.delete_media(archived)
    paths = [f"unrelated/{number}.jpg" for number in range(1_100)]
    paths += ["train/images/dog.jpg", "val/images/cat.jpg", "train/images/dog.jpg"]

    assert index.find_logical_path_conflicts(paths) == {
        "train/images/dog.jpg",
        "val/images/cat.jpg",
    }
    assert index.find_logical_path_conflicts([]) == set()


def test_logical_paths_can_repeat_with_distinct_storage_paths(
    index: ProjectIndex,
) -> None:
    _add_media(index, "media/train/images/dog.jpg")

    index._get_connection().execute(
        "INSERT INTO media(rel_path, import_id, logical_path, is_linked) "
        "VALUES (?, ?, ?, 1)",
        (
            "train/images/dog.jpg",
            "6e20f02f-553f-4efb-81b7-12bf36052ef8",
            "train/images/dog.jpg",
        ),
    )
    with pytest.raises(ValueError, match="Ambiguous"):
        index.find_media_by_logical_path("train/images/dog.jpg")


def test_shared_classes_preserve_metadata(index: ProjectIndex) -> None:
    index.replace_classes([{"id": 1, "name": "person", "custom": "kept"}])
    index.replace_classes([{"id": 1, "name": "person", "color": "#fff"}])
    assert index.list_classes()[0].to_dict()["custom"] == "kept"


def test_replace_classes_commits_once(index: ProjectIndex) -> None:
    statements = []
    index._get_connection().set_trace_callback(statements.append)
    classes = [
        {"id": class_id, "name": f"Class {class_id}", "color": "#123456"}
        for class_id in range(1, 257)
    ]

    index.replace_classes(classes)

    assert statements.count("BEGIN TRANSACTION") == 1
    assert statements.count("COMMIT") == 1
    assert len(index.list_classes()) == 256


def test_replace_classes_rolls_back_partial_updates(index: ProjectIndex) -> None:
    index.replace_classes([{"id": 1, "name": "Original", "color": "#123456"}])
    original = index.list_classes()

    with pytest.raises(ValueError):
        index.replace_classes(
            [
                {"id": 1, "name": "Changed", "color": "#654321"},
                {"id": "invalid", "name": "Invalid"},
            ]
        )

    assert index.list_classes() == original
    assert not index._get_connection().in_transaction


def test_replace_classes_respects_outer_transaction(index: ProjectIndex) -> None:
    statements = []
    connection = index._get_connection()
    connection.set_trace_callback(statements.append)

    with index.transaction():
        index.replace_classes([{"id": 1, "name": "First"}])
        assert connection.in_transaction
        assert "COMMIT" not in statements

    assert statements.count("BEGIN TRANSACTION") == 1
    assert statements.count("COMMIT") == 1


def test_update_class_colors_only_changes_class_rows(index: ProjectIndex) -> None:
    index.replace_classes(
        [
            {"id": 1, "name": "Person", "color": "#123456", "extra": "retained"},
            {"id": 2, "name": "Car", "color": "#654321"},
        ]
    )
    media_id = _add_media(index, "media/a.png")
    index.replace_media_class_counts(media_id, {("bbox", 1): 1, ("bbox", 2): 1})
    connection = index._get_connection()
    before = connection.total_changes
    statements = []
    connection.set_trace_callback(statements.append)

    index.update_class_colors({1: "#FF0000", 2: "#00FF00"})

    assert connection.total_changes - before == 2
    assert statements.count("COMMIT") == 1
    assert [(entry.name, entry.color) for entry in index.list_classes()] == [
        ("Person", "#FF0000"),
        ("Car", "#00FF00"),
    ]
    payload = connection.execute(
        "SELECT json_extract(jsondata, '$.color'), json_extract(jsondata, '$.extra') FROM classes WHERE id = 1"
    ).fetchone()
    assert tuple(payload) == ("#FF0000", "retained")
    assert _ids(index, DatasetQuery(search_text="Person")) == [media_id]
    assert index.get_media(media_id).object_count == 2

    before = connection.total_changes
    index.update_class_colors({1: "#FF0000", 2: "#00FF00"})
    assert connection.total_changes == before


def test_paging_has_no_gaps_or_duplicates(index: ProjectIndex) -> None:
    ids = [_add_media(index, f"media/{i:02d}.png") for i in range(7)]

    pages = [
        _ids(index, DatasetQuery(), limit=3, offset=offset) for offset in (0, 3, 6)
    ]

    assert [i for page in pages for i in page] == ids


def test_status_and_min_object_count_filters(index: ProjectIndex) -> None:
    _add_media(index, "media/a.png")
    done = _add_media(index, "media/b.png", status="done", objects=3)
    _add_media(index, "media/c.png", status="done", objects=1)

    assert _ids(index, DatasetQuery(statuses=("done",), min_object_count=2)) == [done]
    assert index.count_media(DatasetQuery(statuses=("done",))) == 2


def test_tag_and_class_filters_require_every_value(index: ProjectIndex) -> None:
    a = _add_media(index, "media/a.png")
    b = _add_media(index, "media/b.png")
    c = _add_media(index, "media/c.png")
    for media_id, tag in ((a, "night"), (a, "rain"), (b, "rain"), (c, "day")):
        _tag(index, media_id, tag)
    _class(index, a, "car")
    _class(index, b, "cat")
    _class(index, c, "car")

    # Multi-tag membership must not duplicate rows.
    assert _ids(index, DatasetQuery(tags=("night", "rain"))) == [a]
    assert index.count_media(DatasetQuery(tags=("night", "rain"))) == 1
    assert _ids(index, DatasetQuery(class_names=("car",))) == [a, c]
    assert _ids(index, DatasetQuery(class_names=("car",), tags=("rain",))) == [a]
    assert _ids(index, DatasetQuery(class_names=("car", "cat"))) == []
    _class(index, a, "cat")
    assert _ids(index, DatasetQuery(class_names=("car", "cat"))) == [a]


def test_multiple_class_and_type_filters_require_each_pair(
    index: ProjectIndex,
) -> None:
    index.replace_classes([{"id": 1, "name": "dog"}, {"id": 2, "name": "cat"}])
    complete = _add_media(index, "media/complete.png")
    separate = _add_media(index, "media/separate.png")
    index.replace_media_class_counts(
        complete,
        {("bbox", 1): 1, ("mask", 1): 1, ("bbox", 2): 1, ("mask", 2): 1},
    )
    index.replace_media_class_counts(separate, {("bbox", 1): 1, ("mask", 2): 1})
    query = DatasetQuery(
        class_ids=(1, 2),
        annotation_types=(AnnotationType.BBOX, AnnotationType.MASK),
    )
    assert _ids(index, query) == [complete]
    assert index.count_media(query) == 1
    assert _ids(index, DatasetQuery(class_ids=(1, 2))) == [complete, separate]
    assert _ids(
        index, DatasetQuery(annotation_types=(AnnotationType.BBOX, AnnotationType.MASK))
    ) == [complete, separate]


def test_explicit_active_and_deleted_filters_have_no_matches(
    index: ProjectIndex,
) -> None:
    _add_media(index, "media/active.png")
    deleted = _add_media(index, "media/deleted.png")
    index.delete_media(deleted)
    query = DatasetQuery(active_only=True, deleted_only=True)
    assert _ids(index, query) == []
    assert index.count_media(query) == 0


def test_search_matches_filename_path_and_tags_with_prefix(index: ProjectIndex) -> None:
    a = _add_media(index, "street/frame_001.png")
    b = _add_media(index, "park/dog.png")
    _tag(index, b, "sunny")

    assert _ids(index, DatasetQuery(search_text="fram")) == [a]
    assert _ids(index, DatasetQuery(search_text="park")) == [b]
    assert _ids(index, DatasetQuery(search_text="sunny")) == [b]
    assert index.count_media(DatasetQuery(search_text="sunny")) == 1


def test_search_matches_substrings_and_short_tokens(index: ProjectIndex) -> None:
    a = _add_media(index, "media/sa_223750.jpg")
    _add_media(index, "media/other.jpg")

    assert _ids(index, DatasetQuery(search_text="750")) == [a]
    assert _ids(index, DatasetQuery(search_text="223")) == [a]
    assert _ids(index, DatasetQuery(search_text="SA_2237")) == [a]
    assert _ids(index, DatasetQuery(search_text="sa")) == [a]
    assert _ids(index, DatasetQuery(search_text="7_")) == []
    assert index.count_media(DatasetQuery(search_text="750")) == 1


def test_search_matches_class_names_and_tracks_count_changes(
    index: ProjectIndex,
) -> None:
    a = _add_media(index, "media/a.png")
    b = _add_media(index, "media/b.png")
    index.replace_classes([{"id": 1, "name": "person"}, {"id": 2, "name": "bicycle"}])

    index.replace_media_class_counts(a, {("bbox", 1): 2, ("bbox", 2): 1})
    index.replace_media_class_counts(b, {("bbox", 2): 1})

    assert _ids(index, DatasetQuery(search_text="person")) == [a]
    assert sorted(_ids(index, DatasetQuery(search_text="bicycle"))) == [a, b]

    index.replace_media_class_counts(a, {("bbox", 2): 1})
    assert _ids(index, DatasetQuery(search_text="person")) == []
    assert index.get_media(a).object_count == 1


def test_class_rename_and_class_save_refresh_search_without_losing_counts(
    index: ProjectIndex,
) -> None:
    a = _add_media(index, "media/a.png")
    index.replace_classes([{"id": 1, "name": "person"}])
    index.replace_media_class_counts(a, {("bbox", 1): 1})

    index.replace_classes([{"id": 1, "name": "pedestrian"}, {"id": 2, "name": "dog"}])

    assert _ids(index, DatasetQuery(search_text="person")) == []
    assert _ids(index, DatasetQuery(search_text="pedestrian")) == [a]
    assert _ids(index, DatasetQuery(class_names=("pedestrian",))) == [a]


def test_unknown_class_ids_are_rejected_when_replacing_counts(
    index: ProjectIndex,
) -> None:
    a = _add_media(index, "media/a.png")

    with pytest.raises(sqlite3.IntegrityError):
        index.replace_media_class_counts(a, {("bbox", 99): 2})
    assert index.get_media(a).annotation_count == 0


def test_search_excludes_soft_deleted_media(index: ProjectIndex) -> None:
    a = _add_media(index, "media/gone.png")
    index.delete_media(a)

    assert _ids(index, DatasetQuery(search_text="gone")) == []


def test_search_combines_with_filters(index: ProjectIndex) -> None:
    _add_media(index, "media/car_a.png")
    done = _add_media(index, "media/car_b.png", status="done", objects=1)

    assert _ids(index, DatasetQuery(search_text="car", statuses=("done",))) == [done]


@pytest.mark.parametrize(
    "text", ['"', "*", "-", "AND", "a:b", 'foo"bar', "((", "NEAR("]
)
def test_hostile_search_text_does_not_raise(index: ProjectIndex, text: str) -> None:
    _add_media(index, "media/a.png")

    index.query_media(DatasetQuery(search_text=text))
    index.count_media(DatasetQuery(search_text=text))


def test_punctuation_only_search_is_ignored(index: ProjectIndex) -> None:
    a = _add_media(index, "media/a.png")

    assert _ids(index, DatasetQuery(search_text="***")) == [a]


def test_media_ids_query_preserves_order_and_pages(index: ProjectIndex) -> None:
    a = _add_media(index, "media/a.png")
    b = _add_media(index, "media/b.png")
    c = _add_media(index, "media/c.png")

    query = DatasetQuery.from_ids([c, a, 9999, b])

    assert _ids(index, query) == [c, a, b]
    assert _ids(index, query, limit=2, offset=1) == [a, b]
    assert index.count_media(query) == 3
    assert _ids(index, DatasetQuery.from_ids([])) == []


def test_sort_by_filename_and_object_count(index: ProjectIndex) -> None:
    b = _add_media(index, "z/b.png", objects=1, status="done")
    a = _add_media(index, "y/a.png", objects=5, status="done")

    assert _ids(index, DatasetQuery(sort_key=SortKey.FILENAME)) == [a, b]
    assert _ids(
        index,
        DatasetQuery(sort_key=SortKey.OBJECT_COUNT, sort_direction=SortDirection.DESC),
    ) == [a, b]


def test_relevance_sort_ranks_better_matches_first(index: ProjectIndex) -> None:
    weak = _add_media(index, "media/weak.png")
    strong = _add_media(index, "cat/cat_cat.png")
    _tag(index, strong, "cat")

    assert _ids(index, DatasetQuery(search_text="cat"))[0] == strong
    assert _ids(index, DatasetQuery(search_text="cat", sort_key=SortKey.RELEVANCE)) == [
        strong
    ]
    assert weak not in _ids(index, DatasetQuery(search_text="cat"))
