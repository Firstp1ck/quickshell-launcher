"""The user's own terminal and text editor, for terminal applications and repositories."""

import os
import shlex
import shutil

# Asked for only without TERMINAL. The first two stand for the default terminal, of the desktop and of Debian.
TERMINALS = ("xdg-terminal-exec", "x-terminal-emulator", "kitty", "foot", "alacritty", "ghostty", "wezterm", "konsole",
             "gnome-terminal", "ptyxis", "kgx", "xfce4-terminal", "mate-terminal", "terminator", "xterm")
# What comes before the command. After -e these would take only one argument, or none.
COMMAND_OPTIONS = {"gnome-terminal": "--", "ptyxis": "--", "kgx": "--",
                   "xfce4-terminal": "-x", "mate-terminal": "-x", "terminator": "-x"}
# With one of these a graphical editor such as Emacs stays in the terminal.
TERMINAL_OPTIONS = {"-nw", "--no-window-system"}
# The -t of emacs itself means something else.
EMACSCLIENT_OPTIONS = {"-t", "--tty"}


def terminal_command():
    """Return the start of a command line that runs the program after it in the user's terminal."""
    value = os.environ.get("TERMINAL")
    if value:
        terminal = shlex.split(value)
        if not terminal:
            raise ValueError("TERMINAL must name a terminal executable")
        if not shutil.which(terminal[0]):
            raise ValueError(f"{terminal[0]}, the terminal in TERMINAL, is missing or not executable")
    else:
        terminal = [name for name in TERMINALS if shutil.which(name)][:1]
        if not terminal:
            raise ValueError("No terminal was found; set TERMINAL to yours")
    return [*terminal, COMMAND_OPTIONS.get(os.path.basename(terminal[0]), "-e")]


def chosen_editor():
    """Return the command in VISUAL or EDITOR, or None when neither names one."""
    for name in ("VISUAL", "EDITOR"):
        editor = shlex.split(os.environ.get(name) or "")
        if editor:
            if not shutil.which(editor[0]):
                raise ValueError(f"{editor[0]}, the editor in {name}, is missing or not executable")
            return editor
    return None


def stays_in_terminal(editor):
    options = TERMINAL_OPTIONS
    if os.path.basename(editor[0]) == "emacsclient":
        options = options | EMACSCLIENT_OPTIONS
    return not options.isdisjoint(editor)


def repository_opener(path):
    """Return how to open this directory in the user's editor: (command, None) or (None, desktop entry).

    The command is meant to run in the directory.
    """
    # Imported here so that the delayed quick-action step does not load Gio.
    from backend import apps
    editor = chosen_editor()
    if editor is None:
        return None, apps.default_text_editor()
    if apps.has_own_window(editor[0]) and not stays_in_terminal(editor):
        return [*editor, path], None
    return [*terminal_command(), *editor, "."], None
