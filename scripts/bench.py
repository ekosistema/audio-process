"""
Reproducible benchmark for batch processing.

Usage:
    python scripts/bench.py [--memory] [--files 24] [--seconds 20] [--jobs 1 2 4] [--format mp3]

Generates synthetic audio in a temp folder (nothing is written to the repo), runs each
batch operation for every requested ``--jobs`` value and prints wall time and the
with ``--memory`` the peak Python-level memory of the parent process (tracemalloc is
very slow, so timings are only meaningful without it; FFmpeg memory is not included).
"""

from __future__ import annotations

import argparse
import inspect
import shutil
import tempfile
import time
import tracemalloc
from pathlib import Path

from pydub.generators import Sine

import audioprocess as ap


def make_files(folder: Path, count: int, seconds: int, fmt: str) -> None:
    base = Sine(440).to_audio_segment(duration=seconds * 1000).set_channels(2)
    for i in range(count):
        base.export(str(folder / f"tone_{i:03d}.{fmt}"), format=fmt)


def run(real, op, folder: Path, jobs: int | None, memory: bool) -> tuple[float, float, int]:
    out_dirs = [d for d in folder.iterdir() if d.is_dir()]
    for d in out_dirs:
        shutil.rmtree(d)
    kwargs = {}
    if "jobs" in inspect.signature(real).parameters:
        kwargs["jobs"] = jobs
    elif jobs not in (None, 1):
        return float("nan"), float("nan"), 0
    if memory:
        tracemalloc.start()
    t0 = time.perf_counter()
    result = op(folder, **kwargs)
    elapsed = time.perf_counter() - t0
    peak = 0
    if memory:
        peak = tracemalloc.get_traced_memory()[1]
        tracemalloc.stop()
    return elapsed, peak / 1024 / 1024, len(result.processed)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--files", type=int, default=24)
    parser.add_argument("--seconds", type=int, default=20)
    parser.add_argument("--jobs", type=int, nargs="+", default=[1, 2, 4])
    parser.add_argument(
        "--memory", action="store_true", help="also track peak memory (slows the run a lot)"
    )
    parser.add_argument("--format", default="mp3", choices=["mp3", "wav", "flac"])
    args = parser.parse_args()

    ops = {
        "auto_fade": lambda f, **kw: ap.auto_fade(f, fade_duration=1, **kw),
        "auto_loop": lambda f, **kw: ap.auto_loop(f, iterations=3, **kw),
        "shuffle_audio": lambda f, **kw: ap.shuffle_audio(f, num_chunks=16, seed=1, **kw),
        "add_silence": lambda f, **kw: ap.add_silence(f, 2, "b", **kw),
    }

    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        print(f"Generating {args.files} x {args.seconds}s .{args.format} files...")
        make_files(folder, args.files, args.seconds, args.format)
        print(f"{'operation':<16}{'jobs':>5}{'seconds':>10}{'peak MB':>10}{'files':>7}")
        for name, op in ops.items():
            for jobs in args.jobs:
                secs, peak, n = run(getattr(ap, name), op, folder, jobs, args.memory)
                print(f"{name:<16}{jobs:>5}{secs:>10.2f}{peak:>10.1f}{n:>7}")


if __name__ == "__main__":
    main()
