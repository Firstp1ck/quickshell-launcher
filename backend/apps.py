"""Desktop applications: listing and starting them through Gio, without GTK."""

import os
from pathlib import Path
import re
import warnings

from backend.hostenv import host_environment
from backend.openers import terminal_command
from backend.paths import resolve_paths


def prepare_data_dirs():
    """Add the Flatpak export directories to XDG_DATA_DIRS when they are missing.

    Empty and relative entries are invalid by the XDG specification, but GLib would
    search them below the working directory, so they are dropped.
    GLib reads the variable once, at its first use, so this must run before that.
    """
    current = ([entry for entry in os.environ.get("XDG_DATA_DIRS", "").split(":") if os.path.isabs(entry)]
               or ["/usr/local/share", "/usr/share"])
    present = {entry.rstrip("/") for entry in current}
    flatpak = (str(resolve_paths().home / ".local/share/flatpak/exports/share"),
               "/var/lib/flatpak/exports/share")
    missing = [entry for entry in flatpak if entry not in present]
    os.environ["XDG_DATA_DIRS"] = ":".join([*missing, *current])


prepare_data_dirs()

from gi import PyGIDeprecationWarning  # noqa: E402
from gi.repository import Gio, GLib  # noqa: E402

# GLib 2.80 moved DesktopAppInfo to GioUnix; the old name works on both sides of that change.
warnings.filterwarnings("ignore", r"Gio\.DesktopAppInfo is deprecated", PyGIDeprecationWarning)


def icon_name(app):
    """Return the entry's icon as a theme name or absolute path, or an empty string."""
    icon = app.get_icon()
    if icon is None:
        return ""
    name = icon.to_string() or ""
    # Gio serialises some themed icons as ". GThemedIcon <names>", which names no icon.
    if name.startswith(". ") and isinstance(icon, Gio.ThemedIcon):
        return icon.get_names()[0]
    return name


def list_applications():
    """Return (id, display name, description, icon) of every visible application."""
    return [(app.get_id(), app.get_display_name(), app.get_description() or "", icon_name(app))
            for app in Gio.AppInfo.get_all() if app.get_id() and app.should_show()]


def find_application(app_id):
    try:
        return Gio.DesktopAppInfo.new(app_id)
    except TypeError:
        raise ValueError("This application is no longer installed; reopen to refresh") from None


def default_text_editor():
    """Return the application the desktop opens text files with."""
    app = Gio.AppInfo.get_default_for_type("text/plain", False)
    if app is None:
        raise ValueError("No text editor was found; set VISUAL or EDITOR to yours")
    return app


def has_own_window(program):
    """Tell whether an installed application runs this program outside a terminal."""
    name = os.path.basename(program)
    found = [app for app in Gio.AppInfo.get_all() if os.path.basename(app.get_executable() or "") == name]
    return bool(found) and not any(app.get_boolean("Terminal") for app in found)


def launch(app, context, uris=()):
    # Gio's plain launch() hands the caller's standard output and error to the
    # application, which would then write into, and keep open, the helper's pipes.
    return app.launch_uris_as_manager(
        list(uris), context, GLib.SpawnFlags.SEARCH_PATH | GLib.SpawnFlags.STDOUT_TO_DEV_NULL
        | GLib.SpawnFlags.STDERR_TO_DEV_NULL, None, None, None, None)


def host_context():
    """Return a context that starts applications in the environment of the desktop, or None if this is one."""
    host = host_environment()
    if host == dict(os.environ):
        return None
    context = Gio.AppLaunchContext()
    for name in os.environ.keys() - host.keys():
        context.unsetenv(name)
    for name, value in host.items():
        if os.environ.get(name) != value:
            context.setenv(name, value)
    return context


def launch_application(app, context, folder=None):
    """Start the application, with this folder to open if one is given."""
    context = context or host_context()
    uris = [Path(folder).as_uri()] if folder else []
    if not app.get_boolean("Terminal"):
        if app.get_boolean("DBusActivatable") and not app.get_executable():
            # The message bus starts this program, so it cannot inherit the caller's descriptors.
            return app.launch([Gio.File.new_for_uri(uri) for uri in uris], context)
        return launch(app, context, uris)

    terminal = terminal_command()
    entry = "Desktop Entry"
    keyfile = GLib.KeyFile()
    filename = app.get_filename()
    keyfile.load_from_file(filename, GLib.KeyFileFlags.KEEP_TRANSLATIONS)
    command = keyfile.get_string(entry, "Exec")
    # An in-memory desktop entry has no filename for Gio's %k expansion.
    original_file = GLib.shell_quote(filename.replace("%", "%%"))
    command = re.sub(r"%[%k]", lambda match: original_file if match[0] == "%k" else "%%", command)
    prefix = " ".join(GLib.shell_quote(arg.replace("%", "%%")) for arg in terminal)
    # Gio's terminal fallback ignores TERMINAL and has its own order of terminals.
    # Keep Gio's Exec field-code parsing and Path handling, but select the terminal ourselves.
    keyfile.set_string(entry, "Exec", f"{prefix} {command}")
    keyfile.set_boolean(entry, "Terminal", False)
    if folder:
        keyfile.set_string(entry, "Path", folder)
    keyfile.set_boolean(entry, "DBusActivatable", False)
    return launch(Gio.DesktopAppInfo.new_from_keyfile(keyfile), context, uris)
