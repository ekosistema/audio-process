import shutil

import pytest

from audioprocess import (
    AudioTrack,
    InvalidParameterError,
    add_silence,
    auto_fade,
    auto_loop,
    shuffle_audio,
)
from audioprocess import processing as proc

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")


@pytest.mark.parametrize(
    ("jobs", "n_files", "expected"),
    [(1, 10, 1), (4, 10, 4), (4, 2, 2), (4, 0, 1), (8, 3, 3)],
)
def test_resolve_jobs_explicit(jobs, n_files, expected):
    assert proc._resolve_jobs(jobs, n_files) == expected


def test_resolve_jobs_auto(monkeypatch):
    monkeypatch.setattr(proc.os, "cpu_count", lambda: 32)
    assert proc._resolve_jobs(None, 3) == 1  # small folder stays serial
    assert proc._resolve_jobs(None, 100) == proc._MAX_AUTO_JOBS
    monkeypatch.setattr(proc.os, "cpu_count", lambda: 2)
    assert proc._resolve_jobs(None, 100) == 1
    monkeypatch.setattr(proc.os, "cpu_count", lambda: None)
    assert proc._resolve_jobs(None, 100) == 1


def test_resolve_jobs_invalid():
    with pytest.raises(InvalidParameterError):
        proc._resolve_jobs(0, 5)


@pytest.fixture
def folder(tmp_path, make_wav, fake_ffmpeg):
    for i in range(5):
        make_wav(f"t{i}.wav", ms=1000)
    return tmp_path


def test_parallel_matches_serial(folder):
    serial = auto_loop(folder, iterations=2, jobs=1, on_exists="overwrite")
    serial_bytes = {p.name: p.read_bytes() for p in serial.output_dir.iterdir()}
    parallel = auto_loop(folder, iterations=2, jobs=2, on_exists="overwrite")
    assert parallel.processed == serial.processed == [f"t{i}.wav" for i in range(5)]
    assert {p.name: p.read_bytes() for p in parallel.output_dir.iterdir()} == serial_bytes


@pytest.mark.parametrize("func", [auto_fade, shuffle_audio])
def test_parallel_all_operations_run(folder, func):
    result = func(folder, jobs=2)
    assert len(result.processed) == 5 and result.ok


def test_parallel_add_silence(folder):
    result = add_silence(folder, 1, "b", jobs=2)
    assert len(result.processed) == 5
    out = AudioTrack(result.output_dir / "t0_silenced.wav")
    assert out.duration == pytest.approx(3.0, abs=0.01)


def test_parallel_isolates_failures(folder):
    (folder / "bad.wav").write_bytes(b"garbage")
    result = auto_fade(folder, jobs=2)
    assert len(result.processed) == 5
    assert list(result.failed) == ["bad.wav"]


def test_parallel_respects_skip_and_min_duration(folder, make_wav):
    make_wav("short.wav", ms=100)
    auto_fade(folder, jobs=2)
    again = auto_fade(folder, jobs=2, on_exists="skip")
    assert again.processed == [] and len(again.skipped) == 6
    result = auto_loop(folder, min_duration=0.5, jobs=2)
    assert "short.wav" in result.skipped and len(result.processed) == 5


def test_parallel_rename_gets_unique_names(folder):
    auto_fade(folder, jobs=2)
    result = auto_fade(folder, jobs=2)  # default rename
    names = sorted(p.name for p in result.output_dir.iterdir())
    assert len(names) == 10 and len(set(names)) == 10


def test_invalid_jobs_in_public_api(folder):
    with pytest.raises(InvalidParameterError):
        auto_fade(folder, jobs=0)


def test_shuffle_join_keeps_exact_length_and_format(make_wav):
    t = AudioTrack(make_wav(ms=1003))
    before = (t.audio.frame_rate, t.audio.channels, t.audio.sample_width)
    t.shuffle(8, seed=5)
    assert len(t.audio) == 1003
    assert (t.audio.frame_rate, t.audio.channels, t.audio.sample_width) == before


@needs_ffmpeg
def test_keep_tags_and_bitrate(tmp_path, make_wav):
    from pydub import AudioSegment

    seg = AudioSegment.from_file(make_wav("src.wav", ms=1500))
    seg.export(str(tmp_path / "song.mp3"), format="mp3", tags={"title": "My Song"})
    (tmp_path / "src.wav").unlink()

    kept = auto_fade(tmp_path, keep_tags=True, bitrate="64k", jobs=1)
    lost = auto_fade(tmp_path, keep_tags=False, on_exists="rename", jobs=1)
    assert kept.ok and lost.ok
    assert AudioTrack(kept.output_dir / "song_faded.mp3").read_tags().get("title") == "My Song"
    assert "title" not in AudioTrack(lost.output_dir / "song_faded_1.mp3").read_tags()


def test_read_tags_without_path_or_on_error(tmp_path):
    assert AudioTrack().read_tags() == {}
    bad = AudioTrack()
    bad.path = tmp_path / "missing.mp3"
    assert bad.read_tags() == {}
