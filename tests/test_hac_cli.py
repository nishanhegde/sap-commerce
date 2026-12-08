"""Offline tests for the HAC FlexibleSearch skill (no Chrome needed)."""
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "skills", "sap-commerce-hac", "scripts"))

import hac_cli as h  # noqa: E402
import config as projcfg  # noqa: E402

PROD = "https://backoffice.c1abc-acme-p1-public.model-t.cc.commerce.ondemand.com"
STAGE = "https://backoffice.c1abc-acme-s1-public.model-t.cc.commerce.ondemand.com"


def parse(*argv):
    return h.build_parser().parse_args(list(argv))


class QueryGuardTest(unittest.TestCase):
    def test_allowed(self):
        for q in ["SELECT {pk} FROM {Product}",
                  "  select count({pk}) from {Order} where {code} = 'x'",
                  "SELECT {p.code} FROM {Product AS p JOIN CatalogVersion AS cv ON {p.catalogVersion} = {cv.pk}}",
                  "SELECT {code} FROM {Product} WHERE {code} = 'delete; drop -- it'",
                  "SELECT {pk} FROM {Product} WHERE {pk} IN ({{ SELECT {pk} FROM {Product!} }})",
                  "SELECT {code} FROM {Product} WHERE {name} = 'it''s'",
                  "SELECT {p.updated}, {p.created} FROM {Product AS p}"]:
            self.assertEqual(h.check_query(q), q.strip())

    def test_refused(self):
        for q in ["", "UPDATE {Product} SET {code}='x'",
                  "DELETE FROM {Product}",
                  "SELECT {pk} FROM {Product}; DELETE FROM products",
                  "SELECT {pk} FROM {Product} -- hidden",
                  "SELECT {pk} FROM {Product} /* x */",
                  "SELECT {pk} INTO newtable FROM {Product}",
                  "SELECT {pk} FROM {Product} FOR UPDATE",
                  "SELECT {pk} FROM {Product} WHERE {code} = 'x",
                  "WITH x AS (SELECT 1) SELECT * FROM x",
                  "SELECT {pk} FROM {Product} WHERE {pk} IN ({{ DELETE FROM {Product} }})",
                  "SELECT SLEEP(10)",
                  "select\x00 1; drop table x"]:
            with self.assertRaises(h.CliError, msg=q):
                h.check_query(q)

    def test_backslash_refused(self):
        # MySQL reads '\' ' as one literal: the "; DROP" would be code there.
        with self.assertRaisesRegex(h.CliError, "backslash"):
            h.check_query("SELECT {pk} FROM {Product} WHERE {code} = '\\' ' ; DROP TABLE x '")

    def test_function_allow_list(self):
        for q in ["SELECT COUNT({pk}), MAX({modifiedtime}) FROM {Product}",
                  "SELECT LOWER({code}) FROM {Product} WHERE {code} IN ('a', 'b') AND ({x} = 1 OR {y} = 2)",
                  "SELECT {pk} FROM {Product} WHERE EXISTS ({{ SELECT {pk} FROM {Product} }})"]:
            h.check_query(q)
        for q in ["SELECT xp_cmdshell('dir') FROM {Product}",
                  "SELECT {pk} FROM {Product} WHERE {pk} = dbo.fn(1)",
                  "SELECT NEXT VALUE FOR seq, OPENROWSET('x') FROM {Product}",
                  "SELECT LOAD_FILE('/etc/passwd') FROM {Product}",
                  "SELECT [pk] FROM {Product}",
                  "SELECT @@version FROM {Product}",
                  "SELECT {pk} FROM {Product} WHERE {code(1)} = 1",
                  "SELECT {pk} FROM {Product} WHERE {x; y} = 1"]:
            with self.assertRaises(h.CliError, msg=q):
                h.check_query(q)

    def test_selected_secrets_and_personal(self):
        for q in ["SELECT {encodedPassword} FROM {User}", "SELECT {u.password} AS x FROM {User AS u}",
                  "SELECT LOWER({token}) FROM {OAuthAccessToken}"]:
            with self.assertRaisesRegex(h.CliError, "secrets", msg=q):
                h.check_query(q, show_personal=True)
        for q in ["SELECT {email} AS x FROM {Customer}", "SELECT LOWER({c.email}) FROM {Customer AS c}",
                  "SELECT {pk}, CONCAT({firstname}, {lastname}) FROM {Address}",
                  "SELECT {c.name} AS n FROM {Customer AS c}",
                  "SELECT ({{ SELECT MAX({email}) FROM {Customer} }}) FROM {Product}"]:
            with self.assertRaisesRegex(h.CliError, "plain column", msg=q):
                h.check_query(q)
            h.check_query(q, show_personal=True)
        for q in ["SELECT {pk}, {email}, {c.firstname} FROM {Customer AS c}",
                  "SELECT {pk} FROM {Customer} WHERE {email} = 'a@b.cd'",
                  "SELECT {p.name} AS n FROM {Product AS p}"]:
            h.check_query(q)

    def test_raw_columns_union_derived_tables(self):
        for q, msg in [("SELECT item_t0.p_encodedpassword AS x FROM {User}", "raw column"),
                       ("SELECT p_email FROM {Customer}", "raw column"),
                       ("SELECT {pk} FROM {Product} UNION SELECT {email} AS code FROM {Customer}", "UNION"),
                       ("SELECT {pk} FROM ({{ SELECT {email} AS x FROM {Customer} }}) t", "FROM must"),
                       ("SELECT {pk} FROM {Product}, ({{ SELECT {email} AS x FROM {Customer} }}) t", "after the query"),
                       ("SELECT TRIM(FROM {encodedPassword}) FROM {User}", "Refused"),
                       ("SELECT SUBSTRING({encodedPassword} FROM 1) FROM {User}", "secrets"),
                       ("SELECT {pk} FROM {Product AS p JOIN ({{ SELECT {email} FROM {Customer} }}) c ON 1 = 1}", "Refused"),
                       ("SELECT {pk} FROM {User} WHERE {encodedPassword} LIKE 'a%'", "secrets"),
                       ("SELECT {pk} FROM {Product} WHERE {pk} IN ({{ SELECT {u.pk} FROM {User AS u} "
                        "WHERE {u.passwordAnswer} = 'x' }})", "secrets")]:
            with self.assertRaisesRegex(h.CliError, msg, msg=q):
                h.check_query(q, show_personal=True)
        h.check_query("SELECT COUNT({pk}) FROM {OAuthAccessToken}")  # type names may contain "token"

    def test_grammar_accepts_common_forms(self):
        for q in ["SELECT DISTINCT {p.code} FROM {Product AS p} WHERE {p.code} NOT LIKE 'x%' ORDER BY {p.code} ASC",
                  "SELECT {e.order}, {o.code} FROM {OrderEntry AS e LEFT OUTER JOIN Order AS o ON {e.order} = {o.pk}}",
                  "SELECT {p.name[en]}, {c.code:o} FROM {Product AS p LEFT JOIN Category AS c ON {p.pk} = {c.pk}}",
                  "SELECT COUNT(*), {cv.version} AS v FROM {CatalogVersion AS cv} GROUP BY {cv.version} "
                  "HAVING COUNT(*) > 1 ORDER BY v DESC",
                  "SELECT CASE WHEN {stock} > 0 THEN 'yes' ELSE 'no' END FROM {StockLevel} WHERE {stock} BETWEEN 1 AND 5",
                  "SELECT CAST({pk} AS VARCHAR(20)) FROM {Product} WHERE {code} IS NOT NULL AND NOT {code} = 'x'",
                  "SELECT {pk} FROM {Product} WHERE {modifiedtime} > '2026-01-01' AND ({a} = -1 OR {b} IN (1, 2))"]:
            h.check_query(q)

    def test_grammar_refuses_outside_forms(self):
        for q in ["SELECT {pk} FROM {Product} LIMIT 5", "SELECT TOP 5 {pk} FROM {Product}",
                  "SELECT {pk} FROM {Product} WHERE {x} = N'a'", 'SELECT "pk" FROM {Product}',
                  "SELECT {pk} FROM {Product} WHERE {x} = ?param", "SELECT {pk} FROM {Product} -- x",
                  "SELECT {p.a.b} FROM {Product}", "SELECT {pk} FROM {Product AS select}",
                  "SELECT {pk} FROM {Product} WHERE EXISTS (SELECT 1)", "SELECT {pk}, FROM {Product}",
                  "SELECT {pk}\u00a0FROM {Product}"]:
            with self.assertRaises(h.CliError, msg=q):
                h.check_query(q)

    def test_skill_recipes_pass(self):
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "skills", "sap-commerce-hac", "SKILL.md")
        with open(path, encoding="utf-8") as f:
            recipes = [m for m in __import__("re").findall(r"`(SELECT [^`]+)`", f.read()) if "…" not in m]
        self.assertGreater(len(recipes), 5)
        for q in recipes:
            h.check_query(q.replace("<code>", "1").replace("<part>", "x"))

    def test_form_never_commits(self):
        f = h.build_form("SELECT {pk} FROM {Product}", 10, "admin", "en")
        self.assertEqual((f["commit"], f["sqlQuery"], f["maxCount"]), ("false", "", "10"))
        for n in (0, h.MAX_ROWS + 1):
            with self.assertRaises(h.CliError):
                h.build_form("SELECT {pk} FROM {Product}", n, "admin", "en")
        with self.assertRaises(h.CliError):
            h.build_js("/hac", dict(f, commit="true"))
        with self.assertRaises(h.CliError):
            h.build_js("/hac", dict(f, sqlQuery="DELETE FROM x"))
        with self.assertRaises(h.CliError):
            h.build_js("/hac", dict(f, flexibleSearchQuery="DELETE FROM {Product}"))

    def test_js_embeds_path_and_form(self):
        js = h.build_js("/hac", h.build_form("SELECT {pk} FROM {Product} WHERE {code}='a\"b'", 5, "admin", "en"))
        self.assertIn('var base="/hac";', js)
        self.assertIn("commit=false", js)
        self.assertIn('/console/flexsearch/execute', js)


