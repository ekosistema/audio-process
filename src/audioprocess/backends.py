"""
Audio I/O backends.

The editing operations work on a pydub ``AudioSegment``; a *backend* decides how audio gets
into and out of one:

``FFmpegBackend`` (default)
    Calls ``ffmpeg``/``ffprobe`` directly, with a wall-clock **timeout** on every call and a
    cap on how much audio is decoded (protection against decoder hangs and "audio bombs").
    WAV files are read and written natively by pydub (no subprocess, bounded by
    ``limits.MAX_INPUT_BYTES``).

``PydubBackend``
    The previous behaviour (pydub drives ffmpeg itself, no timeout). Select it with
    ``AUDIOPROCESS_BACKEND=pydub`` or ``set_backend("pydub")`` if you hit a compatibility issue.
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from typing import Any, Protocol

from pydub import AudioSegment
from pydub.utils import mediainfo

from . import limits
from .exceptions import AudioProcessError, FFmpegNotFoundError

#: pydub sample width in bytes -> FFmpeg raw PCM format name.
_PCM_FORMATS = {1: "u8", 2: "s16le", 3: "s24le", 4: "s32le"}


class Backend(Protocol):
    """Minimal interface an audio I/O backend must provide."""

    def decode(self, path: Path) -> AudioSegment: ...

    def encode(
        self,
        audio: AudioSegment,
        path: Path,
        fmt: str,
        bitrate: str | None = None,
        tags: dict[str, str] | None = None,
    ) -> None: ...

    def read_tags(self, path: Path) -> dict[str, str]: ...


def _run(cmd: list[str], *, input_bytes: bytes | None = None) -> subprocess.CompletedProcess[bytes]:
    """Run an external tool with the global timeout and friendly errors."""
    try:
        return subprocess.run(
            cmd,
            input=input_bytes,
            capture_output=True,
            timeout=limits.FFMPEG_TIMEOUT_SECONDS,
            check=False,
        )
    except FileNotFoundError as e:
        raise FFmpegNotFoundError(
            f"'{cmd[0]}' was not found on PATH. Install FFmpeg from https://ffmpeg.org/."
        ) from e
    except subprocess.TimeoutExpired as e:
        raise AudioProcessError(
            f"{cmd[0]} timed out after {limits.FFMPEG_TIMEOUT_SECONDS}s "
            "(see audioprocess.limits.FFMPEG_TIMEOUT_SECONDS)."
        ) from e


def _stderr_tail(proc: subprocess.CompletedProcess[bytes]) -> str:
    lines = proc.stderr.decode(errors="replace").strip().splitlines()
    return lines[-1] if lines else "unknown error"


def probe(path: Path) -> dict[str, Any]:
    """Return ffprobe's JSON (``streams`` and ``format``) for ``path``."""
    proc = _run(
        [
            "ffprobe",
            "-v",
            "error",
            "-print_format",
            "json",
            "-show_streams",
            "-show_format",
            str(path.resolve()),
        ]
    )
    if proc.returncode != 0:
        raise AudioProcessError(f"ffprobe failed for {path.name}: {_stderr_tail(proc)}")
    try:
        data: dict[str, Any] = json.loads(proc.stdout or b"{}")
    except ValueError as e:
        raise AudioProcessError(f"ffprobe returned unreadable output for {path.name}") from e
    return data


def _collect_tags(info: dict[str, Any]) -> dict[str, str]:
    tags: dict[str, Any] = {}
    tags.update(info.get("format", {}).get("tags", {}) or {})
    for stream in info.get("streams", []):
        tags.update(stream.get("tags", {}) or {})
    # 'encoder' describes the old file's encoder, not its content: never copy it over.
    return {k.lower(): str(v) for k, v in tags.items() if k.lower() != "encoder"}


class PydubBackend:
    """Legacy backend: pydub drives ffmpeg (no timeout)."""

    def decode(self, path: Path) -> AudioSegment:
        return AudioSegment.from_file(str(path))

    def encode(
        self,
        audio: AudioSegment,
        path: Path,
        fmt: str,
        bitrate: str | None = None,
        tags: dict[str, str] | None = None,
    ) -> None:
        # Pass an open file object so *we* own (and always close) the handle;
        # on Windows a handle left open by a failed export blocks cleanup.
        with open(path, "wb") as fh:
            audio.export(fh, format=fmt, bitrate=bitrate, tags=tags)

    def read_tags(self, path: Path) -> dict[str, str]:
        try:
            info = mediainfo(str(path))
        except Exception:
            return {}
        raw = info.get("TAG")
        found: dict[str, Any] = dict(raw) if isinstance(raw, dict) else {}
        found.update({k[4:]: v for k, v in info.items() if k.startswith("TAG:")})
        return {k.lower(): str(v) for k, v in found.items() if k.lower() != "encoder"}


