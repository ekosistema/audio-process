"""
Custom exceptions for the audio-process library.
"""


class AudioProcessError(Exception):
    """Base exception for all audio processing errors."""


class InvalidParameterError(AudioProcessError, ValueError):
    """Raised when an operation receives an invalid parameter value."""


class FFmpegNotFoundError(AudioProcessError):
    """Raised when FFmpeg (or ffprobe) is required but not found on PATH."""


class UnsupportedFormatError(AudioProcessError):
    """Raised when a file extension is not a supported audio format."""
