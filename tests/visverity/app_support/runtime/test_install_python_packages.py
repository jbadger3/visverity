from __future__ import annotations

import sys

import pytest

from visverity.app_support.runtime import install_python_packages as installer


@pytest.fixture
def fake_pip(monkeypatch):
    original_popen = installer.subprocess.Popen
    commands, processes = [], []

    def launch(script):
        def popen(command, **kwargs):
            commands.append((command, kwargs))
            process = original_popen([sys.executable, "-u", "-c", script], **kwargs)
            processes.append(process)
            return process

        monkeypatch.setattr(installer.subprocess, "Popen", popen)
        return commands, processes

    yield launch
    for process in processes:
        if process.poll() is None:
            process.kill()
        process.wait(timeout=5)


def test_pip_options_and_output_are_forwarded(fake_pip, monkeypatch, tmp_path) -> None:
    commands, processes = fake_pip(
        "import sys; print('progress'); print('diagnostic', file=sys.stderr)"
    )
    monkeypatch.setenv("PYTHONPATH", "/existing")
    output = []
    installer.install_python_packages_to_target(
        tmp_path,
        ["example-package==1.0"],
        pre=True,
        verbose=True,
        only_binary=True,
        index_url="https://example.invalid/simple",
        extra_index_urls=["https://extra.invalid/simple"],
        on_output_line=lambda *args: output.append(args),
    )
    command, kwargs = commands[0]
    assert command == [
        sys.executable,
        "-m",
        "pip",
        "install",
        "--upgrade",
        "--target",
        str(tmp_path),
        "-vv",
        "--pre",
        "--only-binary=:all:",
        "--index-url",
        "https://example.invalid/simple",
        "--extra-index-url",
        "https://extra.invalid/simple",
        "example-package==1.0",
    ]
    assert kwargs["env"]["PYTHONPATH"] == f"{tmp_path}{installer.os.pathsep}/existing"
    assert sorted(output) == [("stderr", "diagnostic\n"), ("stdout", "progress\n")]
    assert processes[0].returncode == 0


def test_pip_failure_reports_stderr_and_stops_process(fake_pip, tmp_path) -> None:
    commands, processes = fake_pip(
        "import sys; print('simulated pip failure', file=sys.stderr); sys.exit(2)"
    )
    with pytest.raises(RuntimeError, match="simulated pip failure"):
        installer.install_python_packages_to_target(tmp_path, ["example-package==1.0"])
    assert len(commands) == 1
    assert processes[0].returncode == 2


def test_pip_cancellation_terminates_running_process(fake_pip, tmp_path) -> None:
    commands, processes = fake_pip(
        "import threading; print('started', flush=True); threading.Event().wait()"
    )
    cancelled = False

    def output(stream, line):
        nonlocal cancelled
        cancelled = stream == "stdout" and line.strip() == "started"

    with pytest.raises(installer.InstallCanceled):
        installer.install_python_packages_to_target(
            tmp_path,
            ["example-package==1.0"],
            should_cancel=lambda: cancelled,
            on_output_line=output,
        )
    assert len(commands) == 1
    assert processes[0].poll() is not None
