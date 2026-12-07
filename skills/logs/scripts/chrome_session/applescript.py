"""Run JavaScript inside a logged-in Chrome tab via AppleScript.

The tab's own session cookie authenticates the request; no credentials are handled here.
"""
import json
import subprocess

MARKER = "__CHROME_SESSION__"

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


class ChromeSessionError(Exception):
    pass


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


def wrap_js(body):
    """Wrap a JS body (which must `return` a JSON-serialisable value) so the result is tagged."""
    return ("(function(){try{var __r=(function(){%s})();return %s+JSON.stringify({ok:true,value:__r});}"
            "catch(e){return %s+JSON.stringify({ok:false,error:String(e)});}})()"
            % (body, json.dumps(MARKER), json.dumps(MARKER)))


def guard_origin(origin, js_body):
    """Prefix `js_body` with a check that the tab really is `origin` (defence in depth)."""
    o = json.dumps(origin)
    return ("if(location.origin!==%s){throw new Error('tab origin '+location.origin+' is not '+%s);}\n%s"
            % (o, o, js_body))


def run_js(origin, js_body, timeout=90):
    """Execute `js_body` in the first usable tab of `origin`; return its value."""
    js = wrap_js(guard_origin(origin, js_body))
    try:
        proc = subprocess.run(["osascript", "-e", _RUN_IN_TAB, origin, js, MARKER],
                              capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise ChromeSessionError(
            "Timed out after %ss. Narrow the time range or reduce --size." % timeout)
    if proc.returncode != 0:
        raise classify_error(proc.stderr)
    out = proc.stdout.strip()
    if not out.startswith(MARKER):
        raise ChromeSessionError(
            "No usable tab for %s (tab discarded or still loading? reload it). %s"
            % (origin, out.replace("NO_USABLE_TAB", "").strip()))
    payload = json.loads(out[len(MARKER):])
    if not payload.get("ok"):
        raise ChromeSessionError("JavaScript error in tab: " + payload.get("error", "?"))
    return payload["value"]
