# Ported from the engine of the author's earlier Wofi launcher. Names, catalogs, expressions and messages
# still follow that file, which is why some of them read differently from the rest of the backend.
"""Search, conversion, clipboard, repository, and desktop-action helpers."""

import ast
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from difflib import get_close_matches
import fcntl
import hashlib
from itertools import islice
import json
import math
import os
from pathlib import Path
import re
import secrets
import selectors
import shutil
import socket
import sqlite3
import stat
import subprocess
import sys
import tempfile
import time
import threading
from urllib.error import URLError
from urllib.parse import unquote_to_bytes, urlsplit
from urllib.request import urlopen
import xml.etree.ElementTree as ET

from backend.paths import resolve_paths
from backend.quick_actions import available_quick_actions


RATE_URLS = (
    "https://cdn.jsdelivr.net/npm/@fawazahmed0/currency-api@latest/v1/currencies/eur.json",
    "https://latest.currency-api.pages.dev/v1/currencies/eur.json",
)
ECB_URL = "https://www.ecb.europa.eu/stats/eurofxref/eurofxref-daily.xml"
REPO_EXCLUDES = (".cache", ".claude", ".cargo", ".local", ".codex", ".pub-cache", ".fzf",
                 "proc", "sys", "dev", "run", "tmp", "System_BackUp")
CURRENCY_NAMES = {
    "CHF": "Swiss franc", "EUR": "Euro", "USD": "US dollar", "GBP": "British pound",
    "JPY": "Japanese yen", "CAD": "Canadian dollar", "AUD": "Australian dollar",
    "CNY": "Chinese yuan", "INR": "Indian rupee", "KRW": "South Korean won",
    "AED": "UAE dirham", "SAR": "Saudi riyal", "TWD": "Taiwan dollar",
    "VND": "Vietnamese dong", "RUB": "Russian ruble", "UAH": "Ukrainian hryvnia",
    "PKR": "Pakistani rupee", "BDT": "Bangladeshi taka", "NGN": "Nigerian naira",
    "EGP": "Egyptian pound", "ARS": "Argentine peso", "CLP": "Chilean peso",
    "COP": "Colombian peso", "PEN": "Peruvian sol", "QAR": "Qatari riyal",
    "KWD": "Kuwaiti dinar", "BHD": "Bahraini dinar", "OMR": "Omani rial",
    "MAD": "Moroccan dirham", "KZT": "Kazakhstani tenge", "NZD": "New Zealand dollar",
    "HKD": "Hong Kong dollar", "SGD": "Singapore dollar", "THB": "Thai baht",
    "MYR": "Malaysian ringgit", "IDR": "Indonesian rupiah", "PHP": "Philippine peso",
    "BRL": "Brazilian real", "MXN": "Mexican peso", "ZAR": "South African rand",
    "SEK": "Swedish krona", "NOK": "Norwegian krone", "DKK": "Danish krone",
    "PLN": "Polish zloty", "CZK": "Czech koruna", "HUF": "Hungarian forint",
    "RON": "Romanian leu", "TRY": "Turkish lira", "ISK": "Icelandic krona",
    "ILS": "Israeli shekel", "LKR": "Sri Lankan rupee", "NPR": "Nepalese rupee",
    "DZD": "Algerian dinar", "TND": "Tunisian dinar", "KES": "Kenyan shilling",
    "GHS": "Ghanaian cedi", "TZS": "Tanzanian shilling", "UGX": "Ugandan shilling",
    "AFN": "Afghan Afghani",
    "ALL": "Albanian Lek",
    "AMD": "Armenian Dram",
    "AOA": "Angolan Kwanza",
    "AWG": "Aruban Florin",
    "AZN": "Azerbaijani Manat",
    "BAM": "Bosnia-Herzegovina Convertible Mark",
    "BBD": "Barbadian Dollar",
    "BGN": "Bulgarian Lev",
    "BIF": "Burundian Franc",
    "BMD": "Bermudan Dollar",
    "BND": "Brunei Dollar",
    "BOB": "Bolivian Boliviano",
    "BSD": "Bahamian Dollar",
    "BTN": "Bhutanese Ngultrum",
    "BWP": "Botswanan Pula",
    "BYN": "Belarusian Ruble",
    "BZD": "Belize Dollar",
    "CDF": "Congolese Franc",
    "CRC": "Costa Rican Colón",
    "CUP": "Cuban Peso",
    "CVE": "Cape Verdean Escudo",
    "DJF": "Djiboutian Franc",
    "DOP": "Dominican Peso",
    "ERN": "Eritrean Nakfa",
    "ETB": "Ethiopian Birr",
    "FJD": "Fijian Dollar",
    "FKP": "Falkland Islands Pound",
    "GEL": "Georgian Lari",
    "GIP": "Gibraltar Pound",
    "GMD": "Gambian Dalasi",
    "GNF": "Guinean Franc",
    "GTQ": "Guatemalan Quetzal",
    "GYD": "Guyanaese Dollar",
    "HNL": "Honduran Lempira",
    "HTG": "Haitian Gourde",
    "IQD": "Iraqi Dinar",
    "IRR": "Iranian Rial",
    "JMD": "Jamaican Dollar",
    "JOD": "Jordanian Dinar",
    "KGS": "Kyrgystani Som",
    "KHR": "Cambodian Riel",
    "KMF": "Comorian Franc",
    "KPW": "North Korean Won",
    "KYD": "Cayman Islands Dollar",
    "LAK": "Laotian Kip",
    "LBP": "Lebanese Pound",
    "LRD": "Liberian Dollar",
    "LSL": "Lesotho Loti",
    "LYD": "Libyan Dinar",
    "MDL": "Moldovan Leu",
    "MGA": "Malagasy Ariary",
    "MKD": "Macedonian Denar",
    "MMK": "Myanmar Kyat",
    "MNT": "Mongolian Tugrik",
    "MOP": "Macanese Pataca",
    "MRU": "Mauritanian Ouguiya",
    "MUR": "Mauritian Rupee",
    "MVR": "Maldivian Rufiyaa",
    "MWK": "Malawian Kwacha",
    "MZN": "Mozambican Metical",
    "NAD": "Namibian Dollar",
    "NIO": "Nicaraguan Córdoba",
    "PAB": "Panamanian Balboa",
    "PGK": "Papua New Guinean Kina",
    "PYG": "Paraguayan Guarani",
    "RSD": "Serbian Dinar",
    "RWF": "Rwandan Franc",
    "SBD": "Solomon Islands Dollar",
    "SCR": "Seychellois Rupee",
    "SDG": "Sudanese Pound",
    "SHP": "St. Helena Pound",
    "SLE": "Sierra Leonean Leone",
    "SOS": "Somali Shilling",
    "SRD": "Surinamese Dollar",
    "SSP": "South Sudanese Pound",
    "STN": "São Tomé & Príncipe Dobra",
    "SYP": "Syrian Pound",
    "SZL": "Swazi Lilangeni",
    "TJS": "Tajikistani Somoni",
    "TMT": "Turkmenistani Manat",
    "TOP": "Tongan Paʻanga",
    "TTD": "Trinidad & Tobago Dollar",
    "UYU": "Uruguayan Peso",
    "UZS": "Uzbekistani Som",
    "VES": "Venezuelan Bolívar",
    "VUV": "Vanuatu Vatu",
    "WST": "Samoan Tala",
    "XAF": "Central African CFA Franc",
    "XCD": "East Caribbean Dollar",
    "XCG": "Caribbean guilder",
    "XOF": "West African CFA Franc",
    "XPF": "CFP Franc",
    "YER": "Yemeni Rial",
    "ZMW": "Zambian Kwacha",
    "ZWG": "Zimbabwean Gold",
}
CURRENCIES = set(CURRENCY_NAMES)
POPULAR = ("CHF", "EUR", "USD", "GBP", "JPY", "CAD", "AUD", "CNY", "INR",
           "AED", "SAR", "TWD", "KRW", "VND", "RUB", "SGD")
FUNCTIONS = set("sqrt cbrt abs sin cos tan asin acos atan ln log log10 exp floor ceil round factorial".split())
NUMBER = r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?"
CONVERSION = re.compile(rf"^\s*({NUMBER})\s*([A-Za-zµμ°][A-Za-z0-9µμ°/*^ .-]*?)\s+(?:to|in|->)\s+([A-Za-zµμ°][A-Za-z0-9µμ°/*^ .-]*?)\s*$", re.IGNORECASE)


@dataclass(frozen=True)
class DataSources:
    """Where rates and repositories come from; tests replace these through the environment (docs/protocol.md)."""
    offline: bool
    rate_urls: tuple
    ecb_url: str
    repo_root: str


