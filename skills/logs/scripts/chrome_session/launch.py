"""Start a Chrome (or another Chromium browser) that the CDP transport can talk to.

It runs with its own profile directory, because Chrome refuses remote debugging on the default
profile. Log in to the Cloud Logging dashboard once in that window; the profile keeps the session.

The DevTools port is random by default. Chrome writes it, with the browser's unguessable
WebSocket path, to <profile>/DevToolsActivePort; an endpoint is trusted only when its
/json/version reports that same path, so another program listening on a port is never used.
"""
import os
import shutil
import subprocess
import sys
import time
from urllib.parse import urlsplit

from . import cdp
from .common import ChromeSessionError

DEFAULT_PROFILE = os.path.expanduser("~/.cache/sap-commerce/chrome-profile")
ACTIVE_PORT_FILE = "DevToolsActivePort"


def default_profile(environ=None):
    environ = os.environ if environ is None else environ
    return os.path.expanduser(environ.get("SAP_COMMERCE_CHROME_PROFILE") or DEFAULT_PROFILE)


def read_active_port(profile):
    """(port, browser path) from the file Chrome writes into the profile, or None."""
    try:
        with open(os.path.join(profile, ACTIVE_PORT_FILE)) as f:
            lines = f.read().split("\n")
        port, path = int(lines[0].strip()), lines[1].strip()
    except (OSError, ValueError, IndexError):
        return None
    return (port, path) if 0 < port < 65536 and path.startswith("/devtools/browser/") else None


def verified_port(profile, timeout=2):
    """The DevTools port of the browser running on `profile`, checked against the endpoint."""
    ep = read_active_port(profile)
    if not ep:
        return None
    port, path = ep
    try:
        info = cdp.http_json(port, "/json/version", timeout)
    except ChromeSessionError:
        return None
    ws = info.get("webSocketDebuggerUrl", "") if isinstance(info, dict) else ""
    return port if urlsplit(ws).path == path else None


def profile_port(profile=None):
    """Port to use for --browser cdp without --cdp-port; raise when no verified browser runs."""
    profile = profile or default_profile()
    port = verified_port(profile)
    if not port:
        raise ChromeSessionError("No logs browser running for profile %s. %s" % (profile, cdp.START_HINT))
    return port

_MAC = ["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        "/Applications/Chromium.app/Contents/MacOS/Chromium",
        "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"]
_LINUX = ["google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "microsoft-edge"]
_WIN = [r"Google\Chrome\Application\chrome.exe", r"Chromium\Application\chrome.exe",
        r"Microsoft\Edge\Application\msedge.exe"]


def find_browser(environ=None, platform=None):
    """$SAP_COMMERCE_CHROME, else the first Chrome/Chromium/Edge found for this OS."""
    environ = os.environ if environ is None else environ
    platform = platform or sys.platform
    explicit = environ.get("SAP_COMMERCE_CHROME")
    if explicit:
        return explicit
    if platform == "darwin":
        cands = [p for p in _MAC if os.path.exists(p)]
    elif platform.startswith("win"):
        roots = [environ.get(k) for k in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA")]
        cands = [os.path.join(r, rel) for rel in _WIN for r in roots if r and os.path.exists(os.path.join(r, rel))]
    else:
        cands = [shutil.which(n) for n in _LINUX if shutil.which(n)]
    if not cands:
        raise ChromeSessionError("Chrome not found. Set SAP_COMMERCE_CHROME to the browser executable.")
    return cands[0]


def browser_command(binary, port, profile, urls):
    urls = list(urls)
    if any(not u.startswith("https://") for u in urls):
        raise ChromeSessionError("Only https:// URLs can be opened, got %r" % urls)
    # "--" ends Chrome's switches, so no URL can ever be read as a command-line flag.
    return [binary, "--remote-debugging-port=%d" % port, "--user-data-dir=%s" % profile,
            "--no-first-run", "--no-default-browser-check", "--"] + urls


def launch(port=0, profile=None, urls=(), binary=None, wait=15):
    """Start the browser (or open `urls` in the one already using `profile`). Return a status line.

    port 0 = random port (recommended). A fixed port that another program already holds is refused.
    """
    profile = profile or default_profile()
    running = verified_port(profile)
    if running and port and running != port:
        raise ChromeSessionError("The logs browser for %s already runs on port %d, not %d."
                                 % (profile, running, port))
    if running and not urls:
        return "already running: DevTools on 127.0.0.1:%d, profile %s" % (running, profile)
    if not running:
        if port and cdp.is_running(port):
            raise ChromeSessionError("Port %d is already used by another program; refusing it. "
                                     "Leave out --cdp-port to get a random port." % port)
        try:
            os.remove(os.path.join(profile, ACTIVE_PORT_FILE))  # stale, from an earlier run
        except OSError:
            pass
    binary = binary or find_browser()
    if not os.path.isdir(profile):
        os.makedirs(profile, mode=0o700)
    kw = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
    if sys.platform.startswith("win"):
        kw["creationflags"] = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    else:
        kw["start_new_session"] = True
    try:
        subprocess.Popen(browser_command(binary, port, profile, urls), **kw)
    except OSError as e:
        raise ChromeSessionError("Could not start %s: %s" % (binary, e))
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline:
        found = verified_port(profile)
        if found and (not port or found == port):
            return "%s: DevTools on 127.0.0.1:%d, profile %s" % (
                "opened in running browser" if running else "started", found, profile)
        time.sleep(0.5)
    raise ChromeSessionError(
        "The browser started but DevTools did not come up. Is another Chrome already using "
        "profile %s without remote debugging? Close it and retry." % profile)
