import io
from pathlib import Path

import pytest

from audioprocess import tui
from audioprocess.tui import ACTIONS, Settings, Style

GOLDEN = Path(__file__).parent / "golden"


def feed(monkeypatch, answers):
    """Script the user's keystrokes; running out of answers behaves like Ctrl+D."""
    it = iter(answers)

    def fake_input(prompt=""):
        try:
            return next(it)
        except StopIteration:
            raise EOFError from None

    monkeypatch.setattr("builtins.input", fake_input)


@pytest.fixture(autouse=True)
def plain_terminal(monkeypatch, fake_ffmpeg):
    monkeypatch.setenv("NO_COLOR", "1")


@pytest.fixture
def work(tmp_path, monkeypatch, make_wav):
    monkeypatch.chdir(tmp_path)
    make_wav("a.wav", ms=1500)
    return tmp_path


def run(monkeypatch, capsys, answers):
    feed(monkeypatch, answers)
    tui.run_menu()
    return capsys.readouterr().out


# --- menu -----------------------------------------------------------------------


@pytest.mark.parametrize("quit_word", ["q", "0", "exit", "QUIT"])
def test_quit_words(monkeypatch, capsys, work, quit_word):
    assert "Goodbye" in run(monkeypatch, capsys, [quit_word])


def test_invalid_choice_then_quit(monkeypatch, capsys, work):
    out = run(monkeypatch, capsys, ["99", "zzz", "", "q"])
    assert out.count("Invalid choice") == 3


def test_eof_exits_cleanly(monkeypatch, capsys, work):
    assert "Exiting" in run(monkeypatch, capsys, [])


def test_ctrl_c_at_menu_exits(monkeypatch, capsys, work):
    def boom(prompt=""):
        raise KeyboardInterrupt

    monkeypatch.setattr("builtins.input", boom)
    tui.run_menu()
    assert "terminated by user" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("typed", "expected"),
    [
        ("1", "1"), ("7", "7"), ("14", "s"), ("8", "8"), ("13", "13"), ("q", "q"), ("fade", "2"), ("FA", "2"),
        ("sh", "1"), ("si", "4"), ("se", "s"), ("settings", "s"), ("t", "6"), ("n", "5"),
        ("s", None), ("sp", "11"), ("st", "10"), ("lou", "8"), ("l", None), ("p", None), ("15", None), ("", None), ("99", None), ("nope", None),
    ],
)  # fmt: skip
def test_match_menu(typed, expected):
    assert tui._match_menu(typed) == expected


@pytest.mark.parametrize(
    ("golden_file", "ascii_mode"), [("menu.txt", False), ("menu_ascii.txt", True)]
)
def test_menu_matches_golden_file(monkeypatch, capsys, work, golden_file, ascii_mode):
    if ascii_mode:
        monkeypatch.setenv("AUDIOPROCESS_ASCII", "1")
    out = run(monkeypatch, capsys, ["q"])
    normalized = out.replace(str(work), "<DIR>").replace(tui.__version__, "<VERSION>")
    expected = (GOLDEN / golden_file).read_text(encoding="utf-8").replace("\r\n", "\n")
    assert normalized == expected
    for a in ACTIONS:
        assert a.title in out


def test_menu_has_no_escape_codes_when_not_a_terminal(monkeypatch, capsys, work):
    assert "\x1b" not in run(monkeypatch, capsys, ["q"])


def test_ascii_mode_is_pure_ascii_for_the_whole_session(monkeypatch, capsys, work):
    monkeypatch.setenv("AUDIOPROCESS_ASCII", "1")
    out = run(monkeypatch, capsys, ["fade", "", "", "y", "settings", "b", "q"])
    out.encode("ascii")  # legacy consoles and screen readers


def test_missing_ffmpeg_warning(monkeypatch, capsys, work):
    monkeypatch.setattr("audioprocess.tui.shutil.which", lambda name: None)
    assert "FFmpeg was not found" in run(monkeypatch, capsys, ["q"])


# --- running an action -------------------------------------------------------------


def test_fade_end_to_end(monkeypatch, capsys, work):
    out = run(monkeypatch, capsys, ["2", "0.1", "", "y", "q"])
    assert "Found 1 file(s)" in out and "1 processed" in out
    assert (work / "faded" / "a_faded.wav").exists()
    assert "Same thing from a script" in out
    assert "audioprocess fade" in out and "--duration 0.1" in out


