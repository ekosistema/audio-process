import os
from pathlib import Path

import pytest

import audioprocess.limits as limits
from audioprocess import (
    AudioProcessError,
    AudioTrack,
    InvalidParameterError,
    auto_fade,
    auto_loop,
)


@pytest.fixture(autouse=True)
def _ffmpeg(fake_ffmpeg):
    pass


# --- overwrite policy -------------------------------------------------------


def test_default_policy_renames_and_never_overwrites(tmp_path, make_wav):
    make_wav("a.wav")
    auto_fade(tmp_path)
    original = (tmp_path / "faded" / "a_faded.wav").read_bytes()
    auto_fade(tmp_path, fade_duration=0.5)
    auto_fade(tmp_path, fade_duration=0.7)
    names = sorted(p.name for p in (tmp_path / "faded").iterdir())
    assert names == ["a_faded.wav", "a_faded_1.wav", "a_faded_2.wav"]
    assert (tmp_path / "faded" / "a_faded.wav").read_bytes() == original


def test_skip_policy(tmp_path, make_wav):
    make_wav("a.wav")
    auto_fade(tmp_path)
    result = auto_fade(tmp_path, on_exists="skip")
    assert result.processed == [] and result.skipped == ["a.wav"]
    assert [p.name for p in (tmp_path / "faded").iterdir()] == ["a_faded.wav"]


def test_overwrite_policy(tmp_path, make_wav):
    make_wav("a.wav", ms=2000)
    auto_fade(tmp_path)
    auto_fade(tmp_path, max_duration=1, on_exists="overwrite")
    out = AudioTrack(tmp_path / "faded" / "a_faded.wav")
    assert out.duration == pytest.approx(1.0, abs=0.01)
    assert len(list((tmp_path / "faded").iterdir())) == 1


def test_invalid_policy(tmp_path):
    with pytest.raises(InvalidParameterError):
        auto_fade(tmp_path, on_exists="clobber")


# --- atomic writes ----------------------------------------------------------


def test_failed_export_leaves_no_partial_files(tmp_path, make_wav):
    track = AudioTrack(make_wav("a.wav"))
    out = tmp_path / "out" / "x.nope"
    with pytest.raises(AudioProcessError):
        track.export(out, format="definitely-not-a-format")
    assert not out.exists()
    assert list(out.parent.iterdir()) == []


def test_interrupted_export_cleans_temp_file(tmp_path, make_wav, monkeypatch):
    track = AudioTrack(make_wav("a.wav"))

    def boom(self, out_f, *args, **kwargs):
        out_f.write(b"partial")
        raise KeyboardInterrupt

    monkeypatch.setattr(type(track.audio), "export", boom)
    out_dir = tmp_path / "out"
    with pytest.raises(KeyboardInterrupt):
        track.export(out_dir / "x.wav")
    assert list(out_dir.iterdir()) == []


def test_export_replaces_existing_atomically(tmp_path, make_wav):
    track = AudioTrack(make_wav("a.wav", ms=1000))
    target = tmp_path / "t.wav"
    target.write_bytes(b"old")
    track.export(target)
    assert AudioTrack(target).duration == pytest.approx(1.0, abs=0.01)
    assert [p.name for p in tmp_path.iterdir() if p.name.endswith(".part")] == []


# --- path validation --------------------------------------------------------


def test_refuses_filesystem_root():
    with pytest.raises(AudioProcessError, match="root"):
        auto_fade(Path(Path.cwd().anchor))


def test_refuses_symlinked_output_dir(tmp_path, make_wav):
    target = tmp_path / "elsewhere"
    target.mkdir()
    work = tmp_path / "work"
    work.mkdir()
    make_wav("a.wav", folder=work)
    try:
        os.symlink(target, work / "faded", target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks not available")
    with pytest.raises(AudioProcessError, match="symlink"):
        auto_fade(work)
    assert list(target.iterdir()) == []


def test_load_rejects_directory(tmp_path):
    with pytest.raises(AudioProcessError, match="Not a regular file"):
        AudioTrack(tmp_path)


# --- resource limits --------------------------------------------------------


def test_input_size_limit(tmp_path, make_wav, monkeypatch):
    path = make_wav("a.wav")
    monkeypatch.setattr(limits, "MAX_INPUT_BYTES", 100)
    with pytest.raises(AudioProcessError, match="too large"):
        AudioTrack(path)


def test_loop_output_limit(make_wav, monkeypatch):
    monkeypatch.setattr(limits, "MAX_OUTPUT_SECONDS", 5)
    track = AudioTrack(make_wav(ms=2000))
    with pytest.raises(InvalidParameterError, match="limit"):
        track.loop(100000)


def test_silence_output_limit(make_wav, monkeypatch):
    monkeypatch.setattr(limits, "MAX_OUTPUT_SECONDS", 10)
    track = AudioTrack(make_wav(ms=2000))
    with pytest.raises(InvalidParameterError):
        track.add_silence(3600)


def test_oversized_file_is_reported_not_fatal(tmp_path, make_wav, monkeypatch):
    make_wav("a.wav")
    monkeypatch.setattr(limits, "MAX_INPUT_BYTES", 100)
    result = auto_loop(tmp_path)
    assert list(result.failed) == ["a.wav"]
