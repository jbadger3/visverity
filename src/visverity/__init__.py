from importlib.metadata import version, PackageNotFoundError

try:
    __version__ = version("visverity")
except PackageNotFoundError:
    raise RuntimeError("visverity package version not found!")
