"""Generated homes with the amounts of data the user has. The same seed gives the same content."""

from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path
import random
import shutil
import time

from backend.engine import CURRENCIES
from tests.support import PROJECT, clipboard_database, desktop_entry, quick_action_scripts, rate_cache, recent_files, write_text

SEED = 20261224
MENUS = ("files", "web", "conversions", "calculator", "clipboard", "repos", "quick-actions")
ICONS = PROJECT / "tests/nested/fixtures"
WORDS = """account album archive asset audio backup badge basket batch bench binding board bridge budget buffer
cache calendar camera canvas chapter client cluster column compiler config contract cookie course credit cursor
daemon dataset debug delivery design desktop device diagram dialog digest display docker document driver editor
engine entry example export feature filter folder font format frame gallery garden gateway graph guide handler
harbor header helper history holiday icon image import index input invoice journal kernel keyboard label language
layer layout ledger letter library license light linker manual mapping market matrix meeting memory message meter
mirror mobile model module monitor music network notes number object office option orchard order outline output
package page palette parser patch pattern payment photo pixel planner player plugin pocket policy portal poster
preview printer process profile project protocol queue quota radio receipt recipe record region release render
report request research resource review river route sample scale schedule schema screen script search season
section sensor server session setting shader shell signal sketch socket source spectrum sprite stage station
storage stream studio style summary surface switch symbol system table target task template terminal theme thread
ticket timer token toolbar track transfer travel tree update upload utility vector version video viewer virtual
volume wallet weather widget window winter wizard worker workspace""".split()
EXTENSIONS = (".py", ".js", ".ts", ".json", ".md", ".txt", ".png", ".svg", ".h", ".c", ".rs", ".html", ".pdf", ".so", "")


@dataclass(frozen=True)
class Sizes:
    paths: int = 760_000
    applications: int = 176
    clipboard: int = 1_000
    repositories: int = 146
    recent: int = 40


def words(source, least, most, separator="-"):
    return separator.join(source.choices(WORDS, k=source.randint(least, most)))


def generated_paths(count, source):
    """Return directories and files as fd lists them; a new directory lies in a random earlier one."""
    directories = ["/home/robin/"]
    depths = [2]
    paths = []
    while len(paths) < count:
        if len(paths) % 8 == 0:
            parent = source.randrange(len(directories))
            if depths[parent] > 9:
                continue
            path = f"{directories[parent]}{words(source, 1, 2)}/"
            directories.append(path)
            depths.append(depths[parent] + 1)
        else:
            stem = f"{source.getrandbits(128):032x}" if source.random() < 0.15 else words(source, 1, 4, "_")
            path = source.choice(directories) + stem + source.choice(EXTENSIONS)
        paths.append(path)
    return paths


def write_index(path, count):
    """Write a file index as the engine does and return its size in bytes."""
    path.write_bytes(b"".join(each.encode() + b"\0" for each in generated_paths(count, random.Random(SEED))))
    return path.stat().st_size


def clipboard_texts(count, source):
    texts = []
    for number in range(count):
        length = source.choices((1, 8, 60, 4000), weights=(50, 35, 13, 2))[0] * source.randint(3, 12)
        texts.append(f"{number} " + " ".join(source.choices(WORDS, k=length)))
    return texts


class Home:
    """A home directory for one launcher. `index` is a finished file index on the same filesystem."""

    def __init__(self, path, index, sizes, repositories):
        self.path = path
        self.trace = path / "trace.jsonl"
        self.cache = path / ".cache/quickshell-launcher"
        self.state = path / ".local/state/quickshell-launcher"
        self.environment = {
            "XDG_DATA_DIRS": str(path / "system"),
            "LAUNCHER_ACTIONS": f"record:{path / 'intents.jsonl'}",
            "LAUNCHER_TRACE": str(self.trace),
            "LAUNCHER_OFFLINE": "1",
            "LAUNCHER_REPO_ROOT": str(repositories),
        }
        source = random.Random(SEED)
        self._applications(sizes.applications, source)
        documents = path / "documents"
        files = [write_text(documents / f"{number}-{words(source, 1, 3)}.txt", "") for number in range(sizes.recent)]
        write_text(path / ".config/quickshell-launcher/search-roots", f"{documents}\n")
        quick_action_scripts(path / ".config")  # Without them the launcher would not offer what the queries look for.
        for directory in (self.cache, self.state):
            directory.mkdir(parents=True)
        os.link(index, self.cache / "files.index")
        (self.cache / "files-roots.json").write_text(json.dumps([str(documents)]))
        (self.cache / "exchange-rates.json").write_text(json.dumps(rate_cache(CURRENCIES)))
        (self.cache / "repositories.json").write_text(json.dumps(
            {"paths": sorted(str(each) for each in repositories.iterdir())}))
        half = len(files) // 2
        self.history = {str(file): 10**18 + number for number, file in enumerate(files[:half])}
        (self.state / "path-history.json").write_text(json.dumps(self.history))
        recent_files(path / ".local/share/recently-used.xbel",
                     [(file.as_uri(), f"2026-01-02T03:04:{number % 60:02d}Z") for number, file in enumerate(files[half:])])
        clipboard_database(path / ".clipboard.sqlite", clipboard_texts(sizes.clipboard, source))
        self.refresh()

    def _applications(self, count, source):
        system = self.path / "system"
        icons = system / "icons/hicolor/scalable/apps"
        icons.mkdir(parents=True)
        shutil.copy(ICONS / "index.theme", system / "icons/hicolor/index.theme")
        for number in range(count):
            icon = f"bench-{number}"
            shutil.copy(ICONS / "theme-icon.svg", icons / f"{icon}.svg")
            desktop_entry(system, icon, title=words(source, 1, 3, " ").title(),
                          extra=f"Exec=true\nIcon={icon}\nComment={words(source, 3, 8, ' ')}\n")

    def refresh(self):
        """Before each opening: keep the index young, or the helper would replace it, and the menus in order."""
        os.utime(self.cache / "files.index")
        order = {mode: 10**18 - number for number, mode in enumerate(MENUS)}
        order["convert:weight"] = 10**18  # The first category.
        temporary = self.state / "usage.new"
        temporary.write_text(json.dumps(order))
        temporary.replace(self.state / "submenu-usage.json")


class Data:
    """The files all homes of a run share."""

    def __init__(self, directory, repositories, sizes=Sizes()):
        self.directory = directory
        self.repositories = repositories
        self.sizes = sizes
        self.index = directory / "files.index"
        self.index_bytes = write_index(self.index, sizes.paths)
        source = random.Random(SEED + 1)
        for number in range(sizes.repositories):
            (repositories / f"{words(source, 1, 3)}-{number}" / ".git").mkdir(parents=True)

    def home(self, path):
        path.mkdir(parents=True, exist_ok=True)
        return Home(path, self.index, self.sizes, self.repositories)

    def verify_index(self, home):
        """A helper that rebuilt the index would have searched other data than the report says."""
        if not os.path.samefile(self.index, home.cache / "files.index"):
            raise RuntimeError("the file index was replaced during the measurement")

    def description(self):
        return {**asdict(self.sizes), "index_bytes": self.index_bytes}
