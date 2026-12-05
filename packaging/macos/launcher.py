"""Entry point for the Mac app (PyInstaller, built by packaging/macos/build.py)."""

import sys

from luxtunes.__main__ import main

# The Finder may hand a new app "-psn_…" (its process serial number): not a command.
sys.argv = [sys.argv[0]] + [a for a in sys.argv[1:] if not a.startswith("-psn_")]

sys.exit(main())
