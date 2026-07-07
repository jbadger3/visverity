from importlib.metadata import PackageNotFoundError, version


def _resolve_version() -> str:
    # Support monorepo usage where visverity is packaged under visverity-pro.
    for dist_name in ("visverity", "visverity-pro"):
        try:
            return version(dist_name)
        except PackageNotFoundError:
            continue
    return "0.0.0+local"


__version__ = _resolve_version()
