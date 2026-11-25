from importlib import import_module
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from visverity.services.annotation_sync import AnnotationSyncService, UIRuntimeState
    from visverity.services.runtime_jobs import (
        AnnotationCacheRuntime,
        BaseWorker,
        JobDescriptor,
        JobState,
        RuntimeDependencies,
        RuntimeJobsService,
    )

__all__ = [
    "AnnotationCacheRuntime",
    "AnnotationSyncService",
    "BaseWorker",
    "JobDescriptor",
    "JobState",
    "RuntimeDependencies",
    "RuntimeJobsService",
    "UIRuntimeState",
]


def __getattr__(name: str):
    if name not in __all__:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    module = (
        "annotation_sync"
        if name in ("AnnotationSyncService", "UIRuntimeState")
        else "runtime_jobs"
    )
    return getattr(import_module(f"{__name__}.{module}"), name)
