import pytest

from audioprocess import (
    AudioProcessError,
    AudioTrack,
    InvalidParameterError,
    UnsupportedFormatError,
    process_folder,
)
from audioprocess.processing import normalize_extensions, normalize_position

pytestmark = pytest.mark.usefixtures("fake_ffmpeg")


@pytest.fixture
def tree(tmp_path, make_wav):
    """root/a.wav, root/sub/b.wav, root/sub/deep/c.wav"""
    root = tmp_path / "root"
    (root / "sub" / "deep").mkdir(parents=True)
    make_wav("a.wav", folder=root)
    make_wav("b.wav", folder=root / "sub")
    make_wav("c.wav", folder=root / "sub" / "deep")
    return root


def test_not_recursive_by_default(tree):
    result = process_folder(tree, "mono")
    assert result.processed == ["a.wav"]


def test_recursive_mirrors_layout(tree):
    result = process_folder(tree, "mono", recursive=True)
    assert result.processed == ["a.wav", "sub/b.wav", "sub/deep/c.wav"]
    out = tree / "processed"
    assert (out / "a_processed.wav").exists()
    assert (out / "sub" / "b_processed.wav").exists()
    assert (out / "sub" / "deep" / "c_processed.wav").exists()


def test_recursive_second_run_does_not_reprocess_outputs(tree):
    process_folder(tree, "mono", recursive=True)
    again = process_folder(tree, "mono", recursive=True, on_exists="skip")
    assert again.processed == [] and len(again.skipped) == 3


def test_custom_output_dir_created(tree, tmp_path):
    out = tmp_path / "elsewhere" / "nested"
    result = process_folder(tree, "mono", output_dir=out)
    assert result.output_dir == out.resolve()
    assert (out / "a_processed.wav").exists()
    assert not (tree / "processed").exists()


def test_custom_output_inside_input_is_not_rescanned(tree):
    process_folder(tree, "mono", recursive=True, output_dir=tree / "sub" / "out")
    result = process_folder(tree, "mono", recursive=True, output_dir=tree / "sub" / "out")
    assert "sub/out/b_processed.wav" not in result.processed
    assert sorted(result.processed) == ["a.wav", "sub/b.wav", "sub/deep/c.wav"]


def test_output_path_is_a_file_is_rejected(tree, tmp_path):
    f = tmp_path / "file.txt"
    f.write_text("x")
    with pytest.raises(AudioProcessError, match="not a folder"):
        process_folder(tree, "mono", output_dir=f)


def test_dry_run_touches_nothing(tree):
    result = process_folder(tree, "speed=2", recursive=True, dry_run=True)
    assert result.dry_run and result.processed == []
    assert result.planned == [
        "a_processed.wav",
        "sub/b_processed.wav",
        "sub/deep/c_processed.wav",
    ]
    assert not (tree / "processed").exists()


def test_dry_run_reports_skips_and_renames(tree):
    process_folder(tree, "mono")
    skip = process_folder(tree, "mono", dry_run=True, on_exists="skip")
    assert skip.skipped == ["a.wav"] and skip.planned == []
    rename = process_folder(tree, "mono", dry_run=True)
    assert rename.planned == ["a_processed_1.wav"]


def test_dry_run_works_without_ffmpeg(tree, monkeypatch):
    monkeypatch.setattr("audioprocess.utils.shutil.which", lambda name: None)
    assert process_folder(tree, "mono", dry_run=True).planned == ["a_processed.wav"]


def test_output_format_conversion(tree):
    result = process_folder(tree, "mono", output_format="flac")
    assert result.processed == ["a.wav"]
    assert (tree / "processed" / "a_processed.flac").exists()


def test_output_format_collision_is_renamed_not_overwritten(tmp_path, make_wav):
    make_wav("song.wav")
    from pydub.generators import Sine

    Sine(300).to_audio_segment(duration=500).export(str(tmp_path / "song.flac"), format="flac")
    result = process_folder(tmp_path, "mono", output_format="wav", jobs=1, on_exists="overwrite")
    assert sorted(result.processed) == ["song.flac", "song.wav"]
    names = sorted(p.name for p in (tmp_path / "processed").iterdir())
    assert names == ["song_processed.wav", "song_processed_1.wav"]


def test_extensions_filter(tmp_path, make_wav):
    make_wav("a.wav")
    from pydub.generators import Sine

    Sine(300).to_audio_segment(duration=500).export(str(tmp_path / "b.flac"), format="flac")
    assert process_folder(tmp_path, "mono", extensions=["flac"]).processed == ["b.flac"]
    assert process_folder(tmp_path, "mono", extensions=[".WAV"]).processed == ["a.wav"]


def test_new_formats_are_discovered(tmp_path):
    for name in ("x.m4a", "y.opus", "z.aiff", "w.aif"):
        (tmp_path / name).write_bytes(b"not real audio")
    result = process_folder(tmp_path, "mono", dry_run=True)
    assert len(result.planned) == 4


def test_normalize_extensions():
    assert normalize_extensions(None)
    assert normalize_extensions(["MP3", ".wav", "mp3"]) == (".mp3", ".wav")
    with pytest.raises(UnsupportedFormatError):
        normalize_extensions(["exe"])
    with pytest.raises(InvalidParameterError):
        normalize_extensions([])


def test_unsupported_output_format(tree):
    with pytest.raises(UnsupportedFormatError):
        process_folder(tree, "mono", output_format="exe")


def test_pipeline_errors_surface_before_any_work(tree):
    with pytest.raises(InvalidParameterError):
        process_folder(tree, "bogus")
    with pytest.raises(InvalidParameterError):
        process_folder(tree, [])
    assert not (tree / "processed").exists()


def test_pipeline_steps_list_accepted(tree):
    result = process_folder(tree, [("trim", {"max_duration": 1}), ("to_mono", {})])
    out = AudioTrack(tree / "processed" / "a_processed.wav")
    assert result.ok and out.duration == pytest.approx(1.0, abs=0.01)


def test_failing_step_is_reported_per_file(tree):
    result = process_folder(tree, "loop=0", recursive=True)
    assert sorted(result.failed) == ["a.wav", "sub/b.wav", "sub/deep/c.wav"]


def test_parallel_recursive(tree):
    result = process_folder(tree, "reverse", recursive=True, jobs=2)
    assert len(result.processed) == 3 and result.ok


def test_normalize_position():
    assert normalize_position("a") == "start"
    assert normalize_position("D") == "end"
    assert normalize_position("both") == "both"
    with pytest.raises(InvalidParameterError):
        normalize_position("x")
