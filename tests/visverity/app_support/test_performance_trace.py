import logging

import pytest

from visverity.app_support import performance_trace as perf


def test_tracing_is_opt_in_and_context_is_restored(monkeypatch, caplog) -> None:
    caplog.set_level(logging.INFO, logger="visverity.performance")
    monkeypatch.delenv("VISVERITY_PERFORMANCE_TRACE", raising=False)
    with perf.request_context(12), perf.span("disabled"):
        pass
    assert not caplog.records

    monkeypatch.setenv("VISVERITY_PERFORMANCE_TRACE", "1")
    with perf.request_context(12):
        with pytest.raises(ValueError), perf.span("failure"):
            raise ValueError("not logged")
    perf.event("outside")

    failure, outside = [record.fields for record in caplog.records]
    assert failure["event"] == "failure"
    assert failure["request_id"] == 12
    assert failure["status"] == "error"
    assert failure["duration_ms"] >= 0
    assert "request_id" not in outside
    assert outside["monotonic_ns"] >= failure["monotonic_ns"]


def test_annotation_load_context_is_independent_and_restored(
    monkeypatch, caplog
) -> None:
    monkeypatch.setenv("VISVERITY_PERFORMANCE_TRACE", "1")
    caplog.set_level(logging.INFO, logger="visverity.performance")
    with perf.request_context(12), perf.annotation_load_context(21):
        perf.event("outer")
        with pytest.raises(ValueError), perf.annotation_load_context(22):
            perf.event("inner")
            raise ValueError("not logged")
        perf.event("restored")
    perf.event("outside")

    outer, inner, restored, outside = [record.fields for record in caplog.records]
    assert [
        outer["annotation_load_id"],
        inner["annotation_load_id"],
        restored["annotation_load_id"],
    ] == [21, 22, 21]
    assert all(record["request_id"] == 12 for record in (outer, inner, restored))
    assert "annotation_load_id" not in outside
    assert "request_id" not in outside
