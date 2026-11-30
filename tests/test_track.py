import pytest

from audioprocess import AudioProcessError, AudioTrack, InvalidParameterError


@pytest.fixture
def track(make_wav):
    return AudioTrack(make_wav(ms=2000))


def test_load_missing_file(tmp_path):
    with pytest.raises(AudioProcessError, match="File not found"):
        AudioTrack(tmp_path / "nope.wav")


def test_load_corrupt_file(tmp_path):
    bad = tmp_path / "bad.wav"
    bad.write_bytes(b"not audio")
    with pytest.raises(AudioProcessError, match="Failed to load"):
        AudioTrack(bad)


def test_operations_require_audio():
    with pytest.raises(AudioProcessError, match="No audio loaded"):
        AudioTrack().trim(1)


def test_duration(track):
    assert track.duration == pytest.approx(2.0, abs=0.01)


def test_trim_shortens(track):
    assert track.trim(1).duration == pytest.approx(1.0, abs=0.01)


def test_trim_zero_is_noop_and_longer_is_noop(track):
    assert track.trim(0).duration == pytest.approx(2.0, abs=0.01)
    assert track.trim(10).duration == pytest.approx(2.0, abs=0.01)


def test_trim_negative_raises(track):
    with pytest.raises(InvalidParameterError):
        track.trim(-1)


def test_fade_keeps_length_and_attenuates_edges(track):
    before = track.audio.max
    track.fade(0.5)
    assert track.duration == pytest.approx(2.0, abs=0.01)
    assert track.audio[:20].max < before


def test_fade_longer_than_track_is_clamped(make_wav):
    short = AudioTrack(make_wav(ms=100))
    short.fade(5)  # must not raise
    assert len(short.audio) == 100


@pytest.mark.parametrize("kwargs", [{"duration": -1}, {"duration": 1, "direction": "up"}])
def test_fade_invalid(track, kwargs):
    with pytest.raises(InvalidParameterError):
        track.fade(**kwargs)


def test_loop(track):
    assert track.loop(3).duration == pytest.approx(6.0, abs=0.01)


def test_loop_one_is_noop(track):
    assert track.loop(1).duration == pytest.approx(2.0, abs=0.01)


@pytest.mark.parametrize("n", [0, -2])
def test_loop_invalid(track, n):
    with pytest.raises(InvalidParameterError):
        track.loop(n)


@pytest.mark.parametrize(("position", "expected"), [("start", 3.0), ("end", 3.0), ("both", 4.0)])
def test_add_silence(track, position, expected):
    assert track.add_silence(1, position).duration == pytest.approx(expected, abs=0.01)


def test_add_silence_position_matters(track):
    track.add_silence(1, "start")
    assert track.audio[:900].max == 0
    assert track.audio[-100:].max > 0


@pytest.mark.parametrize("kwargs", [{"duration": -1}, {"duration": 1, "position": "middle"}])
def test_add_silence_invalid(track, kwargs):
    with pytest.raises(InvalidParameterError):
        track.add_silence(**kwargs)


def test_shuffle_keeps_total_length_including_remainder(make_wav):
    t = AudioTrack(make_wav(ms=1003))  # not divisible by 8
    t.shuffle(8, seed=1)
    assert len(t.audio) == 1003


def test_shuffle_is_reproducible_with_seed(make_wav):
    path = make_wav(ms=1600)
    a = AudioTrack(path).shuffle(8, seed=42)
    b = AudioTrack(path).shuffle(8, seed=42)
    assert a.audio.raw_data == b.audio.raw_data


def test_shuffle_changes_order():
    from pydub import AudioSegment
    from pydub.generators import Sine

    seg = AudioSegment.empty()
    for f in (200, 400, 800, 1600):
        seg += Sine(f).to_audio_segment(duration=500)

    results = set()
    for seed in range(10):
        t = AudioTrack()
        t.audio = seg
        results.add(t.shuffle(4, seed=seed).audio.raw_data)
    assert len(results) > 1


def test_shuffle_one_chunk_is_noop(track):
    raw = track.audio.raw_data
    assert track.shuffle(1).audio.raw_data == raw


def test_shuffle_invalid(track, make_wav):
    with pytest.raises(InvalidParameterError):
        track.shuffle(0)
    tiny = AudioTrack(make_wav(ms=3))
    with pytest.raises(InvalidParameterError):
        tiny.shuffle(8)


def test_save_infers_format_and_creates_dirs(track, tmp_path):
    out = tmp_path / "sub" / "dir" / "out.wav"
    track.save(out)
    assert out.exists()
    assert AudioTrack(out).duration == pytest.approx(2.0, abs=0.01)


def test_fluent_chain(track, tmp_path):
    out = tmp_path / "chain.wav"
    track.trim(1).loop(2).fade(0.2).add_silence(0.5, "end").save(out)
    assert AudioTrack(out).duration == pytest.approx(2.5, abs=0.02)


@pytest.mark.parametrize("direction", ["in", "out", "both"])
def test_zero_length_fade_is_a_noop(track, direction):
    before = track.audio.raw_data
    track.fade(0, direction)  # used to crash inside pydub
    assert track.audio.raw_data == before
