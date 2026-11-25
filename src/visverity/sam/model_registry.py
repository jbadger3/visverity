from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from visverity.inference.adapter import ONNXRUNTIME_ADAPTER_ID
from visverity.inference.inference_model_spec import (
    ArtifactBundleSpec,
    ArtifactFileSpec,
    ArtifactSourceSpec,
    LicenseInfo,
    ModelCatalogEntry,
    ModelVariantSpec,
)
from visverity.inference.backend_ids import ONNX_BACKEND_ID


@dataclass(frozen=True, slots=True)
class SamLicensePolicy:
    settings_key: str
    license_path: Path


SAM2_1 = "sam2.1"
SAM2_1_ARCHITECTURE = "sam2"
SAM2_1_TINY = "tiny"
SAM2_1_SMALL = "small"
SAM2_1_BASE_PLUS = "base-plus"
SAM2_1_LARGE = "large"
SAM3_0 = "sam3.0"
SAM3_0_DEFAULT = "default"


_LICENSES_DIR = Path(__file__).resolve().parent.parent / "licensing"
_HUGGING_FACE_BASE = "https://huggingface.co/jbadger3/VisVerity/resolve/main"
SAM_TASK_ID = "promptable.image.instance_segmentation"

SAM_LICENSE_POLICIES = {
    "sam2": SamLicensePolicy(
        settings_key="licenses/accepted_sam2",
        license_path=_LICENSES_DIR / "sam_2_license.txt",
    ),
    "sam3": SamLicensePolicy(
        settings_key="licenses/accepted_sam3",
        license_path=_LICENSES_DIR / "sam_3_license.txt",
    ),
}


def _https_bundle(
    bundle_id: str,
    source_path: str,
    files: tuple[ArtifactFileSpec, ...],
) -> ArtifactBundleSpec:
    return ArtifactBundleSpec(
        bundle_id=bundle_id,
        source=ArtifactSourceSpec(
            source_type="https",
            location=f"{_HUGGING_FACE_BASE}/{source_path}/",
        ),
        files=files,
    )


