"""Allow `python -m audioprocess`."""

import sys

from .cli import main

sys.exit(main())
