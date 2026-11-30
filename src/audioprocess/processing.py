"""
Audio Process Tool
------------------
Batch processing of audio folders.

``process_folder`` is the general engine (any pipeline, recursion, custom output folder,
format conversion, dry run). ``shuffle_audio``, ``auto_fade``, ``auto_loop`` and
``add_silence`` are the classic one-call presets built on top of it.

Author: CeleroLab
License: MIT
"""

import logging
import os
import re
import string
from collections.abc import Callable, Collection, Sequence
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import dataclass, field
from pathlib import Path
from typing import TypeVar

from tqdm import tqdm

from .exceptions import AudioProcessError, InvalidParameterError, UnsupportedFormatError
from .pipeline import (
    Step,
    apply_steps,
    fade_steps,
    loop_steps,
    parse_pipeline,
    shuffle_steps,
    silence_steps,
    validate_steps,
)
from .track import AudioTrack
from .utils import SUPPORTED_EXTENSIONS, ensure_ffmpeg

logger = logging.getLogger(__name__)

T = TypeVar("T")
R = TypeVar("R")

StrPath = str | os.PathLike[str] | None


@dataclass
class BatchResult:
    """Outcome of a folder batch run.

    File names are relative to the input folder (just the name unless ``recursive``).
    ``outputs`` lists every file written (relative to ``output_dir``) and ``found`` is how
    many input files were selected (also in a dry run).
    In a dry run nothing is processed and ``planned`` lists the outputs that would be written.
    """

    output_dir: Path
    processed: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    failed: dict[str, str] = field(default_factory=dict)
    planned: list[str] = field(default_factory=list)
    outputs: list[str] = field(default_factory=list)
    found: int = 0
    dry_run: bool = False

    @property
    def ok(self) -> bool:
        return not self.failed


#: Fields usable in a ``name_template``.
TEMPLATE_FIELDS = ("stem", "ext", "n", "parent")


def validate_name_template(template: str) -> None:
    """Reject templates with unknown fields, bad format specs or path separators."""
    try:
        fields = {f for _, f, _, _ in string.Formatter().parse(template) if f is not None}
        unknown = fields - set(TEMPLATE_FIELDS)
        if unknown:
            raise InvalidParameterError(
                f"Unknown field(s) {sorted(unknown)} in name template. "
                f"Allowed: {', '.join('{' + f + '}' for f in TEMPLATE_FIELDS)}."
            )
        rendered = render_name(template, Path("sample.wav"), 1)
    except (ValueError, IndexError, KeyError) as e:
        raise InvalidParameterError(f"Invalid name template '{template}': {e}") from e
    if not rendered.strip():
        raise InvalidParameterError("Name template produces an empty name.")


_UNSAFE_NAME_CHARS = re.compile(r'[/\\<>:"|?*\x00-\x1f]')


def render_name(template: str, rel: Path, n: int) -> str:
    """Render ``template`` for one file (no extension; the caller adds it)."""
    name = template.format(
        stem=rel.stem,
        ext=rel.suffix.lstrip("."),
        n=n,
        parent=rel.parent.name,
    )
    if _UNSAFE_NAME_CHARS.search(name) or name.strip(". ") == "":
        raise InvalidParameterError(
            f"Name template produced an unsafe file name '{name}' (no folders or characters that are invalid in file names)."
        )
    return name


def validate_affix(value: str, label: str) -> None:
    """Reject a prefix or suffix that could escape the output folder or break a file name."""
    if _UNSAFE_NAME_CHARS.search(value):
        raise InvalidParameterError(
            f"The {label} '{value}' has characters that are not allowed in file names "
            '(no folders, no : * ? " < > |).'
        )


ON_EXISTS_POLICIES = ("rename", "skip", "overwrite")


def normalize_extensions(extensions: Collection[str] | None) -> tuple[str, ...]:
    """Return a validated tuple like ``('.mp3', '.wav')`` (``None`` = all supported)."""
    if extensions is None:
        return SUPPORTED_EXTENSIONS
    out = []
    for ext in extensions:
        e = ext.strip().lower()
        e = e if e.startswith(".") else f".{e}"
        if e not in SUPPORTED_EXTENSIONS:
            raise UnsupportedFormatError(
                f"Unsupported format '{ext}'. Supported: "
                f"{', '.join(x.lstrip('.') for x in SUPPORTED_EXTENSIONS)}."
            )
        out.append(e)
    if not out:
        raise InvalidParameterError("extensions must not be empty.")
    return tuple(dict.fromkeys(out))


