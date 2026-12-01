from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Callable

from visverity.inference.inference_model_spec import ModelCatalogEntry, ModelVariantSpec

if TYPE_CHECKING:
    from visverity.sam.inference_process_sam_controller import (
        InferenceProcessSamController,
    )
    from visverity.services.runtime_jobs import BaseWorker


@dataclass(frozen=True, slots=True)
class SamBackendProvider:
    """Registration data for one SAM backend.

    The catalog drives backend-specific model selection, and ``prepare_worker``
    creates the asynchronous job that returns ``resolved_artifacts`` and
    ``runtime_spec``. ``create_proxy`` builds a lightweight GUI-side controller
    configured with the selected model's capabilities. Worker process entry
    points are selected centrally by backend ID.
    Keeping these together lets optional backends register without making the
    base package import their implementation.
    """

    models: tuple[ModelCatalogEntry, ...]
    prepare_worker: Callable[[ModelCatalogEntry, ModelVariantSpec], BaseWorker]
    create_proxy: Callable[[ModelCatalogEntry], InferenceProcessSamController]
