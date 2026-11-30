"""
Interactive menu (text user interface).

Design rules (see docs/decisions.md):

* Every prompt shows its default in brackets; Enter accepts it, ``?`` explains it,
  ``q`` cancels the action and returns to the menu.
* Input is validated and re-asked, never silently accepted.
* On a real terminal the screen is redrawn in place: every screen replaces the previous one and shows
  only what is relevant, and results wait for Enter before the menu comes back. Piped output, ``TERM=dumb``
  and ``AUDIOPROCESS_NO_CLEAR`` keep the plain, scrolling output.
* Nothing is written before a preview ("Found N files ...") and a confirmation.
* After each run the equivalent non-interactive command is printed, so the menu teaches the CLI.
* Colour is decoration only: it is off when ``NO_COLOR`` is set, ``TERM=dumb`` or output is not
  a terminal, and the text reads the same without it.
* The header frame uses box-drawing characters when the output encoding can show them and
  falls back to plain ASCII otherwise (or when ``AUDIOPROCESS_ASCII`` is set, e.g. for screen
  readers). Everything else is always ASCII.
* No extra dependencies: standard library only.
"""

from __future__ import annotations

import logging
import os
import shlex
import shutil
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, TextIO

from . import __version__
from .analysis import format_table, inspect_folder
from .combine import concat_folder, split_folder
from .config import config_path, load_config_or_warn, reset_config, save_config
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
    _UNSAFE_NAME_CHARS,
    ON_EXISTS_POLICIES,
    BatchResult,
    normalize_position,
    process_folder,
)
from .utils import SUPPORTED_EXTENSIONS

OUTPUT_FORMATS = tuple(e.lstrip(".") for e in SUPPORTED_EXTENSIONS if e not in (".aif",))

# --------------------------------------------------------------------------- #
# Colour
# --------------------------------------------------------------------------- #


def _enable_windows_ansi() -> bool:
    """Turn on ANSI escape handling in the Windows console (no-op elsewhere)."""
    if sys.platform != "win32":
        return True
    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32
        handle = kernel32.GetStdHandle(-11)
        mode = ctypes.c_uint32()
        if not kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
            return False
        return bool(kernel32.SetConsoleMode(handle, mode.value | 0x0004))
    except Exception:
        return False


def color_enabled(stream: TextIO | None = None) -> bool:
    """Colour only on a real terminal, honouring NO_COLOR and TERM=dumb."""
    stream = stream or sys.stdout
    if os.environ.get("NO_COLOR") or os.environ.get("TERM") == "dumb":
        return False
    if not hasattr(stream, "isatty") or not stream.isatty():
        return False
    return _enable_windows_ansi()


class Style:
    """Tiny ANSI helper; every method returns the text unchanged when disabled."""

    def __init__(self, enabled: bool) -> None:
        self.enabled = enabled

    def _wrap(self, code: str, text: str) -> str:
        return f"\033[{code}m{text}\033[0m" if self.enabled else text

    def bold(self, text: str) -> str:
        return self._wrap("1", text)

    def dim(self, text: str) -> str:
        return self._wrap("2", text)

    def green(self, text: str) -> str:
        return self._wrap("32", text)

    def yellow(self, text: str) -> str:
        return self._wrap("33", text)

    def red(self, text: str) -> str:
        return self._wrap("31", text)

    def cyan(self, text: str) -> str:
        return self._wrap("36", text)

    def magenta_bold(self, text: str) -> str:
        return self._wrap("1;35", text)

    def title(self, text: str) -> str:
        return self._wrap("1;97", text)


# --------------------------------------------------------------------------- #
# Header, frames and credits
# --------------------------------------------------------------------------- #

TAGLINE = "Batch process audio files with confidence"
CREDIT_NAME = "CeleroLab"
CREDIT_URL = "https://celerolab.com"
BANNER_WIDTH = 62
BOX_WIDTH = 52


@dataclass(frozen=True)
class Glyphs:
    """Characters used to draw frames and rules."""

    top_left: str
    top_right: str
    bottom_left: str
    bottom_right: str
    horizontal: str
    vertical: str
    rule: str
    dash: str


UNICODE_GLYPHS = Glyphs(
    "\u2554", "\u2557", "\u255a", "\u255d", "\u2550", "\u2551", "\u2500", "\u2014"
)
ASCII_GLYPHS = Glyphs("+", "+", "+", "+", "=", "|", "-", "-")


def _encodable(text: str, encoding: str) -> bool:
    try:
        text.encode(encoding)
    except (UnicodeEncodeError, LookupError):
        return False
    return True


