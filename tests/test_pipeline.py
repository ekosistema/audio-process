import pytest
from pydub import AudioSegment
from pydub.generators import Sine

from audioprocess import (
    AudioProcessError,
    AudioTrack,
    InvalidParameterError,
    limits,
    parse_pipeline,
)
from audioprocess.pipeline import (
    apply_steps,
    describe_operations,
    fade_steps,
    loop_steps,
    validate_steps,
)

# --- parsing ----------------------------------------------------------------


def test_parse_basic_and_types():
    steps = parse_pipeline("trim=30,fade=1:in,loop=4,mono")
    assert steps == [
        ("trim", {"max_duration": 30.0}),
        ("fade", {"duration": 1.0, "direction": "in"}),
        ("loop", {"iterations": 4}),
        ("to_mono", {}),
    ]


def test_parse_aliases_and_case_and_spaces():
    assert parse_pipeline(" Silence = 2 : both , NORMALIZE ") == [
        ("add_silence", {"duration": 2.0, "position": "both"}),
        ("normalize", {}),
    ]


def test_parse_optional_int_param():
    assert parse_pipeline("shuffle=4:7") == [("shuffle", {"num_chunks": 4, "seed": 7})]


@pytest.mark.parametrize(
    "text",
    ["", "   ", "trim=30,,fade", "bogus=1", "loop=abc", "loop=1:2", "reverse=1", "__import__"],
)
def test_parse_rejects_bad_input(text):
    with pytest.raises(InvalidParameterError):
        parse_pipeline(text)


def test_validate_steps_whitelists():
    assert validate_steps(fade_steps(5, 1))[0][0] == "trim"
    with pytest.raises(InvalidParameterError, match="Unknown operation"):
        validate_steps([("export", {})])
    with pytest.raises(InvalidParameterError, match="unknown parameter"):
        validate_steps([("trim", {"nope": 1})])


def test_describe_operations_lists_everything():
    names = {u.split("=")[0] for u, _ in describe_operations()}
    assert {"trim", "fade", "normalize", "speed", "crossfade_loop"} <= names


def test_loop_steps_crossfade_variant():
    assert loop_steps(0, 3, 1, crossfade=0.1)[1][0] == "crossfade_loop"
    assert loop_steps(0, 3, 1)[1][0] == "loop"


def test_apply_steps_end_to_end(make_wav):
    t = AudioTrack(make_wav(ms=2000))
    apply_steps(t, parse_pipeline("trim=1,loop=2,mono,resample=22050"))
    assert t.duration == pytest.approx(2.0, abs=0.02)
    assert t.audio.channels == 1 and t.audio.frame_rate == 22050


# --- new AudioTrack operations ------------------------------------------------


@pytest.fixture
def track(make_wav):
    return AudioTrack(make_wav(ms=2000))


def test_gain(track):
    before = track.audio.dBFS
    assert track.gain(-6).audio.dBFS == pytest.approx(before - 6, abs=0.2)
    with pytest.raises(InvalidParameterError):
        track.gain(100)


def test_normalize_raises_level_to_headroom(make_wav):
    quiet = AudioTrack(make_wav(ms=1000)).gain(-30)
    quiet.normalize(headroom=1.0)
    assert quiet.audio.max_dBFS == pytest.approx(-1.0, abs=0.3)
    with pytest.raises(InvalidParameterError):
        quiet.normalize(-1)


def test_normalize_silence_does_not_crash():
    t = AudioTrack()
    t.audio = AudioSegment.silent(500)
    t.normalize()
    assert len(t.audio) == 500


def test_trim_silence():
    t = AudioTrack()
    t.audio = (
        AudioSegment.silent(500)
        + Sine(440).to_audio_segment(duration=1000)
        + AudioSegment.silent(700)
    )
    t.trim_silence()
    assert t.duration == pytest.approx(1.0, abs=0.05)


def test_trim_silence_all_silent_and_invalid():
    t = AudioTrack()
    t.audio = AudioSegment.silent(500)
    with pytest.raises(AudioProcessError, match="silent"):
        t.trim_silence()
    with pytest.raises(InvalidParameterError):
        t.trim_silence(threshold=3)


def test_crossfade_loop_length(track):
    track.crossfade_loop(3, crossfade=0.1)
    assert track.duration == pytest.approx(3 * 2.0 - 2 * 0.1, abs=0.02)


def test_crossfade_loop_edge_cases(track):
    assert track.crossfade_loop(1).duration == pytest.approx(2.0, abs=0.01)
    with pytest.raises(InvalidParameterError):
        track.crossfade_loop(0)
    with pytest.raises(InvalidParameterError):
        track.crossfade_loop(2, crossfade=-1)


def test_crossfade_loop_huge_crossfade_is_clamped(make_wav):
    t = AudioTrack(make_wav(ms=400))
    t.crossfade_loop(2, crossfade=60)  # clamped to half the track
    assert len(t.audio) == 400 * 2 - 200


def test_crossfade_loop_respects_output_limit(track, monkeypatch):
    monkeypatch.setattr(limits, "MAX_OUTPUT_SECONDS", 3)
    with pytest.raises(InvalidParameterError):
        track.crossfade_loop(5)


def test_speed(track):
    assert track.speed(2).duration == pytest.approx(1.0, abs=0.02)
    assert track.audio.frame_rate == 44100  # sample rate preserved
    with pytest.raises(InvalidParameterError):
        track.speed(10)


def test_speed_respects_output_limit(track, monkeypatch):
    monkeypatch.setattr(limits, "MAX_OUTPUT_SECONDS", 3)
    with pytest.raises(InvalidParameterError):
        track.speed(0.25)


def test_reverse(make_wav):
    seg = Sine(200).to_audio_segment(duration=300) + Sine(2000).to_audio_segment(duration=300)
    t = AudioTrack()
    t.audio = seg
    t.reverse()
    assert t.audio.raw_data == seg.reverse().raw_data
    assert t.audio.raw_data != seg.raw_data


def test_mono_and_resample(make_wav):
    t = AudioTrack(make_wav())
    t.audio = t.audio.set_channels(2)
    assert t.to_mono().audio.channels == 1
    assert t.resample(16000).audio.frame_rate == 16000
    with pytest.raises(InvalidParameterError):
        t.resample(100)


@pytest.mark.parametrize("op", ["normalize", "gain", "trim_silence", "speed", "reverse", "to_mono"])
def test_new_ops_require_audio(op):
    args = {"gain": (1,), "speed": (1,)}.get(op, ())
    with pytest.raises(AudioProcessError, match="No audio"):
        getattr(AudioTrack(), op)(*args)


@pytest.mark.parametrize(("ext", "fmt"), [("m4a", "ipod"), ("AIF", "aiff"), ("wav", "wav")])
def test_save_format_aliases(ext, fmt, monkeypatch, track, tmp_path):
    seen = {}

    class Recorder:
        def encode(self, audio, path, fmt, bitrate=None, tags=None):
            seen["format"] = fmt
            path.write_bytes(b"x")

    monkeypatch.setattr("audioprocess.backends._current", Recorder())
    track.save(tmp_path / f"o.{ext}")
    assert seen["format"] == fmt
