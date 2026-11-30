"""
Audio Process Tool
------------------
CLI interface for the audioprocess package.

Author: CeleroLab
License: MIT
"""

import argparse
import logging
import os
import sys
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any

if sys.version_info >= (3, 11):
    import tomllib
else:  # Python 3.10
    import tomli as tomllib

from . import __version__
from .analysis import format_table, inspect_folder, to_json
from .combine import concat_folder, split_folder
from .config import (
    config_path,
    load_config,
    load_config_or_warn,
    reset_config,
    set_value,
    unset_value,
)
from .exceptions import AudioProcessError, InvalidParameterError
from .pipeline import (
    Step,
    describe_operations,
    fade_steps,
    loop_steps,
    parse_pipeline,
    shuffle_steps,
    silence_steps,
)
from .processing import (
    ON_EXISTS_POLICIES,
    BatchResult,
    normalize_position,
    process_folder,
)
from .watch import watch_folder


def print_summary(result: BatchResult) -> None:
    print(
        f"Done: {len(result.processed)} processed, {len(result.skipped)} skipped, "
        f"{len(result.failed)} failed. Output: {result.output_dir}"
    )
    for name, reason in result.failed.items():
        print(f"  - {name}: {reason}")


def main_menu() -> None:
    """Open the interactive menu (see :mod:`audioprocess.tui`)."""
    from .tui import run_menu

    run_menu()


# --------------------------------------------------------------------------- #
# Non-interactive command line
# --------------------------------------------------------------------------- #

#: Per-command output folder and file-name suffix (the same names the interactive menu uses).
_COMMAND_OUTPUT = {
    "fade": ("faded", "_faded", "Fading Files"),
    "loop": ("looped", "_looped", "Looping Files"),
    "shuffle": ("shuffled", "_shuffled", "Shuffling Files"),
    "silence": ("silenced", "_silenced", "Adding Silence"),
    "run": ("processed", "_processed", "Processing Files"),
    "watch": ("watched", "_processed", "Watching"),
}

#: Keys allowed in a preset file and the Python type each must have.
_PRESET_KEYS: dict[str, type | tuple[type, ...]] = {
    "pipeline": str,
    "prefix": str,
    "suffix": str,
    "name": str,
    "output_format": str,
    "bitrate": str,
    "keep_tags": bool,
    "recursive": bool,
    "on_exists": str,
    "jobs": int,
    "min_duration": (int, float),
}


def load_preset(path: str | os.PathLike[str]) -> dict[str, Any]:
    """Read and validate a TOML preset file (see README for the format)."""
    preset_path = Path(path)
    if not preset_path.is_file():
        raise InvalidParameterError(f"Preset file not found: {preset_path}")
    try:
        with open(preset_path, "rb") as fh:
            data = tomllib.load(fh)
    except tomllib.TOMLDecodeError as e:
        raise InvalidParameterError(f"Invalid preset file {preset_path}: {e}") from e
    unknown = set(data) - set(_PRESET_KEYS)
    if unknown:
        raise InvalidParameterError(
            f"Unknown preset key(s) {sorted(unknown)}. Allowed: {sorted(_PRESET_KEYS)}."
        )
    for key, value in data.items():
        expected = _PRESET_KEYS[key]
        if isinstance(value, bool) and expected is not bool:
            raise InvalidParameterError(f"Preset key '{key}' has the wrong type.")
        if not isinstance(value, expected):
            raise InvalidParameterError(f"Preset key '{key}' has the wrong type.")
    return data


