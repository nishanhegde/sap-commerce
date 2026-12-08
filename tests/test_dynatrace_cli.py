"""Offline tests for the Dynatrace skill (no network, no real password store except on Windows CI)."""
import io
import json
import os
import sys
import tempfile
import unittest
import urllib.error
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "skills", "sap-commerce-dynatrace", "scripts"))

import dynatrace_cli as d  # noqa: E402
import token_store as ts  # noqa: E402
import config as projcfg  # noqa: E402

BASE = "https://emea01.cluster.observability.cloud.sap/e/ccv2-cust-abc-acme-p1"
TOKEN = "dt0c01.ABCDEFGHIJKLMNOPQRSTUVWX.0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"


def parse(*argv):
    return d.build_parser().parse_args(list(argv))


class TokenStoreTest(unittest.TestCase):
    def test_env_var_name_bound_to_env_id(self):
        self.assertEqual(ts.env_var_name(BASE), "SAP_COMMERCE_DYNATRACE_TOKEN_CCV2_CUST_ABC_ACME_P1")
        self.assertEqual(ts.env_var_name("https://abc12345.live.dynatrace.com"), "SAP_COMMERCE_DYNATRACE_TOKEN_ABC12345")

    def test_env_var_wins(self):
        tok, src = ts.get_token(BASE, environ={ts.env_var_name(BASE): TOKEN + "\n"})
        self.assertEqual(tok, TOKEN)
        self.assertIn("environment variable", src)
        self.assertNotIn(TOKEN, src)

    def test_validation(self):
        for bad in ["", "short", TOKEN + '"', TOKEN + " x", TOKEN + "\n-w evil"]:
            with self.assertRaises(ts.TokenError):
                ts.check_token(bad)
        for bad in ["http://x/e/a", 'https://x/e/a"', "https://x/e/a b", "https://u@x/e"]:
            with self.assertRaises(ts.TokenError):
                ts.check_account(bad)
        ts.check_token(TOKEN)
        ts.check_account(BASE)

    def test_keychain_token_goes_via_stdin(self):
        calls = []

        def fake_run(argv, **kw):
            calls.append((argv, kw.get("input")))
            return mock.Mock(returncode=0, stdout="", stderr="")
        with mock.patch.object(ts, "backend", return_value="keychain"), mock.patch("subprocess.run", fake_run):
            ts.set_token(BASE, TOKEN)
        argv, stdin = calls[0]
        self.assertEqual(argv, ["security", "-i"])
        self.assertNotIn(TOKEN, " ".join(argv))
        self.assertIn('-a "%s" -w "%s"' % (BASE, TOKEN), stdin)

    def test_keychain_get(self):
        def fake_run(argv, **kw):
            self.assertEqual(argv[:2], ["security", "find-generic-password"])
            self.assertIn(BASE, argv)
            return mock.Mock(returncode=0, stdout=TOKEN + "\n", stderr="")
        with mock.patch.object(ts, "backend", return_value="keychain"), mock.patch("subprocess.run", fake_run):
            self.assertEqual(ts.get_token(BASE, environ={}), (TOKEN, "macOS Keychain"))

    def test_keychain_missing(self):
        with mock.patch.object(ts, "backend", return_value="keychain"), \
                mock.patch("subprocess.run", return_value=mock.Mock(returncode=44, stdout="", stderr="")):
            self.assertEqual(ts.get_token(BASE, environ={}), (None, None))

    def test_secret_tool_token_goes_via_stdin(self):
        calls = []

        def fake_run(argv, **kw):
            calls.append((argv, kw.get("input")))
            return mock.Mock(returncode=0, stdout="", stderr="")
        with mock.patch.object(ts, "backend", return_value="secret-tool"), mock.patch("subprocess.run", fake_run):
            ts.set_token(BASE, TOKEN)
        self.assertEqual(calls[0][0][:2], ["secret-tool", "store"])
        self.assertNotIn(TOKEN, " ".join(calls[0][0]))
        self.assertEqual(calls[0][1], TOKEN)

    def test_no_store(self):
        with mock.patch.object(ts, "backend", return_value=None):
            with self.assertRaisesRegex(ts.TokenError, "SAP_COMMERCE_DYNATRACE_TOKEN_"):
                ts.set_token(BASE, TOKEN)
            self.assertEqual(ts.get_token(BASE, environ={}), (None, None))

    @unittest.skipUnless(sys.platform.startswith("win"), "Windows Credential Manager")
    def test_wincred_roundtrip(self):
        account = "https://unit-test.example/e/sap-commerce-test-%d" % os.getpid()
        try:
            self.assertEqual(ts.set_token(account, TOKEN), "Windows Credential Manager")
            self.assertEqual(ts.get_token(account, environ={}), (TOKEN, "Windows Credential Manager"))
        finally:
            self.assertTrue(ts.delete_token(account))
        self.assertEqual(ts.get_token(account, environ={}), (None, None))


