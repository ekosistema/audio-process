"""
Audio Process Tool
------------------
Utility functions for audio processing.

Author: CeleroLab
License: MIT
"""

import os
import shutil
import subprocess

from .exceptions import AudioProcessError, FFmpegNotFoundError

SUPPORTED_EXTENSIONS = (".mp3", ".wav", ".ogg", ".flac", ".m4a", ".aiff", ".aif", ".opus")

#: File extension -> FFmpeg container name, where they differ.
FORMAT_ALIASES = {"m4a": "ipod", "aif": "aiff"}


def ensure_ffmpeg() -> None:
    """Raise FFmpegNotFoundError if ffmpeg is not available on PATH."""
    if shutil.which("ffmpeg") is None:
        raise FFmpegNotFoundError(
            "FFmpeg was not found on PATH. Install it from https://ffmpeg.org/ "
            "and make sure the 'bin' folder is on your PATH."
        )


def get_audio_duration(file_path: str | os.PathLike[str]) -> float:
    """Return the duration of an audio file in seconds, using ffprobe."""
    if shutil.which("ffprobe") is None:
        raise FFmpegNotFoundError("ffprobe was not found on PATH (it ships with FFmpeg).")

    cmd = [
        "ffprobe",
        "-v",
        "error",
        "-show_entries",
        "format=duration",
        "-of",
        "default=noprint_wrappers=1:nokey=1",
        str(file_path),
    ]
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=30, check=False)
    except subprocess.TimeoutExpired as e:
        raise AudioProcessError(f"ffprobe timed out reading {file_path}") from e

    if result.returncode != 0:
        raise AudioProcessError(f"ffprobe failed for {file_path}: {result.stderr.strip()}")
    try:
        return float(result.stdout.strip())
    except ValueError as e:
        raise AudioProcessError(f"Could not read duration of {file_path}") from e
