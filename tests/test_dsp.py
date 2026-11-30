import math
import shutil

import pytest
from pydub import AudioSegment
from pydub.generators import Sine

from audioprocess import AudioProcessError, AudioTrack, InvalidParameterError, dsp, parse_pipeline

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")


def tone(freq=440, ms=3000, gain=0):
    t = AudioTrack()
    t.audio = Sine(freq).to_audio_segment(duration=ms).apply_gain(gain)
    return t


def crossings_per_second(audio: AudioSegment) -> float:
    s = audio.set_channels(1).get_array_of_samples()
    n = sum(1 for a, b in zip(s, s[1:], strict=False) if (a < 0) != (b < 0))
    return n / audio.duration_seconds


# --- pure helpers (no ffmpeg) ---------------------------------------------------------


@pytest.mark.parametrize("factor", [0.25, 0.5, 0.7, 1, 1.5, 2, 3.3, 4])
def test_atempo_chain_multiplies_to_factor_and_stays_in_range(factor):
    values = [float(p.split("=")[1]) for p in dsp.atempo_chain(factor).split(",")]
    assert all(0.5 <= v <= 2.0 for v in values)
    assert math.prod(values) == pytest.approx(factor, rel=1e-4)


def test_fit_length_crops_pads_and_keeps():
    a = AudioSegment.silent(1000)
    assert len(dsp.fit_length(a, 900)) == 900
    assert len(dsp.fit_length(a, 1100)) == 1100
    assert dsp.fit_length(a, 1000) is a


def test_pipeline_knows_the_new_operations():
    steps = parse_pipeline("lufs=-16:-2,pitch=3,stretch=1.25")
    assert steps == [
        ("normalize_loudness", {"target": -16.0, "ceiling": -2.0}),
        ("pitch", {"semitones": 3.0}),
        ("stretch", {"factor": 1.25}),
    ]


@pytest.mark.parametrize("op", ["loudness", "normalize_loudness", "pitch", "stretch"])
def test_ops_require_audio(op):
    args = {"pitch": (1,), "stretch": (1.5,)}.get(op, ())
    with pytest.raises(AudioProcessError, match="No audio"):
        getattr(AudioTrack(), op)(*args)


@pytest.mark.parametrize(
    ("call", "args"),
    [
        ("pitch", (13,)), ("pitch", (-13,)), ("stretch", (0.1,)), ("stretch", (5,)),
        ("normalize_loudness", (10,)), ("normalize_loudness", (-14, 5)),
    ],
)  # fmt: skip
def test_parameters_are_validated(call, args):
    with pytest.raises(InvalidParameterError):
        getattr(tone(), call)(*args)


def test_zero_pitch_and_unit_stretch_are_noops():
    t = tone()
    raw = t.audio.raw_data
    assert t.pitch(0).audio.raw_data == raw
    assert t.stretch(1).audio.raw_data == raw


def test_stretch_respects_output_limit(monkeypatch):
    from audioprocess import limits

    monkeypatch.setattr(limits, "MAX_OUTPUT_SECONDS", 5)
    with pytest.raises(InvalidParameterError):
        tone(ms=3000).stretch(0.25)


# --- loudness (needs ffmpeg) -----------------------------------------------------------


@needs_ffmpeg
def test_loudness_tracks_gain():
    quiet, loud = tone(gain=-20), tone(gain=-14)
    assert loud.loudness() - quiet.loudness() == pytest.approx(6.0, abs=0.3)


@needs_ffmpeg
@pytest.mark.parametrize("target", [-14, -16, -23])
def test_normalize_loudness_reaches_target(target):
    t = tone(gain=-30)
    t.normalize_loudness(target, ceiling=0)
    assert t.loudness() == pytest.approx(target, abs=0.3)


@needs_ffmpeg
def test_normalize_loudness_respects_peak_ceiling():
    t = tone(gain=-30)
    t.normalize_loudness(-3, ceiling=-6)  # -3 LUFS would need a peak above -6 dBFS
    assert t.audio.max_dBFS <= -5.9
    assert t.loudness() < -3


@needs_ffmpeg
def test_loudness_errors():
    silent = AudioTrack()
    silent.audio = AudioSegment.silent(2000)
    with pytest.raises(AudioProcessError, match="silent"):
        silent.loudness()
    with pytest.raises(AudioProcessError, match="too short"):
        tone(ms=200).loudness()


# --- pitch / stretch ------------------------------------------------------------------------


@needs_ffmpeg
@pytest.mark.parametrize(("semitones", "ratio"), [(12, 2.0), (-12, 0.5), (7, 2 ** (7 / 12))])
def test_pitch_shifts_frequency_and_keeps_duration(semitones, ratio):
    t = tone(ms=2000)
    base = crossings_per_second(t.audio)
    t.pitch(semitones)
    assert len(t.audio) == 2000
    assert crossings_per_second(t.audio) / base == pytest.approx(ratio, rel=0.05)


@needs_ffmpeg
@pytest.mark.parametrize("factor", [0.5, 1.5, 2, 3])
def test_stretch_changes_duration_and_keeps_pitch(factor):
    t = tone(ms=2000)
    base = crossings_per_second(t.audio)
    t.stretch(factor)
    assert t.duration == pytest.approx(2.0 / factor, abs=0.01)
    assert crossings_per_second(t.audio) / base == pytest.approx(1.0, rel=0.05)


@needs_ffmpeg
def test_pitch_and_stretch_keep_audio_format():
    t = tone(ms=1000)
    t.audio = t.audio.set_channels(2).set_frame_rate(22050)
    t.pitch(3).stretch(1.2)
    assert (t.audio.channels, t.audio.frame_rate, t.audio.sample_width) == (2, 22050, 2)


@needs_ffmpeg
def test_bad_filter_is_a_clean_error():
    with pytest.raises(AudioProcessError, match="filter failed"):
        dsp.run_filter(tone().audio, "definitely_not_a_filter=1")


# --- silence detection ------------------------------------------------------------------------


@needs_ffmpeg
def test_detect_silences_finds_the_gap_and_trailing_silence():
    a = Sine(440).to_audio_segment(duration=1000)
    audio = a + AudioSegment.silent(1500) + a + AudioSegment.silent(800)
    spans = dsp.detect_silences(audio, -50, 0.5)
    assert len(spans) == 2
    assert spans[0] == pytest.approx((1.0, 2.5), abs=0.02)
    assert spans[1][0] == pytest.approx(3.5, abs=0.02) and spans[1][1] == pytest.approx(
        4.3, abs=0.02
    )


@needs_ffmpeg
def test_detect_silences_ignores_short_gaps():
    a = Sine(440).to_audio_segment(duration=1000)
    assert dsp.detect_silences(a + AudioSegment.silent(200) + a, -50, 0.5) == []
