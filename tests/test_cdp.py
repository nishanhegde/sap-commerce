"""Offline tests for the Chrome DevTools Protocol transport, against a fake DevTools server."""
import base64
import hashlib
import json
import os
import shutil
import socket
import struct
import sys
import tempfile
import threading
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "skills", "sap-commerce-logs", "scripts"))

import chrome_session  # noqa: E402
from chrome_session import cdp, launch  # noqa: E402
from chrome_session.common import MARKER, ChromeSessionError  # noqa: E402

ORIGIN = "https://dash-a.cloud.logs.services.eu10.hana.ondemand.com"
GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


def _read_frame(conn, buf):
    def need(n):
        while len(buf) < n:
            chunk = conn.recv(65536)
            if not chunk:
                raise EOFError
            buf.extend(chunk)
        out = bytes(buf[:n])
        del buf[:n]
        return out
    b1, b2 = need(2)
    n = b2 & 0x7F
    if n == 126:
        n = struct.unpack("!H", need(2))[0]
    elif n == 127:
        n = struct.unpack("!Q", need(8))[0]
    assert b2 & 0x80, "client frames must be masked"
    key = need(4)
    data = need(n)
    return b1 & 0x0F, bytes(c ^ key[i % 4] for i, c in enumerate(data))


def _frame(opcode, data, fin=True):
    n = len(data)
    hdr = bytearray([(0x80 if fin else 0) | opcode])
    if n < 126:
        hdr.append(n)
    elif n < 65536:
        hdr.append(126)
        hdr += struct.pack("!H", n)
    else:
        hdr.append(127)
        hdr += struct.pack("!Q", n)
    return bytes(hdr) + data


class FakeDevTools(object):
    """Serves /json/list and answers Runtime.evaluate on /devtools/page/<id>."""

    def __init__(self, pages, value_for=None, fragment=False, ping=False):
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(8)
        self.port = self.sock.getsockname()[1]
        self.pages = pages
        self.value_for = value_for or (lambda page, expr: MARKER + json.dumps({"ok": True, "value": page}))
        self.fragment, self.ping = fragment, ping
        self.expressions, self.headers = [], []
        self.version = {"Browser": "Fake", "webSocketDebuggerUrl": "ws://127.0.0.1:%d/devtools/browser/real-guid" % self.port}
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()

    def ws(self, page):
        return "ws://127.0.0.1:%d/devtools/page/%s" % (self.port, page)

    def close(self):
        self.sock.close()

    def _serve(self):
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            with conn:
                try:
                    self._handle(conn)
                except (EOFError, OSError):
                    pass

    def _handle(self, conn):
        buf = bytearray()
        while b"\r\n\r\n" not in buf:
            buf += conn.recv(65536)
        end = buf.index(b"\r\n\r\n")
        lines = bytes(buf[:end]).decode().split("\r\n")
        del buf[:end + 4]
        path = lines[0].split()[1]
        hdrs = dict((a.strip().lower(), b.strip()) for a, _, b in (l.partition(":") for l in lines[1:]))
        self.headers.append(hdrs)
        if path == "/json/list" or path == "/json/version":
            body = json.dumps(self.pages if path == "/json/list" else self.version).encode()
            conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: %d\r\n"
                         b"Connection: close\r\n\r\n%s" % (len(body), body))
            return
        page = path.rsplit("/", 1)[-1]
        accept = base64.b64encode(hashlib.sha1((hdrs["sec-websocket-key"] + GUID).encode()).digest())
        conn.sendall(b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                     b"Sec-WebSocket-Accept: " + accept + b"\r\n\r\n")
        op, data = _read_frame(conn, buf)
        msg = json.loads(data.decode())
        expr = msg["params"]["expression"]
        self.expressions.append(expr)
        value = self.value_for(page, expr)
        if self.ping:
            conn.sendall(_frame(0x9, b"hi"))
            pop, pdata = _read_frame(conn, buf)
            assert (pop, pdata) == (0xA, b"hi")
        conn.sendall(_frame(0x1, json.dumps({"method": "Runtime.consoleAPICalled", "params": {}}).encode()))
        reply = json.dumps({"id": msg["id"], "result": {"result": {"type": "string", "value": value}}}).encode()
        if self.fragment:
            half = len(reply) // 2
            conn.sendall(_frame(0x1, reply[:half], fin=False) + _frame(0x0, reply[half:]))
        else:
            conn.sendall(_frame(0x1, reply))


