import pytest

from audioprocess import (
    AudioProcessError,
    AudioTrack,
    FFmpegNotFoundError,
    InvalidParameterError,
    add_silence,
    auto_fade,
    auto_loop,
    shuffle_audio,
)

pytestmark = pytest.mark.usefixtures("fake_ffmpeg")


def test_missing_folder_raises(tmp_path):
    with pytest.raises(AudioProcessError, match="not found"):
        auto_fade(tmp_path / "nope")


def test_empty_folder_creates_output_and_processes_nothing(tmp_path):
    result = auto_fade(tmp_path)
    assert result.processed == [] and result.ok
    assert (tmp_path / "faded").is_dir()


def test_ignores_non_audio_and_subfolders(tmp_path, make_wav):
    make_wav("a.wav")
    (tmp_path / "notes.txt").write_text("x")
    (tmp_path / "subdir").mkdir()
    result = auto_fade(tmp_path)
    assert result.processed == ["a.wav"]


def test_uppercase_extension_is_processed(tmp_path, make_wav):
    make_wav("LOUD.WAV")
    assert auto_fade(tmp_path).processed == ["LOUD.WAV"]


def test_auto_fade_output(tmp_path, make_wav):
    make_wav("a.wav", ms=2000)
    result = auto_fade(tmp_path, max_duration=1, fade_duration=0.2)
    out = tmp_path / "faded" / "a_faded.wav"
    assert result.processed == ["a.wav"]
    assert AudioTrack(out).duration == pytest.approx(1.0, abs=0.01)


def test_auto_loop_and_min_duration_skip(tmp_path, make_wav):
    make_wav("long.wav", ms=2000)
    make_wav("short.wav", ms=200)
    result = auto_loop(tmp_path, min_duration=1, iterations=2, fade_duration=0.1)
    assert result.processed == ["long.wav"]
    assert result.skipped == ["short.wav"]
    assert AudioTrack(tmp_path / "looped" / "long_looped.wav").duration == pytest.approx(
        4.0, abs=0.01
    )


def test_shuffle_audio_reproducible(tmp_path, make_wav):
    make_wav("a.wav", ms=1600)
    shuffle_audio(tmp_path, num_chunks=8, seed=3)
    first = (tmp_path / "shuffled" / "a_shuffled.wav").read_bytes()
    shuffle_audio(tmp_path, num_chunks=8, seed=3)  # collision -> renamed, not overwritten
    assert (tmp_path / "shuffled" / "a_shuffled_1.wav").read_bytes() == first


@pytest.mark.parametrize(("pos", "expected"), [("a", 3.0), ("d", 3.0), ("b", 4.0), ("both", 4.0)])
def test_add_silence_positions(tmp_path, make_wav, pos, expected):
    make_wav("a.wav", ms=2000)
    add_silence(tmp_path, silence_duration=1, position=pos)
    out = AudioTrack(tmp_path / "silenced" / "a_silenced.wav")
    assert out.duration == pytest.approx(expected, abs=0.01)


def test_add_silence_invalid_position(tmp_path):
    with pytest.raises(InvalidParameterError):
        add_silence(tmp_path, silence_duration=1, position="x")


def test_corrupt_file_does_not_abort_batch(tmp_path, make_wav):
    make_wav("good.wav")
    (tmp_path / "bad.wav").write_bytes(b"garbage")
    result = auto_fade(tmp_path)
    assert result.processed == ["good.wav"]
    assert list(result.failed) == ["bad.wav"]
    assert not result.ok


def test_unexpected_error_does_not_abort_batch(tmp_path, make_wav):
    make_wav("a.wav")
    make_wav("b.wav")
    # invalid parameter raises InvalidParameterError for every file but the batch finishes
    result = auto_loop(tmp_path, iterations=0)
    assert result.processed == []
    assert sorted(result.failed) == ["a.wav", "b.wav"]


def test_missing_ffmpeg_gives_clear_error(tmp_path, monkeypatch):
    monkeypatch.setattr("audioprocess.utils.shutil.which", lambda name: None)
    with pytest.raises(FFmpegNotFoundError, match="FFmpeg"):
        auto_fade(tmp_path)
