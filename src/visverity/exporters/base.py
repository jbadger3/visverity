from __future__ import annotations

from visverity.services.runtime_jobs import BaseWorker


class ExportWorkerBase(BaseWorker):
    def __init__(self) -> None:
        super().__init__()

    def _is_canceled(self) -> bool:
        return bool(self._is_cancelled)
