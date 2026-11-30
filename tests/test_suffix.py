import shutil

import pytest
from pydub import AudioSegment
from pydub.generators import Sine

from audioprocess import InvalidParameterError, cli, process_folder, split_folder, watch_folder

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")


@pytest.fixture
def folder(tmp_path, make_wav, fake_ffmpeg):
    make_wav("kick.wav", ms=400)
    (tmp_path / "sub").mkdir()
    make_wav("snare.wav", ms=400, folder=tmp_path / "sub")
    return tmp_path


def names(directory):
    return sorted(p.relative_to(directory).as_posix() for p in directory.rglob("*.wav"))


# --- the process name goes after the original name ------------------------------------------------


def test_default_naming_is_name_then_process(folder):
    result = process_folder(folder, "mono")
    assert names(result.output_dir) == ["kick_processed.wav"]


def test_each_classic_command_names_results_after_its_process(folder, capsys):
    for command, extra, folder_name, suffix in [
        ("fade", [], "faded", "_faded"),
        ("loop", ["--iterations", "2"], "looped", "_looped"),
        ("shuffle", ["--chunks", "4"], "shuffled", "_shuffled"),
        ("silence", ["--duration", "0.1"], "silenced", "_silenced"),
    ]:
        assert cli.main([command, str(folder), *extra, "-q"]) == 0
        assert (folder / folder_name / f"kick{suffix}.wav").exists(), command


def test_prefix_and_suffix_wrap_the_name(folder):
    result = process_folder(folder, "mono", prefix="my_", suffix="_v2")
    assert names(result.output_dir) == ["my_kick_v2.wav"]


def test_empty_suffix_keeps_the_original_name(folder):
    result = process_folder(folder, "mono", suffix="")
    assert names(result.output_dir) == ["kick.wav"]


def test_suffix_is_kept_in_subfolders_and_with_format_conversion(folder):
    result = process_folder(folder, "mono", recursive=True, output_format="flac", suffix="_x")
    assert sorted(
        p.relative_to(result.output_dir).as_posix() for p in result.output_dir.rglob("*.flac")
    ) == [
        "kick_x.flac",
        "sub/snare_x.flac",
    ]


def test_collisions_still_get_a_counter_after_the_suffix(folder):
    process_folder(folder, "mono")
    second = process_folder(folder, "mono")
    assert names(second.output_dir) == ["kick_processed.wav", "kick_processed_1.wav"]


def test_template_wins_over_prefix_and_suffix(folder):
    result = process_folder(folder, "mono", prefix="a_", suffix="_b", name_template="{stem}_t")
    assert names(result.output_dir) == ["kick_t.wav"]


def test_dry_run_shows_the_new_names(folder):
    plan = process_folder(folder, "mono", dry_run=True, suffix="_dry")
    assert plan.planned == ["kick_dry.wav"]


# --- the affixes cannot escape the output folder -----------------------------------------------------


@pytest.mark.parametrize("bad", ["../x", "a/b", "a\\b", "x:", "q?", "a|b", "tab\there"])
@pytest.mark.parametrize("which", ["prefix", "suffix"])
def test_unsafe_affixes_are_rejected_before_any_work(folder, bad, which):
    with pytest.raises(InvalidParameterError, match=which):
        process_folder(folder, "mono", **{which: bad})
    assert not (folder / "processed").exists()


def test_cli_reports_an_unsafe_suffix(folder, capsys):
    assert cli.main(["run", str(folder), "--pipeline", "mono", "--suffix", "../x"]) == 1
    assert capsys.readouterr().err.startswith("Error:")


# --- command line and presets ----------------------------------------------------------------------------


def test_cli_suffix_flag_and_default(folder):
    cli.main(["run", str(folder), "--pipeline", "mono", "-q"])
    cli.main(["run", str(folder), "--pipeline", "mono", "--suffix", "_clean", "-q"])
    assert names(folder / "processed") == ["kick_clean.wav", "kick_processed.wav"]


def test_a_prefix_on_its_own_keeps_the_old_prefix_only_naming(folder):
    cli.main(["run", str(folder), "--pipeline", "mono", "--prefix", "pre_", "-q"])
    assert names(folder / "processed") == ["pre_kick.wav"]


def test_prefix_and_suffix_together(folder):
    cli.main(
        ["run", str(folder), "--pipeline", "mono", "--prefix", "pre_", "--suffix", "_post", "-q"]
    )
    assert names(folder / "processed") == ["pre_kick_post.wav"]


def test_preset_suffix_and_flag_precedence(folder, tmp_path):
    preset = tmp_path / "p.toml"
    preset.write_text('pipeline = "mono"\nsuffix = "_preset"\n', encoding="utf-8")
    cli.main(["run", str(folder), "--preset", str(preset), "-q"])
    cli.main(["run", str(folder), "--preset", str(preset), "--suffix", "_flag", "-q"])
    assert names(folder / "processed") == ["kick_flag.wav", "kick_preset.wav"]


def test_preset_with_only_a_prefix_is_unchanged(folder, tmp_path):
    preset = tmp_path / "p.toml"
    preset.write_text('pipeline = "mono"\nprefix = "x_"\n', encoding="utf-8")
    cli.main(["run", str(folder), "--preset", str(preset), "-q"])
    assert names(folder / "processed") == ["x_kick.wav"]


def test_help_mentions_suffix_for_run_and_watch():
    sub = cli.build_parser()._subparsers._group_actions[0].choices
    for command in ("run", "watch"):
        text = sub[command].format_help()
        assert "--suffix" in text and "--prefix" in text


# --- watch -----------------------------------------------------------------------------------------------


def test_watch_uses_the_same_naming(folder):
    results = watch_folder(
        folder, "mono", include_existing=True, interval=0.01, max_cycles=3, sleep=lambda s: None
    )
    assert results and names(folder / "watched") == ["kick_processed.wav"]
    watch_folder(
        folder, "mono", include_existing=True, interval=0.01, max_cycles=3, sleep=lambda s: None,
        prefix="w_", suffix="", on_exists="overwrite",
    )  # fmt: skip
    assert "w_kick.wav" in names(folder / "watched")


# --- split -------------------------------------------------------------------------------------------------


@pytest.fixture
def takes(tmp_path):
    s = AudioSegment.silent(1000)
    audio = Sine(440).to_audio_segment(duration=800) + s + Sine(330).to_audio_segment(duration=800)
    audio.export(str(tmp_path / "session.wav"), format="wav")
    return tmp_path


@needs_ffmpeg
def test_split_pieces_are_named_after_the_process_before_the_counter(takes):
    result = split_folder(takes, jobs=1, progress=False)
    assert names(result.output_dir) == ["session_split_001.wav", "session_split_002.wav"]


@needs_ffmpeg
def test_split_accepts_prefix_and_suffix(takes):
    result = split_folder(takes, prefix="a_", suffix="_cut", jobs=1, progress=False)
    assert names(result.output_dir) == ["a_session_cut_001.wav", "a_session_cut_002.wav"]


def test_split_rejects_unsafe_affixes(takes):
    with pytest.raises(InvalidParameterError):
        split_folder(takes, suffix="../x")
    with pytest.raises(InvalidParameterError):
        split_folder(takes, prefix="a/b")
    assert not (takes / "split").exists()


def test_split_dry_run_shows_the_pattern(takes):
    assert split_folder(takes, dry_run=True).planned == ["session_split_###.wav"]
