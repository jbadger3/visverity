from pathlib import Path
from types import SimpleNamespace

import pytest

from visverity.exporters import export_wizard
from visverity.projects.project import Project, ProjectAccessMode


@pytest.mark.parametrize("historical", [False, True])
def test_export_wizard_uses_active_project_and_safe_default(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, historical: bool
) -> None:
    project = Project.create(tmp_path / "project")
    if historical:
        project.set_access_mode(ProjectAccessMode.HISTORICAL_READ_ONLY)
    state = SimpleNamespace(project=SimpleNamespace(current_project=project))
    defaults, workers = [], []

    class Options:
        export_root_text = str(tmp_path)
        dataset_folder_name = "dataset"
        annotations_file_name = "annotations.json"
        include_images = False

        def __init__(self, _name, default_root, _window):
            defaults.append(default_root)

        def exec(self):
            return export_wizard.QDialog.DialogCode.Accepted

    monkeypatch.setattr(export_wizard, "CocoExportOptionsDialog", Options)
    monkeypatch.setattr(
        export_wizard,
        "run_export_worker",
        lambda _window, _jobs, worker, _finished: workers.append(worker),
    )

    export_wizard._export_coco_dataset(object(), state, object())

    assert defaults == [Path.home()]
    assert len(workers) == 1
    assert workers[0]._project is project


def test_export_wizard_rejects_a_stale_project(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = Project.create(tmp_path / "previous")
    current = Project.create(tmp_path / "current")
    state = SimpleNamespace(project=SimpleNamespace(current_project=project))
    warnings = []

    class Options:
        def __init__(self, *_args):
            pass

        def exec(self):
            state.project.current_project = current
            return export_wizard.QDialog.DialogCode.Accepted

    monkeypatch.setattr(export_wizard, "CocoExportOptionsDialog", Options)
    monkeypatch.setattr(
        export_wizard.QMessageBox,
        "warning",
        lambda _window, _title, text: warnings.append(text),
    )
    monkeypatch.setattr(
        export_wizard,
        "run_export_worker",
        lambda *_args: pytest.fail("A stale export must not be scheduled"),
    )

    export_wizard._export_coco_dataset(object(), state, object())

    assert len(warnings) == 1
    assert "project changed" in warnings[0].lower()
