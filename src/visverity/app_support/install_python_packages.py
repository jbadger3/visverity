from __future__ import annotations

import os
from queue import Empty, Queue
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from visverity.app_support.paths import get_app_data_dir


class InstallCanceled(Exception):
    pass


_INSTALL_LOG_LOCK = threading.Lock()


def _install_log_path() -> Path:
    log_dir = get_app_data_dir() / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    return log_dir / "package_install.log"


def _install_log(message: str, *, echo: bool = True, already_newline: bool = False) -> None:
    line = message if already_newline else f"{message}\n"
    if echo:
        print(message, end="" if already_newline else "\n", flush=True)
    with _INSTALL_LOG_LOCK:
        with _install_log_path().open("a", encoding="utf-8") as handle:
            handle.write(line)


def _install_log_session_header(title: str) -> None:
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    _install_log(f"\n===== {title} @ {stamp} =====", echo=False)


def install_python_packages_to_target(
    target_dir: Path,
    packages: list[str],
    *,
    pre: bool = False,
    index_url: str | None = None,
    extra_index_urls: list[str] | None = None,
    verbose: bool = False,
    should_cancel: Any = None,
    on_output_line: Any = None,
) -> None:
    if not packages:
        return
    _install_log(
        f"Installing Python packages to {target_dir}: {packages} "
        f"(pre={pre} index_url={index_url})"
    )
    command: list[str] = [
        sys.executable,
        "-m",
        "pip",
        "install",
        "--upgrade",
        "--target",
        str(target_dir),
    ]
    if verbose:
        command.append("-vv")
    if pre:
        command.append("--pre")
    if index_url:
        command.extend(["--index-url", index_url])
    for extra_index_url in extra_index_urls or []:
        command.extend(["--extra-index-url", extra_index_url])
    command.extend(packages)
    _install_log(f"pip command: {' '.join(command)}")

    def _is_canceled() -> bool:
        if should_cancel is None:
            return False
        try:
            return bool(should_cancel())
        except Exception:
            return False

    if _is_canceled():
        raise InstallCanceled("Canceled by user")

    env = os.environ.copy()
    existing_pythonpath = env.get("PYTHONPATH")
    env["PYTHONPATH"] = (
        f"{target_dir}{os.pathsep}{existing_pythonpath}"
        if existing_pythonpath
        else str(target_dir)
    )

    process = subprocess.Popen(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=env,
    )

    stdout_chunks: list[str] = []
    stderr_chunks: list[str] = []
    output_queue: Queue[tuple[str, str]] = Queue()

    def _read_stream(stream: Any, stream_name: str) -> None:
        if stream is None:
            return
        try:
            for line in stream:
                output_queue.put((stream_name, line))
        finally:
            try:
                stream.close()
            except Exception:
                pass

    stdout_thread = threading.Thread(
        target=_read_stream,
        args=(process.stdout, "stdout"),
        daemon=True,
    )
    stderr_thread = threading.Thread(
        target=_read_stream,
        args=(process.stderr, "stderr"),
        daemon=True,
    )
    stdout_thread.start()
    stderr_thread.start()

    try:
        while True:
            while True:
                try:
                    stream_name, line = output_queue.get_nowait()
                except Empty:
                    break

                if stream_name == "stdout":
                    stdout_chunks.append(line)
                    _install_log(line, echo=True, already_newline=True)
                else:
                    stderr_chunks.append(line)
                    _install_log(line, echo=False, already_newline=True)

                if on_output_line is not None:
                    try:
                        on_output_line(stream_name, line)
                    except Exception:
                        pass

            if _is_canceled():
                process.terminate()
                try:
                    process.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
                _install_log("pip install canceled by user")
                raise InstallCanceled("Canceled by user")

            return_code = process.poll()
            if return_code is not None:
                stdout_thread.join(timeout=2)
                stderr_thread.join(timeout=2)

                while True:
                    try:
                        stream_name, line = output_queue.get_nowait()
                    except Empty:
                        break

                    if stream_name == "stdout":
                        stdout_chunks.append(line)
                        _install_log(line, echo=True, already_newline=True)
                    else:
                        stderr_chunks.append(line)
                        _install_log(line, echo=False, already_newline=True)

                    if on_output_line is not None:
                        try:
                            on_output_line(stream_name, line)
                        except Exception:
                            pass

                stdout = "".join(stdout_chunks)
                stderr = "".join(stderr_chunks)
                if return_code != 0:
                    details = (stderr or "").strip() or (stdout or "").strip() or "Unknown pip failure"
                    _install_log(f"pip install failed with code {return_code}")
                    raise RuntimeError(
                        "Failed to install Python dependencies: "
                        f"{' '.join(packages)}\n{details}"
                    )
                _install_log("pip install completed successfully")
                return

            time.sleep(0.1)
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
        stdout_thread.join(timeout=1)
        stderr_thread.join(timeout=1)
