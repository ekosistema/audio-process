"""
Persistent user settings (``audioprocess config``).

A small TOML file holds defaults that the command line and the interactive menu both use.
Precedence, strongest first: command-line flag, preset file, this config, built-in default.

Location: ``%APPDATA%\\audioprocess\\config.toml`` on Windows, ``$XDG_CONFIG_HOME/audioprocess/``
(or ``~/.config/audioprocess/``) elsewhere. Set ``AUDIOPROCESS_CONFIG`` to use another file.
"""

from __future__ import annotations

import json
import os
import sys
import uuid
from pathlib import Path
from typing import Any

from .exceptions import InvalidParameterError, UnsupportedFormatError
from .processing import ON_EXISTS_POLICIES, normalize_extensions

if sys.version_info >= (3, 11):
    import tomllib
else:  # Python 3.10
    import tomli as tomllib

#: Settings that can be stored, with the Python type each must have.
CONFIG_KEYS: dict[str, type] = {
    "folder": str,
    "recursive": bool,
    "output_format": str,
    "on_exists": str,
    "jobs": int,
    "bitrate": str,
    "keep_tags": bool,
}


def config_path() -> Path:
    """Where the settings file lives (it may not exist yet)."""
    override = os.environ.get("AUDIOPROCESS_CONFIG")
    if override:
        return Path(override)
    return _default_dir(windows=os.name == "nt") / "config.toml"


def _default_dir(windows: bool) -> Path:
    if windows:
        base = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return base / "audioprocess"


def validate_config(data: dict[str, Any]) -> dict[str, Any]:
    """Check keys, types and values; returns ``data`` (normalised) or raises."""
    unknown = set(data) - set(CONFIG_KEYS)
    if unknown:
        raise InvalidParameterError(
            f"Unknown setting(s) {sorted(unknown)}. Allowed: {sorted(CONFIG_KEYS)}."
        )
    clean: dict[str, Any] = {}
    for key, value in data.items():
        expected = CONFIG_KEYS[key]
        if isinstance(value, bool) != (expected is bool) or not isinstance(value, expected):
            raise InvalidParameterError(f"Setting '{key}' must be of type {expected.__name__}.")
        clean[key] = value
    if "on_exists" in clean and clean["on_exists"] not in ON_EXISTS_POLICIES:
        raise InvalidParameterError(f"on_exists must be one of {ON_EXISTS_POLICIES}.")
    if "jobs" in clean and clean["jobs"] < 1:
        raise InvalidParameterError("jobs must be >= 1.")
    if "output_format" in clean:
        try:
            clean["output_format"] = normalize_extensions([clean["output_format"]])[0].lstrip(".")
        except UnsupportedFormatError as e:
            raise InvalidParameterError(str(e)) from e
    return clean


def load_config(path: Path | None = None) -> dict[str, Any]:
    """Read the settings; a missing file means no settings."""
    target = path or config_path()
    if not target.is_file():
        return {}
    try:
        with open(target, "rb") as fh:
            data = tomllib.load(fh)
    except (tomllib.TOMLDecodeError, OSError, UnicodeDecodeError) as e:
        raise InvalidParameterError(f"Cannot read settings file {target}: {e}") from e
    return validate_config(data)


def load_config_or_warn(path: Path | None = None) -> dict[str, Any]:
    """Like :func:`load_config`, but a damaged file only prints a warning (and is ignored)."""
    try:
        return load_config(path)
    except InvalidParameterError as e:
        print(f"Warning: ignoring settings file. {e}", file=sys.stderr)
        return {}


def _toml_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    return json.dumps(value, ensure_ascii=True)  # a valid TOML basic string


def save_config(values: dict[str, Any], path: Path | None = None) -> Path:
    """Write the settings atomically (temporary file, then replace)."""
    target = path or config_path()
    clean = validate_config(values)
    body = "# audioprocess settings (edit with `audioprocess config`)\n" + "".join(
        f"{key} = {_toml_value(clean[key])}\n" for key in CONFIG_KEYS if key in clean
    )
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f".{target.name}.{uuid.uuid4().hex}.part")
    try:
        tmp.write_text(body, encoding="utf-8")
        os.replace(tmp, target)
    finally:
        tmp.unlink(missing_ok=True)
    return target


def parse_value(key: str, raw: str) -> Any:
    """Turn the text typed on the command line into the right type for ``key``."""
    if key not in CONFIG_KEYS:
        raise InvalidParameterError(f"Unknown setting '{key}'. Allowed: {sorted(CONFIG_KEYS)}.")
    kind = CONFIG_KEYS[key]
    if kind is bool:
        lowered = raw.strip().lower()
        if lowered in ("true", "yes", "on", "1"):
            return True
        if lowered in ("false", "no", "off", "0"):
            return False
        raise InvalidParameterError(f"'{raw}' is not a valid value for '{key}' (true or false).")
    if kind is int:
        try:
            return int(raw)
        except ValueError as e:
            raise InvalidParameterError(f"'{raw}' is not a whole number for '{key}'.") from e
    return raw


def set_value(key: str, raw: str, path: Path | None = None) -> dict[str, Any]:
    """Store one setting (validated) and return all settings."""
    values = load_config(path)
    values[key] = parse_value(key, raw)
    validate_config(values)
    save_config(values, path)
    return load_config(path)


def unset_value(key: str, path: Path | None = None) -> dict[str, Any]:
    """Remove one setting and return the remaining ones."""
    if key not in CONFIG_KEYS:
        raise InvalidParameterError(f"Unknown setting '{key}'. Allowed: {sorted(CONFIG_KEYS)}.")
    values = load_config(path)
    values.pop(key, None)
    save_config(values, path)
    return values


def reset_config(path: Path | None = None) -> bool:
    """Delete the settings file. Returns whether there was one."""
    target = path or config_path()
    if target.is_file():
        target.unlink()
        return True
    return False
