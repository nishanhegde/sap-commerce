"""Offline tests for argument, query and path logic (no Chrome needed)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "skills", "sap-commerce-logs", "scripts"))

import kibana_cli as k  # noqa: E402
import envs  # noqa: E402
import config as projcfg  # noqa: E402
import json  # noqa: E402
import tempfile  # noqa: E402
from chrome_session.applescript import classify_error, guard_origin, wrap_js, MARKER  # noqa: E402
from chrome_session.tabs import matching_origins, pick_origin, ChromeSessionError  # noqa: E402


def parse(*argv):
    return k.build_parser().parse_args(list(argv))


class GuardrailTest(unittest.TestCase):
    def test_allowed(self):
        k.check_request("POST", "/internal/search/opensearch")
        k.check_request("GET", "/api/saved_objects/_find?type=index-pattern")

    def test_blocked(self):
        for m, p in [("POST", "/api/saved_objects/index-pattern"),
                     ("DELETE", "/api/saved_objects/x"),
                     ("GET", "/api/saved_objects/_find/delete"),
                     ("POST", "/internal/search/opensearch/_bulk"),
                     ("POST", "/api/console/proxy?path=x/_doc&method=PUT"),
                     ("GET", "/internal/search/opensearch"),
                     ("POST", "/api/alerting/rule")]:
            with self.assertRaises(k.CliError, msg="%s %s" % (m, p)):
                k.check_request(m, p)

    def test_script_rejected(self):
        with self.assertRaises(k.CliError):
            k.check_body({"query": {"script": {"script": "1"}}})


class TimeRangeTest(unittest.TestCase):
    def test_default(self):
        self.assertEqual(k.time_range(), {"gte": "now-15m", "lte": "now"})

    def test_since(self):
        self.assertEqual(k.time_range("2h"), {"gte": "now-2h", "lte": "now"})

    def test_bad_since(self):
        with self.assertRaises(k.CliError):
            k.time_range("2 hours")

    def test_since_and_from_conflict(self):
        with self.assertRaises(k.CliError):
            k.time_range("1h", "now-2h")

    def test_from_to(self):
        self.assertEqual(k.time_range(None, "2026-12-07T10:00:00Z", None),
                         {"gte": "2026-12-07T10:00:00Z", "lte": "now"})


class QueryTest(unittest.TestCase):
    def test_filters(self):
        body = k.build_search_body(parse("search", "--since", "1h", "--level", "ERROR,WARN",
                                         "--aspect", "api", "--logger", "com.example*",
                                         "--text", "boom", "--exclude", "noise",
                                         "--field", "status=500", "--has-exception"))
        f = body["query"]["bool"]["filter"]
        self.assertEqual(f[0], {"range": {"@timestamp": {"gte": "now-1h", "lte": "now"}}})
        self.assertIn({"match_phrase": {k.FIELD_ALIASES["aspect"]: "api"}}, f)
        levels = [x for x in f if "bool" in x][0]["bool"]["should"]
        self.assertEqual([list(x["match_phrase"].values())[0] for x in levels], ["ERROR", "WARN"])
        self.assertIn({"wildcard": {"logs.loggerName.keyword": {"value": "com.example*"}}}, f)
        self.assertIn({"match_phrase": {"logs.contextMap.statusCode": "500"}}, f)
        self.assertIn({"exists": {"field": "logs.thrown"}}, f)
        self.assertEqual(body["query"]["bool"]["must_not"][0]["multi_match"]["query"], "noise")
        self.assertEqual(body["sort"], [{"@timestamp": "desc"}])

    def test_size_limit(self):
        with self.assertRaises(k.CliError):
            k.build_search_body(parse("search", "--size", "5000"))

    def test_bad_field(self):
        with self.assertRaises(k.CliError):
            k.build_search_body(parse("search", "--field", "nofield"))

    def test_top_keyword(self):
        body = k.build_top_body(parse("top", "--by", "aspect"))
        self.assertEqual(body["aggs"]["top"]["terms"]["field"],
                         "kubernetes.labels.ccv2_cx_sap_com_platform-aspect.keyword")
        self.assertEqual(k.keyword_field("logs.level.keyword"), "logs.level.keyword")

    def test_histogram_split(self):
        body = k.build_histogram_body(parse("histogram", "--interval", "1h", "--split", "level"))
        self.assertEqual(body["aggs"]["h"]["date_histogram"]["fixed_interval"], "1h")
        self.assertEqual(body["aggs"]["h"]["aggs"]["s"]["terms"]["field"], "logs.level.keyword")


class FormatTest(unittest.TestCase):
    K8S = {"pod_name": "accstorefront-585f97d6c7-g9hfv",
           "labels": {"ccv2_cx_sap_com_platform-aspect": "accstorefront"}}

    def test_app_log_with_cause(self):
        frame = {"class": "com.example.X", "method": "m", "file": "X.java", "line": 1}
        other = {"class": "de.hybris.Y", "method": "n", "file": "Y.java", "line": 2}
        src = {"@timestamp": "T", "kubernetes": self.K8S,
               "logs": {"level": "ERROR", "thread": "t1", "loggerName": "L", "message": "boom",
                        "thrown": {"name": "E", "message": "m1",
                                   "extendedStackTrace": [other, other, frame],
                                   "cause": {"name": "C", "message": "m2"}}}}
        lines = k.format_hit(src, frames=1, own=["com.example"])
        self.assertEqual(lines[0], "T ERROR accstorefront g9hfv [t1] L - boom")
        self.assertIn("    at com.example.X.m(X.java:1)", lines)
        self.assertNotIn("    at com.example.X.m(X.java:1)", k.format_hit(src, frames=1))
        self.assertIn("    ... 1 more", lines)
        self.assertIn("  Caused by: C: m2", lines)

    def test_access_log(self):
        src = {"@timestamp": "T", "kubernetes": self.K8S,
               "logs": {"origin": "access-log",
                        "contextMap": {"statusCode": 200, "requestLine": "GET / HTTP/1.1", "commitMillis": 5}}}
        self.assertEqual(k.format_hit(src), ["T ACCESS accstorefront g9hfv 200 GET / HTTP/1.1 5ms"])

    def test_truncation(self):
        src = {"@timestamp": "T", "logs": {"level": "INFO", "message": "x" * 50}}
        self.assertTrue(k.format_hit(src, max_msg=10)[0].endswith("…[truncated]"))


class ChromeSessionTest(unittest.TestCase):
    URLS = ["https://dash-a.cloud.logs.services.eu10.hana.ondemand.com/app/discover#x",
            "https://dash-a.cloud.logs.services.eu10.hana.ondemand.com/app/home",
            "https://prod.backoffice.example.com/hac"]
    SPOOFS = ["https://evil.example/?q=cloud.logs.services",
              "https://evil.example/cloud.logs.services.eu10.hana.ondemand.com",
              "https://dash-a.cloud.logs.services.eu10.hana.ondemand.com.evil.example/app",
              "http://dash-c.cloud.logs.services.eu10.hana.ondemand.com/app",
              "https://dash-d.cloud.logs.services.eu10.hana.ondemand.com@evil.example/app"]

    def test_single_origin(self):
        self.assertEqual(pick_origin(self.URLS, "cloud.logs.services"),
                         "https://dash-a.cloud.logs.services.eu10.hana.ondemand.com")

    def test_no_tab(self):
        with self.assertRaises(ChromeSessionError):
            pick_origin(self.URLS, "kibana.nowhere")

    def test_ambiguous_then_prefer(self):
        urls = self.URLS + ["https://dash-b.cloud.logs.services.eu10.hana.ondemand.com/app"]
        with self.assertRaises(ChromeSessionError):
            pick_origin(urls, "cloud.logs.services")
        self.assertEqual(pick_origin(urls, "cloud.logs.services", "dash-b"),
                         "https://dash-b.cloud.logs.services.eu10.hana.ondemand.com")

    def test_spoofed_tabs_never_match(self):
        self.assertEqual(matching_origins(self.SPOOFS, "cloud.logs.services"), [])
        self.assertEqual(matching_origins(self.URLS + self.SPOOFS, "cloud.logs.services"),
                         ["https://dash-a.cloud.logs.services.eu10.hana.ondemand.com"])

    def test_js_guard_checks_tab_origin(self):
        js = guard_origin("https://a.hana.ondemand.com", "return 1;")
        self.assertTrue(js.startswith('if(location.origin!=="https://a.hana.ondemand.com")'))
        self.assertTrue(js.endswith("return 1;"))

    def test_error_mapping(self):
        self.assertIn("Allow JavaScript from Apple Events", str(classify_error(
            "execution error: Executing JavaScript through AppleScript is turned off. (12)")))
        self.assertIn("Automation", str(classify_error("Not authorized to send Apple events (-1743)")))

    def test_wrap_js_tags_result(self):
        js = wrap_js("return 1;")
        self.assertIn(MARKER, js)
        self.assertTrue(js.startswith("(function(){try{"))


class EnvTest(unittest.TestCase):
    def test_names_and_aliases(self):
        self.assertEqual(envs.label("s1")["name"], "stage")
        self.assertEqual(envs.label("d2")["name"], "dev")
        for w in ("prod", "production", "P1"):
            self.assertTrue(envs.matches(envs.label("p1"), w))
        self.assertFalse(envs.matches(envs.label("p1"), "stage"))
        self.assertTrue(envs.matches(envs.label("q1", "uat"), "uat"))

    def test_detection_never_guesses(self):
        self.assertEqual(envs.code_from_buckets([{"key": "s1", "doc_count": 3}]), "s1")
        self.assertIsNone(envs.code_from_buckets([]))
        self.assertIsNone(envs.code_from_buckets([{"key": "s1", "doc_count": 1}, {"key": "p1", "doc_count": 1}]))

    def test_cache_ttl(self):
        path = os.path.join(tempfile.mkdtemp(), "c.json")
        envs.save_cache("https://s.logs", envs.label("s1"), path)
        self.assertEqual(envs.from_cache("https://s.logs", path=path)["code"], "s1")
        self.assertIsNone(envs.from_cache("https://s.logs", now=9e12, path=path))


def _write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        json.dump(data, f)


class ConfigTest(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.user = os.path.join(self.root, "user.json")
        self.repo = os.path.join(self.root, "repo")
        self.sub = os.path.join(self.repo, "a", "b")
        os.makedirs(self.sub)

    def test_repo_config_found_from_subdir_and_user_overrides(self):
        _write(os.path.join(self.repo, ".claude", "sap-commerce.json"),
               {"project": "acme", "ownPackages": ["com.acme"],
                "envs": {"stage": {"code": "s1", "url": "https://s.acme.hana.ondemand.com/"},
                         "prod": {"code": "p1", "url": "https://p.acme.hana.ondemand.com/"}}})
        _write(self.user, {"projects": {"acme": {"envs": {"stage": {"url": "https://s2.acme.hana.ondemand.com/"}}},
                                        "other": {"envs": {}}}})
        cfg = projcfg.load(self.sub, self.user)
        self.assertEqual(len(cfg["sources"]), 2)
        name, p = projcfg.resolve_project(cfg, None, self.sub)
        self.assertEqual(name, "acme")                       # repo default beats several projects
        self.assertEqual(p["envs"]["stage"], {"code": "s1", "logs": "https://s2.acme.hana.ondemand.com/"})
        self.assertEqual(p["envs"]["prod"]["logs"], "https://p.acme.hana.ondemand.com/")
        self.assertEqual(p["ownPackages"], ["com.acme"])

    def test_url_is_alias_of_logs_and_logs_wins(self):
        _write(self.user, {"projects": {"acme": {"envs": {
            "prod": {"code": "p1", "url": "https://old.hana.ondemand.com/"},
            "stage": {"code": "s1", "url": "https://old.hana.ondemand.com/", "logs": "https://new.hana.ondemand.com/"}}}}})
        p = projcfg.load(self.root, self.user)["projects"]["acme"]
        self.assertEqual(p["envs"]["prod"], {"code": "p1", "logs": "https://old.hana.ondemand.com/"})
        self.assertEqual(p["envs"]["stage"], {"code": "s1", "logs": "https://new.hana.ondemand.com/"})
        self.assertEqual(projcfg.url_for_env(p, "p1"), "https://old.hana.ondemand.com/")

    def test_user_logs_key_overrides_repo_url_key(self):
        _write(os.path.join(self.repo, ".claude", "sap-commerce.json"),
               {"project": "acme", "envs": {"prod": {"code": "p1", "url": "https://repo.hana.ondemand.com/"}}})
        _write(self.user, {"projects": {"acme": {"envs": {"prod": {"logs": "https://user.hana.ondemand.com/"}}}}})
        p = projcfg.load(self.sub, self.user)["projects"]["acme"]
        self.assertEqual(p["envs"]["prod"], {"code": "p1", "logs": "https://user.hana.ondemand.com/"})

    def test_legacy_repo_file_name_still_read_new_name_preferred(self):
        legacy = os.path.join(self.repo, ".claude", "sap-commerce-kibana-logs.json")
        _write(legacy, {"project": "old"})
        self.assertEqual(projcfg.find_repo_config(self.sub), legacy)
        _write(os.path.join(self.repo, ".claude", "sap-commerce.json"), {"project": "new"})
        self.assertEqual(projcfg.load(self.sub, self.user)["repoDefault"], "new")

    def test_logs_url_outside_sap_domain_refused(self):
        _write(os.path.join(self.repo, ".claude", "sap-commerce.json"),
               {"project": "acme", "envs": {"prod": {"code": "p1", "logs": "https://evil.example/"}}})
        with self.assertRaises(projcfg.ConfigError):
            projcfg.load(self.sub, self.user)

    def test_resolution_order(self):
        _write(self.user, {"projects": {"a": {"paths": [self.repo]}, "b": {"paths": [self.sub]}}})
        cfg = projcfg.load(self.root, self.user)
        self.assertEqual(projcfg.resolve_project(cfg, None, self.sub)[0], "b")      # longest path wins
        self.assertEqual(projcfg.resolve_project(cfg, None, self.repo)[0], "a")
        self.assertEqual(projcfg.resolve_project(cfg, "a", self.sub)[0], "a")       # explicit wins
        with self.assertRaises(projcfg.ConfigError):
            projcfg.resolve_project(cfg, None, self.root)                           # ambiguous
        with self.assertRaises(projcfg.ConfigError):
            projcfg.resolve_project(cfg, "nope", self.root)

    def test_zero_config_and_single_project(self):
        cfg = projcfg.load(self.root, self.user)
        self.assertEqual(projcfg.resolve_project(cfg, None, self.root), (None, {}))
        _write(self.user, {"projects": {"solo": {}}})
        self.assertEqual(projcfg.resolve_project(projcfg.load(self.root, self.user), None, self.root)[0], "solo")

    def test_invalid_json(self):
        with open(self.user, "w") as f:
            f.write("{oops")
        with self.assertRaises(projcfg.ConfigError):
            projcfg.load(self.root, self.user)


class LabelOriginsTest(unittest.TestCase):
    DETECT = {"https://p": "p1", "https://s": "s1", "https://x": "s1", "https://q": "q1"}

    def detect(self, o):
        return envs.label(self.DETECT[o])

    def test_pinned_urls_exclude_other_projects(self):
        project = {"envs": {"prod": {"code": "p1", "logs": "https://p/"},
                            "stage": {"code": "s1", "logs": "https://s/x"}}}
        mine, other = k.label_origins(project, ["https://p", "https://s", "https://x"], self.detect)
        self.assertEqual([(o, l["name"]) for o, l in mine], [("https://p", "prod"), ("https://s", "stage")])
        self.assertEqual(other, ["https://x"])          # another project's s1 is not mistaken for ours

    def test_code_only_env_and_custom_names(self):
        project = {"envs": {"uat": {"code": "q1"}, "prod": {"code": "p1", "logs": "https://p"}}}
        mine, other = k.label_origins(project, ["https://p", "https://q", "https://s"], self.detect)
        self.assertEqual(sorted(l["name"] for _, l in mine), ["prod", "uat"])
        self.assertEqual(other, ["https://s"])

    def test_zero_config_uses_detection(self):
        mine, other = k.label_origins({}, ["https://p", "https://q"], self.detect)
        self.assertEqual([l["code"] for _, l in mine], ["p1", "q1"])
        self.assertEqual(other, [])

    def test_choose_env(self):
        prod, stage = ("https://p", envs.label("p1")), ("https://s", envs.label("s1"))
        project = {"envs": {"prod": {"code": "p1", "logs": "https://p/"}}}
        self.assertEqual(k.choose_env([prod, stage], "stage", project)[0], "https://s")
        with self.assertRaises(k.CliError):
            k.choose_env([prod, stage], None, project)
        self.assertEqual(k.choose_env([stage], None, project)[0], "https://s")
        with self.assertRaises(k.CliError) as cm:
            k.choose_env([stage], "prod", project, "acme")
        self.assertIn("https://p/", str(cm.exception))
        self.assertIn("acme", str(cm.exception))
        with self.assertRaises(k.CliError):
            k.choose_env([], None, {})


class OursTest(unittest.TestCase):
    def test_ours_adds_package_wildcards_ored_with_logger(self):
        args = parse("search", "--ours", "--logger", "x.Y")
        args.own_packages = ["com.acme", "org.acme.*"]
        f = k.build_query(args)["bool"]["filter"]
        should = [x for x in f if "bool" in x][0]["bool"]["should"]
        self.assertEqual(should, [{"match_phrase": {"logs.loggerName": "x.Y"}},
                                  {"wildcard": {"logs.loggerName.keyword": {"value": "com.acme.*"}}},
                                  {"wildcard": {"logs.loggerName.keyword": {"value": "org.acme.*"}}}])

    def test_ours_without_config(self):
        with self.assertRaises(k.CliError):
            k.build_query(parse("search", "--ours"))


if __name__ == "__main__":
    unittest.main()
