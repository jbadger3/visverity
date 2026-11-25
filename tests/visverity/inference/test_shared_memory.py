from __future__ import annotations

import json
import subprocess
import sys

import numpy as np
import pytest

from visverity.inference.protocol import InferenceProtocolError
from visverity.inference.shared_inference_output import SharedInferenceOutput


def test_worker_created_shared_output_round_trip_and_cleanup(tmp_path) -> None:
    lease = SharedInferenceOutput(directory=tmp_path, request_id=1)
    try:
        assert not lease.path.exists()
        masks = np.array([[[1, 0], [0, 1]]], dtype=np.uint8)
        result = SharedInferenceOutput.write(
            json.loads(json.dumps(lease.to_dict())), masks
        )
        assert lease.path.stat().st_size == masks.nbytes
        wire_result = json.loads(json.dumps(result))
        actual = lease.read(wire_result)
        assert np.array_equal(actual, masks)
        assert actual.flags.owndata
    finally:
        lease.close()
    assert not lease.path.exists()


def test_independent_process_creates_exact_size_output(tmp_path) -> None:
    lease = SharedInferenceOutput(directory=tmp_path, request_id=2)
    try:
        assert not lease.path.exists()
        script = "\n".join(
            [
                "import json, sys, numpy as np",
                "from visverity.inference.shared_inference_output import SharedInferenceOutput",
                "result = SharedInferenceOutput.write(json.loads(sys.argv[1]), np.ones((1,2,2), dtype=np.uint8))",
                "print(json.dumps(result))",
            ]
        )
        completed = subprocess.run(
            [sys.executable, "-c", script, json.dumps(lease.to_dict())],
            capture_output=True,
            text=True,
            timeout=20,
            check=True,
        )
        assert np.array_equal(
            lease.read(json.loads(completed.stdout)), np.ones((1, 2, 2))
        )
        assert lease.path.stat().st_size == 4
        assert "resource_tracker" not in completed.stderr
    finally:
        lease.close()


@pytest.mark.parametrize(
    "change",
    [
        {"token": "other"},
        {"shape": [1, 100, 100]},
        {"dtype": "float32"},
        {"request_id": 4},
        {"path": "/tmp/other-output.bin"},
        {"shape": None},
    ],
)
def test_invalid_output_descriptors(change: dict) -> None:
    import tempfile

    with tempfile.TemporaryDirectory() as directory:
        lease = SharedInferenceOutput(directory=directory, request_id=3)
        try:
            result = SharedInferenceOutput.write(
                lease.to_dict(), np.ones((1, 2, 2), dtype=np.uint8)
            )
            wire_result = json.loads(json.dumps(result))
            wire_result.update(change)
            with pytest.raises(InferenceProtocolError):
                lease.read(wire_result)
        finally:
            lease.close()


def test_output_lease_uses_request_path_not_capacity(tmp_path) -> None:
    lease = SharedInferenceOutput(directory=tmp_path, request_id=4)
    try:
        result = SharedInferenceOutput.write(
            lease.to_dict(), np.ones((1, 2, 2), dtype=np.uint8)
        )
        assert lease.path.stat().st_size == 4
        assert "capacity" not in lease.to_dict()
        assert "nbytes" not in result
    finally:
        lease.close()


@pytest.mark.parametrize(
    "array",
    [
        np.array(3.5, dtype=np.float32),
        np.arange(6, dtype=np.int16).reshape(2, 3),
        np.array([[True, False]], dtype=np.bool_),
        np.empty((0,), dtype=np.float64),
    ],
)
def test_serialized_output_round_trip_supports_generic_array_shapes(
    tmp_path, array
) -> None:
    lease = SharedInferenceOutput(directory=tmp_path, request_id=5)
    try:
        completed = SharedInferenceOutput.write(lease.to_dict(), array)
        wire_output = json.loads(json.dumps(completed))
        restored = SharedInferenceOutput.from_dict(wire_output)
        result = lease.read(restored.to_dict())
        assert result.shape == array.shape
        assert result.dtype == array.dtype
        assert np.array_equal(result, array)
        assert restored.path == lease.path
        assert restored.token == lease.token
        assert restored.request_id == lease.request_id
        assert restored.shape == array.shape
        assert restored.dtype == str(array.dtype)
        assert lease.path.stat().st_size == array.nbytes
    finally:
        lease.close()


def test_output_destination_serialization_round_trip(tmp_path) -> None:
    output = SharedInferenceOutput(directory=tmp_path, request_id=6, name="masks")
    serialized = json.loads(json.dumps(output.to_dict()))
    restored = SharedInferenceOutput.from_dict(serialized)
    assert restored.to_dict() == serialized
    assert restored.shape is None
    assert restored.dtype is None
    assert restored.name == "masks"
    assert not restored.path.exists()
