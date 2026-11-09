import sys
import os
sys.path.append(os.path.dirname(os.path.abspath(__file__)))

from utils.engines import validate_engines, check_status
from utils.file_helpers import read_json
import dark_web_engine as d_eng
from app.dynamic_keyword_search import main
import pathlib
import re
import socket
import threading
import time
import platform
import subprocess

# Load supported engines from JSON
current_path = pathlib.Path(__file__).parent.resolve()
supported_engines = read_json(f"{current_path}/utils/engines.json")

# TOR_EXECUTABLE_PATH = str(current_path / "assets" / "tor" / "tor.exe")
TOR_PROXY_ADDRESS = ("localhost", 9050)  # Default Tor SOCKS5 proxy port
WINDOWS_TOR_PATH = str(current_path / "assets" / "tor" / "tor.exe")
LINUX_TOR_COMMAND = "tor"  # Tor command in Linux/Docker

# The Tor daemon always runs next to this service, so the proxy may only point at
# loopback. Without this the `proxy` parameter turns the service into an open
# SOCKS/SSRF relay towards anything the container can reach.
PROXY_PATTERN = re.compile(r"^(localhost|127\.0\.0\.1):(\d{1,5})$")

# Keywords are only ever substring-matched and URL-encoded, but control
# characters have no legitimate use and break downstream text handling.
CONTROL_CHARS_PATTERN = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")
MAX_KEYWORD_LENGTH = 256
MAX_ENGINE_LIST_LENGTH = 64

# Serialises the lazy Tor bootstrap so concurrent requests cannot spawn several
# `tor` processes racing for port 9050.
_tor_lock = threading.Lock()


class InvalidSearchRequest(ValueError):
    """Raised when the caller supplied input this service cannot act on."""


class SearchIncomplete(RuntimeError):
    """The engines were reachable but the search did not complete.

    Raised so a timed-out or crashed search cannot be returned as HTTP 200 with
    an empty result list, which the dashboard renders as a green "No leaked
    credentials found" - a false negative on a credential-leak check.
    """


class EnginesUnavailable(RuntimeError):
    """Raised when no configured search engine could be reached."""


class Args:
    """Class to store parsed arguments in a global scope (avoids multiprocessing issues)."""
    def __init__(self, keyword, engines, exclude, mp_units, proxy, limit, continuous_write):
        self.search = keyword
        self.engines = engines if engines else []
        self.exclude = exclude if exclude else []
        self.mp_units = mp_units
        self.proxy = proxy
        self.limit = limit
        self.continuous_write = continuous_write


def is_tor_running():
    """Check if Tor is running by attempting to connect to the SOCKS5 proxy at 127.0.0.1:9050."""
    try:
        with socket.create_connection(("127.0.0.1", 9050), timeout=3):
            return True
    except OSError:
        return False

def start_tor():
    """Start Tor based on the operating system (Windows or Linux)."""

    with _tor_lock:
        if is_tor_running():
            print("✅ Tor is already running.")
            return

        system_os = platform.system()  # Detect OS
        print(f"🚀 Running on {system_os}. Starting Tor...")

        try:
            if system_os == "Windows":
                # Start Tor using tor.exe for Windows
                if not os.path.exists(WINDOWS_TOR_PATH):
                    print("❌ Tor executable not found! Make sure tor.exe is in the correct folder.")
                    return
                subprocess.Popen(
                    [WINDOWS_TOR_PATH],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL
                )
            else:
                # Start Tor directly if running in Linux (Docker)
                subprocess.Popen(
                    [LINUX_TOR_COMMAND],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL
                )
        except OSError as e:
            print(f"❌ Could not launch Tor: {e}")
            return

        # ✅ Wait up to 60 seconds for Tor to open its SOCKS port and bootstrap
        for _ in range(60):
            time.sleep(1)
            if is_tor_running():
                print("✅ Tor has started successfully.")
                return

        print("❌ Failed to start Tor. Please check manually.")


