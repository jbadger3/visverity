from __future__ import annotations

import numpy as np
import pytest
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QApplication, QGraphicsScene

from visverity.ui.main_window.annotation_view.annotation_overlay_renderer import (
    AnnotationOverlayRenderer,
    MaskRasterBridge,
)
from visverity.ui.main_window.annotation_view.label_primitives.bbox_qgraphicitem import BBoxQGraphicItem


class _FakeRuntimeJobs:
    def __init__(self) -> None:
        self._counter = 0
        self.submitted: list[str] = []
        self.canceled: list[str] = []

    def submit_worker(self, *, worker, category: str, on_finished=None, on_failed=None) -> str:  # noqa: ANN001
        del worker, category, on_finished, on_failed
        self._counter += 1
        job_id = f"job-{self._counter}"
        self.submitted.append(job_id)
        return job_id

    def cancel_job(self, job_id: str) -> bool:
        self.canceled.append(job_id)
        return True


def _ensure_qapplication() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


_APPLICATION = _ensure_qapplication()


@pytest.mark.parametrize("width", [0.5, 1.5, 4.0])
def test_bbox_border_width_is_fractional_and_preserves_selection_emphasis(width) -> None:
    item = BBoxQGraphicItem(
        annotation_key="id:1", bbox=(10.0, 10.0, 20.0, 20.0), color=QColor("red"),
        label="", anno_id="", id_font_size=9, selected=False, interactive=True,
        scene_bounds=QRectF(0.0, 0.0, 100.0, 100.0),
        on_selected=None, on_changed=None,
        line_style=Qt.PenStyle.DashLine, border_width=width,
    )
    assert item.pen().widthF() == width
    item.setSelected(True)
    assert item.pen().widthF() == width * 2.0
    item.setSelected(False)
    assert item.pen().widthF() == width
    assert item.pen().style() == Qt.PenStyle.DashLine
    assert item.current_bbox() == (10.0, 10.0, 20.0, 20.0)


def test_bbox_width_change_invalidates_cached_overlay() -> None:
    scene = QGraphicsScene()
    scene.setSceneRect(0.0, 0.0, 100.0, 100.0)
    renderer = AnnotationOverlayRenderer(scene, MaskRasterBridge(), runtime_jobs=_FakeRuntimeJobs())
    overlays = [((10.0, 10.0, 20.0, 20.0), "", QColor("red"), "", False, "id:1")]
    options = dict(is_select_mode=False, on_overlay_selected=None, on_bbox_geometry_changed=None)
    renderer.set_bbox_overlays(overlays, border_width=0.5, **options)
    assert renderer._bbox_overlay_items["id:1"].pen().widthF() == 0.5
    renderer.set_bbox_overlays(overlays, border_width=3.5, **options)
    assert renderer._bbox_overlay_items["id:1"].pen().widthF() == 3.5
    item = renderer._bbox_overlay_items["id:1"]
    renderer.set_bbox_overlays(overlays, border_width=3.5, **options)
    assert renderer._bbox_overlay_items["id:1"] is item


def test_set_segmentation_overlays_cancels_stale_mask_raster_job() -> None:
    application = _ensure_qapplication()
    scene = QGraphicsScene()
    bridge = MaskRasterBridge()
    runtime_jobs = _FakeRuntimeJobs()
    renderer = AnnotationOverlayRenderer(scene, bridge, runtime_jobs=runtime_jobs)

    mask_a = np.zeros((4, 4), dtype=np.uint8)
    mask_a[1:3, 1:3] = 1
    mask_b = np.zeros((4, 4), dtype=np.uint8)
    mask_b[0:1, 0:2] = 1

    renderer.set_segmentation_overlays(
        [],
        [
            (
                mask_a,
                (0.0, 0.0),
                (0.0, 0.0),
                (0.0, 0.0),
                "mask",
                QColor(0, 255, 0, 160),
                "m1",
                False,
                "mask:1",
            )
        ],
        is_select_mode=False,
        on_overlay_selected=None,
        on_polygon_geometry_changed=None,
    )

    assert runtime_jobs.submitted == ["job-1"]
    assert runtime_jobs.canceled == []

    renderer.set_segmentation_overlays(
        [],
        [
            (
                mask_b,
                (0.0, 0.0),
                (0.0, 0.0),
                (0.0, 0.0),
                "mask",
                QColor(0, 255, 0, 160),
                "m1",
                False,
                "mask:1",
            )
        ],
        is_select_mode=False,
        on_overlay_selected=None,
        on_polygon_geometry_changed=None,
    )

    assert runtime_jobs.submitted == ["job-1", "job-2"]
    assert runtime_jobs.canceled == ["job-1"]