class FFmpegBackend(PydubBackend):
    """Default backend: direct ffmpeg calls with timeout and decode caps."""

    def decode(self, path: Path) -> AudioSegment:
        if path.suffix.lower() == ".wav":
            return super().decode(path)

        info = probe(path)
        audio_streams = [s for s in info.get("streams", []) if s.get("codec_type") == "audio"]
        if not audio_streams:
            raise AudioProcessError(f"No audio stream found in {path.name}")
        stream = audio_streams[0]
        try:
            rate = int(stream["sample_rate"])
            channels = int(stream["channels"])
        except (KeyError, ValueError) as e:
            raise AudioProcessError(f"Could not read audio parameters of {path.name}") from e

        bits = int(stream.get("bits_per_raw_sample") or stream.get("bits_per_sample") or 16)
        width = 2 if bits <= 16 else 4
        fmt = _PCM_FORMATS[width]

        # -t caps how much is decoded, so memory stays bounded whatever the file claims.
        proc = _run(
            [
                "ffmpeg",
                "-nostdin",
                "-v",
                "error",
                "-i",
                str(path.resolve()),
                "-map",
                "0:a:0",
                "-vn",
                "-t",
                str(limits.MAX_INPUT_SECONDS + 1),
                "-f",
                fmt,
                "-acodec",
                f"pcm_{fmt}",
                "-ac",
                str(channels),
                "-ar",
                str(rate),
                "pipe:1",
            ]
        )
        if proc.returncode != 0 or not proc.stdout:
            raise AudioProcessError(f"ffmpeg could not decode {path.name}: {_stderr_tail(proc)}")

        audio = AudioSegment(
            data=proc.stdout, sample_width=width, frame_rate=rate, channels=channels
        )
        if len(audio) / 1000 > limits.MAX_INPUT_SECONDS:
            raise AudioProcessError(
                f"{path.name} is longer than {limits.MAX_INPUT_SECONDS}s "
                "(see audioprocess.limits.MAX_INPUT_SECONDS)."
            )
        return audio

    def encode(
        self,
        audio: AudioSegment,
        path: Path,
        fmt: str,
        bitrate: str | None = None,
        tags: dict[str, str] | None = None,
    ) -> None:
        if fmt == "wav":
            return super().encode(audio, path, fmt, bitrate, tags)

        cmd = [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-y",
            "-f",
            _PCM_FORMATS[audio.sample_width],
            "-ar",
            str(audio.frame_rate),
            "-ac",
            str(audio.channels),
            "-i",
            "pipe:0",
            "-vn",
        ]
        if bitrate:
            cmd += ["-b:a", bitrate]
        for key, value in (tags or {}).items():
            cmd += ["-metadata", f"{key}={value}"]
        cmd += ["-f", fmt, str(path.resolve())]

        proc = _run(cmd, input_bytes=audio.raw_data)
        if proc.returncode != 0:
            raise AudioProcessError(f"ffmpeg could not write {path.name}: {_stderr_tail(proc)}")

    def read_tags(self, path: Path) -> dict[str, str]:
        try:
            return _collect_tags(probe(path))
        except AudioProcessError:
            return {}


_BACKENDS: dict[str, type[PydubBackend]] = {"ffmpeg": FFmpegBackend, "pydub": PydubBackend}
_current: Backend = _BACKENDS.get(os.environ.get("AUDIOPROCESS_BACKEND", "ffmpeg"), FFmpegBackend)()


def get_backend() -> Backend:
    """Return the active backend."""
    return _current


def set_backend(backend: str | Backend) -> None:
    """Select a backend by name (``"ffmpeg"`` or ``"pydub"``) or pass your own instance."""
    global _current
    if isinstance(backend, str):
        if backend not in _BACKENDS:
            raise AudioProcessError(f"Unknown backend '{backend}'. Use one of {sorted(_BACKENDS)}.")
        _current = _BACKENDS[backend]()
    else:
        _current = backend
