import os
import shutil

import pytest
from pydub import AudioSegment
from pydub.generators import Sine

from audioprocess import (
    AudioProcessError,
    AudioTrack,
    InvalidParameterError,
    cli,
    concat_folder,
    limits,
    split_folder,
)

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")


def sound(ms=800, freq=440):
    return Sine(freq).to_audio_segment(duration=ms)


def three_takes(silence=1000):
    """800 ms of sound, a pause, 800 ms, a pause, 800 ms."""
    return (
        sound()
        + AudioSegment.silent(silence)
        + sound(freq=330)
        + AudioSegment.silent(silence)
        + sound(freq=220)
    )


def write(folder, name, audio):
    path = folder / name
    audio.export(str(path), format=path.suffix.lstrip("."))
    return path


# --- AudioTrack.split_on_silence --------------------------------------------------------------


@needs_ffmpeg
def test_split_on_silence_returns_pieces_in_order():
    t = AudioTrack()
    t.audio = three_takes()
    pieces = t.split_on_silence(min_silence=0.5, keep_silence=0.1)
    assert len(pieces) == 3
    # 0.8 s of sound plus 0.1 s of padding per side; the first and last have no outer silence
    assert [round(p.duration, 1) for p in pieces] == [0.9, 1.0, 0.9]


@needs_ffmpeg
def test_split_keep_silence_is_capped_so_pieces_do_not_overlap():
    t = AudioTrack()
    t.audio = three_takes(silence=600)
    pieces = t.split_on_silence(min_silence=0.5, keep_silence=5)  # absurd padding gets capped
    assert sum(p.duration for p in pieces) <= t.duration + 0.01


@needs_ffmpeg
def test_no_long_silence_gives_one_piece_and_all_silence_gives_none():
    t = AudioTrack()
    t.audio = sound(1500)
    assert len(t.split_on_silence()) == 1
    t.audio = AudioSegment.silent(2000)
    assert t.split_on_silence() == []


@needs_ffmpeg
def test_min_length_drops_blips():
    t = AudioTrack()
    t.audio = sound(100) + AudioSegment.silent(1000) + sound(1000)
    assert len(t.split_on_silence(min_length=0.3)) == 1
    assert len(t.split_on_silence(min_length=0.05)) == 2


@pytest.mark.parametrize(
    "kwargs",
    [
        {"threshold": 0},
        {"threshold": 5},
        {"min_silence": 0},
        {"keep_silence": -1},
        {"min_length": -1},
    ],
)
def test_split_validates_parameters(kwargs):
    t = AudioTrack()
    t.audio = sound()
    with pytest.raises(InvalidParameterError):
        t.split_on_silence(**kwargs)


def test_split_requires_audio():
    with pytest.raises(AudioProcessError, match="No audio"):
        AudioTrack().split_on_silence()


# --- split_folder ------------------------------------------------------------------------------


@pytest.fixture
def takes(tmp_path):
    write(tmp_path, "session.wav", three_takes())
    write(tmp_path, "single.wav", sound(1200))
    return tmp_path


@needs_ffmpeg
def test_split_folder_writes_numbered_pieces(takes):
    result = split_folder(takes, jobs=1, progress=False)
    names = sorted(p.name for p in result.output_dir.iterdir())
    assert names == [
        "session_split_001.wav",
        "session_split_002.wav",
        "session_split_003.wav",
        "single_split_001.wav",
    ]
    assert result.processed == ["session.wav", "single.wav"] and result.ok
    assert sorted(result.outputs) == names


@needs_ffmpeg
def test_split_folder_dry_run_and_policies(takes):
    plan = split_folder(takes, dry_run=True)
    assert plan.planned == ["session_split_###.wav", "single_split_###.wav"]
    assert not (takes / "split").exists()
    split_folder(takes, progress=False)
    skipped = split_folder(takes, on_exists="skip", progress=False)
    assert skipped.processed == [] and len(skipped.skipped) == 2
    renamed = split_folder(takes, progress=False)  # default: keep both
    assert (takes / "split" / "session_split_1_001.wav").exists()
    assert renamed.ok
    split_folder(takes, on_exists="overwrite", progress=False)
    assert len(list((takes / "split").iterdir())) == 4 + 4


@needs_ffmpeg
def test_split_folder_recursive_format_and_pipeline(takes):
    (takes / "deep").mkdir()
    write(takes / "deep", "x.wav", three_takes())
    result = split_folder(
        takes, recursive=True, output_format="flac", steps="mono,gain=-3", jobs=1, progress=False
    )
    assert (takes / "split" / "deep" / "x_split_001.flac").exists()
    piece = AudioTrack(takes / "split" / "deep" / "x_split_001.flac")
    assert piece.audio.channels == 1
    assert result.ok


@needs_ffmpeg
def test_split_folder_in_parallel_matches_serial(takes):
    a = split_folder(takes, output_dir=takes / "a", jobs=1, progress=False)
    b = split_folder(takes, output_dir=takes / "b", jobs=2, progress=False)
    assert sorted(a.outputs) == sorted(b.outputs)
    for name in a.outputs:
        assert (takes / "a" / name).read_bytes() == (takes / "b" / name).read_bytes()