def glyphs_for(stream: TextIO | None = None) -> Glyphs:
    """Box-drawing characters if the output can show them, plain ASCII otherwise."""
    if os.environ.get("AUDIOPROCESS_ASCII"):
        return ASCII_GLYPHS
    encoding = getattr(stream or sys.stdout, "encoding", None) or "ascii"
    frame = "".join(v for k, v in vars(UNICODE_GLYPHS).items() if k != "dash")
    if not _encodable(frame, encoding):
        return ASCII_GLYPHS
    # The em dash is missing from some code pages (cp437/cp850) that do have the frame.
    if not _encodable(UNICODE_GLYPHS.dash, encoding):
        return replace(UNICODE_GLYPHS, dash="-")
    return UNICODE_GLYPHS


def _centered(text: str, width: int) -> tuple[str, str]:
    left = max(0, (width - len(text)) // 2)
    return " " * left, " " * max(0, width - len(text) - left)


def banner_lines(style: Style, glyphs: Glyphs, columns: int | None = None) -> list[str]:
    """The framed program header (a plain two-line title when the terminal is too narrow)."""
    columns = columns or shutil.get_terminal_size((80, 24)).columns
    title = f"Audio Process v{__version__}"
    width = min(BANNER_WIDTH, columns - 2)
    if width < len(TAGLINE) + 4:
        return [style.title(title), style.dim(TAGLINE)]
    frame = style.cyan
    lines = [frame(glyphs.top_left + glyphs.horizontal * width + glyphs.top_right)]
    for text, fmt in ((title, style.title), (TAGLINE, style.dim)):
        before, after = _centered(text, width)
        lines.append(frame(glyphs.vertical) + before + fmt(text) + after + frame(glyphs.vertical))
    lines.append(frame(glyphs.bottom_left + glyphs.horizontal * width + glyphs.bottom_right))
    return lines


def box_lines(title: str, style: Style, glyphs: Glyphs) -> list[str]:
    """A small framed title for each screen."""
    frame = style.cyan
    padding = " " * max(0, BOX_WIDTH - 2 - len(title))
    return [
        frame(glyphs.top_left + glyphs.horizontal * BOX_WIDTH + glyphs.top_right),
        frame(glyphs.vertical) + "  " + style.title(title) + padding + frame(glyphs.vertical),
        frame(glyphs.bottom_left + glyphs.horizontal * BOX_WIDTH + glyphs.bottom_right),
    ]


def credit_lines(style: Style, glyphs: Glyphs) -> list[str]:
    """Footer crediting the maintainers."""
    return [
        "  " + style.dim(glyphs.rule * 53),
        "  " + style.dim(f"Maintained by {CREDIT_NAME} {glyphs.dash} {CREDIT_URL}"),
    ]


def print_box(title: str, style: Style) -> None:
    for line in box_lines(title, style, glyphs_for(sys.stdout)):
        print(line)


# --------------------------------------------------------------------------- #
# Sticky screens
# --------------------------------------------------------------------------- #

#: Clear the screen and move the cursor home (the scrollback is left alone).
CLEAR_SCREEN = "\033[2J\033[H"
CANCELLED_NOTICE = "Cancelled. Nothing was written."

_sticky = False  # set by run_menu: redraw in place instead of printing screen after screen


def sticky_supported() -> bool:
    """Redraw in place only on a real, interactive terminal that understands ANSI codes."""
    if os.environ.get("AUDIOPROCESS_NO_CLEAR") or os.environ.get("TERM") == "dumb":
        return False
    for stream in (sys.stdin, sys.stdout):
        isatty = getattr(stream, "isatty", None)
        if isatty is None or not isatty():
            return False
    return _enable_windows_ansi()


def _clear() -> None:
    if _sticky:
        sys.stdout.write(CLEAR_SCREEN)
        sys.stdout.flush()


def _begin_screen(style: Style) -> None:
    """Start a screen: clear it and redraw the header when sticky, else leave a blank line."""
    if _sticky:
        _clear()
        for line in banner_lines(style, glyphs_for(sys.stdout)):
            print(line)
    print()


def _pause(style: Style) -> None:
    """Let the user read a result before the next screen replaces it."""
    if _sticky:
        input(style.dim("\n  Press Enter to go back to the menu... "))


# --------------------------------------------------------------------------- #
# Prompts
# --------------------------------------------------------------------------- #


class Cancelled(Exception):
    """The user typed ``q`` (or pressed Ctrl+C) inside an action."""


def _read(prompt: str) -> str:
    text = input(prompt).strip()
    if text.lower() in {"q", "quit", "cancel"}:
        raise Cancelled
    return text


def _fmt_number(value: float) -> str:
    return f"{value:g}"


def _ask_number(
    label: str,
    default: float,
    parse: Callable[[str], float],
    kind: str,
    minimum: float | None,
    maximum: float | None,
    help_text: str,
    style: Style,
) -> float:
    if minimum is not None and maximum is not None:
        rule = f"{kind} between {_fmt_number(minimum)} and {_fmt_number(maximum)}"
    elif minimum is not None:
        rule = f"{kind} of at least {_fmt_number(minimum)}"
    else:
        rule = kind
    while True:
        text = _read(f"  {label} [{_fmt_number(default)}]: ")
        if text == "":
            return default
        if text == "?":
            print(
                style.dim(
                    f"    {help_text or 'Enter ' + rule + '.'} (Enter = {_fmt_number(default)})"
                )
            )
            continue
        try:
            value = parse(text)
        except ValueError:
            print(style.red(f"    Please enter a {rule}."))
            continue
        if (minimum is not None and value < minimum) or (maximum is not None and value > maximum):
            print(style.red(f"    Please enter a {rule}."))
            continue
        return value


def ask_float(
    label: str,
    default: float,
    *,
    minimum: float | None = None,
    maximum: float | None = None,
    help_text: str = "",
    style: Style | None = None,
) -> float:
    return _ask_number(
        label, default, float, "number", minimum, maximum, help_text, style or Style(False)
    )


def ask_int(
    label: str,
    default: int,
    *,
    minimum: int | None = None,
    maximum: int | None = None,
    help_text: str = "",
    style: Style | None = None,
) -> int:
    return int(
        _ask_number(
            label, default, int, "whole number", minimum, maximum, help_text, style or Style(False)
        )
    )


def ask_choice(
    label: str,
    choices: tuple[str, ...],
    default: str,
    *,
    aliases: dict[str, str] | None = None,
    help_text: str = "",
    style: Style | None = None,
) -> str:
    """Pick one of ``choices`` by full name, unique prefix or alias."""
    style = style or Style(False)
    aliases = aliases or {}
    while True:
        text = _read(f"  {label} ({'/'.join(choices)}) [{default}]: ").lower()
        if text == "":
            return default
        if text == "?":
            print(style.dim(f"    {help_text or 'Choose one of: ' + ', '.join(choices)}."))
            continue
        if text in choices:
            return text
        if text in aliases:
            return aliases[text]
        matches = [c for c in choices if c.startswith(text)]
        if len(matches) == 1:
            return matches[0]
        print(style.red(f"    Please choose one of: {', '.join(choices)}."))


def ask_yes_no(label: str, default: bool = True) -> bool:
    hint = "Y/n" if default else "y/N"
    while True:
        text = _read(f"  {label} [{hint}]: ").lower()
        if text == "":
            return default
        if text in ("y", "yes"):
            return True
        if text in ("n", "no"):
            return False
        print("    Please answer y or n.")


def ask_folder(current: Path, style: Style | None = None) -> Path:
    style = style or Style(False)
    while True:
        text = _read(f"  Folder [{current}]: ")
        if text == "":
            candidate = current
        elif text == "?":
            print(
                style.dim(
                    "    Folder with the audio files. ~ is accepted. Enter keeps the current one."
                )
            )
            continue
        else:
            candidate = Path(text).expanduser()
        if candidate.is_dir():
            return candidate.resolve()
        print(style.red(f"    '{candidate}' is not a folder."))


# --------------------------------------------------------------------------- #
# Actions (what the menu offers)
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class Param:
    name: str
    label: str
    kind: str  # "float" | "int" | "choice" | "text"
    default: Any
    flag: str = ""
    minimum: float | None = None
    maximum: float | None = None
    choices: tuple[str, ...] = ()
    aliases: dict[str, str] = field(default_factory=dict)
    help: str = ""
    always: bool = False  # always show the flag in the equivalent command


@dataclass(frozen=True)
class Action:
    title: str
    blurb: str
    command: str
    out_name: str
    suffix: str
    params: tuple[Param, ...]
    steps: Callable[[dict[str, Any]], list[Step]]
    flags: Callable[[dict[str, Any]], list[str]] | None = None


@dataclass(frozen=True)
class Tool:
    """A menu entry that works on the folder as a whole (split, join, inspect)."""

    title: str
    blurb: str
    command: str
    params: tuple[Param, ...]
    runner: Callable[[Settings, dict[str, Any], Style], bool]
    uses: tuple[str, ...] = ("recursive", "format", "on_exists")


_MAX_DURATION = Param(
    "max_duration",
    "Trim to at most (seconds, 0 = keep full length)",
    "float",
    0.0,
    "--max-duration",
    minimum=0,
    maximum=86400,
    help="Longer files are cut to this length first. 0 leaves them as they are.",
)
_MIN_DURATION = Param(
    "min_duration",
    "Skip files shorter than (seconds, 0 = none)",
    "float",
    0.0,
    "--min-duration",
    minimum=0,
    maximum=86400,
    help="Short files are left alone instead of processed.",
)

ACTIONS: tuple[Action, ...] = (
    Action(
        "Shuffle",
        "cut into pieces and reorder them",
        "shuffle",
        "shuffled",
        "_shuffled",
        (
            Param(
                "chunks",
                "Number of pieces",
                "int",
                8,
                "--chunks",
                minimum=1,
                maximum=4096,
                help="The file is cut into this many equal pieces which are then reordered.",
            ),
            _MAX_DURATION,
            _MIN_DURATION,
        ),
        lambda v: shuffle_steps(v["max_duration"], v["chunks"]),
    ),
    Action(
        "Fade",
        "fade in and out",
        "fade",
        "faded",
        "_faded",
        (
            Param(
                "duration",
                "Fade length (seconds)",
                "float",
                1.0,
                "--duration",
                minimum=0,
                maximum=600,
                help="Length of the fade at the start and at the end.",
            ),
            _MAX_DURATION,
        ),
        lambda v: fade_steps(v["max_duration"], v["duration"]),
    ),
    Action(
        "Loop",
        "repeat each file",
        "loop",
        "looped",
        "_looped",
        (
            Param(
                "iterations",
                "Repetitions",
                "int",
                4,
                "--iterations",
                minimum=1,
                maximum=10000,
                help="How many times the audio plays in the result.",
            ),
            Param("fade", "Final fade (seconds)", "float", 1.0, "--fade", minimum=0, maximum=600),
            Param(
                "crossfade",
                "Blend repetitions (seconds, 0 = plain loop)",
                "float",
                0.0,
                "--crossfade",
                minimum=0,
                maximum=60,
                help="A small overlap (e.g. 0.05) hides the join between repetitions.",
            ),
            _MAX_DURATION,
            _MIN_DURATION,
        ),
        lambda v: loop_steps(v["max_duration"], v["iterations"], v["fade"], v["crossfade"] or None),
    ),
    Action(
        "Silence",
        "add silence before and/or after",
        "silence",
        "silenced",
        "_silenced",
        (
            Param(
                "duration",
                "Silence length (seconds)",
                "float",
                1.0,
                "--duration",
                minimum=0,
                maximum=3600,
                always=True,
            ),
            Param(
                "position",
                "Where",
                "choice",
                "end",
                "--position",
                choices=("start", "end", "both"),
                aliases={"a": "start", "d": "end"},
                help="start = before the audio, end = after it, both = on both sides.",
                always=True,
            ),
        ),
        lambda v: silence_steps(v["duration"], normalize_position(v["position"])),
    ),
    Action(
        "Normalize",
        "make the loudest peak reach full volume",
        "run",
        "processed",
        "_normalized",
        (
            Param(
                "headroom",
                "Headroom below full scale (dB)",
                "float",
                0.1,
                minimum=0,
                maximum=60,
                help="0.1 keeps the peak just under the maximum level.",
            ),
        ),
        lambda v: parse_pipeline(f"normalize={_fmt_number(v['headroom'])}"),
        lambda v: ["--pipeline", f"normalize={_fmt_number(v['headroom'])}"],
    ),
    Action(
        "Trim silence",
        "cut silence from the start and end",
        "run",
        "processed",
        "_trimmed",
        (
            Param(
                "threshold",
                "Silence threshold (dBFS)",
                "float",
                -50.0,
                minimum=-100,
                maximum=-1,
                help="Audio quieter than this counts as silence. -50 is a good start.",
            ),
        ),
        lambda v: parse_pipeline(f"trim_silence={_fmt_number(v['threshold'])}"),
        lambda v: ["--pipeline", f"trim_silence={_fmt_number(v['threshold'])}"],
    ),
    Action(
        "Pipeline",
        "chain several operations in one pass",
        "run",
        "processed",
        "_processed",
        (
            Param(
                "pipeline",
                "Pipeline (? lists the operations)",
                "text",
                "trim_silence,normalize",
                help="Comma separated steps, e.g. trim=30,fade=1,loop=4.",
            ),
        ),
        lambda v: parse_pipeline(v["pipeline"]),
        lambda v: ["--pipeline", v["pipeline"]],
    ),
    Action(
        "Loudness",
        "set the volume to a target loudness (LUFS)",
        "run",
        "processed",
        "_loudness",
        (
            Param(
                "target",
                "Target loudness (LUFS)",
                "float",
                -14.0,
                minimum=-70,
                maximum=0,
                help="-14 suits streaming, -16 podcasts, -23 broadcast.",
            ),
            Param(
                "ceiling",
                "Highest allowed peak (dBFS)",
                "float",
                -1.0,
                minimum=-20,
                maximum=0,
                help="Gain is reduced if reaching the target would push the peak above this.",
            ),
        ),
        lambda v: parse_pipeline(f"lufs={_fmt_number(v['target'])}:{_fmt_number(v['ceiling'])}"),
        lambda v: [
            "--pipeline",
            f"lufs={_fmt_number(v['target'])}:{_fmt_number(v['ceiling'])}",
        ],
    ),
    Action(
        "Pitch",
        "shift the pitch, keeping the length",
        "run",
        "processed",
        "_pitched",
        (
            Param(
                "semitones",
                "Semitones (negative = lower)",
                "float",
                2.0,
                minimum=-12,
                maximum=12,
                help="12 is one octave up, -12 one octave down.",
            ),
        ),
        lambda v: parse_pipeline(f"pitch={_fmt_number(v['semitones'])}"),
        lambda v: ["--pipeline", f"pitch={_fmt_number(v['semitones'])}"],
    ),
    Action(
        "Stretch",
        "speed up or slow down, keeping the pitch",
        "run",
        "processed",
        "_stretched",
        (
            Param(
                "factor",
                "Speed factor (2 = twice as fast)",
                "float",
                1.25,
                minimum=0.25,
                maximum=4,
                help="Above 1 makes the audio shorter, below 1 longer.",
            ),
        ),
        lambda v: parse_pipeline(f"stretch={_fmt_number(v['factor'])}"),
        lambda v: ["--pipeline", f"stretch={_fmt_number(v['factor'])}"],
    ),
)


@dataclass(frozen=True)
class Settings:
    """Options that apply to every action in the session."""

    folder: Path
    recursive: bool = False
    output_format: str | None = None
    on_exists: str = "rename"


def _collect(params: tuple[Param, ...], style: Style) -> dict[str, Any]:
    values: dict[str, Any] = {}
    for p in params:
        if p.kind == "float":
            values[p.name] = ask_float(
                p.label,
                p.default,
                minimum=p.minimum,
                maximum=p.maximum,
                help_text=p.help,
                style=style,
            )
        elif p.kind == "int":
            values[p.name] = ask_int(
                p.label,
                p.default,
                minimum=None if p.minimum is None else int(p.minimum),
                maximum=None if p.maximum is None else int(p.maximum),
                help_text=p.help,
                style=style,
            )
        elif p.kind == "bool":
            values[p.name] = ask_yes_no(p.label, p.default)
        elif p.kind == "name":
            values[p.name] = _ask_name(p, style)
        elif p.kind == "choice":
            values[p.name] = ask_choice(
                p.label, p.choices, p.default, aliases=p.aliases, help_text=p.help, style=style
            )
        else:
            values[p.name] = _ask_pipeline(p, style)
    return values


def _ask_name(p: Param, style: Style) -> str:
    while True:
        text = _read(f"  {p.label} [{p.default}]: ") or p.default
        if text == "?":
            print(style.dim(f"    {p.help}"))
            continue
        if _UNSAFE_NAME_CHARS.search(text) or text.strip(". ") == "":
            print(
                style.red('    Use a plain file name: no folders and none of  \\ / : * ? " < > |')
            )
            continue
        return text


def _ask_pipeline(p: Param, style: Style) -> str:
    while True:
        text = _read(f"  {p.label} [{p.default}]: ")
        if text == "":
            text = p.default
        if text == "?":
            print(style.dim("    Operations (name=arg1:arg2):"))
            for usage, summary in describe_operations():
                print(style.dim(f"      {usage:<34} {summary}"))
            continue
        try:
            parse_pipeline(text)
        except InvalidParameterError as e:
            print(style.red(f"    {e}"))
            continue
        return text


def equivalent_command(item: Action | Tool, values: dict[str, Any], settings: Settings) -> str:
    """The non-interactive command that does the same thing as this menu run."""
    custom = getattr(item, "flags", None)
    if custom is not None:
        args = custom(values)
    else:
        args = []
        for p in item.params:
            value = values[p.name]
            if not p.flag or not (p.always or value != p.default):
                continue
            if isinstance(value, bool):
                args.append(p.flag)
            else:
                args += [p.flag, value if isinstance(value, str) else _fmt_number(value)]
    uses = getattr(item, "uses", ("recursive", "format", "on_exists"))
    if settings.recursive and "recursive" in uses:
        args.append("--recursive")
    if settings.output_format and "format" in uses:
        args += ["--format", settings.output_format]
    if settings.on_exists != "rename" and "on_exists" in uses:
        args += ["--on-exists", settings.on_exists]
    suffix = getattr(item, "suffix", None)
    if item.command == "run" and suffix and suffix != "_processed":
        args += ["--suffix", suffix]  # `run` names results "_processed" unless told otherwise
    parts = ["audioprocess", item.command, str(settings.folder), *args]
    quote = subprocess.list2cmdline if os.name == "nt" else shlex.join
    return quote(parts)


# --------------------------------------------------------------------------- #
# Running an action
# --------------------------------------------------------------------------- #


def _batch_kwargs(action: Action, settings: Settings, values: dict[str, Any]) -> dict[str, Any]:
    return {
        "out_name": action.out_name,
        "suffix": action.suffix,
        "recursive": settings.recursive,
        "output_format": settings.output_format,
        "on_exists": settings.on_exists,
        "min_duration": values.get("min_duration", 0),
        "desc": action.title,
    }


def _print_preview(preview: BatchResult, settings: Settings, style: Style) -> bool:
    """Show what would happen. Returns False when there is nothing to do."""
    n, skipped = len(preview.planned), len(preview.skipped)
    if n == 0 and skipped == 0:
        where = "in that folder and its sub-folders" if settings.recursive else "in that folder"
        print(
            style.yellow(f"  No audio files found {where}.")
            + style.dim(f" (looking for: {', '.join(e.lstrip('.') for e in SUPPORTED_EXTENSIONS)})")
        )
        if not settings.recursive:
            print(style.dim("  Tip: turn on sub-folders in Settings if the files are in folders."))
        return False
    if n == 0:
        print(
            style.yellow(f"  Nothing to do: all {skipped} file(s) already have results")
            + style.dim(" (existing files: skip).")
        )
        return False
    shown = ", ".join(preview.planned[:5])
    more = f" (+{n - 5} more)" if n > 5 else ""
    print(f"  Found {style.bold(str(n))} file(s). Results go to {preview.output_dir}")
    print(style.dim(f"    {shown}{more}"))
    if skipped:
        print(style.dim(f"    {skipped} file(s) already have results and will be skipped."))
    return True


def _print_summary(result: BatchResult, style: Style) -> None:
    ok, skipped, failed = len(result.processed), len(result.skipped), len(result.failed)
    line = (
        f"  Done: {style.green(f'{ok} processed')}, {style.yellow(f'{skipped} skipped')}, "
        f"{style.red(f'{failed} failed') if failed else '0 failed'}."
    )
    print(line)
    if len(result.outputs) != ok:
        print(f"  {len(result.outputs)} file(s) written.")
    print(f"  Output: {result.output_dir}")
    for name, reason in result.failed.items():
        print(style.red(f"    - {name}: {reason}"))


def run_action(action: Action, settings: Settings, style: Style) -> str | None:
    """Run one action. Returns a notice for the menu when the user backed out."""
    _begin_screen(style)
    print_box(action.title, style)
    print(style.dim(f"  {action.blurb}"))
    print(style.dim("  Enter = default, ? = help, q = back to the menu"))
    try:
        values = _collect(action.params, style)
        steps = action.steps(values)
        kwargs = _batch_kwargs(action, settings, values)
        preview = process_folder(settings.folder, steps, dry_run=True, **kwargs)
        if not _print_preview(preview, settings, style):
            _pause(style)
            return None
        if not ask_yes_no(f"Process {len(preview.planned)} file(s)?", default=True):
            return CANCELLED_NOTICE
        result = process_folder(settings.folder, steps, **kwargs)
    except Cancelled:
        return CANCELLED_NOTICE
    except KeyboardInterrupt:
        print()
        return CANCELLED_NOTICE
    except AudioProcessError as e:
        print(style.red(f"  Error: {e}"))
        _pause(style)
        return None
    _print_summary(result, style)
    print(style.dim("  Same thing from a script:"))
    print(style.dim(f"    {equivalent_command(action, values, settings)}"))
    _pause(style)
    return None


def _confirm_or_cancel(question: str) -> None:
    """Ask for the last go-ahead; declining backs out like pressing q."""
    if not ask_yes_no(question, default=True):
        raise Cancelled


def _run_split(settings: Settings, values: dict[str, Any], style: Style) -> bool:
    kwargs = {
        **values,
        "recursive": settings.recursive,
        "output_format": settings.output_format,
        "on_exists": settings.on_exists,
    }
    preview = split_folder(settings.folder, dry_run=True, **kwargs)
    if not _print_preview(preview, settings, style):
        return False
    _confirm_or_cancel(f"Split {len(preview.planned)} file(s)?")
    _print_summary(split_folder(settings.folder, **kwargs), style)
    return True


def _run_join(settings: Settings, values: dict[str, Any], style: Style) -> bool:
    kwargs = {
        **values,
        "recursive": settings.recursive,
        "output_format": settings.output_format,
        "on_exists": settings.on_exists,
    }
    preview = concat_folder(settings.folder, dry_run=True, **kwargs)
    if preview.found == 0:
        where = "in that folder and its sub-folders" if settings.recursive else "in that folder"
        print(style.yellow(f"  No audio files found {where}."))
        return False
    if preview.skipped:
        print(
            style.yellow(
                f"  Nothing to do: {preview.skipped[0]} already exists (existing files: skip)."
            )
        )
        return False
    print(
        f"  Found {style.bold(str(preview.found))} file(s). "
        f"They will be joined into {preview.output_dir / preview.planned[0]}"
    )
    _confirm_or_cancel(f"Join {preview.found} file(s)?")
    _print_summary(concat_folder(settings.folder, **kwargs), style)
    return True


def _run_inspect(settings: Settings, values: dict[str, Any], style: Style) -> bool:
    reports = inspect_folder(settings.folder, recursive=settings.recursive, quick=values["quick"])
    print()
    print(format_table(reports, quick=values["quick"]))
    return bool(reports)


TOOLS: tuple[Tool, ...] = (
    Tool(
        "Split",
        "cut each file at its silences",
        "split",
        (
            Param("threshold", "Silence level (dBFS)", "float", -45.0, "--threshold", minimum=-100,
                  maximum=-1, help="Audio quieter than this counts as silence."),
            Param("min_silence", "Shortest silence to cut at (seconds)", "float", 0.5,
                  "--min-silence", minimum=0.05, maximum=60,
                  help="Pauses shorter than this do not split the file."),
            Param("keep_silence", "Silence kept on each piece (seconds)", "float", 0.1,
                  "--keep-silence", minimum=0, maximum=5),
            Param("min_length", "Drop pieces shorter than (seconds)", "float", 0.3,
                  "--min-length", minimum=0, maximum=60,
                  help="Short blips between pauses are discarded."),
        ),
        _run_split,
    ),
    Tool(
        "Join",
        "glue all the files into one",
        "concat",
        (
            Param("name", "Name of the result (no extension)", "name", "joined", "--name",
                  help="The joined file is called <name>.<format> inside the output folder."),
            Param("crossfade", "Blend files together (seconds, 0 = none)", "float", 0.0,
                  "--crossfade", minimum=0, maximum=60),
            Param("gap", "Silence between files (seconds)", "float", 0.0, "--gap", minimum=0,
                  maximum=3600, help="Ignored when blending files together."),
            Param("order", "Order", "choice", "name", "--order", choices=("name", "date"),
                  help="name = alphabetical, date = oldest file first."),
        ),
        _run_join,
    ),
    Tool(
        "Inspect",
        "report loudness, clipping and silence",
        "inspect",
        (
            Param("quick", "Quick (file info only, no decoding)?", "bool", False, "--quick",
                  help="Instant, but without peak, loudness and silence figures."),
        ),
        _run_inspect,
        uses=("recursive",),
    ),
)  # fmt: skip

#: Everything the menu offers, in order (the numbers the user types).
MENU_ITEMS: tuple[Action | Tool, ...] = (*ACTIONS, *TOOLS)


def run_tool(tool: Tool, settings: Settings, style: Style) -> str | None:
    """Run one whole-folder tool. Returns a notice for the menu when the user backed out."""
    _begin_screen(style)
    print_box(tool.title, style)
    print(style.dim(f"  {tool.blurb}"))
    print(style.dim("  Enter = default, ? = help, q = back to the menu"))
    try:
        values = _collect(tool.params, style)
        done = tool.runner(settings, values, style)
    except Cancelled:
        return CANCELLED_NOTICE
    except KeyboardInterrupt:
        print()
        return CANCELLED_NOTICE
    except AudioProcessError as e:
        print(style.red(f"  Error: {e}"))
        _pause(style)
        return None
    if done:
        print(style.dim("  Same thing from a script:"))
        print(style.dim(f"    {equivalent_command(tool, values, settings)}"))
    _pause(style)
    return None


# --------------------------------------------------------------------------- #
# Settings screen and main menu
# --------------------------------------------------------------------------- #


def _settings_lines(s: Settings) -> list[tuple[str, str, str]]:
    return [
        ("1", "Folder", str(s.folder)),
        ("2", "Sub-folders", "included" if s.recursive else "not included"),
        ("3", "Output format", s.output_format or "same as input"),
        (
            "4",
            "Existing files",
            {
                "rename": "keep both (add _1, _2...)",
                "skip": "skip them",
                "overwrite": "overwrite them",
            }[s.on_exists],
        ),
    ]


def settings_from_config() -> Settings:
    """Start from the saved settings (the saved folder only if it still exists)."""
    cfg = load_config_or_warn()
    folder = Path(cfg["folder"]) if "folder" in cfg and Path(cfg["folder"]).is_dir() else Path.cwd()
    return Settings(
        folder=folder,
        recursive=cfg.get("recursive", False),
        output_format=cfg.get("output_format"),
        on_exists=cfg.get("on_exists", "rename"),
    )


def _persist(settings: Settings) -> tuple[str, bool]:
    """Save the settings. Returns the message to show and whether it is a problem."""
    values: dict[str, Any] = {
        "folder": str(settings.folder),
        "recursive": settings.recursive,
        "on_exists": settings.on_exists,
    }
    if settings.output_format:
        values["output_format"] = settings.output_format
    try:
        save_config(values)
        return "(saved for next time)", False
    except (OSError, InvalidParameterError) as e:
        return f"Could not save the settings: {e}", True


def settings_screen(settings: Settings, style: Style) -> Settings:
    note: tuple[str, bool] | None = None
    while True:
        _begin_screen(style)
        print_box("Settings", style)
        print(style.dim("  These apply to every action and are saved for next time."))
        for key, name, value in _settings_lines(settings):
            print(f"  {style.cyan(key)}  {name:<15} {value}")
        print(f"  {style.cyan('r')}  Reset saved settings")
        print(f"  {style.cyan('b')}  Back")
        print(style.dim(f"  Saved in {config_path()}"))
        if note:
            print()
            print("  " + (style.red(note[0]) if note[1] else style.dim(note[0])))
            note = None
        raw = input("  Change which? [b]: ").strip().lower()
        if raw in ("", "b", "back", "q"):
            return settings
        if raw in ("r", "reset"):
            removed = reset_config()
            settings = Settings(folder=Path.cwd())
            note = ("Saved settings deleted." if removed else "There was nothing saved.", False)
            continue
        before = settings
        try:
            if raw == "1":
                settings = replace(settings, folder=ask_folder(settings.folder, style))
            elif raw == "2":
                settings = replace(
                    settings, recursive=ask_yes_no("Include sub-folders?", settings.recursive)
                )
            elif raw == "3":
                choice = ask_choice(
                    "Output format",
                    ("same", *OUTPUT_FORMATS),
                    settings.output_format or "same",
                    help_text="'same' keeps each file's own format.",
                    style=style,
                )
                settings = replace(settings, output_format=None if choice == "same" else choice)
            elif raw == "4":
                settings = replace(
                    settings,
                    on_exists=ask_choice(
                        "When a result already exists",
                        ON_EXISTS_POLICIES,
                        settings.on_exists,
                        help_text="rename keeps both files, skip leaves the old one, overwrite replaces it.",
                        style=style,
                    ),
                )
            else:
                note = ("Please choose 1-4, r or b.", True)
        except Cancelled:
            continue
        if settings != before:
            note = _persist(settings)


def _match_menu(raw: str) -> str | None:
    """Map what the user typed to an item number ('1'..), 's' settings, 'q' quit, or None."""
    text = raw.strip().lower()
    if text in ("q", "0", "quit", "exit"):
        return "q"
    count = len(MENU_ITEMS)
    if text.isdigit() and 1 <= int(text) <= count:
        return str(int(text))
    if text in (str(count + 1), "settings", "set"):
        return "s"
    names = [a.title.lower() for a in MENU_ITEMS] + ["settings"]
    matches = [i for i, n in enumerate(names, 1) if text and n.startswith(text)]
    if len(matches) != 1:
        return None
    return "s" if matches[0] == count + 1 else str(matches[0])


def print_menu(settings: Settings, style: Style) -> None:
    print()
    glyphs = glyphs_for(sys.stdout)
    for line in banner_lines(style, glyphs):
        print(line)
    print()
    sub = "included" if settings.recursive else "not included"
    fmt = settings.output_format or "same as input"
    print(style.dim(f"Folder: {settings.folder}"))
    print(
        style.dim(
            f"Sub-folders: {sub}  |  Output format: {fmt}  |  Existing files: {settings.on_exists}"
        )
    )
    if shutil.which("ffmpeg") is None:
        print(
            style.yellow(
                "Warning: FFmpeg was not found on PATH; processing will fail until it is installed."
            )
        )
    print()
    print(style.magenta_bold("CHANGE EVERY FILE"))
    for i, item in enumerate(MENU_ITEMS, 1):
        if i == len(ACTIONS) + 1:
            print()
            print(style.magenta_bold("WORK ON THE WHOLE FOLDER"))
        print(f"  {style.cyan(f'{i:>2}')}  {item.title:<14} {style.dim(item.blurb)}")
    print()
    settings_no = len(MENU_ITEMS) + 1
    print(
        f"  {style.cyan(f'{settings_no:>2}')}  {'Settings':<14} {style.dim('folder, sub-folders, output format...')}"
    )
    print(f"  {style.cyan(' q')}  Quit")
    print()
    for line in credit_lines(style, glyphs):
        print(line)


def run_menu() -> None:
    """Run the interactive menu until the user quits."""
    global _sticky
    logging.basicConfig(level=logging.WARNING, format="%(message)s")
    style = Style(color_enabled(sys.stdout))
    settings = settings_from_config()
    _sticky = sticky_supported()
    notice: tuple[str, bool] | None = None  # shown under the next menu: (text, is_error)
    farewell = "Exiting the program. Goodbye!"
    try:
        while True:
            _clear()
            print_menu(settings, style)
            if notice:
                print()
                print(style.red(notice[0]) if notice[1] else style.dim(notice[0]))
                notice = None
            choice = _match_menu(input(f"\nChoose [1-{len(MENU_ITEMS) + 1}, q] (or a name): "))
            if choice == "q":
                break
            if choice is None:
                notice = ("Invalid choice. Please try again.", True)
                continue
            if choice == "s":
                settings = settings_screen(settings, style)
                continue
            item = MENU_ITEMS[int(choice) - 1]
            if isinstance(item, Tool):
                message = run_tool(item, settings, style)
            else:
                message = run_action(item, settings, style)
            if message:
                notice = (message, False)
    except EOFError:
        farewell = "\nExiting..."
    except KeyboardInterrupt:
        farewell = "\n\nProgram terminated by user. Goodbye!"
    finally:
        _sticky = False
    print(farewell)
