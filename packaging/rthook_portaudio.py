"""Hook de arranque (Linux): que sounddevice use la PortAudio empaquetada
si el sistema no tiene una instalada."""

import ctypes.util
import glob
import os
import sys

if sys.platform.startswith("linux"):
    _orig = ctypes.util.find_library

    def _find_library(name):
        found = _orig(name)
        if found is None and name == "portaudio":
            bundled = sorted(glob.glob(os.path.join(sys._MEIPASS, "libportaudio.so*")))
            if bundled:
                return bundled[0]
        return found

    ctypes.util.find_library = _find_library
