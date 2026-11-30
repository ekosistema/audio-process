"""
Signal-processing helpers that run through FFmpeg filters.

They share the safety rules of the backends: every call has a timeout and PCM is piped in and
out, so nothing is written to disk. They need FFmpeg regardless of the selected backend.
"""

from __future__ import annotations

import re

from pydub import AudioSegment

from .backends import _PCM_FORMATS, _run, _stderr_tail
from .exceptions import AudioProcessError

#: ebur128 needs at least one 400 ms block to compute an integrated loudness.
MIN_LOUDNESS_SECONDS = 0.4


def _pcm_input(audio: AudioSegment) -> list[str]:
    return [
        "-f",
        _PCM_FORMATS[audio.sample_width],
        "-ar",
        str(audio.frame_rate),
        "-ac",
        str(audio.channels),
        "-i",
        "pipe:0",
    ]


def run_filter(audio: AudioSegment, filter_chain: str) -> AudioSegment:
    """Return ``audio`` passed through an FFmpeg ``-af`` filter chain (same format as input)."""
    fmt = _PCM_FORMATS[audio.sample_width]
    proc = _run(
        [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            *_pcm_input(audio),
            "-af",
            filter_chain,
            "-f",
            fmt,
            "-acodec",
            f"pcm_{fmt}",
            "-ar",
            str(audio.frame_rate),
            "-ac",
            str(audio.channels),
            "pipe:1",
        ],
        input_bytes=audio.raw_data,
    )
    if proc.returncode != 0 or not proc.stdout:
        raise AudioProcessError(f"ffmpeg filter failed: {_stderr_tail(proc)}")
    return AudioSegment(
        data=proc.stdout,
        sample_width=audio.sample_width,
        frame_rate=audio.frame_rate,
        channels=audio.channels,
    )


def _analyse(audio: AudioSegment, filter_chain: str) -> str:
    """Run an analysis filter and return FFmpeg's log (its report is written to stderr)."""
    proc = _run(
        [
            "ffmpeg",
            "-nostdin",
            "-hide_banner",
            "-nostats",
            "-v",
            "info",
            *_pcm_input(audio),
            "-af",
            filter_chain,
            "-f",
            "null",
            "-",
        ],
        input_bytes=audio.raw_data,
    )
    if proc.returncode != 0:
        raise AudioProcessError(f"ffmpeg analysis failed: {_stderr_tail(proc)}")
    return proc.stderr.decode(errors="replace")


def measure_loudness(audio: AudioSegment) -> float:
    """Integrated loudness in LUFS (EBU R128).

    Raises:
        AudioProcessError: If the audio is silent or shorter than 0.4 s.
    """
    if len(audio) / 1000 < MIN_LOUDNESS_SECONDS:
        raise AudioProcessError("Audio is too short to measure loudness (needs 0.4 s).")
    log = _analyse(audio, "ebur128=peak=true")
    found = re.findall(r"\bI:\s+(-?\d+(?:\.\d+)?|-inf)\s+LUFS", log)
    # Digital silence is reported as -inf or as the -70 LUFS gating floor.
    if not found or found[-1] == "-inf" or float(found[-1]) <= -70.0:
        raise AudioProcessError("Audio is silent; loudness cannot be measured.")
    return float(found[-1])


def detect_silences(
    audio: AudioSegment, threshold_db: float, min_silence: float
) -> list[tuple[float, float]]:
    """Return ``(start, end)`` seconds of every silence longer than ``min_silence``."""
    log = _analyse(audio, f"silencedetect=noise={threshold_db}dB:d={min_silence}")
    total = len(audio) / 1000
    starts = [float(x) for x in re.findall(r"silence_start:\s*(-?\d+(?:\.\d+)?)", log)]
    ends = [float(x) for x in re.findall(r"silence_end:\s*(-?\d+(?:\.\d+)?)", log)]
    spans = []
    for i, start in enumerate(starts):
        end = ends[i] if i < len(ends) else total  # a silence can run to the end of the file
        spans.append((max(0.0, start), min(total, end)))
    return spans


def atempo_chain(factor: float) -> str:
    """FFmpeg ``atempo`` only accepts 0.5-2 per filter, so chain several for larger changes."""
    parts = []
    remaining = factor
    while remaining > 2.0:
        parts.append("atempo=2.0")
        remaining /= 2.0
    while remaining < 0.5:
        parts.append("atempo=0.5")
        remaining /= 0.5
    parts.append(f"atempo={remaining:.6f}")
    return ",".join(parts)


def fit_length(audio: AudioSegment, target_ms: int) -> AudioSegment:
    """Crop or pad with silence so FFmpeg's rounding does not change the duration."""
    if len(audio) > target_ms:
        return audio[:target_ms]
    if len(audio) < target_ms:
        return audio + AudioSegment.silent(target_ms - len(audio), frame_rate=audio.frame_rate)
    return audio
