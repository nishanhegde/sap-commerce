"""Run JavaScript inside a logged-in Chrome tab via AppleScript (macOS only).

The tab's own session cookie authenticates the request; no credentials are handled here.
"""
import subprocess

from .common import MARKER, ChromeSessionError, guard_origin, parse_result, wrap_js  # noqa: F401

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

# Tries every tab whose URL is the origin or starts with origin + "/" (so a look-alike host such
# as <origin>.evil.example never matches); tabs that are discarded/frozen return
# nothing or error, so they are skipped rather than failing the call.
_RUN_IN_TAB = '''
on run argv
  set theOrigin to item 1 of argv
  set js to item 2 of argv
  set marker to item 3 of argv
  set lastErr to ""
  tell application "Google Chrome"
    repeat with w in windows
      repeat with t in tabs of w
        set u to URL of t
        if u is theOrigin or u starts with (theOrigin & "/") then
          try
            set r to execute t javascript js
            if r is not missing value then
              if r starts with marker then return r
            end if
          on error errMsg number errNum
            set lastErr to errMsg & " (" & errNum & ")"
            if errMsg contains "Apple Events" or errNum is -1743 then error errMsg number errNum
          end try
        end if
      end repeat
    end repeat
  end tell
  return "NO_USABLE_TAB " & lastErr
end run
'''


def classify_error(stderr):
    s = (stderr or "").strip()
    if "JavaScript through AppleScript is turned off" in s or "Allow JavaScript from Apple Events" in s:
        return ChromeSessionError(
            "Chrome blocks scripted JavaScript. Enable: Chrome menu View > Developer > "
            "Allow JavaScript from Apple Events.")
    if "-1743" in s or "Not authorized to send Apple events" in s:
        return ChromeSessionError(
            "macOS denied Automation access to Chrome. Allow it in System Settings > "
            "Privacy & Security > Automation (your terminal app > Google Chrome).")
    if "-600" in s or "isn't running" in s or "not running" in s:
        return ChromeSessionError("Google Chrome is not running.")
    return ChromeSessionError("osascript failed: " + (s or "unknown error"))


def _osascript(argv, timeout, on_timeout):
    try:
        return subprocess.run(["osascript"] + argv, capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError:
        raise ChromeSessionError("osascript not found: the AppleScript transport needs macOS. "
                                 "Use --browser cdp (see README: Linux and Windows).")
    except subprocess.TimeoutExpired:
        raise ChromeSessionError(on_timeout)


def list_tab_urls(timeout=15):
    proc = _osascript(["-e", _LIST_TABS], timeout, "Timed out listing Chrome tabs (is Chrome responding?)")
    if proc.returncode != 0:
        raise classify_error(proc.stderr)
    return [u.strip() for u in proc.stdout.splitlines() if u.strip()]


def run_js(origin, js_body, timeout=90):
    """Execute `js_body` in the first usable tab of `origin`; return its value."""
    js = wrap_js(guard_origin(origin, js_body))
    proc = _osascript(["-e", _RUN_IN_TAB, origin, js, MARKER], timeout,
                      "Timed out after %ss. Narrow the time range or reduce --size." % timeout)
    if proc.returncode != 0:
        raise classify_error(proc.stderr)
    out = proc.stdout.strip()
    if not out.startswith(MARKER):
        raise ChromeSessionError(
            "No usable tab for %s (tab discarded or still loading? reload it). %s"
            % (origin, out.replace("NO_USABLE_TAB", "").strip()))
    return parse_result(out)
