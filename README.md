<div align="center">

<img src="docs/assets/banner.svg" alt="Audio Process: batch audio processing you can trust" width="100%">

<br>

**Fade, loop, normalize, split, join and inspect whole folders of audio,<br>
from a friendly menu, a script-ready command line or a typed Python library.<br>
Safe by default: it never overwrites your files.**

<br>

[![CI](https://github.com/ekosistema/audio-process/actions/workflows/ci.yml/badge.svg)](https://github.com/ekosistema/audio-process/actions/workflows/ci.yml)
[![Version](https://img.shields.io/badge/version-2.0.0-8b5cf6)](CHANGELOG.md)
[![Python](https://img.shields.io/badge/python-3.10%20to%203.13-3776AB?logo=python&logoColor=white)](#-installation)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue)](LICENSE)
[![Typing: strict](https://img.shields.io/badge/typing-strict-2a6db2)](docs/decisions.md)
[![Lint: ruff](https://img.shields.io/badge/lint-ruff-261230)](pyproject.toml)
[![Platforms](https://img.shields.io/badge/platforms-Windows%20%7C%20macOS%20%7C%20Linux-555555)](#-installation)

<br>

[**Why**](#-why-audio-process) ·
[**Demo**](#-see-it-in-action) ·
[**Quick start**](#-quick-start) ·
[**Install**](#-installation) ·
[**Menu**](#-the-interactive-menu) ·
[**Commands**](#-commands) ·
[**Library**](#-python-library) ·
[**Safety**](#-safe-by-default)

</div>

---

## ✨ Why Audio Process?

You have a folder of 300 samples that are too quiet, start with a second of silence and need a fade.
Doing it by hand is an afternoon; doing it with a one-off script is a *risky* afternoon.
**Audio Process** does the repetitive part for you and treats your files like they matter.

| | |
|---|---|
| 🛡️ **Safe by default** | Never overwrites a file, writes atomically, previews with `--dry-run`, and puts limits and timeouts around FFmpeg. |
| 🧭 **Friendly** | A guided menu with sensible defaults, `?` help, a preview and a confirmation before anything is written. |
| 🤖 **Script-ready** | Every action is a command with exit codes, `--json`, quiet mode, presets and a folder watcher. |
| 🎚️ **Capable** | Fade, loop, shuffle, silence, normalize, loudness (LUFS), pitch, time-stretch, split, join and inspect. |
| ⚡ **Fast** | Folders are processed in parallel: about 3x faster with 4 workers on our benchmark. |
| 🧩 **A real library** | A fluent `AudioTrack`, a one-call `process_folder`, fully typed, with specific exceptions. |

---

## 🎬 See it in action

A folder with a kick, a pad, a vocal take and a mp3 that clips. First, look before you touch anything:

```text
$ audioprocess inspect ./samples
File              Time   Rate  Ch   Peak   LUFS  Start   End  Notes
--------------  ------  -----  --  -----  -----  -----  ----  ------------------
hot_loop.mp3    0:02.5  44100   1    0.0   -2.8   0.00  0.00  clipping
kick.wav        0:00.9  44100   1   -6.0  -12.6   0.00  0.00
pad.wav         0:05.1  44100   1  -18.0  -22.2   0.80  0.30  long-start-silence
vocal_take.wav  0:07.1  44100   1   -9.0  -13.3   0.00  0.00

4 file(s), 0:15.6 in total; 2 with notes, 0 unreadable.
```

Preview a fix. `--dry-run` shows exactly what would be written and changes nothing:

```text
$ audioprocess run ./samples --pipeline "trim_silence,lufs=-14,fade=0.5" --dry-run
Dry run: 4 file(s) would be written to ~/samples/processed
  hot_loop_processed.mp3
  kick_processed.wav
  pad_processed.wav
  vocal_take_processed.wav
```

Then do it, or cut the vocal take at its pauses:

```text
$ audioprocess fade ./samples --duration 2
Done: 4 processed, 0 skipped, 0 failed. Output: ~/samples/faded

$ audioprocess split ./samples --min-silence 0.5
Done: 4 processed, 0 skipped, 0 failed. Output: ~/samples/split
  wrote vocal_take_split_001.wav
  wrote vocal_take_split_002.wav
  wrote vocal_take_split_003.wav
  ...
```

<sub>Real output of the tool on a small sample folder (progress bars omitted).</sub>

---

## 🚀 Quick start

```bash
git clone https://github.com/ekosistema/audio-process.git
cd audio-process
pip install .
audioprocess                # open the interactive menu
```

Prefer the command line? Point it at a folder:

```bash
audioprocess inspect ./samples                       # what do I have?
audioprocess fade ./samples --duration 2             # fade in and out
audioprocess run ./samples --pipeline "trim_silence,lufs=-14,fade=0.5" --dry-run   # preview a chain
```

> [!NOTE]
> You need **Python 3.10+** and **[FFmpeg](https://ffmpeg.org/)** on your `PATH`. See [Installation](#-installation) if you are missing either.

---

## 📦 Installation

**Requirements**

| | |
|---|---|
| 🐍 **Python 3.10 or newer** | 3.10, 3.11, 3.12 and 3.13 are tested on Windows and Linux. |
| 🎞️ **FFmpeg** | The engine behind decoding, encoding and loudness. The tool refuses to run without it and tells you so. |

<details>
<summary><b>Installing FFmpeg</b></summary>

<br>

*   **Windows**: download it from [ffmpeg.org](https://ffmpeg.org/), extract it and add the `bin` folder to your `PATH`.
*   **macOS**: `brew install ffmpeg`
*   **Linux (Debian/Ubuntu)**: `sudo apt-get install ffmpeg`

Check with `ffmpeg -version`.

</details>

**From source**

```bash
git clone https://github.com/ekosistema/audio-process.git
cd audio-process
pip install .
```

> [!TIP]
> On Python 3.13+ the standard `audioop` module no longer exists; the compatibility package `audioop-lts` is installed for you automatically.

<details>
<summary><b>Docker (no Python or FFmpeg needed)</b></summary>

<br>

Build the image once and mount the folder you want to process:

```bash
docker build -t audioprocess .
docker run --rm -v "$PWD:/data" audioprocess fade /data --duration 2
```

The image is small, runs as an unprivileged user, and pins its base image by digest.

</details>

<details>
<summary><b>For contributors</b></summary>

<br>

```bash
pip install -e ".[dev]"
pre-commit install          # lint, format and secret scan on every commit
ruff check . && ruff format --check .
mypy                        # strict typing
pytest --cov=audioprocess   # tests (needs FFmpeg for the mp3/flac/... cases)
python -m build             # build the wheel and sdist into dist/
```

See [CONTRIBUTING.md](CONTRIBUTING.md), [CHANGELOG.md](CHANGELOG.md) and [docs/decisions.md](docs/decisions.md) (why things are the way they are).
The landing page lives in `html/`; build its styles with `cd html && npm ci && npm run build`.

</details>

---

## 🧭 The interactive menu

Run `audioprocess` with no arguments:

```text
╔══════════════════════════════════════════════════════════════╗
║                     Audio Process v2.0.0                     ║
║          Batch process audio files with confidence           ║
╚══════════════════════════════════════════════════════════════╝

Folder: ~/samples
Sub-folders: not included  |  Output format: same as input  |  Existing files: rename

CHANGE EVERY FILE
   1  Shuffle        cut into pieces and reorder them
   2  Fade           fade in and out
   3  Loop           repeat each file
   4  Silence        add silence before and/or after
   5  Normalize      make the loudest peak reach full volume
   6  Trim silence   cut silence from the start and end
   7  Pipeline       chain several operations in one pass
   8  Loudness       set the volume to a target loudness (LUFS)
   9  Pitch          shift the pitch, keeping the length
  10  Stretch        speed up or slow down, keeping the pitch

WORK ON THE WHOLE FOLDER
  11  Split          cut each file at its silences
  12  Join           glue all the files into one
  13  Inspect        report loudness, clipping and silence

  14  Settings       folder, sub-folders, output format...
   q  Quit

  ─────────────────────────────────────────────────────
  Maintained by CeleroLab — https://celerolab.com
```

It is built to be hard to get wrong:

*   **One screen at a time.** On a real terminal each screen replaces the previous one and shows only what matters: the header, then the questions you are answering. Results wait for <kbd>Enter</kbd> before the menu comes back, and messages ("Cancelled", "Invalid choice") appear under the redrawn menu. Piped output keeps the plain, scrolling form.
*   **Pick by number or by name**: `2`, `fade` or just `fa`.
*   **Every question shows its default.** <kbd>Enter</kbd> accepts it, <kbd>?</kbd> explains it and <kbd>q</kbd> takes you back. Wrong values are explained and asked again.
*   **Preview, then confirm.** You see `Found 12 file(s). Results go to ...` before anything is written.
*   **It teaches the CLI.** After each run it prints the equivalent command, ready to paste into a script.
*   **It remembers you.** Folder, sub-folders, output format and the existing-files policy (`14` / `settings`) are saved for next time. <kbd>r</kbd> in that screen resets them.
*   **Plain when it has to be.** Colours only appear on a real terminal and honour `NO_COLOR`; the frame falls back to ASCII when your terminal cannot draw it (or with `AUDIOPROCESS_ASCII`), which also suits screen readers.

---

## ⌨️ Commands

Every action is also a non-interactive command, so it works in scripts, cron jobs and CI.

| Command | What it does |
|---|---|
| `audioprocess fade` | Fade in and out, optionally trimming first |
| `audioprocess loop` | Repeat each file, optionally blending the repetitions |
| `audioprocess shuffle` | Cut into pieces and reorder them (`--seed` for a repeatable result) |
| `audioprocess silence` | Add silence at the start, the end or both |
| `audioprocess run` | Run any [pipeline](#pipelines) or a [preset](#presets) |
| `audioprocess split` | Cut each file at its silences into numbered pieces |
| `audioprocess concat` | Join every file of a folder into one |
| `audioprocess inspect` | Report duration, peak, loudness, clipping and silence (read-only) |
| `audioprocess watch` | Process new files as they arrive in a folder |
| `audioprocess config` | Show or change your [saved settings](#saved-settings) |
| `audioprocess ops` | List the operations usable in pipelines |

```bash
audioprocess fade ./samples --duration 2 --max-duration 30
audioprocess loop ./samples --iterations 4 --crossfade 0.05
audioprocess shuffle ./samples --chunks 16 --seed 7
audioprocess silence ./samples --duration 1 --position both
audioprocess run ./samples --pipeline "trim_silence,normalize,fade=0.5,loop=2" -r -o ./out --format mp3
audioprocess ops          # list every operation usable in a pipeline
```

Options shared by all batch commands:

| Option | Meaning |
|---|---|
| `-o, --output DIR` | write results to `DIR` (default: a sub-folder such as `faded/`) |
| `-r, --recursive` | include sub-folders, mirroring their layout in the output |
| `--format EXT` | convert results (`mp3`, `wav`, `flac`, `ogg`, `m4a`, `aiff`, `opus`) |
| `--extensions LIST` | only read these formats, e.g. `mp3,wav` |
| `--dry-run` | print what would be written and change nothing |
| `--name TEMPLATE` | name the results, e.g. `{stem}_v{n:02d}` |
| `--on-exists` | `rename` (default), `skip` or `overwrite` |
| `--jobs N` | worker processes (default: automatic) |
| `--bitrate`, `--keep-tags`, `--min-duration` | output bitrate, copy tags, skip short files |
| `-q` / `-v` | quiet (errors only) / verbose |

Exit codes: `0` success, `1` some files failed or an error occurred, `2` invalid command line.

### Pipelines

Chain operations in a single pass. A pipeline is a comma-separated list of steps, `name` or `name=arg1:arg2`, applied in order:
`trim=30,fade=1:in,loop=4,normalize,mono`. Operations: `trim`, `fade`, `loop`, `crossfade_loop`,
`silence`, `shuffle`, `normalize`, `lufs`, `gain`, `trim_silence`, `speed`, `stretch`, `pitch`, `reverse`, `mono`, `resample`
(run `audioprocess ops` for the arguments of each).

| You want | Use | Notes |
|---|---|---|
| Match the **peak** | `normalize` | Brings the loudest sample to full scale. |
| Match the **loudness** | `lufs=-14` | EBU R128: -14 streaming, -16 podcasts, -23 broadcast. Gain only, so it never clips: if the target would push the peak above the ceiling (default -1 dBFS) the result is quieter than the target. |
| Change speed **and** pitch | `speed=2` | Tape style: faster is higher. |
| Change speed, **keep** the pitch | `stretch=1.25` | Time-stretch. |
| Change pitch, **keep** the length | `pitch=3` | In semitones, -12 to 12. |
| Clean the edges | `trim_silence`, `fade=0.5` | Removes leading and trailing silence, then fades. |

From Python: `process_folder("samples", "trim_silence,normalize,fade=0.5", recursive=True, output_format="mp3")`.

### Naming the results

Results keep the original name and add the name of the process at the end, so they sort right next to their source:
`kick.wav` becomes `kick_faded.wav`, `kick_looped.wav`, `kick_shuffled.wav`, `kick_silenced.wav` or, for `run` and `watch`, `kick_processed.wav`
(pieces from `split` are `kick_split_001.wav`, `kick_split_002.wav`...). If a result already exists you get `kick_faded_1.wav`, never an overwrite.

Change the ending with `--suffix` and add a start with `--prefix` (both on `run` and `watch`):

```bash
audioprocess run ./samples --pipeline "normalize" --suffix _normalized     # kick_normalized.wav
audioprocess run ./samples --pipeline "normalize" --prefix master_ --suffix ""   # master_kick.wav
```

A `--prefix` given on its own keeps the classic `<prefix><name>` naming. For full control, `--name` takes a template instead, with the fields
`{stem}`, `{ext}` (source extension), `{n}` (position in the batch) and `{parent}` (source folder name).
The extension is added for you:

```bash
audioprocess fade ./samples --name "{stem}_v{n:02d}"
```

Templates cannot contain folders or characters that are invalid in file names, and they are checked before anything is processed.
Existing files are still never overwritten unless you ask.

### Presets

Save a pipeline and its options in a TOML file and reuse it with `audioprocess run ./samples --preset podcast.toml`
(command-line flags override the preset):

```toml
pipeline = "trim_silence,normalize,fade=0.3"
prefix = "ready_"
output_format = "mp3"
bitrate = "192k"
keep_tags = true
recursive = true
```

Allowed keys: `pipeline`, `prefix`, `suffix`, `name`, `output_format`, `bitrate`, `keep_tags`, `recursive`, `on_exists`, `jobs`, `min_duration`.
Unknown keys are rejected, and presets cannot choose an output folder.

### Working on the whole folder

```bash
audioprocess split ./samples --min-silence 0.5       # cut each file at its silences: take_split_001, take_split_002...
audioprocess concat ./samples --name album --crossfade 0.05   # join every file into one
audioprocess inspect ./samples                       # duration, peak, LUFS, clipping, silence
audioprocess inspect ./samples --quick --json        # file info only, as JSON
audioprocess watch ./samples --pipeline "trim_silence,normalize" --interval 5   # process new files as they arrive
```

| Command | Good to know |
|---|---|
| **`split`** | Writes numbered pieces. `--threshold`, `--min-silence`, `--keep-silence` and `--min-length` tune what counts as a pause; `--pipeline` also processes every piece. |
| **`concat`** | Joins in name order (`--order date` for oldest first), with `--crossfade` or `--gap` between files. Files are converted to the sample rate and channels of the first one, and the result may be up to two hours long (about 1.3 GB of memory while it is built at 44.1 kHz stereo). |
| **`inspect`** | Never writes anything. Flags `clipping`, `silent` files and long silences at the start or end, and exits with `1` if a file cannot be read. `--quick` skips decoding. |
| **`watch`** | Polls the folder (no extra dependency). A file is processed only when its size and modification time are unchanged on two consecutive checks, so files still being copied or recorded are left alone. Files already there are ignored unless you pass `--include-existing`; press <kbd>Ctrl</kbd>+<kbd>C</kbd> to stop. |

### Saved settings

```bash
audioprocess config set on_exists skip     # remember a default
audioprocess config show
audioprocess config unset on_exists
audioprocess config path                   # where the file lives
audioprocess config reset                  # forget everything
```

Saved settings (`folder`, `recursive`, `output_format`, `on_exists`, `jobs`, `bitrate`, `keep_tags`) are used by the commands and by the interactive menu.
Precedence, strongest first: **command-line flag, preset file, saved settings, built-in default**.
A damaged settings file only prints a warning and is ignored.

---

## 🐍 Python library

The same engine is available as a fluent, fully typed library:

```python
from audioprocess import AudioTrack, AudioProcessError

try:
    # process a single file
    (AudioTrack("guitar.wav")
        .trim(max_duration=15.0)       # Crop to 15 seconds
        .loop(iterations=2)            # Loop it twice
        .fade(duration=2.0)            # Fade in and out
        .add_silence(1.0, 'end')       # Add 1s silence at the end
        .export("guitar_processed.wav") # Save result
    )
    print("Processing complete!")

except AudioProcessError as e:
    print(f"An error occurred: {e}")
```

To process a whole folder in one call (any pipeline, recursion, dry run, format conversion):

```python
from audioprocess import process_folder

result = process_folder("samples", "trim_silence,normalize,fade=0.5", recursive=True, dry_run=True)
print(result.planned)       # what would be written; use dry_run=False to do it
```

`process_folder` returns a `BatchResult` (`processed`, `skipped`, `failed`, `planned`, `outputs`, `output_dir`). A file that fails is reported there and never stops the rest of the batch.

<details>
<summary><b>Every <code>AudioTrack</code> method</b></summary>

<br>

| Method | What it does |
|---|---|
| `load(path)` | Load a new file into the track |
| `trim(max_duration)` | Cut the audio if it exceeds the duration |
| `fade(duration, direction="both")` | Fade in, out or both |
| `loop(iterations)` | Repeat the audio |
| `crossfade_loop(iterations, crossfade)` | Repeat it, blending each repetition into the next |
| `add_silence(duration, position="start")` | Insert silence (`'start'`, `'end'`, `'both'`) |
| `shuffle(num_chunks, seed=None)` | Randomize the segments (`seed` makes it repeatable) |
| `normalize(headroom)` / `gain(db)` | Peak-normalize / change the volume |
| `normalize_loudness(target, ceiling)` / `loudness()` | Set / measure the loudness in LUFS |
| `trim_silence(threshold)` | Remove silence at both ends |
| `speed(factor)` / `stretch(factor)` / `pitch(semitones)` | Tape-style speed / time-stretch / pitch shift |
| `reverse()` / `to_mono()` / `resample(rate)` | Play backwards / mix down / change the sample rate |
| `split_on_silence(...)` | Return the pieces between long silences |
| `save(path)` / `export(path, format)` | Write the result to disk |

Invalid values (negative durations, `loop(0)`, unknown positions or directions) raise `InvalidParameterError`.

</details>

The classic one-call helpers (`auto_fade`, `auto_loop`, `shuffle_audio`, `add_silence`) are still there, and `split_folder`, `concat_folder`, `inspect_folder` and `watch_folder` cover the folder tools.

---

## 🛡️ Safe by default

Audio files are precious and batch tools are dangerous, so the defaults protect you:

| Protection | What it means |
|---|---|
| **No silent overwrites** | `on_exists="rename"` (default) keeps both files and adds `_1`, `_2`... Use `"skip"` or `"overwrite"` on purpose. |
| **Atomic writes** | Results go to a temporary `.part` file and are moved into place, so a crash or <kbd>Ctrl</kbd>+<kbd>C</kbd> never leaves a truncated file. |
| **Preview first** | `--dry-run` (and the menu's preview) show what would happen and touch nothing. |
| **Size and length limits** | Inputs above 500 MB, results longer than 1 hour (2 hours for `concat`) are refused. Adjust `audioprocess.limits.MAX_INPUT_BYTES`, `MAX_OUTPUT_SECONDS` and `MAX_CONCAT_SECONDS`. |
| **Timeouts and caps** | Every FFmpeg call has a timeout (10 min) and inputs longer than 2 hours are rejected, so a broken or hostile file cannot hang the run or exhaust memory. |
| **Guard rails** | Filesystem roots and symlinked output folders are refused. Output names are validated before any work starts. |

Found a vulnerability? Please read [SECURITY.md](SECURITY.md). Set `AUDIOPROCESS_BACKEND=pydub` to go back to the previous decoder if you ever hit a compatibility problem.

---

## ⚡ Performance

Folders are processed in parallel. `--jobs` (or `jobs=` in Python) defaults to automatic: serial below 4 files, otherwise up to `min(CPUs - 1, 8)` worker processes.

| 24 files x 20 s mp3 | Serial | 4 workers |
|---|---|---|
| fade | 5.7 s | 1.8 s |
| loop | 10.0 s | 3.0 s |
| shuffle | 6.0 s | 2.0 s |

Most of the time is FFmpeg decoding and encoding, which is why running files side by side helps. Each worker holds one fully decoded file in memory, so use a lower `--jobs` for very large files.
Measure on your own machine with `python scripts/bench.py --jobs 1 4` (`--memory` also tracks peak memory, but slows the run).
Tip: `--bitrate 192k` sets the bitrate of lossy outputs and `--keep-tags` copies title/artist to the results (tags are dropped by default).

---

## ⚙️ Configuration

There is nothing to configure by default. These optional environment variables exist:

| Variable | Meaning |
|---|---|
| `AUDIOPROCESS_BACKEND` | `ffmpeg` (default) or `pydub`: how audio is decoded and encoded |
| `AUDIOPROCESS_CONFIG` | Path of the [saved-settings](#saved-settings) file |
| `AUDIOPROCESS_NO_CLEAR` | Any value keeps the menu scrolling instead of redrawing each screen in place (useful for screen readers or to keep a log) |
| `AUDIOPROCESS_ASCII` | Any value draws the menu frame with plain ASCII (`+==+`, `\|`) instead of box-drawing characters |
| `NO_COLOR` | Any value turns colours off (they are also off when the output is not a terminal) |

---

## 🔧 Troubleshooting

<details>
<summary><b>🔴 <code>FFmpeg was not found on PATH</code></b></summary>

<br>

FFmpeg is not installed or not on your `PATH` (older versions showed `FileNotFoundError: [WinError 2]`).
Follow [Installing FFmpeg](#-installation) and check that `ffmpeg -version` prints a version.

</details>

<details>
<summary><b>🔴 <code>ModuleNotFoundError: No module named 'audioop'</code></b></summary>

<br>

Python 3.13 removed that module. `audioop-lts` is installed automatically with the package; if you installed the dependencies by hand, run `pip install audioop-lts`.

</details>

<details>
<summary><b>🔴 <code>File too large</code>, <code>is longer than ...s</code> or <code>Result would be ...s long</code></b></summary>

<br>

A [safety limit](#-safe-by-default) was hit. Process a shorter file, or raise the limit in code, for example `audioprocess.limits.MAX_OUTPUT_SECONDS = 7200`.

</details>

<details>
<summary><b>🔴 <code>ffmpeg timed out after ...s</code></b></summary>

<br>

FFmpeg took longer than `limits.FFMPEG_TIMEOUT_SECONDS` (10 minutes), usually on a very large or damaged file. Check that the file plays, or raise the timeout. As a last resort set `AUDIOPROCESS_BACKEND=pydub`.

</details>

<details>
<summary><b>🟡 The menu frame looks broken or shows odd characters</b></summary>

<br>

Your terminal or font cannot draw box-drawing characters. Set `AUDIOPROCESS_ASCII=1` for a plain frame.

</details>

---

## 🗂️ Project structure

```text
src/audioprocess/
├── track.py        AudioTrack: the fluent, chainable audio object
├── processing.py   process_folder engine and the classic one-call helpers
├── pipeline.py     pipeline parser and the operation whitelist
├── combine.py      split_folder and concat_folder
├── analysis.py     inspect_folder (read-only reports)
├── watch.py        watch_folder
├── dsp.py          FFmpeg filters: loudness, pitch, stretch, silence detection
├── backends.py     audio I/O through FFmpeg, with timeouts
├── config.py       saved settings
├── limits.py       size, duration and timeout limits
├── tui.py          the interactive menu
├── cli.py          command-line commands
└── exceptions.py   specific error types
tests/              the test suite (golden files guard the menu layout)
docs/               decisions.md (the "why") and assets/
html/               the landing page
scripts/bench.py    reproducible benchmark
```

---

## 💙 Credits & license

Made and maintained by **[CeleroLab](https://celerolab.com)**.
Released under the **[MIT License](LICENSE)**: use it, change it, share it.

<div align="center">

<sub>If Audio Process saves you an afternoon, a ⭐ on the repo is the nicest thank-you.</sub>

</div>