def _list_audio_files(
    folder: Path, extensions: tuple[str, ...], recursive: bool, skip_dir: Path | None
) -> list[Path]:
    """List audio files, never following symlinked folders nor entering ``skip_dir``."""
    found: list[Path] = []
    for root, dirs, files in os.walk(folder, followlinks=False):
        root_path = Path(root)
        dirs[:] = sorted(
            d for d in dirs if recursive and (skip_dir is None or (root_path / d) != skip_dir)
        )
        for name in files:
            f = root_path / name
            if f.suffix.lower() in extensions and f.is_file():
                found.append(f)
    return sorted(found, key=lambda p: p.relative_to(folder).as_posix().lower())


def _target_path(
    out_dir: Path,
    rel_name: Path,
    on_exists: str,
    reserved: set[Path],
    probe: Callable[[Path], Path] = lambda p: p,
) -> Path | None:
    """Pick the output path according to the collision policy (None = skip).

    ``probe`` maps a candidate to the file whose existence counts as a collision (batches
    that write several files per input test their first piece).
    """
    target = out_dir / rel_name
    taken = target in reserved
    if not taken and (not probe(target).exists() or on_exists == "overwrite"):
        return target
    if on_exists == "skip" and not taken:
        return None
    stem, suffix = target.stem, target.suffix
    counter = 1
    while probe(target).exists() or target in reserved:
        target = target.with_name(f"{stem}_{counter}{suffix}")
        counter += 1
    return target


#: Below this many files, starting worker processes costs more than it saves.
_MIN_FILES_FOR_AUTO_PARALLEL = 4

#: Automatic mode never starts more workers than this: every worker holds a fully
#: decoded file in memory and the speed-up flattens out after ~8 (see scripts/bench.py).
_MAX_AUTO_JOBS = 8


def _resolve_jobs(jobs: int | None, n_files: int) -> int:
    if jobs is None:
        if n_files < _MIN_FILES_FOR_AUTO_PARALLEL:
            return 1
        return max(1, min((os.cpu_count() or 2) - 1, _MAX_AUTO_JOBS, n_files))
    if jobs < 1:
        raise InvalidParameterError("jobs must be >= 1 (or None for automatic).")
    return min(jobs, max(1, n_files))


@dataclass(frozen=True)
class _Job:
    label: str
    source: Path
    target: Path
    steps: tuple[Step, ...]
    min_duration: float
    bitrate: str | None
    keep_tags: bool


def _process_one(job: _Job) -> tuple[str, str]:
    """Run one file end to end. Returns (status, detail); never raises for file errors."""
    try:
        track = AudioTrack(job.source)
        if job.min_duration and track.duration < job.min_duration:
            return "skipped", f"duration {track.duration:.2f}s < minimum {job.min_duration}s"
        tags = track.read_tags() if job.keep_tags else None
        apply_steps(track, job.steps).save(job.target, bitrate=job.bitrate, tags=tags)
        return "ok", ""
    except Exception as e:  # one bad file must never abort the whole batch
        return "failed", str(e)


@dataclass(frozen=True)
class BatchContext:
    """Validated folders and formats shared by every batch operation."""

    in_path: Path
    out_path: Path
    exts: tuple[str, ...]
    out_ext: str | None


