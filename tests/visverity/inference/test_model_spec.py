from __future__ import annotations

import pytest

from visverity.inference.inference_model_spec import (
    ArtifactBundleSpec,
    ArtifactFileSpec,
    ArtifactSourceSpec,
    LicenseInfo,
    ModelCatalogEntry,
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