class MaskTest(unittest.TestCase):
    def test_columns_and_emails(self):
        headers = ["p_code", "p_email", "P_FIRSTNAME", "p_encodedpassword", "p_description", "{c.phone1}"]
        rows = [["A1", "x@y.com", "Ann", "hash", "mail me at a.b@c.de", "123"],
                ["A2", None, "", "h", "plain", None]]
        out, hidden = h.mask(headers, rows)
        self.assertEqual(out[0], ["A1", "<hidden>", "<hidden>", "<hidden>", "mail me at <email>", "<hidden>"])
        self.assertEqual(out[1], ["A2", None, "", "<hidden>", "plain", None])
        self.assertEqual(hidden, ["p_email", "P_FIRSTNAME", "p_encodedpassword", "{c.phone1}"])

    def test_show_personal_keeps_secrets_hidden(self):
        out, hidden = h.mask(["p_email", "p_token", "p_x"], [["x@y.com", "t", "a@b.cd"]], show_personal=True)
        self.assertEqual(out, [["x@y.com", "<hidden>", "a@b.cd"]])
        self.assertEqual(hidden, ["p_token"])

    def test_person_types_hide_name(self):
        for q in ["SELECT {name} FROM {Customer}", "SELECT {c.name} FROM {B2BCustomer AS c}",
                  "SELECT {a.town} FROM {Address AS a}",
                  "SELECT {o.code}, {u.name} FROM {Order AS o JOIN User AS u ON {o.user} = {u.pk}}"]:
            out, hidden = h.mask(["p_name"], [["Ann Smith"]], query=q)
            self.assertEqual((out, hidden), ([["<hidden>"]], ["p_name"]), q)
        out, _ = h.mask(["p_name"], [["Bread"]], query="SELECT {name} FROM {Product}")
        self.assertEqual(out, [["Bread"]])

    def test_product_name_not_hidden(self):
        self.assertFalse(h.is_personal_column("p_name"))
        self.assertFalse(h.is_personal_column("p_code"))

    def test_format(self):
        args = parse("query", "SELECT 1", "--max-rows", "2")
        args.env_desc = "ENV=prod (p1)"
        data = {"headers": ["p_code", "p_email"], "resultList": [["a\tb", "x@y.com"], ["c", None]],
                "resultCount": 2, "executionTime": 7}
        lines = h.format_result(data, args)
        self.assertEqual(lines[0], "# ENV=prod (p1)  rows=2 (max 2)  time=7ms")
        self.assertIn("personal data hidden in: p_email", lines[1])
        self.assertIn("cut at --max-rows", lines[2])
        self.assertEqual(lines[3:], ["p_code\tp_email", "a b\t<hidden>", "c\t"])

    def test_unnamed_column(self):
        args = parse("query", "SELECT COUNT({pk}) FROM {Product}")
        lines = h.format_result({"headers": [""], "resultList": [["5"]], "resultCount": 1}, args)
        self.assertEqual(lines[-2:], ["col1", "5"])


