from __future__ import annotations

from visverity.annotation.annotation_cache import AnnotationCache
from visverity.annotation.types import BBoxAnnotation


def _annotation(annotation_id: int, x: float = 0.0, y: float = 0.0) -> BBoxAnnotation:
    return BBoxAnnotation(
        id=annotation_id,
        class_id=1,
        bbox=(x, y, 10.0, 5.0),
    )


def test_rebuild_annotation_render_cache_populates_state() -> None:
    cache = AnnotationCache()
    annotations = [_annotation(1), _annotation(2, x=5.0)]

    entries = cache.rebuild(annotations)
    cached_entries, cached_index = cache.snapshot()

    assert entries == cached_entries
    assert len(entries) == 2
    assert cached_index == {"id:1": 0, "id:2": 1}


def test_ensure_annotation_render_cache_returns_empty_when_rebuild_disabled() -> None:
    cache = AnnotationCache()
    annotations = [_annotation(1)]
    cache.clear()

    entries = cache.ensure(annotations, allow_rebuild=False)
    cached_entries, cached_index = cache.snapshot()

    assert entries == []
    assert cached_entries is None
    assert cached_index is None


def test_ensure_annotation_render_cache_rebuilds_when_missing() -> None:
    cache = AnnotationCache()
    annotations = [_annotation(1)]

    entries = cache.ensure(annotations)
    _, cached_index = cache.snapshot()

    assert len(entries) == 1
    assert cached_index == {"id:1": 0}


def test_update_cached_annotation_entry_updates_entry_and_rekeys_map() -> None:
    cache = AnnotationCache()
    annotations = [_annotation(1)]
    cache.rebuild(annotations)

    updated = _annotation(99, x=3.0, y=4.0)
    cache.update_entry(
        annotation_key="id:1",
        annotation=updated,
        index_1based=1,
        annotations=annotations,
    )

    entries, index_map = cache.snapshot()
    entries = entries or []
    assert len(entries) == 1
    assert entries[0]["annotation_id"] == "99"
    assert entries[0]["bbox"] == (3.0, 4.0, 10.0, 5.0)
    assert index_map == {"id:99": 0}


def test_update_cached_annotation_entry_rebuilds_on_cache_miss() -> None:
    cache = AnnotationCache()
    annotations = [_annotation(2)]
    cache.set(
        [{"annotation_key": "id:stale"}],
        {"id:missing": 0},
    )

    cache.update_entry(
        annotation_key="id:not-present",
        annotation=_annotation(42),
        index_1based=1,
        annotations=annotations,
    )

    entries, index_map = cache.snapshot()
    entries = entries or []
    assert len(entries) == 1
    assert entries[0]["annotation_key"] == "id:2"
    assert index_map == {"id:2": 0}
