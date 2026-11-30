import pytest
from pydub.generators import Sine


@pytest.fixture
def make_wav(tmp_path):
    """Create a synthetic sine-tone wav file and return its path."""

    def _make(name="tone.wav", ms=2000, freq=440, folder=None):
        folder = folder or tmp_path
        path = folder / name
        Sine(freq).to_audio_segment(duration=ms).export(str(path), format="wav")
        return path

    return _make


@pytest.fixture
def fake_ffmpeg(monkeypatch):
    """Pretend ffmpeg is installed so wav-only tests run on any machine."""
    monkeypatch.setattr("audioprocess.utils.shutil.which", lambda name: f"/fake/{name}")


@pytest.fixture(autouse=True)
def isolated_config(tmp_path_factory, monkeypatch):
    """Tests must never read or write the real user settings file."""
    monkeypatch.setenv("AUDIOPROCESS_CONFIG", str(tmp_path_factory.mktemp("cfg") / "config.toml"))
