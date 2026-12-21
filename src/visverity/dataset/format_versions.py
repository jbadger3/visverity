"""Supported dataset and component format versions."""

from typing import NamedTuple


class ComponentVersions(NamedTuple):
    """Component formats required by a dataset format."""

    index_schema: int
    annotations: int
    compatible_index_schemas: tuple[int, ...]


DATASET_FORMATS = {
    1: ComponentVersions(
        index_schema=2, annotations=1, compatible_index_schemas=(1, 2)
    ),
    2: ComponentVersions(
        index_schema=2, annotations=1, compatible_index_schemas=(1, 2)
    ),
    3: ComponentVersions(index_schema=3, annotations=1, compatible_index_schemas=(3,)),
    4: ComponentVersions(index_schema=3, annotations=1, compatible_index_schemas=(3,)),
}
MIN_SUPPORTED_DATASET_FORMAT_VERSION = 4
DATASET_FORMAT_VERSION = 4
INDEX_SCHEMA_VERSION = DATASET_FORMATS[DATASET_FORMAT_VERSION].index_schema
DATASET_INDEX_FILENAME = "dataset_index.sqlite"