def prepare_batch(
    input_folder: StrPath,
    output_dir: StrPath,
    out_name: str,
    extensions: Collection[str] | None,
    output_format: str | None,
    dry_run: bool,
) -> BatchContext:
    """Validate folders and formats and create the output folder (unless ``dry_run``)."""
    exts = normalize_extensions(extensions)
    out_ext = normalize_extensions([output_format])[0] if output_format else None

    in_path = Path(input_folder or Path.cwd())
    if not in_path.is_dir():
        raise AudioProcessError(f"Input folder not found: {in_path}")
    in_path = in_path.resolve()
    if in_path == Path(in_path.anchor):
        raise AudioProcessError("Refusing to process a filesystem root; choose a subfolder.")
    if not dry_run:
        ensure_ffmpeg()

    out_path = Path(output_dir) if output_dir else in_path / out_name
    if out_path.is_symlink():
        raise AudioProcessError(f"Refusing to write through a symlink: {out_path}")
    out_path = out_path.resolve()
    if out_path == Path(out_path.anchor):
        raise AudioProcessError("Refusing to write into a filesystem root.")
    if out_path.exists() and not out_path.is_dir():
        raise AudioProcessError(f"Output path is not a folder: {out_path}")
    if not dry_run:
        out_path.mkdir(parents=True, exist_ok=True)
    return BatchContext(in_path, out_path, exts, out_ext)


def run_parallel(
    worker: Callable[[T], R],
    items: Sequence[T],
    jobs: int | None,
    desc: str,
    progress: bool,
) -> dict[int, R]:
    """Run ``worker`` over ``items`` (serially or in processes) and return results by index.

    ``worker`` must be a module-level function so it can be pickled.
    """
    workers = _resolve_jobs(jobs, len(items))
    outcomes: dict[int, R] = {}
    if workers == 1:
        for i, item in enumerate(tqdm(items, desc=desc, disable=not progress)):
            outcomes[i] = worker(item)
        return outcomes
    with ProcessPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(worker, item): i for i, item in enumerate(items)}
        try:
            for fut in tqdm(
                as_completed(futures), total=len(futures), desc=desc, disable=not progress
            ):
                outcomes[futures[fut]] = fut.result()
        except BaseException:
            for fut in futures:
                fut.cancel()
            raise
    return outcomes


