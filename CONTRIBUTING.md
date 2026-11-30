# Contributing

```bash
git clone https://github.com/ekosistema/audio-process.git
cd audio-process
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
pre-commit install
```

Requires Python 3.10+ and FFmpeg on your PATH.

- Lint/format: `ruff check . && ruff format --check .`
- Tests: `pytest`
- One purpose per branch; use Conventional Commits (`feat:`, `fix:`, `chore:`).
- Update the README in the same PR that changes the behavior it describes.
- Never commit secrets; the gitleaks hook runs on commit.
