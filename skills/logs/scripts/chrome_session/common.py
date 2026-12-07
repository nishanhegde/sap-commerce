"""Pieces shared by the transports: the error type and the JavaScript wrapping.

Every transport runs the same wrapped script: it first checks `location.origin`, then tags its
result with MARKER so a tab that returns nothing (discarded, frozen, still loading) is skipped.
"""
import json

MARKER = "__CHROME_SESSION__"


class ChromeSessionError(Exception):
    pass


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


def is_origin_tab(url, origin):
    """The tab's URL is the origin itself or a path under it (never a look-alike host)."""
    return url == origin or url.startswith(origin + "/")


def parse_result(out):
    """Decode a MARKER-tagged result; raise on a JavaScript error inside the tab."""
    payload = json.loads(out[len(MARKER):])
    if not payload.get("ok"):
        raise ChromeSessionError("JavaScript error in tab: " + payload.get("error", "?"))
    return payload["value"]
