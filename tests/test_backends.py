import shutil
import subprocess
from pathlib import Path

import pytest
from pydub import AudioSegment
from pydub.generators import Sine

from audioprocess import AudioProcessError, AudioTrack, FFmpegNotFoundError, limits
from audioprocess import backends as be

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")


@pytest.fixture
def tone():
    return Sine(440).to_audio_segment(duration=1500).set_channels(2)


def export_with_pydub(seg, path, fmt, **kw):
    seg.export(str(path), format=fmt, **kw)
    return path


# --- backend selection ----------------------------------------------------------


def test_set_backend_by_name_and_instance(monkeypatch):
    monkeypatch.setattr(be, "_current", be._current)
    be.set_backend("pydub")
    assert type(be.get_backend()) is be.PydubBackend
    be.set_backend("ffmpeg")
    assert isinstance(be.get_backend(), be.FFmpegBackend)
    mine = be.PydubBackend()
    be.set_backend(mine)
    assert be.get_backend() is mine
    with pytest.raises(AudioProcessError, match="Unknown backend"):
        be.set_backend("nope")


# --- real ffmpeg round trips -----------------------------------------------------


@needs_ffmpeg
@pytest.mark.parametrize("ext", ["mp3", "flac", "ogg", "m4a", "opus", "aiff"])
def test_roundtrip_every_format(tmp_path, tone, ext):
    out = tmp_path / f"x.{ext}"
    t = AudioTrack()
    t.audio = tone
    t.save(out)
    back = AudioTrack(out)
    assert back.duration == pytest.approx(1.5, abs=0.15)
    assert back.audio.channels == 2


@needs_ffmpeg
def test_decode_preserves_rate_and_channels(tmp_path):
    seg = Sine(440).to_audio_segment(duration=800).set_frame_rate(22050).set_channels(1)
    path = export_with_pydub(seg, tmp_path / "m.flac", "flac")
    audio = be.FFmpegBackend().decode(path)
    assert (audio.frame_rate, audio.channels) == (22050, 1)


@needs_ffmpeg
def test_decode_keeps_24bit_precision(tmp_path, tone):
    path = tmp_path / "hi.flac"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "s16le", "-ar", "44100", "-ac", "2", "-i", "pipe:0"]
        + ["-sample_fmt", "s32", "-bits_per_raw_sample", "24", str(path)],
        input=tone.raw_data,
        check=True,
    )
    assert be.FFmpegBackend().decode(path).sample_width == 4


@needs_ffmpeg
def test_encode_bitrate_and_tags(tmp_path, tone):
    out = tmp_path / "t.mp3"
    be.FFmpegBackend().encode(tone, out, "mp3", bitrate="64k", tags={"title": "Hi", "artist": "Me"})
    tags = be.FFmpegBackend().read_tags(out)
    assert tags["title"] == "Hi" and tags["artist"] == "Me" and "encoder" not in tags
    assert out.stat().st_size < 30_000


@needs_ffmpeg
def test_tags_with_dashes_and_equals_are_safe(tmp_path, tone):
    out = tmp_path / "t.mp3"
    nasty = {"title": "-y; rm -rf / = x", "comment": "--help"}
    be.FFmpegBackend().encode(tone, out, "mp3", tags=nasty)
    assert be.FFmpegBackend().read_tags(out)["title"] == "-y; rm -rf / = x"


@needs_ffmpeg
def test_legacy_and_default_backends_agree_on_duration(tmp_path, tone):
    path = export_with_pydub(tone, tmp_path / "a.mp3", "mp3")
    legacy = be.PydubBackend().decode(path)
    direct = be.FFmpegBackend().decode(path)
    assert len(direct) == pytest.approx(len(legacy), abs=60)


@needs_ffmpeg
def test_decode_garbage_and_no_audio_stream(tmp_path):
    bad = tmp_path / "bad.mp3"
    bad.write_bytes(b"this is not audio at all" * 100)
    with pytest.raises(AudioProcessError):
        be.FFmpegBackend().decode(bad)
    with pytest.raises(AudioProcessError):
        AudioTrack(bad)


@needs_ffmpeg
def test_audio_bomb_is_rejected(tmp_path, monkeypatch, tone):
    path = export_with_pydub(tone, tmp_path / "long.mp3", "mp3")
    monkeypatch.setattr(limits, "MAX_INPUT_SECONDS", 1)
    with pytest.raises(AudioProcessError, match="longer than"):
        be.FFmpegBackend().decode(path)


@needs_ffmpeg
def test_unknown_output_format_fails_cleanly(tmp_path, tone):
    with pytest.raises(AudioProcessError, match="could not write"):
        be.FFmpegBackend().encode(tone, tmp_path / "x.bin", "definitely-not-a-format")


# --- timeouts and missing tools (no ffmpeg needed) -----------------------------


def test_timeout_becomes_clear_error(monkeypatch):
    def hang(cmd, **kw):
        raise subprocess.TimeoutExpired(cmd, kw["timeout"])

    monkeypatch.setattr(be.subprocess, "run", hang)
    with pytest.raises(AudioProcessError, match="timed out"):
        be.probe(Path("x.mp3"))


def test_timeout_uses_configured_limit(monkeypatch):
    seen = {}

    def spy(cmd, **kw):
        seen["timeout"] = kw["timeout"]
        return subprocess.CompletedProcess(cmd, 0, b"{}", b"")

    monkeypatch.setattr(be.subprocess, "run", spy)
    monkeypatch.setattr(limits, "FFMPEG_TIMEOUT_SECONDS", 7)
    be.probe(Path("x.mp3"))
    assert seen["timeout"] == 7


def test_missing_ffmpeg_binary(monkeypatch):
    def missing(cmd, **kw):
        raise FileNotFoundError

    monkeypatch.setattr(be.subprocess, "run", missing)
    with pytest.raises(FFmpegNotFoundError):
        be.probe(Path("x.mp3"))


def test_probe_bad_json_and_failure(monkeypatch):
    monkeypatch.setattr(
        be.subprocess,
        "run",
        lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, b"not json", b""),
    )
    with pytest.raises(AudioProcessError, match="unreadable"):
        be.probe(Path("x.mp3"))
    monkeypatch.setattr(
        be.subprocess,
        "run",
        lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, b"", b"boom\nreal reason"),
    )
    with pytest.raises(AudioProcessError, match="real reason"):
        be.probe(Path("x.mp3"))


def test_read_tags_swallows_probe_errors(monkeypatch):
    monkeypatch.setattr(be, "probe", lambda p: (_ for _ in ()).throw(AudioProcessError("x")))
    assert be.FFmpegBackend().read_tags(Path("x.mp3")) == {}


def test_wav_never_spawns_a_subprocess(tmp_path, tone, monkeypatch):
    path = export_with_pydub(tone, tmp_path / "a.wav", "wav")

    def boom(*a, **k):
        raise AssertionError("subprocess used for wav")

    monkeypatch.setattr(be.subprocess, "run", boom)
    audio = be.FFmpegBackend().decode(path)
    assert len(audio) == pytest.approx(1500, abs=5)
    out = tmp_path / "b.wav"
    be.FFmpegBackend().encode(audio, out, "wav")
    assert AudioSegment.from_file(str(out)).duration_seconds == pytest.approx(1.5, abs=0.01)