def test_choose_by_name(monkeypatch, capsys, work):
    out = run(monkeypatch, capsys, ["fade", "", "", "y", "q"])
    assert "1 processed" in out


def test_enter_accepts_every_default(monkeypatch, capsys, work):
    out = run(monkeypatch, capsys, ["2", "", "", "", "q"])
    assert "1 processed" in out
    assert "--duration" not in out.split("Same thing from a script")[1]  # defaults are omitted


def test_numbers_are_validated_and_reasked(monkeypatch, capsys, work):
    out = run(monkeypatch, capsys, ["2", "abc", "-5", "700", "0.1", "", "y", "q"])
    assert out.count("Please enter a number between 0 and 600") == 3
    assert "1 processed" in out


def test_integer_prompt_rejects_decimals(monkeypatch, capsys, work):
    out = run(monkeypatch, capsys, ["1", "2.5", "4", "", "", "y", "q"])
    assert "whole number between 1 and 4096" in out and "1 processed" in out


def test_help_inside_prompt(monkeypatch, capsys, work):
    out = run(monkeypatch, capsys, ["2", "?", "", "", "n", "q"])
    assert "Length of the fade" in out


def test_cancel_with_q_returns_to_menu_and_writes_nothing(monkeypatch, capsys, work):
    out = run(monkeypatch, capsys, ["2", "q", "3", "4", "q", "q"])
    assert out.count("Cancelled") == 2 and "Goodbye" in out
    assert not (work / "faded").exists() and not (work / "looped").exists()


def test_declining_confirmation_writes_nothing(monkeypatch, capsys, work):
    out = run(monkeypatch, capsys, ["2", "", "", "n", "q"])
    assert "Nothing was written" in out
    assert not (work / "faded").exists()


def test_preview_comes_before_any_write(monkeypatch, capsys, work):
    seen = []
    real_input = None

    def spy(prompt=""):
        if "Process 1 file" in prompt:
            seen.append((work / "faded").exists())
        return real_input(prompt)

    feed(monkeypatch, ["2", "", "", "y", "q"])
    real_input = __import__("builtins").input
    monkeypatch.setattr("builtins.input", spy)
    tui.run_menu()
    assert seen == [False]


def test_no_files_found_explains_and_does_not_ask(monkeypatch, capsys, tmp_path):
    monkeypatch.chdir(tmp_path)
    out = run(monkeypatch, capsys, ["2", "", "", "q"])
    assert "No audio files found" in out and "Tip: turn on sub-folders" in out
    assert "[Y/n]" not in out  # no confirmation is asked when there is nothing to process


def test_nothing_to_do_when_skipping_existing(monkeypatch, capsys, work):
    run(monkeypatch, capsys, ["2", "", "", "y", "q"])
    out = run(monkeypatch, capsys, ["settings", "4", "skip", "b", "2", "", "", "q"])
    assert "Nothing to do" in out


def test_second_run_keeps_both_files_by_default(monkeypatch, capsys, work):
    run(monkeypatch, capsys, ["2", "", "", "y", "q"])
    run(monkeypatch, capsys, ["2", "", "", "y", "q"])
    assert sorted(p.name for p in (work / "faded").iterdir()) == ["a_faded.wav", "a_faded_1.wav"]


def test_failed_files_are_listed(monkeypatch, capsys, work):
    (work / "bad.wav").write_bytes(b"garbage")
    out = run(monkeypatch, capsys, ["2", "", "", "y", "q"])
    assert "1 processed" in out and "1 failed" in out and "bad.wav" in out


def test_library_errors_do_not_crash_the_menu(monkeypatch, capsys, work):
    monkeypatch.setattr("audioprocess.utils.shutil.which", lambda name: None)
    out = run(monkeypatch, capsys, ["2", "", "", "y", "q"])
    assert "Error: FFmpeg was not found" in out and "Goodbye" in out


def test_ctrl_c_while_processing_returns_to_menu(monkeypatch, capsys, work):
    calls = []
    real = tui.process_folder

    def flaky(*a, **k):
        calls.append(k.get("dry_run", False))
        if not k.get("dry_run"):
            raise KeyboardInterrupt
        return real(*a, **k)

    monkeypatch.setattr(tui, "process_folder", flaky)
    out = run(monkeypatch, capsys, ["2", "", "", "y", "q"])
    assert "Cancelled" in out and "Goodbye" in out and calls == [True, False]


