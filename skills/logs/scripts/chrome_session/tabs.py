"""Find Chrome tabs of SAP Cloud Logging instances (no JavaScript executed).

A tab qualifies only when its URL is https and its *hostname* is under SAP's domain
(`*.hana.ondemand.com`) and contains the match string. Substrings elsewhere in the URL
(path, query, fragment) never count, so another site cannot pose as a logging instance.
"""
import subprocess
from urllib.parse import urlsplit

from .applescript import ChromeSessionError, classify_error

_LIST_TABS = '''
set out to ""
tell application "Google Chrome"
  repeat with w in windows
    repeat with t in tabs of w
      set out to out & (URL of t) & linefeed
    end repeat
  end repeat
end tell
return out
'''


def list_tab_urls(timeout=15):
    try:
        proc = subprocess.run(["osascript", "-e", _LIST_TABS],
                              capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise ChromeSessionError("Timed out listing Chrome tabs (is Chrome responding?)")
    if proc.returncode != 0:
        raise classify_error(proc.stderr)
    return [u.strip() for u in proc.stdout.splitlines() if u.strip()]


ALLOWED_HOST_SUFFIX = ".hana.ondemand.com"


def origin_of(url):
    p = urlsplit(url)
    host = (p.hostname or "").lower()
    return "%s://%s%s" % (p.scheme, host, (":%d" % p.port) if p.port else "")


def is_logging_url(url, match=""):
    """True for an https URL whose hostname is under SAP's domain and contains `match`."""
    try:
        p = urlsplit(url)
        host = (p.hostname or "").lower()
        p.port  # raises on a malformed port
    except ValueError:
        return False
    return (p.scheme == "https" and host.endswith(ALLOWED_HOST_SUFFIX)
            and (match or "").lower() in host)


def _hits(urls, match, prefer):
    return [u for u in urls if is_logging_url(u, match) and (not prefer or prefer in u)]


def matching_origins(urls, match, prefer=None):
    return sorted({origin_of(u) for u in _hits(urls, match, prefer)})


def pick_origin(urls, match, prefer=None):
    """Return the single origin among logging tabs whose hostname contains `match`.

    `prefer` narrows further (substring of the URL). Several distinct origins is an error,
    so a query never silently runs against the wrong instance.
    """
    hits = _hits(urls, match, prefer)
    origins = sorted({origin_of(u) for u in hits})
    if not origins:
        raise ChromeSessionError(
            "No Chrome tab matching '%s'%s. Open the logging dashboard in Chrome and log in."
            % (match, (" and '%s'" % prefer) if prefer else ""))
    if len(origins) > 1:
        raise ChromeSessionError(
            "Several logging instances are open; pass --tab <substring> to pick one:\n  "
            + "\n  ".join(origins))
    return origins[0]
