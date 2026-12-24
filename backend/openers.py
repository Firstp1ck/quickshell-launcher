"""The user's own terminal and text editor, for terminal applications and repositories."""

import os
import shlex
import shutil

# Asked for only without TERMINAL. The first one reads the default terminal of the desktop; the others are
# terminals that take a command after -e.
TERMINALS = ("xdg-terminal-exec", "kitty", "foot", "alacritty", "ghostty", "wezterm", "konsole", "xterm")
# With one of these a graphical editor such as Emacs stays in the terminal.
TERMINAL_OPTIONS = {"-nw", "--no-window-system"}


def terminal_command():
    """Return the start of a command line that runs the program after it in the user's terminal."""
    value = os.environ.get("TERMINAL")
    if value:
        terminal = shlex.split(value)
        if not terminal:
            raise ValueError("TERMINAL must name a terminal executable")
        return [*terminal, "-e"]
    for name in TERMINALS:
        if shutil.which(name):
            return [name, "-e"]
    raise ValueError("No terminal was found; set TERMINAL to yours")


def chosen_editor():
    """Return the command in VISUAL or EDITOR, or None when neither names one."""
    for name in ("VISUAL", "EDITOR"):
        editor = shlex.split(os.environ.get(name) or "")
        if editor:
            if not shutil.which(editor[0]):
                raise ValueError(f"{editor[0]}, the editor in {name}, is missing or not executable")
            return editor
    return None


def repository_opener(path):
    """Return how to open this directory in the user's editor: (command, None) or (None, desktop entry).

    The command is meant to run in the directory.
    """
    # Imported here so that the delayed quick-action step does not load Gio.
    from backend import apps
    editor = chosen_editor()
    if editor is None:
        return None, apps.default_text_editor()
    if apps.has_own_window(editor[0]) and not TERMINAL_OPTIONS.intersection(editor):
        return [*editor, path], None
    return [*terminal_command(), *editor, "."], None
