"""
Read-only analysis of audio files (``audioprocess inspect``).

Nothing is written. ``quick`` mode only asks ffprobe (instant, no decoding); the full mode
decodes each file to measure peak, RMS, loudness (LUFS), clipping and leading/trailing silence.
"""

from __future__ import annotations

import json
from collections.abc import Collection
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from pydub.silence import detect_leading_silence

from .backends import _collect_tags, probe
from .exceptions import AudioProcessError
from .processing import StrPath, _list_audio_files, normalize_extensions, run_parallel
from .track import AudioTrack

#: Silence longer than this at either end is flagged (seconds).
LONG_SILENCE_SECONDS = 0.5
#: Level below which the start/end of a file counts as silent (dBFS).
SILENCE_THRESHOLD_DB = -50.0


@dataclass
class FileReport:
    """What is known about one audio file. Unavailable values are ``None``."""

    path: str
    format: str
    size_bytes: int
    duration: float | None = None
    sample_rate: int | None = None
    channels: int | None = None
    bit_depth: int | None = None
    bitrate_kbps: int | None = None
    peak_dbfs: float | None = None
    rms_dbfs: float | None = None
    lufs: float | None = None
    leading_silence: float | None = None
    trailing_silence: float | None = None
    clipping: bool | None = None
    flags: list[str] = field(default_factory=list)
    tags: dict[str, str] = field(default_factory=dict)
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _finite(value: float) -> float | None:
    return None if value in (float("-inf"), float("inf")) or value != value else round(value, 2)


def inspect_file(path: StrPath, *, quick: bool = False, label: str | None = None) -> FileReport:
    """Analyse one file. Problems are reported in ``error``, never raised."""
    file_path = Path(path or "")
    report = FileReport(
        path=label or file_path.name,
        format=file_path.suffix.lstrip(".").lower(),
        size_bytes=file_path.stat().st_size if file_path.is_file() else 0,
    )
    try:
        info = probe(file_path)
        stream = next((s for s in info.get("streams", []) if s.get("codec_type") == "audio"), None)
        if stream is None:
            raise AudioProcessError("no audio stream found")
        fmt = info.get("format", {})
        report.duration = round(float(fmt.get("duration") or stream.get("duration") or 0), 3)
        report.sample_rate = int(stream["sample_rate"])
        report.channels = int(stream["channels"])
        bits = stream.get("bits_per_raw_sample") or stream.get("bits_per_sample")
        report.bit_depth = int(bits) if bits and int(bits) > 0 else None
        rate = fmt.get("bit_rate") or stream.get("bit_rate")
        report.bitrate_kbps = round(int(rate) / 1000) if rate else None
        report.tags = _collect_tags(info)
        if not quick:
            _measure(report, file_path)
    except Exception as e:  # a broken file is a finding, not a crash
        report.error = str(e).replace(str(file_path.resolve()), file_path.name)
    return report


def _measure(report: FileReport, path: Path) -> None:
    track = AudioTrack(path)
    audio = track._require_audio()
    report.duration = round(len(audio) / 1000, 3)
    report.peak_dbfs = _finite(audio.max_dBFS)
    report.rms_dbfs = _finite(audio.dBFS)
    report.clipping = audio.max >= audio.max_possible_amplitude - 1
    try:
        report.lufs = _finite(track.loudness())
    except AudioProcessError:
        report.lufs = None  # silent or shorter than 0.4 s
    report.leading_silence = round(
        detect_leading_silence(audio, silence_threshold=SILENCE_THRESHOLD_DB) / 1000, 3
    )
    report.trailing_silence = round(
        detect_leading_silence(audio.reverse(), silence_threshold=SILENCE_THRESHOLD_DB) / 1000, 3
    )
    if report.peak_dbfs is None:
        report.flags.append("silent")
    if report.clipping:
        report.flags.append("clipping")
    if report.leading_silence > LONG_SILENCE_SECONDS:
        report.flags.append("long-start-silence")
    if report.trailing_silence > LONG_SILENCE_SECONDS:
        report.flags.append("long-end-silence")


def _inspect_job(job: tuple[str, str, bool]) -> FileReport:
    path, label, quick = job
    return inspect_file(path, quick=quick, label=label)


def inspect_folder(
    input_folder: StrPath,
    *,
    recursive: bool = False,
    extensions: Collection[str] | None = None,
    quick: bool = False,
    jobs: int | None = None,
    progress: bool = True,
) -> list[FileReport]:
    """Analyse every audio file of a folder (sorted by path)."""
    folder = Path(input_folder or Path.cwd())
    if not folder.is_dir():
        raise AudioProcessError(f"Input folder not found: {folder}")
    folder = folder.resolve()
    files = _list_audio_files(folder, normalize_extensions(extensions), recursive, None)
    items = [(str(f), f.relative_to(folder).as_posix(), quick) for f in files]
    results = run_parallel(_inspect_job, items, jobs, "Inspecting Files", progress)
    return [results[i] for i in range(len(items))]


# --- presentation ---------------------------------------------------------------------------


def _fmt(value: float | None, spec: str = ".1f") -> str:
    return "-" if value is None else format(value, spec)


def _duration(seconds: float | None) -> str:
    if seconds is None:
        return "-"
    minutes, secs = divmod(seconds, 60)
    return f"{int(minutes)}:{secs:04.1f}"


def format_table(reports: list[FileReport], quick: bool = False) -> str:
    """Plain-text table plus a one-line summary (ASCII only)."""
    if not reports:
        return "No audio files found."
    header = ["File", "Time", "Rate", "Ch", "Peak", "LUFS", "Start", "End", "Notes"]
    rows = []
    for r in reports:
        notes = r.error and f"ERROR: {r.error}" or ", ".join(r.flags)
        if len(notes) > 60:
            notes = notes[:57] + "..."
        rows.append(
            [
                r.path,
                _duration(r.duration),
                "-" if r.sample_rate is None else str(r.sample_rate),
                "-" if r.channels is None else str(r.channels),
                _fmt(r.peak_dbfs),
                _fmt(r.lufs),
                _fmt(r.leading_silence, ".2f"),
                _fmt(r.trailing_silence, ".2f"),
                notes,
            ]
        )
    widths = [max(len(header[i]), *(len(row[i]) for row in rows)) for i in range(len(header))]
    widths[0] = min(widths[0], 40)

    def line(cells: list[str]) -> str:
        out = []
        for i, cell in enumerate(cells):
            cell = (
                cell
                if len(cell) <= widths[i] or i == len(cells) - 1
                else cell[: widths[i] - 3] + "..."
            )
            out.append(
                cell.ljust(widths[i]) if i == 0 or i == len(cells) - 1 else cell.rjust(widths[i])
            )
        return "  ".join(out).rstrip()

    lines = [line(header), line(["-" * w for w in widths])] + [line(r) for r in rows]
    total = sum(r.duration or 0 for r in reports)
    flagged = sum(1 for r in reports if r.flags)
    broken = sum(1 for r in reports if r.error)
    lines.append("")
    summary = (
        f"{len(reports)} file(s), {_duration(total)} in total; "
        f"{flagged} with notes, {broken} unreadable."
    )
    if quick:
        summary += " (quick mode: peak, LUFS and silence need the full analysis.)"
    lines.append(summary)
    return "\n".join(lines)


def to_json(reports: list[FileReport]) -> str:
    return json.dumps([r.to_dict() for r in reports], indent=2, ensure_ascii=True)
