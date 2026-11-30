import pytest

from audioprocess import __version__, cli


@pytest.fixture
def folder(tmp_path, make_wav, fake_ffmpeg):
    make_wav("a.wav", ms=1500)
    (tmp_path / "sub").mkdir()
    make_wav("b.wav", ms=1500, folder=tmp_path / "sub")
    return tmp_path


def run(argv, capsys):
    code = cli.main([str(a) for a in argv])
    out = capsys.readouterr()
    return code, out.out, out.err


def test_version(capsys):
    with pytest.raises(SystemExit) as e:
        cli.main(["--version"])
    assert e.value.code == 0
    assert __version__ in capsys.readouterr().out


def test_no_command_opens_menu(monkeypatch):
    called = []
    monkeypatch.setattr(cli, "main_menu", lambda: called.append(1))
    assert cli.main([]) == 0 and called == [1]
    assert cli.main(["menu"]) == 0 and len(called) == 2


def test_ops_lists_operations(capsys):
    code, out, _ = run(["ops"], capsys)
    assert code == 0 and "normalize" in out and "crossfade_loop" in out


def test_usage_error_exits_2(capsys):
    with pytest.raises(SystemExit) as e:
        cli.main(["silence"])  # --duration is required
    assert e.value.code == 2


def test_fade_command(folder, capsys):
    code, out, _ = run(["fade", folder, "--duration", "0.1", "-q"], capsys)
    assert code == 0 and out == ""
    assert (folder / "faded" / "a_faded.wav").exists()


def test_summary_is_printed_when_not_quiet(folder, capsys):
    code, out, _ = run(["fade", folder], capsys)
    assert code == 0 and "1 processed" in out


@pytest.mark.parametrize(
    "extra",
    [
        ["loop", "--iterations", "2", "--fade", "0.1"],
        ["loop", "--iterations", "2", "--crossfade", "0.1"],
        ["shuffle", "--chunks", "4", "--seed", "1"],
        ["silence", "--duration", "0.5", "--position", "both"],
        ["run", "--pipeline", "normalize,mono"],
    ],
)
def test_each_command_runs(folder, capsys, extra):
    code, out, _ = run([extra[0], folder, *extra[1:], "-q"], capsys)
    assert code == 0


def test_recursive_output_and_format_flags(folder, capsys, tmp_path):
    dest = tmp_path / "dest"
    code, _, _ = run(
        ["run", folder, "--pipeline", "mono", "-r", "-o", dest, "--format", "flac", "-q"], capsys
    )
    assert code == 0
    assert (dest / "a_processed.flac").exists()
    assert (dest / "sub" / "b_processed.flac").exists()


def test_dry_run_flag(folder, capsys):
    code, out, _ = run(["run", folder, "--pipeline", "mono", "-r", "--dry-run"], capsys)
    assert code == 0 and "Dry run: 2 file(s)" in out and "sub/b_processed.wav" in out
    assert not (folder / "processed").exists()


def test_dry_run_quiet_prints_nothing(folder, capsys):
    code, out, _ = run(["run", folder, "--pipeline", "mono", "--dry-run", "-q"], capsys)
    assert code == 0 and out == ""


def test_on_exists_flag(folder, capsys):
    run(["fade", folder, "-q"], capsys)
    code, out, _ = run(["fade", folder, "--on-exists", "skip"], capsys)
    assert code == 0 and "1 skipped" in out


def test_extensions_flag(folder, capsys):
    code, out, _ = run(["fade", folder, "--extensions", "flac"], capsys)
    assert code == 0 and "0 processed" in out


def test_failed_files_give_exit_code_1(folder, capsys):
    (folder / "bad.wav").write_bytes(b"garbage")
    code, out, _ = run(["fade", folder], capsys)
    assert code == 1 and "1 failed" in out and "bad.wav" in out


def test_failed_files_quiet_go_to_stderr(folder, capsys):
    (folder / "bad.wav").write_bytes(b"garbage")
    code, out, err = run(["fade", folder, "-q"], capsys)
    assert code == 1 and out == "" and "bad.wav" in err


@pytest.mark.parametrize(
    "argv",
    [
        ["run", "{f}"],  # no pipeline
        ["run", "{f}", "--pipeline", "bogus"],
        ["fade", "{f}/missing"],
        ["silence", "{f}", "--duration", "1", "--position", "zzz"],
        ["fade", "{f}", "--format", "exe"],
    ],
)
def test_errors_give_exit_code_1_and_message(folder, capsys, argv):
    argv = [a.replace("{f}", str(folder)) for a in argv]
    code, out, err = run(argv, capsys)
    assert code == 1 and err.startswith("Error:")


def test_keyboard_interrupt_exit_code(folder, capsys, monkeypatch):
    def boom(*a, **k):
        raise KeyboardInterrupt

    monkeypatch.setattr(cli, "process_folder", boom)
    code, _, err = run(["fade", folder], capsys)
    assert code == 130 and "Cancelled" in err


# --- presets ------------------------------------------------------------------


def write_preset(path, text):
    path.write_text(text, encoding="utf-8")
    return path


def test_preset_supplies_pipeline_and_options(folder, capsys, tmp_path):
    preset = write_preset(
        tmp_path / "p.toml",
        'pipeline = "mono,reverse"\nprefix = "x_"\nrecursive = true\noutput_format = "flac"\n',
    )
    code, _, _ = run(["run", folder, "--preset", preset, "-q"], capsys)
    assert code == 0
    assert (folder / "processed" / "x_a.flac").exists()
    assert (folder / "processed" / "sub" / "x_b.flac").exists()


def test_cli_flags_override_preset(folder, capsys, tmp_path):
    preset = write_preset(tmp_path / "p.toml", 'pipeline = "mono"\nprefix = "x_"\n')
    code, _, _ = run(["run", folder, "--preset", preset, "--prefix", "y_", "-q"], capsys)
    assert code == 0 and (folder / "processed" / "y_a.wav").exists()


@pytest.mark.parametrize(
    "text",
    [
        'pipeline = "mono"\nevil = "rm -rf"\n',  # unknown key
        "pipeline = 5\n",  # wrong type
        "jobs = true\n",  # bool where int expected
        "pipeline = [unclosed\n",  # invalid TOML
    ],
)
def test_invalid_presets_rejected(folder, capsys, tmp_path, text):
    preset = write_preset(tmp_path / "p.toml", text)
    code, _, err = run(["run", folder, "--preset", preset], capsys)
    assert code == 1 and err.startswith("Error:")


def test_missing_preset_file(folder, capsys, tmp_path):
    code, _, err = run(["run", folder, "--preset", tmp_path / "nope.toml"], capsys)
    assert code == 1 and "not found" in err


def test_preset_cannot_set_output_dir(folder, capsys, tmp_path):
    preset = write_preset(tmp_path / "p.toml", 'pipeline = "mono"\noutput_dir = "/etc"\n')
    code, _, err = run(["run", folder, "--preset", preset], capsys)
    assert code == 1 and "Unknown preset key" in err