def _common_options(
    with_name_and_min: bool = True, with_jobs: bool = True, with_dry_run: bool = True
) -> argparse.ArgumentParser:
    c = argparse.ArgumentParser(add_help=False)
    c.add_argument("folder", nargs="?", default=".", help="input folder (default: current)")
    g = c.add_argument_group("batch options")
    g.add_argument("-o", "--output", metavar="DIR", help="write results here")
    g.add_argument(
        "-r", "--recursive", action="store_true", default=None, help="include sub-folders"
    )
    g.add_argument("--format", metavar="EXT", help="convert results to this format (mp3, wav...)")
    if with_name_and_min:
        g.add_argument("--name", metavar="TEMPLATE", help='name outputs, e.g. "{stem}_v{n:02d}"')
    g.add_argument("--extensions", metavar="LIST", help="only read these, e.g. mp3,wav")
    g.add_argument("--bitrate", metavar="RATE", help="lossy bitrate, e.g. 192k")
    g.add_argument("--keep-tags", action="store_true", default=None, help="copy title/artist tags")
    if with_name_and_min:
        g.add_argument("--min-duration", type=float, metavar="SEC", help="skip shorter files")
    if with_jobs:
        g.add_argument("--jobs", type=int, metavar="N", help="worker processes (default: auto)")
    g.add_argument("--on-exists", choices=ON_EXISTS_POLICIES, help="default: rename")
    if with_dry_run:
        g.add_argument(
            "--dry-run", action="store_true", help="show what would be written, change nothing"
        )
    v = c.add_mutually_exclusive_group()
    v.add_argument("-q", "--quiet", action="store_true", help="only print errors")
    v.add_argument("-v", "--verbose", action="store_true", help="also print skipped files")
    return c


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="audioprocess",
        description="Batch audio processing. Run without a command for the interactive menu.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command", metavar="command")
    common = _common_options()

    sub.add_parser("menu", help="interactive menu (default)")
    sub.add_parser("ops", help="list the operations usable in pipelines")

    p = sub.add_parser("fade", parents=[common], help="fade in/out (and optionally trim)")
    p.add_argument("--duration", type=float, default=1.0, help="fade seconds (default 1)")
    p.add_argument("--max-duration", type=float, default=0, help="trim to this length (0 = off)")

    p = sub.add_parser("loop", parents=[common], help="repeat each file")
    p.add_argument("--iterations", type=int, default=4, help="repetitions (default 4)")
    p.add_argument("--fade", type=float, default=1.0, help="final fade seconds (default 1)")
    p.add_argument("--max-duration", type=float, default=0, help="trim before looping")
    p.add_argument("--crossfade", type=float, help="blend repetitions together (seconds)")

    p = sub.add_parser("shuffle", parents=[common], help="cut into chunks and reorder")
    p.add_argument("--chunks", type=int, default=8, help="number of chunks (default 8)")
    p.add_argument("--max-duration", type=float, default=0, help="trim before shuffling")
    p.add_argument("--seed", type=int, help="reproducible shuffle")

    p = sub.add_parser("silence", parents=[common], help="add silence")
    p.add_argument("--duration", type=float, required=True, help="silence seconds")
    p.add_argument(
        "--position", default="end", metavar="POS", help="start|end|both (or a|d|b); default end"
    )

    p = sub.add_parser("run", parents=[common], help="run a pipeline or a preset file")
    p.add_argument("--pipeline", metavar="TEXT", help='e.g. "trim=30,fade=1,loop=4"')
    p.add_argument("--preset", metavar="FILE", help="TOML file with pipeline and options")
    p.add_argument("--suffix", help="text added after the name (default _processed)")
    p.add_argument("--prefix", help="text added before the name (default none)")
    split_common = _common_options(with_name_and_min=False)
    p = sub.add_parser("split", parents=[split_common], help="cut each file at its silences")
    p.add_argument("--threshold", type=float, default=-45.0, help="silence level in dBFS (-45)")
    p.add_argument(
        "--min-silence", type=float, default=0.5, help="shortest silence to cut at (0.5 s)"
    )
    p.add_argument(
        "--keep-silence", type=float, default=0.1, help="silence kept on each piece (0.1 s)"
    )
    p.add_argument(
        "--min-length", type=float, default=0.3, help="drop pieces shorter than this (0.3 s)"
    )
    p.add_argument("--pipeline", metavar="TEXT", help="also apply these steps to every piece")

    concat_common = _common_options(with_name_and_min=False, with_jobs=False)
    p = sub.add_parser("concat", parents=[concat_common], help="join all files into one")
    p.add_argument("--name", default="joined", help="name of the result without extension")
    p.add_argument("--crossfade", type=float, default=0.0, help="blend files together (seconds)")
    p.add_argument("--gap", type=float, default=0.0, help="silence between files (seconds)")
    p.add_argument("--order", choices=("name", "date"), default="name", help="file order")
    watch_common = _common_options(with_dry_run=False)
    p = sub.add_parser("watch", parents=[watch_common], help="process files as they arrive")
    p.add_argument("--pipeline", metavar="TEXT", help='e.g. "trim_silence,normalize"')
    p.add_argument("--preset", metavar="FILE", help="TOML file with pipeline and options")
    p.add_argument("--suffix", help="text added after the name (default _processed)")
    p.add_argument("--prefix", help="text added before the name (default none)")
    p.add_argument("--interval", type=float, default=2.0, help="seconds between checks (2)")
    p.add_argument(
        "--include-existing", action="store_true", help="also process files already there"
    )
    p.add_argument(
        "--max-cycles", type=int, metavar="N", help="stop after N checks (default: never)"
    )
    p = sub.add_parser("inspect", help="report duration, loudness, clipping and silence")
    p.add_argument("folder", nargs="?", default=".", help="folder to analyse (default: current)")
    p.add_argument("-r", "--recursive", action="store_true", help="include sub-folders")
    p.add_argument("--extensions", metavar="LIST", help="only read these, e.g. mp3,wav")
    p.add_argument("--quick", action="store_true", help="metadata only, no decoding (instant)")
    p.add_argument("--json", action="store_true", help="machine-readable output")
    p.add_argument("--jobs", type=int, metavar="N", help="worker processes (default: auto)")
    p.add_argument("-q", "--quiet", action="store_true", help="no progress bar")
    p = sub.add_parser("config", help="show or change the saved defaults")
    actions = p.add_subparsers(dest="config_command", metavar="action", required=True)
    actions.add_parser("path", help="print where the settings file is")
    actions.add_parser("show", help="print the saved settings")
    q = actions.add_parser("set", help="save a default, e.g. config set on_exists skip")
    q.add_argument("key")
    q.add_argument("value")
    q = actions.add_parser("unset", help="forget one saved default")
    q.add_argument("key")
    actions.add_parser("reset", help="delete all saved defaults")
    return parser


