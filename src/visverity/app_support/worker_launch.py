"""Launch Python workers without treating packaged GUI launchers as interpreters."""

from importlib.metadata import PackageNotFoundError, distribution
from pathlib import Path
import plistlib
import re
import sys

from PySide6.QtCore import QProcessEnvironment


_BOOTSTRAP = (
    "import runpy,site,sys;"
    "site.addsitedir(sys.argv[1]);"
    "site.addsitedir(sys.argv[2]);"
    "runpy.run_module(sys.argv[3],run_name='__main__',alter_sys=True)"
)


def build_worker_launch_config(
    module: str,
) -> tuple[str, tuple[str, ...], QProcessEnvironment]:
    """Build the executable, arguments, and environment for a worker process.

    Briefcase identifies packaged sources through its distribution INSTALLER
    metadata. Native launchers select their module through
    BRIEFCASE_MAIN_MODULE. Interpreter-based bundles need their bundled import
    paths restored, including .pth files, before running the worker.

    In development, the executable is the current Python interpreter. In a
    macOS bundle, it is the app's native launcher; on Windows, it is the
    bundled python.exe. On Linux, it is the current process executable, either
    the native app launcher or a Python interpreter, depending on the bundle.

    Args:
        module: Importable worker module with a main entry point.

    Returns:
        Executable, arguments, and child-only environment.

    Raises:
        RuntimeError: The bundle has no supported worker executable.
    """
    environment = QProcessEnvironment.systemEnvironment()
    environment.remove("BRIEFCASE_DEBUG")
    environment.remove("BRIEFCASE_MAIN_MODULE")
    environment.insert("PYTHONUNBUFFERED", "1")
    app = Path(__file__).resolve().parents[2]
    packages = app.parent / "app_packages"
    bundled = False
    for distribution_name in ("visverity", "visverity-pro"):
        try:
            if (
                distribution(distribution_name).read_text("INSTALLER") or ""
            ).strip() == "briefcase":
                bundled = True
                break
        except PackageNotFoundError:
            continue

    if not bundled:
        if getattr(sys, "frozen", False) or not sys.executable:
            raise RuntimeError("This package format cannot launch Python workers.")
        return sys.executable, ("-u", "-m", module), environment

    if not app.is_dir() or not packages.is_dir():
        raise RuntimeError("The packaged worker import directories are missing.")

    if sys.platform == "darwin":
        contents = app.parent.parent
        try:
            with (contents / "Info.plist").open("rb") as stream:
                executable_name = plistlib.load(stream)["CFBundleExecutable"]
            if (
                not isinstance(executable_name, str)
                or Path(executable_name).name != executable_name
            ):
                raise ValueError("Invalid bundle executable")
            executable = contents / "MacOS" / executable_name
        except (OSError, ValueError, KeyError, plistlib.InvalidFileException) as exc:
            raise RuntimeError("Cannot locate the macOS worker launcher.") from exc
        arguments = ()
        environment.insert("BRIEFCASE_MAIN_MODULE", module)
    elif sys.platform == "win32":
        executable = app.parent / "python.exe"
        arguments = ("-I", "-u", "-c", _BOOTSTRAP, str(app), str(packages), module)
    elif sys.platform == "linux":
        try:
            executable = Path("/proc/self/exe").resolve(strict=True)
        except OSError as exc:
            raise RuntimeError("Cannot locate the Linux worker executable.") from exc
        if re.fullmatch(r"python(?:\d+(?:\.\d+)*)?", executable.name):
            arguments = ("-I", "-u", "-c", _BOOTSTRAP, str(app), str(packages), module)
        else:
            arguments = ()
            environment.insert("BRIEFCASE_MAIN_MODULE", module)
    else:
        raise RuntimeError(f"Worker launch is unsupported on {sys.platform}.")

    if not executable.is_file():
        raise RuntimeError("The packaged worker executable is missing.")
    return str(executable), arguments, environment
