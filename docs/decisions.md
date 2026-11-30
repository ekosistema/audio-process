# Decisions

Short records of non-obvious choices: what was chosen, what was discarded and why.

## Keep pydub for editing, replace only its I/O
- **Chosen:** operations stay on pydub `AudioSegment`; decoding/encoding go through a small `Backend`
  interface (`backends.py`). The default `FFmpegBackend` calls ffmpeg directly.
- **Discarded:** rewriting everything on numpy/soundfile now. Large rewrite, new bugs, and the
  slow part (ffmpeg decode/encode) would not change. The interface leaves the door open.
- **Why:** pydub gave no way to set a timeout or cap decoded length. Owning the subprocess call fixed both.
- **Escape hatch:** `AUDIOPROCESS_BACKEND=pydub` restores the old behaviour.

## WAV is read and written natively
- **Chosen:** `.wav` never spawns a subprocess.
- **Why:** pydub reads it in-process (size already bounded by `MAX_INPUT_BYTES`), it is faster, and
  tests for the common case run without FFmpeg.

## Never overwrite by default (`on_exists="rename"`)
- **Chosen:** collisions get `_1`, `_2`... Alternatives `skip` and `overwrite` are opt-in.
- **Discarded:** `overwrite` as default (the old behaviour: re-running silently destroyed earlier results)
  and `skip` as default (re-running with new parameters would appear to do nothing).

## Atomic writes through a `.part` file
- **Chosen:** write to a hidden temp file next to the target, then `os.replace`.
- **Why:** Ctrl+C or a failed export must never leave a truncated file that looks valid.
  The library opens the file itself because on Windows a handle left open by a failed export blocks cleanup.

## Parallelism by processes, decided up front
- **Chosen:** `ProcessPoolExecutor`; output names are reserved in the parent before any worker starts;
  `jobs=None` is serial under 4 files and capped at 8 workers.
- **Discarded:** threads (decoding is ffmpeg subprocesses plus Python loops in pydub, so processes scale
  better) and uncapped workers (each holds a fully decoded file in RAM; the speed-up flattens after ~8,
  see `scripts/bench.py`).
- **Note:** `tracemalloc` distorts timings badly, so the benchmark only enables it with `--memory`.

## Pipelines are text with a whitelist, not Python
- **Chosen:** `"trim=30,fade=1,loop=4"` parsed against a fixed operation table, TOML for presets with a fixed
  key list.
- **Discarded:** YAML/arbitrary callables/`getattr` on user text. Pipelines arrive from CLI flags and
  preset files, so they must never reach arbitrary code. Presets also cannot choose the output folder.

## `speed` is tape-style
- **Chosen:** changing speed also changes pitch (resampling trick).
- **Discarded:** independent pitch/time-stretch: needs a DSP library or an ffmpeg filter chain; out of scope for now.

## Limits are module constants, not CLI flags
- **Chosen:** `audioprocess.limits` (input size/length, output length, ffmpeg timeout), overridable in code.
- **Why:** they are safety rails against accidents and bad files, not everyday knobs.

## `src/` layout and strict typing
- **Chosen:** package under `src/` (tests always run against the installed package, and packaging cannot
  accidentally include `html/`), `py.typed` shipped, `mypy --strict` in CI.

## No PyPI release automation (for now)
- **Chosen:** install from the repository (`pip install .` / `git+https://...`). A release workflow was written
  and removed because publishing is not wanted yet; it is a small addition when it is (tag-triggered build,
  PyPI Trusted Publishing behind a protected GitHub environment).

## Docker is optional
- **Chosen:** a minimal non-root image with FFmpeg, base pinned by digest, for people who do not want to install
  Python/FFmpeg or want to decode untrusted files in a container.
- **Cost:** ~840 MB (Debian ffmpeg dependencies). Nothing else depends on it.

## The interactive menu is a plain-prompt TUI, not a full-screen one
- **Chosen:** line-based prompts in `tui.py` (standard library only): defaults in brackets, `?` help, `q` to go
  back, validation with re-ask, preview + confirmation before writing, and the equivalent CLI command printed
  afterwards. Colour is optional (`NO_COLOR`, `TERM=dumb`, non-TTY) and output is ASCII-only.
- **Discarded:** `curses`/Textual/Rich/questionary. A full-screen UI would add a dependency (and `curses` does
  not exist on Windows), break when output is piped, and make the menu hard to test; the line-based version
  works everywhere and is covered by scripted-input tests plus a golden file of the menu.
- **Consequence:** menu numbers changed (Exit is now `q`/`0`; new actions were added). `1`-`4` still mean
  Shuffle, Fade, Loop, Silence.

## New DSP goes through FFmpeg filters, not a numeric library
- **Chosen:** loudness (`ebur128`), pitch/stretch (`asetrate`/`atempo`) and silence detection (`silencedetect`)
  pipe PCM through `ffmpeg` with the same timeout as every other call (`dsp.py`).
- **Discarded:** numpy/scipy/pyloudnorm. They add heavy dependencies to a package that only needs FFmpeg, and
  FFmpeg is already required. `rubberband` was also left out because many FFmpeg builds do not include it.
- **Consequence:** `normalize_loudness` applies gain only (no limiter), so it respects a peak ceiling instead of
  clipping; pitch/stretch results are cropped or padded by a few ms so the duration is exact.

## `split`, `concat`, `inspect` and `watch` are separate from `process_folder`
- **Chosen:** each has its own function. `process_folder` stays "one input, one output, a pipeline"; the others
  share its helpers (`prepare_batch`, `run_parallel`, collision policy) rather than bending it.
- **Why:** splitting is one-to-many, joining is many-to-one, inspecting writes nothing and watching never ends.