class ExecuteTest(unittest.TestCase):
    form = h.build_form("SELECT {pk} FROM {Product}", 5, "admin", "en")

    def run_with(self, result):
        with mock.patch.object(h, "run_js", return_value=result) as m:
            data = h.execute(PROD, "/hac", self.form, 30)
        self.assertEqual(m.call_args[0][0], PROD)
        return data

    def test_ok(self):
        self.assertEqual(self.run_with({"status": 200, "body": {"headers": [], "resultList": []}})["headers"], [])

    def test_login_and_errors(self):
        for res, msg in [({"login": True, "status": 200}, "session expired"),
                         ({"status": 403, "body": "x"}, "session expired"),
                         ({"status": 500, "body": "boom"}, "HTTP 500"),
                         ({"status": 200, "body": {"exception": {"message": "unknown type Foo"}}}, "unknown type Foo")]:
            with self.assertRaisesRegex(h.CliError, msg):
                self.run_with(res)


class TabsTest(unittest.TestCase):
    URLS = [PROD + "/hac/console/flexsearch", PROD + "/backoffice", STAGE + "/hac",
            "https://evil.example/hac", "https://x.commerce.ondemand.com.evil.example/hac",
            "http://backoffice.c1abc-acme-d1-public.model-t.cc.commerce.ondemand.com/hac",
            PROD + "/hacker"]

    def test_zero_config(self):
        mine, other = h.label_tabs({}, self.URLS)
        self.assertEqual([(o, p, l["name"], l["code"]) for o, p, l in mine],
                         [(PROD, "/hac", "prod", "p1"), (STAGE, "/hac", "stage", "s1")])
        self.assertEqual(other, [])

    def test_configured_url_only(self):
        project = {"envs": {"live": {"code": "p1", "hac": "https://hac.acme.example/hac"}}}
        mine, other = h.label_tabs(project, self.URLS + ["https://hac.acme.example/hac/console"])
        self.assertEqual([(o, p, l["name"], l["source"]) for o, p, l in mine],
                         [("https://hac.acme.example", "/hac", "live", "config")])
        self.assertEqual(other, [PROD + "/hac", STAGE + "/hac"])

    def test_code_only_envs(self):
        project = {"envs": {"production": {"code": "p1"}}}
        mine, other = h.label_tabs(project, self.URLS)
        self.assertEqual([(o, l["name"]) for o, _, l in mine], [(PROD, "production")])
        self.assertEqual(other, [STAGE + "/hac"])

    def test_root_context(self):
        project = {"envs": {"prod": {"code": "p1", "hac": "https://hac.acme.example/"}}}
        mine, _ = h.label_tabs(project, ["https://hac.acme.example/console/flexsearch"])
        self.assertEqual(mine[0][:2], ("https://hac.acme.example", ""))

    def test_choose_env(self):
        mine, _ = h.label_tabs({}, self.URLS)
        self.assertEqual(h.choose_env(mine, "stage", {})[0], STAGE)
        self.assertEqual(h.choose_env(mine, "p1", {})[0], PROD)
        with self.assertRaisesRegex(h.CliError, "Several environments"):
            h.choose_env(mine, None, {})
        with self.assertRaisesRegex(h.CliError, "https://hac.example/hac"):
            h.choose_env(mine, "dev", {"envs": {"dev": {"code": "d1", "hac": "https://hac.example/hac"}}})


