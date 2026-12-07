"""Run JavaScript inside a logged-in Chrome tab via the Chrome DevTools Protocol (any OS).

Chrome must run with `--remote-debugging-port` and its own `--user-data-dir` (Chrome refuses
remote debugging on the default profile); `kibana_cli.py chrome` starts it that way.
Only 127.0.0.1 is ever contacted. The tab's own session cookie authenticates the request;
no credentials are handled here. Standard library only: a minimal WebSocket client is included.
"""
import base64
import hashlib
import json
import os
import socket
import struct
import time
import urllib.error
import urllib.request
from urllib.parse import urlsplit

from .common import MARKER, ChromeSessionError, guard_origin, is_origin_tab, parse_result, wrap_js

DEFAULT_PORT = 9222
HOST = "127.0.0.1"
LOCAL_HOSTS = ("127.0.0.1", "localhost", "::1")
MAX_MESSAGE = 64 * 1024 * 1024
_WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


def _start_hint(port):
    return ("Start the logs browser with: python3 <skill-dir>/scripts/kibana_cli.py chrome"
            + ("" if port == DEFAULT_PORT else " --cdp-port %d" % port)
            + ", then open the Cloud Logging dashboard in it and log in.")


def http_json(port, path, timeout=15):
    """GET http://127.0.0.1:<port><path> as JSON, bypassing any proxy."""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open("http://%s:%d%s" % (HOST, port, path), timeout=timeout) as r:
            raw = r.read()
    except (urllib.error.URLError, OSError) as e:
        raise ChromeSessionError("No Chrome with remote debugging on %s:%d (%s). %s"
                                 % (HOST, port, getattr(e, "reason", e), _start_hint(port)))
    try:
        return json.loads(raw.decode("utf-8"))
    except ValueError:
        raise ChromeSessionError("Port %d does not answer like Chrome DevTools." % port)


def is_running(port, timeout=2):
    try:
        return isinstance(http_json(port, "/json/version", timeout), dict)
    except ChromeSessionError:
        return False


def list_targets(port, timeout=15):
    data = http_json(port, "/json/list", timeout)
    if not isinstance(data, list):
        raise ChromeSessionError("Unexpected answer from Chrome DevTools /json/list.")
    return [t for t in data if isinstance(t, dict) and t.get("type") == "page"]


def list_tab_urls(port=DEFAULT_PORT, timeout=15):
    return [t.get("url", "") for t in list_targets(port, timeout) if t.get("url")]


def check_ws_url(ws_url, port):
    """Only a ws:// URL on this machine and on the configured port is ever opened."""
    p = urlsplit(ws_url or "")
    try:
        ws_port = p.port
    except ValueError:
        ws_port = None
    if p.scheme != "ws" or (p.hostname or "").lower() not in LOCAL_HOSTS or ws_port != port:
        raise ChromeSessionError("Refusing DevTools WebSocket URL %r (not ws://127.0.0.1:%d)."
                                 % (ws_url, port))


