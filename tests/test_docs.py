"""Executes the examples in README.md so the documentation cannot silently rot."""

import re
import shlex
import shutil
from pathlib import Path

import pytest
from pydub.generators import Sine

from audioprocess import cli

README = (Path(__file__).resolve().parent.parent / "README.md").read_text(encoding="utf-8")


def blocks(lang: str) -> list[str]:
    return re.findall(rf"```{lang}\n(.*?)```", README, re.S)


@pytest.fixture
def workdir(tmp_path, monkeypatch, fake_ffmpeg):
    samples = tmp_path / "samples"
    samples.mkdir()
    Sine(440).to_audio_segment(duration=3000).export(str(samples / "a.wav"), format="wav")
    Sine(220).to_audio_segment(duration=3000).export(str(samples / "guitar.wav"), format="wav")
    Sine(220).to_audio_segment(duration=3000).export(str(tmp_path / "guitar.wav"), format="wav")
    monkeypatch.chdir(tmp_path)
    return tmp_path


def test_python_examples_run(workdir):
    examples = blocks("python")
    assert len(examples) >= 2
    for code in examples:
        exec(compile(code, "<README>", "exec"), {})
    assert (workdir / "guitar_processed.wav").exists()


def cli_commands() -> list[list[str]]:
    cmds = []
    for block in blocks("bash"):
        for line in block.splitlines():
            line = line.split("  #")[0].strip()
            if (
                line.startswith("audioprocess ")
                and "./samples" in line
                or line == "audioprocess ops"
            ):
                cmds.append(shlex.split(line)[1:])
    return cmds


def test_cli_examples_are_found():
    assert len(cli_commands()) >= 5


@pytest.mark.parametrize("argv", cli_commands(), ids=lambda a: " ".join(a)[:50])
def test_cli_examples_run(workdir, argv, capsys):
    if "mp3" in argv and shutil.which("ffmpeg") is None:
        pytest.skip("ffmpeg not installed")
    if argv[0] == "watch":  # runs until Ctrl+C: check that it parses, not that it finishes
        cli.build_parser().parse_args(argv)
        return
    if argv[0] in ("split", "inspect") and shutil.which("ffmpeg") is None:
        pytest.skip("ffmpeg not installed")
    assert cli.main(argv) == 0


def test_preset_example_is_valid(tmp_path):
    toml_blocks = blocks("toml")
    assert toml_blocks
    preset = tmp_path / "p.toml"
    preset.write_text(toml_blocks[0], encoding="utf-8")
    assert cli.load_preset(preset)["pipeline"]


def test_documented_options_exist():
    """Every --flag in the options table is accepted by the CLI."""
    table = README.split("Options shared by all batch commands:")[1].split("Exit codes")[0]
    flags = set(re.findall(r"`(-{1,2}[\w-]+)", table))
    help_text = cli.build_parser()._subparsers._group_actions[0].choices["fade"].format_help()
    missing = {f for f in flags if f not in help_text}
    assert flags and not missing, missing


def test_every_documented_pipeline_operation_exists():
    from audioprocess.pipeline import OPERATIONS

    sentence = README.split("Operations:")[1].split("(run")[0]
    for name in re.findall(r"`(\w+)`", sentence):
        assert name in OPERATIONS, name


# --- the README is the front door: its links and images must work -------------------------------


def _headings_slugs() -> set[str]:
    """GitHub's anchor for each heading: lower-case, drop punctuation/emoji, spaces to hyphens."""
    slugs: dict[str, int] = {}
    out = set()
    in_code = False
    for line in README.splitlines():
        if line.startswith("```"):
            in_code = not in_code
        match = None if in_code else re.match(r"^#{1,6}\s+(.*)$", line)
        if not match:
            continue
        text = re.sub(r"<[^>]+>", "", match.group(1)).strip().lower()  # drop inline HTML
        slug = re.sub(r"[^\w\- ]", "", text).replace(" ", "-")
        count = slugs.get(slug, 0)
        slugs[slug] = count + 1
        out.add(slug if count == 0 else f"{slug}-{count}")
    return out


def test_internal_anchor_links_resolve():
    slugs = _headings_slugs()
    anchors = re.findall(r"\]\(#([^)]+)\)", README)
    assert anchors
    missing = sorted({a for a in anchors if a not in slugs})
    assert not missing, f"anchors without a heading: {missing}"


def test_local_files_and_images_exist():
    root = Path(__file__).resolve().parent.parent
    targets = re.findall(r"\]\((?!https?:|#|mailto:)([^)\s]+)\)", README)
    targets += re.findall(r'(?:src|href)="(?!https?:|#)([^"]+)"', README)
    assert "docs/assets/banner.svg" in targets
    missing = sorted({t for t in targets if not (root / t).exists()})
    assert not missing, f"README points to files that do not exist: {missing}"
