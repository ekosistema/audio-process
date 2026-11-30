"""The menu redraws in place on a real terminal and prints plainly everywhere else."""

import io

import pytest
from pydub.generators import Sine

from audioprocess import tui

CLEAR = tui.CLEAR_SCREEN
BANNER = "Audio Process v"


def feed(monkeypatch, answers, prompts=None):
    it = iter(answers)

    def fake(prompt=""):
        if prompts is not None:
            prompts.append(prompt)
        try:
            return next(it)
        except StopIteration:
            raise EOFError from None

    monkeypatch.setattr("builtins.input", fake)


@pytest.fixture(autouse=True)
def quiet(monkeypatch, fake_ffmpeg):
    monkeypatch.setenv("NO_COLOR", "1")
    monkeypatch.delenv("AUDIOPROCESS_NO_CLEAR", raising=False)
    monkeypatch.delenv("TERM", raising=False)


@pytest.fixture
def work(tmp_path, monkeypatch, make_wav):
    monkeypatch.chdir(tmp_path)
    make_wav("a.wav", ms=1000)
    return tmp_path


@pytest.fixture
def sticky(monkeypatch):
    monkeypatch.setattr(tui, "sticky_supported", lambda: True)


def run(monkeypatch, capsys, answers, prompts=None):
    feed(monkeypatch, answers, prompts)
    tui.run_menu()
    return capsys.readouterr().out


def screens(out):
    """The text of every screen: what lies between two clear sequences."""
    return out.split(CLEAR)[1:]


# --- when it redraws -----------------------------------------------------------------------------------


def test_plain_when_not_a_terminal(monkeypatch, capsys, work):
    out = run(monkeypatch, capsys, ["q"])
    assert CLEAR not in out and "\x1b" not in out


def test_sticky_support_needs_a_real_interactive_terminal(monkeypatch):
    class Tty(io.StringIO):
        def isatty(self):
            return True

    monkeypatch.setattr(tui, "_enable_windows_ansi", lambda: True)
    monkeypatch.setattr("sys.stdin", Tty())
    monkeypatch.setattr("sys.stdout", Tty())
    assert tui.sticky_supported() is True
    monkeypatch.setattr("sys.stdin", io.StringIO())  # input is piped
    assert tui.sticky_supported() is False
    monkeypatch.setattr("sys.stdin", Tty())
    monkeypatch.setattr("sys.stdout", io.StringIO())  # output is piped
    assert tui.sticky_supported() is False


@pytest.mark.parametrize(("name", "value"), [("AUDIOPROCESS_NO_CLEAR", "1"), ("TERM", "dumb")])
def test_opt_outs(monkeypatch, name, value):
    class Tty(io.StringIO):
        def isatty(self):
            return True

    monkeypatch.setattr(tui, "_enable_windows_ansi", lambda: True)
    monkeypatch.setattr("sys.stdin", Tty())
    monkeypatch.setattr("sys.stdout", Tty())
    monkeypatch.setenv(name, value)
    assert tui.sticky_supported() is False


def test_console_without_ansi_support_stays_plain(monkeypatch):
    class Tty(io.StringIO):
        def isatty(self):
            return True

    monkeypatch.setattr(tui, "_enable_windows_ansi", lambda: False)
    monkeypatch.setattr("sys.stdin", Tty())
    monkeypatch.setattr("sys.stdout", Tty())
    assert tui.sticky_supported() is False


# --- one screen at a time --------------------------------------------------------------------------------


def test_every_screen_starts_with_a_clear_and_the_header(monkeypatch, capsys, work, sticky):
    out = run(monkeypatch, capsys, ["fade", "q", "settings", "b", "q"])
    shown = screens(out)
    assert len(shown) == 5  # menu, fade form, menu, settings, menu
    for text in shown:
        top = "\n".join(text.split("\n")[:5])
        assert BANNER in top  # the framed header is the first thing on every screen


def test_the_menu_is_redrawn_after_an_action_and_after_settings(monkeypatch, capsys, work, sticky):
    out = run(monkeypatch, capsys, ["fade", "q", "settings", "b", "q"])
    shown = screens(out)
    kinds = [
        (
            "menu"
            if "CHANGE EVERY FILE" in s
            else "form"
            if "Fade length" in s or "  Fade" in s
            else "settings"
        )
        for s in shown
    ]
    assert kinds == ["menu", "form", "menu", "settings", "menu"][: len(kinds)]
    assert (
        shown[0].count("CHANGE EVERY FILE") == 1
    )  # the menu appears once per screen, never stacked


def test_a_screen_never_contains_the_previous_one(monkeypatch, capsys, work, sticky):
    out = run(monkeypatch, capsys, ["fade", "q", "q"])
    form = next(s for s in screens(out) if "  Fade" in s and "CHANGE EVERY FILE" not in s)
    assert "WORK ON THE WHOLE FOLDER" not in form  # the menu is gone while the form is shown
    assert "Maintained by" not in form


def test_exit_message_comes_after_the_last_screen(monkeypatch, capsys, work, sticky):
    out = run(monkeypatch, capsys, ["q"])
    assert out.rstrip().endswith("Exiting the program. Goodbye!")
    assert out.count(CLEAR) == 1


