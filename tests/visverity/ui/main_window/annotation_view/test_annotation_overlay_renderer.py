from __future__ import annotations

import numpy as np
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QApplication, QGraphicsScene

from visverity.ui.main_window.annotation_view.annotation_overlay_renderer import (
    AnnotationOverlayRenderer,
    MaskRasterBridge,
)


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