def _mask(data, key):
    if not data:
        return b""
    k = (key * (len(data) // 4 + 1))[:len(data)]
    return (int.from_bytes(data, "big") ^ int.from_bytes(k, "big")).to_bytes(len(data), "big")


class WebSocket(object):
    """Minimal RFC 6455 client: masked frames out, fragmentation, ping/pong, close."""

    def __init__(self, url, timeout):
        p = urlsplit(url)
        self.deadline = time.monotonic() + timeout
        self.buf = bytearray()
        host, port = p.hostname, p.port or 80
        self.sock = socket.create_connection((host, port), timeout=timeout)
        try:
            self._handshake(host, port, (p.path or "/") + ("?" + p.query if p.query else ""))
        except Exception:
            self.close()
            raise

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def close(self):
        try:
            self.sock.close()
        except OSError:
            pass

    def _handshake(self, host, port, path):
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        hosthdr = ("[%s]" % host) if ":" in host else host
        # No Origin header: Chrome then accepts the connection without --remote-allow-origins.
        self.sock.sendall(("GET %s HTTP/1.1\r\nHost: %s:%d\r\nUpgrade: websocket\r\n"
                           "Connection: Upgrade\r\nSec-WebSocket-Key: %s\r\n"
                           "Sec-WebSocket-Version: 13\r\n\r\n" % (path, hosthdr, port, key)).encode("ascii"))
        while b"\r\n\r\n" not in self.buf:
            if len(self.buf) > 65536:
                raise ChromeSessionError("DevTools handshake: response header too large.")
            self._fill()
        end = self.buf.index(b"\r\n\r\n")
        lines = bytes(self.buf[:end]).decode("latin-1").split("\r\n")
        del self.buf[:end + 4]
        if " 101 " not in lines[0] + " ":
            raise ChromeSessionError("DevTools refused the WebSocket: %s" % lines[0])
        headers = dict((k.strip().lower(), v.strip()) for k, _, v in (l.partition(":") for l in lines[1:]))
        want = base64.b64encode(hashlib.sha1((key + _WS_GUID).encode("ascii")).digest()).decode("ascii")
        if headers.get("sec-websocket-accept") != want:
            raise ChromeSessionError("DevTools handshake: bad Sec-WebSocket-Accept.")

    def _fill(self):
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise socket.timeout("timed out")
        self.sock.settimeout(remaining)
        chunk = self.sock.recv(1 << 20)
        if not chunk:
            raise ChromeSessionError("DevTools closed the connection.")
        self.buf += chunk

    def _read(self, n):
        while len(self.buf) < n:
            self._fill()
        out = bytes(self.buf[:n])
        del self.buf[:n]
        return out

    def send_frame(self, opcode, data):
        n = len(data)
        hdr = bytearray([0x80 | opcode])
        if n < 126:
            hdr.append(0x80 | n)
        elif n < 65536:
            hdr.append(0x80 | 126)
            hdr += struct.pack("!H", n)
        else:
            hdr.append(0x80 | 127)
            hdr += struct.pack("!Q", n)
        key = os.urandom(4)
        self.sock.sendall(bytes(hdr) + key + _mask(data, key))

    def send_text(self, text):
        self.send_frame(0x1, text.encode("utf-8"))

    def recv_text(self):
        parts, started = [], False
        while True:
            b1, b2 = self._read(2)
            fin, op, n = b1 & 0x80, b1 & 0x0F, b2 & 0x7F
            if n == 126:
                n = struct.unpack("!H", self._read(2))[0]
            elif n == 127:
                n = struct.unpack("!Q", self._read(8))[0]
            if n > MAX_MESSAGE:
                raise ChromeSessionError("DevTools message too large (%d bytes)." % n)
            key = self._read(4) if b2 & 0x80 else None
            payload = self._read(n)
            if key:
                payload = _mask(payload, key)
            if op == 0x8:
                raise ChromeSessionError("DevTools closed the connection.")
            if op == 0x9:
                self.send_frame(0xA, payload)
                continue
            if op == 0xA:
                continue
            if op in (0x1, 0x2):
                parts, started = [payload], True
            elif op == 0x0 and started:
                parts.append(payload)
            if fin and started:
                return b"".join(parts).decode("utf-8")


def evaluate(ws_url, expression, timeout):
    """Runtime.evaluate in the target; return the CDP result object."""
    with WebSocket(ws_url, timeout) as ws:
        ws.send_text(json.dumps({"id": 1, "method": "Runtime.evaluate",
                                 "params": {"expression": expression, "returnByValue": True}}))
        while True:
            msg = json.loads(ws.recv_text())
            if msg.get("id") == 1:
                return msg


def run_js(origin, js_body, port=DEFAULT_PORT, timeout=90):
    """Execute `js_body` in the first usable tab of `origin`; return its value."""
    js = wrap_js(guard_origin(origin, js_body))
    tabs = [t for t in list_targets(port, min(timeout, 15)) if is_origin_tab(t.get("url", ""), origin)]
    last = ""
    for t in tabs:
        ws_url = t.get("webSocketDebuggerUrl")
        if not ws_url:
            last = "tab is attached to another DevTools client (close DevTools on it)"
            continue
        check_ws_url(ws_url, port)
        try:
            msg = evaluate(ws_url, js, timeout)
        except socket.timeout:
            raise ChromeSessionError(
                "Timed out after %ss. Narrow the time range or reduce --size." % timeout)
        except (OSError, ValueError, ChromeSessionError) as e:
            last = str(e)
            continue
        if "error" in msg:
            last = str(msg["error"].get("message", msg["error"]))
            continue
        value = (msg.get("result") or {}).get("result", {}).get("value")
        if isinstance(value, str) and value.startswith(MARKER):
            return parse_result(value)
        last = ((msg.get("result") or {}).get("exceptionDetails") or {}).get("text", "") or "no result"
    raise ChromeSessionError("No usable tab for %s (tab discarded or still loading? reload it). %s"
                             % (origin, last))