MODEL_REGISTRY: tuple[ModelCatalogEntry, ...] = (
    ModelCatalogEntry(
        model_id=SAM2_1,
        display_name="SAM2.1",
        architecture_id=SAM2_1_ARCHITECTURE,
        task_ids=(SAM_TASK_ID,),
        variants=(
            ModelVariantSpec(
                variant_id=SAM2_1_TINY,
                display_name="SAM2.1 Hiera Tiny (126 MB)",
                backend_id=ONNX_BACKEND_ID,
                estimated_download_bytes=126_000_000,
                adapter_id=ONNXRUNTIME_ADAPTER_ID,
                artifact_bundle=_https_bundle(
                    f"{SAM2_1}-{SAM2_1_TINY}-onnx",
                    "sam2",
                    (
                        ArtifactFileSpec(
                            artifact_id="encoder",
                            role="encoder",
                            filename="sam2.1_hiera_tiny.encoder.onnx",
                        ),
                        ArtifactFileSpec(
                            artifact_id="decoder",
                            role="decoder",
                            filename="sam2.1_hiera_tiny.decoder.onnx",
                        ),
                    ),
                ),
            ),
            ModelVariantSpec(
                variant_id=SAM2_1_SMALL,
                display_name="SAM2.1 Hiera Small (155 MB)",
                backend_id=ONNX_BACKEND_ID,
                estimated_download_bytes=155_000_000,
                adapter_id=ONNXRUNTIME_ADAPTER_ID,
                artifact_bundle=_https_bundle(
                    f"{SAM2_1}-{SAM2_1_SMALL}-onnx",
                    "sam2",
                    (
                        ArtifactFileSpec(
                            artifact_id="encoder",
                            role="encoder",
                            filename="sam2.1_hiera_small.encoder.onnx",
                        ),
                        ArtifactFileSpec(
                            artifact_id="decoder",
                            role="decoder",
                            filename="sam2.1_hiera_small.decoder.onnx",
                        ),
                    ),
                ),
            ),
            ModelVariantSpec(
                variant_id=SAM2_1_BASE_PLUS,
                display_name="SAM2.1 Hiera Base Plus (294 MB)",
                backend_id=ONNX_BACKEND_ID,
                estimated_download_bytes=294_000_000,
                adapter_id=ONNXRUNTIME_ADAPTER_ID,
                artifact_bundle=_https_bundle(
                    f"{SAM2_1}-{SAM2_1_BASE_PLUS}-onnx",
                    "sam2",
                    (
                        ArtifactFileSpec(
                            artifact_id="encoder",
                            role="encoder",
                            filename="sam2.1_hiera_base_plus.encoder.onnx",
                        ),
                        ArtifactFileSpec(
                            artifact_id="decoder",
                            role="decoder",
                            filename="sam2.1_hiera_base_plus.decoder.onnx",
                        ),
                    ),
                ),
            ),
            ModelVariantSpec(
                variant_id=SAM2_1_LARGE,
                display_name="SAM2.1 Hiera Large (869 MB)",
                backend_id=ONNX_BACKEND_ID,
                estimated_download_bytes=869_000_000,
                adapter_id=ONNXRUNTIME_ADAPTER_ID,
                artifact_bundle=_https_bundle(
                    f"{SAM2_1}-{SAM2_1_LARGE}-onnx",
                    "sam2",
                    (
                        ArtifactFileSpec(
                            artifact_id="encoder",
                            role="encoder",
                            filename="sam2.1_hiera_large.encoder.onnx",
                        ),
                        ArtifactFileSpec(
                            artifact_id="decoder",
                            role="decoder",
                            filename="sam2.1_hiera_large.decoder.onnx",
                        ),
                    ),
                ),
            ),
        ),
        license_info=LicenseInfo(license_id="sam2"),
    ),
    ModelCatalogEntry(
        model_id=SAM3_0,
        display_name="SAM3.0",
        architecture_id="sam3",
        task_ids=(SAM_TASK_ID,),
        variants=(
            ModelVariantSpec(
                variant_id=SAM3_0_DEFAULT,
                display_name="SAM3.0 (1.8 GB)",
                backend_id=ONNX_BACKEND_ID,
                estimated_download_bytes=1_800_000_000,
                adapter_id=ONNXRUNTIME_ADAPTER_ID,
                artifact_bundle=_https_bundle(
                    f"{SAM3_0}-{SAM3_0_DEFAULT}-onnx",
                    "sam3",
                    (
                        ArtifactFileSpec(
                            artifact_id="image_encoder",
                            role="encoder",
                            filename="sam3_image_encoder_mixed.onnx",
                        ),
                        ArtifactFileSpec(
                            artifact_id="image_encoder_data",
                            role="data",
                            filename="sam3_image_encoder_mixed.onnx.data",
                            required=False,
                            companion_for="image_encoder",
                        ),
                        ArtifactFileSpec(
                            artifact_id="text_encoder",
                            role="encoder",
                            filename="sam3_text_encoder_mixed.onnx",
                        ),
                        ArtifactFileSpec(
                            artifact_id="text_encoder_data",
                            role="data",
                            filename="sam3_text_encoder_mixed.onnx.data",
                            required=False,
                            companion_for="text_encoder",
                        ),
                        ArtifactFileSpec(
                            artifact_id="decoder",
                            role="decoder",
                            filename="sam3_decoder_mixed.onnx",
                        ),
                        ArtifactFileSpec(
                            artifact_id="decoder_data",
                            role="data",
                            filename="sam3_decoder_mixed.onnx.data",
                            required=False,
                            companion_for="decoder",
                        ),
                    ),
                ),
            ),
        ),
        license_info=LicenseInfo(license_id="sam3"),
    ),
)