## Watching is polling, and "stable" means unchanged for one interval
- **Chosen:** poll every N seconds; process a file when (size, mtime) is the same on two consecutive checks.
- **Discarded:** OS file-system events (an extra dependency like `watchdog`, unreliable on network drives). Events
  also fire while a file is still being written, so a stability check would be needed anyway.

## Saved settings: flag > preset > saved settings > default
- **Chosen:** a flat TOML file (location per OS, `AUDIOPROCESS_CONFIG` to override) read by the CLI and the menu.
  The menu saves only what the user changes in Settings; a damaged file is ignored with a warning.
- **Discarded:** saving the folder from every command (surprising) and a settings file that can contain pipelines
  (that is what presets are for). Tests run with the settings path redirected so they never touch a real file.

## Output name templates are validated, not sanitised
- **Chosen:** `{stem}`, `{ext}`, `{n}`, `{parent}` only; separators, characters that are invalid on Windows and
  empty names are rejected up front.
- **Why:** silently rewriting a name the user wrote hides mistakes; failing before any work is cheap.

## The menu header copies the look of audio-tools, with an ASCII escape hatch
- **Chosen:** the same visual identity as the sibling Bash app `audio-tools` (cyan double-line frame with a bold
  title and a dim tagline, magenta section headings, a dim footer that credits CeleroLab), so the two tools feel
  like one family.
- **Why the fallback:** box-drawing characters are not available in every output encoding (cp1252 pipes, some
  Windows consoles) and screen readers read them aloud as noise. `glyphs_for` checks what the output can encode
  (the em dash separately, since cp437/cp850 have the frame but not the dash) and `AUDIOPROCESS_ASCII` forces
  plain characters. Narrow terminals get a two-line header instead of a broken frame.
- **Consequence:** two golden files (`menu.txt`, `menu_ascii.txt`) guard the exact layout.

## The process name goes at the end of the file name
- **Chosen:** `<prefix><name><suffix>.<ext>` with the suffix being the process (`kick_faded.wav`,
  `kick_processed.wav`, split pieces `kick_split_001.wav`); a collision adds a counter after it
  (`kick_faded_1.wav`).
- **Why:** results sort right next to their source file and the original name stays at the start, which is what
  people scan for. With a prefix (`faded_kick.wav`) every process groups apart from its source.
- **Prefix on its own:** `--prefix x_` keeps the old `x_kick.wav` form instead of also getting a suffix, so existing
  presets behave as before. The library does not guess: `process_folder` simply applies both (defaults `""` and
  `_processed`), and the CLI decides the default.
- **Safety:** prefixes and suffixes go through the same invalid-character check as `--name` templates; before, a
  prefix with a path separator was not rejected up front.
- **Menu:** each action has its own suffix (`_normalized`, `_pitched`...) and the equivalent command it prints
  includes `--suffix` when the CLI's `run` default (`_processed`) would not give the same name.

## `concat` has its own, higher length limit
- **Chosen:** `limits.MAX_CONCAT_SECONDS = 2 hours`, separate from `MAX_OUTPUT_SECONDS` (1 hour) that guards loop,
  silence, stretch...; the 2 hours match `MAX_INPUT_SECONDS`, the longest single file that can be read.
- **Why:** joining is the one operation whose purpose is to build long files (albums, sessions, podcasts), while
  an accidental `loop(100000)` is what the shorter limit protects against.
- **Cost:** the joined audio lives in memory, about 635 MB per hour of 44.1 kHz stereo and roughly double while it is
  assembled, so 2 hours needs a few GB of RAM. Plain joins now concatenate the raw audio once at the end instead of
  copying the growing result for every file; crossfaded joins still use pydub's `append`.

## The menu redraws in place with ANSI codes, not curses or an alternate screen
- **Chosen:** on a real terminal (stdin and stdout are TTYs, `TERM` is not `dumb`, ANSI works) every screen starts
  with a clear + home sequence and the header; results wait for Enter; messages are carried over and shown under the
  next menu. Anywhere else (pipes, tests, `AUDIOPROCESS_NO_CLEAR`) the output is the same plain text as before.
- **Discarded:** `curses`/Textual (no Windows support or an extra dependency, hard to test) and the terminal's
  alternate screen buffer (the clean look comes for free, but a long `inspect` table would then have no scrollback
  and be lost). Plain clearing keeps the scrollback.
- **Consequence:** without the pause a result would be wiped by the next screen, so every screen that shows
  something to read ends with "Press Enter to go back to the menu"; backing out with `q` skips it.
  Arrow-key selection is not implemented: the menu stays type-a-number-or-a-name.

## CI installs FFmpeg with the OS package manager
- **Chosen:** `apt-get install ffmpeg` on Linux and `choco install ffmpeg` on Windows, then a step that prints
  `ffmpeg -version` and `ffprobe -version` so a missing tool fails loudly and early.
- **Discarded:** a third-party "setup-ffmpeg" action. It scraped a download page for the version and broke the first
  time that page changed ("Failed to read version from readme"); it was also one more action to trust and pin.
- **Cost:** the version is whatever the distribution or Chocolatey ships, not a pinned build. The tests only need
  FFmpeg's stable features, and the Docker image pins its own base separately.

## Python 3.14 and 3.15 are in the CI matrix; Tailwind 4 is not accepted automatically
- **Chosen:** test every Python from 3.10 to 3.15, so the Docker image can follow the newest base Dependabot offers
  without running on an untested interpreter.
- **Tailwind:** Dependabot ignores major `tailwindcss` releases. Version 4 removes the `tailwindcss` command (the CLI
  moved to `@tailwindcss/cli`) and replaces the JS config with CSS directives, so bumping it breaks `npm run build`.
  It becomes a deliberate migration of `html/` when someone wants it.