@pytest.mark.parametrize(
    ("answers", "expect"),
    [
        (["1", "4", "", "", "y", "q"], "1 processed"),  # shuffle
        (["3", "2", "", "0.05", "", "", "y", "q"], "1 processed"),  # loop with crossfade
        (["4", "0.5", "both", "y", "q"], "1 processed"),  # silence
        (["4", "0.5", "a", "y", "q"], "1 processed"),  # legacy alias a = start
        (["5", "", "y", "q"], "1 processed"),  # normalize
        (["6", "", "y", "q"], "1 processed"),  # trim silence
    ],
)
def test_every_action_runs(monkeypatch, capsys, work, answers, expect):
    assert expect in run(monkeypatch, capsys, answers)


def test_silence_position_is_applied(monkeypatch, capsys, work):
    from audioprocess import AudioTrack

    run(monkeypatch, capsys, ["4", "1", "start", "y", "q"])
    out = AudioTrack(work / "silenced" / "a_silenced.wav")
    assert out.duration == pytest.approx(2.5, abs=0.02)
    assert out.audio[:900].max == 0 and out.audio[-100:].max > 0


def test_loop_crossfade_uses_crossfade_loop(monkeypatch, capsys, work):
    from audioprocess import AudioTrack

    run(monkeypatch, capsys, ["3", "2", "0", "0.5", "", "", "y", "q"])
    out = AudioTrack(work / "looped" / "a_looped.wav")
    assert out.duration == pytest.approx(2 * 1.5 - 0.5, abs=0.03)


def test_pipeline_action_validates_and_lists_operations(monkeypatch, capsys, work):
    out = run(monkeypatch, capsys, ["7", "?", "bogus=1", "mono,reverse", "y", "q"])
    assert "trim_silence=threshold" in out  # '?' lists operations
    assert "Unknown operation 'bogus'" in out  # bad pipeline is re-asked
    assert "1 processed" in out
    assert "--pipeline mono,reverse" in out


# --- settings -----------------------------------------------------------------------


def test_settings_change_and_are_shown_in_the_menu(monkeypatch, capsys, work):
    sub = work / "sub"
    sub.mkdir()
    out = run(
        monkeypatch,
        capsys,
        ["settings", "1", str(sub), "2", "y", "3", "flac", "4", "skip", "b", "q"],
    )
    last_menu = out.rsplit("Audio Process", 1)[1]
    assert f"Folder: {sub.resolve()}" in last_menu
    assert "Sub-folders: included" in last_menu
    assert "Output format: flac" in last_menu
    assert "Existing files: skip" in last_menu


def test_settings_reject_bad_folder(monkeypatch, capsys, work):
    out = run(monkeypatch, capsys, ["settings", "1", str(work / "nope"), "", "b", "q"])
    assert "is not a folder" in out


def test_settings_reject_bad_number(monkeypatch, capsys, work):
    assert "Please choose 1-4, r or b" in run(monkeypatch, capsys, ["settings", "9", "b", "q"])


def test_recursive_and_format_settings_are_used(monkeypatch, capsys, work, make_wav):
    (work / "deep").mkdir()
    make_wav("b.wav", folder=work / "deep")
    out = run(monkeypatch, capsys, ["settings", "2", "y", "3", "flac", "b", "2", "", "", "y", "q"])
    assert "Found 2 file(s)" in out and "2 processed" in out
    assert (work / "faded" / "a_faded.flac").exists()
    assert (work / "faded" / "deep" / "b_faded.flac").exists()
    cmd = out.split("Same thing from a script")[1]
    assert "--recursive" in cmd and "--format flac" in cmd


def test_cancel_inside_settings_keeps_old_value(monkeypatch, capsys, work):
    out = run(monkeypatch, capsys, ["settings", "3", "q", "b", "q"])
    assert "Output format: same as input" in out.rsplit("Audio Process", 1)[1]


# --- equivalent command ---------------------------------------------------------------


def action(title):
    return next(a for a in ACTIONS if a.title == title)


def test_equivalent_command_omits_defaults():
    s = Settings(folder=Path("/music"))
    values = {p.name: p.default for p in action("Fade").params}
    cmd = tui.equivalent_command(action("Fade"), values, s)
    assert cmd.startswith("audioprocess fade") and "--" not in cmd


def test_equivalent_command_includes_changes_and_settings():
    s = Settings(folder=Path("/music"), recursive=True, output_format="mp3", on_exists="skip")
    values = {"duration": 2.5, "max_duration": 30.0}
    cmd = tui.equivalent_command(action("Fade"), values, s)
    for part in (
        "--duration 2.5",
        "--max-duration 30",
        "--recursive",
        "--format mp3",
        "--on-exists skip",
    ):
        assert part in cmd


