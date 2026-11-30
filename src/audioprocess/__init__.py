"""
Audio Process Tool
------------------
A modular Python package for audio processing.

Author: CeleroLab
License: MIT
"""

__author__ = "CeleroLab"
__license__ = "MIT"

from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as _version

from .analysis import FileReport, inspect_file, inspect_folder
from .combine import concat_folder, split_folder
from .exceptions import (
    AudioProcessError,
    FFmpegNotFoundError,
    InvalidParameterError,
    UnsupportedFormatError,
)
from .pipeline import parse_pipeline
from .processing import (
    BatchResult,
    add_silence,
    auto_fade,
    auto_loop,
    process_folder,
    shuffle_audio,
)
from .track import AudioTrack
from .utils import get_audio_duration
from .watch import watch_folder

try:
    __version__ = _version("audioprocess")
except PackageNotFoundError:  # running from a source checkout without install
    __version__ = "0.0.0+unknown"

__all__ = [
    "AudioProcessError",
    "AudioTrack",
    "BatchResult",
    "FileReport",
    "FFmpegNotFoundError",
    "InvalidParameterError",
    "UnsupportedFormatError",
    "add_silence",
    "concat_folder",
    "auto_fade",
    "auto_loop",
    "get_audio_duration",
    "inspect_file",
    "inspect_folder",
    "parse_pipeline",
    "process_folder",
    "shuffle_audio",
    "split_folder",
    "watch_folder",
]
