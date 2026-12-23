from __future__ import annotations

import json
from typing import Any, cast

import pytest

from visverity.inference.inference_model_spec import (
    ArtifactBundleSpec,
    ArtifactFileSpec,
    ArtifactSourceSpec,
    LicenseInfo,
    ModelCatalogEntry,
    ModelInputSpec,
    ModelVariantSpec,
)


def _bundle() -> ArtifactBundleSpec:
    return ArtifactBundleSpec(
        bundle_id="tiny-onnx",
        source=ArtifactSourceSpec(
            source_type="https",
            location="https://example.test/models/tiny",
        ),
        files=(ArtifactFileSpec(artifact_id="encoder", role="encoder"),),
    )


def test_model_input_spec_defaults_to_imagenet_preprocessing() -> None:
    spec = ModelInputSpec()

    assert (spec.height, spec.width, spec.batch_size) == (224, 224, 1)
    assert (spec.layout, spec.color_order, spec.dtype) == ("nchw", "rgb", "float32")
    assert (spec.resize, spec.interpolation) == ("stretch", "bilinear")
    assert spec.crop_pct == 0.875
    assert 1.0 / spec.crop_pct == pytest.approx(256.0 / 224.0)
    assert spec.pad_after_normalize is False
    assert spec.mean == (0.485, 0.456, 0.406)
    assert spec.std == (0.229, 0.224, 0.225)


def test_model_input_spec_accepts_custom_uint8_input() -> None:
    spec = ModelInputSpec(
        height=640,
        width=640,
        layout="nhwc",
        color_order="bgr",
        dtype="uint8",
        resize="letterbox",
        pad_value=(114, 114, 114),
        mean=None,
        std=None,
    )

    assert (spec.height, spec.width) == (640, 640)
    assert spec.resize == "letterbox"
    assert spec.pad_value == (114, 114, 114)
    assert spec.pad_after_normalize is False


def test_model_input_post_normalization_letterbox_round_trip() -> None:
    spec = ModelInputSpec(
        resize="letterbox",
        pad_position="bottom_right",
        pad_after_normalize=True,
        pad_value=(-0.5, 0.0, 0.5),
    )
    assert spec.pad_after_normalize
    assert ModelInputSpec.from_dict(json.loads(json.dumps(spec.to_dict()))) == spec


def test_center_crop_spec_round_trip() -> None:
    spec = ModelInputSpec(resize="center_crop", crop_pct=0.8)
    assert ModelInputSpec.from_dict(json.loads(json.dumps(spec.to_dict()))) == spec


def test_model_input_unit_padding_after_conversion_without_zscore() -> None:
    spec = ModelInputSpec(
        resize="letterbox",
        mean=None,
        std=None,
        pad_after_normalize=True,
        pad_value=(0.5, 0.5, 0.5),
    )
    assert spec.pad_after_normalize


def test_minimal_input_specs_are_restored() -> None:
    assert ModelInputSpec.from_dict({}) == ModelInputSpec()


@pytest.mark.parametrize(
    "settings, message",
    [
        ({"resize": "direct"}, "resize"),
        ({"crop_pct": True}, "crop_pct"),
        ({"crop_pct": 0.0}, "crop_pct"),
        ({"crop_pct": -0.1}, "crop_pct"),
        ({"crop_pct": 1.1}, "crop_pct"),
        ({"crop_pct": float("nan")}, "crop_pct"),
        ({"crop_pct": float("inf")}, "crop_pct"),
        ({"pad_after_normalize": 1}, "pad_after_normalize"),
        ({"pad_after_normalize": True}, "letterbox"),
        (
            {
                "dtype": "uint8",
                "mean": None,
                "std": None,
                "resize": "letterbox",
                "pad_after_normalize": True,
            },
            "uint8",
        ),
        (
            {
                "resize": "letterbox",
                "pad_after_normalize": True,
                "mean": None,
                "std": None,
                "pad_value": (1.1, 0, 0),
            },
            "pad_value",
        ),
        ({"pad_value": (True, 0, 0)}, "pad_value"),
        ({"mean": (True, 0.0, 0.0)}, "mean"),
        ({"std": (1.0, True, 1.0)}, "std"),
        (
            {"dtype": "uint8", "mean": None, "std": None, "pad_value": (0.5, 0, 0)},
            "uint8 pad_value",
        ),
    ],
)
def test_model_input_rejects_invalid_preprocessing_combinations(
    settings, message
) -> None:
    with pytest.raises(ValueError, match=message):
        ModelInputSpec(**settings)


