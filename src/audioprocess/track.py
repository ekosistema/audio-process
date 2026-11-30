"""
Core AudioTrack class implementing the Fluent Interface pattern.
"""

from __future__ import annotations

import os
import pathlib
import random
import uuid

from pydub import (
    AudioSegment,
    effects,
)
from pydub.silence import detect_leading_silence

from . import dsp, limits
from .backends import get_backend
from .exceptions import AudioProcessError, InvalidParameterError
from .utils import FORMAT_ALIASES


class AudioTrack:
    """
    A class representing an audio track with fluent interface for chaining operations.

    Attributes:
        audio (AudioSegment): The underlying pydub AudioSegment object.
        path (pathlib.Path | None): The path to the loaded audio file.
    """

    def __init__(self, path: str | pathlib.Path | None = None):
        """
        Initialize the AudioTrack.

        Args:
            path: Optional path to an audio file to load immediately.
        """
        self.audio: AudioSegment | None = None
        self.path: pathlib.Path | None = None

        if path:
            self.load(path)

    @classmethod
    def from_file(cls, path: str | pathlib.Path) -> AudioTrack:
        """
        Alternative constructor to create an AudioTrack from a file.

        Args:
            path: Path to the audio file.

        Returns:
            AudioTrack: A new instance with the loaded audio.
        """
        return cls(path)

    @property
    def duration(self) -> float:
        """
        Get the duration of the track in seconds.

        Returns:
            float: Duration in seconds.
        """
        if self.audio is None:
            return 0.0
        return len(self.audio) / 1000.0

    def load(self, path: str | pathlib.Path) -> AudioTrack:
        """
        Load an audio file.

        Args:
            path: Path to the audio file.

        Returns:
            self: For method chaining.

        Raises:
            AudioProcessError: If the file does not exist or cannot be loaded.
        """
        self.path = pathlib.Path(path)
        if not self.path.exists():
            raise AudioProcessError(f"File not found: {self.path}")
        if not self.path.is_file():
            raise AudioProcessError(f"Not a regular file: {self.path}")
        size = self.path.stat().st_size
        if size > limits.MAX_INPUT_BYTES:
            raise AudioProcessError(
                f"File too large: {self.path.name} ({size / 1024 / 1024:.0f} MB > "
                f"{limits.MAX_INPUT_BYTES / 1024 / 1024:.0f} MB limit)"
            )

        try:
            self.audio = get_backend().decode(self.path)
        except AudioProcessError as e:
            raise AudioProcessError(f"Failed to load audio file {self.path}: {e}") from e
        except Exception as e:
            raise AudioProcessError(f"Failed to load audio file {self.path}: {e}") from e

        return self

    def _require_audio(self) -> AudioSegment:
        if self.audio is None:
            raise AudioProcessError("No audio loaded.")
        return self.audio

    @staticmethod
    def _check_output_length(duration_ms: float) -> None:
        if duration_ms / 1000 > limits.MAX_OUTPUT_SECONDS:
            raise InvalidParameterError(
                f"Result would be {duration_ms / 1000:.0f}s long, above the "
                f"{limits.MAX_OUTPUT_SECONDS}s limit (see audioprocess.limits)."
            )

    def trim(self, max_duration: float) -> AudioTrack:
        """
        Trim the audio to a maximum duration.

        Args:
            max_duration: Maximum duration in seconds. ``0`` means "do not trim".

        Returns:
            self: For method chaining.

        Raises:
            InvalidParameterError: If ``max_duration`` is negative.
        """
        audio = self._require_audio()
        if max_duration < 0:
            raise InvalidParameterError("max_duration must be >= 0.")

        if max_duration > 0 and self.duration > max_duration:
            self.audio = audio[: int(max_duration * 1000)]

        return self

    def fade(self, duration: float, direction: str = "both") -> AudioTrack:
        """
        Apply fade in and/or fade out. The fade is clamped to the track length.

        Args:
            duration: Fade duration in seconds.
            direction: 'in', 'out', or 'both'.

        Returns:
            self: For method chaining.

        Raises:
            InvalidParameterError: If ``duration`` is negative or ``direction`` is unknown.
        """
        audio = self._require_audio()
        if duration < 0:
            raise InvalidParameterError("duration must be >= 0.")
        if direction not in ("in", "out", "both"):
            raise InvalidParameterError("direction must be 'in', 'out' or 'both'.")

        fade_ms = min(int(duration * 1000), len(audio))

        # pydub treats a 0 ms fade as "no value" and crashes, so a zero fade is a no-op.
        if fade_ms > 0:
            if direction in ("in", "both"):
                audio = audio.fade_in(fade_ms)
            if direction in ("out", "both"):
                audio = audio.fade_out(fade_ms)

        self.audio = audio
        return self

    def loop(self, iterations: int) -> AudioTrack:
        """
        Loop the audio a specified number of times.

        Args:
            iterations: Total number of repetitions (1 leaves the audio unchanged).

        Returns:
            self: For method chaining.

        Raises:
            InvalidParameterError: If ``iterations`` is less than 1.
        """
        audio = self._require_audio()
        if iterations < 1:
            raise InvalidParameterError("iterations must be >= 1.")

        if iterations > 1:
            self._check_output_length(len(audio) * iterations)
            self.audio = audio * iterations

        return self

    def add_silence(self, duration: float, position: str = "start") -> AudioTrack:
        """
        Add silence to the track.

        Args:
            duration: Duration of silence in seconds.
            position: 'start', 'end', or 'both' (adds to both start and end).

        Returns:
            self: For method chaining.

        Raises:
            InvalidParameterError: If ``duration`` is negative or ``position`` is unknown.
        """
        audio = self._require_audio()
        if duration < 0:
            raise InvalidParameterError("duration must be >= 0.")
        if position not in ("start", "end", "both"):
            raise InvalidParameterError("position must be 'start', 'end' or 'both'.")

        self._check_output_length(len(audio) + 2 * int(duration * 1000))
        silence = AudioSegment.silent(duration=int(duration * 1000), frame_rate=audio.frame_rate)

        if position == "start":
            self.audio = silence + audio
        elif position == "end":
            self.audio = audio + silence
        else:
            self.audio = silence + audio + silence

        return self

    def shuffle(self, num_chunks: int = 8, seed: int | None = None) -> AudioTrack:
        """
        Shuffle the audio by slicing it into chunks and reordering them.

        The last chunk absorbs any leftover milliseconds, so no audio is dropped.

        Args:
            num_chunks: Number of chunks to split the audio into (1 leaves it unchanged).
            seed: Optional seed for a reproducible shuffle.

        Returns:
            self: For method chaining.

        Raises:
            InvalidParameterError: If ``num_chunks`` < 1 or the audio is too short to split.
        """
        audio = self._require_audio()
        if num_chunks < 1:
            raise InvalidParameterError("num_chunks must be >= 1.")
        if num_chunks == 1:
            return self

        total = len(audio)
        chunk_ms = total // num_chunks
        if chunk_ms < 1:
            raise InvalidParameterError("Audio is too short to split into that many chunks.")

        bounds = [i * chunk_ms for i in range(num_chunks)] + [total]
        chunks = [audio[bounds[i] : bounds[i + 1]] for i in range(num_chunks)]

        # Short fades on every chunk edge avoid clicks at the joins.
        edge_ms = max(1, chunk_ms // 20)
        chunks = [c.fade_in(edge_ms).fade_out(edge_ms) for c in chunks]

        random.Random(seed).shuffle(chunks)

        # Join raw PCM once instead of concatenating segment by segment (O(n^2) copies).
        shuffled = chunks[0]._spawn(b"".join(c.raw_data for c in chunks))

        self.audio = shuffled.fade_in(min(50, total)).fade_out(min(50, total))
        return self

    def normalize(self, headroom: float = 0.1) -> AudioTrack:
        """
        Peak-normalize the track so its loudest sample sits ``headroom`` dB below full scale.

        Args:
            headroom: Distance from 0 dBFS in dB (>= 0).

        Raises:
            InvalidParameterError: If ``headroom`` is negative.
        """
        audio = self._require_audio()
        if headroom < 0:
            raise InvalidParameterError("headroom must be >= 0.")
        self.audio = effects.normalize(audio, headroom=headroom)
        return self

    def gain(self, db: float) -> AudioTrack:
        """
        Change the volume by ``db`` decibels (negative values make it quieter).

        Raises:
            InvalidParameterError: If ``db`` is outside -60..60.
        """
        audio = self._require_audio()
        if not -60 <= db <= 60:
            raise InvalidParameterError("db must be between -60 and 60.")
        self.audio = audio.apply_gain(db)
        return self

    def trim_silence(self, threshold: float = -50.0) -> AudioTrack:
        """
        Remove silence at the start and end of the track.

        Args:
            threshold: Level in dBFS (< 0) below which audio counts as silence.

        Raises:
            InvalidParameterError: If ``threshold`` is not negative.
            AudioProcessError: If the whole track is silent.
        """
        audio = self._require_audio()
        if threshold >= 0:
            raise InvalidParameterError("threshold must be < 0 dBFS.")
        start = detect_leading_silence(audio, silence_threshold=threshold)
        end = detect_leading_silence(audio.reverse(), silence_threshold=threshold)
        if start >= len(audio):
            raise AudioProcessError("Track is entirely silent; nothing left after trimming.")
        self.audio = audio[start : len(audio) - end]
        return self

    def crossfade_loop(self, iterations: int, crossfade: float = 0.05) -> AudioTrack:
        """
        Loop the audio, blending each repetition into the next to avoid clicks.

        Args:
            iterations: Total repetitions (1 leaves the audio unchanged).
            crossfade: Overlap between repetitions in seconds (clamped to half the track).

        Raises:
            InvalidParameterError: If ``iterations`` < 1, ``crossfade`` < 0 or the result
                would exceed the length limit.
        """
        audio = self._require_audio()
        if iterations < 1:
            raise InvalidParameterError("iterations must be >= 1.")
        if crossfade < 0:
            raise InvalidParameterError("crossfade must be >= 0.")
        if iterations == 1:
            return self
        self._check_output_length(len(audio) * iterations)
        fade_ms = min(int(crossfade * 1000), len(audio) // 2)
        result = audio
        for _ in range(iterations - 1):
            result = result.append(audio, crossfade=fade_ms)
        self.audio = result
        return self

    def speed(self, factor: float) -> AudioTrack:
        """
        Change playback speed by ``factor`` (tape style: pitch changes with speed).

        Args:
            factor: 2.0 plays twice as fast (an octave up); 0.5 half speed. Range 0.25..4.

        Raises:
            InvalidParameterError: If ``factor`` is outside 0.25..4 or the result is too long.
        """
        audio = self._require_audio()
        if not 0.25 <= factor <= 4:
            raise InvalidParameterError("factor must be between 0.25 and 4.")
        self._check_output_length(len(audio) / factor)
        shifted = audio._spawn(
            audio.raw_data, overrides={"frame_rate": int(audio.frame_rate * factor)}
        )
        self.audio = shifted.set_frame_rate(audio.frame_rate)
        return self

    def loudness(self) -> float:
        """Integrated loudness of the track in LUFS (EBU R128, measured by FFmpeg)."""
        return dsp.measure_loudness(self._require_audio())

    def normalize_loudness(self, target: float = -14.0, ceiling: float = -1.0) -> AudioTrack:
        """
        Set the integrated loudness to ``target`` LUFS (-14 streaming, -16 podcasts, -23 broadcast).

        Only gain is applied (no limiter): if reaching the target would push the sample peak above
        ``ceiling`` dBFS, the gain is reduced and the result ends up quieter than ``target``.

        Args:
            target: Wanted loudness in LUFS (-70..0).
            ceiling: Highest allowed sample peak in dBFS (-20..0).

        Raises:
            InvalidParameterError: If a value is out of range.
            AudioProcessError: If the track is silent or shorter than 0.4 s.
        """
        audio = self._require_audio()
        if not -70 <= target <= 0:
            raise InvalidParameterError("target must be between -70 and 0 LUFS.")
        if not -20 <= ceiling <= 0:
            raise InvalidParameterError("ceiling must be between -20 and 0 dBFS.")
        gain = target - dsp.measure_loudness(audio)
        peak = audio.max_dBFS
        if peak != float("-inf"):
            gain = min(gain, ceiling - peak)
        self.audio = audio.apply_gain(gain)
        return self

    def pitch(self, semitones: float) -> AudioTrack:
        """
        Shift the pitch by ``semitones`` without changing the duration.

        Args:
            semitones: -12..12 (12 = one octave up).

        Raises:
            InvalidParameterError: If ``semitones`` is outside -12..12.
        """
        audio = self._require_audio()
        if not -12 <= semitones <= 12:
            raise InvalidParameterError("semitones must be between -12 and 12.")
        if semitones == 0:
            return self
        ratio = 2 ** (semitones / 12)
        rate = audio.frame_rate
        chain = f"asetrate={rate * ratio:.3f},aresample={rate},atempo={1 / ratio:.6f}"
        self.audio = dsp.fit_length(dsp.run_filter(audio, chain), len(audio))
        return self

    def stretch(self, factor: float) -> AudioTrack:
        """
        Change the speed by ``factor`` without changing the pitch (time-stretch).

        Args:
            factor: 2.0 = twice as fast (half as long); 0.5 = half speed. Range 0.25..4.

        Raises:
            InvalidParameterError: If ``factor`` is outside 0.25..4 or the result is too long.
        """
        audio = self._require_audio()
        if not 0.25 <= factor <= 4:
            raise InvalidParameterError("factor must be between 0.25 and 4.")
        if factor == 1:
            return self
        self._check_output_length(len(audio) / factor)
        stretched = dsp.run_filter(audio, dsp.atempo_chain(factor))
        self.audio = dsp.fit_length(stretched, round(len(audio) / factor))
        return self

    def split_on_silence(
        self,
        threshold: float = -45.0,
        min_silence: float = 0.5,
        keep_silence: float = 0.1,
        min_length: float = 0.3,
    ) -> list[AudioTrack]:
        """
        Cut the track wherever there is a long enough silence and return the pieces.

        Args:
            threshold: Level in dBFS (< 0) below which audio counts as silence.
            min_silence: Shortest silence (seconds) that triggers a cut.
            keep_silence: Silence kept at both ends of each piece (seconds); never more than
                half of ``min_silence``, so neighbouring pieces cannot overlap.
            min_length: Pieces whose sound is shorter than this (seconds) are dropped.

        Returns:
            The pieces in order. A track without a long silence comes back as one piece and a
            track that is all silence as an empty list.

        Raises:
            InvalidParameterError: If a value is out of range.
        """
        audio = self._require_audio()
        if threshold >= 0:
            raise InvalidParameterError("threshold must be < 0 dBFS.")
        if min_silence <= 0:
            raise InvalidParameterError("min_silence must be > 0.")
        if keep_silence < 0 or min_length < 0:
            raise InvalidParameterError("keep_silence and min_length must be >= 0.")

        total = len(audio)
        keep = min(round(keep_silence * 1000), round(min_silence * 1000) // 2)
        regions: list[tuple[int, int]] = []
        cursor = 0
        for start, end in dsp.detect_silences(audio, threshold, min_silence):
            start_ms, end_ms = round(start * 1000), round(end * 1000)
            if start_ms > cursor:
                regions.append((cursor, start_ms))
            cursor = max(cursor, end_ms)
        if cursor < total:
            regions.append((cursor, total))

        pieces = []
        for begin, finish in regions:
            if (finish - begin) / 1000 < min_length:
                continue
            piece = AudioTrack()
            piece.audio = audio[max(0, begin - keep) : min(total, finish + keep)]
            piece.path = self.path
            pieces.append(piece)
        return pieces

    def reverse(self) -> AudioTrack:
        """Play the audio backwards."""
        self.audio = self._require_audio().reverse()
        return self

    def to_mono(self) -> AudioTrack:
        """Mix all channels down to one."""
        self.audio = self._require_audio().set_channels(1)
        return self

    def resample(self, rate: int) -> AudioTrack:
        """
        Convert to a new sample rate in Hz (8000..192000).

        Raises:
            InvalidParameterError: If ``rate`` is outside the supported range.
        """
        audio = self._require_audio()
        if not 8000 <= rate <= 192000:
            raise InvalidParameterError("rate must be between 8000 and 192000 Hz.")
        self.audio = audio.set_frame_rate(int(rate))
        return self

    def read_tags(self) -> dict[str, str]:
        """
        Read the metadata tags (title, artist...) of the loaded file via ffprobe.

        Returns an empty dict when there are none or they cannot be read. This spawns
        a subprocess, so it is opt-in rather than done on every load.
        """
        if self.path is None:
            return {}
        try:
            return get_backend().read_tags(self.path)
        except Exception:
            return {}

    def export(
        self,
        output_path: str | pathlib.Path,
        format: str = "wav",
        bitrate: str | None = None,
        tags: dict[str, str] | None = None,
    ) -> AudioTrack:
        """
        Export the audio to a file.

        Args:
            output_path: Path to save the file.
            format: Audio format (e.g., 'wav', 'mp3').
            bitrate: Target bitrate for lossy formats, e.g. '192k' (ignored for wav/flac).
            tags: Metadata tags to write (ignored for wav).

        Returns:
            self: For method chaining.
        """
        if self.audio is None:
            raise AudioProcessError("No audio loaded.")

        out_path = pathlib.Path(output_path)

        # Ensure directory exists
        out_path.parent.mkdir(parents=True, exist_ok=True)

        # Write to a temporary sibling and atomically move it into place, so an
        # interrupted or failed export never leaves a truncated file behind.
        tmp_path = out_path.with_name(f".{out_path.name}.{uuid.uuid4().hex}.part")
        try:
            get_backend().encode(self.audio, tmp_path, format, bitrate=bitrate, tags=tags)
            os.replace(tmp_path, out_path)
        except Exception as e:
            raise AudioProcessError(f"Failed to export audio to {out_path}: {e}") from e
        finally:
            tmp_path.unlink(missing_ok=True)

        return self

    def save(
        self,
        output_path: str | pathlib.Path,
        bitrate: str | None = None,
        tags: dict[str, str] | None = None,
    ) -> AudioTrack:
        """
        Alias for export, inferring format from file extension if possible.

        Args:
            output_path: Path to save the file.
            bitrate: Target bitrate for lossy formats, e.g. '192k'.
            tags: Metadata tags to write.

        Returns:
            self: For method chaining.
        """
        path_obj = pathlib.Path(output_path)
        fmt = path_obj.suffix.lstrip(".").lower()
        fmt = FORMAT_ALIASES.get(fmt, fmt) or "wav"

        return self.export(output_path, format=fmt, bitrate=bitrate, tags=tags)