def process_folder(
    input_folder: StrPath,
    steps: str | Sequence[Step],
    *,
    out_name: str = "processed",
    prefix: str = "",
    suffix: str = "_processed",
    name_template: str | None = None,
    only: Collection[str | os.PathLike[str]] | None = None,
    output_dir: StrPath = None,
    recursive: bool = False,
    output_format: str | None = None,
    extensions: Collection[str] | None = None,
    min_duration: float = 0,
    on_exists: str = "rename",
    jobs: int | None = None,
    bitrate: str | None = None,
    keep_tags: bool = False,
    dry_run: bool = False,
    progress: bool = True,
    desc: str = "Processing Files",
) -> BatchResult:
    """
    Apply a pipeline of operations to every audio file in a folder.

    Args:
        input_folder: Folder to read.
        steps: A pipeline string (``"trim=30,fade=1"``, see ``audioprocess.pipeline``) or a
            list of ``(operation, kwargs)`` steps.
        out_name: Output sub-folder created inside ``input_folder`` (ignored with ``output_dir``).
        prefix: Put before the original name. Outputs are named
            ``<prefix><name><suffix>.<ext>``, e.g. ``kick_faded.wav``.
        suffix: Put after the original name, normally the name of the process
            (``_faded``, ``_looped``...).
        name_template: Names outputs from a template instead of ``prefix``/``suffix``, e.g.
            ``"{stem}_v{n:02d}"``. Fields: ``{stem}``, ``{ext}`` (source extension), ``{n}``
            (1-based position in the batch) and ``{parent}`` (source folder name). The
            extension is added automatically.
        only: Process just these files (they must live inside ``input_folder``).
        output_dir: Write here instead of ``<input_folder>/<out_name>``.
        recursive: Also process sub-folders, mirroring their layout in the output.
        output_format: Convert results to this format/extension (e.g. ``"mp3"``).
        extensions: Restrict input to these extensions (default: all supported).
        min_duration: Skip files shorter than this many seconds.
        on_exists: 'rename' (default, adds _1, _2...), 'skip' or 'overwrite'.
        jobs: Worker processes; ``None`` = automatic, ``1`` = serial.
        bitrate: Bitrate for lossy outputs, e.g. '192k'.
        keep_tags: Copy metadata tags to the outputs.
        dry_run: Only report what would be written; touch nothing.
        progress: Show a progress bar.
        desc: Progress bar label.

    Returns:
        BatchResult: processed / skipped / failed file names (and ``planned`` for dry runs).
    """
    if on_exists not in ON_EXISTS_POLICIES:
        raise InvalidParameterError(f"on_exists must be one of {ON_EXISTS_POLICIES}.")
    pipeline = parse_pipeline(steps) if isinstance(steps, str) else validate_steps(steps)
    if not pipeline:
        raise InvalidParameterError("Pipeline is empty.")
    if name_template is not None:
        validate_name_template(name_template)
    validate_affix(prefix, "prefix")
    validate_affix(suffix, "suffix")
    ctx = prepare_batch(input_folder, output_dir, out_name, extensions, output_format, dry_run)
    in_path, out_path, exts, out_ext = ctx.in_path, ctx.out_path, ctx.exts, ctx.out_ext
    result = BatchResult(output_dir=out_path, dry_run=dry_run)

    # Output names are decided up front, in the parent process, so workers never race.
    pending: list[_Job] = []
    reserved: set[Path] = set()
    candidates = _list_audio_files(in_path, exts, recursive, out_path)
    if only is not None:
        wanted = {Path(f).resolve() for f in only}
        candidates = [f for f in candidates if f.resolve() in wanted]
    result.found = len(candidates)
    for index, file_path in enumerate(candidates, 1):
        rel = file_path.relative_to(in_path)
        label = rel.as_posix()
        ext = out_ext or rel.suffix
        if name_template is not None:
            new_name = f"{render_name(name_template, rel, index)}{ext}"
        else:
            new_name = f"{prefix}{rel.stem}{suffix}{ext}"
        target = _target_path(out_path, rel.with_name(new_name), on_exists, reserved)
        if target is None:
            logger.info("Skipping %s (output exists)", label)
            result.skipped.append(label)
            continue
        reserved.add(target)
        if dry_run:
            result.planned.append(target.relative_to(out_path).as_posix())
            continue
        pending.append(
            _Job(label, file_path, target, tuple(pipeline), min_duration, bitrate, keep_tags)
        )

    if dry_run:
        return result

    outcomes = run_parallel(_process_one, pending, jobs, desc, progress)

    for i, job in enumerate(pending):  # report in input order, whatever finished first
        status, detail = outcomes[i]
        if status == "ok":
            result.processed.append(job.label)
            result.outputs.append(job.target.relative_to(out_path).as_posix())
        elif status == "skipped":
            logger.info("Skipping %s (%s)", job.label, detail)
            result.skipped.append(job.label)
        else:
            logger.warning("Error processing %s: %s", job.label, detail)
            result.failed[job.label] = detail

    return result


_POSITIONS = {"a": "start", "d": "end", "b": "both", "start": "start", "end": "end", "both": "both"}


def normalize_position(position: str) -> str:
    """Map 'a'/'d'/'b' (or start/end/both) to 'start'/'end'/'both'."""
    new_pos = _POSITIONS.get(str(position).lower())
    if new_pos is None:
        raise InvalidParameterError("position must be 'a', 'd' or 'b' (start, end, both).")
    return new_pos


def shuffle_audio(
    input_folder: StrPath,
    min_duration: float = 0,
    max_duration: float = 0,
    num_chunks: int = 8,
    seed: int | None = None,
    on_exists: str = "rename",
    jobs: int | None = None,
    bitrate: str | None = None,
    keep_tags: bool = False,
) -> BatchResult:
    """
    Shuffle audio files in the input folder.

    Args:
        input_folder (str): Path to input folder.
        min_duration (float): Skip files shorter than this (seconds).
        max_duration (float): Maximum duration to process (trim); 0 disables.
        num_chunks (int): Number of chunks for shuffling.
        seed (int | None): Optional seed for a reproducible shuffle.
        on_exists (str): Collision policy for existing outputs: 'rename' (default, adds
            _1, _2...), 'skip' or 'overwrite'.
        jobs (int | None): Worker processes. ``None`` (default) chooses automatically
            (serial for small folders); ``1`` forces serial processing.
        bitrate (str | None): Bitrate for lossy outputs, e.g. '192k'.
        keep_tags (bool): Copy metadata tags (title, artist...) to the output files.

    For recursion, custom output folders, format conversion or dry runs use
    :func:`process_folder`.
    """
    return process_folder(
        input_folder,
        shuffle_steps(max_duration, num_chunks, seed),
        out_name="shuffled",
        suffix="_shuffled",
        desc="Shuffling Files",
        min_duration=min_duration,
        on_exists=on_exists,
        jobs=jobs,
        bitrate=bitrate,
        keep_tags=keep_tags,
    )


