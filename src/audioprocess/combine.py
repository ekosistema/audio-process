"""
Operations that do not map one input file to one output file: splitting and joining.

``split_folder``
    Cuts every file at its silences into numbered pieces (``take_001.wav``, ``take_002.wav``...).

``concat_folder``
    Joins all the files of a folder into a single file, optionally with a crossfade or a gap.
"""

from __future__ import annotations

import logging
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pydub import AudioSegment
from tqdm import tqdm

from . import limits
from .exceptions import AudioProcessError, InvalidParameterError
from .pipeline import Step, apply_steps, parse_pipeline, validate_steps
from .processing import (
    ON_EXISTS_POLICIES,
    BatchResult,
    StrPath,
    _list_audio_files,
    _target_path,
    prepare_batch,
    run_parallel,
    validate_affix,
)
from .track import AudioTrack

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class _SplitJob:
    label: str
    source: Path
    base: Path  # unique output name without the piece number
    out_root: Path
    steps: tuple[Step, ...]
    threshold: float
    min_silence: float
    keep_silence: float
    min_length: float
    bitrate: str | None
    keep_tags: bool


def _piece_path(base: Path, number: int) -> Path:
    return base.with_name(f"{base.stem}_{number:03d}{base.suffix}")


def _split_one(job: _SplitJob) -> tuple[str, str]:
    """Split one file. Returns (status, detail); detail lists the written files joined by '|'."""
    try:
        track = AudioTrack(job.source)
        pieces = track.split_on_silence(
            job.threshold, job.min_silence, job.keep_silence, job.min_length
        )
        if not pieces:
            return "failed", "no sound found (all silence, or shorter than min_length)"
        tags = track.read_tags() if job.keep_tags else None
        written = []
        for number, piece in enumerate(pieces, 1):
            out = _piece_path(job.base, number)
            apply_steps(piece, job.steps).save(out, bitrate=job.bitrate, tags=tags)
            written.append(out.relative_to(job.out_root).as_posix())
        return "ok", "|".join(written)
    except Exception as e:  # one bad file must never abort the whole batch
        return "failed", str(e)


def split_folder(
    input_folder: StrPath,
    *,
    threshold: float = -45.0,
    min_silence: float = 0.5,
    keep_silence: float = 0.1,
    min_length: float = 0.3,
    steps: str | Sequence[Step] | None = None,
    out_name: str = "split",
    prefix: str = "",
    suffix: str = "_split",
    output_dir: StrPath = None,
    recursive: bool = False,
    output_format: str | None = None,
    extensions: Collection[str] | None = None,
    on_exists: str = "rename",
    jobs: int | None = None,
    bitrate: str | None = None,
    keep_tags: bool = False,
    dry_run: bool = False,
    progress: bool = True,
) -> BatchResult:
    """
    Split every audio file of a folder into pieces at its silences.

    Pieces are written as ``<name>_001.<ext>``, ``<name>_002.<ext>``... Collisions follow
    ``on_exists`` (the first piece decides). ``steps`` is an optional pipeline applied to every
    piece. In a dry run the number of pieces is unknown (it needs decoding), so ``planned``
    shows ``<name>_###.<ext>``.

    See :meth:`AudioTrack.split_on_silence` for ``threshold``, ``min_silence``,
    ``keep_silence`` and ``min_length``.
    """
    if on_exists not in ON_EXISTS_POLICIES:
        raise InvalidParameterError(f"on_exists must be one of {ON_EXISTS_POLICIES}.")
    pipeline: list[Step] = (
        []
        if steps is None
        else parse_pipeline(steps)
        if isinstance(steps, str)
        else validate_steps(steps)
    )
    # Fail on bad numbers before touching the disk (the track validates them per file too).
    if threshold >= 0 or min_silence <= 0 or keep_silence < 0 or min_length < 0:
        raise InvalidParameterError(
            "threshold must be < 0, min_silence > 0, keep_silence and min_length >= 0."
        )

    validate_affix(prefix, "prefix")
    validate_affix(suffix, "suffix")
    ctx = prepare_batch(input_folder, output_dir, out_name, extensions, output_format, dry_run)
    result = BatchResult(output_dir=ctx.out_path, dry_run=dry_run)

    pending: list[_SplitJob] = []
    reserved: set[Path] = set()
    candidates = _list_audio_files(ctx.in_path, ctx.exts, recursive, ctx.out_path)
    result.found = len(candidates)
    for file_path in candidates:
        rel = file_path.relative_to(ctx.in_path)
        label = rel.as_posix()
        ext = ctx.out_ext or rel.suffix
        base = _target_path(
            ctx.out_path,
            rel.with_name(f"{prefix}{rel.stem}{suffix}{ext}"),
            on_exists,
            reserved,
            probe=lambda p: _piece_path(p, 1),
        )
        if base is None:
            logger.info("Skipping %s (output exists)", label)
            result.skipped.append(label)
            continue
        reserved.add(base)
        if dry_run:
            result.planned.append(
                base.relative_to(ctx.out_path).with_name(f"{base.stem}_###{ext}").as_posix()
            )
            continue
        pending.append(
            _SplitJob(
                label,
                file_path,
                base,
                ctx.out_path,
                tuple(pipeline),
                threshold,
                min_silence,
                keep_silence,
                min_length,
                bitrate,
                keep_tags,
            )  # fmt: skip
        )
    if dry_run:
        return result

    outcomes = run_parallel(_split_one, pending, jobs, "Splitting Files", progress)
    for i, job in enumerate(pending):
        status, detail = outcomes[i]
        if status == "ok":
            result.processed.append(job.label)
            result.outputs.extend(detail.split("|"))
        else:
            logger.warning("Error processing %s: %s", job.label, detail)
            result.failed[job.label] = detail
    return result