class CdpTest(unittest.TestCase):
    def setUp(self):
        self.servers = []

    def tearDown(self):
        for s in self.servers:
            s.close()

    def server(self, pages_fn, **kw):
        srv = FakeDevTools([], **kw)
        srv.pages = pages_fn(srv)
        self.servers.append(srv)
        return srv

    def test_lists_only_pages(self):
        srv = self.server(lambda s: [
            {"type": "page", "url": ORIGIN + "/app/home", "webSocketDebuggerUrl": s.ws("1")},
            {"type": "service_worker", "url": ORIGIN + "/sw.js"},
            {"type": "iframe", "url": "https://other.example/"}])
        self.assertEqual(cdp.list_tab_urls(srv.port), [ORIGIN + "/app/home"])

    def test_run_js_in_matching_tab_only(self):
        srv = self.server(lambda s: [
            {"type": "page", "url": ORIGIN + ".evil.example/app", "webSocketDebuggerUrl": s.ws("evil")},
            {"type": "page", "url": "https://other.hana.ondemand.com/", "webSocketDebuggerUrl": s.ws("other")},
            {"type": "page", "url": ORIGIN + "/app/discover", "webSocketDebuggerUrl": s.ws("good")}])
        self.assertEqual(cdp.run_js(ORIGIN, "return 1;", port=srv.port, timeout=10), "good")
        self.assertEqual(len(srv.expressions), 1)
        self.assertIn('location.origin!==%s' % json.dumps(ORIGIN), srv.expressions[0])
        self.assertNotIn("origin", srv.headers[-1])  # no Origin header on the WebSocket

    def test_large_fragmented_reply_and_ping(self):
        big = "x" * 70000
        srv = self.server(lambda s: [{"type": "page", "url": ORIGIN + "/", "webSocketDebuggerUrl": s.ws("1")}],
                          value_for=lambda p, e: MARKER + json.dumps({"ok": True, "value": big}),
                          fragment=True, ping=True)
        self.assertEqual(cdp.run_js(ORIGIN, "return 1;", port=srv.port, timeout=10), big)

    def test_large_expression(self):
        srv = self.server(lambda s: [{"type": "page", "url": ORIGIN + "/", "webSocketDebuggerUrl": s.ws("1")}])
        cdp.run_js(ORIGIN, "return '%s';" % ("y" * 70000), port=srv.port, timeout=10)
        self.assertIn("y" * 70000, srv.expressions[0])

    def test_js_error_in_tab(self):
        srv = self.server(lambda s: [{"type": "page", "url": ORIGIN + "/", "webSocketDebuggerUrl": s.ws("1")}],
                          value_for=lambda p, e: MARKER + json.dumps({"ok": False, "error": "boom"}))
        with self.assertRaisesRegex(ChromeSessionError, "boom"):
            cdp.run_js(ORIGIN, "return 1;", port=srv.port, timeout=10)

    def test_untagged_result_skips_tab(self):
        srv = self.server(lambda s: [{"type": "page", "url": ORIGIN + "/", "webSocketDebuggerUrl": s.ws("1")}],
                          value_for=lambda p, e: "something else")
        with self.assertRaisesRegex(ChromeSessionError, "No usable tab"):
            cdp.run_js(ORIGIN, "return 1;", port=srv.port, timeout=10)

    def test_no_tab_and_devtools_attached(self):
        srv = self.server(lambda s: [{"type": "page", "url": ORIGIN + "/"}])
        with self.assertRaisesRegex(ChromeSessionError, "another DevTools client"):
            cdp.run_js(ORIGIN, "return 1;", port=srv.port, timeout=10)

    def test_refuses_remote_websocket(self):
        srv = self.server(lambda s: [{"type": "page", "url": ORIGIN + "/",
                                      "webSocketDebuggerUrl": "ws://10.0.0.5:%d/devtools/page/1" % s.port}])
        with self.assertRaisesRegex(ChromeSessionError, "Refusing"):
            cdp.run_js(ORIGIN, "return 1;", port=srv.port, timeout=10)
        for bad in ("wss://127.0.0.1:9222/x", "ws://127.0.0.1:9333/x", "ws://evil.example:9222/x", ""):
            with self.assertRaises(ChromeSessionError):
                cdp.check_ws_url(bad, 9222)
        cdp.check_ws_url("ws://localhost:9222/devtools/page/1", 9222)

    def test_not_running(self):
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()
        with self.assertRaisesRegex(ChromeSessionError, "kibana_cli.py chrome"):
            cdp.list_tab_urls(port, timeout=2)
        self.assertFalse(cdp.is_running(port))

    def test_mask_roundtrip(self):
        data = os.urandom(1001)
        self.assertEqual(cdp._mask(cdp._mask(data, b"abcd"), b"abcd"), data)
        self.assertEqual(cdp._mask(b"", b"abcd"), b"")


