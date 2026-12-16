"""Entry point of skyhand-native-host.exe: what Chrome and Edge run so the extension can reach Skyhand."""
import sys

from skyhand.server.nativehost import main

sys.exit(main())