def _check_joined_length(total_ms: float) -> None:
    if total_ms / 1000 > limits.MAX_CONCAT_SECONDS:
        raise AudioProcessError(
            f"joined audio would exceed {limits.MAX_CONCAT_SECONDS / 60:g} minutes "
            "(see audioprocess.limits.MAX_CONCAT_SECONDS)"
        )


def concat_folder(
    input_folder: StrPath,
    *,
    name: str = "joined",
    crossfade: float = 0.0,
    gap: float = 0.0,
    order: Literal["name", "date"] = "name",
    out_name: str = "joined",
    output_dir: StrPath = None,
    recursive: bool = False,
    output_format: str | None = None,
    extensions: Collection[str] | None = None,
    on_exists: str = "rename",
    bitrate: str | None = None,
    keep_tags: bool = False,
    dry_run: bool = False,
    progress: bool = True,
) -> BatchResult:
    """
    Join all the audio files of a folder into one file ``<name>.<ext>``.

    Args:
        name: Name of the result, without extension.
        crossfade: Overlap between consecutive files in seconds (blends them together).
        gap: Silence between files in seconds (ignored when ``crossfade`` > 0).
        order: ``"name"`` (alphabetical, case-insensitive) or ``"date"`` (oldest first).
        keep_tags: Copy the tags of the first file.

    All files are converted to the sample rate, channel count and bit depth of the first one.
    A file that cannot be read is reported in ``failed`` and left out of the result.
    The joined audio may not exceed ``limits.MAX_CONCAT_SECONDS`` (2 hours); it is kept in memory
    while it is built, about 635 MB per hour of 44.1 kHz stereo.
    """
    if on_exists not in ON_EXISTS_POLICIES:
        raise InvalidParameterError(f"on_exists must be one of {ON_EXISTS_POLICIES}.")
    if crossfade < 0 or gap < 0:
        raise InvalidParameterError("crossfade and gap must be >= 0.")
    if order not in ("name", "date"):
        raise InvalidParameterError("order must be 'name' or 'date'.")
    if not name or any(c in name for c in '/\\:*?"<>|') or name.strip(". ") == "":
        raise InvalidParameterError(f"'{name}' is not a valid file name.")

    ctx = prepare_batch(input_folder, output_dir, out_name, extensions, output_format, dry_run)
    result = BatchResult(output_dir=ctx.out_path, dry_run=dry_run)
    files = _list_audio_files(ctx.in_path, ctx.exts, recursive, ctx.out_path)
    if order == "date":
        files.sort(key=lambda f: (f.stat().st_mtime, f.name.lower()))
    result.found = len(files)
    if not files:
        return result

    suffix = ctx.out_ext or files[0].suffix
    target = _target_path(ctx.out_path, Path(f"{name}{suffix}"), on_exists, set())
    if target is None:
        result.skipped.append(f"{name}{suffix}")
        return result
    rel_target = target.relative_to(ctx.out_path).as_posix()
    if dry_run:
        result.planned.append(rel_target)
        return result

    reference: AudioSegment | None = (
        None  # the first file: the format all the others are converted to
    )
    parts: list[AudioSegment] = []  # plain joins: raw audio is concatenated once, at the end
    blended: AudioSegment | None = None  # crossfaded joins need pydub's append
    silence: AudioSegment | None = None
    total_ms = 0
    first_tags: dict[str, str] | None = None
    crossfade_ms, gap_ms = round(crossfade * 1000), round(gap * 1000)
    for file_path in tqdm(files, desc="Joining Files", disable=not progress):
        label = file_path.relative_to(ctx.in_path).as_posix()
        try:
            track = AudioTrack(file_path)
            audio = track._require_audio()
            if reference is None:
                reference = audio
                first_tags = track.read_tags() if keep_tags else None
                if gap_ms and not crossfade_ms:
                    silence = (
                        AudioSegment.silent(gap_ms, frame_rate=audio.frame_rate)
                        .set_channels(audio.channels)
                        .set_sample_width(audio.sample_width)
                    )
            else:
                audio = (
                    audio.set_frame_rate(reference.frame_rate)
                    .set_channels(reference.channels)
                    .set_sample_width(reference.sample_width)
                )
                # a crossfade only shortens the result, so it adds nothing to the projection
                _check_joined_length(total_ms + len(audio) + (0 if crossfade_ms else gap_ms))
            if crossfade_ms:
                if blended is None:
                    blended = audio
                else:
                    fade = min(crossfade_ms, len(blended), len(audio))
                    blended = blended.append(audio, crossfade=fade)
                total_ms = len(blended)
            else:
                if parts and silence is not None:
                    parts.append(silence)
                    total_ms += gap_ms
                parts.append(audio)
                total_ms += len(audio)
            result.processed.append(label)
        except Exception as e:  # a bad file is reported, the rest is still joined
            logger.warning("Error processing %s: %s", label, e)
            result.failed[label] = str(e)

    if crossfade_ms:
        joined = blended
    elif reference is not None and parts:
        joined = reference._spawn(b"".join(part.raw_data for part in parts))
        parts.clear()  # free the pieces before the result is encoded
    else:
        joined = None
    if joined is None:
        return result
    out = AudioTrack()
    out.audio = joined
    out.save(target, bitrate=bitrate, tags=first_tags)
    result.outputs.append(rel_target)
    return result


__all__ = ["concat_folder", "split_folder"]