class TransportChoiceTest(unittest.TestCase):
    def test_auto(self):
        self.assertEqual(chrome_session.default_transport({}, "darwin"), "applescript")
        self.assertEqual(chrome_session.default_transport({}, "linux"), "cdp")
        self.assertEqual(chrome_session.default_transport({}, "win32"), "cdp")
        self.assertEqual(chrome_session.default_transport({"SAP_COMMERCE_BROWSER": "cdp"}, "darwin"), "cdp")
        with self.assertRaises(ChromeSessionError):
            chrome_session.default_transport({"SAP_COMMERCE_BROWSER": "firefox"}, "linux")

    def test_port(self):
        self.assertIsNone(chrome_session.default_port({}))
        self.assertEqual(chrome_session.default_port({"SAP_COMMERCE_CDP_PORT": "9333"}), 9333)
        with self.assertRaises(ChromeSessionError):
            chrome_session.default_port({"SAP_COMMERCE_CDP_PORT": "abc"})

    def test_configure(self):
        try:
            chrome_session.configure("cdp", 9333)
            self.assertEqual(chrome_session.current(), ("cdp", 9333))
        finally:
            chrome_session._state.update(transport=None, port=None)


class ProfilePortTest(unittest.TestCase):
    """The DevTools port is trusted only when it matches the profile's DevToolsActivePort."""

    def setUp(self):
        self.srv = FakeDevTools([])
        self.dir = tempfile.mkdtemp()

    def tearDown(self):
        self.srv.close()
        shutil.rmtree(self.dir)

    def write(self, text):
        with open(os.path.join(self.dir, launch.ACTIVE_PORT_FILE), "w") as f:
            f.write(text)

    def test_verified(self):
        self.write("%d\n/devtools/browser/real-guid" % self.srv.port)
        self.assertEqual(launch.verified_port(self.dir), self.srv.port)
        self.assertEqual(launch.profile_port(self.dir), self.srv.port)

    def test_squatter_or_stale_file_rejected(self):
        self.write("%d\n/devtools/browser/other-guid" % self.srv.port)
        self.assertIsNone(launch.verified_port(self.dir))
        with self.assertRaisesRegex(ChromeSessionError, "kibana_cli.py chrome"):
            launch.profile_port(self.dir)

    def test_missing_or_garbage_file(self):
        self.assertIsNone(launch.verified_port(self.dir))
        for text in ("", "abc\n/devtools/browser/x", "%d\n/etc/passwd" % self.srv.port, "99999\n/devtools/browser/x"):
            self.write(text)
            self.assertIsNone(launch.verified_port(self.dir))

    def test_launch_refuses_busy_fixed_port(self):
        with self.assertRaisesRegex(ChromeSessionError, "already used by another program"):
            launch.launch(port=self.srv.port, profile=self.dir, binary="/nonexistent/chrome")

    def test_already_running(self):
        self.write("%d\n/devtools/browser/real-guid" % self.srv.port)
        self.assertIn("already running", launch.launch(profile=self.dir, binary="/nonexistent/chrome"))


class LaunchTest(unittest.TestCase):
    def test_command(self):
        cmd = launch.browser_command("/usr/bin/chrome", 9222, "/p", ["https://a.hana.ondemand.com/"])
        self.assertEqual(cmd[:3], ["/usr/bin/chrome", "--remote-debugging-port=9222", "--user-data-dir=/p"])
        self.assertEqual(cmd[-2:], ["--", "https://a.hana.ondemand.com/"])
        for bad in ("--renderer-cmd-prefix=x", "http://a.hana.ondemand.com/", "file:///etc/passwd"):
            with self.assertRaises(ChromeSessionError):
                launch.browser_command("/usr/bin/chrome", 9222, "/p", [bad])

    def test_find_browser_override_and_missing(self):
        self.assertEqual(launch.find_browser({"SAP_COMMERCE_CHROME": "/x/chrome"}), "/x/chrome")
        with self.assertRaisesRegex(ChromeSessionError, "SAP_COMMERCE_CHROME"):
            launch.find_browser({"PROGRAMFILES": "/nonexistent"}, "win32")


if __name__ == "__main__":
    unittest.main()
