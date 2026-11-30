from pathlib import Path

import pytest

from audioprocess import InvalidParameterError, cli, config, tui

pytestmark = pytest.mark.usefixtures("fake_ffmpeg")


@pytest.fixture
def cfg_file(tmp_path, monkeypatch):
    path = tmp_path / "settings" / "config.toml"
    monkeypatch.setenv("AUDIOPROCESS_CONFIG", str(path))
    return path


# --- file location ----------------------------------------------------------------------------


def test_env_override_wins(cfg_file):
    assert config.config_path() == cfg_file


def test_default_location_per_platform(monkeypatch, tmp_path):
    monkeypatch.setenv("APPDATA", str(tmp_path / "roaming"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    assert config._default_dir(windows=True) == tmp_path / "roaming" / "audioprocess"
    assert config._default_dir(windows=False) == tmp_path / "xdg" / "audioprocess"
    monkeypatch.delenv("XDG_CONFIG_HOME")
    assert config._default_dir(windows=False).parts[-2:] == (".config", "audioprocess")
    monkeypatch.delenv("APPDATA")
    assert config._default_dir(windows=True).parts[-3:] == ("AppData", "Roaming", "audioprocess")


# --- load / save --------------------------------------------------------------------------------


def test_missing_file_means_no_settings(cfg_file):
    assert config.load_config() == {}


def test_save_and_load_round_trip(cfg_file):
    values = {
        "folder": 'C:\\Music\\my "best" tracks',
        "recursive": True,
        "output_format": "mp3",
        "on_exists": "skip",
        "jobs": 3,
        "bitrate": "192k",
        "keep_tags": False,
    }
    config.save_config(values)
    assert config.load_config() == values
    assert cfg_file.read_text(encoding="utf-8").startswith("# audioprocess settings")


def test_non_ascii_values_survive(cfg_file):
    config.save_config({"folder": "Música/canción"})
    assert config.load_config()["folder"] == "Música/canción"


def test_save_is_atomic_and_leaves_no_temp_files(cfg_file):
    config.save_config({"jobs": 2})
    assert [p.name for p in cfg_file.parent.iterdir()] == ["config.toml"]


def test_output_format_is_normalised(cfg_file):
    config.save_config({"output_format": ".MP3"})
    assert config.load_config()["output_format"] == "mp3"


@pytest.mark.parametrize(
    "data",
    [
        {"nope": 1},
        {"jobs": "2"},
        {"jobs": True},
        {"recursive": 1},
        {"jobs": 0},
        {"on_exists": "clobber"},
        {"output_format": "exe"},
        {"folder": 5},
    ],
)
def test_invalid_settings_are_rejected(data, cfg_file):
    with pytest.raises(InvalidParameterError):
        config.save_config(data)
    assert not cfg_file.exists()


@pytest.mark.parametrize("text", ["jobs = [oops", "evil = 1\n", 'on_exists = "x"\n'])
def test_damaged_file_raises_or_warns(cfg_file, capsys, text):
    cfg_file.parent.mkdir(parents=True)
    cfg_file.write_text(text, encoding="utf-8")
    with pytest.raises(InvalidParameterError):
        config.load_config()
    assert config.load_config_or_warn() == {}
    assert "ignoring settings file" in capsys.readouterr().err


# --- set / unset / reset ------------------------------------------------------------------------


def test_set_unset_reset(cfg_file):
    assert config.set_value("jobs", "4") == {"jobs": 4}
    assert config.set_value("keep_tags", "yes") == {"jobs": 4, "keep_tags": True}
    assert config.unset_value("jobs") == {"keep_tags": True}
    assert config.reset_config() is True
    assert config.reset_config() is False
    assert not cfg_file.exists()


@pytest.mark.parametrize(
    ("key", "raw"),
    [("jobs", "many"), ("jobs", "0"), ("keep_tags", "maybe"), ("on_exists", "x"), ("bogus", "1")],
)
def test_set_rejects_bad_values_and_keeps_the_file_untouched(cfg_file, key, raw):
    config.set_value("jobs", "2")
    with pytest.raises(InvalidParameterError):
        config.set_value(key, raw)
    assert config.load_config() == {"jobs": 2}


def test_unset_unknown_key(cfg_file):
    with pytest.raises(InvalidParameterError):
        config.unset_value("bogus")


@pytest.mark.parametrize(
    ("raw", "expected"), [("TRUE", True), ("off", False), ("1", True), ("no", False)]
)
def test_bool_parsing(raw, expected):
    assert config.parse_value("recursive", raw) is expected


# --- command line --------------------------------------------------------------------------------


def test_cli_config_commands(cfg_file, capsys):
    assert cli.main(["config", "path"]) == 0
    assert str(cfg_file) in capsys.readouterr().out
    assert cli.main(["config", "show"]) == 0
    assert "No saved settings" in capsys.readouterr().out
    assert cli.main(["config", "set", "on_exists", "skip"]) == 0
    assert cli.main(["config", "set", "jobs", "2"]) == 0
    capsys.readouterr()
    assert cli.main(["config", "show"]) == 0
    shown = capsys.readouterr().out
    assert "on_exists = skip" in shown and "jobs = 2" in shown
    assert cli.main(["config", "unset", "jobs"]) == 0
    assert cli.main(["config", "reset"]) == 0
    assert "Settings deleted" in capsys.readouterr().out
    assert cli.main(["config", "reset"]) == 0
    assert "no saved settings" in capsys.readouterr().out


def test_cli_config_errors(cfg_file, capsys):
    assert cli.main(["config", "set", "jobs", "zero"]) == 1
    assert capsys.readouterr().err.startswith("Error:")
    assert cli.main(["config", "set", "bogus", "1"]) == 1
    with pytest.raises(SystemExit):
        cli.main(["config"])  # an action is required


@pytest.fixture
def audio(tmp_path, make_wav):
    folder = tmp_path / "audio"
    folder.mkdir()
    make_wav("a.wav", folder=folder, ms=500)
    return folder


def test_saved_defaults_apply_to_commands(cfg_file, audio, capsys):
    config.save_config({"on_exists": "skip", "output_format": "flac"})
    assert cli.main(["run", str(audio), "--pipeline", "mono", "-q"]) == 0
    assert (audio / "processed" / "a_processed.flac").exists()
    cli.main(["run", str(audio), "--pipeline", "mono", "-q"])
    assert [p.name for p in (audio / "processed").iterdir()] == ["a_processed.flac"]  # skip


def test_precedence_flag_over_preset_over_config(cfg_file, audio, tmp_path, capsys):
    config.save_config({"output_format": "flac"})
    preset = tmp_path / "p.toml"
    preset.write_text('pipeline = "mono"\noutput_format = "ogg"\n', encoding="utf-8")
    cli.main(["run", str(audio), "--preset", str(preset), "-q"])
    assert (audio / "processed" / "a_processed.ogg").exists()  # preset beats config
    cli.main(["run", str(audio), "--preset", str(preset), "--format", "wav", "-q"])
    assert (audio / "processed" / "a_processed.wav").exists()  # flag beats preset


def test_saved_defaults_apply_to_split_and_concat(cfg_file, audio):
    config.save_config({"output_format": "flac"})
    assert cli.main(["concat", str(audio), "-q"]) == 0
    assert (audio / "joined" / "joined.flac").exists()


def test_damaged_config_does_not_break_commands(cfg_file, audio, capsys):
    cfg_file.parent.mkdir(parents=True)
    cfg_file.write_text("this is = not [valid", encoding="utf-8")
    assert cli.main(["run", str(audio), "--pipeline", "mono", "-q"]) == 0
    assert "ignoring settings file" in capsys.readouterr().err


# --- interactive menu -----------------------------------------------------------------------------


def feed(monkeypatch, answers):
    it = iter(answers)

    def fake(prompt=""):
        try:
            return next(it)
        except StopIteration:
            raise EOFError from None

    monkeypatch.setattr("builtins.input", fake)


@pytest.fixture(autouse=True)
def quiet_terminal(monkeypatch):
    monkeypatch.setenv("NO_COLOR", "1")


def test_menu_changes_are_saved_and_restored(cfg_file, audio, monkeypatch, capsys):
    monkeypatch.chdir(audio.parent)
    feed(monkeypatch, ["settings", "1", str(audio), "2", "y", "3", "flac", "4", "skip", "b", "q"])
    tui.run_menu()
    assert "(saved for next time)" in capsys.readouterr().out
    assert config.load_config() == {
        "folder": str(audio.resolve()),
        "recursive": True,
        "output_format": "flac",
        "on_exists": "skip",
    }
    feed(monkeypatch, ["q"])  # a new session starts from the saved settings
    tui.run_menu()
    out = capsys.readouterr().out
    assert f"Folder: {audio.resolve()}" in out and "Output format: flac" in out
    assert "Sub-folders: included" in out and "Existing files: skip" in out


def test_menu_ignores_a_saved_folder_that_no_longer_exists(cfg_file, tmp_path, monkeypatch, capsys):
    config.save_config({"folder": str(tmp_path / "gone"), "recursive": True})
    monkeypatch.chdir(tmp_path)
    feed(monkeypatch, ["q"])
    tui.run_menu()
    out = capsys.readouterr().out
    assert f"Folder: {Path.cwd()}" in out and "Sub-folders: included" in out


def test_menu_reset_deletes_saved_settings(cfg_file, tmp_path, monkeypatch, capsys):
    config.save_config({"recursive": True})
    monkeypatch.chdir(tmp_path)
    feed(monkeypatch, ["settings", "r", "b", "q"])
    tui.run_menu()
    out = capsys.readouterr().out
    assert "Saved settings deleted" in out and not cfg_file.exists()
    assert "Sub-folders: not included" in out.rsplit("Audio Process", 1)[1]


def test_menu_survives_an_unwritable_config(cfg_file, tmp_path, monkeypatch, capsys):
    def boom(values):
        raise OSError("disk is read-only")

    monkeypatch.setattr(tui, "save_config", boom)
    monkeypatch.chdir(tmp_path)
    feed(monkeypatch, ["settings", "2", "y", "b", "q"])
    tui.run_menu()
    out = capsys.readouterr().out
    assert "Could not save the settings: disk is read-only" in out and "Goodbye" in out


def test_menu_shows_where_settings_are_saved(cfg_file, tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    feed(monkeypatch, ["settings", "b", "q"])
    tui.run_menu()
    assert f"Saved in {cfg_file}" in capsys.readouterr().out
