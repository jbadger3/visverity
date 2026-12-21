"""Format-independent source records consumed by the import writer."""

from __future__ import annotations

from collections.abc import Hashable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from visverity.annotation.types import Annotation


@dataclass(frozen=True)
class ImportImage:
    """Format-independent image work item consumed by the import coordinator.

    Source paths must resolve to the same file within the import source root.
    For copied media, the logical path after its first component must equal the
    source-relative path so source matching can recover the original location.
    """

    source_path: Path
    logical_path: str
    source_relative_path: str
    annotation_key: Hashable | None = None
    width: int | None = None
    height: int | None = None


@dataclass(frozen=True)
class ImportClass:
    """A source class and the metadata to retain when adding it to a dataset.

    The ``keypoints`` metadata field contains ordered point names; ``skeleton``
    contains optional 1-based point-index pairs.
    """

    source_id: int
    name: str
    color: str | None = None
    metadata: Mapping[str, Any] = field(default_factory=dict)


class ImportSource(Protocol):
    """Provide classes and translate one image's annotations on demand.

    Implementations must not mutate source records during translation. Image
    discovery and file-to-label matching are format-specific and produce
    :class:`ImportImage` work items for the shared coordinator.
    """

    @property
    def classes(self) -> Sequence[ImportClass]: ...

    def annotations_for_image(
        self,
        source_image_id: Hashable,
        dataset_image_id: int,
        class_ids: Mapping[int, int],
    ) -> Iterable[Annotation]:
        """Yield translated annotations in source order."""
        ...
