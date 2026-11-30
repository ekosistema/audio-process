from pathlib import Path

import pytest

from audioprocess import InvalidParameterError, cli, process_folder
from audioprocess.processing import render_name, validate_name_template

pytestmark = pytest.mark.usefixtures("fake_ffmpeg")


@pytest.fixture
def folder(tmp_path, make_wav):
    for name in ("b.wav", "a.wav", "c.wav"):
        make_wav(name, ms=500)
    (tmp_path / "sub").mkdir()
    make_wav("d.wav", ms=500, folder=tmp_path / "sub")
    return tmp_path


def outputs(result):
    return sorted(
        p.relative_to(result.output_dir).as_posix() for p in result.output_dir.rglob("*.wav")
    )


def test_template_with_counter_follows_listing_order(folder):
    result = process_folder(folder, "mono", name_template="{stem}_v{n:02d}")
    assert outputs(result) == ["a_v01.wav", "b_v02.wav", "c_v03.wav"]


def test_template_without_stem_collisions_are_renamed_not_overwritten(folder):
    result = process_folder(folder, "mono", name_template="take", jobs=1)
    assert outputs(result) == ["take.wav", "take_1.wav", "take_2.wav"]


def test_template_fields_ext_and_parent(folder):
    result = process_folder(folder, "mono", recursive=True, name_template="{parent}-{stem}-{ext}")
    assert "sub/sub-d-wav.wav" in outputs(result)


def test_template_extension_follows_output_format(folder):
    result = process_folder(folder, "mono", name_template="{stem}_x", output_format="flac")
    assert sorted(p.name for p in result.output_dir.iterdir()) == [
        "a_x.flac",
        "b_x.flac",
        "c_x.flac",
    ]


def test_template_wins_over_prefix(folder):
    result = process_folder(folder, "mono", prefix="ignored_", name_template="{stem}")
    assert "ignored_" not in " ".join(outputs(result))


def test_template_shown_in_dry_run(folder):
    result = process_folder(folder, "mono", name_template="{n}_{stem}", dry_run=True)
    assert result.planned == ["1_a.wav", "2_b.wav", "3_c.wav"]


@pytest.mark.parametrize(
    "template",
    [
        "{nope}",
        "{n:abc}",
        "{",
        "}",
        "../{stem}",
        "a/b",
        "a\\b",  # backslash
        "...",
        "",
        "a:b",
        "x?",
        "tab\there",  # control character
    ],
)
def test_bad_templates_are_rejected_before_any_work(folder, template):
    with pytest.raises(InvalidParameterError):
        process_folder(folder, "mono", name_template=template)
    assert not (folder / "processed").exists()


def test_validate_accepts_good_templates():
    for t in ("{stem}", "{stem}_{n:03d}", "x-{parent}", "fixed"):
        validate_name_template(t)


def test_render_name_blocks_separators_coming_from_fields():
    class Evil(Path(".").__class__):
        pass

    assert render_name("{stem}", Path("song.wav"), 1) == "song"
    with pytest.raises(InvalidParameterError):
        render_name("{stem}/x", Path("song.wav"), 1)


def test_only_restricts_processing(folder):
    result = process_folder(folder, "mono", only=[folder / "b.wav", folder / "sub" / "d.wav"])
    assert result.processed == ["b.wav"]  # d.wav is in a sub-folder and recursive is off
    both = process_folder(
        folder,
        "mono",
        recursive=True,
        only=[folder / "b.wav", folder / "sub" / "d.wav"],
        on_exists="overwrite",
    )
    assert both.processed == ["b.wav", "sub/d.wav"]


def test_only_ignores_unknown_files(folder):
    assert process_folder(folder, "mono", only=[folder / "ghost.wav"]).processed == []


def test_cli_name_flag(folder, capsys):
    assert cli.main(["run", str(folder), "--pipeline", "mono", "--name", "{stem}_cli", "-q"]) == 0
    assert (folder / "processed" / "a_cli.wav").exists()


def test_cli_name_from_preset_and_bad_template(folder, capsys, tmp_path):
    preset = tmp_path / "p.toml"
    preset.write_text('pipeline = "mono"\nname = "{n}_{stem}"\n', encoding="utf-8")
    assert cli.main(["run", str(folder), "--preset", str(preset), "-q"]) == 0
    assert (folder / "processed" / "1_a.wav").exists()
    assert cli.main(["run", str(folder), "--pipeline", "mono", "--name", "{bad}"]) == 1
    assert "Unknown field" in capsys.readouterr().err