def _pick(*values: Any, default: Any = None) -> Any:
    for v in values:
        if v is not None:
            return v
    return default


def _steps_for(args: argparse.Namespace, preset: dict[str, Any]) -> list[Step]:
    cmd = args.command
    if cmd == "fade":
        return fade_steps(args.max_duration, args.duration)
    if cmd == "loop":
        return loop_steps(args.max_duration, args.iterations, args.fade, args.crossfade)
    if cmd == "shuffle":
        return shuffle_steps(args.max_duration, args.chunks, args.seed)
    if cmd == "silence":
        return silence_steps(args.duration, normalize_position(args.position))
    text = _pick(args.pipeline, preset.get("pipeline"))
    if text is None:
        raise InvalidParameterError("'run' needs --pipeline or a --preset with a 'pipeline' key.")
    return parse_pipeline(text)


def print_report(result: BatchResult, quiet: bool = False) -> None:
    if result.dry_run:
        if not quiet:
            print(f"Dry run: {len(result.planned)} file(s) would be written to {result.output_dir}")
            for name in result.planned:
                print(f"  {name}")
            if result.skipped:
                print(f"  ({len(result.skipped)} skipped: output already exists)")
        return
    if not quiet:
        print_summary(result)
    elif result.failed:
        for name, reason in result.failed.items():
            print(f"{name}: {reason}", file=sys.stderr)