def validate_request(keyword, engines, exclude, proxy):
    """
    Validate caller supplied input at the service boundary.

    :return: The cleaned keyword.
    :raises InvalidSearchRequest: If any parameter cannot be used.
    """
    if not isinstance(keyword, str):
        raise InvalidSearchRequest("`keyword` must be a string.")

    cleaned_keyword = keyword.strip()
    if not cleaned_keyword:
        raise InvalidSearchRequest("`keyword` must not be empty or whitespace only.")
    if len(cleaned_keyword) > MAX_KEYWORD_LENGTH:
        raise InvalidSearchRequest(
            f"`keyword` must be at most {MAX_KEYWORD_LENGTH} characters."
        )
    if CONTROL_CHARS_PATTERN.search(cleaned_keyword):
        raise InvalidSearchRequest("`keyword` must not contain control characters.")

    if engines and exclude:
        raise InvalidSearchRequest(
            "You cannot specify both `engines` and `exclude` at the same time."
        )

    for name, values in (("engines", engines), ("exclude", exclude)):
        if not values:
            continue
        if len(values) > MAX_ENGINE_LIST_LENGTH:
            raise InvalidSearchRequest(
                f"`{name}` must list at most {MAX_ENGINE_LIST_LENGTH} engines."
            )
        unknown = [v for v in values if v not in supported_engines]
        if unknown:
            # Truncate: the names come from the caller and are echoed back.
            shown = [v[:40] for v in sorted(set(unknown))[:10]]
            raise InvalidSearchRequest(
                f"Unknown engine(s) in `{name}`: {', '.join(shown)}. "
                f"Supported engines: {', '.join(sorted(supported_engines))}."
            )

    proxy_match = PROXY_PATTERN.match(proxy or "")
    if not proxy_match:
        raise InvalidSearchRequest(
            "`proxy` must be the local Tor SOCKS proxy, e.g. 'localhost:9050'."
        )
    if not 1 <= int(proxy_match.group(2)) <= 65535:
        raise InvalidSearchRequest("`proxy` port must be between 1 and 65535.")

    return cleaned_keyword


def search_keyword(keyword, engines=None, exclude=None, mp_units=2, proxy="localhost:9050", limit=3, continuous_write=False):
    """
    Function to perform a dark web search with timing metrics.
    """
    timing_results = {}

    keyword = validate_request(keyword, engines, exclude, proxy)

    # Ensure Tor is running before proceeding
    start_time = time.time()
    start_tor()
    timing_results["start_tor"] = time.time() - start_time
    #print(f"Time taken for start_tor: {timing_results['start_tor']:.4f} seconds")

    args = Args(keyword, engines, exclude, mp_units, proxy, limit, continuous_write)

    # Validate engines
    start_time = time.time()
    selected_engines = validate_engines(args, supported_engines)
    timing_results["validate_engines"] = time.time() - start_time
    #print(f"Time taken for validate_engines: {timing_results['validate_engines']:.4f} seconds")

    # Check the status of the selected engines
    start_time = time.time()
    up_engines, down = check_status(selected_engines)
    timing_results["check_status"] = time.time() - start_time
    #print(f"Time taken for check_status: {timing_results['check_status']:.4f} seconds")

    # Check if all engines are down
    if not up_engines:
        raise EnginesUnavailable(
            f"All engines are down. Down engines: {down}"
        )

    # Instantiate search engine logic
    start_time = time.time()
    new_search = d_eng.DarkWebSearch(args, args.search, up_engines, args.mp_units)
    timing_results["search_engine_init"] = time.time() - start_time
    #print(f"Time taken for search_engine_init: {timing_results['search_engine_init']:.4f} seconds")

    # A search that never ran must not be reported as a search that found
    # nothing. DarkWebSearch.run() records why it gave up instead of leaving an
    # empty result set behind.
    if getattr(new_search, "error", None):
        raise SearchIncomplete(new_search.error)

    # Run search function
    start_time = time.time()
    output_json = main(args.search, args.mp_units, new_search.results)
    timing_results["main_search"] = time.time() - start_time
    #print(f"Time taken for main_search: {timing_results['main_search']:.4f} seconds")
    return output_json
