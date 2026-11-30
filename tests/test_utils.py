import subprocess

import pytest

import audioprocess
from audioprocess import AudioProcessError, FFmpegNotFoundError, get_audio_duration


def test_version_is_exposed():
    assert audioprocess.__version__


def test_duration_without_ffprobe(monkeypatch):
    monkeypatch.setattr("audioprocess.utils.shutil.which", lambda name: None)
    with pytest.raises(FFmpegNotFoundError):
        get_audio_duration("x.wav")


def _fake_run(returncode=0, stdout="", stderr=""):
    def run(cmd, **kwargs):
        return subprocess.CompletedProcess(cmd, returncode, stdout, stderr)

    return run


def test_duration_parses_output(monkeypatch, fake_ffmpeg):
    monkeypatch.setattr("audioprocess.utils.subprocess.run", _fake_run(stdout="12.5\n"))
    assert get_audio_duration("x.wav") == 12.5


def test_duration_ffprobe_failure(monkeypatch, fake_ffmpeg):
    monkeypatch.setattr(
        "audioprocess.utils.subprocess.run", _fake_run(returncode=1, stderr="no such file")
    )
    with pytest.raises(AudioProcessError, match="no such file"):
        get_audio_duration("x.wav")


def test_duration_garbage_output(monkeypatch, fake_ffmpeg):
    monkeypatch.setattr("audioprocess.utils.subprocess.run", _fake_run(stdout="N/A"))
    with pytest.raises(AudioProcessError):
        get_audio_duration("x.wav")


def test_duration_timeout(monkeypatch, fake_ffmpeg):
    def run(cmd, **kwargs):
        raise subprocess.TimeoutExpired(cmd, 30)

    monkeypatch.setattr("audioprocess.utils.subprocess.run", run)
    with pytest.raises(AudioProcessError, match="timed out"):
        get_audio_duration("x.wav")