def _batch_kwargs(
    args: argparse.Namespace, preset: dict[str, Any], cfg: dict[str, Any]
) -> dict[str, Any]:
    """Options shared by ``run`` and ``watch``: flag > preset > saved settings > default."""
    out_name, default_suffix, _ = _COMMAND_OUTPUT[args.command]
    prefix = _pick(getattr(args, "prefix", None), preset.get("prefix"))
    suffix = _pick(getattr(args, "suffix", None), preset.get("suffix"))
    if suffix is None:
        # Results are named <name><suffix>; a prefix given on its own keeps the old
        # <prefix><name> naming instead of getting a suffix as well.
        suffix = "" if prefix else default_suffix
    return {
        "out_name": out_name,
        "prefix": prefix or "",
        "suffix": suffix,
        "name_template": _pick(args.name, preset.get("name")),
        "output_dir": args.output,
        "recursive": bool(
            _pick(args.recursive, preset.get("recursive"), cfg.get("recursive"), default=False)
        ),
        "output_format": _pick(args.format, preset.get("output_format"), cfg.get("output_format")),
        "extensions": _extensions(args),
        "min_duration": _pick(args.min_duration, preset.get("min_duration"), default=0),
        "on_exists": _pick(
            args.on_exists, preset.get("on_exists"), cfg.get("on_exists"), default="rename"
        ),
        "jobs": _pick(args.jobs, preset.get("jobs"), cfg.get("jobs")),
        "bitrate": _pick(args.bitrate, preset.get("bitrate"), cfg.get("bitrate")),
        "keep_tags": bool(
            _pick(args.keep_tags, preset.get("keep_tags"), cfg.get("keep_tags"), default=False)
        ),
    }


def run_command(args: argparse.Namespace) -> int:
    preset = load_preset(args.preset) if getattr(args, "preset", None) else {}
    cfg = load_config_or_warn()
    result = process_folder(
        args.folder,
        _steps_for(args, preset),
        **_batch_kwargs(args, preset, cfg),
        dry_run=args.dry_run,
        progress=not args.quiet and not args.dry_run,
        desc=_COMMAND_OUTPUT[args.command][2],
    )
    print_report(result, quiet=args.quiet)
    return 0 if result.ok else 1


def run_config(args: argparse.Namespace) -> int:
    action = args.config_command
    if action == "path":
        print(config_path())
    elif action == "show":
        values = load_config()
        if not values:
            print(f"No saved settings. (file: {config_path()})")
        for key, value in values.items():
            print(f"{key} = {value}")
    elif action == "set":
        set_value(args.key, args.value)
        print(f"Saved {args.key} = {load_config()[args.key]}")
    elif action == "unset":
        unset_value(args.key)
        print(f"Removed {args.key}")
    else:
        print("Settings deleted." if reset_config() else "There were no saved settings.")
    return 0


def run_watch(args: argparse.Namespace) -> int:
    preset = load_preset(args.preset) if getattr(args, "preset", None) else {}
    cfg = load_config_or_warn()
    steps = _steps_for(args, preset)
    totals = {"ok": 0, "failed": 0}

    def report(result: BatchResult) -> None:
        stamp = time.strftime("%H:%M:%S")
        totals["ok"] += len(result.processed)
        totals["failed"] += len(result.failed)
        if args.quiet and not result.failed:
            return
        for name, out in zip(result.processed, result.outputs, strict=False):
            if not args.quiet:
                print(f"[{stamp}] {name} -> {out}")
        for name, reason in result.failed.items():
            print(f"[{stamp}] {name}: {reason}", file=sys.stderr)

    if not args.quiet:
        print(f"Watching {Path(args.folder).resolve()} every {args.interval:g}s (Ctrl+C to stop)")
    try:
        watch_folder(
            args.folder,
            steps,
            interval=args.interval,
            include_existing=args.include_existing,
            max_cycles=args.max_cycles,
            on_result=report,
            **_batch_kwargs(args, preset, cfg),
        )
    except KeyboardInterrupt:
        pass
    if not args.quiet:
        print(f"Stopped. {totals['ok']} processed, {totals['failed']} failed.")
    return 0 if totals["failed"] == 0 else 1


