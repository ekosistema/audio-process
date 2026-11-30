import json
import shutil

import pytest
from pydub import AudioSegment
from pydub.generators import Sine

from audioprocess import cli, inspect_file, inspect_folder
from audioprocess.analysis import format_table, to_json

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")
pytestmark = needs_ffmpeg


def tone(ms=2000, gain=-6.0, freq=440):
    return Sine(freq).to_audio_segment(duration=ms).apply_gain(gain)


@pytest.fixture
def folder(tmp_path):
    (AudioSegment.silent(900) + tone() + AudioSegment.silent(100)).export(
        str(tmp_path / "quiet_start.wav"), format="wav"
    )
    tone(1500, gain=3).export(str(tmp_path / "hot.mp3"), format="mp3", tags={"title": "Hot"})
    (tmp_path / "bad.wav").write_bytes(b"garbage")
    (tmp_path / "sub").mkdir()
    tone(1000).export(str(tmp_path / "sub" / "deep.flac"), format="flac")
    return tmp_path


def by_name(reports):
    return {r.path: r for r in reports}


def test_full_report_measures_levels_and_silence(folder):
    r = by_name(inspect_folder(folder, progress=False))["quiet_start.wav"]
    assert r.format == "wav" and r.sample_rate == 44100 and r.channels == 1
    assert r.duration == pytest.approx(3.0, abs=0.01)
    assert r.peak_dbfs == pytest.approx(-6.0, abs=0.2)
    assert r.lufs is not None and -20 < r.lufs < 0
    assert r.leading_silence == pytest.approx(0.9, abs=0.05)
    assert r.trailing_silence == pytest.approx(0.1, abs=0.05)
    assert r.flags == ["long-start-silence"] and r.error is None


def test_clipping_and_tags_are_detected(folder):
    r = by_name(inspect_folder(folder, progress=False))["hot.mp3"]
    assert r.clipping and "clipping" in r.flags
    assert r.tags.get("title") == "Hot"
    assert r.bitrate_kbps


def test_broken_file_is_a_finding_not_a_crash(folder):
    reports = by_name(inspect_folder(folder, progress=False))
    bad = reports["bad.wav"]
    assert bad.error and "bad.wav" in bad.error and bad.duration is None
    assert len(reports) == 3  # sub-folder not included


def test_recursive_and_extensions(folder):
    assert "sub/deep.flac" in by_name(inspect_folder(folder, recursive=True, progress=False))
    only = inspect_folder(folder, recursive=True, extensions=["flac"], progress=False)
    assert [r.path for r in only] == ["sub/deep.flac"]


def test_quick_mode_skips_decoding(folder):
    r = by_name(inspect_folder(folder, quick=True, progress=False))["quiet_start.wav"]
    assert r.duration == pytest.approx(3.0, abs=0.01) and r.sample_rate == 44100
    assert r.peak_dbfs is None and r.lufs is None and r.flags == []


def test_silent_file_is_flagged_without_loudness(tmp_path):
    AudioSegment.silent(2000).export(str(tmp_path / "s.wav"), format="wav")
    r = inspect_folder(tmp_path, progress=False)[0]
    assert "silent" in r.flags and r.peak_dbfs is None and r.lufs is None and r.error is None


def test_very_short_file_has_no_loudness(tmp_path):
    tone(200).export(str(tmp_path / "blip.wav"), format="wav")
    r = inspect_folder(tmp_path, progress=False)[0]
    assert r.lufs is None and r.peak_dbfs is not None


def test_parallel_matches_serial(folder):
    a = inspect_folder(folder, recursive=True, jobs=1, progress=False)
    b = inspect_folder(folder, recursive=True, jobs=2, progress=False)
    assert [r.to_dict() for r in a] == [r.to_dict() for r in b]


def test_results_are_sorted_by_path(folder):
    paths = [r.path for r in inspect_folder(folder, recursive=True, progress=False)]
    assert paths == sorted(paths, key=str.lower)


def test_missing_folder_is_an_error(tmp_path):
    from audioprocess import AudioProcessError

    with pytest.raises(AudioProcessError, match="not found"):
        inspect_folder(tmp_path / "nope")


def test_inspect_file_directly(folder):
    r = inspect_file(folder / "hot.mp3")
    assert r.path == "hot.mp3" and r.size_bytes > 0


def test_table_is_ascii_and_summarises(folder):
    reports = inspect_folder(folder, progress=False)
    text = format_table(reports)
    text.encode("ascii")
    assert "quiet_start.wav" in text and "clipping" in text and "ERROR:" in text
    assert "3 file(s)" in text and "1 unreadable" in text
    assert "quick mode" in format_table(reports, quick=True)
    assert len(max(text.splitlines(), key=len)) < 130


def test_empty_table():
    assert format_table([]) == "No audio files found."


def test_json_round_trips(folder):
    data = json.loads(to_json(inspect_folder(folder, progress=False)))
    assert {d["path"] for d in data} == {"bad.wav", "hot.mp3", "quiet_start.wav"}
    assert all("lufs" in d and "flags" in d for d in data)


def test_cli_table_json_and_exit_codes(folder, capsys):
    assert cli.main(["inspect", str(folder), "-q"]) == 1  # bad.wav is unreadable
    out = capsys.readouterr().out
    assert "quiet_start.wav" in out
    assert cli.main(["inspect", str(folder), "--json"]) == 1
    assert isinstance(json.loads(capsys.readouterr().out), list)
    (folder / "bad.wav").unlink()
    assert cli.main(["inspect", str(folder), "--quick", "-q"]) == 0


def test_cli_inspect_errors(tmp_path, capsys):
    assert cli.main(["inspect", str(tmp_path / "nope")]) == 1
    assert capsys.readouterr().err.startswith("Error:")
    assert cli.main(["inspect", str(tmp_path), "-q"]) == 0
    assert "No audio files found" in capsys.readouterr().out