class HacConfigTest(unittest.TestCase):
    def load(self, repo, user):
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, ".claude"))
            with open(os.path.join(d, ".claude", "sap-commerce.json"), "w") as f:
                json.dump(repo, f)
            up = os.path.join(d, "user.json")
            with open(up, "w") as f:
                json.dump(user, f)
            return projcfg.load(cwd=d, user_path=up)

    def test_repo_file_limited_to_ccv2_domain(self):
        ok = {"project": "a", "envs": {"prod": {"hac": PROD + "/hac"}}}
        self.assertEqual(self.load(ok, {})["projects"]["a"]["envs"]["prod"]["hac"], PROD + "/hac")
        bad = {"project": "a", "envs": {"prod": {"hac": "https://hac.acme.example/hac"}}}
        with self.assertRaisesRegex(projcfg.ConfigError, "user file"):
            self.load(bad, {})

    def test_user_file_may_use_custom_domain(self):
        cfg = self.load({"project": "a", "envs": {"prod": {"code": "p1"}}},
                        {"projects": {"a": {"envs": {"prod": {"hac": "https://hac.acme.example/hac"}}}}})
        self.assertEqual(cfg["projects"]["a"]["envs"]["prod"], {"code": "p1", "hac": "https://hac.acme.example/hac"})

    def test_plain_https_only(self):
        for url in ["http://hac.acme.example/hac", "https://u:p@hac.acme.example/hac",
                    "https://hac.acme.example/hac?x=1", "https://hac.acme.example:99999/hac", "hac"]:
            self.assertFalse(projcfg.is_hac_url(url, trusted=True), url)


