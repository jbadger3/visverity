from __future__ import annotations

from pathlib import Path
from shutil import copyfile
import sqlite3

import pytest

from visverity.dataset.domain import DatasetQuery, SortDirection, SortKey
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


def test_tag_and_class_filters_are_or_within_and_across(index: ProjectIndex) -> None:
    a = _add_media(index, "media/a.png")
    b = _add_media(index, "media/b.png")
    c = _add_media(index, "media/c.png")
    for media_id, tag in ((a, "night"), (a, "rain"), (b, "rain"), (c, "day")):
        _tag(index, media_id, tag)
    _class(index, a, "car")
    _class(index, b, "cat")
    _class(index, c, "car")

    # Multi-tag membership must not duplicate rows.
    assert _ids(index, DatasetQuery(tags=("night", "rain"))) == [a, b]
    assert index.count_media(DatasetQuery(tags=("night", "rain"))) == 2
    assert _ids(index, DatasetQuery(class_names=("car",))) == [a, c]
    assert _ids(index, DatasetQuery(class_names=("car",), tags=("rain",))) == [a]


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
