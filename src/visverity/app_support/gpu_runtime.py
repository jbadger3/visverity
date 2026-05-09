
import re
import subprocess


def detect_linux_cuda_major_version() -> int | None:
    def _run(command: list[str]) -> str | None:
        try:
            completed = subprocess.run(
                command,
                capture_output=True,
                text=True,
                check=False,
                timeout=8,
            )
        except (FileNotFoundError, OSError, subprocess.TimeoutExpired):
            return None
        if completed.returncode != 0:
            return None
        text = (completed.stdout or "").strip()
        return text or None

    def _parse_major(text: str, pattern: str) -> int | None:
        match = re.search(pattern, text, flags=re.IGNORECASE)
        if match is None:
            return None
        try:
            major = int(match.group(1))
        except (TypeError, ValueError):
            return None
        return major if major > 0 else None

    # nvidia-smi output contains "CUDA Version: X.Y" in its header.
    nvidia_smi_output = _run(["nvidia-smi"])
    if nvidia_smi_output:
        major = _parse_major(nvidia_smi_output, r"CUDA\s+Version\s*:\s*(\d+)\.\d+")
        if major is not None:
            return major

    # nvcc --version contains "release X.Y" in its output.
    nvcc_output = _run(["nvcc", "--version"])
    if nvcc_output:
        major = _parse_major(nvcc_output, r"release\s+(\d+)\.\d+")
        if major is not None:
            return major

    return None