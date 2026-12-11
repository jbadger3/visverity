from __future__ import annotations

from collections import deque
from concurrent.futures import ThreadPoolExecutor
from itertools import islice
from typing import Any, Callable, Iterable, Iterator, TypeVar

from visverity.projects.project import Project
from visverity.services.runtime_jobs import BaseWorker

IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".bmp", ".tif", ".tiff", ".webp"}
_Item = TypeVar("_Item")
_Result = TypeVar("_Result")


def parallel_import_map(
    function: Callable[[_Item], _Result], items: Iterable[_Item], *, workers: int = 4
) -> Iterator[_Result]:
    iterator = iter(items)
    with ThreadPoolExecutor(
        max_workers=workers, thread_name_prefix="import-io"
    ) as pool:
        pending = deque(
            pool.submit(function, item) for item in islice(iterator, workers * 2)
        )
        while pending:
            result = pending.popleft().result()
            try:
                item = next(iterator)
            except StopIteration:
                pass
            else:
                pending.append(pool.submit(function, item))
            yield result


class ImportWorkerBase(BaseWorker):
    def __init__(self, project: Project) -> None:
        super().__init__()
        self.project = project
        self.stage_with_oxen = False

    def _is_canceled(self) -> bool:
        return bool(self._is_cancelled)

    def _complete_import(self, project: Project, payload: dict[str, Any]) -> None:
        payload["project_path"] = str(project.path)
        if self.stage_with_oxen:
            self.progress.emit(0, 0, "Exporting project index...")
            project.archive_project_index(progress=self.progress.emit)
            paths = payload.get("oxen_paths")
            targets = (
                [project.path / path for path in paths]
                if paths
                else [project.media_dir, project.annotations_dir]
            )
            payload["oxen_stage_paths"] = [
                str(target)
                for target in [
                    *targets,
                    project.project_descriptor_path,
                    project.oxenignore_path,
                    project.metadata_dir,
                ]
            ]
        self.finished.emit(payload)
