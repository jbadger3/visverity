from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from visverity.ui.main_window.main_window_controller import MainWindowController


def _controller(tmp_path: Path, selected: Path | None, after_reload: Path | None):
    calls: list = []
    selection = SimpleNamespace(selected_image_path=selected)
    project = SimpleNamespace(rehydrate_project_index=lambda: calls.append("rehydrate"))
    media_view = SimpleNamespace(
        set_project=lambda _project: (calls.append("set_project"), setattr(selection, "selected_image_path", after_reload))
    )
    services = SimpleNamespace(
        undo_manager=SimpleNamespace(clear=lambda: calls.append("undo_clear")),
        annotation_sync=SimpleNamespace(annotation_cache=SimpleNamespace(clear=lambda: calls.append("cache_clear"))),
    )
    fake = SimpleNamespace(
        _require_services=lambda: services,
        _app_state=SimpleNamespace(project=SimpleNamespace(current_project=project), selection=selection),
        ui=SimpleNamespace(mediaDockWidget=SimpleNamespace(media_view_widget_controller=media_view)),
        _handle_selected_image_path_changed=lambda path: calls.append(("reload", path)),
    )
    return fake, selection, calls


def test_branch_change_reloads_selected_image_when_selection_is_unchanged(tmp_path: Path) -> None:
    image = tmp_path / "a.png"
    image.write_bytes(b"x")
    fake, _selection, calls = _controller(tmp_path, image, image)

    MainWindowController._handle_branch_changed(fake)

    assert calls == ["undo_clear", "cache_clear", "rehydrate", "set_project", ("reload", image)]


def test_branch_change_clears_selection_when_image_is_gone(tmp_path: Path) -> None:
    image = tmp_path / "missing.png"
    fake, selection, calls = _controller(tmp_path, image, image)

    MainWindowController._handle_branch_changed(fake)

    assert selection.selected_image_path is None
    assert ("reload", image) not in calls


def test_branch_change_leaves_a_changed_selection_to_the_normal_signal(tmp_path: Path) -> None:
    other = tmp_path / "b.png"
    fake, _selection, calls = _controller(tmp_path, tmp_path / "a.png", other)

    MainWindowController._handle_branch_changed(fake)

    assert not any(isinstance(call, tuple) for call in calls)
