# Changelog

All notable changes to this project are documented here.
Format based on [Keep a Changelog](https://keepachangelog.com/); versioning follows SemVer.

## [Unreleased]

### Added
- The menu redraws in place on a real terminal: every screen replaces the previous one (header, then only the
  questions being answered), results wait for Enter, and notices appear under the redrawn menu. Plain scrolling
  output when piped, with `TERM=dumb` or with `AUDIOPROCESS_NO_CLEAR`.
- Menu header: framed title with version and tagline, a framed title on every screen, magenta section
  headings and a footer crediting CeleroLab (https://celerolab.com). Box-drawing characters with an ASCII
  fallback (automatic, or `AUDIOPROCESS_ASCII`).
- Loudness (LUFS) normalization (`lufs`), `pitch` (keeps length) and `stretch` (keeps pitch).
- `split` (cut files at silences), `concat` (join files with crossfade or gap) and `inspect`
  (read-only report: duration, peak, LUFS, clipping, silence; table or JSON).
- `watch`: process files as they arrive (polling, waits until a file is stable).
- `--name` output templates (`{stem}`, `{ext}`, `{n}`, `{parent}`) and `process_folder(only=...)`.
- Saved settings shared by the CLI and the menu (`audioprocess config ...`).
- Menu: Loudness, Pitch, Stretch, Split, Join and Inspect; settings are remembered.
- Interactive menu rewritten: pick by number or name, defaults/`?`/`q` on every prompt, validation,
  settings screen (folder, sub-folders, output format, existing-file policy), preview and confirmation
  before writing, the equivalent CLI command after each run, and new actions (Normalize, Trim silence,
  Pipeline). Optional colour (`NO_COLOR` respected).

### Changed
- CI and the package metadata now cover Python 3.14 and 3.15 (the suite passes on both).
- Dependabot ignores major `tailwindcss` releases until the landing page is migrated on purpose.
- `concat` may now produce a file of up to 2 hours (`limits.MAX_CONCAT_SECONDS`); other operations keep
  the 1 hour limit. Plain joins build the result in one pass instead of re-copying it for every file.
- **Behaviour:** results are named `<name>_<process>.<ext>` (`kick_faded.wav`, `kick_processed.wav`,
  split pieces `kick_split_001.wav`) instead of `<process>_<name>.<ext>`, so they sort next to their source.
  New `--suffix` and `suffix=` options; `--prefix`/`prefix=` still work (a prefix on its own keeps the
  old `<prefix><name>` form). Prefixes and suffixes are now validated: no folders or invalid characters.
- The menu names results after the action too (`_normalized`, `_trimmed`, `_loudness`, `_pitched`,
  `_stretched`) and prints `--suffix` in the equivalent command when it differs from `run`'s default.
- README redesigned as the project's front page: banner, badges, real terminal output, quick start,
  command reference, collapsible troubleshooting. A test now checks that its links, anchors and images resolve.
- Landing page (`html/`) updated: interactive-menu section, command examples, six feature cards and the
  CeleroLab credit. The Content-Security-Policy and SRI stay in place.
- Menu: Exit is now `q` (or `0`) instead of `5`.

### Fixed
- `fade(0)` / `--duration 0` crashed inside pydub; a zero-length fade is now a no-op.

## [2.0.0] - 2026-11-30

Major release: two defaults changed (see **Changed**), so scripts relying on the old behaviour may need `on_exists="overwrite"` or error handling.

### Added
- `process_folder` engine: recursive folders, custom output folder, format conversion, extension
  filter and `--dry-run`; classic functions are thin presets on top of it.
- Non-interactive CLI (`fade`, `loop`, `shuffle`, `silence`, `run`, `ops`), exit codes, `-q/-v`,
  `python -m audioprocess`. The interactive menu remains the default.
- Pipelines (`"trim=30,fade=1,loop=4"`) with an operation whitelist, and TOML presets.
- New operations: `normalize`, `gain`, `trim_silence`, `crossfade_loop`, `speed`, `reverse`,
  `to_mono`, `resample`. New formats: `m4a`, `aiff`/`aif`, `opus`.
- Parallel batches (`jobs`), `bitrate` and `keep_tags` options, `scripts/bench.py`.
- Direct FFmpeg backend with a timeout on every call and an input-duration cap; legacy pydub
  backend selectable with `AUDIOPROCESS_BACKEND=pydub`.
- Safety: `on_exists` policy, atomic writes, size/length limits (`audioprocess.limits`),
  symlink and filesystem-root protection, `SECURITY.md`.
- Tooling: test suite, CI (3.10-3.13, Linux/Windows), gitleaks/pip-audit/npm audit, Dependabot,
  pre-commit, strict typing (`py.typed`), optional Dockerfile.

### Changed
- Source moved to the `src/` layout.
- **Behaviour:** existing outputs are no longer overwritten by default (`on_exists="rename"`).
- **Behaviour:** `loop(0)`, negative durations and unknown positions/directions now raise
  `InvalidParameterError` instead of being ignored.
- Batch functions return a `BatchResult` and never abort the batch because of one bad file.
- `shuffle` keeps leftover milliseconds, fades chunk edges and accepts a `seed`.
- `__version__` is read from the package metadata.
- Landing page: SRI on external CSS, strict Content-Security-Policy.

### Fixed
- `get_audio_duration` (stderr mixed into the result, no timeout).
- Clear error when FFmpeg is missing.
- Failed exports no longer leave partial files, also on Windows.
