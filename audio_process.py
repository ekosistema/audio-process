"""
Audio Process Tool
------------------
Wrapper script for launching the audio processing CLI.

Author: CeleroLab
License: MIT
"""

import sys
from pathlib import Path

# Allow running from a source checkout without installing the package.
sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))

from audioprocess.cli import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
