from __future__ import annotations

from typing import Any

from visverity.annotation.types import Annotation
from visverity.app_support import performance_trace as perf
from visverity.annotation.shared.transform_utils import (
    build_annotation_render_cache_from_annotations,
    build_annotation_render_entry,
)


class AnnotationCache:
    """Owns the annotation render cache entries and lookup index."""

    def __init__(self) -> None:
        self.entries: list[dict[str, Any]] | None = None
        self.index_by_key: dict[str, int] | None = None

    def set(self, entries: list[dict[str, Any]], index_by_key: dict[str, int]) -> None:
        self.entries = entries
        self.index_by_key = index_by_key

    def clear(self) -> None:
        self.entries = None
        self.index_by_key = None

    def snapshot(self) -> tuple[list[dict[str, Any]] | None, dict[str, int] | None]:
        return self.entries, self.index_by_key

    def rebuild(self, annotations: list[Annotation]) -> list[dict[str, Any]]:
        with perf.span("annotation_cache.rebuild", annotation_count=len(annotations)):
            entries, entry_by_key = build_annotation_render_cache_from_annotations(
                annotations
            )
        self.set(entries, entry_by_key)
        return entries

    def ensure(
        self, annotations: list[Annotation], allow_rebuild: bool = True
    ) -> list[dict[str, Any]]:
        if self.entries is None or self.index_by_key is None:
            if not allow_rebuild:
                return []
            return self.rebuild(annotations)
        return self.entries

    def update_entry(
        self,
        *,
        annotation_key: str,
        annotation: Annotation,
        index_1based: int,
        annotations: list[Annotation],
    ) -> None:
        entries = self.ensure(annotations, allow_rebuild=True)
        index_map = self.index_by_key or {}
        cache_index = index_map.get(annotation_key)
        if cache_index is None or cache_index < 0 or cache_index >= len(entries):
            self.rebuild(annotations)
            return

        entries[cache_index] = build_annotation_render_entry(annotation, index_1based)
        # Key can change if annotation id changed; keep lookup map in sync.
        self.index_by_key = {
            entry["annotation_key"]: idx for idx, entry in enumerate(entries)
        }