@needs_ffmpeg
def test_split_folder_reports_silent_and_broken_files(tmp_path):
    write(tmp_path, "silent.wav", AudioSegment.silent(2000))
    (tmp_path / "bad.wav").write_bytes(b"garbage")
    write(tmp_path, "good.wav", three_takes())
    result = split_folder(tmp_path, jobs=1, progress=False)
    assert result.processed == ["good.wav"]
    assert set(result.failed) == {"silent.wav", "bad.wav"}
    assert "no sound found" in result.failed["silent.wav"]


@needs_ffmpeg
def test_same_stem_in_two_formats_does_not_collide(tmp_path):
    write(tmp_path, "take.wav", three_takes())
    sound(1000).export(str(tmp_path / "take.flac"), format="flac")
    result = split_folder(tmp_path, output_format="wav", jobs=2, progress=False)
    names = sorted(p.name for p in result.output_dir.iterdir())
    assert len(names) == len(set(names)) == 4  # take_001..003 + take_1_001


@pytest.mark.parametrize(
    "kwargs",
    [{"threshold": 3}, {"min_silence": 0}, {"on_exists": "x"}, {"steps": "bogus"}],
)
def test_split_folder_validates_before_touching_disk(takes, kwargs):
    with pytest.raises(InvalidParameterError):
        split_folder(takes, **kwargs)
    assert not (takes / "split").exists()


# --- concat_folder -----------------------------------------------------------------------------


@pytest.fixture
def parts(tmp_path):
    for name, ms in (("b.wav", 1000), ("a.wav", 500), ("c.wav", 700)):
        write(tmp_path, name, sound(ms))
    return tmp_path


def test_concat_joins_in_name_order(parts):
    result = concat_folder(parts, progress=False)
    assert result.processed == ["a.wav", "b.wav", "c.wav"] and result.ok
    out = AudioTrack(parts / "joined" / "joined.wav")
    assert out.duration == pytest.approx(2.2, abs=0.01)
    assert result.outputs == ["joined.wav"]


def test_concat_order_by_date(parts):
    base = 1_700_000_000
    for i, name in enumerate(("c.wav", "b.wav", "a.wav")):  # c oldest
        os.utime(parts / name, (base + i, base + i))
    assert concat_folder(parts, order="date", progress=False).processed == [
        "c.wav",
        "b.wav",
        "a.wav",
    ]


def test_concat_gap_and_crossfade(parts):
    gap = concat_folder(parts, gap=0.5, output_dir=parts / "g", progress=False)
    assert AudioTrack(gap.output_dir / "joined.wav").duration == pytest.approx(2.2 + 1.0, abs=0.01)
    xf = concat_folder(parts, crossfade=0.1, output_dir=parts / "x", progress=False)
    assert AudioTrack(xf.output_dir / "joined.wav").duration == pytest.approx(2.2 - 0.2, abs=0.01)


def test_concat_crossfade_wins_over_gap_and_is_clamped(tmp_path):
    write(tmp_path, "a.wav", sound(200))
    write(tmp_path, "b.wav", sound(200))
    result = concat_folder(tmp_path, crossfade=5, gap=3, progress=False)  # clamped to 200 ms
    assert AudioTrack(result.output_dir / "joined.wav").duration == pytest.approx(0.2, abs=0.01)


def test_concat_converts_to_the_format_of_the_first_file(tmp_path):
    write(tmp_path, "a.wav", sound(500).set_channels(2).set_frame_rate(44100))
    write(tmp_path, "b.wav", sound(500).set_channels(1).set_frame_rate(22050))
    out = AudioTrack(concat_folder(tmp_path, progress=False).output_dir / "joined.wav")
    assert (out.audio.channels, out.audio.frame_rate) == (2, 44100)
    assert out.duration == pytest.approx(1.0, abs=0.02)


def test_concat_reports_a_bad_file_and_joins_the_rest(parts):
    (parts / "b2.wav").write_bytes(b"garbage")
    result = concat_folder(parts, progress=False)
    assert list(result.failed) == ["b2.wav"] and not result.ok
    assert AudioTrack(parts / "joined" / "joined.wav").duration == pytest.approx(2.2, abs=0.01)


def test_concat_first_file_bad_still_joins_others(tmp_path):
    (tmp_path / "a.wav").write_bytes(b"garbage")
    write(tmp_path, "b.wav", sound(500))
    write(tmp_path, "c.wav", sound(500))
    result = concat_folder(tmp_path, progress=False)
    assert result.processed == ["b.wav", "c.wav"] and list(result.failed) == ["a.wav"]


def test_concat_output_limit(parts, monkeypatch):
    monkeypatch.setattr(limits, "MAX_CONCAT_SECONDS", 1.2)
    result = concat_folder(parts, progress=False)
    assert "would exceed" in " ".join(result.failed.values())
    assert result.processed == ["a.wav", "b.wav"][:1] or len(result.processed) < 3


