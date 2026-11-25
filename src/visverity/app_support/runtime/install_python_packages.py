from __future__ import annotations

import os
import logging
from queue import Empty, Queue
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

from visverity.app_support.logging_runtime import sanitize_text

_logger = logging.getLogger(__name__)


class InstallCanceled(Exception):
    pass


def install_python_packages_to_target(
    target_dir: Path,
    packages: list[str],
    *,
    pre: bool = False,
    index_url: str | None = None,
    extra_index_urls: list[str] | None = None,
    verbose: bool = False,
    only_binary: bool = False,
    should_cancel: Any = None,
    on_output_line: Any = None,
) -> None:
    """Installs a list of Python packages to the specified target directory.

    Args:
        target_dir: The directory where the packages should be installed.
        packages: A list of package names to install.
        pre: Whether to include pre-release versions.
        index_url: The base URL of the Python Package Index.
        extra_index_urls: Additional package index URLs.
        verbose: Whether to enable verbose output.
        only_binary: Whether to only install binary packages.
        should_cancel: A callable that returns True if the installation should be canceled.
        on_output_line: A callable that is called with each line of output.

    Raises:
        :class:`InstallCanceled`: If the installation is canceled by the user.
    """
    if not packages:
        return
    _logger.info(
        "Package installation started",
        extra={"fields": {"package_count": len(packages), "pre": pre}},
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
    if only_binary:
        command.append("--only-binary=:all:")
    if index_url:
        command.extend(["--index-url", index_url])
    for extra_index_url in extra_index_urls or []:
        command.extend(["--extra-index-url", extra_index_url])
    command.extend(packages)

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
                else:
                    stderr_chunks.append(line)
                _logger.info(
                    "%s",
                    sanitize_text(line.rstrip()),
                    extra={"fields": {"stream": stream_name}},
                )

                if on_output_line is not None:
                    try:
                        on_output_line(stream_name, sanitize_text(line))
                    except Exception:
                        pass

            if _is_canceled():
                process.terminate()
                try:
                    process.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
                _logger.info("Package installation canceled")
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
                    else:
                        stderr_chunks.append(line)
                    _logger.info(
                        "%s",
                        sanitize_text(line.rstrip()),
                        extra={"fields": {"stream": stream_name}},
                    )

                    if on_output_line is not None:
                        try:
                            on_output_line(stream_name, sanitize_text(line))
                        except Exception:
                            pass

                stdout = "".join(stdout_chunks)
                stderr = "".join(stderr_chunks)
                if return_code != 0:
                    details = (
                        (stderr or "").strip()
                        or (stdout or "").strip()
                        or "Unknown pip failure"
                    )
                    _logger.error(
                        "Package installation failed",
                        extra={"fields": {"return_code": return_code}},
                    )
                    raise RuntimeError(
                        "Failed to install Python dependencies:\n"
                        + sanitize_text(details)
                    )
                _logger.info("Package installation completed")
                return

            time.sleep(0.1)
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
        stdout_thread.join(timeout=1)
        stderr_thread.join(timeout=1)
