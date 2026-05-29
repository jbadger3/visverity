from __future__ import annotations

from visverity.annotation.annotation_cache_service import (
    ensure_annotation_render_cache,
    rebuild_annotation_render_cache,
    update_cached_annotation_entry,
)
from visverity.app_state import AppState


def _annotation(annotation_id: int, x: float = 0.0, y: float = 0.0) -> dict[str, object]:
    return {
        "id": annotation_id,
        "category_id": 1,
        "bbox": [x, y, 10.0, 5.0],
    }


def test_rebuild_annotation_render_cache_populates_state() -> None:
    app_state = AppState()
    app_state.project.selected_image_annotations = [_annotation(1), _annotation(2, x=5.0)]

    entries = rebuild_annotation_render_cache(app_state)

    assert entries == app_state.project.annotation_render_entries
    assert len(entries) == 2
    assert app_state.project.annotation_render_index_by_key == {"id:1": 0, "id:2": 1}


def test_ensure_annotation_render_cache_returns_empty_when_rebuild_disabled() -> None:
    app_state = AppState()
    app_state.project.selected_image_annotations = [_annotation(1)]
    app_state.project.annotation_render_entries = None
    app_state.project.annotation_render_index_by_key = None

    entries = ensure_annotation_render_cache(app_state, allow_rebuild=False)

    assert entries == []
    assert app_state.project.annotation_render_entries is None
    assert app_state.project.annotation_render_index_by_key is None


def test_ensure_annotation_render_cache_rebuilds_when_missing() -> None:
    app_state = AppState()
    app_state.project.selected_image_annotations = [_annotation(1)]

    entries = ensure_annotation_render_cache(app_state)

    assert len(entries) == 1
    assert app_state.project.annotation_render_index_by_key == {"id:1": 0}


def test_update_cached_annotation_entry_updates_entry_and_rekeys_map() -> None:
    app_state = AppState()
    app_state.project.selected_image_annotations = [_annotation(1)]
    rebuild_annotation_render_cache(app_state)

    updated = _annotation(99, x=3.0, y=4.0)
    update_cached_annotation_entry(app_state, "id:1", updated, 1)

    entries = app_state.project.annotation_render_entries or []
    assert len(entries) == 1
    assert entries[0]["annotation_id"] == "99"
    assert entries[0]["bbox"] == (3.0, 4.0, 10.0, 5.0)
    assert app_state.project.annotation_render_index_by_key == {"id:99": 0}


def test_update_cached_annotation_entry_rebuilds_on_cache_miss() -> None:
    app_state = AppState()
    app_state.project.selected_image_annotations = [_annotation(2)]
    app_state.project.annotation_render_entries = [{"annotation_key": "id:stale"}]
    app_state.project.annotation_render_index_by_key = {"id:missing": 0}

    update_cached_annotation_entry(app_state, "id:not-present", _annotation(42), 1)

    entries = app_state.project.annotation_render_entries or []
    assert len(entries) == 1
    assert entries[0]["annotation_key"] == "id:2"
    assert app_state.project.annotation_render_index_by_key == {"id:2": 0}