class FakeResp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class FakeOpener(object):
    def __init__(self, result):
        self.result, self.requests = result, []

    def open(self, req, timeout=None):
        self.requests.append(req)
        if isinstance(self.result, Exception):
            raise self.result
        return FakeResp(json.dumps(self.result).encode())


def http_error(code, body=b""):
    return urllib.error.HTTPError(BASE, code, "x", {}, io.BytesIO(body))


class ApiTest(unittest.TestCase):
    def test_get_sends_token_only_to_base(self):
        op = FakeOpener({"problems": []})
        self.assertEqual(d.api_get(BASE, "/api/v2/problems", {"from": "now-2h"}, TOKEN, opener=op), {"problems": []})
        req = op.requests[0]
        self.assertEqual(req.get_method(), "GET")
        self.assertEqual(req.full_url, BASE + "/api/v2/problems?from=now-2h")
        self.assertEqual(req.get_header("Authorization"), "Api-Token " + TOKEN)

    def test_allow_list(self):
        for path in ["/api/v2/problems/x/close", "/api/v2/settings/objects", "/api/v1/config",
                     "/api/v2/apiTokens", "/api/v2/problems/../settings", "/api/v2/entities/x"]:
            with self.assertRaises(d.CliError, msg=path):
                d.api_get(BASE, path, {}, TOKEN, opener=FakeOpener({}))
        with self.assertRaises(d.CliError):
            d.api_get("http://x/e/a", "/api/v2/problems", {}, TOKEN, opener=FakeOpener({}))

    def test_errors_never_contain_token(self):
        body = json.dumps({"error": {"message": "Token %s is missing scope problems.read" % TOKEN}}).encode()
        for code, msg in [(401, "invalid or expired"), (403, "missing a scope"), (302, "redirect"), (500, "HTTP 500")]:
            with self.assertRaisesRegex(d.CliError, msg) as cm:
                d.api_get(BASE, "/api/v2/problems", {}, TOKEN, opener=FakeOpener(http_error(code, body)))
            self.assertNotIn(TOKEN, str(cm.exception))
        with self.assertRaisesRegex(d.CliError, "Cannot reach") as cm:
            d.api_get(BASE, "/api/v2/problems", {}, TOKEN,
                      opener=FakeOpener(urllib.error.URLError("refused " + TOKEN)))
        self.assertNotIn(TOKEN, str(cm.exception))

    def test_redirects_not_followed(self):
        self.assertIsNone(d._NoRedirect().redirect_request(None, None, 302, "", {}, "https://evil.example/"))


class SelectorTest(unittest.TestCase):
    def test_escaping(self):
        self.assertEqual(d.sel_str('a"b~c'), '"a~"b~~c"')
        args = parse("metric", "response-time", "--service", 'api"),type("HOST')
        self.assertEqual(d.entity_selector(args, args.service),
                         'type("SERVICE"),entityName.contains("api~"),type(~"HOST")')
        self.assertIsNone(d.entity_selector(parse("metric", "response-time")))  # the metric name is not a filter

    def test_entity_id_and_type_checked(self):
        self.assertEqual(d.entity_selector(parse("metric", "--entity", "SERVICE-1234ABCD5678EF90")),
                         'entityId("SERVICE-1234ABCD5678EF90")')
        with self.assertRaises(d.CliError):
            d.entity_selector(parse("metric", "--entity", 'SERVICE-1"),x'))
        with self.assertRaises(d.CliError):
            d.entity_selector(parse("entities"), "a", "SERVICE)")

    def test_times(self):
        self.assertEqual(d.time_params(parse("problems"), "2h"), {"from": "now-2h"})
        self.assertEqual(d.time_params(parse("problems", "--since", "1d"), "2h"), {"from": "now-1d"})
        self.assertEqual(d.time_params(parse("problems", "--from", "2026-01-31T10:00:00Z", "--to", "now-1h"), "2h"),
                         {"from": "2026-01-31T10:00:00Z", "to": "now-1h"})
        for argv in [("--since", "2 h"), ("--since", "1h", "--from", "now-2h"), ("--from", "yesterday&x=1")]:
            with self.assertRaises(d.CliError, msg=argv):
                d.time_params(parse("problems", *argv), "2h")

    def test_problem_selector(self):
        self.assertEqual(d.problem_selector(parse("problems", "--open", "--severity", "error")),
                         'status("OPEN"),severityLevel("ERROR")')


