import os

import pytest
from pydub.generators import Sine

from audioprocess import InvalidParameterError, cli, watch_folder

pytestmark = pytest.mark.usefixtures("fake_ffmpeg")


def wav(folder, name, ms=500, freq=440):
    path = folder / name
    Sine(freq).to_audio_segment(duration=ms).export(str(path), format="wav")
    return path


class Script:
    """Runs one step per 'sleep' (that is, between two checks) to simulate time passing."""

    def __init__(self, *steps):
        self.steps = list(steps)

    def __call__(self, seconds):
        if self.steps:
            self.steps.pop(0)()


@pytest.fixture
def folder(tmp_path):
    d = tmp_path / "inbox"
    d.mkdir()
    return d


def run(folder, script=None, cycles=6, **kwargs):
    seen = []
    results = watch_folder(
        folder,
        kwargs.pop("steps", "mono"),
        interval=0.01,
        max_cycles=cycles,
        sleep=script or (lambda s: None),
        on_result=seen.append,
        **kwargs,
    )
    assert results == seen
    return results


def names(results):
    return [n for r in results for n in r.processed]


def test_existing_files_are_ignored_by_default(folder):
    wav(folder, "old.wav")
    assert run(folder) == []
    assert not (folder / "watched").exists() or not list((folder / "watched").iterdir())


def test_include_existing_processes_them_after_one_stable_check(folder):
    wav(folder, "old.wav")
    results = run(folder, include_existing=True, cycles=3)
    assert names(results) == ["old.wav"]
    assert (folder / "watched" / "old_processed.wav").exists()


def test_a_new_file_waits_for_a_second_check(folder):
    calls = []
    results = watch_folder(
        folder,
        "mono",
        interval=0.01,
        max_cycles=4,
        sleep=Script(lambda: wav(folder, "new.wav")),
        on_result=lambda r: calls.append(list(r.processed)),
    )
    assert names(results) == ["new.wav"] and calls == [["new.wav"]]


def test_a_file_that_is_still_changing_is_not_touched(folder):
    path = folder / "growing.wav"

    def grow(step):
        def _go():
            wav(folder, "growing.wav", ms=300 * step)
            os.utime(path, (1_700_000_000 + step, 1_700_000_000 + step))

        return _go

    # the file changes at every one of the first four checks, then stays the same
    script = Script(grow(1), grow(2), grow(3), grow(4))
    results = run(folder, script, cycles=7)
    assert names(results) == ["growing.wav"]
    out = (folder / "watched").iterdir()
    assert len(list(out)) == 1
    from audioprocess import AudioTrack

    assert AudioTrack(folder / "watched" / "growing_processed.wav").duration == pytest.approx(
        1.2, abs=0.02
    )


def test_modified_file_is_processed_again(folder):
    path = folder / "take.wav"

    def rewrite():
        wav(folder, "take.wav", ms=900)
        os.utime(path, (1_800_000_000, 1_800_000_000))

    script = Script(lambda: wav(folder, "take.wav"), lambda: None, lambda: None, rewrite)
    results = run(folder, script, cycles=8)
    assert names(results) == ["take.wav", "take.wav"]
    assert sorted(p.name for p in (folder / "watched").iterdir()) == [
        "take_processed.wav",
        "take_processed_1.wav",
    ]


def test_broken_file_is_reported_once_and_not_retried(folder):
    script = Script(lambda: (folder / "bad.wav").write_bytes(b"garbage"))
    results = run(folder, script, cycles=8)
    assert len(results) == 1 and list(results[0].failed) == ["bad.wav"]


def test_several_files_arriving_together_are_one_batch(folder):
    script = Script(lambda: [wav(folder, f"{n}.wav") for n in "abc"])
    results = run(folder, script, cycles=4)
    assert len(results) == 1 and names(results) == ["a.wav", "b.wav", "c.wav"]


def test_stop_callable_ends_the_loop(folder):
    ticks = []
    results = watch_folder(
        folder, "mono", interval=0.01, sleep=lambda s: ticks.append(s), stop=lambda: len(ticks) >= 3
    )
    assert results == [] and len(ticks) == 3


