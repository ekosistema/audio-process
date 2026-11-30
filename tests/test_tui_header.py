import io
import re

import pytest

from audioprocess import tui
from audioprocess.tui import ASCII_GLYPHS, UNICODE_GLYPHS, Style

ANSI = re.compile(r"\x1b\[[0-9;]*m")


class Stream(io.StringIO):
    def __init__(self, encoding):
        super().__init__()
        self._encoding = encoding

    @property
    def encoding(self):
        return self._encoding


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    monkeypatch.delenv("AUDIOPROCESS_ASCII", raising=False)
    monkeypatch.setenv("NO_COLOR", "1")


# --- which characters are used ---------------------------------------------------------------------


@pytest.mark.parametrize("encoding", ["utf-8", "UTF-8"])
def test_box_characters_when_the_output_can_show_them(encoding):
    assert tui.glyphs_for(Stream(encoding)) is UNICODE_GLYPHS


@pytest.mark.parametrize("encoding", ["cp437", "cp850"])
def test_old_code_pages_keep_the_frame_but_not_the_em_dash(encoding):
    glyphs = tui.glyphs_for(Stream(encoding))
    assert glyphs.top_left == UNICODE_GLYPHS.top_left and glyphs.dash == "-"
    "".join(vars(glyphs).values()).encode(encoding)  # everything it picked can be printed


@pytest.mark.parametrize("encoding", ["cp1252", "ascii", "latin-1", "not-a-codec", None])
def test_ascii_fallback_when_it_cannot(encoding):
    assert tui.glyphs_for(Stream(encoding)) is ASCII_GLYPHS


def test_environment_variable_forces_ascii(monkeypatch):
    monkeypatch.setenv("AUDIOPROCESS_ASCII", "1")
    assert tui.glyphs_for(Stream("utf-8")) is ASCII_GLYPHS


def test_every_glyph_is_a_single_character():
    for glyphs in (UNICODE_GLYPHS, ASCII_GLYPHS):
        assert all(len(v) == 1 for v in vars(glyphs).values())
    for value in vars(ASCII_GLYPHS).values():
        value.encode("ascii")


# --- banner ----------------------------------------------------------------------------------------------


@pytest.mark.parametrize("glyphs", [UNICODE_GLYPHS, ASCII_GLYPHS])
def test_banner_is_a_four_line_frame_of_even_width(glyphs):
    lines = tui.banner_lines(Style(False), glyphs, columns=100)
    assert len(lines) == 4
    assert {len(line) for line in lines} == {tui.BANNER_WIDTH + 2}
    assert lines[0][0] == glyphs.top_left and lines[0][-1] == glyphs.top_right
    assert lines[3][0] == glyphs.bottom_left and lines[3][-1] == glyphs.bottom_right
    assert lines[1][0] == lines[1][-1] == glyphs.vertical


def test_banner_shows_title_version_and_tagline_centred():
    lines = tui.banner_lines(Style(False), ASCII_GLYPHS, columns=100)
    assert f"Audio Process v{tui.__version__}" in lines[1]
    assert tui.TAGLINE in lines[2]
    for line in lines[1:3]:
        inner = line[1:-1]
        assert abs((len(inner) - len(inner.lstrip())) - (len(inner) - len(inner.rstrip()))) <= 1


@pytest.mark.parametrize("columns", [30, 44, 45])
def test_narrow_terminals_get_a_plain_header_instead_of_a_broken_frame(columns):
    lines = tui.banner_lines(Style(False), UNICODE_GLYPHS, columns=columns)
    assert len(lines) == 2 and lines[0].startswith("Audio Process v")
    assert all(UNICODE_GLYPHS.horizontal not in line for line in lines)


def test_banner_adapts_to_medium_terminals():
    lines = tui.banner_lines(Style(False), ASCII_GLYPHS, columns=60)
    assert len(lines) == 4 and {len(line) for line in lines} == {60}
    assert tui.TAGLINE in lines[2]


def test_colour_does_not_change_the_text():
    plain = tui.banner_lines(Style(False), UNICODE_GLYPHS, columns=100)
    coloured = tui.banner_lines(Style(True), UNICODE_GLYPHS, columns=100)
    assert any("\x1b[" in line for line in coloured)
    assert [ANSI.sub("", line) for line in coloured] == plain


# --- screen boxes ----------------------------------------------------------------------------------------


@pytest.mark.parametrize("glyphs", [UNICODE_GLYPHS, ASCII_GLYPHS])
def test_screen_box_has_three_equal_lines(glyphs):
    lines = tui.box_lines("Fade", Style(False), glyphs)
    assert len(lines) == 3 and {len(line) for line in lines} == {tui.BOX_WIDTH + 2}
    assert "  Fade" in lines[1]


def test_long_titles_do_not_break_the_box():
    lines = tui.box_lines("A" * 80, Style(False), ASCII_GLYPHS)
    assert lines[1].count("|") == 2  # the frame characters are still there


# --- credits ---------------------------------------------------------------------------------------------


def test_credits_name_celerolab_and_link_to_its_site():
    text = " ".join(tui.credit_lines(Style(False), UNICODE_GLYPHS))
    assert "Maintained by CeleroLab" in text and "https://celerolab.com" in text
    ascii_text = " ".join(tui.credit_lines(Style(False), ASCII_GLYPHS))
    ascii_text.encode("ascii")
    assert "Maintained by CeleroLab - https://celerolab.com" in ascii_text


def test_credits_are_dim_not_bold():
    line = tui.credit_lines(Style(True), ASCII_GLYPHS)[1]
    assert "\x1b[2m" in line and "\x1b[1" not in line


# --- on screen -----------------------------------------------------------------------------------------------


def feed(monkeypatch, answers):
    it = iter(answers)

    def fake(prompt=""):
        try:
            return next(it)
        except StopIteration:
            raise EOFError from None

    monkeypatch.setattr("builtins.input", fake)


def test_every_screen_is_framed_and_the_menu_credits_celerolab(monkeypatch, capsys, tmp_path):
    monkeypatch.chdir(tmp_path)
    feed(monkeypatch, ["fade", "q", "split", "q", "settings", "b", "q"])
    tui.run_menu()
    out = capsys.readouterr().out
    assert out.count("Maintained by CeleroLab") == 4  # once per menu display
    assert out.count("https://celerolab.com") == 4
    for title in ("Fade", "Split", "Settings"):
        assert f"{UNICODE_GLYPHS.vertical}  {title}" in out


def test_credits_are_only_on_the_menu_not_on_every_screen(monkeypatch, capsys, tmp_path):
    monkeypatch.chdir(tmp_path)
    feed(monkeypatch, ["fade", "q", "q"])
    tui.run_menu()
    out = capsys.readouterr().out
    assert out.count("Maintained by CeleroLab") == 2  # the two times the menu was shown
    inside_the_fade_screen = out.split(f"{UNICODE_GLYPHS.vertical}  Fade")[1].split(
        "Audio Process v"
    )[0]
    assert "Maintained by" not in inside_the_fade_screen


def test_prompt_mentions_that_names_work(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    seen = []

    def spy(prompt=""):
        seen.append(prompt)
        raise EOFError

    monkeypatch.setattr("builtins.input", spy)
    tui.run_menu()
    assert "(or a name)" in seen[0]
