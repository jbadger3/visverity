"""Path validation and project-owned annotation locations for linked media."""

from pathlib import Path, PurePosixPath, PureWindowsPath
from uuid import UUID

from visverity.projects.index_models import MediaRecord


def media_relative_path(value: str | None) -> Path:
    """Validate a portable project or source relative media path."""
    if (
        not value
        or "\0" in value
        or "\\" in value
        or PurePosixPath(value).is_absolute()
        or PureWindowsPath(value).drive
        or any(part in ("", ".", "..") for part in value.split("/"))
    ):
        raise ValueError(f"Invalid media relative path: {value!r}")
    return Path(*PurePosixPath(value).parts)


def media_import_uuid(record: MediaRecord) -> UUID:
    """Return a linked media record's canonical import identity."""
    try:
        if not isinstance(record.import_id, str):
            raise ValueError("missing import ID")
        value = UUID(record.import_id)
        if str(value) != record.import_id:
            raise ValueError("import ID is not canonical")
        return value
    except ValueError as exc:
        raise ValueError(f"Invalid import ID for media {record.id}") from exc


def namespaced_linked_path(
    import_id: UUID, source_relative_path: str, split: str
) -> str:
    """Keep a linked source path unique independently of its logical path."""
    if split not in {"train", "val", "test"}:
        raise ValueError(f"Invalid dataset split: {split!r}")
    relative = media_relative_path(source_relative_path)
    return (Path(split) / ".visverity-linked" / str(import_id) / relative).as_posix()


def namespaced_sample_path(import_id: UUID, media_id: int, relative_path: str) -> str:
    """Encode a sample identity and its path within a linked source folder."""
    if media_id <= 0:
        raise ValueError(f"Invalid media ID: {media_id}")
    relative = media_relative_path(relative_path)
    return (
        Path(".visverity-linked") / str(import_id) / str(media_id) / relative
    ).as_posix()


def is_namespaced_sample(record: MediaRecord) -> bool:
    """Return whether a linked record uses a per-sample source path."""
    relative = media_relative_path(record.rel_path)
    return (
        len(relative.parts) >= 4
        and relative.parts[0] == ".visverity-linked"
        and relative.parts[1] == str(media_import_uuid(record))
        and relative.parts[2] == str(record.id)
    )


def source_relative_path(import_id: UUID, rel_path: str | None) -> Path:
    """Return the physical source path, including for earlier linked imports."""
    relative = media_relative_path(rel_path)
    if (
        len(relative.parts) >= 4
        and relative.parts[0] == ".visverity-linked"
        and relative.parts[1] == str(import_id)
        and relative.parts[2].isdecimal()
        and int(relative.parts[2]) > 0
    ):
        return media_relative_path(Path(*relative.parts[3:]).as_posix())
    prefix = (".visverity-linked", str(import_id))
    if (
        relative.parts[:1] in (("train",), ("val",), ("test",))
        and relative.parts[1:3] == prefix
    ):
        return media_relative_path(Path(*relative.parts[3:]).as_posix())
    return relative


def linked_source_relative_path(record: MediaRecord) -> Path:
    """Return the physical source path of a linked media record."""
    import_id = media_import_uuid(record)
    relative = media_relative_path(record.rel_path)
    if relative.parts[:2] == (
        ".visverity-linked",
        str(import_id),
    ) and not is_namespaced_sample(record):
        raise ValueError(f"Invalid sample path for media {record.id}")
    return source_relative_path(import_id, record.rel_path)


def linked_annotation_path(annotations_dir: Path, record: MediaRecord) -> Path:
    """Resolve linked media's project-owned annotation path."""
    import_uuid = media_import_uuid(record)
    linked_source_relative_path(record)
    logical_path = media_relative_path(record.logical_path)
    if is_namespaced_sample(record):
        logical_path = Path(".visverity-samples") / str(record.id) / logical_path
    return (
        annotations_dir
        / "linked"
        / str(import_uuid)
        / logical_path.parent
        / f"{logical_path.name}.jsonl"
    )
