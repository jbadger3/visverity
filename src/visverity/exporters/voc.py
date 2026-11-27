"""Pascal VOC detection export worker."""

from __future__ import annotations

from dataclasses import dataclass
import logging
from pathlib import Path
import shutil
from xml.etree import ElementTree as ET

import orjson
from PySide6.QtCore import Slot

from visverity.annotation.codecs import annotation_from_json
from visverity.annotation.types import BBoxAnnotation
from visverity.dataset.domain import DatasetQuery
from visverity.exporters.base import ExportWorkerBase
from visverity.importers.base import IMAGE_EXTENSIONS
from visverity.projects.project import Project
from visverity.voc import image_size, safe_name, voc_box, xml_text

_logger = logging.getLogger(__name__)

VOC_EXPORT_NOTICE = (
    "VisVerity stores annotation IDs, class IDs and metadata, box area and exact "
    "coordinates in visverity.json; other applications may ignore this sidecar. "
    "Fractional boxes are rounded outward in VOC XML. Project image IDs and "
    "other project-level metadata are not exported. Score, origin, source type, "
    "crowd and non-box annotations are not supported. Missing annotation files "
    "and empty annotations not marked done cannot be exported."
)


@dataclass
class _ExportImage:
    source: Path
    filename: str
    width: int
    height: int
    depth: int
    objects: list[
        tuple[
            int | str,
            str,
            tuple[int, int, int, int],
            tuple[float, float, float, float],
            float | None,
        ]
    ]
    splits: tuple[str, ...]


def _xml(image: _ExportImage) -> bytes:
    root = ET.Element("annotation")
    ET.SubElement(root, "filename").text = image.filename
    size = ET.SubElement(root, "size")
    for key, value in (
        ("width", image.width),
        ("height", image.height),
        ("depth", image.depth),
    ):
        ET.SubElement(size, key).text = str(value)
    for _, name, box, _, _ in image.objects:
        obj = ET.SubElement(root, "object")
        ET.SubElement(obj, "name").text = name
        bounds = ET.SubElement(obj, "bndbox")
        for key, value in zip(("xmin", "ymin", "xmax", "ymax"), box, strict=True):
            ET.SubElement(bounds, key).text = str(value)
    ET.indent(root)
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


