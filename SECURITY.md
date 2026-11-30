# Security Policy

## Reporting a vulnerability

Please do **not** open a public issue. Report privately through
[GitHub private vulnerability reporting](https://github.com/ekosistema/audio-process/security/advisories/new)
(Security tab → "Report a vulnerability"). You will get a first answer within 7 days.

## What to keep in mind

- Audio files are decoded by **FFmpeg**, which has had parser vulnerabilities in the past.
  Keep FFmpeg up to date and do not process files from sources you do not trust on a
  machine that holds sensitive data.
- The tool never overwrites existing outputs by default (`on_exists="rename"`) and writes
  results atomically, so an interrupted run does not leave truncated files.
- Input size and output length are capped (see `audioprocess/limits.py`).

## Supported versions

Only the latest release receives security fixes.
