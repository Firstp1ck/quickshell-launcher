"""Every file location of the launcher, resolved from the environment when asked."""

from dataclasses import dataclass
import os
from pathlib import Path


@dataclass(frozen=True)
class Paths:
    home: Path
    # Cache
    cache: Path
    rate_cache: Path
    file_index: Path
    file_index_roots: Path
    file_index_lock: Path
    repo_cache: Path
    # State
    state: Path
    submenu_usage: Path
    path_history: Path
    history_lock: Path
    import_marker: Path
    import_lock: Path
    # Configuration, in order of preference
    search_roots: Path
    wofi_search_roots: Path
    # Read-only sources owned by other programs
    clipboard_db: Path
    desktop_recents: Path
    # The Wofi launcher's directories, read only by the import
    wofi_cache: Path
    wofi_state: Path
    # Desktop scripts started by quick actions
    screenshot_script: Path
    waybar_script: Path
    power_script: Path

    def shared_with_wofi(self, directory):
        """Tell whether a directory is, contains or lies inside one of the Wofi launcher's, links resolved."""
        directory = directory.resolve()
        return any(directory.is_relative_to(other) or other.is_relative_to(directory)
                   for other in (self.wofi_cache.resolve(), self.wofi_state.resolve()))

    def require_own_directory(self, directory):
        """Raise OSError instead of letting a write reach the Wofi launcher's files."""
        if self.shared_with_wofi(directory):
            raise OSError(f"{directory} is shared with the Wofi launcher; nothing was written")


def _base_directory(variable, default):
    # The XDG specification declares empty and relative values invalid.
    value = Path(os.environ.get(variable, ""))
    return value if value.is_absolute() else default


def resolve_paths():
    """Return the locations for the current HOME and XDG_* variables."""
    home = Path.home()
    config = _base_directory("XDG_CONFIG_HOME", home / ".config")
    cache_home = _base_directory("XDG_CACHE_HOME", home / ".cache")
    state_home = _base_directory("XDG_STATE_HOME", home / ".local/state")
    data = _base_directory("XDG_DATA_HOME", home / ".local/share")
    cache = cache_home / "quickshell-launcher"
    state = state_home / "quickshell-launcher"
    return Paths(
        home=home,
        cache=cache,
        rate_cache=cache / "exchange-rates.json",
        file_index=cache / "files.index",
        file_index_roots=cache / "files-roots.json",
        file_index_lock=cache / "files.lock",
        repo_cache=cache / "repositories.json",
        state=state,
        submenu_usage=state / "submenu-usage.json",
        path_history=state / "path-history.json",
        history_lock=state / "history.lock",
        import_marker=state / "import.json",
        import_lock=state / "import.lock",
        search_roots=config / "quickshell-launcher/search-roots",
        wofi_search_roots=config / "wofi/search-roots",
        clipboard_db=home / ".clipboard.sqlite",
        desktop_recents=data / "recently-used.xbel",
        wofi_cache=cache_home / "wofi",
        wofi_state=state_home / "wofi",
        screenshot_script=config / "hypr/scripts/screenshot.py",
        waybar_script=config / "hypr/scripts/toggle_waybar.sh",
        power_script=config / "waybar/scripts/power_action.sh",
    )