def auto_fade(
    input_folder: StrPath,
    max_duration: float = 0,
    fade_duration: float = 1,
    on_exists: str = "rename",
    jobs: int | None = None,
    bitrate: str | None = None,
    keep_tags: bool = False,
) -> BatchResult:
    """
    Apply auto-fade to audio files.

    Args:
        input_folder (str): Path to input folder.
        max_duration (float): Maximum duration (trim); 0 disables.
        fade_duration (float): Duration of fade in/out.
        on_exists (str): Collision policy for existing outputs: 'rename' (default, adds
            _1, _2...), 'skip' or 'overwrite'.
        jobs (int | None): Worker processes. ``None`` (default) chooses automatically
            (serial for small folders); ``1`` forces serial processing.
        bitrate (str | None): Bitrate for lossy outputs, e.g. '192k'.
        keep_tags (bool): Copy metadata tags (title, artist...) to the output files.
    """
    return process_folder(
        input_folder,
        fade_steps(max_duration, fade_duration),
        out_name="faded",
        suffix="_faded",
        desc="Fading Files",
        on_exists=on_exists,
        jobs=jobs,
        bitrate=bitrate,
        keep_tags=keep_tags,
    )


def auto_loop(
    input_folder: StrPath,
    min_duration: float = 0,
    max_duration: float = 0,
    iterations: int = 4,
    fade_duration: float = 1,
    on_exists: str = "rename",
    jobs: int | None = None,
    bitrate: str | None = None,
    keep_tags: bool = False,
) -> BatchResult:
    """
    Loop audio files.

    Args:
        input_folder (str): Input folder path.
        min_duration (float): Skip files shorter than this (seconds).
        max_duration (float): Max duration to trim before looping; 0 disables.
        iterations (int): Number of loops.
        fade_duration (float): Fade duration.
        on_exists (str): Collision policy for existing outputs: 'rename' (default, adds
            _1, _2...), 'skip' or 'overwrite'.
        jobs (int | None): Worker processes. ``None`` (default) chooses automatically
            (serial for small folders); ``1`` forces serial processing.
        bitrate (str | None): Bitrate for lossy outputs, e.g. '192k'.
        keep_tags (bool): Copy metadata tags (title, artist...) to the output files.
    """
    return process_folder(
        input_folder,
        loop_steps(max_duration, iterations, fade_duration),
        out_name="looped",
        suffix="_looped",
        desc="Looping Files",
        min_duration=min_duration,
        on_exists=on_exists,
        jobs=jobs,
        bitrate=bitrate,
        keep_tags=keep_tags,
    )


def add_silence(
    input_folder: StrPath,
    silence_duration: float,
    position: str,
    on_exists: str = "rename",
    jobs: int | None = None,
    bitrate: str | None = None,
    keep_tags: bool = False,
) -> BatchResult:
    """
    Add silence to audio files.

    Args:
        input_folder (str): Input folder path.
        silence_duration (float): Silence duration in seconds.
        position (str): 'a' (start), 'd' (end), 'b' (both); 'start'/'end'/'both' also work.
        on_exists (str): Collision policy for existing outputs: 'rename' (default, adds
            _1, _2...), 'skip' or 'overwrite'.
        jobs (int | None): Worker processes. ``None`` (default) chooses automatically
            (serial for small folders); ``1`` forces serial processing.
        bitrate (str | None): Bitrate for lossy outputs, e.g. '192k'.
        keep_tags (bool): Copy metadata tags (title, artist...) to the output files.
    """
    return process_folder(
        input_folder,
        silence_steps(silence_duration, normalize_position(position)),
        out_name="silenced",
        suffix="_silenced",
        desc="Adding Silence",
        on_exists=on_exists,
        jobs=jobs,
        bitrate=bitrate,
        keep_tags=keep_tags,
    )
