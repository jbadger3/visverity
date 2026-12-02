"""Opt-in structured performance diagnostics."""

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps
import logging
import os
from time import perf_counter_ns
from typing import Callable, ParamSpec, TypeVar

_logger = logging.getLogger("visverity.performance")
_request_id: ContextVar[int | None] = ContextVar("performance_request_id", default=None)
_annotation_load_id: ContextVar[int | None] = ContextVar(
    "performance_annotation_load_id", default=None
)
_P = ParamSpec("_P")
_R = TypeVar("_R")


def enabled() -> bool:
    """Return whether performance tracing was enabled for this process."""
    return os.environ.get("VISVERITY_PERFORMANCE_TRACE") == "1"


def event(name: str, **fields: object) -> None:
    """Log a monotonic timestamp and structured, non-sensitive measurements."""
    if not enabled():
        return
    request_id = _request_id.get()
    if request_id is not None:
        fields.setdefault("request_id", request_id)
    annotation_load_id = _annotation_load_id.get()
    if annotation_load_id is not None:
        fields.setdefault("annotation_load_id", annotation_load_id)
    _logger.info(
        "Performance: %s",
        name,
        extra={"fields": {"event": name, "monotonic_ns": perf_counter_ns(), **fields}},
    )


@contextmanager
def request_context(request_id: int | None) -> Iterator[None]:
    """Associate measurements with an inference request."""
    token = _request_id.set(request_id)
    try:
        yield
    finally:
        _request_id.reset(token)


def current_request_id() -> int | None:
    """Return the request associated with the current synchronous operation."""
    return _request_id.get()


@contextmanager
def annotation_load_context(annotation_load_id: int | None) -> Iterator[None]:
    """Associate measurements with an image selection."""
    token = _annotation_load_id.set(annotation_load_id)
    try:
        yield
    finally:
        _annotation_load_id.reset(token)


def current_annotation_load_id() -> int | None:
    """Return the image selection associated with the current operation."""
    return _annotation_load_id.get()


@contextmanager
def span(name: str, **fields: object) -> Iterator[None]:
    """Record a duration, including failures, when tracing is enabled."""
    if not enabled():
        yield
        return
    start = perf_counter_ns()
    try:
        yield
    except BaseException:
        event(
            name,
            duration_ms=(perf_counter_ns() - start) / 1_000_000,
            status="error",
            **fields,
        )
        raise
    else:
        event(
            name,
            duration_ms=(perf_counter_ns() - start) / 1_000_000,
            status="ok",
            **fields,
        )


def timed(name: str) -> Callable[[Callable[_P, _R]], Callable[_P, _R]]:
    """Time a function without changing its signature or return value."""

    def decorate(function: Callable[_P, _R]) -> Callable[_P, _R]:
        @wraps(function)
        def wrapped(*args: _P.args, **kwargs: _P.kwargs) -> _R:
            with span(name):
                return function(*args, **kwargs)

        return wrapped

    return decorate
