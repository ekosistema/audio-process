"""
Watch a folder and process audio files as they arrive (``audioprocess watch``).

The folder is polled (no extra dependency, works on every OS and on network drives). A file is
processed only once it is *stable*: its size and modification time are identical on two
consecutive checks, so a file that is still being copied or recorded is left alone.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Collection, Sequence
from pathlib import Path

from .exceptions import InvalidParameterError
from .pipeline import Step, parse_pipeline, validate_steps
from .processing import (
    ON_EXISTS_POLICIES,
    BatchResult,
    StrPath,
    _list_audio_files,
    normalize_extensions,
    prepare_batch,
    process_folder,
    validate_name_template,
)

logger = logging.getLogger(__name__)

Signature = tuple[int, int]  # (size in bytes, modification time in ns)


def _signature(path: Path) -> Signature | None:
    try:
        stat = path.stat()
    except OSError:  # the file vanished between listing and stat
        return None
    return stat.st_size, stat.st_mtime_ns


def watch_folder(
    input_folder: StrPath,
    steps: str | Sequence[Step],
    *,
    interval: float = 2.0,
    include_existing: bool = False,
    max_cycles: int | None = None,
    stop: Callable[[], bool] | None = None,
    sleep: Callable[[float], None] = time.sleep,
    on_result: Callable[[BatchResult], None] | None = None,
    out_name: str = "watched",
    prefix: str = "",
    suffix: str = "_processed",
    name_template: str | None = None,
    output_dir: StrPath = None,
    recursive: bool = False,
    output_format: str | None = None,
    extensions: Collection[str] | None = None,
    min_duration: float = 0,
    on_exists: str = "rename",
    jobs: int | None = 1,
    bitrate: str | None = None,
    keep_tags: bool = False,
) -> list[BatchResult]:
    """
    Process files that appear in (or change inside) a folder until stopped.

    Args:
        interval: Seconds between checks. A new file waits for one more check before being
            processed, so detection takes between one and two intervals.
        include_existing: Also process the files that are already there when watching starts
            (by default they are ignored).
        max_cycles: Stop after this many checks (mainly for tests); ``None`` = until stopped.
        stop: Called after every check; return ``True`` to stop.
        sleep: Replaceable for tests.
        on_result: Called with the :class:`BatchResult` of every processed group of files.

    The remaining arguments are those of :func:`process_folder`. A file that is modified after
    it was processed is processed again (``on_exists`` decides about the name). A file that fails
    is reported once and not retried until it changes.

    Returns:
        One BatchResult per group of files that was processed.

    Raises:
        InvalidParameterError: If ``interval`` is not positive.
    """
    if interval <= 0:
        raise InvalidParameterError("interval must be > 0.")
    # Fail now, not when the first file arrives hours later.
    if on_exists not in ON_EXISTS_POLICIES:
        raise InvalidParameterError(f"on_exists must be one of {ON_EXISTS_POLICIES}.")
    steps = parse_pipeline(steps) if isinstance(steps, str) else validate_steps(steps)
    if not steps:
        raise InvalidParameterError("Pipeline is empty.")
    if name_template is not None:
        validate_name_template(name_template)
    exts = normalize_extensions(extensions)
    # Validate folders and formats once, up front, and find the output folder to ignore.
    ctx = prepare_batch(input_folder, output_dir, out_name, extensions, output_format, True)

    done: dict[Path, Signature] = {}
    seen: dict[Path, Signature] = {}
    results: list[BatchResult] = []

    def scan() -> dict[Path, Signature]:
        found: dict[Path, Signature] = {}
        for path in _list_audio_files(ctx.in_path, exts, recursive, ctx.out_path):
            sig = _signature(path)
            if sig is not None:
                found[path] = sig
        return found

    if not include_existing:
        done.update(scan())

    cycles = 0
    while True:
        current = scan()
        ready = [
            path
            for path, sig in current.items()
            if seen.get(path) == sig and done.get(path) != sig  # stable, and not handled yet
        ]
        seen = current
        if ready:
            result = process_folder(
                ctx.in_path,
                steps,
                out_name=out_name,
                prefix=prefix,
                suffix=suffix,
                name_template=name_template,
                only=ready,
                output_dir=output_dir,
                recursive=recursive,
                output_format=output_format,
                extensions=extensions,
                min_duration=min_duration,
                on_exists=on_exists,
                jobs=jobs,
                bitrate=bitrate,
                keep_tags=keep_tags,
                progress=False,
            )
            for path in ready:
                done[path] = current[path]
            results.append(result)
            if on_result is not None:
                on_result(result)
        cycles += 1
        if (max_cycles is not None and cycles >= max_cycles) or (stop is not None and stop()):
            return results
        sleep(interval)
