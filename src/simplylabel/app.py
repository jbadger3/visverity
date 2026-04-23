from __future__ import annotations

import json
import shutil
import sys
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable

import numpy as np
from PySide6.QtCore import (
    QFile,
    QIODevice,
    QItemSelectionModel,
    QModelIndex,
    QObject,
    QPointF,
    QRectF,
    QSettings,
    QSortFilterProxyModel,
    QThread,
    Qt,
    QTimer,
    Signal,
    Slot,
)
from PySide6.QtGui import (
    QAction,
    QActionGroup,
    QBrush,
    QColor,
    QCursor,
    QFont,
    QIcon,
    QImage,
    QPainter,
    QPen,
    QPixmap,
    QPolygonF,
    QStandardItem,
    QStandardItemModel,
    QWheelEvent,
)
from PySide6.QtUiTools import QUiLoader
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QButtonGroup,
    QStyle,
    QCheckBox,
    QComboBox,
    QColorDialog,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QGraphicsItem,
    QGraphicsPixmapItem,
    QGraphicsPolygonItem,
    QGraphicsRectItem,
    QGraphicsSimpleTextItem,
    QGraphicsView,
    QHeaderView,
    QHBoxLayout,
    QInputDialog,
    QLineEdit,
    QGraphicsScene,
    QListView,
    QMainWindow,
    QMenu,
    QMessageBox,
    QProgressDialog,
    QPushButton,
    QRadioButton,
    QSlider,
    QSplitter,
    QTableView,
    QToolBar,
    QToolButton,
    QVBoxLayout,
    QWidget,
    QWidgetAction,
    QLabel,
)
from pycocotools import mask as coco_mask

from simplylabel.project import Project
from simplylabel.recent_projects import RecentProjectsManager
from simplylabel.state import AppState
from simplylabel.undo_manager import UndoManager
from simplylabel.undo_commands import (
    AddCategoryCommand,
    ReplaceImageAnnotationsCommand,
    RemoveCategoryCommand,
    UpdateAnnotationBBoxCommand,
    UpdateAnnotationMaskCommand,
)
import simplylabel.resources_rc  # noqa: F401  registers bundled Qt resources


IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".bmp", ".tif", ".tiff", ".webp"}
IMAGE_LIST_PAGE_SIZE = 200
IMAGE_PATH_ROLE = Qt.ItemDataRole.UserRole + 1
CATEGORY_ID_ROLE = Qt.ItemDataRole.UserRole + 2
CATEGORY_COLOR_ROLE = Qt.ItemDataRole.UserRole + 3
ANNOTATION_KEY_ROLE = Qt.ItemDataRole.UserRole + 4

SETTINGS_SHOW_CATEGORY_NAMES = "display/show_category_names"
SETTINGS_SHOW_ANNOTATION_IDS = "display/show_annotation_ids"
SETTINGS_MARKER_OPACITY = "display/marker_opacity"
SETTINGS_WINDOW_WIDTH = "window/width"
SETTINGS_WINDOW_HEIGHT = "window/height"
SETTINGS_BRUSH_SIZE = "tools/brush_size"
SETTINGS_ERASER_SIZE = "tools/eraser_size"
SETTINGS_SAM_MODEL = "tools/sam_model"
SETTINGS_SAM_INPUT_MODE = "tools/sam_input_mode"
SETTINGS_SAM_PROMPT = "tools/sam_prompt"

SAM_MODEL_OPTIONS = ("SAM 2", "SAM 2.1", "SAM 3")


def _get_annotation_modalities(annotation: dict[str, Any]) -> list[str]:
    """Return a single primary modality for a COCO annotation.

    Annotation payloads can contain both segmentation/keypoints and a bbox fallback.
    To keep UI logic simple and stable, we expose exactly one modality per annotation.
    """
    modality = _annotation_primary_modality(annotation)
    if modality is None:
        return []
    return [modality]


def _annotation_primary_modality(annotation: dict[str, Any]) -> str | None:
    segmentation = annotation.get("segmentation")
    if isinstance(segmentation, dict) and segmentation.get("counts") is not None:
        return "Segmentation (mask)"
    if isinstance(segmentation, list) and segmentation:
        return "Segmentation (polygon)"

    keypoints = annotation.get("keypoints")
    if isinstance(keypoints, list) and keypoints:
        return "Keypoints"

    bbox = annotation.get("bbox")
    if isinstance(bbox, list) and len(bbox) == 4:
        return "Bounding Box"

    caption = annotation.get("caption")
    if isinstance(caption, str) and caption.strip():
        return "Caption"

    if annotation.get("iscrowd"):
        return "Crowd Mask"

    return None


def _raw_import_result_payload(
    *,
    canceled: bool,
    imported_count: int,
    copied_count: int,
    referenced_count: int,
    total_assets: int,
    counts: dict[str, int],
) -> dict[str, Any]:
    return {
        "kind": "raw_images",
        "canceled": canceled,
        "imported_count": imported_count,
        "copied_count": copied_count,
        "referenced_count": referenced_count,
        "total_assets": total_assets,
        "counts": counts,
    }


def _coco_import_result_payload(
    *,
    canceled: bool,
    imported_count: int,
    copied_count: int,
    referenced_count: int,
    missing_count: int,
    total_assets: int,
    counts: dict[str, int],
    categories: list[dict[str, Any]],
) -> dict[str, Any]:
    return {
        "kind": "coco",
        "canceled": canceled,
        "imported_count": imported_count,
        "copied_count": copied_count,
        "referenced_count": referenced_count,
        "missing_count": missing_count,
        "total_assets": total_assets,
        "counts": counts,
        "categories": categories,
    }


class ImportWorkerBase(QObject):
    progress = Signal(int, int, str)
    finished = Signal(dict)
    failed = Signal(str)

    def __init__(self) -> None:
        self._cancel_requested = False

    @Slot()
    def request_cancel(self) -> None:
        self._cancel_requested = True

    def _is_canceled(self) -> bool:
        return self._cancel_requested


class RawImportWorker(ImportWorkerBase):
    def __init__(self, project_path: Path, source_root: Path, copy_images: bool) -> None:
        self._project_path = Path(project_path)
        self._source_root = Path(source_root)
        self._copy_images = copy_images

    @Slot()
    def run(self) -> None:
        try:
            project = Project.open(self._project_path)
            image_paths = _collect_image_paths(self._source_root)
            if not image_paths:
                self.failed.emit("No supported image files were found.")
                return

            copied_count = 0
            referenced_count = 0
            imported_count = 0
            canceled = False

            index = project.get_index()
            target_root = project.path / "images"
            if self._copy_images:
                target_root.mkdir(exist_ok=True)

            try:
                with index.transaction():
                    total = len(image_paths)
                    for offset, image_path in enumerate(image_paths, start=1):
                        if self._is_canceled():
                            canceled = True
                            break

                        self.progress.emit(offset, total, f"Importing image {offset}/{total}")

                        if self._copy_images:
                            relative_from_source = image_path.relative_to(self._source_root)
                            destination = target_root / relative_from_source
                            destination.parent.mkdir(parents=True, exist_ok=True)
                            if not destination.exists():
                                shutil.copy2(image_path, destination)
                            rel_path = str(destination.relative_to(project.path).as_posix())
                            source_path = str(image_path.resolve())
                            storage_mode = "copied"
                            copied_count += 1
                        else:
                            rel_path = None
                            source_path = str(image_path.resolve())
                            storage_mode = "reference"
                            referenced_count += 1

                        asset_id = index.upsert_asset(
                            storage_mode=storage_mode,
                            rel_path=rel_path,
                            source_path=source_path,
                        )
                        index.set_annotation_state(
                            asset_id,
                            status="unstarted",
                            has_annotations=False,
                            object_count=0,
                        )
                        imported_count += 1

                counts = index.counts_by_status()
                total_assets = index.total_assets()
            finally:
                index.close()

            self.finished.emit(
                _raw_import_result_payload(
                    canceled=canceled,
                    imported_count=imported_count,
                    copied_count=copied_count,
                    referenced_count=referenced_count,
                    total_assets=total_assets,
                    counts=counts,
                )
            )
        except Exception as exc:
            self.failed.emit(f"Raw image import failed:\n{exc}")


class CocoImportWorker(ImportWorkerBase):
    def __init__(
        self,
        project_path: Path,
        coco_json_path: Path,
        images_root: Path,
        copy_images: bool,
    ) -> None:
        self._project_path = Path(project_path)
        self._coco_json_path = Path(coco_json_path)
        self._images_root = Path(images_root)
        self._copy_images = copy_images

    @Slot()
    def run(self) -> None:
        try:
            with open(self._coco_json_path, "r", encoding="utf-8") as handle:
                coco_data = json.load(handle)

            if not isinstance(coco_data, dict):
                self.failed.emit("COCO JSON must be a dictionary object.")
                return

            images = coco_data.get("images")
            annotations = coco_data.get("annotations", [])
            categories = coco_data.get("categories", [])

            if not isinstance(images, list) or not images:
                self.failed.emit("COCO JSON must include a non-empty images list.")
                return
            if not isinstance(annotations, list):
                self.failed.emit("COCO JSON annotations must be a list.")
                return
            if not isinstance(categories, list):
                self.failed.emit("COCO JSON categories must be a list.")
                return

            project = Project.open(self._project_path)
            copied_count = 0
            referenced_count = 0
            imported_count = 0
            missing_count = 0
            canceled = False

            annotation_counts_by_image: dict[int, int] = defaultdict(int)
            for annotation in annotations:
                if isinstance(annotation, dict):
                    image_id = annotation.get("image_id")
                    if isinstance(image_id, int):
                        annotation_counts_by_image[image_id] += 1

            index = project.get_index()
            target_root = project.path / "images"
            resolved_target_root = target_root.resolve()
            if self._copy_images:
                target_root.mkdir(exist_ok=True)

            annotation_file_by_image_id: dict[int, Path] = {}

            try:
                with index.transaction():
                    total = len(images)
                    for offset, image in enumerate(images, start=1):
                        if self._is_canceled():
                            canceled = True
                            break

                        self.progress.emit(offset, total, f"Processing COCO image {offset}/{total}")

                        if not isinstance(image, dict):
                            continue

                        image_id = image.get("id")
                        file_name = image.get("file_name")
                        if not isinstance(image_id, int) or not isinstance(file_name, str) or not file_name:
                            continue

                        normalized_file_name = Path(file_name)
                        if normalized_file_name.suffix.lower() not in IMAGE_EXTENSIONS:
                            continue

                        source_candidate = normalized_file_name
                        if not source_candidate.is_absolute():
                            source_candidate = self._images_root / source_candidate

                        source_candidate = source_candidate.resolve()
                        if not source_candidate.exists() or not source_candidate.is_file():
                            missing_count += 1
                            continue

                        width = image.get("width")
                        height = image.get("height")
                        width_value = (
                            int(width)
                            if isinstance(width, (int, float)) and not isinstance(width, bool)
                            else None
                        )
                        height_value = (
                            int(height)
                            if isinstance(height, (int, float)) and not isinstance(height, bool)
                            else None
                        )

                        if self._copy_images:
                            destination = (target_root / normalized_file_name).resolve()
                            if not destination.is_relative_to(resolved_target_root):
                                continue
                            destination.parent.mkdir(parents=True, exist_ok=True)
                            if not destination.exists():
                                shutil.copy2(source_candidate, destination)
                            rel_path = str(destination.relative_to(project.path).as_posix())
                            source_path = str(source_candidate)
                            storage_mode = "copied"
                            indexed_image_path = str(destination)
                            copied_count += 1
                        else:
                            rel_path = None
                            source_path = str(source_candidate)
                            storage_mode = "reference"
                            indexed_image_path = str(source_candidate)
                            referenced_count += 1

                        object_count = annotation_counts_by_image.get(image_id, 0)
                        status = "done" if object_count > 0 else "unstarted"

                        asset_id = index.upsert_asset(
                            storage_mode=storage_mode,
                            rel_path=rel_path,
                            source_path=source_path,
                            width=width_value,
                            height=height_value,
                        )
                        index.set_annotation_state(
                            asset_id,
                            status=status,
                            has_annotations=object_count > 0,
                            object_count=object_count,
                        )
                        annotation_file_by_image_id[image_id] = (
                            project.annotations_dir / f"{Path(indexed_image_path).name}.json"
                        )
                        imported_count += 1

                normalized_categories = [
                    category for category in categories if isinstance(category, dict)
                ]
                project.categories = normalized_categories
                project.save_metadata()

                annotations_by_image_id: dict[int, list[dict[str, Any]]] = defaultdict(list)
                all_modalities: set[str] = set()
                
                for annotation in annotations:
                    if not isinstance(annotation, dict):
                        continue
                    image_id = annotation.get("image_id")
                    if isinstance(image_id, bool):
                        continue
                    if isinstance(image_id, float):
                        image_id = int(image_id)
                    if not isinstance(image_id, int):
                        continue
                    if image_id not in annotation_file_by_image_id:
                        continue
                    annotations_by_image_id[image_id].append(annotation)
                    
                    # Track modalities present in this project
                    modalities = _get_annotation_modalities(annotation)
                    all_modalities.update(modalities)

                project.annotations_dir.mkdir(exist_ok=True)
                write_total = len(annotation_file_by_image_id)
                for offset, (image_id, annotation_file_path) in enumerate(
                    annotation_file_by_image_id.items(), start=1
                ):
                    if self._is_canceled():
                        canceled = True
                        break
                    self.progress.emit(
                        offset,
                        write_total,
                        f"Writing annotations {offset}/{write_total}",
                    )
                    with open(annotation_file_path, "w", encoding="utf-8") as handle:
                        json.dump(annotations_by_image_id.get(image_id, []), handle, indent=2)
                
                # Store unique modalities in project metadata
                project.modalities = sorted(list(all_modalities))
                project.save_metadata()

                counts = index.counts_by_status()
                total_assets = index.total_assets()
            finally:
                index.close()

            self.finished.emit(
                _coco_import_result_payload(
                    canceled=canceled,
                    imported_count=imported_count,
                    copied_count=copied_count,
                    referenced_count=referenced_count,
                    missing_count=missing_count,
                    total_assets=total_assets,
                    counts=counts,
                    categories=normalized_categories,
                )
            )
        except Exception as exc:
            self.failed.emit(f"COCO import failed:\n{exc}")


class NewProjectDialog(QDialog):
    """Single dialog for naming and locating a new project."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("New Project")
        self.setMinimumWidth(480)

        layout = QFormLayout(self)

        self._name_edit = QLineEdit()
        layout.addRow("Project name:", self._name_edit)

        location_row = QHBoxLayout()
        self._location_edit = QLineEdit(str(Path.home()))
        self._location_edit.setReadOnly(True)
        self._browse_btn = QPushButton("Browse...")
        self._browse_btn.clicked.connect(self._browse)
        location_row.addWidget(self._location_edit)
        location_row.addWidget(self._browse_btn)
        layout.addRow("Location:", location_row)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self._validate_and_accept)
        buttons.rejected.connect(self.reject)
        layout.addRow(buttons)

    def _browse(self) -> None:
        directory = QFileDialog.getExistingDirectory(
            self, "Choose Project Location", self._location_edit.text()
        )
        if directory:
            self._location_edit.setText(directory)

    def _validate_and_accept(self) -> None:
        if not self._name_edit.text().strip():
            QMessageBox.warning(self, "New Project", "Project name cannot be empty.")
            return
        self.accept()

    @property
    def project_name(self) -> str:
        return self._name_edit.text().strip()

    @property
    def project_location(self) -> Path:
        return Path(self._location_edit.text().strip())


class ImportWizardDialog(QDialog):
    """Choose what kind of data source to import into the current project."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Import Wizard")
        self.setMinimumWidth(420)

        layout = QFormLayout(self)
        self._raw_images_radio = QRadioButton("Raw images folder")
        self._coco_radio = QRadioButton("COCO dataset (annotations JSON + images)")
        self._raw_images_radio.setChecked(True)

        source_widget = QWidget(self)
        source_layout = QVBoxLayout(source_widget)
        source_layout.setContentsMargins(0, 0, 0, 0)
        source_layout.addWidget(self._raw_images_radio)
        source_layout.addWidget(self._coco_radio)
        layout.addRow("Import source:", source_widget)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        ok_button = buttons.button(QDialogButtonBox.StandardButton.Ok)
        if ok_button is not None:
            ok_button.setText("Next")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addRow(buttons)

    @property
    def import_type(self) -> str:
        return "coco" if self._coco_radio.isChecked() else "raw_images"


class _MaskRasterBridge(QObject):
    raster_ready = Signal(str, int, object)


class _AnnotationCacheBridge(QObject):
    cache_ready = Signal(int, object, object)


def _build_mask_rgba(mask_array: np.ndarray, rgba_color: tuple[int, int, int, int]) -> np.ndarray:
    mask_2d = mask_array
    if mask_2d.ndim == 3:
        mask_2d = mask_2d[:, :, 0]
    if mask_2d.ndim != 2:
        return np.zeros((1, 1, 4), dtype=np.uint8)

    height, width = mask_2d.shape
    rgba = np.zeros((height, width, 4), dtype=np.uint8)
    rgba[mask_2d.astype(bool)] = [
        int(rgba_color[0]),
        int(rgba_color[1]),
        int(rgba_color[2]),
        int(rgba_color[3]),
    ]
    return rgba


