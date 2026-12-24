"""The environment of the desktop, for the programs that do not come with the AppImage."""

import os


def host_environment():
    """Return the environment for a program of the computer.

    packaging/AppRun lists every variable it changed and keeps the value each had before. From a checkout
    there is no such list, and this is a plain copy.
    """
    environment = dict(os.environ)
    for name in environment.pop("QUICKSHELL_LAUNCHER_CHANGED", "").split():
        environment.pop(name, None)
        original = environment.pop(f"QUICKSHELL_LAUNCHER_HOST_{name}", None)
        if original is not None:
            environment[name] = original
    return environment
