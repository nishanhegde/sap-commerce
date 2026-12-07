"""Start a Chrome (or another Chromium browser) that the CDP transport can talk to.

It runs with its own profile directory, because Chrome refuses remote debugging on the default
profile. Log in to the Cloud Logging dashboard once in that window; the profile keeps the session.
"""
import os
import shutil
import subprocess
import sys
import time

from . import cdp
from .common import ChromeSessionError

DEFAULT_PROFILE = os.path.expanduser("~/.cache/sap-commerce/chrome-profile")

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


def launch(port=cdp.DEFAULT_PORT, profile=DEFAULT_PROFILE, urls=(), binary=None, wait=15):
    """Start the browser (or open `urls` in the one already using `profile`). Return a status line."""
    binary = binary or find_browser()
    running = cdp.is_running(port)
    if running and not urls:
        return "already running: DevTools on 127.0.0.1:%d" % port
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
        if cdp.is_running(port):
            return "%s: DevTools on 127.0.0.1:%d, profile %s" % (
                "opened in running browser" if running else "started", port, profile)
        time.sleep(0.5)
    raise ChromeSessionError(
        "The browser started but DevTools is not answering on port %d. Is another Chrome already "
        "using profile %s without remote debugging? Close it and retry." % (port, profile))
