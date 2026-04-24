from __future__ import annotations

import os
import sys

_ENABLE_FLAGS = {"--debug-trace"}
_TRUE_VALUES = {"1", "true", "yes", "on"}
_FALSE_VALUES = {"0", "false", "no", "off"}

_enabled: bool | None = None


def _env_value_to_bool(value: str | None) -> bool | None:
    if value is None:
        return None
    normalized = value.strip().lower()
    if normalized in _TRUE_VALUES:
        return True
    if normalized in _FALSE_VALUES:
        return False
    return None


def configure_from_argv(argv: list[str] | None = None) -> list[str]:
    """Consume debug trace flags from argv and return sanitized argv."""
    global _enabled

    args = list(sys.argv if argv is None else argv)
    if not args:
        _enabled = _env_value_to_bool(os.getenv("SIMPLYLABEL_DEBUG_TRACE"))
        return args

    sanitized = [args[0]]
    cli_enabled = False
    for arg in args[1:]:
        if arg in _ENABLE_FLAGS:
            cli_enabled = True
            continue
        sanitized.append(arg)

    env_enabled = _env_value_to_bool(os.getenv("SIMPLYLABEL_DEBUG_TRACE"))
    if cli_enabled:
        _enabled = cli_enabled
    elif env_enabled is not None:
        _enabled = env_enabled
    else:
        _enabled = False

    return sanitized


def is_enabled() -> bool:
    global _enabled
    if _enabled is None:
        if any(flag in sys.argv for flag in _ENABLE_FLAGS):
            _enabled = True
        else:
            _enabled = _env_value_to_bool(os.getenv("SIMPLYLABEL_DEBUG_TRACE"))
            if _enabled is None:
                _enabled = False
    return bool(_enabled)
