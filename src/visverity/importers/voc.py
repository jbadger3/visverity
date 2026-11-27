"""Pascal VOC detection import worker."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
import logging
import math
from pathlib import Path
import shutil
from typing import Any
from xml.etree import ElementTree as ET

import orjson
from PySide6.QtCore import Slot

from visverity.annotation.codecs import annotation_to_json
from visverity.annotation.types import BBoxAnnotation
from visverity.importers.base import IMAGE_EXTENSIONS, ImportWorkerBase
from visverity.projects.project import Project
from visverity.voc import children, image_size, integer, one, safe_name, text, voc_box

_logger = logging.getLogger(__name__)
_SPLITS = ("train", "val", "test")


@dataclass
class _Image:
    path: Path
    width: int
    height: int
    objects: list[tuple[str, tuple[int, int, int, int]]]


def _read_annotation(path: Path, image: Path) -> _Image:
    data = path.read_bytes()
    if b"\x00" in data or b"<!DOCTYPE" in data.upper() or b"<!ENTITY" in data.upper():
        raise ValueError(f"{path}: XML must be UTF-8 without DTDs or entities")
    root = ET.fromstring(data)
    if root.tag != "annotation":
        raise ValueError(f"{path}: expected annotation root")
    children(
        root, {"folder", "filename", "source", "size", "object", "segmented"}, str(path)
    )
    filename = text(root, "filename")
    if filename != image.name:
        raise ValueError(f"{path}: filename {filename!r} does not match {image.name!r}")
    folder = text(root, "folder", required=False)
    if folder is not None:
        safe_name(folder)
    source = one(root, "source", required=False)
    if source is not None:
        children(source, {"database", "annotation", "image"}, "source")
        for field in ("database", "annotation", "image"):
            if text(source, field, required=False) not in (
                None,
                "Unknown",
                "Unspecified",
            ):
                raise ValueError(f"{path}: non-default source {field} is not supported")
    segmented = text(root, "segmented", required=False)
    if segmented not in (None, "0"):
        raise ValueError(f"{path}: segmentation is not supported")
    size = one(root, "size")
    assert size is not None
    children(size, {"width", "height", "depth"}, "size")
    width, height, depth = image_size(image)
    if (integer(size, "width"), integer(size, "height")) != (width, height):
        raise ValueError(f"{path}: dimensions do not match image {width}x{height}")
    depth_node = one(size, "depth", required=False)
    if depth_node is not None and integer(size, "depth") != depth:
        raise ValueError(f"{path}: image depth does not match")
    objects = []
    for obj in root.findall("object"):
        children(obj, {"name", "pose", "truncated", "difficult", "bndbox"}, "object")
        name = text(obj, "name")
        assert name is not None
        if text(obj, "pose", required=False) not in (None, "Unspecified"):
            raise ValueError(f"{path}: object pose is not supported")
        for field in ("truncated", "difficult"):
            if text(obj, field, required=False) not in (None, "0"):
                raise ValueError(f"{path}: nonzero {field} is not supported")
        box = one(obj, "bndbox")
        assert box is not None
        children(box, {"xmin", "ymin", "xmax", "ymax"}, "bndbox")
        xmin, ymin, xmax, ymax = (
            integer(box, n) for n in ("xmin", "ymin", "xmax", "ymax")
        )
        coords = (xmin - 1, ymin - 1, xmax - xmin + 1, ymax - ymin + 1)
        voc_box(coords, width, height)
        objects.append((name, coords))
    return _Image(image, width, height, objects)


def _read_dataset(
    root: Path,
) -> tuple[dict[str, _Image], dict[str, set[str]], dict[str, Any] | None]:
    for unsupported in ("SegmentationClass", "SegmentationObject"):
        if (root / unsupported).exists():
            raise ValueError(f"{unsupported} segmentation is not supported")
    images_dir, annotations_dir = root / "JPEGImages", root / "Annotations"
    if not images_dir.is_dir() or not annotations_dir.is_dir():
        raise ValueError(
            "VOC dataset must contain JPEGImages and Annotations directories"
        )
    images: dict[str, _Image] = {}
    for path in sorted(images_dir.iterdir()):
        if not path.is_file() or path.suffix.lower() not in IMAGE_EXTENSIONS:
            raise ValueError(f"Unsupported JPEGImages entry: {path.name}")
        if not path.resolve().is_relative_to(root.resolve()):
            raise ValueError(f"Image is outside the dataset: {path}")
        safe_name(path.name, image=True)
        stem = safe_name(path.stem)
        if stem in images:
            raise ValueError(f"Multiple images share VOC identifier {stem!r}")
        width, height, _ = image_size(path)
        images[stem] = _Image(path, width, height, [])
    annotated: set[str] = set()
    for path in sorted(annotations_dir.iterdir()):
        if not path.is_file() or path.suffix != ".xml" or path.stem not in images:
            raise ValueError(f"Unsupported or unmatched annotation file: {path.name}")
        if not path.resolve().is_relative_to(root.resolve()):
            raise ValueError(f"Annotation is outside the dataset: {path}")
        images[path.stem] = _read_annotation(path, images[path.stem].path)
        annotated.add(path.stem)
    missing = set(images) - annotated
    if missing:
        raise ValueError(
            f"Missing VOC XML annotation files for: {', '.join(sorted(missing))}"
        )
    splits: dict[str, set[str]] = {}
    split_dir = root / "ImageSets" / "Main"
    if (root / "ImageSets").exists() and not split_dir.is_dir():
        raise ValueError("ImageSets must contain Main")
    if (root / "ImageSets").is_dir():
        for entry in (root / "ImageSets").iterdir():
            if entry.name != "Main":
                raise ValueError(f"Unsupported ImageSets feature: {entry.name}")
    if split_dir.is_dir():
        for path in sorted(split_dir.iterdir()):
            if not path.is_file() or path.name not in {f"{s}.txt" for s in _SPLITS}:
                raise ValueError(
                    f"Unsupported ImageSets/Main file: {path.name}; only train, val and test are supported"
                )
            if not path.resolve().is_relative_to(root.resolve()):
                raise ValueError(f"Split file is outside the dataset: {path}")
            members: set[str] = set()
            for line in path.read_text(encoding="utf-8").splitlines():
                identifier = safe_name(line.strip())
                if identifier not in images or identifier in members:
                    raise ValueError(
                        f"{path}: unknown or duplicate image identifier {identifier!r}"
                    )
                members.add(identifier)
            splits[path.stem] = members
    metadata_path = root / "visverity.json"
    metadata = None
    if metadata_path.exists():
        if not metadata_path.resolve().is_relative_to(root.resolve()):
            raise ValueError("VOC metadata is outside the dataset")
        metadata = orjson.loads(metadata_path.read_bytes())
        if (
            not isinstance(metadata, dict)
            or not {"version", "classes", "annotation_ids"} <= set(metadata)
            or set(metadata)
            - {
                "version",
                "classes",
                "annotation_ids",
                "annotation_boxes",
                "annotation_areas",
            }
            or metadata["version"] != 1
        ):
            raise ValueError("Invalid visverity.json VOC metadata")
    return images, splits, metadata


def _classes(
    index: Any, images: dict[str, _Image], metadata: dict[str, Any] | None
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    rows = index._get_connection().execute(
        "SELECT id, name, color, sort_order, jsondata FROM classes ORDER BY sort_order, id"
    )
    classes = [
        dict(
            orjson.loads(row[4] or "{}"),
            id=row[0],
            name=row[1],
            color=row[2],
            sort_order=row[3],
        )
        for row in rows
    ]
    names: dict[str, int] = {}
    ids: dict[int, str] = {}

    def add(item: dict[str, Any], *, existing: bool) -> None:
        if (
            not isinstance(item, dict)
            or isinstance(item.get("id"), bool)
            or not isinstance(item.get("id"), int)
            or not isinstance(item.get("name"), str)
            or not item["name"].strip()
            or item["name"].strip() != item["name"]
        ):
            raise ValueError("Invalid VOC class metadata")
        class_id, name = item["id"], item["name"]
        if (name in names and names[name] != class_id) or (
            class_id in ids and ids[class_id] != name
        ):
            raise ValueError(f"VOC class mapping conflict for {name!r} / {class_id}")
        if name in names:
            old = next(c for c in classes if c["id"] == class_id)
            for key, value in item.items():
                if (
                    key != "sort_order"
                    and key in old
                    and old[key] is not None
                    and value is not None
                    and old[key] != value
                ):
                    raise ValueError(f"VOC class metadata conflict for {name!r}: {key}")
            if not existing:
                old.update(
                    {
                        key: value
                        for key, value in item.items()
                        if key not in old or old[key] is None
                    }
                )
        else:
            names[name] = class_id
            ids[class_id] = name
            if not existing:
                classes.append(dict(item))

    for item in list(classes):
        add(item, existing=True)
    if metadata is not None:
        if not isinstance(metadata["classes"], list):
            raise ValueError("VOC metadata classes must be a list")
        metadata_names: set[str] = set()
        metadata_ids: set[int] = set()
        for item in metadata["classes"]:
            if (
                not isinstance(item, dict)
                or item.get("name") in metadata_names
                or item.get("id") in metadata_ids
            ):
                raise ValueError("Duplicate or invalid VOC metadata classes")
            add(item, existing=False)
            metadata_names.add(item["name"])
            metadata_ids.add(item["id"])
    for name in sorted(
        {name for image in images.values() for name, _ in image.objects}
    ):
        if name not in names:
            if metadata is not None:
                raise ValueError(f"VOC metadata is missing class {name!r}")
            next_id = max(ids, default=0) + 1
            add({"id": next_id, "name": name}, existing=False)
    return classes, names


class VocImportWorker(ImportWorkerBase):
    """Import a VOC detection dataset into a project without overwriting files."""

    def __init__(self, project_path: Path, source_root: Path) -> None:
        super().__init__()
        self._project_path = Path(project_path)
        self._source_root = Path(source_root)

    @Slot()
    def run(self) -> None:
        created: list[Path] = []
        committed = False
        index = None
        try:
            project = Project.open(self._project_path)
            root = self._source_root.resolve()
            images, splits, metadata = _read_dataset(root)
            index = project.get_index()
            classes, names = _classes(index, images, metadata)
            ids = metadata["annotation_ids"] if metadata is not None else {}
            if not isinstance(ids, dict) or (
                metadata is not None and set(ids) != set(images)
            ):
                raise ValueError(
                    "VOC annotation_ids must contain exactly the dataset image identifiers"
                )
            boxes = metadata.get("annotation_boxes") if metadata is not None else None
            areas = metadata.get("annotation_areas") if metadata is not None else None
            for label, mapping in (
                ("annotation_boxes", boxes),
                ("annotation_areas", areas),
            ):
                if mapping is not None and (
                    not isinstance(mapping, dict) or set(mapping) != set(images)
                ):
                    raise ValueError(
                        f"VOC {label} must contain exactly the dataset image identifiers"
                    )
            for stem, image in images.items():
                values = ids.get(stem, list(range(1, len(image.objects) + 1)))
                if (
                    not isinstance(values, list)
                    or len(values) != len(image.objects)
                    or any(
                        isinstance(v, bool)
                        or not isinstance(v, (int, str))
                        or (isinstance(v, str) and not v.strip())
                        for v in values
                    )
                    or len(set(values)) != len(values)
                ):
                    raise ValueError(f"Invalid annotation IDs for {stem!r}")
                ids[stem] = values
                if boxes is not None:
                    image_boxes = boxes[stem]
                    if not isinstance(image_boxes, list) or len(image_boxes) != len(
                        image.objects
                    ):
                        raise ValueError(f"Invalid annotation boxes for {stem!r}")
                    for exact, (_, xml_box) in zip(
                        image_boxes, image.objects, strict=True
                    ):
                        if (
                            not isinstance(exact, list)
                            or len(exact) != 4
                            or any(
                                isinstance(v, bool) or not isinstance(v, (int, float))
                                for v in exact
                            )
                            or voc_box(
                                tuple(exact),
                                image.width,
                                image.height,
                                allow_fractional=True,
                            )
                            != voc_box(xml_box, image.width, image.height)
                        ):
                            raise ValueError(
                                f"VOC metadata box does not match XML for {stem!r}"
                            )
                if areas is not None:
                    image_areas = areas[stem]
                    if (
                        not isinstance(image_areas, list)
                        or len(image_areas) != len(image.objects)
                        or any(
                            value is not None
                            and (
                                isinstance(value, bool)
                                or not isinstance(value, (int, float))
                                or not math.isfinite(value)
                                or value < 0
                            )
                            for value in image_areas
                        )
                    ):
                        raise ValueError(f"Invalid annotation areas for {stem!r}")
            batch = safe_name(root.name)
            media_root = project.media_dir / batch
            if not media_root.resolve().is_relative_to(project.media_dir.resolve()):
                raise ValueError("Import destination escapes project media directory")
            for image in images.values():
                destination = media_root / image.path.name
                annotation = project.annotation_path_for_image(destination)
                if not annotation.resolve().is_relative_to(
                    project.annotations_dir.resolve()
                ):
                    raise ValueError("Annotation destination escapes project directory")
                if (
                    destination.exists()
                    or destination.is_symlink()
                    or annotation.exists()
                    or annotation.is_symlink()
                    or index.find_media_by_rel_path(
                        destination.relative_to(project.path).as_posix()
                    )
                    is not None
                ):
                    raise ValueError(
                        f"Import destination already exists: {destination}"
                    )
            with index.transaction():
                index.replace_classes(classes)
                for offset, (stem, image) in enumerate(images.items(), 1):
                    if self._is_canceled():
                        raise InterruptedError("Import canceled")
                    destination = media_root / image.path.name
                    annotation = project.annotation_path_for_image(destination)
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    annotation.parent.mkdir(parents=True, exist_ok=True)
                    with destination.open("xb") as target:
                        created.append(destination)
                        with image.path.open("rb") as source:
                            shutil.copyfileobj(source, target)
                    with annotation.open("xb") as target:
                        created.append(annotation)
                        for position, (ann_id, (name, box)) in enumerate(
                            zip(ids[stem], image.objects, strict=True)
                        ):
                            mark = BBoxAnnotation(
                                id=ann_id,
                                class_id=names[name],
                                bbox=tuple(boxes[stem][position])
                                if boxes is not None
                                else box,
                                area=areas[stem][position]
                                if areas is not None
                                else None,
                            )
                            target.write(orjson.dumps(annotation_to_json(mark)) + b"\n")
                    media_id = index.upsert_media(
                        rel_path=destination.relative_to(project.path).as_posix(),
                        width=image.width,
                        height=image.height,
                    )
                    counts = Counter(names[name] for name, _ in image.objects)
                    index.replace_media_class_counts(
                        media_id, counts, object_count=len(image.objects)
                    )
                    index.set_annotation_state(
                        media_id,
                        status="done",
                        has_annotations=bool(image.objects),
                        object_count=len(image.objects),
                    )
                    for split, members in splits.items():
                        if stem in members:
                            index._get_connection().execute(
                                "INSERT INTO dataset_splits(media_id, split, created_at) VALUES (?, ?, ?)",
                                (
                                    media_id,
                                    split,
                                    datetime.now(timezone.utc).isoformat(),
                                ),
                            )
                    self.progress.emit(
                        offset,
                        len(images),
                        f"Importing VOC image {offset}/{len(images)}",
                    )
            committed = True
            counts, total = index.counts_by_status(), index.total_media()
            index.close()
            index = None
            self._complete_import(
                project,
                {
                    "kind": "voc",
                    "canceled": False,
                    "imported_count": len(images),
                    "copied_count": len(images),
                    "missing_count": 0,
                    "total_media": total,
                    "counts": counts,
                    "classes": classes,
                    "oxen_paths": [
                        str(media_root),
                        str(project.annotations_dir / batch),
                    ]
                    if images
                    else [],
                },
            )
        except Exception as exc:
            if not committed:
                for path in reversed(created):
                    path.unlink(missing_ok=True)
            if isinstance(exc, InterruptedError):
                self.finished.emit(
                    {
                        "kind": "voc",
                        "canceled": True,
                        "project_path": str(self._project_path),
                        "imported_count": 0,
                        "copied_count": 0,
                        "missing_count": 0,
                        "total_media": 0,
                        "counts": {},
                        "classes": [],
                    }
                )
            else:
                _logger.exception(
                    "VOC import failed", extra={"fields": self.log_fields}
                )
                if committed:
                    self.failed.emit(
                        f"VOC files were imported, but finalizing or staging failed:\n{exc}"
                    )
                else:
                    self.failed.emit(f"VOC import failed:\n{exc}")
        finally:
            if index is not None:
                index.close()