def test_recursive_format_and_template(folder):
    (folder / "sub").mkdir()
    script = Script(lambda: wav(folder / "sub", "x.wav"))
    results = run(
        folder, script, cycles=4, recursive=True, output_format="flac", name_template="{stem}_w"
    )
    assert names(results) == ["sub/x.wav"]
    assert (folder / "watched" / "sub" / "x_w.flac").exists()


def test_output_folder_inside_the_input_is_never_rewatched(folder):
    script = Script(lambda: wav(folder, "a.wav"))
    results = run(folder, script, cycles=8, output_dir=folder / "out", recursive=True)
    assert names(results) == ["a.wav"]  # the file written to out/ is not picked up again


def test_pipeline_steps_are_applied(folder):
    from audioprocess import AudioTrack

    script = Script(lambda: wav(folder, "a.wav", ms=1000))
    run(folder, script, cycles=4, steps="speed=2")
    assert AudioTrack(folder / "watched" / "a_processed.wav").duration == pytest.approx(
        0.5, abs=0.02
    )


def test_other_extensions_are_ignored(folder):
    script = Script(lambda: (folder / "notes.txt").write_text("x"))
    assert run(folder, script, cycles=4) == []


@pytest.mark.parametrize("interval", [0, -1])
def test_interval_must_be_positive(folder, interval):
    with pytest.raises(InvalidParameterError):
        watch_folder(folder, "mono", interval=interval, max_cycles=1)


def test_bad_input_is_reported_before_watching(tmp_path):
    from audioprocess import AudioProcessError

    with pytest.raises(AudioProcessError, match="not found"):
        watch_folder(tmp_path / "nope", "mono", max_cycles=1)
    for bad in ({"on_exists": "x"}, {"name_template": "{nope}"}):
        with pytest.raises(InvalidParameterError):
            watch_folder(tmp_path, "mono", max_cycles=1, **bad)
    for steps in ("bogus", []):
        with pytest.raises(InvalidParameterError):
            watch_folder(tmp_path, steps, max_cycles=1)


# --- command line -------------------------------------------------------------------------------


def test_cli_watch_processes_existing_and_reports(folder, capsys):
    wav(folder, "a.wav")
    code = cli.main(
        [
            "watch",
            str(folder),
            "--pipeline",
            "mono",
            "--include-existing",
            "--interval",
            "0.01",
            "--max-cycles",
            "3",
        ]
    )
    out = capsys.readouterr().out
    assert code == 0
    assert (
        "Watching" in out and "a.wav -> a_processed.wav" in out and "1 processed, 0 failed" in out
    )


def test_cli_watch_failure_exit_code_and_quiet(folder, capsys):
    (folder / "bad.wav").write_bytes(b"garbage")
    code = cli.main(
        ["watch", str(folder), "--pipeline", "mono", "--include-existing", "--interval", "0.01",
         "--max-cycles", "3", "-q"]
    )  # fmt: skip
    cap = capsys.readouterr()
    assert code == 1 and cap.out == "" and "bad.wav" in cap.err


def test_cli_watch_ctrl_c_stops_cleanly(folder, capsys, monkeypatch):
    def boom(*a, **k):
        raise KeyboardInterrupt

    monkeypatch.setattr(cli, "watch_folder", boom)
    assert cli.main(["watch", str(folder), "--pipeline", "mono"]) == 0
    assert "Stopped. 0 processed, 0 failed." in capsys.readouterr().out


def test_cli_watch_requires_a_pipeline_and_has_no_dry_run(folder, capsys):
    assert cli.main(["watch", str(folder), "--max-cycles", "1"]) == 1
    assert "needs --pipeline" in capsys.readouterr().err
    sub = cli.build_parser()._subparsers._group_actions[0].choices["watch"]
    assert "--dry-run" not in sub.format_help() and "--interval" in sub.format_help()


def test_cli_watch_uses_a_preset(folder, tmp_path, capsys):
    wav(folder, "a.wav")
    preset = tmp_path / "p.toml"
    preset.write_text('pipeline = "mono"\nprefix = "w_"\n', encoding="utf-8")
    cli.main(
        [
            "watch",
            str(folder),
            "--preset",
            str(preset),
            "--include-existing",
            "--interval",
            "0.01",
            "--max-cycles",
            "3",
            "-q",
        ]
    )
    assert (folder / "watched" / "w_a.wav").exists()
