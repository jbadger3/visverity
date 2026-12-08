"""Supported project and component format versions."""

from typing import NamedTuple


class ComponentVersions(NamedTuple):
    """Component formats required by a project format."""

    index_schema: int
    annotations: int
    compatible_index_schemas: tuple[int, ...]


PROJECT_FORMATS = {
    1: ComponentVersions(
        index_schema=2, annotations=1, compatible_index_schemas=(1, 2)
    ),
    2: ComponentVersions(
        index_schema=2, annotations=1, compatible_index_schemas=(1, 2)
    ),
    3: ComponentVersions(
        index_schema=3, annotations=1, compatible_index_schemas=(1, 2, 3)
    ),
}
PROJECT_FORMAT_VERSION = 3
INDEX_SCHEMA_VERSION = PROJECT_FORMATS[PROJECT_FORMAT_VERSION].index_schema
