"""Find Chrome tabs by URL substring (no JavaScript executed)."""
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


def origin_of(url):
    p = urlsplit(url)
    return "%s://%s" % (p.scheme, p.netloc)


def matching_origins(urls, match, prefer=None):
    return sorted({origin_of(u) for u in urls if match in u and (not prefer or prefer in u)})


def pick_origin(urls, match, prefer=None):
    """Return the single origin among tabs whose URL contains `match`.

    `prefer` narrows further (substring of the URL). Several distinct origins is an error,
    so a query never silently runs against the wrong instance.
    """
    hits = [u for u in urls if match in u and (not prefer or prefer in u)]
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
