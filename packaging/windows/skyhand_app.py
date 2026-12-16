"""Entry point of Skyhand.exe (the tray app) in the Windows bundle."""
import sys

from skyhand.desktop.win_shell import main

sys.exit(main())
