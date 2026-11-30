"""
Declarative pipelines: describe a chain of operations as text or data.

    parse_pipeline("trim=30,fade=1,loop=4")
    parse_pipeline("normalize,trim_silence=-45,fade=0.5:out")

Each step is ``name`` or ``name=arg1:arg2``; arguments map positionally onto the
corresponding :class:`~audioprocess.track.AudioTrack` method. Only operations listed in
``OPERATIONS`` can be called, so pipeline text from a CLI flag or a preset file can never
reach arbitrary code.
"""

from __future__ import annotations

import inspect
import typing
from collections.abc import Iterable, Sequence
from typing import Any

from .exceptions import InvalidParameterError
from .track import AudioTrack

#: A pipeline step: (canonical operation name, keyword arguments).
Step = tuple[str, dict[str, Any]]

#: Pipeline name (and aliases) -> AudioTrack method name.
OPERATIONS: dict[str, str] = {
    "trim": "trim",
    "fade": "fade",
    "loop": "loop",
    "crossfade_loop": "crossfade_loop",
    "silence": "add_silence",
    "add_silence": "add_silence",
    "shuffle": "shuffle",
    "normalize": "normalize",
    "gain": "gain",
    "trim_silence": "trim_silence",
    "speed": "speed",
    "reverse": "reverse",
    "mono": "to_mono",
    "to_mono": "to_mono",
    "resample": "resample",
    "lufs": "normalize_loudness",
    "normalize_loudness": "normalize_loudness",
    "pitch": "pitch",
    "stretch": "stretch",
}


def _params_of(method_name: str) -> list[tuple[str, Any]]:
    method = getattr(AudioTrack, method_name)
    hints = typing.get_type_hints(method)
    sig = inspect.signature(method)
    return [(n, hints.get(n, str)) for n in sig.parameters if n != "self"]


def _coerce(value: str, annotation: Any, op: str, param: str) -> Any:
    types = [t for t in typing.get_args(annotation) if t is not type(None)] or [annotation]
    target = types[0]
    try:
        if target is int:
            return int(float(value)) if float(value).is_integer() else int(value)
        if target is float:
            return float(value)
        return value
    except ValueError as e:
        raise InvalidParameterError(
            f"{op}: '{value}' is not a valid value for '{param}' ({target.__name__})."
        ) from e


def parse_pipeline(text: str) -> list[Step]:
    """Parse ``"trim=30,fade=1,loop=4"`` into a validated list of steps."""
    if not text or not text.strip():
        raise InvalidParameterError("Pipeline is empty.")
    steps: list[Step] = []
    for raw in text.split(","):
        raw = raw.strip()
        if not raw:
            raise InvalidParameterError("Pipeline has an empty step (check for stray commas).")
        name, _, argtext = raw.partition("=")
        name = name.strip().lower()
        if name not in OPERATIONS:
            raise InvalidParameterError(
                f"Unknown operation '{name}'. Available: {', '.join(sorted(OPERATIONS))}."
            )
        method = OPERATIONS[name]
        params = _params_of(method)
        args = [a.strip() for a in argtext.split(":")] if argtext.strip() else []
        if len(args) > len(params):
            raise InvalidParameterError(
                f"{name}: takes at most {len(params)} argument(s), got {len(args)}."
            )
        kwargs = {
            pname: _coerce(arg, ann, name, pname)
            for arg, (pname, ann) in zip(args, params, strict=False)
        }
        steps.append((method, kwargs))
    return steps


def validate_steps(steps: Iterable[Step]) -> list[Step]:
    """Check pre-built steps (e.g. from code) against the operation whitelist."""
    out: list[Step] = []
    allowed = set(OPERATIONS.values())
    for name, kwargs in steps:
        if name not in allowed:
            raise InvalidParameterError(f"Unknown operation '{name}'.")
        valid = {p for p, _ in _params_of(name)}
        extra = set(kwargs) - valid
        if extra:
            raise InvalidParameterError(f"{name}: unknown parameter(s) {sorted(extra)}.")
        out.append((name, dict(kwargs)))
    return out


def apply_steps(track: AudioTrack, steps: Sequence[Step]) -> AudioTrack:
    """Run ``steps`` on ``track`` in order (steps must already be validated)."""
    for name, kwargs in steps:
        getattr(track, name)(**kwargs)
    return track


def describe_operations() -> list[tuple[str, str]]:
    """Return ``(usage, summary)`` rows for every pipeline operation (for help output)."""
    rows = []
    for name in sorted(set(OPERATIONS.values())):
        params = _params_of(name)
        usage = name + ("=" + ":".join(p for p, _ in params) if params else "")
        doc = (inspect.getdoc(getattr(AudioTrack, name)) or "").strip().splitlines()
        rows.append((usage, doc[0] if doc else ""))
    return rows


# --- step builders shared by the classic batch functions and the CLI ---------------


def fade_steps(max_duration: float = 0, fade_duration: float = 1) -> list[Step]:
    return [("trim", {"max_duration": max_duration}), ("fade", {"duration": fade_duration})]


def loop_steps(
    max_duration: float = 0,
    iterations: int = 4,
    fade_duration: float = 1,
    crossfade: float | None = None,
) -> list[Step]:
    loop: Step = (
        ("loop", {"iterations": iterations})
        if crossfade is None
        else ("crossfade_loop", {"iterations": iterations, "crossfade": crossfade})
    )
    return [("trim", {"max_duration": max_duration}), loop, ("fade", {"duration": fade_duration})]


def shuffle_steps(
    max_duration: float = 0, num_chunks: int = 8, seed: int | None = None
) -> list[Step]:
    return [
        ("trim", {"max_duration": max_duration}),
        ("shuffle", {"num_chunks": num_chunks, "seed": seed}),
    ]


def silence_steps(duration: float, position: str) -> list[Step]:
    return [("add_silence", {"duration": duration, "position": position})]