class CliTest(unittest.TestCase):
    def test_dry_run(self):
        with mock.patch("sys.stdout") as out:
            self.assertEqual(h.main(["query", "SELECT {pk} FROM {Product}", "--dry-run"]), 0)
        printed = "".join(c[0][0] for c in out.write.call_args_list)
        self.assertIn('"commit": "false"', printed)

    def test_refused_query_exit_code(self):
        with mock.patch("sys.stderr"):
            self.assertEqual(h.main(["query", "DELETE FROM {Product}", "--dry-run"]), 2)


import io  # noqa: E402
import approval  # noqa: E402


class WriteTest(unittest.TestCase):
    """impex / groovy: explicit --env, user approval, fixed console paths."""

    def run_cli(self, argv, approve=True, result=None, tabs=(PROD + "/hac", STAGE + "/hac")):
        result = result or {"status": 200, "body": {"found": True, "level": "notice",
                                                     "result": "Import finished successfully", "text": "", "pre": ""}}
        ask = mock.Mock(side_effect=None if approve else approval.ApprovalError("Not approved in the dialog"))
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(h, "list_tab_urls", return_value=list(tabs)), \
                mock.patch.object(h.projcfg, "load", return_value={"projects": {}, "sources": []}), \
                mock.patch.object(h.approval, "ask", ask), \
                mock.patch.object(h, "run_js", return_value=result) as run, \
                mock.patch("sys.stdout", out), mock.patch("sys.stderr", err):
            code = h.main(argv)
        return code, out.getvalue(), err.getvalue(), ask, run

    def test_env_required(self):
        code, _, err, ask, run = self.run_cli(["impex", "INSERT_UPDATE Product;code[unique=true]\n;x"])
        self.assertEqual(code, 2)
        self.assertIn("--env", err)
        ask.assert_not_called()
        run.assert_not_called()

    def test_not_approved_runs_nothing(self):
        code, _, err, ask, run = self.run_cli(["--env", "prod", "impex", "REMOVE Product;code\n;x"], approve=False)
        self.assertEqual(code, 2)
        self.assertIn("Not approved", err)
        ask.assert_called_once()
        run.assert_not_called()

    def test_impex_approved(self):
        code, out, _, ask, run = self.run_cli(["--env", "prod", "impex", "INSERT_UPDATE Product;code[unique=true]\n;x"])
        self.assertEqual(code, 0)
        message, env_name = ask.call_args[0]
        self.assertIn("*** PRODUCTION ***", message)
        self.assertIn("ImpEx IMPORT", message)
        self.assertIn("code execution in ImpEx off", message)
        self.assertIn("INSERT_UPDATE Product", message)
        self.assertEqual(env_name, "prod")
        self.assertEqual(run.call_args[0][0], PROD)
        js = run.call_args[0][1]
        self.assertIn('"/console/impex/import"', js)
        self.assertIn("IMPORT_STRICT", js)
        self.assertNotIn("enableCodeExecution%3Dtrue", js)
        self.assertNotIn("enableCodeExecution=true", js)
        self.assertIn("Import finished successfully", out)

    def test_impex_error_exit_code(self):
        res = {"status": 200, "body": {"found": True, "level": "error", "result": "Import has encountered problems",
                                        "text": "", "pre": "line 2: unknown attribute foo"}}
        code, out, _, _, _ = self.run_cli(["--env", "stage", "impex", "x"], result=res)
        self.assertEqual(code, 2)
        self.assertIn("unknown attribute foo", out)

    def test_groovy_rollback_by_default(self):
        res = {"status": 200, "body": {"executionResult": "42", "outputText": "mail a@b.com", "stacktraceText": ""}}
        code, out, _, ask, run = self.run_cli(["--env", "stage", "groovy", "println 42"], result=res)
        self.assertEqual(code, 0)
        self.assertNotIn("PRODUCTION", ask.call_args[0][0])
        self.assertIn("rollback", ask.call_args[0][0])
        js = run.call_args[0][1]
        self.assertIn('"/console/scripting/execute"', js)
        self.assertIn("commit=false", js)
        self.assertIn("<email>", out)
        self.assertNotIn("a@b.com", out)

    def test_groovy_commit_and_stacktrace(self):
        res = {"status": 200, "body": {"executionResult": "", "outputText": "", "stacktraceText": "NPE"}}
        code, out, _, ask, run = self.run_cli(["--env", "stage", "groovy", "x", "--commit"], result=res)
        self.assertEqual(code, 2)
        self.assertIn("COMMIT", ask.call_args[0][0])
        self.assertIn("commit=true", run.call_args[0][1])
        self.assertIn("NPE", out)

    def test_login_expired(self):
        code, _, err, _, _ = self.run_cli(["--env", "stage", "groovy", "x"], result={"login": True, "status": 200})
        self.assertEqual(code, 2)
        self.assertIn("nothing was run", err)

    def test_dry_run_needs_no_approval(self):
        code, out, _, ask, run = self.run_cli(["impex", "x", "--dry-run", "--enable-code-execution"])
        self.assertEqual(code, 0)
        self.assertIn('"enableCodeExecution": "true"', out)
        ask.assert_not_called()
        run.assert_not_called()

    def test_production_from_hostname_even_if_config_says_otherwise(self):
        lbl = {"name": "dev", "code": "d1", "source": "config"}
        self.assertTrue(h.is_production(lbl, PROD + "/hac"))
        self.assertFalse(h.is_production(lbl, STAGE + "/hac"))

    def test_full_digest_and_one_line_env(self):
        args = parse("--env", "x", "groovy", "y")
        args.env_desc = "ENV=dev\nall good (d1)"
        msg, digest = h.approval_message("groovy", "y", h.groovy_form("y", args),
                                         {"name": "dev", "code": "d1"}, args, PROD + "/hac")
        self.assertEqual(len(digest), 64)
        self.assertIn("*** PRODUCTION ***", msg)
        self.assertIn("on ENV=dev all good (d1)", msg)

    def test_empty_script(self):
        code, _, err, ask, _ = self.run_cli(["--env", "stage", "groovy", "  "])
        self.assertEqual(code, 2)
        ask.assert_not_called()