class AnnotationView(QGraphicsView):
    """Graphics view with fit-to-window behavior and wheel zoom."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._scene = QGraphicsScene(self)
        self._pixmap_item = None
        self._overlay_items: list[Any] = []
        self._bbox_overlay_items: dict[str, AnnotationView._EditableBBoxItem] = {}
        self._bbox_overlay_state: dict[str, tuple[Any, ...]] = {}
        self._polygon_overlay_items: dict[str, list[Any]] = {}
        self._polygon_overlay_state: dict[str, tuple[Any, ...]] = {}
        self._mask_overlay_items: dict[str, dict[str, Any]] = {}
        self._mask_overlay_arrays: dict[str, np.ndarray] = {}
        self._mask_overlay_state: dict[str, tuple[Any, ...]] = {}
        self._mask_overlay_generation: dict[str, int] = {}
        self._point_overlay_items: dict[str, list[Any]] = {}
        self._point_overlay_state: dict[str, tuple[Any, ...]] = {}
        self._manual_zoom = False
        self._tool_mode = "pan_zoom"
        self._brush_size_px = 24
        self._eraser_size_px = 24
        self._selected_mask_annotation_key: str | None = None
        self._brush_drag_active = False
        self._brush_drag_key: str | None = None
        self._brush_before_mask: np.ndarray | None = None
        self._brush_work_mask: np.ndarray | None = None
        self._eraser_drag_active = False
        self._eraser_drag_key: str | None = None
        self._eraser_before_mask: np.ndarray | None = None
        self._eraser_work_mask: np.ndarray | None = None
        self._on_bbox_selected: Callable[[str], None] | None = None
        self._on_bbox_changed: Callable[
            [str, tuple[float, float, float, float], tuple[float, float, float, float]], None
        ] | None = None
        self._can_edit_mask: Callable[[], bool] | None = None
        self._on_mask_brushed: Callable[[str | None, np.ndarray | None, np.ndarray], str | None] | None = None
        self._on_mask_erased: Callable[[str, np.ndarray, np.ndarray], None] | None = None
        self._mask_raster_executor = ThreadPoolExecutor(max_workers=2)
        self._mask_raster_bridge = _MaskRasterBridge(self)
        self._mask_raster_bridge.raster_ready.connect(self._on_mask_raster_ready)

        self.setScene(self._scene)
        self.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.AnchorViewCenter)
        self.set_tool_mode(self._tool_mode)

    def _build_circle_cursor(self, diameter: int, fill_alpha: int) -> QCursor:
        diameter = max(4, int(diameter))
        canvas_size = max(24, diameter + 8)
        pixmap = QPixmap(canvas_size, canvas_size)
        pixmap.fill(Qt.GlobalColor.transparent)

        center = canvas_size / 2.0
        radius = diameter / 2.0
        circle_rect = QRectF(
            center - radius,
            center - radius,
            float(diameter),
            float(diameter),
        )

        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        outer_pen = QPen(QColor(0, 0, 0, 220))
        outer_pen.setWidth(2)
        painter.setPen(outer_pen)
        painter.setBrush(QBrush(QColor(255, 255, 255, max(0, min(255, int(fill_alpha))))))
        painter.drawEllipse(circle_rect)

        inner_pen = QPen(QColor(255, 255, 255, 220))
        inner_pen.setWidth(1)
        painter.setPen(inner_pen)
        painter.drawEllipse(circle_rect.adjusted(1.0, 1.0, -1.0, -1.0))
        painter.end()

        hot = int(round(center))
        return QCursor(pixmap, hot, hot)

    def _build_brush_cursor(self) -> QCursor:
        return self._build_circle_cursor(self._brush_size_px, 180)

    def _build_eraser_cursor(self) -> QCursor:
        return self._build_circle_cursor(self._eraser_size_px, 0)

    def set_brush_size(self, size_px: int) -> None:
        self._brush_size_px = max(4, int(size_px))
        if self._tool_mode == "brush":
            self.setCursor(self._build_brush_cursor())

    def set_eraser_size(self, size_px: int) -> None:
        self._eraser_size_px = max(4, int(size_px))
        if self._tool_mode == "eraser":
            self.setCursor(self._build_eraser_cursor())

    def _scene_mask_shape(self) -> tuple[int, int] | None:
        if self._pixmap_item is None:
            return None
        rect = self._scene.sceneRect()
        height = max(0, int(round(float(rect.height()))))
        width = max(0, int(round(float(rect.width()))))
        if height <= 0 or width <= 0:
            return None
        return (height, width)

    def _mask_to_canvas(self, mask_array: np.ndarray) -> np.ndarray:
        shape = self._scene_mask_shape()
        if shape is None:
            return np.array(mask_array, dtype=np.uint8, copy=True)
        canvas_h, canvas_w = shape
        source = np.array(mask_array, dtype=np.uint8, copy=False)
        if source.ndim == 3:
            source = source[:, :, 0]
        if source.ndim != 2:
            return np.zeros((canvas_h, canvas_w), dtype=np.uint8)
        if source.shape == (canvas_h, canvas_w):
            return np.array(source, dtype=np.uint8, copy=True)

        canvas = np.zeros((canvas_h, canvas_w), dtype=np.uint8)
        copy_h = min(canvas_h, source.shape[0])
        copy_w = min(canvas_w, source.shape[1])
        if copy_h > 0 and copy_w > 0:
            canvas[:copy_h, :copy_w] = source[:copy_h, :copy_w]
        return canvas

    class _ResizeHandle(QGraphicsRectItem):
        def __init__(self, owner: "AnnotationView._EditableBBoxItem", role: str) -> None:
            super().__init__(owner)
            self._owner = owner
            self._role = role
            self.setZValue(3.0)
            self.setBrush(QBrush(QColor("#FFFFFF")))
            self.setPen(QPen(QColor("#111111")))
            self.setAcceptedMouseButtons(Qt.MouseButton.LeftButton)

        def mousePressEvent(self, event) -> None:
            self._owner.start_resize(self._role, event.scenePos())
            event.accept()

        def mouseMoveEvent(self, event) -> None:
            self._owner.update_resize(event.scenePos())
            event.accept()

        def mouseReleaseEvent(self, event) -> None:
            self._owner.finish_resize()
            event.accept()

    class _EditableBBoxItem(QGraphicsRectItem):
        HANDLE_SIZE = 8.0
        MIN_SIZE = 4.0

        def __init__(
            self,
            annotation_key: str,
            bbox: tuple[float, float, float, float],
            color: QColor,
            label: str,
            anno_id: str,
            id_font_size: int,
            selected: bool,
            interactive: bool,
            scene_bounds: QRectF,
            on_selected: Callable[[str], None] | None,
            on_changed: Callable[
                [str, tuple[float, float, float, float], tuple[float, float, float, float]], None
            ]
            | None,
        ) -> None:
            super().__init__(0.0, 0.0, float(bbox[2]), float(bbox[3]))
            self.annotation_key = annotation_key
            self._scene_bounds = scene_bounds
            self._on_selected = on_selected
            self._on_changed = on_changed
            self._resizing = False
            self._resize_role: str | None = None
            self._start_bbox = bbox
            self._start_scene_pos = QPointF()
            self._handle_map: dict[str, AnnotationView._ResizeHandle] = {}
            self._interactive = interactive

            self.setPos(float(bbox[0]), float(bbox[1]))
            self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsMovable, interactive)
            self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable, interactive)
            self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemSendsGeometryChanges, True)
            self.setAcceptedMouseButtons(
                Qt.MouseButton.LeftButton if interactive else Qt.MouseButton.NoButton
            )
            self.setZValue(2.0)
            self._apply_pen(color, selected)

            if label:
                label_item = QGraphicsSimpleTextItem(label, self)
                label_item.setBrush(color)
                label_item.setPos(0.0, -18.0)

            if anno_id:
                id_font = QFont()
                id_font.setPointSize(max(1, int(id_font_size)))
                id_item = QGraphicsSimpleTextItem(anno_id, self)
                id_item.setFont(id_font)
                id_item.setBrush(QColor("black"))
                id_bounds = id_item.boundingRect()
                id_item.setPos(
                    max(0.0, float(bbox[2]) / 2.0 - id_bounds.width() / 2.0),
                    max(0.0, float(bbox[3]) / 2.0 - id_bounds.height() / 2.0),
                )

            for role in ("nw", "ne", "sw", "se"):
                self._handle_map[role] = AnnotationView._ResizeHandle(self, role)
            self._layout_handles()
            self._set_handles_visible(selected)
            if interactive:
                self.setSelected(selected)

        def _apply_pen(self, color: QColor, selected: bool) -> None:
            pen = QPen(color)
            pen.setWidth(4 if selected else 2)
            pen.setJoinStyle(Qt.PenJoinStyle.MiterJoin)
            pen.setCapStyle(Qt.PenCapStyle.SquareCap)
            self.setPen(pen)
            self.setBrush(Qt.BrushStyle.NoBrush)

        def _layout_handles(self) -> None:
            r = self.rect()
            hs = self.HANDLE_SIZE
            half = hs / 2.0
            corners = {
                "nw": QPointF(r.left(), r.top()),
                "ne": QPointF(r.right(), r.top()),
                "sw": QPointF(r.left(), r.bottom()),
                "se": QPointF(r.right(), r.bottom()),
            }
            for role, point in corners.items():
                handle = self._handle_map[role]
                handle.setRect(point.x() - half, point.y() - half, hs, hs)

        def _set_handles_visible(self, visible: bool) -> None:
            for handle in self._handle_map.values():
                handle.setVisible(visible and self._interactive)

        def current_bbox(self) -> tuple[float, float, float, float]:
            rect = self.rect()
            return (float(self.x()), float(self.y()), float(rect.width()), float(rect.height()))

        def _clamp_bbox(
            self,
            bbox: tuple[float, float, float, float],
        ) -> tuple[float, float, float, float]:
            x, y, w, h = bbox
            x = max(self._scene_bounds.left(), min(x, self._scene_bounds.right() - self.MIN_SIZE))
            y = max(self._scene_bounds.top(), min(y, self._scene_bounds.bottom() - self.MIN_SIZE))
            w = max(self.MIN_SIZE, min(w, self._scene_bounds.right() - x))
            h = max(self.MIN_SIZE, min(h, self._scene_bounds.bottom() - y))
            return (x, y, w, h)

        def start_resize(self, role: str, scene_pos: QPointF) -> None:
            self._resizing = True
            self._resize_role = role
            self._start_bbox = self.current_bbox()
            self._start_scene_pos = scene_pos

        def update_resize(self, scene_pos: QPointF) -> None:
            if not self._resizing or self._resize_role is None:
                return

            sx, sy, sw, sh = self._start_bbox
            dx = float(scene_pos.x() - self._start_scene_pos.x())
            dy = float(scene_pos.y() - self._start_scene_pos.y())
            x = sx
            y = sy
            w = sw
            h = sh

            if "w" in self._resize_role:
                x = sx + dx
                w = sw - dx
            if "e" in self._resize_role:
                w = sw + dx
            if "n" in self._resize_role:
                y = sy + dy
                h = sh - dy
            if "s" in self._resize_role:
                h = sh + dy

            if w < self.MIN_SIZE:
                if "w" in self._resize_role:
                    x = sx + (sw - self.MIN_SIZE)
                w = self.MIN_SIZE
            if h < self.MIN_SIZE:
                if "n" in self._resize_role:
                    y = sy + (sh - self.MIN_SIZE)
                h = self.MIN_SIZE

            x, y, w, h = self._clamp_bbox((x, y, w, h))
            self.setPos(x, y)
            self.setRect(0.0, 0.0, w, h)
            self._layout_handles()

        def finish_resize(self) -> None:
            if not self._resizing:
                return
            self._resizing = False
            self._resize_role = None
            before = self._start_bbox
            after = self.current_bbox()
            if self._on_selected is not None:
                self._on_selected(self.annotation_key)
            if self._on_changed is not None and before != after:
                self._on_changed(self.annotation_key, before, after)

        def itemChange(self, change, value):
            if change == QGraphicsItem.GraphicsItemChange.ItemSelectedHasChanged:
                self._apply_pen(self.pen().color(), bool(value))
                self._set_handles_visible(bool(value))

            if change == QGraphicsItem.GraphicsItemChange.ItemPositionChange and not self._resizing:
                new_pos = value
                rect = self.rect()
                min_x = self._scene_bounds.left()
                min_y = self._scene_bounds.top()
                max_x = self._scene_bounds.right() - rect.width()
                max_y = self._scene_bounds.bottom() - rect.height()
                clamped_x = min(max(float(new_pos.x()), min_x), max_x)
                clamped_y = min(max(float(new_pos.y()), min_y), max_y)
                return QPointF(clamped_x, clamped_y)

            return super().itemChange(change, value)

        def mousePressEvent(self, event) -> None:
            self._start_bbox = self.current_bbox()
            super().mousePressEvent(event)

        def mouseReleaseEvent(self, event) -> None:
            super().mouseReleaseEvent(event)
            if self._resizing:
                return
            if self._on_selected is not None:
                self._on_selected(self.annotation_key)
            before = self._start_bbox
            after = self.current_bbox()
            if self._on_changed is not None and before != after:
                self._on_changed(self.annotation_key, before, after)

    class _SelectablePolygonItem(QGraphicsPolygonItem):
        def __init__(
            self,
            annotation_key: str,
            interactive: bool,
            on_selected: Callable[[str], None] | None,
            parent: QGraphicsItem | None = None,
        ) -> None:
            super().__init__(parent)
            self.annotation_key = annotation_key
            self._interactive = interactive
            self._on_selected = on_selected
            self.set_interactive(interactive)

        def set_interactive(self, interactive: bool) -> None:
            self._interactive = interactive
            self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable, interactive)
            if not interactive and self.isSelected():
                self.setSelected(False)
            self.setAcceptedMouseButtons(
                Qt.MouseButton.LeftButton if interactive else Qt.MouseButton.NoButton
            )

        def mouseReleaseEvent(self, event) -> None:
            super().mouseReleaseEvent(event)
            if not self._interactive:
                return
            if event.button() != Qt.MouseButton.LeftButton:
                return
            if not self.isSelected():
                self.setSelected(True)
            if self._on_selected is not None:
                self._on_selected(self.annotation_key)

    class _SelectableMaskItem(QGraphicsPixmapItem):
        def __init__(
            self,
            annotation_key: str,
            interactive: bool,
            on_selected: Callable[[str], None] | None,
            parent: QGraphicsItem | None = None,
        ) -> None:
            super().__init__(parent)
            self.annotation_key = annotation_key
            self._interactive = interactive
            self._on_selected = on_selected
            self.setShapeMode(QGraphicsPixmapItem.ShapeMode.MaskShape)
            self.set_interactive(interactive)

        def set_interactive(self, interactive: bool) -> None:
            self._interactive = interactive
            self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable, interactive)
            if not interactive and self.isSelected():
                self.setSelected(False)
            self.setAcceptedMouseButtons(
                Qt.MouseButton.LeftButton if interactive else Qt.MouseButton.NoButton
            )

        def mouseReleaseEvent(self, event) -> None:
            super().mouseReleaseEvent(event)
            if not self._interactive:
                return
            if event.button() != Qt.MouseButton.LeftButton:
                return
            if not self.isSelected():
                self.setSelected(True)
            if self._on_selected is not None:
                self._on_selected(self.annotation_key)

    def clear_image(self) -> None:
        self._scene.clear()
        self._pixmap_item = None
        self._overlay_items.clear()
        self._bbox_overlay_items.clear()
        self._bbox_overlay_state.clear()
        self._polygon_overlay_items.clear()
        self._polygon_overlay_state.clear()
        self._mask_overlay_items.clear()
        self._mask_overlay_arrays.clear()
        self._mask_overlay_state.clear()
        self._mask_overlay_generation.clear()
        self._selected_mask_annotation_key = None
        self._brush_drag_active = False
        self._brush_drag_key = None
        self._brush_before_mask = None
        self._brush_work_mask = None
        self._eraser_drag_active = False
        self._eraser_drag_key = None
        self._eraser_before_mask = None
        self._eraser_work_mask = None
        self._point_overlay_items.clear()
        self._point_overlay_state.clear()
        self._manual_zoom = False
        self.resetTransform()

    def set_image(self, pixmap: QPixmap) -> None:
        self._scene.clear()
        self._pixmap_item = self._scene.addPixmap(pixmap)
        self._overlay_items.clear()
        self._bbox_overlay_items.clear()
        self._bbox_overlay_state.clear()
        self._polygon_overlay_items.clear()
        self._polygon_overlay_state.clear()
        self._mask_overlay_items.clear()
        self._mask_overlay_arrays.clear()
        self._mask_overlay_state.clear()
        self._mask_overlay_generation.clear()
        self._selected_mask_annotation_key = None
        self._brush_drag_active = False
        self._brush_drag_key = None
        self._brush_before_mask = None
        self._brush_work_mask = None
        self._eraser_drag_active = False
        self._eraser_drag_key = None
        self._eraser_before_mask = None
        self._eraser_work_mask = None
        self._point_overlay_items.clear()
        self._point_overlay_state.clear()
        self._scene.setSceneRect(0, 0, pixmap.width(), pixmap.height())
        self._manual_zoom = False
        self.resetTransform()
        self._fit_scene()

    def clear_overlays(self) -> None:
        for item in self._overlay_items:
            self._remove_scene_item(item)
        self._overlay_items.clear()
        self._bbox_overlay_items.clear()
        self._bbox_overlay_state.clear()
        self._polygon_overlay_items.clear()
        self._polygon_overlay_state.clear()
        self._mask_overlay_items.clear()
        self._mask_overlay_arrays.clear()
        self._mask_overlay_state.clear()
        self._mask_overlay_generation.clear()
        self._selected_mask_annotation_key = None
        self._brush_drag_active = False
        self._brush_drag_key = None
        self._brush_before_mask = None
        self._brush_work_mask = None
        self._eraser_drag_active = False
        self._eraser_drag_key = None
        self._eraser_before_mask = None
        self._eraser_work_mask = None
        self._point_overlay_items.clear()
        self._point_overlay_state.clear()

    def __del__(self) -> None:
        try:
            self._mask_raster_executor.shutdown(wait=False, cancel_futures=True)
        except Exception:
            pass

    def _remove_scene_item(self, item: Any) -> None:
        try:
            self._scene.removeItem(item)
        except RuntimeError:
            pass

    def _remove_scene_items(self, items: list[Any]) -> None:
        for item in items:
            self._remove_scene_item(item)

    def _track_overlay_item(self, item: Any) -> None:
        self._overlay_items.append(item)

    def _untrack_overlay_item(self, item: Any) -> None:
        while item in self._overlay_items:
            self._overlay_items.remove(item)

    def _on_mask_raster_ready(self, annotation_key: str, generation: int, rgba: object) -> None:
        current_generation = self._mask_overlay_generation.get(annotation_key)
        if current_generation != generation:
            return
        mask_entry = self._mask_overlay_items.get(annotation_key)
        if mask_entry is None:
            return
        if not isinstance(rgba, np.ndarray) or rgba.ndim != 3 or rgba.shape[2] != 4:
            return

        height, width = rgba.shape[:2]
        image = QImage(
            rgba.data,
            width,
            height,
            width * 4,
            QImage.Format.Format_RGBA8888,
        ).copy()
        pixmap = QPixmap.fromImage(image)

        pixmap_item = mask_entry.get("pixmap_item")
        if pixmap_item is None:
            pixmap_item = self._scene.addPixmap(pixmap)
            mask_entry["pixmap_item"] = pixmap_item
            self._overlay_items.append(pixmap_item)
        else:
            pixmap_item.setPixmap(pixmap)

    def set_tool_mode(self, mode: str) -> None:
        self._tool_mode = mode
        if mode == "pan_zoom":
            self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
            self.setCursor(Qt.CursorShape.OpenHandCursor)
        else:
            self.setDragMode(QGraphicsView.DragMode.NoDrag)
            if mode == "select":
                self.setCursor(Qt.CursorShape.ArrowCursor)
            elif mode == "brush":
                self.setCursor(self._build_brush_cursor())
            elif mode == "eraser":
                self.setCursor(self._build_eraser_cursor())
            else:
                self.unsetCursor()

    def set_annotation_callbacks(
        self,
        on_bbox_selected: Callable[[str], None] | None,
        on_bbox_changed: Callable[
            [str, tuple[float, float, float, float], tuple[float, float, float, float]], None
        ]
        | None,
        can_edit_mask: Callable[[], bool] | None,
        on_mask_brushed: Callable[[str | None, np.ndarray | None, np.ndarray], str | None] | None,
        on_mask_erased: Callable[[str, np.ndarray, np.ndarray], None] | None,
    ) -> None:
        self._on_bbox_selected = on_bbox_selected
        self._on_bbox_changed = on_bbox_changed
        self._can_edit_mask = can_edit_mask
        self._on_mask_brushed = on_mask_brushed
        self._on_mask_erased = on_mask_erased

    def set_bbox_overlays(
        self,
        overlays: list[tuple[tuple[float, float, float, float], str, QColor, str, bool, str]],
        id_font_size: int = 9,
    ) -> None:
        if self._pixmap_item is None:
            return

        scene_bounds = self._scene.sceneRect()
        is_select_mode = self._tool_mode == "select"

        seen_keys: set[str] = set()
        for index, overlay in enumerate(overlays):
            (x, y, w, h), label, color, anno_id, is_selected, annotation_key = overlay
            if w <= 0 or h <= 0:
                continue

            key = annotation_key if isinstance(annotation_key, str) and annotation_key else f"bbox:{index}"
            seen_keys.add(key)
            state = (
                float(x),
                float(y),
                float(w),
                float(h),
                label,
                color.rgba(),
                anno_id,
                bool(is_selected),
                bool(is_select_mode),
                int(id_font_size),
            )
            if self._bbox_overlay_state.get(key) == state:
                continue

            previous = self._bbox_overlay_items.pop(key, None)
            if previous is not None:
                self._remove_scene_item(previous)
                self._untrack_overlay_item(previous)

            rect_item = AnnotationView._EditableBBoxItem(
                annotation_key=key,
                bbox=(float(x), float(y), float(w), float(h)),
                color=color,
                label=label,
                anno_id=anno_id,
                id_font_size=id_font_size,
                selected=is_selected,
                interactive=is_select_mode,
                scene_bounds=scene_bounds,
                on_selected=self._on_bbox_selected,
                on_changed=self._on_bbox_changed,
            )
            self._scene.addItem(rect_item)
            self._track_overlay_item(rect_item)
            self._bbox_overlay_items[key] = rect_item
            self._bbox_overlay_state[key] = state

        stale_keys = [key for key in self._bbox_overlay_items.keys() if key not in seen_keys]
        for key in stale_keys:
            item = self._bbox_overlay_items.pop(key, None)
            if item is not None:
                self._remove_scene_item(item)
                self._untrack_overlay_item(item)
            self._bbox_overlay_state.pop(key, None)

    def set_segmentation_overlays(
        self,
        polygon_overlays: list[
            tuple[list[list[tuple[float, float]]], tuple[float, float] | None, str, QColor, str, bool, str]
        ],
        mask_overlays: list[
            tuple[np.ndarray, tuple[float, float] | None, str, QColor, str, bool, str]
        ],
        id_font_size: int = 9,
    ) -> None:
        if self._pixmap_item is None:
            return

        is_select_mode = self._tool_mode == "select"
        self._selected_mask_annotation_key = None

        seen_polygon_keys: set[str] = set()
        for index, overlay in enumerate(polygon_overlays):
            if len(overlay) == 7:
                polygons, anchor, label, color, anno_id, is_selected, annotation_key = overlay
            else:
                polygons, anchor, label, color, anno_id, is_selected = overlay
                annotation_key = f"polygon:{index}"

            key = annotation_key if isinstance(annotation_key, str) and annotation_key else f"polygon:{index}"
            seen_polygon_keys.add(key)
            state = (
                tuple(tuple(tuple(point) for point in polygon) for polygon in polygons),
                anchor,
                label,
                color.rgba(),
                anno_id,
                bool(is_selected),
                bool(is_select_mode),
                int(id_font_size),
            )
            if self._polygon_overlay_state.get(key) == state:
                continue

            previous_items = self._polygon_overlay_items.pop(key, None)
            if previous_items is not None:
                self._remove_scene_items(previous_items)
                for item in previous_items:
                    self._untrack_overlay_item(item)

            pen = QPen(color)
            pen.setWidth(4 if is_selected else 2)
            pen.setJoinStyle(Qt.PenJoinStyle.MiterJoin)
            pen.setCapStyle(Qt.PenCapStyle.SquareCap)

            fill_color = QColor(color)
            fill_color.setAlpha(min(96, max(24, color.alpha() // 3)))
            brush = QBrush(fill_color)

            created_items: list[Any] = []

            for polygon in polygons:
                qpolygon = QPolygonF([QPointF(x, y) for x, y in polygon])
                polygon_item = AnnotationView._SelectablePolygonItem(
                    annotation_key=key,
                    interactive=is_select_mode,
                    on_selected=self._on_bbox_selected,
                )
                polygon_item.setPolygon(qpolygon)
                polygon_item.setPen(pen)
                polygon_item.setBrush(brush)
                self._scene.addItem(polygon_item)
                self._track_overlay_item(polygon_item)
                created_items.append(polygon_item)

            label_items = self._create_overlay_labels(anchor, label, color, anno_id, id_font_size)
            for item in label_items:
                if item is not None:
                    self._track_overlay_item(item)
                    created_items.append(item)

            self._polygon_overlay_items[key] = created_items
            self._polygon_overlay_state[key] = state

        stale_polygon_keys = [key for key in self._polygon_overlay_items.keys() if key not in seen_polygon_keys]
        for key in stale_polygon_keys:
            previous_items = self._polygon_overlay_items.pop(key, None)
            if previous_items is not None:
                self._remove_scene_items(previous_items)
                for item in previous_items:
                    self._untrack_overlay_item(item)
            self._polygon_overlay_state.pop(key, None)

        seen_mask_keys: set[str] = set()
        for index, overlay in enumerate(mask_overlays):
            if len(overlay) == 7:
                mask_array, anchor, label, color, anno_id, is_selected, annotation_key = overlay
            else:
                mask_array, anchor, label, color, anno_id, is_selected = overlay
                annotation_key = f"mask:{index}"

            if mask_array.ndim == 3:
                mask_array = mask_array[:, :, 0]
            if mask_array.ndim != 2:
                continue

            key = annotation_key if isinstance(annotation_key, str) and annotation_key else f"mask:{index}"
            seen_mask_keys.add(key)
            canvas_mask = self._mask_to_canvas(mask_array)
            self._mask_overlay_arrays[key] = canvas_mask
            if bool(is_selected):
                self._selected_mask_annotation_key = key
            fill_color = QColor(color)
            fill_color.setAlpha(min(140, max(40, color.alpha() // (2 if is_selected else 3))))

            state = (
                int(id(canvas_mask)),
                canvas_mask.shape,
                anchor,
                label,
                fill_color.rgba(),
                anno_id,
                bool(is_selected),
                bool(is_select_mode),
                int(id_font_size),
            )

            mask_entry = self._mask_overlay_items.get(key)
            if mask_entry is None:
                pixmap_item = AnnotationView._SelectableMaskItem(
                    annotation_key=key,
                    interactive=is_select_mode,
                    on_selected=self._on_bbox_selected,
                )
                self._scene.addItem(pixmap_item)
                mask_entry = {
                    "pixmap_item": pixmap_item,
                    "label_item": None,
                    "id_item": None,
                }
                self._track_overlay_item(mask_entry["pixmap_item"])
                self._mask_overlay_items[key] = mask_entry

            pixmap_item = mask_entry.get("pixmap_item")
            if isinstance(pixmap_item, AnnotationView._SelectableMaskItem):
                pixmap_item.set_interactive(is_select_mode)

            if self._mask_overlay_state.get(key) != state:
                rgba_color = (
                    fill_color.red(),
                    fill_color.green(),
                    fill_color.blue(),
                    fill_color.alpha(),
                )
                generation = self._mask_overlay_generation.get(key, 0) + 1
                self._mask_overlay_generation[key] = generation
                mask_copy = np.array(canvas_mask, copy=True)
                future = self._mask_raster_executor.submit(_build_mask_rgba, mask_copy, rgba_color)

                def _emit_ready(result_future, annotation_key: str = key, generation_id: int = generation) -> None:
                    try:
                        rgba_result = result_future.result()
                    except Exception:
                        return
                    self._mask_raster_bridge.raster_ready.emit(annotation_key, generation_id, rgba_result)

                future.add_done_callback(_emit_ready)
                self._mask_overlay_state[key] = state

            for label_item_key in ("label_item", "id_item"):
                previous_item = mask_entry.get(label_item_key)
                if previous_item is not None:
                    self._remove_scene_item(previous_item)
                    self._untrack_overlay_item(previous_item)
                mask_entry[label_item_key] = None

            label_item, id_item = self._create_overlay_labels(anchor, label, color, anno_id, id_font_size)
            if label_item is not None:
                self._track_overlay_item(label_item)
            if id_item is not None:
                self._track_overlay_item(id_item)
            mask_entry["label_item"] = label_item
            mask_entry["id_item"] = id_item

        stale_mask_keys = [key for key in self._mask_overlay_items.keys() if key not in seen_mask_keys]
        for key in stale_mask_keys:
            mask_entry = self._mask_overlay_items.pop(key, None)
            if mask_entry is None:
                continue
            for item_key in ("pixmap_item", "label_item", "id_item"):
                item = mask_entry.get(item_key)
                if item is not None:
                    self._remove_scene_item(item)
                    self._untrack_overlay_item(item)
            self._mask_overlay_state.pop(key, None)
            self._mask_overlay_generation.pop(key, None)
            self._mask_overlay_arrays.pop(key, None)

    def _set_mask_entry_pixmap(self, mask_entry: dict[str, Any], rgba: np.ndarray) -> None:
        if not isinstance(rgba, np.ndarray) or rgba.ndim != 3 or rgba.shape[2] != 4:
            return
        height, width = rgba.shape[:2]
        image = QImage(
            rgba.data,
            width,
            height,
            width * 4,
            QImage.Format.Format_RGBA8888,
        ).copy()
        pixmap = QPixmap.fromImage(image)
        pixmap_item = mask_entry.get("pixmap_item")
        if pixmap_item is not None:
            pixmap_item.setPixmap(pixmap)

    def _render_mask_overlay(self, annotation_key: str, mask_array: np.ndarray) -> None:
        mask_entry = self._mask_overlay_items.get(annotation_key)
        if mask_entry is None:
            return
        state = self._mask_overlay_state.get(annotation_key)
        if not isinstance(state, tuple) or len(state) < 5:
            return
        fill_rgba = state[4]
        if not isinstance(fill_rgba, int):
            return
        color = QColor.fromRgba(fill_rgba)
        rgba = _build_mask_rgba(
            mask_array,
            (color.red(), color.green(), color.blue(), color.alpha()),
        )
        self._set_mask_entry_pixmap(mask_entry, rgba)

    def _erase_mask_at(self, annotation_key: str, scene_pos: QPointF) -> bool:
        mask_array = self._eraser_work_mask
        if mask_array is None or mask_array.ndim != 2:
            return False

        h, w = mask_array.shape
        cx = int(round(float(scene_pos.x())))
        cy = int(round(float(scene_pos.y())))
        radius = max(1, int(self._eraser_size_px) // 2)

        min_x = max(0, cx - radius)
        max_x = min(w - 1, cx + radius)
        min_y = max(0, cy - radius)
        max_y = min(h - 1, cy + radius)
        if min_x > max_x or min_y > max_y:
            return False

        region = mask_array[min_y : max_y + 1, min_x : max_x + 1]
        if region.size == 0:
            return False

        yy, xx = np.ogrid[min_y : max_y + 1, min_x : max_x + 1]
        disk = (xx - cx) ** 2 + (yy - cy) ** 2 <= radius * radius
        foreground = region > 0
        to_clear = disk & foreground
        if not np.any(to_clear):
            return False

        region[to_clear] = 0
        self._render_mask_overlay(annotation_key, mask_array)
        return True

    def _paint_mask_at(self, annotation_key: str | None, scene_pos: QPointF) -> bool:
        mask_array = self._brush_work_mask
        if mask_array is None or mask_array.ndim != 2:
            return False

        h, w = mask_array.shape
        cx = int(round(float(scene_pos.x())))
        cy = int(round(float(scene_pos.y())))
        radius = max(1, int(self._brush_size_px) // 2)

        min_x = max(0, cx - radius)
        max_x = min(w - 1, cx + radius)
        min_y = max(0, cy - radius)
        max_y = min(h - 1, cy + radius)
        if min_x > max_x or min_y > max_y:
            return False

        region = mask_array[min_y : max_y + 1, min_x : max_x + 1]
        if region.size == 0:
            return False

        yy, xx = np.ogrid[min_y : max_y + 1, min_x : max_x + 1]
        disk = (xx - cx) ** 2 + (yy - cy) ** 2 <= radius * radius
        to_set = disk & (region == 0)
        if not np.any(to_set):
            return False

        region[to_set] = 1
        if isinstance(annotation_key, str):
            self._render_mask_overlay(annotation_key, mask_array)
        return True

    def mousePressEvent(self, event) -> None:
        if self._tool_mode == "brush" and event.button() == Qt.MouseButton.LeftButton:
            if self._can_edit_mask is not None and not self._can_edit_mask():
                event.accept()
                return

            selected_key = self._selected_mask_annotation_key
            source_mask: np.ndarray | None = None
            if isinstance(selected_key, str):
                source_mask = self._mask_overlay_arrays.get(selected_key)
                if isinstance(source_mask, np.ndarray):
                    source_mask = self._mask_to_canvas(source_mask)

            if source_mask is None:
                scene_shape = self._scene_mask_shape()
                if scene_shape is None:
                    event.accept()
                    return
                source_mask = np.zeros(scene_shape, dtype=np.uint8)

            self._brush_drag_active = True
            self._brush_drag_key = selected_key if isinstance(selected_key, str) else None
            self._brush_before_mask = np.array(source_mask, dtype=np.uint8, copy=True)
            self._brush_work_mask = np.array(source_mask, dtype=np.uint8, copy=True)
            scene_pos = self.mapToScene(event.position().toPoint())
            self._paint_mask_at(self._brush_drag_key, scene_pos)

            if self._brush_drag_key is None and self._on_mask_brushed is not None:
                created_key = self._on_mask_brushed(None, self._brush_before_mask, self._brush_work_mask)
                if isinstance(created_key, str):
                    self._brush_drag_key = created_key
                    self._selected_mask_annotation_key = created_key
                    self._mask_overlay_arrays[created_key] = np.array(
                        self._brush_work_mask,
                        dtype=np.uint8,
                        copy=True,
                    )
                    # Continue drag edits from current stroke state after the initial creation.
                    self._brush_before_mask = np.array(self._brush_work_mask, dtype=np.uint8, copy=True)
            event.accept()
            return

        if self._tool_mode != "eraser" or event.button() != Qt.MouseButton.LeftButton:
            super().mousePressEvent(event)
            return

        if self._can_edit_mask is not None and not self._can_edit_mask():
            event.accept()
            return

        key = self._selected_mask_annotation_key
        if not isinstance(key, str):
            event.accept()
            return

        source_mask = self._mask_overlay_arrays.get(key)
        if not isinstance(source_mask, np.ndarray) or source_mask.ndim != 2:
            event.accept()
            return

        self._eraser_drag_active = True
        self._eraser_drag_key = key
        self._eraser_before_mask = np.array(source_mask, dtype=np.uint8, copy=True)
        self._eraser_work_mask = np.array(source_mask, dtype=np.uint8, copy=True)
        scene_pos = self.mapToScene(event.position().toPoint())
        self._erase_mask_at(key, scene_pos)
        event.accept()

    def mouseMoveEvent(self, event) -> None:
        if self._tool_mode == "brush" and self._brush_drag_active:
            scene_pos = self.mapToScene(event.position().toPoint())
            self._paint_mask_at(self._brush_drag_key, scene_pos)
            event.accept()
            return
        if self._tool_mode == "eraser" and self._eraser_drag_active and self._eraser_drag_key is not None:
            scene_pos = self.mapToScene(event.position().toPoint())
            self._erase_mask_at(self._eraser_drag_key, scene_pos)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if self._tool_mode == "brush" and event.button() == Qt.MouseButton.LeftButton:
            if not self._brush_drag_active:
                event.accept()
                return

            key = self._brush_drag_key
            before = self._brush_before_mask
            after = self._brush_work_mask
            self._brush_drag_active = False
            self._brush_drag_key = None
            self._brush_before_mask = None
            self._brush_work_mask = None

            if isinstance(after, np.ndarray):
                if isinstance(key, str):
                    self._mask_overlay_arrays[key] = np.array(after, dtype=np.uint8, copy=True)
                if self._on_mask_brushed is not None and (
                    not isinstance(before, np.ndarray) or not np.array_equal(before, after)
                ):
                    _ = self._on_mask_brushed(
                        key if isinstance(key, str) else None,
                        before if isinstance(before, np.ndarray) else None,
                        after,
                    )
            event.accept()
            return

        if self._tool_mode != "eraser" or event.button() != Qt.MouseButton.LeftButton:
            super().mouseReleaseEvent(event)
            return

        if not self._eraser_drag_active:
            event.accept()
            return

        key = self._eraser_drag_key
        before = self._eraser_before_mask
        after = self._eraser_work_mask
        self._eraser_drag_active = False
        self._eraser_drag_key = None
        self._eraser_before_mask = None
        self._eraser_work_mask = None

        if (
            isinstance(key, str)
            and isinstance(before, np.ndarray)
            and isinstance(after, np.ndarray)
            and not np.array_equal(before, after)
        ):
            self._mask_overlay_arrays[key] = np.array(after, dtype=np.uint8, copy=True)
            if self._on_mask_erased is not None:
                self._on_mask_erased(key, before, after)
        event.accept()

    def _create_overlay_labels(
        self,
        anchor: tuple[float, float] | None,
        label: str,
        color: QColor,
        anno_id: str,
        id_font_size: int,
    ) -> tuple[Any | None, Any | None]:
        if anchor is None:
            return (None, None)

        x, y = anchor
        label_item: Any | None = None
        id_item: Any | None = None

        if label:
            label_item = self._scene.addSimpleText(label)
            label_item.setBrush(color)
            label_item.setPos(float(x), max(0.0, float(y) - 18.0))

        if anno_id:
            id_font = QFont()
            id_font.setPointSize(max(1, int(id_font_size)))
            id_item = self._scene.addSimpleText(anno_id)
            id_item.setFont(id_font)
            id_item.setBrush(QColor("black"))
            br = id_item.boundingRect()
            id_item.setPos(float(x) - br.width() / 2.0, float(y) - br.height() / 2.0)

        return (label_item, id_item)

    def _add_overlay_labels(
        self,
        anchor: tuple[float, float] | None,
        label: str,
        color: QColor,
        anno_id: str,
        id_font_size: int,
    ) -> None:
        label_item, id_item = self._create_overlay_labels(anchor, label, color, anno_id, id_font_size)
        if label_item is not None:
            self._track_overlay_item(label_item)
        if id_item is not None:
            self._track_overlay_item(id_item)

    def set_point_overlays(
        self,
        points: list[tuple[float, float, QColor, str, str]],
        id_font_size: int = 9,
    ) -> None:
        """Draw a small cross marker and optional ID label at each point."""
        if self._pixmap_item is None:
            return

        seen_point_keys: set[str] = set()
        for index, point in enumerate(points):
            if len(point) == 5:
                x, y, color, anno_id, annotation_key = point
            else:
                x, y, color, anno_id = point
                annotation_key = f"point:{index}"

            key = annotation_key if isinstance(annotation_key, str) and annotation_key else f"point:{index}"
            seen_point_keys.add(key)
            state = (
                float(x),
                float(y),
                color.rgba(),
                anno_id,
                int(id_font_size),
            )
            if self._point_overlay_state.get(key) == state:
                continue

            previous_items = self._point_overlay_items.pop(key, None)
            if previous_items is not None:
                self._remove_scene_items(previous_items)
                for item in previous_items:
                    self._untrack_overlay_item(item)

            pen = QPen(color)
            pen.setWidth(2)
            r = 5.0
            h_item = self._scene.addLine(x - r, y, x + r, y, pen)
            v_item = self._scene.addLine(x, y - r, x, y + r, pen)
            created_items: list[Any] = [h_item, v_item]
            self._track_overlay_item(h_item)
            self._track_overlay_item(v_item)

            if anno_id:
                id_font = QFont()
                id_font.setPointSize(max(1, int(id_font_size)))
                id_item = self._scene.addSimpleText(anno_id)
                id_item.setFont(id_font)
                id_item.setBrush(QColor("black"))
                id_item.setPos(x + r + 3.0, y - id_item.boundingRect().height() / 2.0)
                self._track_overlay_item(id_item)
                created_items.append(id_item)

            self._point_overlay_items[key] = created_items
            self._point_overlay_state[key] = state

        stale_point_keys = [key for key in self._point_overlay_items.keys() if key not in seen_point_keys]
        for key in stale_point_keys:
            previous_items = self._point_overlay_items.pop(key, None)
            if previous_items is not None:
                self._remove_scene_items(previous_items)
                for item in previous_items:
                    self._untrack_overlay_item(item)
            self._point_overlay_state.pop(key, None)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if not self._manual_zoom:
            self._fit_scene()

    def wheelEvent(self, event: QWheelEvent) -> None:
        if self._pixmap_item is None:
            super().wheelEvent(event)
            return

        zoom_in_factor = 1.25
        zoom_out_factor = 1 / zoom_in_factor
        if event.angleDelta().y() > 0:
            self.scale(zoom_in_factor, zoom_in_factor)
        else:
            self.scale(zoom_out_factor, zoom_out_factor)
        self._manual_zoom = True

    def _fit_scene(self) -> None:
        if self._pixmap_item is None:
            return
        self.fitInView(self._scene.sceneRect(), Qt.AspectRatioMode.KeepAspectRatio)


class ImageListController:
    """Provides paginated image loading into the left-panel list view."""

    def __init__(
        self,
        list_view: QListView,
        page_size: int = IMAGE_LIST_PAGE_SIZE,
        on_selection_changed: Callable[[Path | None], None] | None = None,
    ) -> None:
        self._list_view = list_view
        self._page_size = page_size
        self._model = QStandardItemModel(self._list_view)
        self._project: Project | None = None
        self._on_selection_changed = on_selection_changed
        self._offset = 0
        self._is_loading = False
        self._has_more = True

        self._list_view.setModel(self._model)
        scrollbar = self._list_view.verticalScrollBar()
        scrollbar.valueChanged.connect(self._on_scroll)
        self._list_view.selectionModel().currentChanged.connect(self._on_current_changed)

    def clear(self) -> None:
        self._project = None
        self._offset = 0
        self._is_loading = False
        self._has_more = False
        self._model.clear()

    def set_project(self, project: Project | None) -> None:
        self._project = project
        self._offset = 0
        self._is_loading = False
        self._has_more = project is not None
        self._model.clear()
        self.load_next_page()

    def load_next_page(self) -> None:
        if self._project is None or not self._has_more or self._is_loading:
            return

        self._is_loading = True
        index = self._project.get_index()
        try:
            assets = index.list_assets(limit=self._page_size, offset=self._offset)
        finally:
            index.close()

        if not assets:
            self._has_more = False
            self._is_loading = False
            return

        for asset in assets:
            resolved_path = self._resolve_asset_path(asset.rel_path, asset.source_path)
            if resolved_path is not None:
                label = resolved_path.name
                tooltip = str(resolved_path)
            else:
                label = f"asset:{asset.id}"
                tooltip = label

            item = QStandardItem(label)
            item.setEditable(False)
            item.setToolTip(tooltip)
            item.setData(str(resolved_path) if resolved_path is not None else None, IMAGE_PATH_ROLE)
            self._model.appendRow(item)

        loaded_count = len(assets)
        self._offset += loaded_count
        self._has_more = loaded_count == self._page_size
        self._is_loading = False

    def _on_scroll(self, value: int) -> None:
        scrollbar = self._list_view.verticalScrollBar()
        threshold = max(0, scrollbar.maximum() - 2)
        if value >= threshold:
            self.load_next_page()

    def _on_current_changed(self, current, previous) -> None:
        del previous
        if self._on_selection_changed is None:
            return

        if not current.isValid():
            self._on_selection_changed(None)
            return

        path_value = self._model.data(current, IMAGE_PATH_ROLE)
        if path_value:
            self._on_selection_changed(Path(path_value))
            return

        self._on_selection_changed(None)

    def _resolve_asset_path(
        self,
        rel_path: str | None,
        source_path: str | None,
    ) -> Path | None:
        if self._project is None:
            return None
        if rel_path:
            return self._project.path / rel_path
        if source_path:
            return Path(source_path)
        return None
class _CategorySortProxyModel(QSortFilterProxyModel):
    def lessThan(self, left: QModelIndex, right: QModelIndex) -> bool:
        if left.column() == 1:
            left_value = left.data(Qt.ItemDataRole.DisplayRole)
            right_value = right.data(Qt.ItemDataRole.DisplayRole)
            try:
                return int(left_value) < int(right_value)
            except (TypeError, ValueError):
                return str(left_value or "") < str(right_value or "")

        if left.column() == 2:
            left_value = str(left.data(Qt.ItemDataRole.DisplayRole) or "").casefold()
            right_value = str(right.data(Qt.ItemDataRole.DisplayRole) or "").casefold()
            return left_value < right_value

        return left.row() < right.row()


class _AnnotationSortProxyModel(QSortFilterProxyModel):
    def lessThan(self, left: QModelIndex, right: QModelIndex) -> bool:
        if left.column() == 1:
            left_value = left.data(Qt.ItemDataRole.DisplayRole)
            right_value = right.data(Qt.ItemDataRole.DisplayRole)
            try:
                return int(left_value) < int(right_value)
            except (TypeError, ValueError):
                return str(left_value or "") < str(right_value or "")

        if left.column() in (2, 3):
            left_value = str(left.data(Qt.ItemDataRole.DisplayRole) or "").casefold()
            right_value = str(right.data(Qt.ItemDataRole.DisplayRole) or "").casefold()
            return left_value < right_value

        return left.row() < right.row()


class ModalityListController:
    """Renders project modalities as a visibility table."""

    def __init__(
        self,
        table_view: QTableView,
        on_visibility_changed: Callable[[str, bool], None] | None = None,
    ) -> None:
        self._table_view = table_view
        self._model = QStandardItemModel(0, 2, self._table_view)
        self._on_visibility_changed = on_visibility_changed
        self._suppress_changes = False

        self._model.setHorizontalHeaderLabels(["Visible", "Modality"])
        self._table_view.setModel(self._model)
        self._table_view.setAlternatingRowColors(True)
        self._table_view.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._table_view.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self._table_view.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._table_view.verticalHeader().setVisible(False)
        self._table_view.setWordWrap(False)

        header = self._table_view.horizontalHeader()
        if header is not None:
            header.setHighlightSections(False)
            header.setSectionsClickable(False)
            header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
            header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)

        self._model.itemChanged.connect(self._on_item_changed)

    def clear(self) -> None:
        if self._model.rowCount() > 0:
            self._model.removeRows(0, self._model.rowCount())

    def set_modalities(self, modalities: list[str], visibility_by_name: dict[str, bool]) -> None:
        self._suppress_changes = True
        self.clear()

        for modality in modalities:
            visible_item = QStandardItem()
            visible_item.setEditable(False)
            visible_item.setCheckable(True)
            visible_item.setCheckState(
                Qt.CheckState.Checked
                if visibility_by_name.get(modality, True)
                else Qt.CheckState.Unchecked
            )
            visible_item.setData(modality, Qt.ItemDataRole.UserRole)

            modality_item = QStandardItem(modality)
            modality_item.setEditable(False)
            modality_item.setData(modality, Qt.ItemDataRole.UserRole)

            self._model.appendRow([visible_item, modality_item])

        self._suppress_changes = False

    def _on_item_changed(self, item: QStandardItem) -> None:
        if self._suppress_changes or item.column() != 0:
            return

        modality = item.data(Qt.ItemDataRole.UserRole)
        if not isinstance(modality, str):
            return

        visible = item.checkState() == Qt.CheckState.Checked
        if self._on_visibility_changed is not None:
            self._on_visibility_changed(modality, visible)


class CategoryListController:
    """Renders categories as a table and emits visibility/color changes."""

    def __init__(
        self,
        table_view: QTableView,
        on_visibility_changed: Callable[[int, bool], None] | None = None,
        on_name_changed: Callable[[int, str], None] | None = None,
        on_color_changed: Callable[[int, str], None] | None = None,
    ) -> None:
        self._table_view = table_view
        self._model = QStandardItemModel(0, 4, self._table_view)
        self._proxy_model = _CategorySortProxyModel(self._table_view)
        self._on_visibility_changed = on_visibility_changed
        self._on_name_changed = on_name_changed
        self._on_color_changed = on_color_changed
        self._suppress_changes = False
        self._sort_section = 1
        self._sort_order = Qt.SortOrder.AscendingOrder

        self._model.setHorizontalHeaderLabels(["Visibility", "ID", "Name", "Color"])
        self._proxy_model.setSourceModel(self._model)
        self._proxy_model.setDynamicSortFilter(True)
        self._table_view.setModel(self._proxy_model)
        self._table_view.setAlternatingRowColors(True)
        self._table_view.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._table_view.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self._table_view.setEditTriggers(
            QAbstractItemView.EditTrigger.DoubleClicked
            | QAbstractItemView.EditTrigger.EditKeyPressed
            | QAbstractItemView.EditTrigger.SelectedClicked
        )
        self._table_view.verticalHeader().setVisible(False)
        self._table_view.setWordWrap(False)

        header = self._table_view.horizontalHeader()
        if header is not None:
            header.setHighlightSections(False)
            header.setSectionsClickable(True)
            header.setSortIndicatorShown(True)
            header.setSortIndicator(self._sort_section, self._sort_order)
            header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
            header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
            header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
            header.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
            header.sectionClicked.connect(self._on_header_clicked)

        self._model.itemChanged.connect(self._on_item_changed)
        self._table_view.doubleClicked.connect(self._on_index_double_clicked)

    def clear(self) -> None:
        if self._model.rowCount() > 0:
            self._model.removeRows(0, self._model.rowCount())

    def set_categories(
        self,
        categories: list[dict[str, Any]],
        visibility_by_id: dict[int, bool],
        colors_by_id: dict[int, str],
    ) -> None:
        self._suppress_changes = True
        self.clear()

        for category in categories:
            category_id = _category_id_value(category)
            if category_id is None:
                continue

            visible_item = QStandardItem()
            visible_item.setEditable(False)
            visible_item.setCheckable(True)
            visible = visibility_by_id.get(category_id, True)
            visible_item.setCheckState(Qt.CheckState.Checked if visible else Qt.CheckState.Unchecked)

            id_item = QStandardItem(str(category_id))
            id_item.setEditable(False)

            name_item = QStandardItem(_category_label(category, category_id))
            name_item.setEditable(True)

            color_hex = colors_by_id.get(
                category_id,
                _normalize_category_color(category.get("color"), category_id),
            )
            color_item = QStandardItem("")
            color_item.setEditable(False)
            self._apply_color_item_style(color_item, color_hex)

            for item in (visible_item, id_item, name_item, color_item):
                item.setData(category_id, CATEGORY_ID_ROLE)

            self._model.appendRow([visible_item, id_item, name_item, color_item])

        self._suppress_changes = False
        self._table_view.sortByColumn(self._sort_section, self._sort_order)

    def _on_item_changed(self, item: QStandardItem) -> None:
        if self._suppress_changes:
            return

        category_id = item.data(CATEGORY_ID_ROLE)
        if not isinstance(category_id, int):
            return

        if item.column() == 0:
            visible = item.checkState() == Qt.CheckState.Checked
            if self._on_visibility_changed is not None:
                self._on_visibility_changed(category_id, visible)
            return

        if item.column() == 2:
            cleaned_name = item.text().strip()
            if not cleaned_name:
                cleaned_name = f"Category {category_id}"
                self._suppress_changes = True
                item.setText(cleaned_name)
                self._suppress_changes = False
            if self._on_name_changed is not None:
                self._on_name_changed(category_id, cleaned_name)

    def _on_index_double_clicked(self, index: QModelIndex) -> None:
        if not index.isValid() or index.column() != 3:
            return

        source_index = self._proxy_model.mapToSource(index)
        if not source_index.isValid():
            return

        category_id = self._category_id_for_row(source_index.row())
        if category_id is None:
            return

        color_item = self._model.item(source_index.row(), 3)
        if color_item is None:
            return

        current_color = QColor(color_item.text())
        if not current_color.isValid():
            current_color = _default_category_color(category_id)

        selected = QColorDialog.getColor(
            current_color,
            self._table_view.window(),
            "Select Category Color",
        )
        if not selected.isValid():
            return

        color_hex = selected.name(QColor.NameFormat.HexRgb).upper()

        self._suppress_changes = True
        color_item.setText("")
        self._apply_color_item_style(color_item, color_hex)
        self._suppress_changes = False

        if self._on_color_changed is not None:
            self._on_color_changed(category_id, color_hex)

    def _category_id_for_row(self, row: int) -> int | None:
        item = self._model.item(row, 0)
        if item is None:
            return None
        category_id = item.data(CATEGORY_ID_ROLE)
        if isinstance(category_id, int):
            return category_id
        return None

    def selected_category_id(self) -> int | None:
        selection_model = self._table_view.selectionModel()
        if selection_model is None:
            return None

        selected_rows = selection_model.selectedRows()
        if not selected_rows:
            return None

        source_index = self._proxy_model.mapToSource(selected_rows[0])
        if not source_index.isValid():
            return None

        return self._category_id_for_row(source_index.row())

    def _on_header_clicked(self, section: int) -> None:
        if section not in (1, 2):
            return

        if self._sort_section == section:
            self._sort_order = (
                Qt.SortOrder.DescendingOrder
                if self._sort_order == Qt.SortOrder.AscendingOrder
                else Qt.SortOrder.AscendingOrder
            )
        else:
            self._sort_section = section
            self._sort_order = Qt.SortOrder.AscendingOrder

        header = self._table_view.horizontalHeader()
        if header is not None:
            header.setSortIndicator(self._sort_section, self._sort_order)

        self._table_view.sortByColumn(self._sort_section, self._sort_order)

    def _apply_color_item_style(self, item: QStandardItem, color_hex: str) -> None:
        color = QColor(color_hex)
        if not color.isValid():
            color = QColor("#808080")
        normalized_hex = color.name(QColor.NameFormat.HexRgb).upper()
        item.setData(normalized_hex, CATEGORY_COLOR_ROLE)
        item.setBackground(color)
        item.setForeground(QColor("#000000") if color.lightness() > 140 else QColor("#FFFFFF"))
        item.setToolTip(f"Double-click to customize this category color ({normalized_hex})")


class AnnotationListController(QObject):

    def __init__(
        self,
        table_view: QTableView,
        on_visibility_changed: Callable[[str, bool], None] | None = None,
        on_selection_changed: Callable[[str | None], None] | None = None,
    ) -> None:
        self._table_view = table_view
        self._model = QStandardItemModel(0, 4, self._table_view)
        self._proxy_model = _AnnotationSortProxyModel(self._table_view)
        self._on_visibility_changed = on_visibility_changed
        self._on_selection_changed = on_selection_changed
        self._suppress_changes = False
        self._suppress_selection_changes = False
        self._pressed_selected_keys: list[str] = []
        self._pressed_clicked_key: str | None = None
        self._pressed_modifiers: Qt.KeyboardModifier = Qt.KeyboardModifier.NoModifier
        self._sort_section = 1
        self._sort_order = Qt.SortOrder.AscendingOrder
        self._model.setHorizontalHeaderLabels(["Visibility", "ID", "Category", "Type"])
        self._proxy_model.setSourceModel(self._model)
        self._proxy_model.setDynamicSortFilter(True)
        self._table_view.setModel(self._proxy_model)
        self._table_view.setAlternatingRowColors(True)
        self._table_view.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._table_view.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self._table_view.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._table_view.verticalHeader().setVisible(False)
        selection_model = self._table_view.selectionModel()
        if selection_model is not None:
            selection_model.selectionChanged.connect(self._on_selection_changed_internal)
        self._table_view.pressed.connect(self._on_table_pressed)
        self._table_view.clicked.connect(self._on_table_clicked)

        header = self._table_view.horizontalHeader()
        if header is not None:
            header.setHighlightSections(False)
            header.setSectionsClickable(True)
            header.setSortIndicatorShown(True)
            header.setSortIndicator(self._sort_section, self._sort_order)
            header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
            header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
            header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
            header.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
            header.sectionClicked.connect(self._on_header_clicked)

        self._model.itemChanged.connect(self._on_item_changed)

    def clear(self) -> None:
        if self._model.rowCount() > 0:
            self._model.removeRows(0, self._model.rowCount())

    def set_rows(
        self,
        rows: list[tuple[str, bool, str, str, str]],
        selected_annotation_keys: list[str] | None = None,
    ) -> None:
        self._suppress_changes = True
        self._suppress_selection_changes = True
        self.clear()
        for annotation_key, visible, row_id, category, annotype in rows:
            visible_item = QStandardItem()
            visible_item.setEditable(False)
            visible_item.setCheckable(True)
            visible_item.setCheckState(Qt.CheckState.Checked if visible else Qt.CheckState.Unchecked)
            visible_item.setData(annotation_key, ANNOTATION_KEY_ROLE)

            id_item = QStandardItem(row_id)
            id_item.setEditable(False)
            category_item = QStandardItem(category)
            category_item.setEditable(False)
            type_item = QStandardItem(annotype)
            type_item.setEditable(False)
            self._model.appendRow([visible_item, id_item, category_item, type_item])
        self._suppress_changes = False
        self._table_view.sortByColumn(self._sort_section, self._sort_order)

        selection_model = self._table_view.selectionModel()
        if selection_model is not None:
            selection_model.clearSelection()
            requested_keys = [key for key in (selected_annotation_keys or []) if isinstance(key, str)]
            if requested_keys:
                requested_key_set = set(requested_keys)
                for row in range(self._model.rowCount()):
                    source_index = self._model.index(row, 0)
                    row_key = self._model.data(source_index, ANNOTATION_KEY_ROLE)
                    if row_key not in requested_key_set:
                        continue
                    proxy_index = self._proxy_model.mapFromSource(source_index)
                    if proxy_index.isValid():
                        selection_model.select(
                            proxy_index,
                            QItemSelectionModel.SelectionFlag.Select
                            | QItemSelectionModel.SelectionFlag.Rows,
                        )

        self._suppress_selection_changes = False

    def _on_item_changed(self, item: QStandardItem) -> None:
        if self._suppress_changes or item.column() != 0:
            return

        annotation_key = item.data(ANNOTATION_KEY_ROLE)
        if not isinstance(annotation_key, str):
            return

        visible = item.checkState() == Qt.CheckState.Checked
        if self._on_visibility_changed is not None:
            self._on_visibility_changed(annotation_key, visible)

    def _on_header_clicked(self, section: int) -> None:
        if section not in (1, 2, 3):
            return

        if self._sort_section == section:
            self._sort_order = (
                Qt.SortOrder.DescendingOrder
                if self._sort_order == Qt.SortOrder.AscendingOrder
                else Qt.SortOrder.AscendingOrder
            )
        else:
            self._sort_section = section
            self._sort_order = Qt.SortOrder.AscendingOrder

        header = self._table_view.horizontalHeader()
        if header is not None:
            header.setSortIndicator(self._sort_section, self._sort_order)

        self._table_view.sortByColumn(self._sort_section, self._sort_order)

    def _on_selection_changed_internal(self, *_: Any) -> None:
        if self._suppress_selection_changes:
            return

        if self._on_selection_changed is None:
            return

        self._on_selection_changed(self._selected_annotation_key())

    def _selected_annotation_key(self) -> str | None:
        keys = self.selected_annotation_keys()
        return keys[0] if keys else None

    def selected_annotation_keys(self) -> list[str]:
        selection_model = self._table_view.selectionModel()
        if selection_model is None:
            return []

        selected_rows = selection_model.selectedRows()
        if not selected_rows:
            return []

        keys: list[str] = []
        for proxy_index in selected_rows:
            source_index = self._proxy_model.mapToSource(proxy_index)
            if not source_index.isValid():
                continue
            key_index = self._model.index(source_index.row(), 0)
            annotation_key = self._model.data(key_index, ANNOTATION_KEY_ROLE)
            if isinstance(annotation_key, str):
                keys.append(annotation_key)
        return keys

    def _on_table_pressed(self, index: QModelIndex) -> None:
        self._pressed_selected_keys = self.selected_annotation_keys()
        self._pressed_modifiers = QApplication.keyboardModifiers()
        self._pressed_clicked_key = None
        if not index.isValid():
            return
        source_index = self._proxy_model.mapToSource(index)
        if not source_index.isValid():
            return
        key_index = self._model.index(source_index.row(), 0)
        key_value = self._model.data(key_index, ANNOTATION_KEY_ROLE)
        if isinstance(key_value, str):
            self._pressed_clicked_key = key_value

    def _on_table_clicked(self, _index: QModelIndex) -> None:
        if self._pressed_modifiers != Qt.KeyboardModifier.NoModifier:
            return
        clicked_key = self._pressed_clicked_key
        if not isinstance(clicked_key, str):
            return
        if len(self._pressed_selected_keys) != 1 or self._pressed_selected_keys[0] != clicked_key:
            return
        selection_model = self._table_view.selectionModel()
        if selection_model is not None:
            selection_model.clearSelection()


def _category_id_value(payload: dict[str, Any]) -> int | None:
    raw_value = payload.get("id")
    if isinstance(raw_value, bool):
        return None
    if isinstance(raw_value, int):
        return raw_value
    if isinstance(raw_value, float):
        return int(raw_value)
    if isinstance(raw_value, str):
        stripped = raw_value.strip()
        if stripped.isdigit():
            return int(stripped)
    return None


def _category_label(payload: dict[str, Any], category_id: int) -> str:
    raw_name = payload.get("name")
    if isinstance(raw_name, str) and raw_name.strip():
        return raw_name.strip()
    return f"Category {category_id}"


def _annotation_category_id(payload: dict[str, Any]) -> int | None:
    raw_value = payload.get("category_id")
    if isinstance(raw_value, bool):
        return None
    if isinstance(raw_value, int):
        return raw_value
    if isinstance(raw_value, float):
        return int(raw_value)
    if isinstance(raw_value, str):
        stripped = raw_value.strip()
        if stripped.isdigit():
            return int(stripped)
    return None


def _annotation_bbox(payload: dict[str, Any]) -> tuple[float, float, float, float] | None:
    bbox = payload.get("bbox")
    if not isinstance(bbox, list) or len(bbox) != 4:
        return None
    if not all(isinstance(value, (int, float)) and not isinstance(value, bool) for value in bbox):
        return None
    x, y, w, h = (float(value) for value in bbox)
    return (x, y, w, h)


def _annotation_id_value(payload: dict[str, Any], fallback: int) -> str:
    raw_value = payload.get("id")
    if isinstance(raw_value, bool):
        return str(fallback)
    if isinstance(raw_value, (int, float)):
        return str(int(raw_value))
    if isinstance(raw_value, str) and raw_value.strip():
        return raw_value.strip()
    return str(fallback)


def _annotation_type(payload: dict[str, Any]) -> str:
    modality = _annotation_primary_modality(payload)
    if modality == "Segmentation (mask)":
        return "segmentation_mask"
    if modality == "Segmentation (polygon)":
        return "segmentation_polygon"
    if modality == "Keypoints":
        return "keypoints"
    if modality == "Bounding Box":
        return "bbox"
    if modality == "Caption":
        return "caption"
    if modality == "Crowd Mask":
        return "crowd_mask"
    return "unknown"


def _annotation_display_modality(payload: dict[str, Any]) -> str | None:
    return _annotation_primary_modality(payload)


def _annotation_segmentation_center(payload: dict[str, Any]) -> tuple[float, float] | None:
    """Return the centroid of the first segmentation polygon."""
    seg = payload.get("segmentation")
    if not isinstance(seg, list) or not seg:
        return None
    poly = seg[0]
    if not isinstance(poly, list) or len(poly) < 2:
        return None
    xs = [float(poly[i]) for i in range(0, len(poly) - 1, 2) if isinstance(poly[i], (int, float))]
    ys = [float(poly[i]) for i in range(1, len(poly), 2) if isinstance(poly[i], (int, float))]
    if not xs or not ys:
        return None
    return (sum(xs) / len(xs), sum(ys) / len(ys))


def _annotation_segmentation_polygons(payload: dict[str, Any]) -> list[list[tuple[float, float]]]:
    seg = payload.get("segmentation")
    if not isinstance(seg, list) or not seg:
        return []

    polygons: list[list[tuple[float, float]]] = []
    for polygon in seg:
        if not isinstance(polygon, list) or len(polygon) < 6:
            continue
        points: list[tuple[float, float]] = []
        for index in range(0, len(polygon) - 1, 2):
            x = polygon[index]
            y = polygon[index + 1]
            if isinstance(x, (int, float)) and isinstance(y, (int, float)):
                points.append((float(x), float(y)))
        if len(points) >= 3:
            polygons.append(points)
    return polygons


def _annotation_segmentation_mask_anchor(
    payload: dict[str, Any],
) -> tuple[float, float] | None:
    seg = payload.get("segmentation")
    if not isinstance(seg, dict):
        return None
    try:
        bbox = coco_mask.toBbox(seg)
    except Exception:
        return None
    if bbox is None or len(bbox) != 4:
        return None
    return (float(bbox[0]) + float(bbox[2]) / 2.0, float(bbox[1]) + float(bbox[3]) / 2.0)


def _annotation_segmentation_mask_array(payload: dict[str, Any]) -> np.ndarray | None:
    seg = payload.get("segmentation")
    if not isinstance(seg, dict):
        return None
    try:
        mask_array = coco_mask.decode(seg)
    except Exception:
        return None

    if mask_array is None:
        return None
    if mask_array.ndim == 3:
        mask_array = mask_array[:, :, 0]
    if mask_array.ndim != 2:
        return None
    return np.array(mask_array, dtype=np.uint8, copy=True)


def _mask_array_to_coco_rle(mask_array: np.ndarray) -> dict[str, Any]:
    mask_uint8 = np.array(mask_array > 0, dtype=np.uint8, order="F", copy=True)
    encoded = coco_mask.encode(mask_uint8)
    counts = encoded.get("counts")
    if isinstance(counts, bytes):
        encoded["counts"] = counts.decode("utf-8")
    return {
        "size": list(encoded.get("size", [int(mask_uint8.shape[0]), int(mask_uint8.shape[1])])),
        "counts": encoded.get("counts"),
    }


def _annotation_mask_pixel_anchor(mask_array: np.ndarray | None) -> tuple[float, float] | None:
    """Return an anchor guaranteed to lie on a foreground mask pixel when possible."""
    if not isinstance(mask_array, np.ndarray) or mask_array.ndim != 2:
        return None

    ys, xs = np.nonzero(mask_array)
    if ys.size == 0 or xs.size == 0:
        return None

    centroid_x = float(np.mean(xs))
    centroid_y = float(np.mean(ys))
    distances = (xs.astype(np.float64) - centroid_x) ** 2 + (ys.astype(np.float64) - centroid_y) ** 2
    nearest_index = int(np.argmin(distances))
    return (float(xs[nearest_index]), float(ys[nearest_index]))


def _annotation_is_visible_by_modalities(
    payload: dict[str, Any],
    modality_visibility: dict[str, bool],
) -> bool:
    modality = _annotation_primary_modality(payload)
    if modality is None:
        return True
    return modality_visibility.get(modality, True)


def _build_annotation_render_entry(
    annotation: dict[str, Any],
    index: int,
) -> dict[str, Any]:
    segmentation = annotation.get("segmentation") if isinstance(annotation.get("segmentation"), dict) else None
    mask_array = _annotation_segmentation_mask_array(annotation)
    annotation_key = _annotation_visibility_key(annotation, index)
    return {
        "annotation": annotation,
        "annotation_key": annotation_key,
        "annotation_id": _annotation_id_value(annotation, index),
        "category_id": _annotation_category_id(annotation),
        "annotation_type": _annotation_type(annotation),
        "primary_modality": _annotation_display_modality(annotation),
        "bbox": _annotation_bbox(annotation),
        "polygons": _annotation_segmentation_polygons(annotation),
        "polygon_anchor": _annotation_segmentation_center(annotation),
        "segmentation": segmentation,
        "mask_array": mask_array,
        "mask_anchor": _annotation_segmentation_mask_anchor(annotation),
        "mask_pixel_anchor": _annotation_mask_pixel_anchor(mask_array),
        "keypoint_anchor": _annotation_keypoints_anchor(annotation),
    }


def _rebuild_annotation_render_cache(app_state: AppState) -> list[dict[str, Any]]:
    annotations = app_state.selected_image_annotations or []
    entries, entry_by_key = _build_annotation_render_cache_from_annotations(annotations)

    app_state.annotation_render_entries = entries
    app_state.annotation_render_index_by_key = entry_by_key
    return entries


def _build_annotation_render_cache_from_annotations(
    annotations: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    entries: list[dict[str, Any]] = []
    entry_by_key: dict[str, int] = {}
    for index, annotation in enumerate(annotations, start=1):
        if not isinstance(annotation, dict):
            continue
        entry = _build_annotation_render_entry(annotation, index)
        entries.append(entry)
        entry_by_key[entry["annotation_key"]] = len(entries) - 1

    return entries, entry_by_key


def _ensure_annotation_cache_bridge(window: QMainWindow) -> _AnnotationCacheBridge:
    bridge = getattr(window, "_annotation_cache_bridge", None)
    if isinstance(bridge, _AnnotationCacheBridge):
        return bridge

    bridge = _AnnotationCacheBridge(window)
    window._annotation_cache_bridge = bridge
    return bridge


def _ensure_annotation_cache_executor(window: QMainWindow) -> ThreadPoolExecutor:
    executor = getattr(window, "_annotation_cache_executor", None)
    if isinstance(executor, ThreadPoolExecutor):
        return executor

    executor = ThreadPoolExecutor(max_workers=1)
    window._annotation_cache_executor = executor
    return executor


def _apply_annotation_cache_result(
    window: QMainWindow,
    app_state: AppState,
    request_id: int,
    entries: object,
    index_map: object,
) -> None:
    current_request_id = int(getattr(window, "_annotation_cache_request_id", 0))
    if request_id != current_request_id:
        return
    if not isinstance(entries, list) or not isinstance(index_map, dict):
        return

    app_state.annotation_render_entries = entries
    app_state.annotation_render_index_by_key = index_map
    _refresh_annotation_visibility(window, app_state)


def _queue_annotation_render_cache_rebuild(window: QMainWindow, app_state: AppState) -> None:
    request_id = int(getattr(window, "_annotation_cache_request_id", 0)) + 1
    window._annotation_cache_request_id = request_id

    annotations = [annotation for annotation in (app_state.selected_image_annotations or []) if isinstance(annotation, dict)]
    if not annotations:
        app_state.annotation_render_entries = []
        app_state.annotation_render_index_by_key = {}
        _refresh_annotation_visibility(window, app_state)
        return

    bridge = _ensure_annotation_cache_bridge(window)
    if not bool(getattr(window, "_annotation_cache_bridge_connected", False)):
        bridge.cache_ready.connect(
            lambda ready_id, ready_entries, ready_index_map: _apply_annotation_cache_result(
                window,
                app_state,
                int(ready_id),
                ready_entries,
                ready_index_map,
            )
        )
        window._annotation_cache_bridge_connected = True

    executor = _ensure_annotation_cache_executor(window)
    future = executor.submit(_build_annotation_render_cache_from_annotations, annotations)
    window._annotation_cache_future = future

    def _emit_cache_ready(result_future, current_id: int = request_id) -> None:
        try:
            built_entries, built_index_map = result_future.result()
        except Exception:
            built_entries, built_index_map = [], {}
        bridge.cache_ready.emit(current_id, built_entries, built_index_map)

    future.add_done_callback(_emit_cache_ready)


def _shutdown_annotation_cache_executor(window: QMainWindow) -> None:
    executor = getattr(window, "_annotation_cache_executor", None)
    if isinstance(executor, ThreadPoolExecutor):
        try:
            executor.shutdown(wait=False, cancel_futures=True)
        except Exception:
            pass
        window._annotation_cache_executor = None


def _ensure_annotation_render_cache(app_state: AppState, allow_rebuild: bool = True) -> list[dict[str, Any]]:
    if app_state.annotation_render_entries is None or app_state.annotation_render_index_by_key is None:
        if not allow_rebuild:
            return []
        return _rebuild_annotation_render_cache(app_state)
    return app_state.annotation_render_entries


def _update_cached_annotation_entry(
    app_state: AppState,
    annotation_key: str,
    annotation: dict[str, Any],
    index_1based: int,
) -> None:
    entries = _ensure_annotation_render_cache(app_state)
    index_map = app_state.annotation_render_index_by_key or {}
    cache_index = index_map.get(annotation_key)
    if cache_index is None or cache_index < 0 or cache_index >= len(entries):
        _rebuild_annotation_render_cache(app_state)
        return

    entries[cache_index] = _build_annotation_render_entry(annotation, index_1based)
    # Key can change if annotation id changed; keep lookup map in sync.
    app_state.annotation_render_index_by_key = {
        entry["annotation_key"]: idx
        for idx, entry in enumerate(entries)
    }


def _annotation_keypoints_anchor(payload: dict[str, Any]) -> tuple[float, float] | None:
    """Return the position of the first visible keypoint."""
    kps = payload.get("keypoints")
    if not isinstance(kps, list) or len(kps) < 3:
        return None
    for i in range(0, len(kps) - 2, 3):
        x, y, v = kps[i], kps[i + 1], kps[i + 2]
        if isinstance(v, (int, float)) and int(v) > 0:
            if isinstance(x, (int, float)) and isinstance(y, (int, float)):
                return (float(x), float(y))
    return None


def _annotation_visibility_key(payload: dict[str, Any], fallback: int) -> str:
    raw_value = payload.get("id")
    if isinstance(raw_value, bool):
        return f"row:{fallback}"
    if isinstance(raw_value, (int, float)):
        return f"id:{int(raw_value)}"
    if isinstance(raw_value, str) and raw_value.strip():
        return f"id:{raw_value.strip()}"
    return f"row:{fallback}"


def _default_category_color(category_id: int | None) -> QColor:
    seed = int(category_id or 0)
    hue = (seed * 53) % 360
    return QColor.fromHsv(hue, 220, 255, 220)


def _normalize_category_color(raw_value: Any, category_id: int) -> str:
    if isinstance(raw_value, str) and raw_value.strip():
        parsed = QColor(raw_value.strip())
        if parsed.isValid():
            return parsed.name(QColor.NameFormat.HexRgb).upper()

    if isinstance(raw_value, list) and len(raw_value) in (3, 4):
        rgb_values = [int(value) for value in raw_value[:3] if isinstance(value, (int, float))]
        if len(rgb_values) == 3 and all(0 <= value <= 255 for value in rgb_values):
            return QColor(*rgb_values).name(QColor.NameFormat.HexRgb).upper()

    return _default_category_color(category_id).name(QColor.NameFormat.HexRgb).upper()


def _category_color_from_state(app_state: AppState, category_id: int | None) -> QColor:
    if category_id is not None:
        color_map = app_state.category_colors or {}
        raw_color = color_map.get(category_id)
        if isinstance(raw_color, str):
            parsed = QColor(raw_color)
            if parsed.isValid():
                parsed.setAlpha(220)
                return parsed
    return _default_category_color(category_id)


def _update_selected_image(window: QMainWindow, app_state: AppState, image_path: Path | None) -> None:
    app_state.selected_image_path = image_path
    app_state.selected_annotation_path = None
    app_state.selected_image_info = None
    app_state.selected_image_annotations = []
    app_state.selected_annotation_key = None
    app_state.annotation_visibility = {}
    app_state.annotation_render_entries = None
    app_state.annotation_render_index_by_key = None

    _render_selected_image(window, image_path)
    _refresh_annotation_visibility(window, app_state)

    project = app_state.current_project
    if image_path is not None and project is not None:
        annotation_path = project.annotations_dir / f"{image_path.name}.json"
        app_state.selected_annotation_path = annotation_path

        index = project.get_index()
        try:
            record = None
            try:
                rel_path = image_path.resolve().relative_to(project.path.resolve())
                rel_path_str = rel_path.as_posix()
                record = index.find_asset_by_rel_path(rel_path_str)
            except ValueError:
                record = index.find_asset_by_source_path(str(image_path.resolve()))

            if record is not None:
                app_state.selected_image_info = {
                    "asset_id": record.id,
                    "storage_mode": record.storage_mode,
                    "rel_path": record.rel_path,
                    "source_path": record.source_path,
                    "width": record.width,
                    "height": record.height,
                }
            else:
                app_state.selected_image_info = {
                    "asset_id": None,
                    "storage_mode": None,
                    "rel_path": None,
                    "source_path": str(image_path),
                    "width": None,
                    "height": None,
                }
        finally:
            index.close()

        if annotation_path.exists():
            try:
                with open(annotation_path, "r", encoding="utf-8") as handle:
                    annotation_payload = json.load(handle)
                if isinstance(annotation_payload, list):
                    app_state.selected_image_annotations = [
                        annotation
                        for annotation in annotation_payload
                        if isinstance(annotation, dict)
                    ]
            except Exception as exc:
                window.statusBar().showMessage(
                    f"Unable to load annotations: {annotation_path} ({exc})",
                    5000,
                )

    _queue_annotation_render_cache_rebuild(window, app_state)


def _render_selected_image(window: QMainWindow, image_path: Path | None) -> None:
    image_view = window.findChild(AnnotationView, "imageView")
    if image_view is None:
        return

    if image_path is None:
        image_view.clear_image()
        return

    pixmap = QPixmap(str(image_path))
    if pixmap.isNull():
        image_view.clear_image()
        window.statusBar().showMessage(f"Unable to load image: {image_path}", 5000)
        return

    image_view.set_image(pixmap)


def _ensure_image_list_controller(window: QMainWindow, app_state: AppState) -> ImageListController:
    controller = getattr(window, "_image_list_controller", None)
    if isinstance(controller, ImageListController):
        return controller

    list_view = window.findChild(QListView, "imagesListView")
    if list_view is None:
        raise RuntimeError("imagesListView not found in main window UI")

    controller = ImageListController(
        list_view,
        on_selection_changed=lambda p: _update_selected_image(window, app_state, p),
    )
    window._image_list_controller = controller
    return controller


def _ensure_categories_list_controller(window: QMainWindow, app_state: AppState) -> CategoryListController:
    controller = getattr(window, "_categories_list_controller", None)
    if isinstance(controller, CategoryListController):
        return controller

    table_view = window.findChild(QTableView, "categoriesTableView")
    if table_view is None:
        raise RuntimeError("categoriesTableView not found in main window UI")

    controller = CategoryListController(
        table_view,
        on_visibility_changed=lambda category_id, visible: _on_category_visibility_changed(
            window, app_state, category_id, visible
        ),
        on_name_changed=lambda category_id, name: _on_category_name_changed(
            window, app_state, category_id, name
        ),
        on_color_changed=lambda category_id, color_hex: _on_category_color_changed(
            window, app_state, category_id, color_hex
        ),
    )
    window._categories_list_controller = controller
    return controller


def _ensure_modalities_list_controller(window: QMainWindow, app_state: AppState) -> ModalityListController:
    controller = getattr(window, "_modalities_list_controller", None)
    if isinstance(controller, ModalityListController):
        return controller

    table_view = window.findChild(QTableView, "modalitiesTableView")
    if table_view is None:
        raise RuntimeError("modalitiesTableView not found in main window UI")

    controller = ModalityListController(
        table_view,
        on_visibility_changed=lambda modality, visible: _on_modality_visibility_changed(
            window,
            app_state,
            modality,
            visible,
        ),
    )
    window._modalities_list_controller = controller
    return controller


def _ensure_annotations_list_controller(window: QMainWindow) -> AnnotationListController:
    controller = getattr(window, "_annotations_list_controller", None)
    if isinstance(controller, AnnotationListController):
        return controller

    table_view = window.findChild(QTableView, "annotationsTableView")
    if table_view is None:
        raise RuntimeError("annotationsTableView not found in main window UI")

    app_state = getattr(window, "app_state", None)
    controller = AnnotationListController(
        table_view,
        on_visibility_changed=(
            None
            if not isinstance(app_state, AppState)
            else lambda annotation_key, visible: _on_annotation_visibility_changed(
                window, app_state, annotation_key, visible
            )
        ),
        on_selection_changed=(
            None
            if not isinstance(app_state, AppState)
            else lambda annotation_key: _on_annotation_selected(window, app_state, annotation_key)
        ),
    )
    window._annotations_list_controller = controller
    return controller


def _apply_categories_and_refresh(
    window: QMainWindow,
    app_state: AppState,
    categories: list[dict[str, Any]],
) -> None:
    """Apply categories to state and refresh visibility.
    
    This is a wrapper around _set_categories_in_state that also refreshes
    annotation visibility. Used as the callback for undo/redo commands.
    """
    _set_categories_in_state(window, app_state, categories)
    _refresh_annotation_visibility(window, app_state)


def _set_categories_in_state(
    window: QMainWindow,
    app_state: AppState,
    categories: list[dict[str, Any]],
) -> None:
    existing_visibility = app_state.category_visibility or {}
    existing_colors = app_state.category_colors or {}

    normalized_categories: list[dict[str, Any]] = []
    visibility: dict[int, bool] = {}
    colors: dict[int, str] = {}
    for category in categories:
        if not isinstance(category, dict):
            continue

        category_id = _category_id_value(category)
        if category_id is None:
            continue

        normalized = dict(category)
        normalized["id"] = category_id
        color_hex = _normalize_category_color(
            normalized.get("color", existing_colors.get(category_id)),
            category_id,
        )
        normalized["color"] = color_hex
        normalized_categories.append(normalized)
        visibility[category_id] = existing_visibility.get(category_id, True)
        colors[category_id] = color_hex

    app_state.categories = normalized_categories
    app_state.category_visibility = visibility
    app_state.category_colors = colors

    project = app_state.current_project
    if project is not None:
        project.categories = [dict(category) for category in normalized_categories]
        project.save_metadata()

    _ensure_categories_list_controller(window, app_state).set_categories(
        normalized_categories,
        visibility,
        colors,
    )
    _update_remove_category_button_state(window, app_state)


def _next_category_id(categories: list[dict[str, Any]]) -> int:
    max_id = 0
    for category in categories:
        category_id = _category_id_value(category)
        if category_id is None:
            continue
        max_id = max(max_id, category_id)
    return max_id + 1


def _visible_annotations_for_selected_image(app_state: AppState) -> list[tuple[str, dict[str, Any]]]:
    if app_state.selected_image_path is None:
        return []

    entries = _ensure_annotation_render_cache(app_state, allow_rebuild=False)
    category_visibility = app_state.category_visibility or {}
    annotation_visibility = app_state.annotation_visibility or {}
    modality_visibility = app_state.modality_visibility or {}
    visible_annotations: list[tuple[str, dict[str, Any]]] = []
    for entry in entries:
        category_id = entry.get("category_id")
        if category_id is not None and not category_visibility.get(category_id, True):
            continue
        modality = entry.get("primary_modality")
        if isinstance(modality, str) and not modality_visibility.get(modality, True):
            continue
        annotation_key = entry.get("annotation_key")
        if not isinstance(annotation_key, str):
            continue
        annotation_visibility.setdefault(annotation_key, True)
        if annotation_visibility.get(annotation_key, True):
            annotation = entry.get("annotation")
            if not isinstance(annotation, dict):
                continue
            visible_annotations.append((annotation_key, annotation))

    app_state.annotation_visibility = annotation_visibility

    return visible_annotations


def _refresh_annotation_visibility(window: QMainWindow, app_state: AppState) -> None:
    annotations_controller = _ensure_annotations_list_controller(window)
    if app_state.selected_image_path is None:
        annotations_controller.clear()
        image_view = window.findChild(AnnotationView, "imageView")
        if image_view is not None:
            image_view.clear_overlays()
        return

    category_names = {
        _category_id_value(category): _category_label(category, _category_id_value(category) or 0)
        for category in (app_state.categories or [])
        if _category_id_value(category) is not None
    }
    show_names_cb = window.findChild(QCheckBox, "showCategoryNamesCheckBox")
    show_category_names = show_names_cb.isChecked() if show_names_cb is not None else True
    show_ids_cb = window.findChild(QCheckBox, "showAnnoIdsCheckBox")
    show_anno_ids = show_ids_cb.isChecked() if show_ids_cb is not None else False
    opacity_slider = window.findChild(QSlider, "markerOpacitySlider")
    marker_alpha = round((opacity_slider.value() / 100.0) * 255) if opacity_slider is not None else 204
    entries = _ensure_annotation_render_cache(app_state, allow_rebuild=False)
    category_visibility = app_state.category_visibility or {}
    annotation_visibility = app_state.annotation_visibility or {}
    modality_visibility = app_state.modality_visibility or {}
    visible_annotations = _visible_annotations_for_selected_image(app_state)

    rows: list[tuple[str, bool, str, str, str]] = []
    entry_by_key: dict[str, dict[str, Any]] = {}
    for entry in entries:
        annotation_key = entry.get("annotation_key")
        if not isinstance(annotation_key, str):
            continue
        entry_by_key[annotation_key] = entry
        category_id = entry.get("category_id")
        category_name = category_names.get(category_id, "?!")
        annotation_visible = annotation_visibility.setdefault(annotation_key, True)
        annotation_id = entry.get("annotation_id")
        if not isinstance(annotation_id, str):
            annotation_id = ""
        annotation_type = entry.get("annotation_type")
        if not isinstance(annotation_type, str):
            annotation_type = "unknown"
        rows.append((annotation_key, annotation_visible, annotation_id, category_name, annotation_type))

    selected_annotation_keys = annotations_controller.selected_annotation_keys()
    if not selected_annotation_keys and isinstance(app_state.selected_annotation_key, str):
        selected_annotation_keys = [app_state.selected_annotation_key]
    selected_annotation_key_set = set(selected_annotation_keys)

    overlays: list[tuple[tuple[float, float, float, float], str, QColor, str, bool, str]] = [] 
    polygon_overlays: list[
        tuple[list[list[tuple[float, float]]], tuple[float, float] | None, str, QColor, str, bool, str]
    ] = []
    mask_overlays: list[
        tuple[np.ndarray, tuple[float, float] | None, str, QColor, str, bool, str]
    ] = []
    point_overlays: list[tuple[float, float, QColor, str, str]] = []
    for annotation_key, _ in visible_annotations:
        entry = entry_by_key.get(annotation_key)
        if entry is None:
            continue
        category_id = entry.get("category_id")
        category_name = category_names.get(category_id, "?!") if show_category_names else ""
        color = _category_color_from_state(app_state, category_id)
        color.setAlpha(marker_alpha)
        anno_id = entry.get("annotation_id")
        anno_id_label = anno_id if show_anno_ids and isinstance(anno_id, str) else ""
        is_selected = annotation_key in selected_annotation_key_set
        modality = entry.get("primary_modality")
        if isinstance(modality, str) and not modality_visibility.get(modality, True):
            continue

        bbox = entry.get("bbox")
        polygons = entry.get("polygons")
        polygon_anchor = entry.get("polygon_anchor")
        segmentation = entry.get("segmentation")
        mask_array = entry.get("mask_array")
        mask_anchor = entry.get("mask_anchor")
        mask_pixel_anchor = entry.get("mask_pixel_anchor")
        keypoint_anchor = entry.get("keypoint_anchor")

        if modality == "Bounding Box" and bbox is not None and modality_visibility.get("Bounding Box", True):
            overlays.append(
                (
                    bbox,
                    category_name,
                    color,
                    anno_id_label,
                    is_selected,
                    annotation_key,
                )
            )

        if (
            modality == "Segmentation (polygon)"
            and isinstance(polygons, list)
            and polygons
            and modality_visibility.get("Segmentation (polygon)", True)
        ):
            polygon_overlays.append(
                (
                    polygons,
                    polygon_anchor if isinstance(polygon_anchor, tuple) else None,
                    category_name,
                    color,
                    anno_id_label,
                    is_selected,
                    annotation_key,
                )
            )

        if (
            modality == "Segmentation (mask)"
            and isinstance(segmentation, dict)
            and isinstance(mask_array, np.ndarray)
            and modality_visibility.get("Segmentation (mask)", True)
        ):
            anchor = mask_pixel_anchor if isinstance(mask_pixel_anchor, tuple) else None
            if anchor is None:
                anchor = mask_anchor if isinstance(mask_anchor, tuple) else None
            if anchor is None and bbox is not None:
                anchor = (bbox[0] + bbox[2] / 2.0, bbox[1] + bbox[3] / 2.0)
            mask_overlays.append(
                (
                    mask_array,
                    anchor,
                    category_name,
                    color,
                    anno_id_label,
                    is_selected,
                    annotation_key,
                )
            )

        if (
            modality == "Keypoints"
            and isinstance(keypoint_anchor, tuple)
            and modality_visibility.get("Keypoints", True)
        ):
            point_overlays.append((keypoint_anchor[0], keypoint_anchor[1], color, anno_id_label, annotation_key))

    app_state.annotation_visibility = annotation_visibility

    annotations_controller.set_rows(rows, selected_annotation_keys)

    image_view = window.findChild(AnnotationView, "imageView")
    if image_view is not None:
        image_view.set_bbox_overlays(overlays)
        image_view.set_segmentation_overlays(polygon_overlays, mask_overlays)
        image_view.set_point_overlays(point_overlays)


def _on_category_visibility_changed(
    window: QMainWindow,
    app_state: AppState,
    category_id: int,
    visible: bool,
) -> None:
    visibility = app_state.category_visibility or {}
    visibility[category_id] = visible
    app_state.category_visibility = visibility
    _refresh_annotation_visibility(window, app_state)


def _on_category_color_changed(
    window: QMainWindow,
    app_state: AppState,
    category_id: int,
    color_hex: str,
) -> None:
    color_map = app_state.category_colors or {}
    color_map[category_id] = color_hex
    app_state.category_colors = color_map

    categories = app_state.categories or []
    for category in categories:
        if _category_id_value(category) == category_id:
            category["color"] = color_hex

    project = app_state.current_project
    if project is not None:
        for category in project.categories:
            if isinstance(category, dict) and _category_id_value(category) == category_id:
                category["id"] = category_id
                category["color"] = color_hex
        project.save_metadata()

    _refresh_annotation_visibility(window, app_state)


def _on_category_name_changed(
    window: QMainWindow,
    app_state: AppState,
    category_id: int,
    name: str,
) -> None:
    categories = app_state.categories or []
    for category in categories:
        if _category_id_value(category) == category_id:
            category["name"] = name

    project = app_state.current_project
    if project is not None:
        for category in project.categories:
            if isinstance(category, dict) and _category_id_value(category) == category_id:
                category["id"] = category_id
                category["name"] = name
        project.save_metadata()

    _refresh_annotation_visibility(window, app_state)


def _on_annotation_visibility_changed(
    window: QMainWindow,
    app_state: AppState,
    annotation_key: str,
    visible: bool,
) -> None:
    annotation_visibility = app_state.annotation_visibility or {}
    annotation_visibility[annotation_key] = visible
    app_state.annotation_visibility = annotation_visibility
    _refresh_annotation_visibility(window, app_state)


def _set_modalities_in_state(
    window: QMainWindow,
    app_state: AppState,
    modalities: list[str],
) -> None:
    normalized_modalities = [
        modality.strip()
        for modality in modalities
        if isinstance(modality, str) and modality.strip()
    ]
    existing_visibility = app_state.modality_visibility or {}
    modality_visibility = {
        modality: existing_visibility.get(modality, True)
        for modality in normalized_modalities
    }
    app_state.modality_visibility = modality_visibility
    _ensure_modalities_list_controller(window, app_state).set_modalities(
        normalized_modalities,
        modality_visibility,
    )


def _on_modality_visibility_changed(
    window: QMainWindow,
    app_state: AppState,
    modality: str,
    visible: bool,
) -> None:
    modality_visibility = app_state.modality_visibility or {}
    modality_visibility[modality] = visible
    app_state.modality_visibility = modality_visibility
    _refresh_annotation_visibility(window, app_state)


def _on_annotation_selected(
    window: QMainWindow,
    app_state: AppState,
    annotation_key: str | None,
) -> None:
    if app_state.selected_annotation_key == annotation_key:
        return
    app_state.selected_annotation_key = annotation_key
    _refresh_annotation_visibility(window, app_state)


def _allow_mask_tool_action(window: QMainWindow, show_popup: bool = True) -> bool:
    controller = _ensure_annotations_list_controller(window)
    selected_keys = controller.selected_annotation_keys()
    if len(selected_keys) <= 1:
        return True

    if show_popup:
        QMessageBox.information(
            window,
            "Mask Tools",
            "There are multiple annotations selected. Select a single annotation or none to use brush/eraser.",
        )
    return False


def _find_selected_annotation_index(
    app_state: AppState,
    annotation_key: str,
) -> int | None:
    annotations = app_state.selected_image_annotations or []
    for index, annotation in enumerate(annotations, start=1):
        if not isinstance(annotation, dict):
            continue
        if _annotation_visibility_key(annotation, index) == annotation_key:
            return index - 1
    return None


def _save_selected_image_annotations(app_state: AppState) -> bool:
    annotation_path = app_state.selected_annotation_path
    annotations = app_state.selected_image_annotations
    if annotation_path is None or annotations is None:
        return False

    try:
        with open(annotation_path, "w", encoding="utf-8") as handle:
            json.dump(annotations, handle, indent=2)
    except OSError:
        return False

    return True


def _apply_annotation_bbox_change(
    window: QMainWindow,
    app_state: AppState,
    annotation_key: str,
    bbox: tuple[float, float, float, float],
) -> bool:
    annotation_index = _find_selected_annotation_index(app_state, annotation_key)
    if annotation_index is None:
        return False

    annotations = app_state.selected_image_annotations
    if annotations is None:
        return False

    target = annotations[annotation_index]
    if not isinstance(target, dict):
        return False

    x, y, w, h = (float(value) for value in bbox)
    target["bbox"] = [x, y, w, h]
    _update_cached_annotation_entry(app_state, annotation_key, target, annotation_index + 1)
    app_state.is_dirty = True

    saved = _save_selected_image_annotations(app_state)
    _refresh_annotation_visibility(window, app_state)
    if not saved:
        window.statusBar().showMessage("Unable to save annotation changes.", 5000)
    return saved


def _apply_annotation_mask_change(
    window: QMainWindow,
    app_state: AppState,
    annotation_key: str,
    segmentation_rle: dict[str, Any],
) -> bool:
    annotation_index = _find_selected_annotation_index(app_state, annotation_key)
    if annotation_index is None:
        return False

    annotations = app_state.selected_image_annotations
    if annotations is None:
        return False

    target = annotations[annotation_index]
    if not isinstance(target, dict):
        return False
    if _annotation_primary_modality(target) != "Segmentation (mask)":
        return False

    target["segmentation"] = dict(segmentation_rle)
    try:
        new_bbox = coco_mask.toBbox(target["segmentation"])
        if new_bbox is not None and len(new_bbox) == 4:
            target["bbox"] = [float(new_bbox[0]), float(new_bbox[1]), float(new_bbox[2]), float(new_bbox[3])]
    except Exception:
        pass

    try:
        new_area = coco_mask.area(target["segmentation"])
        if isinstance(new_area, np.ndarray):
            new_area = float(new_area.item()) if new_area.size else 0.0
        target["area"] = float(new_area)
    except Exception:
        pass

    _update_cached_annotation_entry(app_state, annotation_key, target, annotation_index + 1)
    app_state.is_dirty = True

    saved = _save_selected_image_annotations(app_state)
    _refresh_annotation_visibility(window, app_state)
    if not saved:
        window.statusBar().showMessage("Unable to save annotation changes.", 5000)
    return saved


def _apply_annotations_snapshot(
    window: QMainWindow,
    app_state: AppState,
    annotations: list[dict[str, Any]],
    selected_annotation_key: str | None,
) -> bool:
    app_state.selected_image_annotations = [
        annotation for annotation in annotations if isinstance(annotation, dict)
    ]
    app_state.selected_annotation_key = selected_annotation_key
    _rebuild_annotation_render_cache(app_state)
    app_state.is_dirty = True

    saved = _save_selected_image_annotations(app_state)
    _refresh_annotation_visibility(window, app_state)
    if not saved:
        window.statusBar().showMessage("Unable to save annotation changes.", 5000)
    return saved


def _next_annotation_id(annotations: list[dict[str, Any]]) -> int:
    max_id = 0
    for annotation in annotations:
        if not isinstance(annotation, dict):
            continue
        raw_value = annotation.get("id")
        if isinstance(raw_value, bool):
            continue
        if isinstance(raw_value, (int, float)):
            max_id = max(max_id, int(raw_value))
        elif isinstance(raw_value, str) and raw_value.strip().isdigit():
            max_id = max(max_id, int(raw_value.strip()))
    return max_id + 1


def _commit_mask_edit(
    window: QMainWindow,
    app_state: AppState,
    annotation_key: str,
    after_mask: np.ndarray,
) -> None:
    annotation_index = _find_selected_annotation_index(app_state, annotation_key)
    if annotation_index is None:
        return
    annotations = app_state.selected_image_annotations
    if annotations is None:
        return
    target = annotations[annotation_index]
    if not isinstance(target, dict):
        return
    if _annotation_primary_modality(target) != "Segmentation (mask)":
        return

    old_segmentation = target.get("segmentation")
    if not isinstance(old_segmentation, dict):
        return

    new_segmentation = _mask_array_to_coco_rle(after_mask)
    if dict(old_segmentation) == dict(new_segmentation):
        return

    undo_manager = getattr(window, "undo_manager", None)
    if undo_manager is not None:
        command = UpdateAnnotationMaskCommand(
            window,
            app_state,
            annotation_key,
            dict(old_segmentation),
            new_segmentation,
            _apply_annotation_mask_change,
        )
        undo_manager.push_command(command)
        return

    _apply_annotation_mask_change(window, app_state, annotation_key, new_segmentation)


def _on_bbox_geometry_changed(
    window: QMainWindow,
    app_state: AppState,
    annotation_key: str,
    old_bbox: tuple[float, float, float, float],
    new_bbox: tuple[float, float, float, float],
) -> None:
    if old_bbox == new_bbox:
        return

    undo_manager = getattr(window, "undo_manager", None)
    if undo_manager is not None:
        command = UpdateAnnotationBBoxCommand(
            window,
            app_state,
            annotation_key,
            old_bbox,
            new_bbox,
            _apply_annotation_bbox_change,
        )
        undo_manager.push_command(command)
        return

    _apply_annotation_bbox_change(window, app_state, annotation_key, new_bbox)


def _on_mask_erased(
    window: QMainWindow,
    app_state: AppState,
    annotation_key: str,
    before_mask: np.ndarray,
    after_mask: np.ndarray,
) -> None:
    if not _allow_mask_tool_action(window, show_popup=False):
        return

    selected_key = app_state.selected_annotation_key
    if not isinstance(selected_key, str) or selected_key != annotation_key:
        return

    if not isinstance(before_mask, np.ndarray) or before_mask.ndim != 2:
        return
    if not isinstance(after_mask, np.ndarray) or after_mask.ndim != 2:
        return
    if np.array_equal(before_mask, after_mask):
        return

    _commit_mask_edit(window, app_state, annotation_key, after_mask)


def _on_mask_brushed(
    window: QMainWindow,
    app_state: AppState,
    annotation_key: str | None,
    before_mask: np.ndarray | None,
    after_mask: np.ndarray,
) -> str | None:
    if not _allow_mask_tool_action(window, show_popup=False):
        return None

    if not isinstance(after_mask, np.ndarray) or after_mask.ndim != 2:
        return None

    if isinstance(annotation_key, str):
        if isinstance(before_mask, np.ndarray) and np.array_equal(before_mask, after_mask):
            return annotation_key
        _commit_mask_edit(window, app_state, annotation_key, after_mask)
        return annotation_key

    # New annotation creation path: only when no annotation is selected.
    if app_state.selected_annotation_key is not None:
        return None

    if not np.any(after_mask > 0):
        return None

    selected_category_id = _ensure_categories_list_controller(window, app_state).selected_category_id()
    if selected_category_id is None:
        return None

    annotations = [
        annotation for annotation in (app_state.selected_image_annotations or []) if isinstance(annotation, dict)
    ]

    segmentation = _mask_array_to_coco_rle(after_mask)
    try:
        bbox = coco_mask.toBbox(segmentation)
    except Exception:
        bbox = None
    try:
        area = coco_mask.area(segmentation)
    except Exception:
        area = 0.0

    if isinstance(area, np.ndarray):
        area = float(area.item()) if area.size else 0.0

    new_id = _next_annotation_id(annotations)
    new_annotation: dict[str, Any] = {
        "id": new_id,
        "category_id": int(selected_category_id),
        "segmentation": segmentation,
        "iscrowd": 1,
        "area": float(area),
    }

    if bbox is not None and len(bbox) == 4:
        new_annotation["bbox"] = [float(bbox[0]), float(bbox[1]), float(bbox[2]), float(bbox[3])]

    selected_image_info = app_state.selected_image_info or {}
    image_id = selected_image_info.get("asset_id")
    if isinstance(image_id, int):
        new_annotation["image_id"] = image_id

    old_annotations = [dict(annotation) for annotation in annotations]
    old_selected_key = app_state.selected_annotation_key
    new_annotations = old_annotations + [new_annotation]
    new_selected_key = _annotation_visibility_key(new_annotation, len(new_annotations))

    undo_manager = getattr(window, "undo_manager", None)
    if undo_manager is not None:
        command = ReplaceImageAnnotationsCommand(
            window,
            app_state,
            old_annotations,
            new_annotations,
            old_selected_key,
            new_selected_key,
            _apply_annotations_snapshot,
            description="Add Mask Annotation",
        )
        undo_manager.push_command(command)
        return new_selected_key

    _apply_annotations_snapshot(window, app_state, new_annotations, new_selected_key)
    return new_selected_key


def _add_category(window: QMainWindow, app_state: AppState) -> None:
    project = app_state.current_project
    if project is None:
        QMessageBox.information(window, "Categories", "Open or create a project first.")
        return

    name, ok = QInputDialog.getText(window, "Add Category", "Category name:")
    if not ok:
        return

    clean_name = name.strip()
    categories = [dict(category) for category in (app_state.categories or []) if isinstance(category, dict)]
    new_id = _next_category_id(categories)
    new_category = {
        "id": new_id,
        "name": clean_name if clean_name else f"Category {new_id}",
    }

    # Create and push the command
    undo_manager = getattr(window, "undo_manager", None)
    if undo_manager is not None:
        command = AddCategoryCommand(
            window,
            app_state,
            new_category,
            _apply_categories_and_refresh,
        )
        undo_manager.push_command(command)
    else:
        # Fallback if undo manager isn't available
        categories.append(new_category)
        _apply_categories_and_refresh(window, app_state, categories)


def _remove_selected_category(window: QMainWindow, app_state: AppState) -> None:
    project = app_state.current_project
    if project is None:
        QMessageBox.information(window, "Categories", "Open or create a project first.")
        return

    selected_id = _ensure_categories_list_controller(window, app_state).selected_category_id()
    if selected_id is None:
        QMessageBox.information(window, "Categories", "Select a category to remove.")
        return

    # Create and push the command
    undo_manager = getattr(window, "undo_manager", None)
    if undo_manager is not None:
        command = RemoveCategoryCommand(
            window,
            app_state,
            selected_id,
            _apply_categories_and_refresh,
        )
        undo_manager.push_command(command)
    else:
        # Fallback if undo manager isn't available
        categories = [
            dict(category)
            for category in (app_state.categories or [])
            if isinstance(category, dict) and _category_id_value(category) != selected_id
        ]
        _apply_categories_and_refresh(window, app_state, categories)


def _update_remove_category_button_state(window: QMainWindow, app_state: AppState) -> None:
    remove_button = window.findChild(QPushButton, "removeCategoryButton")
    if remove_button is None:
        return

    selected_id = _ensure_categories_list_controller(window, app_state).selected_category_id()
    remove_button.setEnabled(selected_id is not None)


def _wire_category_buttons(window: QMainWindow, app_state: AppState) -> None:
    add_button = window.findChild(QPushButton, "addCategoryButton")
    if add_button is not None:
        add_button.clicked.connect(lambda: _add_category(window, app_state))

    remove_button = window.findChild(QPushButton, "removeCategoryButton")
    if remove_button is not None:
        remove_button.clicked.connect(lambda: _remove_selected_category(window, app_state))

    categories_table = window.findChild(QTableView, "categoriesTableView")
    if categories_table is not None:
        selection_model = categories_table.selectionModel()
        if selection_model is not None:
            selection_model.selectionChanged.connect(
                lambda selected, deselected: _update_remove_category_button_state(
                    window, app_state
                )
            )

    _update_remove_category_button_state(window, app_state)


def _ui_file_path() -> Path:
    return Path(__file__).resolve().parent / "ui" / "main_window.ui"


def _apply_default_splitter_sizes(window: QMainWindow) -> None:
    splitter = window.findChild(QSplitter, "splitter")
    if splitter is None or splitter.count() < 3:
        return

    total = splitter.width()
    if total <= 0:
        return

    quarter = max(1, total // 4)
    half = max(1, total - (quarter * 2))
    splitter.setSizes([quarter, half, quarter])


def _set_active_project(window: QMainWindow, app_state: AppState, project: Project) -> None:
    """Apply project selection to runtime state and UI."""
    app_state.current_project = project
    app_state.selected_image_path = None
    app_state.selected_annotation_path = None
    app_state.selected_image_info = None
    app_state.selected_image_annotations = []
    app_state.selected_annotation_key = None
    app_state.annotation_visibility = {}
    app_state.annotation_render_entries = None
    app_state.annotation_render_index_by_key = None
    app_state.modality_visibility = {}
    app_state.is_dirty = False
    _render_selected_image(window, None)
    _set_categories_in_state(window, app_state, project.categories)
    _set_modalities_in_state(window, app_state, project.modalities)
    _ensure_annotations_list_controller(window).clear()

    index = project.get_index()
    counts = index.counts_by_status()
    total = index.total_assets()
    index.close()

    window.setWindowTitle(f"SimplyLabel - {project.name}")
    window.statusBar().showMessage(
        (
            f"Opened project: {project.path} "
            f"| Assets: {total}, Unstarted: {counts['unstarted']}, Done: {counts['done']}"
        ),
        7000,
    )

    _ensure_image_list_controller(window, app_state).set_project(project)


def _collect_image_paths(images_root: Path) -> list[Path]:
    paths = [
        path
        for path in images_root.rglob("*")
        if path.is_file() and path.suffix.lower() in IMAGE_EXTENSIONS
    ]
    return sorted(paths)


def _track_import_runner(window: QMainWindow, runner: tuple[QThread, QObject, QProgressDialog]) -> None:
    active = getattr(window, "_active_import_runners", None)
    if not isinstance(active, list):
        active = []
        window._active_import_runners = active
    active.append(runner)


def _untrack_import_runner(window: QMainWindow, runner: tuple[QThread, QObject, QProgressDialog]) -> None:
    active = getattr(window, "_active_import_runners", None)
    if isinstance(active, list) and runner in active:
        active.remove(runner)


def _run_import_worker(
    window: QMainWindow,
    worker: ImportWorkerBase,
    on_finished: Callable[[dict[str, Any]], None],
) -> None:
    thread = QThread(window)
    worker.moveToThread(thread)

    progress_dialog = QProgressDialog("Preparing import...", "Cancel", 0, 0, window)
    progress_dialog.setWindowTitle("Import")
    progress_dialog.setWindowModality(Qt.WindowModality.WindowModal)
    progress_dialog.setAutoClose(False)
    progress_dialog.setAutoReset(False)
    progress_dialog.setMinimumDuration(0)
    progress_dialog.setValue(0)

    runner = (thread, worker, progress_dialog)
    _track_import_runner(window, runner)

    state = {"done": False}

    class _ImportUiBridge(QObject):
        @Slot(int, int, str)
        def on_progress(self, value: int, total: int, message: str) -> None:
            if total > 0:
                if progress_dialog.maximum() != total:
                    progress_dialog.setRange(0, total)
                progress_dialog.setValue(max(0, min(value, total)))
            else:
                progress_dialog.setRange(0, 0)
            progress_dialog.setLabelText(message)

        @Slot(str)
        def on_failed(self, message: str) -> None:
            cleanup()
            QMessageBox.critical(window, "Import", message)

        @Slot(dict)
        def on_worker_finished(self, payload: dict[str, Any]) -> None:
            cleanup()
            on_finished(payload)

    bridge = _ImportUiBridge(window)

    def cleanup() -> None:
        if state["done"]:
            return
        state["done"] = True
        progress_dialog.close()
        thread.quit()
        progress_dialog.deleteLater()

    def on_thread_finished() -> None:
        _untrack_import_runner(window, runner)
        worker.deleteLater()
        thread.deleteLater()

    thread.started.connect(worker.run)  # type: ignore[attr-defined]
    thread.finished.connect(on_thread_finished)
    progress_dialog.canceled.connect(worker.request_cancel)
    worker.progress.connect(bridge.on_progress)
    worker.failed.connect(bridge.on_failed)
    worker.finished.connect(bridge.on_worker_finished)

    thread.start()
    progress_dialog.show()


def _on_raw_import_finished(
    window: QMainWindow,
    app_state: AppState,
    payload: dict[str, Any],
) -> None:
    project = app_state.current_project
    if project is None:
        return

    counts = payload.get("counts", {})
    total_assets = int(payload.get("total_assets", 0))
    imported_count = int(payload.get("imported_count", 0))
    copied_count = int(payload.get("copied_count", 0))
    referenced_count = int(payload.get("referenced_count", 0))
    canceled = bool(payload.get("canceled", False))
    prefix = "Import canceled. " if canceled else "Import complete. "

    window.statusBar().showMessage(
        (
            f"{prefix}Processed {imported_count} images "
            f"({referenced_count} referenced, {copied_count} copied). "
            f"Total assets: {total_assets}, Unstarted: {counts.get('unstarted', 0)}, "
            f"Done: {counts.get('done', 0)}"
        ),
        12000,
    )

    _ensure_image_list_controller(window, app_state).set_project(project)
    _update_selected_image(window, app_state, None)
    _refresh_annotation_visibility(window, app_state)


def _on_coco_import_finished(
    window: QMainWindow,
    app_state: AppState,
    payload: dict[str, Any],
) -> None:
    project = app_state.current_project
    if project is None:
        return

    # Refresh the in-memory project object before any UI-side callbacks write
    # metadata again, so worker-populated fields like modalities are preserved.
    project.load_metadata()

    imported_categories = payload.get("categories", [])
    if isinstance(imported_categories, list):
        project.categories = [item for item in imported_categories if isinstance(item, dict)]
        _set_categories_in_state(window, app_state, project.categories)

    _set_modalities_in_state(window, app_state, project.modalities)

    counts = payload.get("counts", {})
    total_assets = int(payload.get("total_assets", 0))
    imported_count = int(payload.get("imported_count", 0))
    copied_count = int(payload.get("copied_count", 0))
    referenced_count = int(payload.get("referenced_count", 0))
    missing_count = int(payload.get("missing_count", 0))
    canceled = bool(payload.get("canceled", False))
    prefix = "Import canceled. " if canceled else "Import complete. "

    window.statusBar().showMessage(
        (
            f"{prefix}Processed COCO images: {imported_count} "
            f"({referenced_count} referenced, {copied_count} copied, {missing_count} missing). "
            f"Total assets: {total_assets}, Unstarted: {counts.get('unstarted', 0)}, "
            f"Done: {counts.get('done', 0)}"
        ),
        12000,
    )

    _ensure_image_list_controller(window, app_state).set_project(project)
    _update_selected_image(window, app_state, None)
    _refresh_annotation_visibility(window, app_state)


def _import_raw_images(
    window: QMainWindow,
    app_state: AppState,
) -> None:
    project = app_state.current_project
    if project is None:
        QMessageBox.information(window, "Import", "Open or create a project first.")
        return

    source_dir = QFileDialog.getExistingDirectory(
        window,
        "Select Image Folder to Import",
        str(Path.home()),
    )
    if not source_dir:
        return

    source_root = Path(source_dir)
    copy_decision = QMessageBox.question(
        window,
        "Import",
        "Copy images into this project?\n\n"
        "Yes: copy files into project-managed storage.\n"
        "No: keep external references (default).",
        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        QMessageBox.StandardButton.No,
    )
    copy_images = copy_decision == QMessageBox.StandardButton.Yes

    worker = RawImportWorker(project.path, source_root, copy_images)
    _run_import_worker(
        window,
        worker,
        lambda payload: _on_raw_import_finished(window, app_state, payload),
    )


def _import_coco_dataset(
    window: QMainWindow,
    app_state: AppState,
) -> None:
    project = app_state.current_project
    if project is None:
        QMessageBox.information(window, "Import", "Open or create a project first.")
        return

    annotation_path, _ = QFileDialog.getOpenFileName(
        window,
        "Select COCO Annotations JSON",
        str(Path.home()),
        "JSON Files (*.json)",
    )
    if not annotation_path:
        return

    coco_json_path = Path(annotation_path)

    selected_images_root = QFileDialog.getExistingDirectory(
        window,
        "Select COCO Images Root",
        str(coco_json_path.parent),
    )
    if not selected_images_root:
        return

    images_root = Path(selected_images_root)

    copy_decision = QMessageBox.question(
        window,
        "Import",
        "Copy images into this project?\n\n"
        "Yes: copy files into project-managed storage.\n"
        "No: keep external references (default).",
        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        QMessageBox.StandardButton.No,
    )
    copy_images = copy_decision == QMessageBox.StandardButton.Yes

    worker = CocoImportWorker(project.path, coco_json_path, images_root, copy_images)
    _run_import_worker(
        window,
        worker,
        lambda payload: _on_coco_import_finished(window, app_state, payload),
    )


def _run_import_wizard(window: QMainWindow, app_state: AppState) -> None:
    dialog = ImportWizardDialog(window)
    if dialog.exec() != QDialog.DialogCode.Accepted:
        return

    if dialog.import_type == "coco":
        _import_coco_dataset(window, app_state)
        return

    _import_raw_images(window, app_state)


def _populate_open_recent_menu(
    menu: QMenu,
    window: QMainWindow,
    app_state: AppState,
    recent_projects: RecentProjectsManager,
) -> None:
    """Rebuild the Open Recent submenu from current QSettings."""
    menu.clear()
    projects = recent_projects.get_recent_projects()

    if not projects:
        no_recent = menu.addAction("No recent projects")
        no_recent.setEnabled(False)
        return

    for project_path in projects:
        action = menu.addAction(project_path.name)
        action.setToolTip(str(project_path))
        action.triggered.connect(
            lambda checked=False, p=project_path: _open_project_path(
                window, app_state, recent_projects, p
            )
        )

    menu.addSeparator()
    clear_action = menu.addAction("Clear Recent Projects")
    clear_action.triggered.connect(
        lambda: _clear_recent_and_repopulate(menu, recent_projects)
    )


def _clear_recent_and_repopulate(
    menu: QMenu,
    recent_projects: RecentProjectsManager,
) -> None:
    """Clear the recent list and immediately refresh the submenu."""
    recent_projects.clear()
    menu.clear()
    no_recent = menu.addAction("No recent projects")
    no_recent.setEnabled(False)


def _open_project_path(
    window: QMainWindow,
    app_state: AppState,
    recent_projects: RecentProjectsManager,
    project_path: Path,
) -> None:
    """Validate and open a .slproj folder path."""
    if project_path.suffix.lower() != ".slproj":
        QMessageBox.warning(
            window,
            "Open Project",
            f"Selected folder is not a valid .slproj project:\n{project_path}",
        )
        return

    # Check if metadata.json exists
    if not (project_path / "metadata.json").exists():
        QMessageBox.warning(
            window,
            "Open Project",
            f"Project metadata not found in:\n{project_path}",
        )
        return

    try:
        project = Project.open(project_path)
    except OSError as exc:
        QMessageBox.critical(window, "Open Project", f"Unable to open project:\n{exc}")
        return

    _set_active_project(window, app_state, project)
    recent_projects.add_project(project.path)


def _open_project(
    window: QMainWindow,
    app_state: AppState,
    recent_projects: RecentProjectsManager,
) -> None:
    """Prompt and open an existing .slproj project folder."""
    selected_dir = QFileDialog.getExistingDirectory(
        window,
        "Select a .slproj folder",
        str(Path.home()),
    )
    if not selected_dir:
        return

    _open_project_path(window, app_state, recent_projects, Path(selected_dir))


def _create_new_project(
    window: QMainWindow,
    app_state: AppState,
    recent_projects: RecentProjectsManager,
) -> None:
    dialog = NewProjectDialog(window)
    if dialog.exec() != QDialog.DialogCode.Accepted:
        return

    project_name = dialog.project_name
    project_folder = dialog.project_location / f"{project_name}.slproj"
    if project_folder.exists():
        QMessageBox.warning(
            window,
            "New Project",
            f"Project folder already exists:\n{project_folder}",
        )
        return

    try:
        project = Project.create(project_folder, name=project_name)
    except OSError as exc:
        QMessageBox.critical(window, "New Project", f"Unable to create project:\n{exc}")
        return

    _set_active_project(window, app_state, project)
    recent_projects.add_project(project.path)
    window.statusBar().showMessage(f"Created project: {project.path}", 5000)


def _wire_actions(
    window: QMainWindow,
    app: QApplication,
    app_state: AppState,
    recent_projects: RecentProjectsManager,
) -> None:
    action_quit = window.findChild(QAction, "actionQuit")
    if action_quit is not None:
        action_quit.triggered.connect(app.quit)

    action_open = window.findChild(QAction, "actionOpen")
    if action_open is not None:
        action_open.triggered.connect(
            lambda: _open_project(window, app_state, recent_projects)
        )

    # Replace the flat actionOpen_Recent placeholder with a dynamic submenu.
    menu_file = window.findChild(QMenu, "menuFile")
    action_open_recent_placeholder = window.findChild(QAction, "actionOpen_Recent")
    if menu_file is not None and action_open_recent_placeholder is not None:
        menu_open_recent = QMenu("Open Recent", window)
        menu_file.insertMenu(action_open_recent_placeholder, menu_open_recent)
        menu_file.removeAction(action_open_recent_placeholder)
        menu_open_recent.aboutToShow.connect(
            lambda: _populate_open_recent_menu(
                menu_open_recent, window, app_state, recent_projects
            )
        )

    action_new_project = window.findChild(QAction, "actionNew")
    if action_new_project is not None:
        action_new_project.triggered.connect(
            lambda: _create_new_project(window, app_state, recent_projects)
        )

    action_import = window.findChild(QAction, "actionImport")
    if action_import is not None:
        action_import.triggered.connect(lambda: _run_import_wizard(window, app_state))


def _wire_tool_mode_actions(window: QMainWindow, app_state: AppState) -> None:
    mode_actions: list[tuple[str, str]] = [
        ("actionModePanZoom", "pan_zoom"),
        ("actionModeSelect", "select"),
        ("actionModeBBox", "bbox"),
        ("actionModePoint", "point"),
        ("actionModePolygon", "polygon"),
        ("actionModeBrush", "brush"),
        ("actionModeEraser", "eraser"),
        ("actionModeSAM", "sam"),
    ]

    action_group = QActionGroup(window)
    action_group.setExclusive(True)
    window._tool_mode_action_group = action_group

    def _apply_mode(mode_name: str) -> None:
        app_state.current_tool_mode = mode_name
        image_view = window.findChild(AnnotationView, "imageView")
        if image_view is not None:
            image_view.set_tool_mode(mode_name)
        _refresh_annotation_visibility(window, app_state)

    selected_action: QAction | None = None
    for action_name, mode_name in mode_actions:
        action = window.findChild(QAction, action_name)
        if action is None:
            continue

        action.setCheckable(True)
        action_group.addAction(action)
        action.triggered.connect(lambda checked, m=mode_name: _apply_mode(m) if checked else None)
        if action.isChecked() and selected_action is None:
            selected_action = action

    if selected_action is None:
        default_action = window.findChild(QAction, "actionModePanZoom")
        if default_action is not None:
            default_action.setChecked(True)
            selected_action = default_action

    app_state.current_tool_mode = "pan_zoom"
    if selected_action is not None:
        mode_by_action_name = dict(mode_actions)
        _apply_mode(mode_by_action_name.get(
            selected_action.objectName(),
            "pan_zoom",
        ))


def _wire_eraser_size_selector(window: QMainWindow, app_state: AppState) -> None:
    toolbar = window.findChild(QToolBar, "toolBar")
    eraser_action = window.findChild(QAction, "actionModeEraser")
    image_view = window.findChild(AnnotationView, "imageView")
    if toolbar is None or eraser_action is None:
        return

    current_size = max(4, int(app_state.eraser_size_px))
    app_state.eraser_size_px = current_size

    menu = QMenu(window)
    menu.setTitle("Eraser Size")

    row = QWidget(menu)
    row_layout = QVBoxLayout(row)
    row_layout.setContentsMargins(8, 6, 8, 6)
    row_layout.setSpacing(8)
    label = QLabel("Eraser Size", row)
    value_label = QLabel(row)
    slider = QSlider(Qt.Orientation.Horizontal, row)
    slider.setRange(4, 256)
    slider.setSingleStep(2)
    slider.setPageStep(8)
    slider.setValue(current_size)
    row_layout.addWidget(label)
    row_layout.addWidget(value_label)
    row_layout.addWidget(slider)

    row_action = QWidgetAction(menu)
    row_action.setDefaultWidget(row)
    menu.addAction(row_action)

    def _apply_eraser_size(size: int) -> None:
        clamped = max(4, int(size))
        app_state.eraser_size_px = clamped
        radius = max(1, clamped // 2)
        value_label.setText(f"Radius: {radius}px | Diameter: {clamped}px")
        eraser_action.setToolTip(
            f"Eraser mode (R {radius}px / D {clamped}px) - use button arrow to change size"
        )
        eraser_action.setStatusTip(f"Eraser size: radius {radius}px, diameter {clamped}px")
        if image_view is not None:
            image_view.set_eraser_size(clamped)
        _save_setting(SETTINGS_ERASER_SIZE, clamped)

    slider.valueChanged.connect(_apply_eraser_size)
    _apply_eraser_size(current_size)

    button = toolbar.widgetForAction(eraser_action)
    if isinstance(button, QToolButton):
        button.setMenu(menu)
        button.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)

    window._eraser_size_menu = menu
    window._eraser_size_slider = slider


def _wire_brush_size_selector(window: QMainWindow, app_state: AppState) -> None:
    toolbar = window.findChild(QToolBar, "toolBar")
    brush_action = window.findChild(QAction, "actionModeBrush")
    image_view = window.findChild(AnnotationView, "imageView")
    if toolbar is None or brush_action is None:
        return

    current_size = max(4, int(app_state.brush_size_px))
    app_state.brush_size_px = current_size

    menu = QMenu(window)
    menu.setTitle("Brush Size")

    row = QWidget(menu)
    row_layout = QVBoxLayout(row)
    row_layout.setContentsMargins(8, 6, 8, 6)
    row_layout.setSpacing(8)
    label = QLabel("Brush Size", row)
    value_label = QLabel(row)
    slider = QSlider(Qt.Orientation.Horizontal, row)
    slider.setRange(4, 256)
    slider.setSingleStep(2)
    slider.setPageStep(8)
    slider.setValue(current_size)
    row_layout.addWidget(label)
    row_layout.addWidget(value_label)
    row_layout.addWidget(slider)

    row_action = QWidgetAction(menu)
    row_action.setDefaultWidget(row)
    menu.addAction(row_action)

    def _apply_brush_size(size: int) -> None:
        clamped = max(4, int(size))
        app_state.brush_size_px = clamped
        radius = max(1, clamped // 2)
        value_label.setText(f"Radius: {radius}px | Diameter: {clamped}px")
        brush_action.setToolTip(
            f"Brush mode (R {radius}px / D {clamped}px) - use button arrow to change size"
        )
        brush_action.setStatusTip(f"Brush size: radius {radius}px, diameter {clamped}px")
        if image_view is not None:
            image_view.set_brush_size(clamped)
        _save_setting(SETTINGS_BRUSH_SIZE, clamped)

    slider.valueChanged.connect(_apply_brush_size)
    _apply_brush_size(current_size)

    button = toolbar.widgetForAction(brush_action)
    if isinstance(button, QToolButton):
        button.setMenu(menu)
        button.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)

    window._brush_size_menu = menu
    window._brush_size_slider = slider


def _wire_sam_controls(window: QMainWindow, app_state: AppState) -> None:
    toolbar = window.findChild(QToolBar, "toolBar")
    sam_action = window.findChild(QAction, "actionModeSAM")
    model_combo = window.findChild(QComboBox, "samModelComboBox")
    point_button = window.findChild(QToolButton, "samPointModeButton")
    box_button = window.findChild(QToolButton, "samBoxModeButton")
    prompt_edit = window.findChild(QLineEdit, "samPromptLineEdit")
    if (
        toolbar is None
        or sam_action is None
        or model_combo is None
        or point_button is None
        or box_button is None
        or prompt_edit is None
    ):
        return

    if getattr(window, "_sam_widget_actions", None) is None:
        model_action = toolbar.addWidget(model_combo)
        point_action = toolbar.addWidget(point_button)
        box_action = toolbar.addWidget(box_button)
        prompt_action = toolbar.addWidget(prompt_edit)
        model_combo.show()
        point_button.show()
        box_button.show()
        prompt_edit.show()
        window._sam_widget_actions = [model_action, point_action, box_action, prompt_action]

    if app_state.sam_model and model_combo.findText(app_state.sam_model) == -1:
        model_combo.addItem(app_state.sam_model)
    model_combo.setCurrentText(app_state.sam_model)

    mode_group = QButtonGroup(window)
    mode_group.setExclusive(True)
    mode_group.addButton(point_button)
    mode_group.addButton(box_button)

    prompt_edit.setText(app_state.sam_prompt)

    def _sync_prompt_enabled_state() -> None:
        is_sam3 = app_state.sam_model.strip().lower() == "sam 3"
        prompt_edit.setEnabled(is_sam3)
        if is_sam3:
            prompt_edit.setStatusTip("Text prompt used for SAM 3 prompt mode")
        else:
            prompt_edit.setStatusTip("Prompt is available when SAM 3 is selected")

    def _apply_sam_model(model_name: str) -> None:
        selected_model = model_name.strip() or SAM_MODEL_OPTIONS[-1]
        app_state.sam_model = selected_model
        _save_setting(SETTINGS_SAM_MODEL, selected_model)
        _sync_prompt_enabled_state()

    def _apply_sam_input_mode(mode_name: str) -> None:
        selected_mode = "box" if mode_name == "box" else "point"
        app_state.sam_input_mode = selected_mode
        point_button.setChecked(selected_mode == "point")
        box_button.setChecked(selected_mode == "box")
        _save_setting(SETTINGS_SAM_INPUT_MODE, selected_mode)

    def _apply_sam_prompt(prompt_text: str) -> None:
        app_state.sam_prompt = prompt_text
        _save_setting(SETTINGS_SAM_PROMPT, prompt_text)

    model_combo.currentTextChanged.connect(_apply_sam_model)
    point_button.clicked.connect(lambda checked: _apply_sam_input_mode("point") if checked else None)
    box_button.clicked.connect(lambda checked: _apply_sam_input_mode("box") if checked else None)
    prompt_edit.textChanged.connect(_apply_sam_prompt)

    _apply_sam_model(app_state.sam_model)
    _apply_sam_input_mode(app_state.sam_input_mode)

    window._sam_model_combo = model_combo
    window._sam_prompt_edit = prompt_edit
    window._sam_mode_group = mode_group
    window._sam_point_button = point_button
    window._sam_box_button = box_button


def _apply_toolbar_icons(window: QMainWindow) -> None:
    """Set toolbar action icons: standard pixmaps for New/Open, bundled SVGs for Undo/Redo."""
    style = window.style()

    _SP = QStyle.StandardPixmap
    standard_icons: dict[str, QStyle.StandardPixmap] = {
        "actionNew": _SP.SP_FileIcon,
        "actionOpen": _SP.SP_DirOpenIcon,
    }
    for name, sp in standard_icons.items():
        action = window.findChild(QAction, name)
        if action is not None:
            action.setIcon(style.standardIcon(sp))

    bundled_icons: dict[str, str] = {
        "actionUndo": ":/icons/undo.svg",
        "actionRedo": ":/icons/redo.svg",
    }
    for name, path in bundled_icons.items():
        action = window.findChild(QAction, name)
        if action is not None:
            action.setIcon(QIcon(path))


def _restore_application_settings(window: QMainWindow, app_state: AppState) -> None:
    settings = QSettings()

    width = settings.value(SETTINGS_WINDOW_WIDTH, window.width(), type=int)
    height = settings.value(SETTINGS_WINDOW_HEIGHT, window.height(), type=int)
    if width > 0 and height > 0:
        window.resize(width, height)

    show_names_cb = window.findChild(QCheckBox, "showCategoryNamesCheckBox")
    if show_names_cb is not None:
        show_names_cb.setChecked(
            settings.value(
                SETTINGS_SHOW_CATEGORY_NAMES,
                show_names_cb.isChecked(),
                type=bool,
            )
        )

    show_ids_cb = window.findChild(QCheckBox, "showAnnoIdsCheckBox")
    if show_ids_cb is not None:
        show_ids_cb.setChecked(
            settings.value(
                SETTINGS_SHOW_ANNOTATION_IDS,
                show_ids_cb.isChecked(),
                type=bool,
            )
        )

    opacity_slider = window.findChild(QSlider, "markerOpacitySlider")
    if opacity_slider is not None:
        opacity_value = settings.value(
            SETTINGS_MARKER_OPACITY,
            opacity_slider.value(),
            type=int,
        )
        opacity_slider.setValue(
            max(opacity_slider.minimum(), min(opacity_slider.maximum(), opacity_value))
        )

    eraser_size = settings.value(
        SETTINGS_ERASER_SIZE,
        app_state.eraser_size_px,
        type=int,
    )
    app_state.eraser_size_px = max(4, int(eraser_size))

    brush_size = settings.value(
        SETTINGS_BRUSH_SIZE,
        app_state.brush_size_px,
        type=int,
    )
    app_state.brush_size_px = max(4, int(brush_size))

    sam_model = settings.value(
        SETTINGS_SAM_MODEL,
        app_state.sam_model,
        type=str,
    )
    app_state.sam_model = (sam_model or app_state.sam_model).strip() or app_state.sam_model

    sam_input_mode = settings.value(
        SETTINGS_SAM_INPUT_MODE,
        app_state.sam_input_mode,
        type=str,
    )
    app_state.sam_input_mode = "box" if sam_input_mode == "box" else "point"

    sam_prompt = settings.value(
        SETTINGS_SAM_PROMPT,
        app_state.sam_prompt,
        type=str,
    )
    app_state.sam_prompt = sam_prompt or ""


def _save_setting(key: str, value: Any) -> None:
    settings = QSettings()
    settings.setValue(key, value)
    settings.sync()


def _save_window_settings(window: QMainWindow) -> None:
    _save_setting(SETTINGS_WINDOW_WIDTH, window.width())
    _save_setting(SETTINGS_WINDOW_HEIGHT, window.height())


def create_main_window() -> QMainWindow:
    ui_path = _ui_file_path()
    loader = QUiLoader()
    loader.registerCustomWidget(AnnotationView)
    ui_file = QFile(str(ui_path))

    if not ui_file.open(QIODevice.ReadOnly):
        raise RuntimeError(f"Unable to open UI file: {ui_path}")

    try:
        window = loader.load(ui_file)
    finally:
        ui_file.close()

    if window is None:
        raise RuntimeError(f"Unable to load UI file: {ui_path}")

    if not isinstance(window, QMainWindow):
        raise TypeError("Loaded UI root widget is not a QMainWindow")

    return window


def main() -> int:
    app = QApplication.instance()
    if app is None:
        app = QApplication(sys.argv)

    app.setOrganizationName("DabblingBadgerLLC")
    app.setApplicationName("SimplyLabel")

    app_state = AppState()
    app_state.categories = []
    app_state.category_visibility = {}
    app_state.category_colors = {}
    app_state.selected_image_annotations = []
    app_state.annotation_visibility = {}
    app.setProperty("app_state", app_state)
    recent_projects = RecentProjectsManager()

    window = create_main_window()
    window.app_state = app_state
    _restore_application_settings(window, app_state)
    
    # Initialize undo/redo management
    undo_manager = UndoManager(main_window=window, undo_limit=100)
    window.undo_manager = undo_manager
    
    _ensure_image_list_controller(window, app_state).clear()
    _ensure_categories_list_controller(window, app_state).clear()
    _ensure_modalities_list_controller(window, app_state).clear()
    _ensure_annotations_list_controller(window).clear()
    _wire_actions(window, app, app_state, recent_projects)
    _wire_tool_mode_actions(window, app_state)
    _wire_brush_size_selector(window, app_state)
    _wire_eraser_size_selector(window, app_state)
    _wire_sam_controls(window, app_state)
    _wire_category_buttons(window, app_state)

    image_view = window.findChild(AnnotationView, "imageView")
    if image_view is not None:
        image_view.set_brush_size(app_state.brush_size_px)
        image_view.set_eraser_size(app_state.eraser_size_px)
        image_view.set_annotation_callbacks(
            on_bbox_selected=lambda annotation_key: _on_annotation_selected(
                window,
                app_state,
                annotation_key,
            ),
            on_bbox_changed=lambda annotation_key, old_bbox, new_bbox: _on_bbox_geometry_changed(
                window,
                app_state,
                annotation_key,
                old_bbox,
                new_bbox,
            ),
            can_edit_mask=lambda: _allow_mask_tool_action(window, show_popup=True),
            on_mask_brushed=lambda annotation_key, before_mask, after_mask: _on_mask_brushed(
                window,
                app_state,
                annotation_key,
                before_mask,
                after_mask,
            ),
            on_mask_erased=lambda annotation_key, before_mask, after_mask: _on_mask_erased(
                window,
                app_state,
                annotation_key,
                before_mask,
                after_mask,
            ),
        )

    show_names_cb = window.findChild(QCheckBox, "showCategoryNamesCheckBox")
    if show_names_cb is not None:
        show_names_cb.stateChanged.connect(
            lambda _: _refresh_annotation_visibility(window, app_state)
        )
        show_names_cb.stateChanged.connect(
            lambda _: _save_setting(
                SETTINGS_SHOW_CATEGORY_NAMES,
                show_names_cb.isChecked(),
            )
        )

    show_ids_cb = window.findChild(QCheckBox, "showAnnoIdsCheckBox")
    if show_ids_cb is not None:
        show_ids_cb.stateChanged.connect(
            lambda _: _refresh_annotation_visibility(window, app_state)
        )
        show_ids_cb.stateChanged.connect(
            lambda _: _save_setting(
                SETTINGS_SHOW_ANNOTATION_IDS,
                show_ids_cb.isChecked(),
            )
        )

    opacity_slider = window.findChild(QSlider, "markerOpacitySlider")
    overlay_refresh_timer = QTimer(window)
    overlay_refresh_timer.setSingleShot(True)
    overlay_refresh_timer.setInterval(20)
    overlay_refresh_timer.timeout.connect(lambda: _refresh_annotation_visibility(window, app_state))
    window._overlay_refresh_timer = overlay_refresh_timer
    if opacity_slider is not None:
        opacity_slider.valueChanged.connect(
            lambda _: overlay_refresh_timer.start()
        )
        opacity_slider.valueChanged.connect(
            lambda value: _save_setting(SETTINGS_MARKER_OPACITY, int(value))
        )

    app.aboutToQuit.connect(lambda: _save_window_settings(window))
    app.aboutToQuit.connect(lambda: _shutdown_annotation_cache_executor(window))

    _apply_toolbar_icons(window)
    window.show()
    QTimer.singleShot(0, lambda: _apply_default_splitter_sizes(window))
    return app.exec()