def test_equivalent_command_silence_always_explicit():
    s = Settings(folder=Path("/music"))
    cmd = tui.equivalent_command(action("Silence"), {"duration": 1.0, "position": "end"}, s)
    assert "--duration 1" in cmd and "--position end" in cmd


def test_equivalent_command_quotes_paths_with_spaces():
    s = Settings(folder=Path("/my music"))
    cmd = tui.equivalent_command(action("Normalize"), {"headroom": 0.1}, s)
    assert "my music" in cmd and ('my music"' in cmd or "my music'" in cmd)  # quoted
    assert "--pipeline normalize=0.1" in cmd


def test_equivalent_commands_actually_parse():
    """Every command the menu prints must be accepted by the real CLI parser."""
    from audioprocess import cli

    s = Settings(folder=Path("."), recursive=True, output_format="mp3", on_exists="skip")
    for a in ACTIONS:
        values = {p.name: p.default for p in a.params}
        parts = tui.equivalent_command(a, values, s)
        import shlex

        argv = shlex.split(parts, posix=True)[1:]
        cli.build_parser().parse_args(argv)


# --- prompts and colour ---------------------------------------------------------------


def test_ask_choice_accepts_prefix_alias_and_default(monkeypatch):
    feed(monkeypatch, ["bo", "d", ""])
    kw = {"aliases": {"a": "start", "d": "end"}}
    assert tui.ask_choice("x", ("start", "end", "both"), "end", **kw) == "both"
    assert tui.ask_choice("x", ("start", "end", "both"), "end", **kw) == "end"
    assert tui.ask_choice("x", ("start", "end", "both"), "start", **kw) == "start"


def test_ask_choice_ambiguous_prefix_is_rejected(monkeypatch, capsys):
    feed(monkeypatch, ["s", "end"])
    assert tui.ask_choice("x", ("start", "stop", "end"), "end") == "end"
    assert "Please choose one of" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("typed", "expected"), [("y", True), ("YES", True), ("n", False), ("", True)]
)
def test_ask_yes_no(monkeypatch, typed, expected):
    feed(monkeypatch, [typed])
    assert tui.ask_yes_no("ok?") is expected


def test_ask_yes_no_default_false_and_retry(monkeypatch, capsys):
    feed(monkeypatch, ["maybe", ""])
    assert tui.ask_yes_no("ok?", default=False) is False
    assert "answer y or n" in capsys.readouterr().out


def test_style_disabled_is_identity_and_enabled_adds_codes():
    off, on = Style(False), Style(True)
    for name in ("bold", "dim", "green", "yellow", "red", "cyan"):
        assert getattr(off, name)("x") == "x"
        assert getattr(on, name)("x").startswith("\x1b[") and "x" in getattr(on, name)("x")


class FakeStream(io.StringIO):
    def __init__(self, tty):
        super().__init__()
        self._tty = tty

    def isatty(self):
        return self._tty


def test_color_enabled_rules(monkeypatch):
    monkeypatch.delenv("NO_COLOR", raising=False)
    monkeypatch.delenv("TERM", raising=False)
    monkeypatch.setattr(tui, "_enable_windows_ansi", lambda: True)
    assert tui.color_enabled(FakeStream(True)) is True
    assert tui.color_enabled(FakeStream(False)) is False  # piped output
    monkeypatch.setenv("NO_COLOR", "1")
    assert tui.color_enabled(FakeStream(True)) is False
    monkeypatch.delenv("NO_COLOR")
    monkeypatch.setenv("TERM", "dumb")
    assert tui.color_enabled(FakeStream(True)) is False


def test_color_off_when_console_cannot_do_ansi(monkeypatch):
    monkeypatch.delenv("NO_COLOR", raising=False)
    monkeypatch.delenv("TERM", raising=False)
    monkeypatch.setattr(tui, "_enable_windows_ansi", lambda: False)
    assert tui.color_enabled(FakeStream(True)) is False


def test_colored_menu_still_contains_the_same_text(monkeypatch, capsys, work):
    monkeypatch.delenv("NO_COLOR")
    monkeypatch.setattr(tui, "color_enabled", lambda stream=None: True)
    out = run(monkeypatch, capsys, ["q"])
    assert "\x1b[" in out
    import re

    stripped = re.sub(r"\x1b\[[0-9;]*m", "", out)
    assert "Shuffle" in stripped and "Quit" in stripped and "Goodbye" in stripped