def _extensions(args: argparse.Namespace) -> list[str] | None:
    return [e for e in args.extensions.split(",") if e.strip()] if args.extensions else None


def _print_multi_report(result: BatchResult, quiet: bool) -> None:
    """Report for operations that write several files per input or one file for many inputs."""
    if result.dry_run:
        print_report(result, quiet)
        return
    if not quiet:
        print_summary(result)
        for name in result.outputs[:10]:
            print(f"  wrote {name}")
        if len(result.outputs) > 10:
            print(f"  ... and {len(result.outputs) - 10} more")
    elif result.failed:
        for name, reason in result.failed.items():
            print(f"{name}: {reason}", file=sys.stderr)


def run_split(args: argparse.Namespace) -> int:
    cfg = load_config_or_warn()
    result = split_folder(
        args.folder,
        threshold=args.threshold,
        min_silence=args.min_silence,
        keep_silence=args.keep_silence,
        min_length=args.min_length,
        steps=args.pipeline,
        output_dir=args.output,
        recursive=bool(_pick(args.recursive, cfg.get("recursive"), default=False)),
        output_format=_pick(args.format, cfg.get("output_format")),
        extensions=_extensions(args),
        on_exists=_pick(args.on_exists, cfg.get("on_exists"), default="rename"),
        jobs=_pick(args.jobs, cfg.get("jobs")),
        bitrate=_pick(args.bitrate, cfg.get("bitrate")),
        keep_tags=bool(_pick(args.keep_tags, cfg.get("keep_tags"), default=False)),
        dry_run=args.dry_run,
        progress=not args.quiet and not args.dry_run,
    )
    _print_multi_report(result, args.quiet)
    return 0 if result.ok else 1


def run_concat(args: argparse.Namespace) -> int:
    cfg = load_config_or_warn()
    result = concat_folder(
        args.folder,
        name=args.name,
        crossfade=args.crossfade,
        gap=args.gap,
        order=args.order,
        output_dir=args.output,
        recursive=bool(_pick(args.recursive, cfg.get("recursive"), default=False)),
        output_format=_pick(args.format, cfg.get("output_format")),
        extensions=_extensions(args),
        on_exists=_pick(args.on_exists, cfg.get("on_exists"), default="rename"),
        bitrate=_pick(args.bitrate, cfg.get("bitrate")),
        keep_tags=bool(_pick(args.keep_tags, cfg.get("keep_tags"), default=False)),
        dry_run=args.dry_run,
        progress=not args.quiet and not args.dry_run,
    )
    _print_multi_report(result, args.quiet)
    return 0 if result.ok else 1


def run_inspect(args: argparse.Namespace) -> int:
    reports = inspect_folder(
        args.folder,
        recursive=args.recursive,
        extensions=_extensions(args),
        quick=args.quick,
        jobs=args.jobs,
        progress=not args.quiet and not args.json,
    )
    print(to_json(reports) if args.json else format_table(reports, quick=args.quick))
    return 1 if any(r.error for r in reports) else 0


COMMANDS = {"watch": run_watch, "inspect": run_inspect, "split": run_split, "concat": run_concat}


def main(argv: Sequence[str] | None = None) -> int:
    """Entry point. Returns a process exit code: 0 ok, 1 errors, 2 bad usage."""
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command in (None, "menu"):
        main_menu()
        return 0
    if args.command == "ops":
        for usage, summary in describe_operations():
            print(f"{usage:<34} {summary}")
        return 0

    if args.command == "config":
        try:
            return run_config(args)
        except AudioProcessError as e:
            print(f"Error: {e}", file=sys.stderr)
            return 1

    level = (
        logging.ERROR
        if args.quiet
        else logging.INFO
        if getattr(args, "verbose", False)
        else logging.WARNING
    )
    logging.basicConfig(level=level, format="%(message)s")
    try:
        return COMMANDS.get(args.command, run_command)(args)
    except AudioProcessError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nCancelled.", file=sys.stderr)
        return 130