def data_sources():
    return DataSources(offline=os.environ.get("LAUNCHER_OFFLINE") == "1",
                        rate_urls=tuple(os.environ.get("LAUNCHER_RATE_URLS", "").split()) or RATE_URLS,
                        ecb_url=os.environ.get("LAUNCHER_ECB_URL") or ECB_URL,
                        repo_root=os.environ.get("LAUNCHER_REPO_ROOT") or "/")


def stop_process(process):
    """End a child for certain and release its pipes, so a long-lived caller keeps neither."""
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=1)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
    for pipe in (process.stdin, process.stdout, process.stderr):
        if pipe is not None:
            try:
                pipe.close()
            except BrokenPipeError:
                pass


def run_process(args, *, timeout, cancelled=None, input=None, **options):
    """subprocess.run with a deadline that also ends the child, returning None, on cancellation."""
    process = subprocess.Popen(args, stdin=subprocess.DEVNULL if input is None else subprocess.PIPE, **options)
    try:
        deadline = time.monotonic() + timeout
        while cancelled is None or not cancelled.is_set():
            try:
                stdout, stderr = process.communicate(input, timeout=0.05)
                return subprocess.CompletedProcess(args, process.returncode, stdout, stderr)
            except subprocess.TimeoutExpired:
                # The first call took the input and goes on writing it; a second hand-over is an error.
                input = None
                if time.monotonic() >= deadline:
                    raise subprocess.TimeoutExpired(args, timeout) from None
        return None
    finally:
        stop_process(process)


_QALC_SENTINEL_IN = "712345678901 + 1"
_QALC_SENTINEL_OUT = "712345678901 + 1 = 712345678902"


def _qalc_args(*, nounits=False):
    args = ["qalc", "--defaults", "--nocurrencies", "--nodatasets",
            "--color=never", "--time", "1500"]
    if nounits:
        args.append("--nounits")
    for setting in ("precision 12", "approximation approximate",
                    "update exchange rates 0", "save config no",
                    "save definitions no"):
        args += ["--set", setting]
    return args


def _parse_qalc_lines(lines, byte_length):
    if (not lines or byte_length > 4096
            or any(re.match(r"(?:warning|error):", line, re.IGNORECASE) for line in lines)):
        raise ValueError("Could not calculate this expression; check the syntax and units")
    parts = re.split(r"\s[=≈]\s", lines[-1])
    if len(parts) < 2:
        raise ValueError("No calculation result returned")
    return parts[-1]


