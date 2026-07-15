from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Iterable


class DatasetSliceKind(str, Enum):
    """Kinds of slice filters that can be applied to the workspace dataset."""

    MIRROR_ALL = "mirror_all"
    ID_SUBSET = "id_subset"
    PREDICATE_KEY = "predicate_key"


@dataclass(frozen=True, slots=True)
class DatasetSlice:
    """Immutable description of an active workspace slice."""

    kind: DatasetSliceKind = DatasetSliceKind.MIRROR_ALL
    media_ids: tuple[int, ...] = ()
    predicate_key: str | None = None

    def __post_init__(self) -> None:
        if self.kind is DatasetSliceKind.MIRROR_ALL:
            if self.media_ids or self.predicate_key is not None:
                raise ValueError("Mirror-all slice cannot define media_ids or predicate_key")
            return

        if self.kind is DatasetSliceKind.ID_SUBSET:
            if self.predicate_key is not None:
                raise ValueError("ID-subset slice cannot define predicate_key")
            return

        if self.kind is DatasetSliceKind.PREDICATE_KEY and not self.predicate_key:
            raise ValueError("Predicate-key slice requires a non-empty predicate_key")

    @classmethod
    def mirror_all(cls) -> DatasetSlice:
        return cls(kind=DatasetSliceKind.MIRROR_ALL)

    @classmethod
    def id_subset(cls, media_ids: Iterable[int]) -> DatasetSlice:
        # Preserve incoming order while removing duplicates.
        deduped_ids = tuple(dict.fromkeys(int(media_id) for media_id in media_ids))
        return cls(kind=DatasetSliceKind.ID_SUBSET, media_ids=deduped_ids)

    @classmethod
    def predicate(cls, predicate_key: str) -> DatasetSlice:
        normalized_key = predicate_key.strip()
        return cls(kind=DatasetSliceKind.PREDICATE_KEY, predicate_key=normalized_key)


@dataclass(frozen=True, slots=True)
class DatasetMediaItem:
    """Immutable media row payload used by list/proxy consumers."""

    media_id: int
    absolute_path: Path
    rel_path: str | None = None
    source_path: str | None = None
    display_name: str = ""
    width: int | None = None
    height: int | None = None
    status: str | None = None

    def __post_init__(self) -> None:
        absolute_path = Path(self.absolute_path)
        object.__setattr__(self, "absolute_path", absolute_path)

        if not self.display_name:
            object.__setattr__(self, "display_name", absolute_path.name)


@dataclass(frozen=True, slots=True)
class DatasetAnnotationsSnapshot:
    """Immutable selected-media annotation payload returned by a provider."""

    media_id: int
    media_path: Path
    annotation_path: Path | None = None
    image_info: dict[str, Any] | None = None
    annotations: tuple[dict[str, Any], ...] = field(default_factory=tuple)
    source_revision: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "media_path", Path(self.media_path))

        annotation_path = self.annotation_path
        if annotation_path is not None:
            object.__setattr__(self, "annotation_path", Path(annotation_path))

        if self.image_info is not None:
            object.__setattr__(self, "image_info", dict(self.image_info))

        object.__setattr__(
            self,
            "annotations",
            tuple(dict(annotation) for annotation in self.annotations),
        )