class VocExportWorker(ExportWorkerBase):
    """Export a project to a new VOC dataset directory."""

    def __init__(self, project_path: Path, output_path: Path) -> None:
        super().__init__()
        self._project_path = Path(project_path)
        self._output_path = Path(output_path)

    @Slot()
    def run(self) -> None:
        output = self._output_path.absolute()
        created = False
        index = None
        try:
            project = Project.open(self._project_path)
            if output.exists() or output.is_symlink():
                raise ValueError(f"Export destination already exists: {output}")
            if output.resolve().is_relative_to(project.path.resolve()):
                raise ValueError("Export destination must be outside the project")
            if not output.parent.is_dir():
                raise ValueError("Export destination parent directory does not exist")
            index = project.get_index()
            conn = index._get_connection()
            classes = [
                dict(
                    orjson.loads(row[4] or "{}"),
                    id=row[0],
                    name=row[1],
                    color=row[2],
                    sort_order=row[3],
                )
                for row in conn.execute(
                    "SELECT id, name, color, sort_order, jsondata FROM classes ORDER BY sort_order, id"
                )
            ]
            names: dict[int, str] = {}
            for item in classes:
                class_id, name = item.get("id"), item.get("name")
                if (
                    isinstance(class_id, bool)
                    or not isinstance(class_id, int)
                    or not isinstance(name, str)
                    or not name.strip()
                    or name.strip() != name
                    or not xml_text(name)
                    or name in names.values()
                    or class_id in names
                ):
                    raise ValueError(
                        "VOC export requires unique, nonempty class names and IDs"
                    )
                names[class_id] = name
            split_map: dict[int, list[str]] = {}
            for media_id, split in conn.execute(
                "SELECT media_id, split FROM dataset_splits"
            ):
                split_map.setdefault(media_id, []).append(split)
            images: list[_ExportImage] = []
            used: set[str] = set()
            offset = 0
            total = index.total_media()
            while True:
                records = index.query_media(DatasetQuery(), limit=200, offset=offset)
                if not records:
                    break
                offset += len(records)
                for media in records:
                    if self._is_canceled():
                        raise InterruptedError("Export canceled")
                    if media.media_type != "image" or not media.rel_path:
                        raise ValueError(f"Media {media.id} is not a supported image")
                    source = (project.path / media.rel_path).resolve()
                    if (
                        not source.is_relative_to(project.media_dir.resolve())
                        or not source.is_file()
                    ):
                        raise ValueError(
                            f"Media {media.id} is missing or outside project media"
                        )
                    safe_name(source.name, image=True)
                    if source.suffix.lower() not in IMAGE_EXTENSIONS:
                        raise ValueError(f"Unsupported image: {source}")
                    width, height, depth = image_size(source)
                    if (media.width is not None and media.width != width) or (
                        media.height is not None and media.height != height
                    ):
                        raise ValueError(
                            f"Indexed dimensions do not match {source.name}"
                        )
                    stem = safe_name(source.stem)
                    if stem in used:
                        raise ValueError(
                            f"VOC image identifier collision for {stem!r}; rename one of the images"
                        )
                    used.add(stem)
                    filename = stem + source.suffix
                    annotation_path = project.annotation_path_for_image(source)
                    if not annotation_path.resolve().is_relative_to(
                        project.annotations_dir.resolve()
                    ):
                        raise ValueError(
                            f"Annotation path is outside project: {annotation_path}"
                        )
                    objects = []
                    seen: set[int | str] = set()
                    if not annotation_path.is_file():
                        raise ValueError(
                            f"{source.name}: missing annotation file; annotate or mark the image before exporting"
                        )
                    if annotation_path.exists():
                        with annotation_path.open("rb") as handle:
                            for line in handle:
                                if not line.strip():
                                    continue
                                annotation = annotation_from_json(orjson.loads(line))
                                if not isinstance(annotation, BBoxAnnotation):
                                    raise ValueError(
                                        f"{source.name}: VOC supports bounding boxes only"
                                    )
                                if (
                                    annotation.score is not None
                                    or annotation.origin is not None
                                    or annotation.source_type is not None
                                    or annotation.iscrowd
                                ):
                                    raise ValueError(
                                        f"{source.name}: annotation {annotation.id!r} has unsupported metadata (score, origin, source_type or iscrowd)"
                                    )
                                if annotation.class_id not in names:
                                    raise ValueError(
                                        f"{source.name}: unknown class ID {annotation.class_id}"
                                    )
                                if annotation.id in seen:
                                    raise ValueError(
                                        f"{source.name}: duplicate annotation ID {annotation.id!r}"
                                    )
                                seen.add(annotation.id)
                                objects.append(
                                    (
                                        annotation.id,
                                        names[annotation.class_id],
                                        voc_box(
                                            annotation.bbox,
                                            width,
                                            height,
                                            allow_fractional=True,
                                        ),
                                        annotation.bbox,
                                        annotation.area,
                                    )
                                )
                    if not objects and media.annotation_status != "done":
                        raise ValueError(
                            f"{source.name}: empty annotation is not marked done; confirm the negative image before exporting"
                        )
                    images.append(
                        _ExportImage(
                            source,
                            filename,
                            width,
                            height,
                            depth,
                            objects,
                            tuple(split_map.get(media.id, ())),
                        )
                    )
                    self.progress.emit(
                        len(images),
                        total,
                        f"Validating VOC image {len(images)}/{total}",
                    )
            index.close()
            index = None
            if self._is_canceled():
                raise InterruptedError("Export canceled")
            output.mkdir()
            created = True
            for directory in ("JPEGImages", "Annotations", "ImageSets/Main"):
                (output / directory).mkdir(parents=True)
            annotation_ids: dict[str, list[int | str]] = {}
            annotation_boxes: dict[str, list[tuple[float, float, float, float]]] = {}
            annotation_areas: dict[str, list[float | None]] = {}
            for image in images:
                if self._is_canceled():
                    raise InterruptedError("Export canceled")
                shutil.copyfile(image.source, output / "JPEGImages" / image.filename)
                stem = Path(image.filename).stem
                (output / "Annotations" / f"{stem}.xml").write_bytes(_xml(image))
                annotation_ids[stem] = [obj[0] for obj in image.objects]
                annotation_boxes[stem] = [obj[3] for obj in image.objects]
                annotation_areas[stem] = [obj[4] for obj in image.objects]
            for split in ("train", "val", "test"):
                members = [
                    Path(image.filename).stem
                    for image in images
                    if split in image.splits
                ]
                if members:
                    (output / "ImageSets" / "Main" / f"{split}.txt").write_text(
                        "".join(f"{member}\n" for member in members), encoding="utf-8"
                    )
            (output / "visverity.json").write_bytes(
                orjson.dumps(
                    {
                        "version": 1,
                        "classes": classes,
                        "annotation_ids": annotation_ids,
                        "annotation_boxes": annotation_boxes,
                        "annotation_areas": annotation_areas,
                    },
                    option=orjson.OPT_INDENT_2,
                )
            )
            self.finished.emit(
                {
                    "kind": "voc",
                    "output_path": str(output),
                    "exported_images": len(images),
                    "exported_annotations": sum(len(image.objects) for image in images),
                    "canceled": False,
                }
            )
        except Exception as exc:
            if created:
                shutil.rmtree(output)
            if isinstance(exc, InterruptedError):
                self.finished.emit(
                    {
                        "kind": "voc",
                        "output_path": str(output),
                        "exported_images": 0,
                        "exported_annotations": 0,
                        "canceled": True,
                    }
                )
            else:
                _logger.exception(
                    "VOC export failed", extra={"fields": self.log_fields}
                )
                self.failed.emit(f"VOC export failed:\n{exc}")
        finally:
            if index is not None:
                index.close()