class EnvTest(unittest.TestCase):
    def cfg(self, envs):
        return {"projects": {"acme": {"envs": envs}}, "repoDefault": None, "sources": []}

    def test_resolve(self):
        envs = {"prod": {"code": "p1", "dynatrace": BASE + "/"}, "stage": {"code": "s1", "dynatrace": BASE.replace("p1", "s1")}}
        with mock.patch.object(projcfg, "load", return_value=self.cfg(envs)):
            args = parse("--env", "production", "problems")
            self.assertEqual(d.resolve_env(args), BASE)
            self.assertEqual(args.env_desc, "PROJECT=acme ENV=prod (p1)")
            self.assertEqual(d.resolve_env(parse("--env", "s1", "problems")), BASE.replace("p1", "s1"))
            with self.assertRaisesRegex(d.CliError, "Several environments"):
                d.resolve_env(parse("problems"))
            with self.assertRaisesRegex(d.CliError, "no dynatrace URL"):
                d.resolve_env(parse("--env", "dev", "problems"))
        with mock.patch.object(projcfg, "load", return_value=self.cfg({"prod": {"code": "p1"}})):
            with self.assertRaisesRegex(d.CliError, 'No environment has a "dynatrace"'):
                d.resolve_env(parse("problems"))

    def test_missing_token_message(self):
        envs = {"prod": {"code": "p1", "dynatrace": BASE}}
        with mock.patch.object(projcfg, "load", return_value=self.cfg(envs)), \
                mock.patch.object(ts, "get_token", return_value=(None, None)):
            with self.assertRaisesRegex(d.CliError, "token set"):
                d.get(parse("problems"), "/api/v2/problems", {})

    def test_repo_file_hosts(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.makedirs(os.path.join(tmp, ".claude"))
            path = os.path.join(tmp, ".claude", "sap-commerce.json")
            for url, ok in [(BASE, True), ("https://abc.live.dynatrace.com", True), ("https://evil.example/e/x", False)]:
                with open(path, "w") as f:
                    json.dump({"project": "a", "envs": {"prod": {"dynatrace": url}}}, f)
                if ok:
                    projcfg.load(cwd=tmp, user_path=os.path.join(tmp, "none.json"))
                else:
                    with self.assertRaisesRegex(projcfg.ConfigError, "user file"):
                        projcfg.load(cwd=tmp, user_path=os.path.join(tmp, "none.json"))
            user = os.path.join(tmp, "user.json")
            with open(user, "w") as f:
                json.dump({"projects": {"a": {"envs": {"prod": {"dynatrace": "https://dt.acme.example/e/x"}}}}}, f)
            os.remove(path)
            self.assertEqual(projcfg.load(cwd=tmp, user_path=user)["projects"]["a"]["envs"]["prod"]["dynatrace"],
                             "https://dt.acme.example/e/x")


class OutputTest(unittest.TestCase):
    def run_cmd(self, argv, response):
        out = io.StringIO()
        with mock.patch.object(d, "get", return_value=response) as g, mock.patch("sys.stdout", out):
            args = parse(*argv)
            args.env_desc = "ENV=prod (p1)"
            args.fn(args)
        return out.getvalue(), g

    def test_problems(self):
        resp = {"totalCount": 1, "problems": [{
            "displayId": "P-1", "status": "OPEN", "severityLevel": "ERROR", "impactLevel": "SERVICES",
            "startTime": 1765180800000, "endTime": -1, "title": "Failure rate increase",
            "affectedEntities": [{"name": "api"}], "rootCauseEntity": {"name": "api"}}]}
        text, g = self.run_cmd(["problems", "--open"], resp)
        self.assertIn("P-1      OPEN    ERROR/SERVICES 2025-12-08 08:00Z → open  Failure rate increase", text)
        self.assertIn("affected: api  root cause: api", text)
        self.assertEqual(g.call_args[0][2]["problemSelector"], 'status("OPEN")')

    def test_metric_converts_response_time(self):
        resp = {"result": [{"metricId": "x", "data": [{"dimensionMap": {"dt.entity.service.name": "api",
                                                                        "dt.entity.service": "SERVICE-1"},
                                                       "timestamps": [1, 2], "values": [1000, None]}]}]}
        text, g = self.run_cmd(["metric", "response-time", "--service", "api"], resp)
        self.assertIn("api: min 1.00  avg 1.00  max 1.00  last 1.00  (1 points)", text)
        self.assertEqual(g.call_args[0][2]["metricSelector"], "builtin:service.response.time:names")

    def test_metric_no_data(self):
        text, _ = self.run_cmd(["metric", "throughput", "--entity", "SERVICE-1234ABCD5678EF90"],
                               {"result": [{"metricId": "x", "data": []}]})
        self.assertIn("no data in this window", text)

    def test_metric_needs_entity(self):
        with self.assertRaisesRegex(d.CliError, "--service"):
            self.run_cmd(["metric", "response-time"], {})


class TokenSetTest(unittest.TestCase):
    CFG = {"projects": {"a": {"envs": {"prod": {"code": "p1", "dynatrace": BASE}}}}, "repoDefault": None, "sources": []}

    def test_without_terminal_uses_dialog_and_never_prints_token(self):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(projcfg, "load", return_value=self.CFG), \
                mock.patch("sys.stdin", io.StringIO("")), mock.patch("sys.stdout", out), mock.patch("sys.stderr", err), \
                mock.patch.object(ts, "ask_token", return_value=TOKEN) as ask, \
                mock.patch.object(ts, "set_token", return_value="macOS Keychain") as store:
            self.assertEqual(d.main(["token", "set"]), 0)
        ask.assert_called_once()
        store.assert_called_once_with(BASE, TOKEN)
        self.assertNotIn(TOKEN, out.getvalue() + err.getvalue())
        self.assertIn("Stored in macOS Keychain", out.getvalue())

    def test_dialog_cancelled(self):
        err = io.StringIO()
        with mock.patch.object(projcfg, "load", return_value=self.CFG), mock.patch("sys.stdin", io.StringIO("")), \
                mock.patch("sys.stdout", io.StringIO()), mock.patch("sys.stderr", err), \
                mock.patch.object(ts, "_dialog_command", return_value=["dialog"]), \
                mock.patch("subprocess.run", return_value=mock.Mock(returncode=1, stdout="", stderr="User canceled")), \
                mock.patch.object(ts, "set_token") as store:
            self.assertEqual(d.main(["token", "set"]), 2)
        store.assert_not_called()
        self.assertIn("cancelled", err.getvalue())

    def test_dialog_scripts_are_fixed_text(self):
        evil = "prod\u2019; Remove-Item C:\\x; \u2018\" & do shell script \"rm -rf ~\" & \""
        for platform in ("darwin", "win32"):
            argv = ts._dialog_command(evil, platform)
            self.assertNotIn(evil, " ".join(argv), platform)
            self.assertNotIn("Remove-Item", " ".join(argv), platform)
            self.assertIn(ts._MSG_VAR, argv[-1])
        self.assertIn("with hidden answer", ts._dialog_command("x", "darwin")[2])
        self.assertIn("Get-Credential", ts._dialog_command("x", "win32")[-1])
        zenity = mock.patch("shutil.which", side_effect=lambda n: "/usr/bin/zenity" if n == "zenity" else None)
        with zenity, mock.patch.dict(os.environ, {"DISPLAY": ":0"}):
            self.assertEqual(ts._dialog_command("x", "linux")[:2], ["zenity", "--password"])
        with mock.patch("shutil.which", return_value=None), mock.patch.dict(os.environ, {"DISPLAY": ":0"}):
            self.assertIsNone(ts._dialog_command("x", "linux"))
        headless = {k: v for k, v in os.environ.items() if k not in ("DISPLAY", "WAYLAND_DISPLAY")}
        with mock.patch("shutil.which", return_value="/usr/bin/zenity"), mock.patch.dict(os.environ, headless, clear=True):
            self.assertIsNone(ts._dialog_command("x", "linux"))
            with self.assertRaisesRegex(ts.TokenError, "no screen"):
                ts.ask_token("x", "linux")

    def test_message_passed_in_environment(self):
        with mock.patch("subprocess.run", return_value=mock.Mock(returncode=0, stdout=TOKEN, stderr="")) as run:
            ts.ask_token("token for prod\u2019", "win32")
        self.assertEqual(run.call_args[1]["env"][ts._MSG_VAR], "token for prod\u2019")
        self.assertNotIn("prod\u2019", " ".join(run.call_args[0][0]))

    def test_dialog_output_is_returned_not_printed(self):
        with mock.patch("subprocess.run", return_value=mock.Mock(returncode=0, stdout=TOKEN + "\n", stderr="")):
            self.assertEqual(ts.ask_token("x", "darwin"), TOKEN)


if __name__ == "__main__":
    unittest.main()
