from __future__ import annotations

from dataclasses import dataclass, field, replace
from enum import Enum
from pathlib import Path
from typing import Any, Iterable

from visverity.annotation.types import Annotation, AnnotationType
from visverity.projects.index_models import MediaRecord


class SortKey(str, Enum):
    """Single-valued sort keys; multi-membership keys (class, tag) are not supported yet."""

    ID = "id"
    FILENAME = "filename"
    STATUS = "status"
    ANNOTATION_COUNT = "annotation_count"
    OBJECT_COUNT = "object_count"
    UPDATED_AT = "updated_at"
    RELEVANCE = "relevance"


class SortDirection(str, Enum):
    ASC = "asc"
    DESC = "desc"


class SplitFilter(str, Enum):
    TRAIN = "train"
    VAL = "val"
    TEST = "test"
    UNASSIGNED = "unassigned"


def _clean_strings(values: Iterable[str]) -> tuple[str, ...]:
    cleaned = (value.strip() for value in values)
    return tuple(dict.fromkeys(value for value in cleaned if value))


@dataclass(frozen=True, slots=True)
class DatasetQuery:
    """Require every filter, with each selected class/type pair on an annotation."""

    search_text: str | None = None
    statuses: tuple[str, ...] = ()
    class_names: tuple[str, ...] = ()
    tags: tuple[str, ...] = ()
    min_annotation_count: int | None = None
    min_object_count: int | None = None
    media_ids: tuple[int, ...] | None = None
    sort_key: SortKey | None = None
    sort_direction: SortDirection = SortDirection.ASC
    include_deleted: bool = False
    split: SplitFilter | None = None
    deleted_only: bool = False
    class_ids: tuple[int, ...] = ()
    annotation_types: tuple[AnnotationType, ...] = ()
    splits: tuple[SplitFilter, ...] = ()
    active_only: bool = False

    def __post_init__(self) -> None:
        search_text = (self.search_text or "").strip()
        object.__setattr__(self, "search_text", search_text or None)
        object.__setattr__(self, "statuses", _clean_strings(self.statuses))
        object.__setattr__(self, "class_names", _clean_strings(self.class_names))
        object.__setattr__(self, "tags", _clean_strings(self.tags))
        if self.include_deleted and self.deleted_only:
            raise ValueError("Choose either all media or deleted media only")
        object.__setattr__(self, "class_ids", tuple(dict.fromkeys(self.class_ids)))
        object.__setattr__(
            self,
            "annotation_types",
            tuple(
                dict.fromkeys(AnnotationType(value) for value in self.annotation_types)
            ),
        )
        if self.split is not None:
            object.__setattr__(self, "split", SplitFilter(self.split))
        object.__setattr__(
            self,
            "splits",
            tuple(dict.fromkeys(SplitFilter(value) for value in self.splits)),
        )
        if self.split is not None and self.splits:
            raise ValueError("Choose either split or splits, not both")
        if self.min_annotation_count is not None and self.min_object_count is not None:
            raise ValueError("Specify only one annotation count filter")
        if self.media_ids is not None:
            # Preserve incoming order while removing duplicates.
            object.__setattr__(
                self, "media_ids", tuple(dict.fromkeys(int(i) for i in self.media_ids))
            )
        if self.sort_key is not None:
            object.__setattr__(self, "sort_key", SortKey(self.sort_key))
        object.__setattr__(self, "sort_direction", SortDirection(self.sort_direction))
        if self.sort_key is SortKey.RELEVANCE and self.search_text is None:
            raise ValueError("Relevance sort requires search_text")

    @classmethod
    def from_ids(cls, media_ids: Iterable[int]) -> DatasetQuery:
        return cls(media_ids=tuple(media_ids))

    def with_changes(self, **changes: Any) -> DatasetQuery:
        if "split" in changes and "splits" not in changes:
            changes["splits"] = ()
        elif "splits" in changes and "split" not in changes:
            changes["split"] = None
        return replace(self, **changes)


@dataclass(frozen=True, slots=True)
class DatasetMediaItem:
    """Immutable media row payload used by list/proxy consumers."""

    media_id: int
    absolute_path: Path | None
    rel_path: str | None = None
    display_name: str = ""
    width: int | None = None
    height: int | None = None
    status: str | None = None
    import_id: str | None = None
    is_linked: bool = False
    is_deleted: bool = False

    def __post_init__(self) -> None:
        absolute_path = (
            Path(self.absolute_path) if self.absolute_path is not None else None
        )
        object.__setattr__(self, "absolute_path", absolute_path)

        if not self.display_name:
            if absolute_path is not None:
                object.__setattr__(self, "display_name", absolute_path.name)
            elif self.rel_path:
                object.__setattr__(self, "display_name", Path(self.rel_path).name)


@dataclass(frozen=True, slots=True)
class DatasetAnnotationsSnapshot:
    """Immutable selected-media annotation payload returned by a provider."""

    media_id: int
    media_path: Path | None
    annotation_path: Path | None = None
    image_info: MediaRecord | None = None
    annotations: tuple[Annotation, ...] = field(default_factory=tuple)
    source_revision: str | None = None

    def __post_init__(self) -> None:
        if self.media_path is not None:
            object.__setattr__(self, "media_path", Path(self.media_path))

        annotation_path = self.annotation_path
        if annotation_path is not None:
            object.__setattr__(self, "annotation_path", Path(annotation_path))

        object.__setattr__(
            self,
            "annotations",
            tuple(self.annotations),
        )