def qalc(expression, cancelled=None, *, nounits=False):
    if not shutil.which("qalc"):
        raise ValueError("Math and unit conversions require qalc (Qalculate)")
    # Isolate settings/history and user definitions from the desktop calculator.
    with tempfile.TemporaryDirectory(prefix="wofi-qalc-") as config:
        env = {**os.environ, "LC_ALL": "C.UTF-8", "HOME": config,
               "XDG_CONFIG_HOME": config, "XDG_DATA_HOME": config,
               "XDG_CACHE_HOME": config}
        response = run_process([*_qalc_args(nounits=nounits), "--", expression], timeout=3, cancelled=cancelled,
                               text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
    if response is None:
        raise ValueError("Calculation cancelled")
    lines = response.stdout.strip().splitlines()
    if response.returncode or response.stderr.strip():
        raise ValueError("Could not calculate this expression; check the syntax and units")
    return _parse_qalc_lines(lines, len(response.stdout))


def qalc_batch(expressions, cancelled=None):
    """Evaluate several expressions in one qalc process; return per-expression (value, error) pairs."""
    if not expressions:
        return []
    if cancelled is not None and cancelled.is_set():
        raise ValueError("Calculation cancelled")
    if len(expressions) == 1:
        try:
            return [(qalc(expressions[0], cancelled), None)]
        except ValueError as error:
            return [(None, error)]
    if not shutil.which("qalc"):
        raise ValueError("Math and unit conversions require qalc (Qalculate)")
    with tempfile.TemporaryDirectory(prefix="wofi-qalc-") as config:
        env = {**os.environ, "LC_ALL": "C.UTF-8", "HOME": config,
               "XDG_CONFIG_HOME": config, "XDG_DATA_HOME": config,
               "XDG_CACHE_HOME": config}
        # Over its input, so that nothing the user typed is written to a file.
        batch = "".join(f"{expression}\n{_QALC_SENTINEL_IN}\n" for expression in expressions)
        response = run_process([*_qalc_args(), "-f", "-"], timeout=3, cancelled=cancelled, input=batch,
                               text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
    if response is None:
        raise ValueError("Calculation cancelled")
    if response.returncode or response.stderr.strip():
        error = ValueError("Could not calculate this expression; check the syntax and units")
        return [(None, error) for _ in expressions]
    blocks, current, current_size = [], [], 0
    for line in response.stdout.splitlines():
        if line == _QALC_SENTINEL_OUT:
            blocks.append((current, current_size))
            current, current_size = [], 0
        elif line.strip():
            current.append(line)
            current_size += len(line) + 1
    if len(blocks) != len(expressions):
        error = ValueError("Could not calculate this expression; check the syntax and units")
        return [(None, error) for _ in expressions]
    results = []
    for lines, size in blocks:
        try:
            results.append((_parse_qalc_lines(lines, size), None))
        except ValueError as error:
            results.append((None, error))
    return results


def arithmetic(expression, cancelled=None):
    if len(expression) > 256:
        raise ValueError("Calculation is too long")
    # Validate the expression, then let Qalculate compute it. Never use eval or
    # pass expressions to a shell. Only arithmetic and named math functions pass.
    validation = expression.replace("^", "**").replace("π", "pi")
    validation = re.sub(r"(?<=[\d)])%(?=\s*(?:$|[+*/)-]))", "/100", validation)
    try:
        tree = ast.parse(validation, mode="eval")
    except SyntaxError as error:
        raise ValueError("Invalid arithmetic expression") from error
    nodes = list(ast.walk(tree))
    allowed = (ast.Expression, ast.BinOp, ast.UnaryOp, ast.Constant, ast.Name,
               ast.Load, ast.Call, ast.Add, ast.Sub, ast.Mult, ast.Div,
               ast.FloorDiv, ast.Mod, ast.Pow, ast.UAdd, ast.USub)
    if len(nodes) > 100 or any(not isinstance(node, allowed) for node in nodes):
        raise ValueError("Unsupported arithmetic expression")
    for node in nodes:
        if isinstance(node, ast.Constant) and (type(node.value) not in (int, float)
                                              or not abs(node.value) < 1e100):
            raise ValueError("Only finite numbers below 1e100 are supported")
        if isinstance(node, ast.Name) and node.id not in FUNCTIONS | {"pi", "e", "tau"}:
            raise ValueError(f"Unknown math function or constant: {node.id}")
        if isinstance(node, ast.Call) and (not isinstance(node.func, ast.Name)
                                          or node.func.id not in FUNCTIONS or node.keywords):
            raise ValueError("Unsupported math function")
    # AST validation admits only arithmetic and named math functions, never units.
    return qalc(re.sub(r"\btau\b", "(2*pi)", expression), cancelled, nounits=True)


_CURRENCY_CODE = re.compile(r"[A-Z]{3}")


def validate_rates(data):
    """Return the rates of a cache as numbers, or raise; which currencies it holds besides EUR does not matter."""
    if not isinstance(data, dict) or not isinstance(data.get("rates"), dict):
        raise ValueError("Invalid exchange-rate data")
    if date.fromisoformat(data["date"]) > date.today():
        raise ValueError("Exchange-rate date is in the future")
    rates = {code: Decimal(value) for code, value in data["rates"].items()}
    if rates.get("EUR") != 1:
        raise ValueError("Incomplete exchange-rate data")
    if any(not _CURRENCY_CODE.fullmatch(code) or not value.is_finite() or value <= 0
           for code, value in rates.items()):
        raise ValueError("Invalid exchange-rate data")
    return rates


def validate_download(data):
    """Refuse an answer that is cut short, before it replaces a good cache."""
    if "CHF" not in validate_rates(data):
        raise ValueError("Incomplete exchange-rate data")


def read_rate_cache():
    try:
        data = json.loads(resolve_paths().rate_cache.read_text())
        validate_rates(data)
        return data
    except (OSError, ValueError, KeyError, TypeError, InvalidOperation):
        return None


def write_json(path, data):
    resolve_paths().require_own_directory(path.parent)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as output:
        temporary = Path(output.name)
        try:
            json.dump(data, output)
        except Exception:
            temporary.unlink(missing_ok=True)
            raise
    try:
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def open_url(url):
    if data_sources().offline:
        raise URLError("LAUNCHER_OFFLINE is set")
    return urlopen(url, timeout=5)


def download_time(data):
    """Return when a rate cache was downloaded, or None when it holds no usable number."""
    value = data.get("fetched_at")
    if type(value) not in (int, float):
        return None
    try:
        value = float(value)
    except OverflowError:
        return None
    return value if math.isfinite(value) else None


def exchange_rates(*, force=False):
    sources = data_sources()
    cached = read_rate_cache()
    fetched_at = download_time(cached) if cached else None
    if (cached and CURRENCIES.issubset(cached["rates"]) and not force
            and fetched_at is not None and 0 <= time.time() - fetched_at < 3600):
        return cached, "cached"
    data = None
    for url in sources.rate_urls:
        try:
            with open_url(url) as response:
                raw = json.loads(response.read(65536), parse_float=str)
            data = {"date": raw["date"], "fetched_at": time.time(), "source": "Currency API",
                    "rates": {code.upper(): str(value) for code, value in raw["eur"].items()
                              if code.upper() in CURRENCIES}}
            validate_download(data)
            break
        except (OSError, ValueError, KeyError, TypeError, InvalidOperation):
            data = None
    if data is None and cached:
        return cached, "offline cache"
    if data is None:
        try:
            with open_url(sources.ecb_url) as response:
                document = ET.fromstring(response.read(65536))
            observation = next(cube for cube in document.iter() if "time" in cube.attrib)
            data = {"date": observation.attrib["time"], "fetched_at": time.time(), "source": "ECB",
                    "rates": {"EUR": "1", **{cube.attrib["currency"]: cube.attrib["rate"]
                               for cube in observation if "currency" in cube.attrib}}}
            validate_download(data)
        except (OSError, ValueError, KeyError, TypeError, StopIteration, ET.ParseError, InvalidOperation) as error:
            raise ValueError("Exchange rates unavailable; connect to the internet to refresh") from error
    write_json(resolve_paths().rate_cache, data)
    return data, ""


def currency_conversion(amount, base, quote, *, data=None, cache_status="", validated=None):
    value = Decimal(amount)
    if not value.is_finite() or abs(value) >= Decimal("1e20"):
        raise ValueError("Currency amount must be finite and below 1e20")
    if base == quote:
        return f"{value:.2f} {quote}", "Currency conversion (same currency)"
    if data is None:
        raise ValueError("Exchange rates are loading; try again in a moment")
    rates = validated if validated is not None else validate_rates(data)
    if base not in rates or quote not in rates:
        raise ValueError(f"No cached rate for {base} to {quote}")
    converted = value * rates[quote] / rates[base]
    detail = f"{amount} {base} → {quote} | {data.get('source', 'ECB')} {data['date']}"
    if cache_status:
        detail += f" | {cache_status}"
    return f"{converted:.2f} {quote}", detail


def calculation(query, *, explicit=False, rates=None, cache_status="", cancelled=None):
    expression = query.strip()
    conversion = CONVERSION.fullmatch(expression)
    if conversion:
        amount, source, target = conversion.groups()
        base, quote = source.upper(), target.upper()
        if base in CURRENCIES or quote in CURRENCIES:
            if base not in CURRENCIES or quote not in CURRENCIES:
                # A partly typed target (e.g. "10 CHF to E") is a request for
                # suggestions, not an invalid currency conversion.
                if ((base in CURRENCIES or any(code.startswith(base) for code in CURRENCIES))
                        and (quote in CURRENCIES or any(code.startswith(quote) for code in CURRENCIES))):
                    return None
            result, detail = currency_conversion(amount, base, quote, data=rates, cache_status=cache_status)
        else:
            aliases = {"degc": "°C", "degf": "°F", "celsius": "°C", "fahrenheit": "°F"}
            source = aliases.get(source.lower(), source)
            target = aliases.get(target.lower(), target)
            (ratio, ratio_error), (result, result_error) = qalc_batch(
                [f"(1 {source}) / (1 {target})", f"{amount} {source} to -{target}"], cancelled)
            if ratio_error is not None:
                raise ratio_error
            if not re.fullmatch(NUMBER, ratio):
                raise ValueError("Unknown or incompatible conversion units")
            if result_error is not None:
                raise result_error
            detail = f"{query} | Unit conversion"
        return result, detail
    math_like = (re.fullmatch(r"[\d\s.eEπ+*/^%(),-]+", expression)
                 or re.match(r"(?:" + "|".join(FUNCTIONS) + r")\s*\(", expression)
                 or re.match(r"(?:pi|tau|e|π)(?:\s*[+*/^%-]|$)", expression))
    if explicit or math_like:
        return arithmetic(expression, cancelled), "Calculation"
    return None


def search_roots():
    paths = resolve_paths()
    config = next((path for path in (paths.search_roots, paths.wofi_search_roots) if path.exists()), None)
    if config is None:
        return [str(Path.home())]
    roots = []
    for line in config.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        root = Path(os.path.expandvars(os.path.expanduser(line)))
        if not root.is_absolute() or not root.is_dir():
            raise ValueError(f"Invalid search root: {line}")
        roots.append(str(root))
    if not roots:
        raise ValueError(f"No directories configured in {config}")
    return roots


def _idle_priority_prefix():
    """Run background file indexing at idle I/O and lowest CPU priority when tools exist."""
    prefix = []
    if ionice := shutil.which("ionice"):
        prefix += [ionice, "-c", "3"]
    if nice := shutil.which("nice"):
        prefix += [nice, "-n", "19"]
    return prefix


def find_fd():
    """Return the path of fd, which Debian and Ubuntu install as fdfind, or None."""
    return shutil.which("fd") or shutil.which("fdfind")


def open_lock(path):
    resolve_paths().require_own_directory(path.parent)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    # A link could lead to a file of the Wofi launcher, whatever the directory is.
    descriptor = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    if not stat.S_ISREG(os.fstat(descriptor).st_mode):
        os.close(descriptor)
        raise OSError(f"{path} is not a regular file")
    return os.fdopen(descriptor, "r+")


def refresh_file_index(cancelled=None):
    """Rebuild the index; False when another process is doing it, None when cancelled."""
    paths = resolve_paths()
    with open_lock(paths.file_index_lock) as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
        fd = find_fd()
        if not fd:
            raise ValueError("File indexing requires fd or fdfind")
        roots = search_roots()
        args = [*_idle_priority_prefix(), fd, "--hidden", "--no-ignore", "--absolute-path",
                "--color", "never", "--print0", "--type", "f", "--type", "d", "--type", "l",
                "--exclude", ".git", "--exclude", ".cache", "--exclude", "node_modules",
                "--exclude", ".venv", "--exclude", "Trash",
                # The copies that packaging/install.py makes. Their random names would match by chance.
                "--exclude", "**/quickshell-launcher/app-????????", "--exclude", "**/quickshell-launcher/gone-????????",
                "--", ".", *roots]
        with tempfile.NamedTemporaryFile(dir=paths.cache, delete=False) as output:
            temporary = Path(output.name)
            try:
                response = run_process(args, timeout=180, cancelled=cancelled, stdout=output, stderr=subprocess.PIPE)
                if response is None:
                    return None
                response.check_returncode()
                output.flush()
                temporary.replace(paths.file_index)
                write_json(paths.file_index_roots, roots)
            finally:
                temporary.unlink(missing_ok=True)
    return True


def index_is_current():
    paths = resolve_paths()
    try:
        return paths.file_index.exists() and json.loads(paths.file_index_roots.read_text()) == search_roots()
    except (OSError, ValueError):
        return False


def index_needs_refresh():
    if not index_is_current():
        return True
    try:
        age = time.time() - resolve_paths().file_index.stat().st_mtime
    except OSError:
        return True  # Removed since the check above.
    return not 0 <= age <= 300


# Older versions print whole lines in filter mode, whatever --accept-nth says, so no row would match.
FZF_NEEDED = (0, 68)
FZF_ENVIRONMENT = {"FZF_DEFAULT_OPTS": "", "FZF_DEFAULT_OPTS_FILE": ""}
_FZF_VERSION = re.compile(rb"(\d+)\.(\d+)\S*")
_fzf_versions = {}  # The match of _FZF_VERSION for each (path, identity of the file).


def fzf_is_usable(cancelled=None):
    """Raise ValueError unless a new enough fzf is on PATH; False only when cancelled.

    Its version is read once per executable. After that only the file is looked at, so that a long-lived caller
    notices an update without starting a process for every query.
    """
    executable = shutil.which("fzf")
    if not executable:
        raise ValueError("Fuzzy suggestions require fzf")
    needed = "Fuzzy suggestions require fzf {}.{}.0 or newer".format(*FZF_NEEDED)
    try:
        status = os.stat(executable)
        key = executable, status.st_dev, status.st_ino, status.st_mtime_ns, status.st_size
        version = _fzf_versions.get(key)
        if version is None:
            answer = run_process([executable, "--version"], timeout=2, cancelled=cancelled, stdout=subprocess.PIPE,
                                 stderr=subprocess.DEVNULL, env={**os.environ, **FZF_ENVIRONMENT})
            if answer is None:
                return False
            version = _FZF_VERSION.match(answer.stdout)
    except (OSError, subprocess.SubprocessError):
        version = None
    if version is None:
        # Not remembered: the computer may only have been too busy to answer in time.
        raise ValueError(f"{needed}; the version of {executable} could not be read")
    _fzf_versions[key] = version
    if tuple(map(int, version.groups())) < FZF_NEEDED:
        raise ValueError(f"{needed}; found {version[0].decode(errors='replace')}")
    return True


def fuzzy_matches(query, *, path=None, values=None, payload=None, limit=20, cancelled=None, accept_nth=None):
    """Use fzf's actual ranking; stop obsolete searches and bound output/memory."""
    cancelled = cancelled or threading.Event()
    if not fzf_is_usable(cancelled):
        return []
    args = ["fzf", "--read0", "--print0", "--no-color", "--filter", query]
    if path is not None:
        args += ["--scheme=path"]
    else:
        args += ["--delimiter=\\t", "--nth=1"]
        if accept_nth is not None:
            args += [f"--accept-nth={accept_nth}"]
    env = {**os.environ, **FZF_ENVIRONMENT}
    input_file = path.open("rb") if path is not None else subprocess.PIPE
    try:
        process = subprocess.Popen(args, stdin=input_file, stdout=subprocess.PIPE,
                                   stderr=subprocess.DEVNULL, env=env)
    finally:
        if path is not None:
            input_file.close()
    try:
        output_limit = 262144
        buffer = bytearray()
        nulls = 0
        deadline = time.monotonic() + 3
        with selectors.DefaultSelector() as selector:
            selector.register(process.stdout, selectors.EVENT_READ)
            if payload is None and values is not None:
                payload = b"\0".join(os.fsencode(value) for value in values) + b"\0"
            if payload is not None:
                output_limit = max(output_limit, len(payload))
                unsent = memoryview(payload)
                # A blocking write to a full pipe would ignore the cancellation and the deadline.
                os.set_blocking(process.stdin.fileno(), False)
                selector.register(process.stdin, selectors.EVENT_WRITE)
            while time.monotonic() < deadline and not cancelled.is_set():
                ready = {key.fileobj for key, _ in selector.select(0.04)}
                if process.stdin in ready:
                    try:
                        unsent = unsent[os.write(process.stdin.fileno(), unsent):]
                    except BlockingIOError:
                        pass  # The pipe has no room after all; the selector tells when it does.
                    except BrokenPipeError:
                        unsent = b""  # fzf ended early; its output tells what it found.
                    if not unsent:
                        selector.unregister(process.stdin)
                        process.stdin.close()
                if process.stdout not in ready:
                    continue
                chunk = os.read(process.stdout.fileno(), 65536)
                if not chunk:
                    break
                buffer.extend(chunk)
                nulls += chunk.count(0)
                if nulls >= limit or len(buffer) >= output_limit:
                    break
        complete = bytes(buffer).rsplit(b"\0", 1)[0] if b"\0" in buffer else b""
        return [os.fsdecode(item) for item in complete.split(b"\0")[:limit] if item]
    finally:
        stop_process(process)


def index_contains(path, cancelled=None):
    """Tell whether the index has an entry of exactly this path."""
    entry = b"\0" + os.fsencode(path) + b"\0"
    with resolve_paths().file_index.open("rb") as index:
        rest = b"\0"
        # In blocks, because a search through the whole index at once would hold up the other threads.
        while (block := index.read(1024 * 1024)) and not (cancelled and cancelled.is_set()):
            block = rest + block
            if entry in block:
                return True
            rest = block[1 - len(entry):]
    return False


def file_results(query, cancelled=None, existing=False):
    """Return the best matches of the index; with `existing`, only those that are still on the disk.

    An indexed path that equals the query comes first.
    """
    if not query.strip() or not index_is_current():
        return []
    # A deleted directory can leave many matches in a row, and live ones must still be found behind them.
    paths = fuzzy_matches(query.strip(), path=resolve_paths().file_index, limit=1000 if existing else 20, cancelled=cancelled)
    # fzf reads spaces and some characters of a completed path as its syntax. It can rank the path behind
    # others or not find it at all, and Enter after Tab would open another one.
    if absolute_path_string(query) and (query in paths or index_contains(query, cancelled)):
        paths = [query, *(path for path in paths if path != query)]
    return list(islice((path for path in paths if not existing or os.path.exists(path)), 20))


UNIT_TARGETS = {
    "km": ("m", "mi", "ft"), "m": ("cm", "km", "ft"), "cm": ("m", "in"),
    "mm": ("cm", "in"), "mi": ("km", "m"), "ft": ("m", "cm"),
    "kg": ("lb", "g"), "g": ("kg", "oz"), "lb": ("kg", "g"), "oz": ("g", "kg"),
    "h": ("min", "s"), "min": ("s", "h"), "s": ("min", "h"),
    "l": ("ml", "gal"), "ml": ("l",), "degc": ("degF", "K"),
    "degf": ("degC", "K"), "°c": ("°F", "K"), "°f": ("°C", "K"),
    "mb": ("GB", "MiB"), "gb": ("MB", "GiB"), "mib": ("MB", "GiB"),
}
PARTIAL_CONVERSION = re.compile(rf"^({NUMBER})\s+([A-Za-zµμ°]*)(?:\s+(?:to|in|->)\s*([A-Za-zµμ°]*))?$", re.IGNORECASE)


@dataclass(frozen=True)
class Suggestion:
    kind: str
    title: str
    detail: str = ""
    value: str = ""
    completion: str = ""
    icon: str = ""


CONVERSION_CATEGORIES = {
    "currency": ("Currency", tuple((code, CURRENCY_NAMES[code]) for code in
                                  (*POPULAR, *sorted(CURRENCIES - set(POPULAR))))),
    "weight": ("Weight", (("kg", "Kilogram"), ("g", "Gram"), ("mg", "Milligram"),
                          ("t", "Metric tonne"), ("lb", "Pound"), ("oz", "Ounce"),
                          ("stone", "Stone"), ("carat", "Carat"), ("ug", "Microgram"))),
    "length": ("Length", (("m", "Metre"), ("km", "Kilometre"), ("cm", "Centimetre"),
                          ("mm", "Millimetre"), ("um", "Micrometre"), ("nm", "Nanometre"),
                          ("mi", "Mile"), ("yd", "Yard"), ("ft", "Foot"), ("in", "Inch"),
                          ("nmi", "Nautical mile"))),
    "temperature": ("Temperature", (("degC", "Celsius"), ("degF", "Fahrenheit"), ("K", "Kelvin"))),
    "volume": ("Volume", (("L", "Litre"), ("mL", "Millilitre"), ("cL", "Centilitre"),
                          ("m^3", "Cubic metre"), ("cm^3", "Cubic centimetre"),
                          ("gal", "US gallon"), ("qt", "US quart"), ("pt", "US pint"),
                          ("floz", "US fluid ounce"), ("tsp", "US teaspoon"), ("tbsp", "US tablespoon"))),
    "time": ("Time", (("s", "Second"), ("ms", "Millisecond"), ("us", "Microsecond"),
                      ("min", "Minute"), ("h", "Hour"), ("day", "Day"), ("week", "Week"))),
    "area": ("Area", (("m^2", "Square metre"), ("km^2", "Square kilometre"),
                      ("cm^2", "Square centimetre"), ("mm^2", "Square millimetre"),
                      ("ha", "Hectare"), ("acre", "Acre"), ("ft^2", "Square foot"),
                      ("yd^2", "Square yard"), ("mi^2", "Square mile"))),
    "speed": ("Speed", (("m/s", "Metres per second"), ("km/h", "Kilometres per hour"),
                        ("mi/h", "Miles per hour"), ("ft/s", "Feet per second"), ("knot", "Knot"))),
    "data": ("Data size", (("bit", "Bit"), ("B", "Byte"), ("kB", "Kilobyte"),
                          ("MB", "Megabyte"), ("GB", "Gigabyte"), ("TB", "Terabyte"),
                          ("KiB", "Kibibyte"), ("MiB", "Mebibyte"), ("GiB", "Gibibyte"), ("TiB", "Tebibyte"))),
}
UNIT_ALIASES = {"lbs": "lb", "pounds": "lb", "feet": "ft", "inches": "in",
                "miles": "mi", "meters": "m", "meter": "m", "kilometers": "km",
                "liters": "L", "liter": "L", "litres": "L", "celsius": "degC",
                "fahrenheit": "degF", "°c": "degC", "°f": "degF", "mph": "mi/h",
                "kph": "km/h", "tonne": "t", "tonnes": "t", "µg": "ug", "µm": "um"}
CONVERSION_SYMBOLS = {"degC": "°C", "degF": "°F", "qt": "liq_qt", "pt": "liq_pt",
                      "tsp": "US_teaspoon", "tbsp": "US_tablespoon"}


def conversion_categories(query="", cancelled=None):
    rows = [Suggestion("submenu", title, ", ".join(code for code, _ in units[:6]) + (" …" if len(units) > 6 else ""),
                       value=f"convert:{key}") for key, (title, units) in CONVERSION_CATEGORIES.items()]
    return filter_suggestions(recent_submenus(rows), query, cancelled)


def filter_suggestions(rows, query, cancelled=None, search_texts=None):
    if not query.strip():
        return rows
    keys = [f"{search_texts[index] if search_texts is not None else row.title}\t{index}"
            for index, row in enumerate(rows)]
    # Ask fzf for only the trailing index field so large clipboard texts do not round-trip over stdout.
    return [rows[int(line)] for line in
            fuzzy_matches(query, values=keys, limit=len(keys), cancelled=cancelled, accept_nth="-1")] if keys else []


def timestamp_history(path):
    try:
        data = json.loads(path.read_text())
        return {key: value for key, value in data.items() if isinstance(key, str)
                and type(value) is int and value >= 0}
    except (OSError, ValueError, AttributeError):
        return {}


def submenu_usage():
    return timestamp_history(resolve_paths().submenu_usage)


@contextmanager
def exclusive_lock(path, timeout):
    """Hold an exclusive lock on a file, or raise TimeoutError (an OSError)."""
    with open_lock(path) as lock:
        deadline = time.monotonic() + timeout
        while True:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise TimeoutError(f"{path} is locked by another process") from None
                time.sleep(0.005)
        yield


def record_path_use(path):
    paths = resolve_paths()
    with exclusive_lock(paths.history_lock, 2):
        history = timestamp_history(paths.path_history)
        history[str(Path(path).absolute())] = time.time_ns()
        history = dict(sorted(history.items(), key=lambda item: item[1], reverse=True)[:100])
        write_json(paths.path_history, history)


def path_from_uri(uri):
    """Return the absolute local path of a file: URI, or raise ValueError; Path.from_uri needs Python 3.13."""
    scheme, host, path = urlsplit(uri)[:3]
    if scheme != "file" or host not in ("", "localhost", socket.gethostname()) or not path.startswith("/"):
        raise ValueError(f"Not the URI of a local file: {uri!r}")
    return str(Path(os.fsdecode(unquote_to_bytes(path))))


def recent_paths():
    paths = resolve_paths()
    history = timestamp_history(paths.path_history)
    try:
        document = ET.parse(paths.desktop_recents)
        for bookmark in document.getroot().findall("bookmark"):
            try:
                path = path_from_uri(bookmark.attrib["href"])
                stamp = next(bookmark.attrib[key] for key in ("visited", "modified", "added") if bookmark.attrib.get(key))
                used_at = int(datetime.fromisoformat(stamp).timestamp() * 1_000_000_000)
                history[path] = max(history.get(path, 0), used_at)
            except (KeyError, ValueError, StopIteration, OverflowError):
                continue
    except (OSError, ET.ParseError):
        pass
    # Not Path.exists(), here and for the other paths of the user: before Python 3.14 it raises an error, instead of
    # answering no, for a path inside a directory that cannot be read.
    return [path for path, _ in sorted(history.items(), key=lambda item: item[1], reverse=True)
            if Path(path).is_absolute() and os.path.exists(path)][:100]


def path_suggestion(path):
    directory = os.path.isdir(path)
    return Suggestion("path", ("Directory: " if directory else "File: ") + Path(path.rstrip("/")).name,
                      path, path, path)


def recent_submenus(rows):
    usage = submenu_usage()
    return sorted(rows, key=lambda row: usage.get(row.value, 0), reverse=True)


def record_submenu_use(mode):
    paths = resolve_paths()
    with exclusive_lock(paths.history_lock, 2):
        usage = submenu_usage()
        usage[mode] = time.time_ns()
        if mode.startswith("convert:"):
            usage["conversions"] = usage[mode]
        elif mode.startswith("quick:"):
            usage["quick-actions"] = usage[mode]
        write_json(paths.submenu_usage, usage)


# Exists only in this process, so nobody could test guesses of the text against a digest that got out.
CLIPBOARD_KEY = secrets.token_bytes(32)


def clipboard_digest(contents):
    return hashlib.blake2b(contents, key=CLIPBOARD_KEY, digest_size=32).hexdigest()


def clipboard_connection():
    database = resolve_paths().clipboard_db
    if not database.is_file():
        raise ValueError("Clipboard history is empty; copy some text first")
    return sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True, timeout=0.5)


_NON_SPACE = re.compile(r"\S+")


def _normalize_clipboard_text(text):
    if (text.isascii() and "  " not in text and "\n" not in text and "\t" not in text
            and "\r" not in text and "\v" not in text and "\f" not in text
            and "\x1c" not in text and "\x1d" not in text and "\x1e" not in text and "\x1f" not in text
            and not text.startswith(" ") and not text.endswith(" ")):
        return text.replace("\0", " ") if "\0" in text else text
    return " ".join(text.split()).replace("\0", " ")


def _clipboard_preview(text, limit=180):
    if len(text) <= 512:
        return _normalize_clipboard_text(text)[:limit]
    parts, length = [], 0
    for match in _NON_SPACE.finditer(text):
        word = match.group(0)
        if parts:
            length += 1
        parts.append(word)
        length += len(word)
        if length >= limit:
            break
    return " ".join(parts).replace("\0", " ")[:limit]


def _file_part_signature(path, offset, length):
    try:
        with open(path, "rb") as stream:
            status = os.fstat(stream.fileno())
            if offset:
                stream.seek(offset)
            header = stream.read(length)
        return status.st_dev, status.st_ino, status.st_mtime_ns, status.st_size, header
    except OSError:
        return None


def clipboard_signature():
    """Return a signature that changes on every committed write to the clipboard SQLite database."""
    database = resolve_paths().clipboard_db
    if not database.is_file():
        return None
    resolved = str(database.resolve())
    # SQLite increments the DB header change counter (bytes 24..40) on rollback-journal commits
    # and checkpoints, and updates -wal/-shm headers (salt, mxFrame) on every WAL commit.
    return (resolved,
            _file_part_signature(resolved, 24, 16),
            _file_part_signature(resolved + "-wal", 0, 32),
            _file_part_signature(resolved + "-shm", 0, 96))


def _load_clipboard_entries():
    database = None
    try:
        with clipboard_connection() as database:
            # The existing text tracker can also insert non-UTF-8 image data.
            # Read bytes so one such record cannot hide the entire history.
            entries = database.execute("SELECT MAX(id), CAST(contents AS BLOB) FROM c GROUP BY contents ORDER BY MAX(id) DESC").fetchall()
    finally:
        if database is not None:
            database.close()
    rows, texts = [], []
    for identifier, contents in entries:
        if not contents:
            continue
        try:
            text = contents.decode("utf-8")
        except UnicodeDecodeError:
            continue
        preview = _clipboard_preview(text)
        rows.append(Suggestion("clipboard", preview or "Whitespace", value=f"{identifier} {clipboard_digest(contents)}"))
        texts.append(text)
    return rows, texts


def _clipboard_payload(texts):
    if not texts:
        return b""
    return b"\0".join(os.fsencode(f"{_normalize_clipboard_text(text)}\t{index}")
                      for index, text in enumerate(texts)) + b"\0"


def clipboard_text(value):
    """Return the text that a clipboard row was built from; `value` is the row's."""
    identifier, digest = value.split()
    database = clipboard_connection()
    try:
        row = database.execute("SELECT CAST(contents AS BLOB) FROM c WHERE id = ?", (int(identifier),)).fetchone()
        if row is None:
            raise ValueError("This clipboard entry has expired; search again")
        # SQLite gives the number of a deleted entry to a later one, and the tracker can replace its database.
        if row[0] is None or clipboard_digest(row[0]) != digest:
            raise ValueError("This clipboard entry has changed; search again")
        return row[0].decode("utf-8")
    finally:
        database.close()


def absolute_path_string(path):
    # No path holds a NUL, which also separates the entries given to fzf.
    return isinstance(path, str) and "\0" not in path and Path(path).is_absolute()


def repository_path_allowed(path):
    return absolute_path_string(path) and not set(Path(path).parts).intersection(REPO_EXCLUDES)


def read_repository_cache(path):
    """Return the stored list unfiltered; raise ValueError when the file holds none."""
    data = json.loads(path.read_text())
    if not isinstance(data, dict) or not isinstance(data.get("paths"), list):
        raise ValueError("not a repository cache")
    return data["paths"]


def cached_repositories():
    try:
        return [path for path in read_repository_cache(resolve_paths().repo_cache) if repository_path_allowed(path)]
    except (OSError, ValueError):
        return []


def discover_repositories(cancelled, root=None):
    """Match the existing repo picker's roots/depth and include Git worktrees."""
    executable = find_fd()
    if not executable:
        raise ValueError("Repository search requires fd")
    root = root or data_sources().repo_root
    depth = max(1, int(os.environ.get("REPOS_WOFI_MAX_DEPTH", "6")))
    args = [executable, "--hidden", "--no-ignore", "--absolute-path", "--type", "d", "--type", "f",
            "--max-depth", str(depth), "--prune", "--print0"]
    for exclusion in REPO_EXCLUDES:
        args += ["--exclude", exclusion]
    process = subprocess.Popen(args + [r"^\.git$", str(root)], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    output = bytearray()
    try:
        deadline = time.monotonic() + 60
        with selectors.DefaultSelector() as selector:
            selector.register(process.stdout, selectors.EVENT_READ)
            while not cancelled.is_set():
                if time.monotonic() >= deadline:
                    raise ValueError("Repository scan timed out; cached repositories remain available")
                if not selector.select(0.05):
                    continue
                chunk = os.read(process.stdout.fileno(), 65536)
                if not chunk:
                    break
                output.extend(chunk)
        if cancelled.is_set():
            return None
        if process.wait(timeout=1) != 0:
            raise ValueError("Repository scan failed; cached repositories remain available")
        paths = sorted({str(Path(os.fsdecode(path)).parent) for path in bytes(output).split(b"\0") if path})
        paths = [path for path in paths if repository_path_allowed(path)]
        write_json(resolve_paths().repo_cache, {"paths": paths, "fetched_at": time.time(), "max_depth": depth})
        return paths
    finally:
        stop_process(process)


_GITHUB_SPLIT = re.compile(r"/github/", re.IGNORECASE)


def repository_suggestions(paths, query, cancelled=None):
    home = str(Path.home())
    home_prefix = home + "/"
    rows = []
    for path in paths:
        label = _GITHUB_SPLIT.split(path, maxsplit=1)
        name = label[1] if len(label) > 1 else os.path.relpath(path, home) if path.startswith(home_prefix) else path
        rows.append(Suggestion("repo", name, path, path))
    return filter_suggestions(rows, query, cancelled, [f"{row.title} {row.value}" for row in rows])


QUICK_ACTIONS = {
    "screenshot-region": ("Screenshot region", "Select an area and annotate with Satty"),
    "screenshot-window": ("Screenshot window", "Select a window and annotate with Satty"),
    "screenshot-output": ("Screenshot monitor", "Select a monitor and annotate with Satty"),
    "color-picker": ("Pick screen color", "Copy the selected color as hex"),
    "notifications": ("Toggle notifications", "Open or close the notification center"),
    "waybar": ("Toggle Waybar", "Show or hide the status bar"),
    "mute-output": ("Mute/unmute speakers", "Toggle audio output"),
    "mute-microphone": ("Mute/unmute microphone", "Toggle audio input"),
    "lock": ("Lock screen", "Lock the current session"),
    "suspend": ("Suspend", "Put the system to sleep"),
    "hibernate": ("Hibernate", "Save the session to disk and power down"),
    "logout": ("Log out", "End the current session"),
    "reboot": ("Restart", "Reboot the computer"),
    "shutdown": ("Shut down", "Power off the computer"),
}


QUICK_ACTION_CATEGORIES = {
    "screenshots": ("Screenshots", ("screenshot-region", "screenshot-window", "screenshot-output")),
    "desktop": ("Desktop", ("color-picker", "notifications", "waybar")),
    "audio": ("Audio", ("mute-output", "mute-microphone")),
    "session": ("Session & power", ("lock", "suspend", "hibernate", "logout", "reboot", "shutdown")),
}


def offered_quick_actions():
    """Return QUICK_ACTION_CATEGORIES with only the actions that can run here, and without a category that has none."""
    available = available_quick_actions()
    categories = {key: (title, tuple(action for action in actions if action in available))
                  for key, (title, actions) in QUICK_ACTION_CATEGORIES.items()}
    return {key: (title, actions) for key, (title, actions) in categories.items() if actions}


def quick_action_suggestions(query, cancelled=None, category=None):
    categories = offered_quick_actions()
    if category is not None:
        title, actions = categories.get(category, ("", ()))
        rows = [Suggestion("action", QUICK_ACTIONS[action][0], QUICK_ACTIONS[action][1], action) for action in actions]
        return filter_suggestions(rows, query, cancelled,
                                  [f"{row.title} {row.detail} {row.value} {title}" for row in rows])
    menus = recent_submenus([Suggestion("submenu", title, value=f"quick:{key}")
                             for key, (title, _) in categories.items()])
    if not query:
        return menus
    rows = list(menus)
    search_texts = [row.title for row in rows]
    for title, actions in categories.values():
        for action in actions:
            name, detail = QUICK_ACTIONS[action]
            rows.append(Suggestion("action", name, detail, action))
            search_texts.append(f"{name} {detail} {action} {title}")
    return filter_suggestions(rows, query, cancelled, search_texts)


def category_unit(category, value):
    value = UNIT_ALIASES.get(value.casefold(), value)
    return next((code for code, name in CONVERSION_CATEGORIES[category][1] if value.casefold() in
                 (code.casefold(), name.casefold(), (name + "s").casefold())), None)


def conversion_menu_suggestions(query, rates, status, cancelled):
    """Search every category and source, or all targets for an entered source."""
    if not query:
        return conversion_categories()
    numeric = re.fullmatch(rf"({NUMBER})\s*(.*)", query)
    amount, remainder = numeric.groups() if numeric else ("1", query)
    parts = re.split(r"\s+(?:to|in|->)(?:\s+|$)", remainder, maxsplit=1, flags=re.IGNORECASE)
    source_query = parts[0].strip()
    if numeric or len(parts) > 1:
        for category in CONVERSION_CATEGORIES:
            if category_unit(category, source_query):
                return category_suggestions(category, query, rates, status, cancelled)
        if CONVERSION.fullmatch(query):
            # Preserve typo corrections and Qalculate's additional unit syntax.
            return None
    rows = [Suggestion(row.kind, row.title, row.detail, row.value, f"{amount} " if numeric else "")
            for row in conversion_categories()]
    search_texts = [row.title for row in rows]
    for category, (title, units) in CONVERSION_CATEGORIES.items():
        for code, name in units:
            rows.append(Suggestion("source", f"{code} — {name}", title,
                                   value=f"convert:{category}", completion=f"{amount} {code} to "))
            aliases = " ".join(alias for alias, canonical in UNIT_ALIASES.items() if canonical == code)
            search_texts.append(f"{code} {name} {name}s {title} {aliases}")
    return filter_suggestions(rows, source_query, cancelled, search_texts)


def category_suggestions(category, query, rates, status, cancelled):
    """Choose a source, then show every compatible target in the category."""
    _, units = CONVERSION_CATEGORIES[category]
    text = query.strip()
    numeric = re.fullmatch(rf"({NUMBER})\s*(.*)", text)
    amount, remainder = numeric.groups() if numeric else ("1", text)
    parts = re.split(r"\s+(?:to|in|->)(?:\s+|$)", remainder or "", maxsplit=1, flags=re.IGNORECASE)
    source_query, target_query = parts[0].strip(), parts[1].strip() if len(parts) > 1 else ""

    source = category_unit(category, source_query) if source_query else None
    if not source:
        choices = [Suggestion("complete", f"{code} — {name}", "Choose the source; edit the amount in the input",
                              completion=f"{amount} {code} to ") for code, name in units]
        return filter_suggestions(choices, source_query, cancelled)
    target = category_unit(category, target_query) if target_query else None
    targets = [(code, name) for code, name in units if code != source or target == source]
    if target:
        targets = [(code, name) for code, name in targets if code == target]
    elif target_query:
        choices = filter_suggestions([Suggestion("target", f"{code} — {name}", value=code)
                                      for code, name in targets], target_query, cancelled)
        selected = {row.value for row in choices}
        targets = [(code, name) for code, name in targets if code in selected]
    if category != "currency":
        if cancelled.is_set() or not targets:
            return []
        # Use unambiguous names: degF, qt and pt otherwise collide
        # with degrees × farads, quecto-tonnes and typographic points.
        source_symbol = CONVERSION_SYMBOLS.get(source, source)
        expressions = [f"{amount} {source_symbol} to -{CONVERSION_SYMBOLS.get(target, target)}"
                       for target, _ in targets]
        try:
            outcomes = qalc_batch(expressions, cancelled)
        except (ValueError, subprocess.SubprocessError) as error:
            if cancelled.is_set():
                return []
            return [Suggestion("message", f"Cannot convert to {target}", str(error)) for target, _ in targets]
        rows = []
        for (target, name), (value, error) in zip(targets, outcomes):
            if error is not None:
                rows.append(Suggestion("message", f"Cannot convert to {target}", str(error)))
            else:
                completion = f"{amount} {source} to {target}"
                rows.append(Suggestion("copy", f"{target} — {name}: {value}", f"{completion} | {name}", value, completion))
        return rows
    validated = None
    if rates:
        try:
            validated = validate_rates(rates)
        except (ValueError, KeyError, TypeError, InvalidOperation):
            validated = None
    rows = []
    for target, name in targets:
        if cancelled.is_set():
            break
        completion = f"{amount} {source} to {target}"
        if source != target and (not rates or source not in rates["rates"] or target not in rates["rates"]):
            rows.append(Suggestion("refresh", completion, f"{name} · Enter or Tab fetches currency rates", completion=completion))
            continue
        try:
            value, detail = currency_conversion(amount, source, target, data=rates, cache_status=status,
                                                validated=validated)
            rows.append(Suggestion("copy", f"{target} — {name}: {value}", detail, value, completion))
        except (ValueError, InvalidOperation, subprocess.SubprocessError) as error:
            rows.append(Suggestion("message", f"Cannot convert to {target}", str(error)))
    return rows


def conversion_suggestions(query, rates, status, cancelled):
    match = PARTIAL_CONVERSION.fullmatch(query.strip())
    if not match:
        return []
    amount, source, target_prefix = match.groups()
    result = []
    code = source.upper()
    if code in CURRENCIES:
        targets = [target for target in POPULAR if target != code]
        targets += [target for target in sorted(CURRENCIES) if target not in targets and target != code]
        targets = [target for target in targets if not target_prefix or target.startswith(target_prefix.upper())]
        validated = validate_rates(rates) if rates and code in rates["rates"] and any(t in rates["rates"] for t in targets) else None
        for target in targets:
            if cancelled.is_set():
                break
            completion = f"{amount} {code} to {target}"
            if rates and target in rates["rates"] and code in rates["rates"]:
                value, detail = currency_conversion(amount, code, target, data=rates, cache_status=status,
                                                    validated=validated)
                result.append(Suggestion("copy", f"{amount} {code} → {value}", detail, value, completion))
            else:
                result.append(Suggestion("refresh", completion, "Rate not cached · Enter or Tab fetches currency rates",
                                         completion=completion))
    elif source.lower() in UNIT_TARGETS:
        for target in UNIT_TARGETS[source.lower()]:
            if cancelled.is_set():
                break
            if target_prefix and not target.lower().startswith(target_prefix.lower()):
                continue
            completion = f"{amount} {source} to {target}"
            value, detail = calculation(completion, cancelled=cancelled)
            result.append(Suggestion("copy", f"{amount} {source} → {value}", detail, value, completion))
    else:
        for code in POPULAR:
            if code.startswith(source.upper()):
                targets = [target for target in POPULAR if target != code
                           and (not target_prefix or target.startswith(target_prefix.upper()))]
                if not targets:
                    continue
                completion = f"{amount} {code} to {targets[0]}"
                result.append(Suggestion("complete", completion, CURRENCY_NAMES[code], completion=completion))
    return result


# The engine only knows that the index is not usable; the helper sees to it that this row is true.
BUILDING_INDEX = Suggestion("message", "Building file suggestions…", "The background file index will appear shortly")


class SearchEngine:
    def __init__(self, applications=()):
        self.set_applications(applications)
        self.rates = read_rate_cache()
        self.rate_status = "cached"
        self.repositories = cached_repositories()
        self.repos_loading = False
        self.repo_error = ""
        # Set once an activation found a listed path gone. The index is behind the disk then, and stays so
        # for up to five minutes and the time of a build.
        self.check_paths = False
        self._clipboard_lock = threading.Lock()
        self._clipboard_cache = None

    def clear_session(self):
        """Drop session-scoped caches, including any clipboard previews and search texts."""
        with self._clipboard_lock:
            self._clipboard_cache = None

    def _clipboard_suggestions(self, query, cancelled):
        """Search the clipboard history, reading the database once per opening unless it changed.

        The entries stay in memory only while clipboard_signature() is what it was when they were read
        and until clear_session(). The caller cancels a query before it clears the session, and nothing is
        stored for a cancelled query, so a query that outlives its session leaves nothing behind.
        """
        signature = clipboard_signature()
        with self._clipboard_lock:
            if self._clipboard_cache and self._clipboard_cache[0] != signature:
                self._clipboard_cache = None
            cached = self._clipboard_cache
        if cached is None:
            try:
                rows, texts = _load_clipboard_entries()
            except (ValueError, sqlite3.Error) as error:
                return [Suggestion("message", "Clipboard history unavailable", str(error))]
            payload = None
            self._keep_clipboard(signature, rows, texts, None, cancelled)
        else:
            _, rows, texts, payload = cached
        if not rows:
            return [Suggestion("message", "No matching clipboard entries")]
        if not query.strip():
            return list(rows)
        if payload is None:
            payload = _clipboard_payload(texts)
            # Without the texts: the payload holds them once already.
            self._keep_clipboard(signature, rows, None, payload, cancelled)
        matched = [rows[int(line)] for line in
                   fuzzy_matches(query, payload=payload, limit=len(rows), cancelled=cancelled, accept_nth="-1")]
        return matched or [Suggestion("message", "No matching clipboard entries")]

    def _keep_clipboard(self, signature, rows, texts, payload, cancelled):
        with self._clipboard_lock:
            # No signature: the database went away while it was read.
            if signature is not None and not cancelled.is_set():
                self._clipboard_cache = (signature, rows, texts, payload)

    def set_applications(self, applications):
        # Tuple entries: desktop id, display name, description, icon. Gio stays in backend.apps.
        self.applications = list(applications)
        self.catalog = [Suggestion("app", name, description, app_id, name, icon)
                        for app_id, name, description, icon in sorted(self.applications, key=lambda row: row[1].casefold())]

    def refresh_rates(self, force=False):
        self.rates, self.rate_status = exchange_rates(force=force)

    def suggestions(self, query, cancelled=None, mode="main"):
        cancelled = cancelled or threading.Event()
        if cancelled.is_set():
            return []
        text = query.strip()
        if mode == "clipboard":
            return self._clipboard_suggestions(text, cancelled)
        if mode == "repos":
            rows = repository_suggestions(self.repositories, text, cancelled)
            if self.repos_loading:
                rows.append(Suggestion("message", "Scanning repositories…", "Cached matches remain available"))
            elif self.repo_error:
                rows.append(Suggestion("message", "Repository scan unavailable", self.repo_error))
            return rows or [Suggestion("message", "No matching repositories")]
        if mode == "quick-actions":
            return quick_action_suggestions(text, cancelled)
        if mode.startswith("quick:"):
            return quick_action_suggestions(text, cancelled, mode.split(":", 1)[1])
        if mode.startswith("convert:"):
            try:
                return category_suggestions(mode.split(":", 1)[1], text, self.rates, self.rate_status, cancelled)
            except (ValueError, InvalidOperation, subprocess.SubprocessError) as error:
                return [Suggestion("message", "Complete or correct the conversion", str(error))]
        if mode == "conversions":
            try:
                rows = conversion_menu_suggestions(text, self.rates, self.rate_status, cancelled)
                if rows is not None:
                    return rows
            except (ValueError, InvalidOperation, subprocess.SubprocessError) as error:
                return [Suggestion("message", "Complete or correct the conversion", str(error))]
        if mode == "main":
            if not query:
                menus = [row for row in SUBMENUS if row.value != "quick-actions" or available_quick_actions()]
                return recent_submenus(menus) + self.catalog
            return filter_suggestions(self.catalog, text, cancelled)
        if mode == "web":
            return [Suggestion("web", f"Search the web: {text}", value=text)] if text else [
                Suggestion("message", "Type a web search", "Opens DuckDuckGo in your default browser")]
        if mode == "files":
            rows = [path_suggestion(path) for path in (recent_paths() if not text else file_results(query, cancelled, self.check_paths))]
            if not index_is_current():
                rows.append(BUILDING_INDEX)
            elif not text and not rows:
                rows.append(Suggestion("message", "Type a fuzzy file or directory name", "For example: report or wfln"))
            return rows
        if mode in ("calculator", "conversions"):
            if not text:
                return [Suggestion("message", "Type an expression" if mode == "calculator" else "Type an amount and currency or unit",
                                   "6*10 · sqrt(81) · (6+4)/2" if mode == "calculator" else "10 CHF · 10 CHF to EUR · 10 kg to lb")]
            try:
                if mode == "calculator":
                    calculated = (arithmetic(text.lstrip("=").strip(), cancelled), text)
                    conversions = []
                else:
                    conversion = CONVERSION.fullmatch(text)
                    if conversion:
                        amount, source, target = conversion.groups()
                        base, quote = source.upper(), target.upper()
                        if base in CURRENCIES or quote in CURRENCIES:
                            unknown = next((code for code in (base, quote) if code not in CURRENCIES), None)
                            if unknown and not any(code.startswith(unknown) for code in CURRENCIES):
                                corrections = get_close_matches(unknown, sorted(CURRENCIES), n=len(CURRENCIES), cutoff=0.6)
                                corrections.sort(key=lambda code: (-len(os.path.commonprefix((unknown, code))), code not in POPULAR))
                                corrections = corrections[:3]
                                rows = [Suggestion("message", f"Unknown currency code: {unknown}", "Choose a suggested currency code below")]
                                for correction in corrections:
                                    completion = f"{amount} {correction if base == unknown else base} to {correction if quote == unknown else quote}"
                                    rows.append(Suggestion("complete", completion, CURRENCY_NAMES[correction], completion=completion))
                                return rows
                            if (base in CURRENCIES and quote in CURRENCIES and base != quote
                                    and (not self.rates or base not in self.rates["rates"] or quote not in self.rates["rates"])):
                                completion = f"{amount} {base} to {quote}"
                                return [Suggestion("refresh", f"Fetch rates: {completion}",
                                                   "Rate not cached · Enter or Tab fetches currency rates", completion=completion)]
                    calculated = calculation(text, rates=self.rates, cache_status=self.rate_status,
                                             cancelled=cancelled) if CONVERSION.fullmatch(text) else None
                    conversions = conversion_suggestions(text, self.rates, self.rate_status, cancelled)
            except (ValueError, InvalidOperation, subprocess.SubprocessError) as error:
                return [Suggestion("message", "Complete or correct the expression", str(error))]
            if calculated or conversions:
                rows = [Suggestion("copy", f"= {calculated[0]}", calculated[1], calculated[0], text)] if calculated else []
                rows += [row for row in conversions if row.completion.casefold() != text.casefold()]
                return rows
            return [Suggestion("message", "Complete the conversion", "For example: 10 CHF to EUR or 10 kg to lb")]
        raise ValueError(f"Unknown launcher mode: {mode}")


SUBMENUS = (
    Suggestion("submenu", "Find files and directories", value="files"),
    Suggestion("submenu", "Search the web", value="web"),
    Suggestion("submenu", "Convert currencies and units", value="conversions"),
    Suggestion("submenu", "Calculate", value="calculator"),
    Suggestion("submenu", "Clipboard history", value="clipboard"),
    Suggestion("submenu", "Repositories", value="repos"),
    Suggestion("submenu", "Quick actions", value="quick-actions"),
)


MODE_PLACEHOLDERS = {
    "main": "Search applications…",
    "files": "Files and directories: type a fuzzy name…",
    "web": "Search the web…",
    "conversions": "Search all conversions, or choose a category…",
    "calculator": "Calculate: 6*10 · sqrt(81)…",
    "clipboard": "Search clipboard history…",
    "repos": "Search repositories…",
    "quick-actions": "Search all quick actions, or choose a type…",
}


def mode_placeholder(mode):
    if mode.startswith("convert:"):
        title, _ = CONVERSION_CATEGORIES[mode.split(":", 1)[1]]
        return f"{title}: select a source, or type an amount and unit…"
    if mode.startswith("quick:"):
        title, _ = QUICK_ACTION_CATEGORIES[mode.split(":", 1)[1]]
        return f"{title}: search actions…"
    return MODE_PLACEHOLDERS[mode]


def mode_back_label(mode):
    return ("← Conversions" if mode.startswith("convert:") else
            "← Quick Actions" if mode.startswith("quick:") else "← Back")


@dataclass(frozen=True)
class Decision:
    """What activating a row does. `effect` is the protocol's effect name.

    The other fields apply to these effects:
    mode   mode, text, placeholder, back; record_use when the menu's use counts
    text   text; refresh_rates when a forced rate download must start as well
    close  suggestion, the row whose action runs; after_close when the caller must
           report the close before it calls carry_out
    error  message; path_gone when the row was a path that no longer exists
    """
    effect: str
    mode: str = ""
    text: str = ""
    placeholder: str = ""
    back: str = ""
    message: str = ""
    record_use: bool = False
    refresh_rates: bool = False
    after_close: bool = False
    path_gone: bool = False
    suggestion: Suggestion | None = None


def decide(suggestion, key, mode):
    """Turn a row and the pressed key ("enter" or "tab") into a Decision, without side effects."""
    if key not in ("enter", "tab"):
        raise ValueError(f"Unknown key: {key}")
    if suggestion.kind == "message":
        return Decision("none")
    if suggestion.kind in ("submenu", "source"):
        target = suggestion.value
        return Decision("mode", mode=target, text=suggestion.completion, placeholder=mode_placeholder(target),
                        back=mode_back_label(target), record_use=target != mode and target != "main")
    if suggestion.kind in ("refresh", "complete"):
        return Decision("text", text=suggestion.completion, refresh_rates=suggestion.kind == "refresh")
    if key == "tab":
        return Decision("text", text=suggestion.completion) if suggestion.completion else Decision("none")
    return Decision("close", suggestion=suggestion, after_close=suggestion.kind == "action")


class PathGone(ValueError):
    """The path of a row no longer exists."""


def perform(suggestion, actions):
    """Run a row's action through an adapter from backend.actions and record path use."""
    if suggestion.kind in ("copy", "clipboard"):
        actions.copy_text(clipboard_text(suggestion.value) if suggestion.kind == "clipboard" else suggestion.value)
    elif suggestion.kind == "app":
        actions.start_application(suggestion.value)
    elif suggestion.kind == "path":
        if not os.path.exists(suggestion.value):
            raise PathGone("This path no longer exists and is no longer suggested")
        actions.open_path(suggestion.value)
    elif suggestion.kind == "web":
        actions.web_search(suggestion.value)
    elif suggestion.kind == "repo":
        path = Path(suggestion.value)
        if not os.path.isdir(path) or not os.path.exists(path / ".git"):
            raise ValueError("This repository no longer exists; reopen to refresh")
        actions.open_repository(suggestion.value)
    elif suggestion.kind == "action":
        actions.quick_action(suggestion.value)
    else:
        raise ValueError(f"This row has no action: {suggestion.kind}")
    if suggestion.kind in ("path", "repo"):
        try:
            record_path_use(suggestion.value)
        except OSError as error:
            print(f"Launcher path history: {error}", file=sys.stderr)


def carry_out(decision, actions):
    """Apply a Decision's side effects; return it, or an error Decision that keeps the window open."""
    if decision.record_use:
        try:
            record_submenu_use(decision.mode)
        except OSError as error:
            print(f"Launcher submenu order: {error}", file=sys.stderr)
    if decision.effect == "close":
        try:
            perform(decision.suggestion, actions)
        except Exception as error:
            return Decision("error", message=str(error), path_gone=isinstance(error, PathGone))
    return decision