@pytest.mark.parametrize(
    ("how", "message"), [("eof", "Exiting..."), ("interrupt", "terminated by user")]
)
def test_leaving_the_menu_any_way_restores_plain_output(
    monkeypatch, capsys, work, sticky, how, message
):
    if how == "eof":
        feed(monkeypatch, [])
    else:

        def boom(prompt=""):
            raise KeyboardInterrupt

        monkeypatch.setattr("builtins.input", boom)
    tui.run_menu()
    assert tui._sticky is False
    assert message in capsys.readouterr().out


# --- results wait for Enter ----------------------------------------------------------------------------------


def test_results_wait_for_enter_before_the_menu_replaces_them(monkeypatch, capsys, work, sticky):
    prompts = []
    out = run(monkeypatch, capsys, ["fade", "", "", "y", "", "q"], prompts)
    assert "Press Enter to go back to the menu" in "".join(prompts)
    result = next(s for s in screens(out) if "Done:" in s)
    assert "a_faded.wav" in result or "Output:" in result
    assert (work / "faded" / "a_faded.wav").exists()
    assert "Same thing from a script" in result  # still on screen, together with what was asked


def test_no_pause_in_plain_mode(monkeypatch, capsys, work):
    prompts = []
    run(monkeypatch, capsys, ["fade", "", "", "y", "q"], prompts)
    assert "Press Enter" not in "".join(prompts)


def test_cancelling_goes_straight_back_without_a_pause(monkeypatch, capsys, work, sticky):
    prompts = []
    out = run(monkeypatch, capsys, ["fade", "q", "q"], prompts)
    assert "Press Enter" not in "".join(prompts)
    assert "Cancelled. Nothing was written." in screens(out)[-1]  # shown under the next menu


def test_declining_the_confirmation_is_a_cancel(monkeypatch, capsys, work, sticky):
    prompts = []
    out = run(monkeypatch, capsys, ["fade", "", "", "n", "q"], prompts)
    assert "Press Enter" not in "".join(prompts)
    assert not (work / "faded").exists()
    assert "Cancelled. Nothing was written." in screens(out)[-1]


def test_information_screens_wait_too(monkeypatch, capsys, tmp_path, sticky):
    monkeypatch.chdir(tmp_path)  # no audio files here
    prompts = []
    out = run(monkeypatch, capsys, ["fade", "", "", "", "q"], prompts)
    assert "Press Enter" in "".join(prompts)
    assert "No audio files found" in out


def test_errors_wait_too(monkeypatch, capsys, work, sticky):
    monkeypatch.setattr("audioprocess.utils.shutil.which", lambda name: None)
    prompts = []
    out = run(monkeypatch, capsys, ["fade", "", "", "y", "", "q"], prompts)
    assert "Error: FFmpeg was not found" in out and "Press Enter" in "".join(prompts)


def test_tools_wait_for_enter_too(monkeypatch, capsys, work, sticky):
    prompts = []
    out = run(monkeypatch, capsys, ["inspect", "", "", "q"], prompts)
    assert "Press Enter" in "".join(prompts)
    assert "a.wav" in out


def test_eof_at_the_pause_exits_cleanly(monkeypatch, capsys, work, sticky):
    out = run(monkeypatch, capsys, ["fade", "", "", "y"])  # input ends at the pause
    assert "Exiting..." in out and tui._sticky is False


# --- messages survive the redraw ---------------------------------------------------------------------------


def test_invalid_choice_is_shown_on_the_redrawn_menu(monkeypatch, capsys, work, sticky):
    out = run(monkeypatch, capsys, ["nonsense", "q"])
    menus = screens(out)
    assert "Invalid choice" not in menus[0]
    assert "Invalid choice. Please try again." in menus[1] and "CHANGE EVERY FILE" in menus[1]
    assert "Invalid choice" not in menus[0] + "".join(menus[2:])


def test_settings_messages_survive_the_redraw(monkeypatch, capsys, work, sticky):
    out = run(monkeypatch, capsys, ["settings", "2", "y", "9", "r", "b", "q"])
    shown = [s for s in screens(out) if "Change which?" in s or "Reset saved settings" in s]
    joined = "\n".join(shown)
    assert "(saved for next time)" in joined
    assert "Please choose 1-4, r or b." in joined
    assert "Saved settings deleted." in joined
    # each message is on the screen that follows the action, not on the one before it
    first = shown[0]
    assert "(saved for next time)" not in first


def test_settings_save_errors_are_shown(monkeypatch, capsys, work, sticky):
    def boom(values):
        raise OSError("disk is read-only")

    monkeypatch.setattr(tui, "save_config", boom)
    out = run(monkeypatch, capsys, ["settings", "2", "y", "b", "q"])
    assert "Could not save the settings: disk is read-only" in out


def test_sticky_flow_with_a_tool_and_a_second_pass(monkeypatch, capsys, work, sticky):
    Sine(330).to_audio_segment(duration=500).export(str(work / "b.wav"), format="wav")
    out = run(monkeypatch, capsys, ["join", "", "", "", "", "y", "", "q"])
    assert (work / "joined" / "joined.wav").exists()
    assert out.count(CLEAR) == 3  # menu, the join screen, the menu again
