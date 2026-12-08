"""Run read-only JavaScript inside the user's logged-in Chrome tab.

Two transports with the same interface (`list_tab_urls`, `run_js`):
  applescript  macOS only: the user's normal Chrome, via `osascript` (default on macOS)
  cdp          any OS: a Chrome started with remote debugging and its own profile
               (default elsewhere; the skills' `chrome` command starts it). Without an explicit
               port, the port is read from that profile and checked (launch.profile_port).
Choose with configure(), --browser or $SAP_COMMERCE_BROWSER.
"""
import os
import sys

from . import applescript, cdp, launch
from .common import ChromeSessionError, guard_origin, wrap_js, MARKER  # noqa: F401
from .tabs import is_logging_url, matching_origins, origin_of, pick_origin  # noqa: F401

TRANSPORTS = ("applescript", "cdp")
_state = {"transport": None, "port": None}


def default_transport(environ=None, platform=None):
    environ = os.environ if environ is None else environ
    chosen = (environ.get("SAP_COMMERCE_BROWSER") or "auto").lower()
    if chosen == "auto":
        return "applescript" if (platform or sys.platform) == "darwin" else "cdp"
    if chosen not in TRANSPORTS:
        raise ChromeSessionError("SAP_COMMERCE_BROWSER must be auto, applescript or cdp, not %r" % chosen)
    return chosen


def default_port(environ=None):
    """Explicit port from $SAP_COMMERCE_CDP_PORT, else None (= the debug browser's own port)."""
    environ = os.environ if environ is None else environ
    raw = environ.get("SAP_COMMERCE_CDP_PORT")
    if not raw:
        return None
    try:
        port = int(raw)
    except ValueError:
        port = 0
    if not 0 < port < 65536:
        raise ChromeSessionError("SAP_COMMERCE_CDP_PORT must be a port number, not %r" % raw)
    return port


def configure(transport=None, port=None):
    if transport in (None, "auto"):
        transport = default_transport()
    if transport not in TRANSPORTS:
        raise ChromeSessionError("--browser must be auto, applescript or cdp")
    _state["transport"], _state["port"] = transport, port or default_port()


def current():
    if _state["transport"] is None:
        configure()
    return _state["transport"], _state["port"]


def _cdp_port():
    return current()[1] or launch.profile_port()


def list_tab_urls(timeout=15):
    transport, _ = current()
    if transport == "cdp":
        return cdp.list_tab_urls(_cdp_port(), timeout)
    return applescript.list_tab_urls(timeout)


def run_js(origin, js_body, timeout=90):
    transport, _ = current()
    if transport == "cdp":
        return cdp.run_js(origin, js_body, port=_cdp_port(), timeout=timeout)
    return applescript.run_js(origin, js_body, timeout=timeout)