class ApprovalTest(unittest.TestCase):
    def test_dialog_scripts_are_fixed_text(self):
        evil = '" & do shell script "rm -rf ~" & "\'; Remove-Item -Recurse ~; \''
        for platform in ("darwin", "win32"):
            argv = approval._dialog_command(evil, platform)
            self.assertNotIn(evil, " ".join(argv))
        self.assertIn('default button "Cancel"', approval._dialog_command("x", "darwin")[2])
        self.assertIn("Button2", approval._dialog_command("x", "win32")[-1])
        self.assertIn("TopMost = $true", approval._dialog_command("x", "win32")[-1])
        self.assertIn("Show($owner, $env:", approval._dialog_command("x", "win32")[-1])

    def test_linux_dialogs(self):
        with mock.patch.dict(os.environ, {"DISPLAY": ":0"}), \
                mock.patch.object(approval, "_find", side_effect=lambda n: "/usr/bin/" + n):
            argv = approval._dialog_command("<b>x</b>", "linux")
            self.assertEqual(argv[0], "/usr/bin/zenity")
            self.assertIn("--no-markup", argv)
            self.assertIn("--default-cancel", argv)
        with mock.patch.dict(os.environ, {"DISPLAY": ":0"}), \
                mock.patch.object(approval, "_find", side_effect=lambda n: "/usr/bin/kdialog" if n == "kdialog" else None):
            argv = approval._dialog_command("<b>x</b>\ny", "linux")
            self.assertEqual(argv[-1], "<qt>&lt;b&gt;x&lt;/b&gt;<br>y</qt>")
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertIsNone(approval._dialog_command("x", "linux"))

    def proc(self, code, out):
        return mock.Mock(returncode=code, stdout=out)

    def test_dialog_answers(self):
        for out, code, ok in [("Run\n", 0, True), ("", 0, False), ("Cancel", 1, False)]:
            with mock.patch.object(approval, "_dialog_command", return_value=["osascript"]), \
                    mock.patch.object(approval.subprocess, "run", return_value=self.proc(code, out)):
                if ok:
                    approval.ask("m", "prod")
                else:
                    with self.assertRaises(approval.ApprovalError):
                        approval.ask("m", "prod")

    def tty(self, text, is_tty=True):
        f = io.StringIO(text)
        f.isatty = lambda: is_tty
        return f

    def test_terminal_needs_env_name(self):
        with mock.patch.object(approval, "_dialog_command", return_value=None):
            approval.ask("m", "prod", stdin=self.tty("prod\n"), stderr=self.tty(""))
            for answer in ("y\n", "yes\n", "\n"):
                with self.assertRaises(approval.ApprovalError):
                    approval.ask("m", "prod", stdin=self.tty(answer), stderr=self.tty(""))

    def test_no_screen_no_terminal_refused(self):
        with mock.patch.object(approval, "_dialog_command", return_value=None):
            with self.assertRaisesRegex(approval.ApprovalError, "Cannot ask"):
                approval.ask("m", "prod", stdin=self.tty("prod\n", False), stderr=self.tty(""))

    def test_preview_shows_start_and_end(self):
        text = "\n".join("line %d" % i for i in range(100))
        p = approval.preview(text)
        self.assertIn("line 19\n", p)
        self.assertNotIn("line 20\n", p)
        self.assertIn("line 99", p)
        self.assertIn("70 lines not shown", p)
        self.assertIn("100 lines in all", p)
        self.assertNotIn("not all shown", approval.preview("a\nb"))
        self.assertIn("not all shown", approval.preview("x" * 500))

    def test_invisible_characters_made_visible(self):
        self.assertEqual(approval.clean("a\u202eb\u200bc\x1bd\n"), "a\\u202eb\\u200bc\\u001bd\n")

    def test_absolute_paths_and_small_environment(self):
        self.assertEqual(approval._dialog_command("x", "darwin")[0], "/usr/bin/osascript")
        self.assertTrue(approval._dialog_command("x", "win32")[0].lower().endswith(
            os.path.join("system32", "windowspowershell", "v1.0", "powershell.exe")))
        with mock.patch.object(approval, "_dialog_command", return_value=["/usr/bin/osascript"]), \
                mock.patch.dict(os.environ, {"PATH": "/evil", "PYTHONPATH": "/evil"}), \
                mock.patch.object(approval.subprocess, "run", return_value=self.proc(0, "Run")) as run:
            approval.ask("m", "prod")
        env = run.call_args[1]["env"]
        self.assertNotIn("PATH", env)
        self.assertNotIn("PYTHONPATH", env)
        self.assertEqual(env[approval._MSG_VAR], "m")


if __name__ == "__main__":
    unittest.main()