@pytest.mark.parametrize(
    ("method", "mean", "std"),
    [
        ("with_imagenet_normalization", (0.485, 0.456, 0.406), (0.229, 0.224, 0.225)),
        ("with_inception_normalization", (0.5, 0.5, 0.5), (0.5, 0.5, 0.5)),
        (
            "with_clip_normalization",
            (0.48145466, 0.4578275, 0.40821073),
            (0.26862954, 0.26130258, 0.27577711),
        ),
        ("with_zero_one_scaling", (0.0, 0.0, 0.0), (1.0, 1.0, 1.0)),
        ("with_raw_pixel_scaling", (0.0, 0.0, 0.0), (1.0 / 255.0,) * 3),
    ],
)
@pytest.mark.parametrize("color_order", ["rgb", "bgr"])
def test_model_input_normalization_presets(method, mean, std, color_order) -> None:
    original = ModelInputSpec(
        height=640,
        width=480,
        color_order=color_order,
    )

    spec = getattr(original, method)()

    assert spec is not original
    assert (spec.height, spec.width, spec.color_order) == (640, 480, color_order)
    assert original.mean == (0.485, 0.456, 0.406)
    assert spec.mean == (mean if color_order == "rgb" else mean[::-1])
    assert spec.std == (std if color_order == "rgb" else std[::-1])


def test_model_input_normalization_preset_rejects_uint8() -> None:
    spec = ModelInputSpec(dtype="uint8", mean=None, std=None)

    with pytest.raises(ValueError, match="uint8"):
        spec.with_inception_normalization()


