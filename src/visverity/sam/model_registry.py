from __future__ import annotations

from pathlib import Path

from visverity.sam.model_spec import ArtifactSpec, LicenseSpec, ModelSpec


_LICENSES_DIR = Path(__file__).resolve().parent.parent / "licensing"

_SAM2_LICENSE = LicenseSpec(
    settings_key="licenses/accepted_sam2",
    license_path=_LICENSES_DIR / "sam_2_license.txt",
)

_SAM3_LICENSE = LicenseSpec(
    settings_key="licenses/accepted_sam3",
    license_path=_LICENSES_DIR / "sam_3_license.txt",
)

MODEL_REGISTRY: list[ModelSpec] = [
    ModelSpec(
        model_id="sam2.1_hiera_tiny",
        display_name="SAM2.1 Hiera Tiny (126 MB)",
        family="sam2",
        artifacts=(
            ArtifactSpec(
                artifact_id="encoder",
                role="encoder",
                url="https://huggingface.co/jbadger3/VisVerity/resolve/main/sam2/sam2.1_hiera_tiny.encoder.onnx",
            ),
            ArtifactSpec(
                artifact_id="decoder",
                role="decoder",
                url="https://huggingface.co/jbadger3/VisVerity/resolve/main/sam2/sam2.1_hiera_tiny.decoder.onnx",
            ),
        ),
        license=_SAM2_LICENSE,
    ),
    ModelSpec(
        model_id="sam2.1_hiera_small",
        display_name="SAM2.1 Hiera Small (155 MB)",
        family="sam2",
        artifacts=(
            ArtifactSpec(
                artifact_id="encoder",
                role="encoder",
                url="https://huggingface.co/jbadger3/VisVerity/resolve/main/sam2/sam2.1_hiera_small.encoder.onnx",
            ),
            ArtifactSpec(
                artifact_id="decoder",
                role="decoder",
                url="https://huggingface.co/jbadger3/VisVerity/resolve/main/sam2/sam2.1_hiera_small.decoder.onnx",
            ),
        ),
        license=_SAM2_LICENSE,
    ),
    ModelSpec(
        model_id="sam2.1_hiera_base_plus",
        display_name="SAM2.1 Hiera Base Plus (294 MB)",
        family="sam2",
        artifacts=(
            ArtifactSpec(
                artifact_id="encoder",
                role="encoder",
                url="https://huggingface.co/jbadger3/VisVerity/resolve/main/sam2/sam2.1_hiera_base_plus.encoder.onnx",
            ),
            ArtifactSpec(
                artifact_id="decoder",
                role="decoder",
                url="https://huggingface.co/jbadger3/VisVerity/resolve/main/sam2/sam2.1_hiera_base_plus.decoder.onnx",
            ),
        ),
        license=_SAM2_LICENSE,
    ),
    ModelSpec(
        model_id="sam2.1_hiera_large",
        display_name="SAM2.1 Hiera Large (869 MB)",
        family="sam2",
        artifacts=(
            ArtifactSpec(
                artifact_id="encoder",
                role="encoder",
                url="https://huggingface.co/jbadger3/VisVerity/resolve/main/sam2/sam2.1_hiera_large.encoder.onnx",
            ),
            ArtifactSpec(
                artifact_id="decoder",
                role="decoder",
                url="https://huggingface.co/jbadger3/VisVerity/resolve/main/sam2/sam2.1_hiera_large.decoder.onnx",
            ),
        ),
        license=_SAM2_LICENSE,
    ),
    ModelSpec(
            model_id="sam3.1",
        display_name="SAM3.1 (3.7 GB)",
        family="sam3",
        artifacts=(
            ArtifactSpec(
                artifact_id="config",
                role="config",
                url="https://huggingface.co/jbadger3/VisVerity/resolve/main/sam3/config.yaml",
            ),
            ArtifactSpec(
                artifact_id="image_encoder",
                role="encoder",
                url="https://huggingface.co/jbadger3/VisVerity/resolve/main/sam3/sam3_image_encoder_mixed.onnx",
            ),
            ArtifactSpec(
                artifact_id="image_encoder_data",
                role="data",
                url="https://huggingface.co/jbadger3/VisVerity/resolve/main/sam3/sam3_image_encoder_mixed.onnx.data",
                companion_for="image_encoder",
            ),
            ArtifactSpec(
                artifact_id="text_encoder",
                role="encoder",
                url="https://huggingface.co/jbadger3/VisVerity/resolve/main/sam3/sam3_text_encoder_mixed.onnx",
            ),
            ArtifactSpec(
                artifact_id="text_encoder_data",
                role="data",
                url="https://huggingface.co/jbadger3/VisVerity/resolve/main/sam3/sam3_text_encoder_mixed.onnx.data",
                companion_for="text_encoder",
            ),
            ArtifactSpec(
                artifact_id="decoder",
                role="decoder",
                url="https://huggingface.co/jbadger3/VisVerity/resolve/main/sam3/sam3_decoder_mixed.onnx",
            ),
            ArtifactSpec(
                artifact_id="decoder_data",
                role="data",
                url="https://huggingface.co/jbadger3/VisVerity/resolve/main/sam3/sam3_decoder_mixed.onnx.data",
                companion_for="decoder",
            ),
        ),
        license=_SAM3_LICENSE,
    ),
]

