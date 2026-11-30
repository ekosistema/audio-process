import shlex
import shutil

import pytest
from pydub import AudioSegment
from pydub.generators import Sine

from audioprocess import AudioTrack, cli, tui
from audioprocess.tui import ACTIONS, MENU_ITEMS, TOOLS, Settings

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")


def feed(monkeypatch, answers):
    it = iter(answers)

    def fake_input(prompt=""):
        try:
            return next(it)
        except StopIteration:
            raise EOFError from None

    monkeypatch.setattr("builtins.input", fake_input)


def run(monkeypatch, capsys, answers):
    feed(monkeypatch, answers)
    tui.run_menu()
    return capsys.readouterr().out


@pytest.fixture(autouse=True)
def plain(monkeypatch):
    monkeypatch.setenv("NO_COLOR", "1")


def takes(ms=800):
    s = AudioSegment.silent(1000)
    return (
        Sine(440).to_audio_segment(duration=ms)
        + s
        + Sine(330).to_audio_segment(duration=ms)
        + s
        + Sine(220).to_audio_segment(duration=ms)
    )


@pytest.fixture
def work(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    Sine(440).to_audio_segment(duration=3000).apply_gain(-24).export(
        str(tmp_path / "a.wav"), format="wav"
    )
    return tmp_path


def number(title):
    return str(next(i for i, item in enumerate(MENU_ITEMS, 1) if item.title == title))


# --- numbering ------------------------------------------------------------------------------------


def test_menu_numbers_are_stable_and_tools_follow_actions():
    assert [a.title for a in ACTIONS[:7]] == [
        "Shuffle", "Fade", "Loop", "Silence", "Normalize", "Trim silence", "Pipeline",
    ]  # fmt: skip
    assert [t.title for t in TOOLS] == ["Split", "Join", "Inspect"]
    assert MENU_ITEMS == (*ACTIONS, *TOOLS)


def test_every_item_has_a_distinct_unambiguous_name():
    firsts = [item.title.lower() for item in MENU_ITEMS]
    assert len(set(firsts)) == len(firsts)
    for item in MENU_ITEMS:
        assert tui._match_menu(item.title) == number(item.title)


def test_menu_shows_the_two_groups(monkeypatch, capsys, work):
    out = run(monkeypatch, capsys, ["q"])
    assert "CHANGE EVERY FILE" in out and "WORK ON THE WHOLE FOLDER" in out
    assert out.index("CHANGE EVERY FILE") < out.index("Split") < out.index("Settings")


# --- new simple actions -----------------------------------------------------------------------------


@needs_ffmpeg
def test_loudness_action_reaches_the_target(monkeypatch, capsys, work):
    out = run(monkeypatch, capsys, [number("Loudness"), "-20", "0", "y", "q"])
    assert "1 processed" in out and "--pipeline lufs=-20:0" in out
    assert AudioTrack(work / "processed" / "a_loudness.wav").loudness() == pytest.approx(
        -20, abs=0.4
    )


@needs_ffmpeg
def test_pitch_action_keeps_length(monkeypatch, capsys, work):
    out = run(monkeypatch, capsys, [number("Pitch"), "12", "y", "q"])
    assert "1 processed" in out and "--pipeline pitch=12" in out
    assert AudioTrack(work / "processed" / "a_pitched.wav").duration == pytest.approx(3.0, abs=0.02)


@needs_ffmpeg
def test_stretch_action_changes_length(monkeypatch, capsys, work):
    run(monkeypatch, capsys, [number("Stretch"), "2", "y", "q"])
    assert AudioTrack(work / "processed" / "a_stretched.wav").duration == pytest.approx(
        1.5, abs=0.02
    )


@pytest.mark.parametrize(
    ("title", "bad"), [("Loudness", "-100"), ("Pitch", "30"), ("Stretch", "9")]
)
def test_new_actions_validate_ranges(monkeypatch, capsys, work, title, bad):
    out = run(monkeypatch, capsys, [number(title), bad, "q"])
    assert "Please enter a number between" in out


# --- Split -----------------------------------------------------------------------------------------------


@needs_ffmpeg
def test_split_flow(monkeypatch, capsys, tmp_path):
    monkeypatch.chdir(tmp_path)
    takes().export(str(tmp_path / "session.wav"), format="wav")
    out = run(monkeypatch, capsys, [number("Split"), "", "", "", "", "y", "q"])
    assert "Found 1 file(s)" in out and "session_split_###.wav" in out
    assert "1 processed" in out and "3 file(s) written" in out
    assert sorted(p.name for p in (tmp_path / "split").iterdir()) == [
        "session_split_001.wav", "session_split_002.wav", "session_split_003.wav",
    ]  # fmt: skip
    assert "audioprocess split" in out


@needs_ffmpeg
def test_split_command_line_equivalent_includes_changed_values(monkeypatch, capsys, tmp_path):
    monkeypatch.chdir(tmp_path)
    takes().export(str(tmp_path / "session.wav"), format="wav")
    out = run(monkeypatch, capsys, [number("Split"), "-40", "0.6", "", "", "y", "q"])
    cmd = out.split("Same thing from a script:")[1]
    assert "--threshold -40" in cmd and "--min-silence 0.6" in cmd and "--keep-silence" not in cmd


def test_split_with_no_files_explains(monkeypatch, capsys, tmp_path):
    monkeypatch.chdir(tmp_path)
    out = run(monkeypatch, capsys, [number("Split"), "", "", "", "", "q"])
    assert "No audio files found" in out and "[Y/n]" not in out


def test_split_cancel_writes_nothing(monkeypatch, capsys, work):
    out = run(monkeypatch, capsys, [number("Split"), "q", "q"])
    assert "Cancelled" in out and not (work / "split").exists()


# --- Join --------------------------------------------------------------------------------------------------


@pytest.fixture
def parts(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    for n, ms in (("a.wav", 500), ("b.wav", 700)):
        Sine(440).to_audio_segment(duration=ms).export(str(tmp_path / n), format="wav")
    return tmp_path


def test_join_flow(monkeypatch, capsys, parts):
    out = run(monkeypatch, capsys, [number("Join"), "album", "", "0.5", "", "y", "q"])
    assert "Found 2 file(s)" in out and "album.wav" in out and "1 processed" not in out
    assert AudioTrack(parts / "joined" / "album.wav").duration == pytest.approx(1.7, abs=0.02)
    cmd = out.split("Same thing from a script:")[1]
    assert "audioprocess concat" in cmd and "--name album" in cmd and "--gap 0.5" in cmd


def test_join_defaults_and_equivalent_command(monkeypatch, capsys, parts):
    out = run(monkeypatch, capsys, [number("Join"), "", "", "", "", "y", "q"])
    assert (parts / "joined" / "joined.wav").exists()
    cmd = out.split("Same thing from a script:")[1]
    assert "--name" not in cmd and "--gap" not in cmd


def test_join_rejects_unsafe_names_and_reasks(monkeypatch, capsys, parts):
    out = run(monkeypatch, capsys, [number("Join"), "a/b", "x?", "ok", "", "", "", "y", "q"])
    assert out.count("Use a plain file name") == 2
    assert (parts / "joined" / "ok.wav").exists()


def test_join_help_text(monkeypatch, capsys, parts):
    out = run(monkeypatch, capsys, [number("Join"), "?", "", "", "", "", "n", "q"])
    assert "inside the output folder" in out and "Nothing was written" in out


def test_join_with_no_files(monkeypatch, capsys, tmp_path):
    monkeypatch.chdir(tmp_path)
    out = run(monkeypatch, capsys, [number("Join"), "", "", "", "", "q"])
    assert "No audio files found" in out and "[Y/n]" not in out


def test_join_when_the_result_exists_and_policy_is_skip(monkeypatch, capsys, parts):
    run(monkeypatch, capsys, [number("Join"), "", "", "", "", "y", "q"])
    # settings are saved between sessions, so the second session starts with 'skip' already on
    out = run(
        monkeypatch, capsys, ["settings", "4", "skip", "b", number("Join"), "", "", "", "", "q"]
    )
    assert "Nothing to do: joined.wav already exists" in out


def test_join_declined(monkeypatch, capsys, parts):
    out = run(monkeypatch, capsys, [number("Join"), "", "", "", "", "n", "q"])
    assert "Nothing was written" in out and not (parts / "joined").exists()


# --- Inspect -----------------------------------------------------------------------------------------------


@needs_ffmpeg
def test_inspect_flow_prints_a_table_and_the_command(monkeypatch, capsys, work):
    out = run(monkeypatch, capsys, [number("Inspect"), "", "q"])
    assert "File" in out and "a.wav" in out and "LUFS" in out
    assert "audioprocess inspect" in out and "--quick" not in out
    assert not (work / "processed").exists()  # read-only


@needs_ffmpeg
def test_inspect_quick_and_recursive(monkeypatch, capsys, work):
    (work / "deep").mkdir()
    Sine(220).to_audio_segment(duration=500).export(str(work / "deep" / "d.wav"), format="wav")
    out = run(monkeypatch, capsys, ["settings", "2", "y", "b", number("Inspect"), "y", "q"])
    assert "deep/d.wav" in out and "quick mode" in out
    cmd = out.split("Same thing from a script:")[1]
    assert "--quick" in cmd and "--recursive" in cmd and "--format" not in cmd


def test_inspect_empty_folder(monkeypatch, capsys, tmp_path):
    monkeypatch.chdir(tmp_path)
    out = run(monkeypatch, capsys, [number("Inspect"), "", "q"])
    assert "No audio files found" in out and "Same thing from a script" not in out


# --- every printed command is real -------------------------------------------------------------------------


def test_every_equivalent_command_is_accepted_by_the_real_parser():
    settings = Settings(folder=tui.Path("."), recursive=True, output_format="mp3", on_exists="skip")
    for item in MENU_ITEMS:
        values = {p.name: p.default for p in item.params}
        argv = shlex.split(tui.equivalent_command(item, values, settings))[1:]
        cli.build_parser().parse_args(argv)


def test_inspect_command_does_not_get_flags_it_does_not_understand():
    settings = Settings(folder=tui.Path("."), recursive=True, output_format="mp3", on_exists="skip")
    inspect_tool = next(t for t in TOOLS if t.title == "Inspect")
    cmd = tui.equivalent_command(inspect_tool, {"quick": False}, settings)
    assert "--recursive" in cmd and "--format" not in cmd and "--on-exists" not in cmd


# --- progress counters --------------------------------------------------------------------------------------


def test_batch_result_found_counts_inputs(tmp_path, make_wav, fake_ffmpeg):
    from audioprocess import concat_folder, process_folder

    make_wav("a.wav", ms=300)
    make_wav("b.wav", ms=300)
    assert process_folder(tmp_path, "mono", dry_run=True).found == 2
    assert concat_folder(tmp_path, dry_run=True).found == 2
    assert process_folder(tmp_path, "mono", extensions=["flac"], dry_run=True).found == 0


def test_run_based_entries_name_their_results_after_the_process(monkeypatch, capsys, work):
    out = run(monkeypatch, capsys, [number("Normalize"), "", "y", "q"])
    assert (work / "processed" / "a_normalized.wav").exists()
    assert "--suffix _normalized" in out.split("Same thing from a script:")[1]


def test_the_printed_suffix_gives_the_same_name_from_the_cli(monkeypatch, capsys, work):
    run(monkeypatch, capsys, [number("Trim silence"), "", "y", "q"])
    assert (work / "processed" / "a_trimmed.wav").exists()
    assert (
        cli.main(
            [
                "run",
                str(work),
                "--pipeline",
                "trim_silence",
                "--suffix",
                "_trimmed",
                "-q",
                "--on-exists",
                "overwrite",
            ]
        )
        == 0
    )
    assert sorted(p.name for p in (work / "processed").iterdir()) == ["a_trimmed.wav"]


def test_classic_entries_need_no_suffix_flag(monkeypatch, capsys, work):
    out = run(monkeypatch, capsys, [number("Fade"), "", "", "y", "q"])
    assert "--suffix" not in out.split("Same thing from a script:")[1]
    assert (work / "faded" / "a_faded.wav").exists()