def test_concat_name_format_and_policies(parts):
    first = concat_folder(parts, name="album", output_format="flac", progress=False)
    assert first.outputs == ["album.flac"]
    skip = concat_folder(
        parts, name="album", output_format="flac", on_exists="skip", progress=False
    )
    assert skip.skipped == ["album.flac"] and skip.outputs == []
    again = concat_folder(parts, name="album", output_format="flac", progress=False)
    assert again.outputs == ["album_1.flac"]


def test_concat_dry_run_and_empty_folder(parts, tmp_path):
    plan = concat_folder(parts, dry_run=True)
    assert plan.planned == ["joined.wav"] and not (parts / "joined").exists()
    empty = tmp_path / "empty"
    empty.mkdir()
    result = concat_folder(empty, progress=False)
    assert result.outputs == [] and result.ok


def test_concat_recursive(parts):
    (parts / "sub").mkdir()
    write(parts / "sub", "z.wav", sound(300))
    result = concat_folder(parts, recursive=True, progress=False)
    assert "sub/z.wav" in result.processed


@pytest.mark.parametrize(
    "kwargs",
    [
        {"crossfade": -1}, {"gap": -1}, {"order": "random"}, {"on_exists": "x"},
        {"name": ""}, {"name": "a/b"}, {"name": "..."}, {"name": "x?"},
    ],
)  # fmt: skip
def test_concat_validates_arguments(parts, kwargs):
    with pytest.raises(InvalidParameterError):
        concat_folder(parts, **kwargs)
    assert not (parts / "joined").exists()


# --- command line -----------------------------------------------------------------------------


@needs_ffmpeg
def test_cli_split(takes, capsys):
    assert cli.main(["split", str(takes), "--min-silence", "0.5", "--jobs", "1"]) == 0
    out = capsys.readouterr().out
    assert "2 processed" in out and "wrote session_split_001.wav" in out
    assert cli.main(["split", str(takes), "--dry-run", "-q"]) == 0


@needs_ffmpeg
def test_cli_split_failure_exit_code(tmp_path, capsys):
    write(tmp_path, "silent.wav", AudioSegment.silent(1500))
    assert cli.main(["split", str(tmp_path)]) == 1
    assert "no sound found" in capsys.readouterr().out


def test_cli_concat(parts, capsys):
    assert cli.main(["concat", str(parts), "--name", "all", "--gap", "0.1"]) == 0
    assert "wrote all.wav" in capsys.readouterr().out
    assert (parts / "joined" / "all.wav").exists()


def test_cli_concat_errors_and_dry_run(parts, capsys):
    assert cli.main(["concat", str(parts), "--name", "a/b"]) == 1
    assert capsys.readouterr().err.startswith("Error:")
    assert cli.main(["concat", str(parts), "--dry-run"]) == 0
    assert "joined.wav" in capsys.readouterr().out


def test_cli_split_and_concat_do_not_offer_irrelevant_flags():
    parser = cli.build_parser()
    sub = parser._subparsers._group_actions[0].choices
    for command in ("split", "concat"):
        text = sub[command].format_help()
        assert "--min-duration" not in text and "--name " not in text.replace("--name NAME", "")
    assert "--jobs" not in sub["concat"].format_help()
    assert "--jobs" in sub["split"].format_help()


# --- the joined file may be up to two hours --------------------------------------------------------


def test_the_default_join_limit_is_two_hours():
    assert limits.MAX_CONCAT_SECONDS == 2 * 3600


@pytest.mark.parametrize(
    ("minutes", "allowed"), [(60, True), (90, True), (120, True), (120.01, False), (180, False)]
)
def test_join_length_check_boundaries(minutes, allowed):
    from audioprocess.combine import _check_joined_length

    total_ms = minutes * 60 * 1000
    if allowed:
        _check_joined_length(total_ms)
    else:
        with pytest.raises(AudioProcessError, match="120 minutes"):
            _check_joined_length(total_ms)


def test_join_is_not_held_back_by_the_one_hour_operation_limit(parts, monkeypatch):
    monkeypatch.setattr(limits, "MAX_OUTPUT_SECONDS", 0.1)  # loop, stretch... would refuse this
    result = concat_folder(parts, progress=False)
    assert result.ok and len(result.processed) == 3


def test_join_message_names_the_limit_to_raise(parts, monkeypatch):
    monkeypatch.setattr(limits, "MAX_CONCAT_SECONDS", 1.0)
    result = concat_folder(parts, progress=False)
    assert any("MAX_CONCAT_SECONDS" in reason for reason in result.failed.values())


def test_the_joined_audio_is_sample_exact(tmp_path):
    """Joining raw audio once must give exactly what appending segment by segment gives."""
    pieces = [sound(300, 220), sound(450, 330), sound(120, 440)]
    for i, piece in enumerate(pieces):
        write(tmp_path, f"{i}.wav", piece)
    gap = AudioSegment.silent(200, frame_rate=pieces[0].frame_rate)
    expected = pieces[0] + gap + pieces[1] + gap + pieces[2]
    result = concat_folder(tmp_path, gap=0.2, progress=False)
    joined = AudioSegment.from_file(str(result.output_dir / "joined.wav"))
    assert joined.raw_data == expected.raw_data