@pytest.mark.parametrize(
    ("settings", "message"),
    [
        ({"height": 0}, "height"),
        ({"layout": "hwc"}, "layout"),
        ({"pad_value": (256, 0, 0)}, "pad_value"),
        ({"mean": (float("nan"), 0.0, 0.0)}, "mean"),
        ({"mean": None}, "mean and std"),
        ({"std": (1.0, 0.0, 1.0)}, "std"),
        ({"dtype": "uint8"}, "uint8"),
    ],
)
def test_model_input_spec_rejects_invalid_settings(
    settings: dict, message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        ModelInputSpec(**settings)


def test_raw_pixel_preset_preserves_uint8_without_normalization() -> None:
    spec = ModelInputSpec(dtype="uint8", mean=None, std=None).with_raw_pixel_scaling()
    assert spec.mean is None and spec.std is None


@pytest.mark.parametrize(
    "method, expected",
    [
        ("with_zero_one_scaling", (0.0, 1.0)),
        ("with_inception_normalization", (-1.0, 1.0)),
        ("with_raw_pixel_scaling", (0.0, 255.0)),
    ],
)
def test_normalization_presets_produce_expected_pixel_range(method, expected) -> None:
    spec = getattr(ModelInputSpec(), method)()
    assert spec.mean is not None and spec.std is not None
    assert tuple(
        (pixel / 255.0 - spec.mean[0]) / spec.std[0] for pixel in (0, 255)
    ) == pytest.approx(expected)


def test_model_spec_keeps_model_variant_and_backend_identity_separate() -> None:
    model = ModelCatalogEntry(
        model_id="sam2.1",
        display_name="SAM 2.1",
        architecture_id="sam2",
        task_ids=("promptable.image.instance_segmentation",),
        variants=(
            ModelVariantSpec(
                variant_id="tiny",
                artifact_bundle=_bundle(),
                backend_id="onnx",
                adapter_id="onnxruntime",
            ),
        ),
        license_info=LicenseInfo(license_id="sam2"),
    )

    assert model.model_id == "sam2.1"
    assert model.variants[0].variant_id == "tiny"
    assert model.variants[0].backend_id == "onnx"
    assert model.variants[0].adapter_id == "onnxruntime"


def test_model_catalog_entry_round_trips_complete_manifest_through_json() -> None:
    bundle = ArtifactBundleSpec(
        "bundle",
        ArtifactSourceSpec("huggingface", "example/model", "revision", ("*.pt2",)),
        (
            ArtifactFileSpec(
                "model", "model", "model.pt2", checksum="sha256:example", size_bytes=42
            ),
            ArtifactFileSpec(
                "extra", "data", "extra.bin", required=False, companion_for="model"
            ),
        ),
    )
    model = ModelCatalogEntry(
        model_id="cars",
        display_name="Cars YOLOv2",
        architecture_id="yolov2",
        task_ids=("object_detection",),
        description="Trained on cars",
        license_info=LicenseInfo(
            "example", "Example License", "https://example.test/license"
        ),
        variants=(
            ModelVariantSpec(
                "default",
                bundle,
                "onnx",
                "onnxruntime",
                display_name="Default",
                runtime_profile_id="cpu",
                estimated_download_bytes=42,
                input_spec=ModelInputSpec(
                    height=640, width=640
                ).with_zero_one_scaling(),
            ),
            ModelVariantSpec("other", _bundle(), "onnx", "onnxruntime"),
        ),
    )

    manifest = json.loads(json.dumps(model.to_dict()))

    assert manifest["schema_version"] == 4
    assert manifest["variants"][1]["input_spec"] is None
    assert ModelCatalogEntry.from_dict(manifest) == model


@pytest.mark.parametrize("version", [None, 0, 3, 5, True, "1"])
def test_model_catalog_rejects_unsupported_manifest_versions(version) -> None:
    with pytest.raises(ValueError, match="schema_version"):
        ModelCatalogEntry.from_dict({"schema_version": version})


def test_model_variant_accepts_missing_optional_input_spec() -> None:
    variant = ModelVariantSpec("tiny", _bundle(), "onnx", "onnxruntime")
    data = variant.to_dict()
    del data["input_spec"]
    assert ModelVariantSpec.from_dict(data) == variant


def test_model_variant_rejects_invalid_input_spec() -> None:
    with pytest.raises(ValueError, match="input_spec"):
        ModelVariantSpec(
            "tiny", _bundle(), "onnx", "onnxruntime", input_spec=cast(Any, {})
        )


def test_manifest_rejects_invalid_nested_specifications() -> None:
    variant = ModelVariantSpec("tiny", _bundle(), "onnx", "onnxruntime")
    model = ModelCatalogEntry("model", "Model", "sam2", ("task",), (variant,))
    data = cast(Any, model.to_dict())
    data["variants"][0]["artifact_bundle"]["files"][0]["required"] = "false"
    with pytest.raises(ValueError, match="required"):
        ModelCatalogEntry.from_dict(data)


def test_model_variant_rejects_empty_adapter_id() -> None:
    with pytest.raises(ValueError, match="adapter_id"):
        ModelVariantSpec("tiny", _bundle(), "onnx", " ")


def test_artifact_bundle_rejects_unknown_companion_reference() -> None:
    with pytest.raises(ValueError, match="unknown companion"):
        ArtifactBundleSpec(
            bundle_id="invalid",
            source=ArtifactSourceSpec(
                source_type="https", location="https://example.test"
            ),
            files=(
                ArtifactFileSpec(
                    artifact_id="weights-data",
                    role="data",
                    companion_for="weights",
                ),
            ),
        )


def test_model_spec_rejects_duplicate_variant_backend_identity() -> None:
    with pytest.raises(ValueError, match="variant and backend IDs"):
        ModelCatalogEntry(
            model_id="sam2.1",
            display_name="SAM 2.1",
            architecture_id="sam2",
            task_ids=("promptable.image.instance_segmentation",),
            variants=(
                ModelVariantSpec("tiny", _bundle(), "onnx", "onnxruntime"),
                ModelVariantSpec("tiny", _bundle(), "onnx", "other-adapter"),
            ),
        )
