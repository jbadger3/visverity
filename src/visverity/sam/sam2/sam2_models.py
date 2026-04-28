# data from https://github.com/facebookresearch/sam2
SAM2_MODELS = {
    "sam2.1_hiera_tiny": {
        "display_name": "SAM2.1 Hiera Tiny (149 MB)",
        "config": "configs/sam2.1/sam2.1_hiera_t.yaml",
        "onnx_url": "https://dl.fbaipublicfiles.com/segment_anything_2/092824/sam2.1_hiera_tiny.pt"
    },
    "sam2.1_hiera_small": {
        "display_name": "SAM2.1 Hiera Small (176 MB)",
        "config": "configs/sam2.1/sam2.1_hiera_s.yaml",
        "onnx_url": "https://dl.fbaipublicfiles.com/segment_anything_2/092824/sam2.1_hiera_small.pt",
    },
    "sam2.1_hiera_base_plus": {
        "display_name": "SAM2.1 Hiera Base Plus (309 MB)",
        "config": "configs/sam2.1/sam2.1_hiera_b+.yaml",
        "onnx_url": "https://dl.fbaipublicfiles.com/segment_anything_2/092824/sam2.1_hiera_base_plus.pt"
    },
    "sam2.1_hiera_large": {
        "display_name": "SAM2.1 Hiera Large (856 MB)",
        "config": "configs/sam2.1/sam2.1_hiera_l.yaml",
        "onnx_url": "https://dl.fbaipublicfiles.com/segment_anything_2/092824/sam2.1_hiera_large.pt"
    },
}