#!/usr/bin/env python3
"""Read-only CLI for SAP Cloud Logging (OpenSearch Dashboards) through a logged-in Chrome tab.

Subcommands: config, tabs, patterns, search, top, histogram, chrome. Only search/list endpoints
are allowed. Browser transport: AppleScript on macOS, Chrome DevTools Protocol elsewhere (--browser).
Each CCv2 environment has its own logging instance; --project/--env pick the tab
(config.py for configuration, envs.py for auto-detection).
"""
import argparse
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import config as projcfg  # noqa: E402
import envs  # noqa: E402
import chrome_session  # noqa: E402
from chrome_session import ChromeSessionError, is_logging_url, list_tab_urls, matching_origins, run_js  # noqa: E402
from chrome_session import launch as browser_launch  # noqa: E402

DEFAULT_TAB_MATCH = os.environ.get("KIBANA_TAB_MATCH", "cloud.logs.services")
DEFAULT_INDEX = "logs-json-*"
MAX_SIZE = 500

# Read-only allow-list: (method, path prefix).
ALLOWED = [
    ("POST", "/internal/search/opensearch"),
    ("GET", "/api/saved_objects/_find"),
]
# Substrings never legitimate in a read path, plus whole path segments that mean a write.
BLOCKED_SUBSTRINGS = ("delete", "update", "create", "bulk", "import", "remove", "write", "upsert")
BLOCKED_SEGMENTS = ("save", "_doc", "put", "_settings", "_mapping", "alerting", "_reindex")

FIELD_ALIASES = {
    "aspect": "kubernetes.labels.ccv2_cx_sap_com_platform-aspect",
    "pod": "kubernetes.pod_name",
    "container": "kubernetes.container_name",
    "level": "logs.level",
    "logger": "logs.loggerName",
    "message": "logs.message",
    "thread": "logs.thread",
    "origin": "logs.origin",
    "request": "logs.contextMap.requestLine",
    "status": "logs.contextMap.statusCode",
    "exception": "logs.thrown.name",
}

_SINCE_RE = re.compile(r"^\d+[smhdwM]$")


class CliError(Exception):
    pass


# ---------- guardrails ----------

def check_request(method, path):
    method = method.upper()
    lowered = path.lower().split("?")[0]
    segments = [seg for seg in lowered.split("/") if seg]
    for word in BLOCKED_SUBSTRINGS:
        if word in path.lower():
            raise CliError("Refused: path '%s' contains '%s' (read-only tool)" % (path, word))
    for word in BLOCKED_SEGMENTS:
        if word in segments:
            raise CliError("Refused: path '%s' contains '%s' (read-only tool)" % (path, word))
    if not any(method == m and lowered.startswith(p) for m, p in ALLOWED):
        raise CliError("Refused: %s %s is not on the read-only allow-list" % (method, path))


def check_body(body):
    """Reject anything that executes code server-side."""
    text = json.dumps(body)
    if '"script"' in text or '"script_score"' in text:
        raise CliError("Refused: scripts are not allowed in queries")


# ---------- query building ----------

def resolve_field(name):
    return FIELD_ALIASES.get(name, name)


def keyword_field(name):
    f = resolve_field(name)
    if f.endswith(".keyword") or f in ("@timestamp", "logs.contextMap.statusCode"):
        return f
    return f + ".keyword"


def time_range(since=None, frm=None, to=None):
    if since and (frm or to):
        raise CliError("Use either --since or --from/--to, not both")
    if since:
        if not _SINCE_RE.match(since):
            raise CliError("--since must look like 15m, 2h, 1d (got '%s')" % since)
        return {"gte": "now-" + since, "lte": "now"}
    if frm or to:
        return {"gte": frm or "now-15m", "lte": to or "now"}
    return {"gte": "now-15m", "lte": "now"}


def _csv(values):
    out = []
    for v in values or []:
        out.extend(x.strip() for x in v.split(",") if x.strip())
    return out


def _phrase_any(field, values):
    if len(values) == 1:
        return {"match_phrase": {field: values[0]}}
    return {"bool": {"should": [{"match_phrase": {field: v}} for v in values],
                     "minimum_should_match": 1}}


def build_query(args):
    filters = [{"range": {"@timestamp": time_range(args.since, args.frm, args.to)}}]
    must_not = []
    for alias, attr in (("aspect", "aspect"), ("level", "level"), ("pod", "pod"),
                        ("thread", "thread"), ("origin", "origin"), ("container", "container")):
        vals = _csv(getattr(args, attr, None))
        if vals:
            filters.append(_phrase_any(resolve_field(alias), vals))
    loggers = _csv(args.logger)
    if getattr(args, "ours", False):
        own = getattr(args, "own_packages", None) or []
        if not own:
            raise CliError("--ours needs \"ownPackages\" in the project config (see `config`)")
        loggers += [pkg.rstrip(".*") + ".*" for pkg in own]
    if loggers:
        clauses = [{"wildcard": {keyword_field("logger"): {"value": lg}}} if "*" in lg
                   else {"match_phrase": {resolve_field("logger"): lg}} for lg in loggers]
        filters.append(clauses[0] if len(clauses) == 1
                       else {"bool": {"should": clauses, "minimum_should_match": 1}})
    for text in args.text or []:
        filters.append({"multi_match": {"query": text, "type": "phrase",
                                        "fields": ["logs.message", "msg", "log"]}})
    for text in args.exclude or []:
        must_not.append({"multi_match": {"query": text, "type": "phrase",
                                         "fields": ["logs.message", "msg", "log"]}})
    for kv in args.field or []:
        if "=" not in kv:
            raise CliError("--field expects name=value (got '%s')" % kv)
        k, v = kv.split("=", 1)
        filters.append({"match_phrase": {resolve_field(k.strip()): v.strip()}})
    if args.has_exception:
        filters.append({"exists": {"field": "logs.thrown"}})
    if args.lucene:
        filters.append({"query_string": {"query": args.lucene, "analyze_wildcard": True}})
    q = {"bool": {"filter": filters}}
    if must_not:
        q["bool"]["must_not"] = must_not
    return q


def build_search_body(args):
    size = args.size
    if size < 1 or size > MAX_SIZE:
        raise CliError("--size must be 1..%d" % MAX_SIZE)
    body = {"size": size, "sort": [{"@timestamp": "asc" if args.asc else "desc"}],
            "query": build_query(args), "track_total_hits": True,
            "_source": ["@timestamp", "logs", "msg", "log",
                        "kubernetes.pod_name", "kubernetes.container_name",
                        "kubernetes.labels.ccv2_cx_sap_com_platform-aspect"]}
    check_body(body)
    return body


def build_top_body(args):
    body = {"size": 0, "query": build_query(args), "track_total_hits": True,
            "aggs": {"top": {"terms": {"field": keyword_field(args.by), "size": args.buckets}}}}
    check_body(body)
    return body


def build_histogram_body(args):
    body = {"size": 0, "query": build_query(args), "track_total_hits": True,
            "aggs": {"h": {"date_histogram": {"field": "@timestamp", "fixed_interval": args.interval,
                                               "min_doc_count": 0}}}}
    if args.split:
        body["aggs"]["h"]["aggs"] = {"s": {"terms": {"field": keyword_field(args.split), "size": 5}}}
    check_body(body)
    return body


# ---------- transport ----------

_XHR_JS = '''
var x=new XMLHttpRequest();x.open(%(method)s,%(path)s,false);
x.setRequestHeader("osd-xsrf","true");x.setRequestHeader("kbn-xsrf","true");
x.setRequestHeader("content-type","application/json");
x.send(%(body)s);
var r;try{r=JSON.parse(x.responseText);}catch(e){r=x.responseText.slice(0,2000);}
return {status:x.status,body:r};
'''


def call(origin, method, path, body=None, timeout=90):
    check_request(method, path)
    js = _XHR_JS % {"method": json.dumps(method), "path": json.dumps(path),
                    "body": json.dumps(json.dumps(body)) if body is not None else "null"}
    res = run_js(origin, js, timeout=timeout)
    status, data = res["status"], res["body"]
    if status in (401, 403) or (status == 302):
        raise CliError("HTTP %s: session expired. Reload the logging tab in Chrome and log in again." % status)
    if status != 200:
        msg = data.get("message") if isinstance(data, dict) else data
        raise CliError("HTTP %s: %s" % (status, str(msg)[:1500]))
    return data


def search(origin, index, body, timeout):
    data = call(origin, "POST", "/internal/search/opensearch",
                {"params": {"index": index, "body": body}}, timeout)
    return data.get("rawResponse", data)


# ---------- formatting ----------

def _short_pod(pod):
    return pod.rsplit("-", 1)[-1] if pod else "-"


def _frame(f):
    return "    at %s.%s(%s:%s)" % (f.get("class", "?"), f.get("method", "?"),
                                   f.get("file", "?"), f.get("line", "?"))


def _is_own(frame, own):
    cls = str(frame.get("class", ""))
    return any(cls.startswith(pkg.rstrip(".*") + ".") for pkg in own)


def format_thrown(thrown, frames, own=(), depth=0):
    if not thrown or depth > 5:
        return []
    lines = ["  %s%s: %s" % ("Caused by: " if depth else "", thrown.get("name", "?"),
                            thrown.get("message", ""))]
    trace = thrown.get("extendedStackTrace") or []
    if frames:
        shown = trace[:frames]
        # Keep the project's own frames visible even when they sit deeper in the trace.
        extra = [f for f in trace[frames:] if _is_own(f, own)][:frames]
        lines += [_frame(f) for f in shown]
        if extra:
            lines.append("    ... own-package frames:")
            lines += [_frame(f) for f in extra]
        if len(trace) > len(shown) + len(extra):
            lines.append("    ... %d more" % (len(trace) - len(shown) - len(extra)))
    return lines + format_thrown(thrown.get("cause"), frames, own, depth + 1)


def format_hit(src, frames=10, max_msg=2000, own=()):
    ts = src.get("@timestamp", "?")
    k = src.get("kubernetes", {}) or {}
    aspect = (k.get("labels") or {}).get("ccv2_cx_sap_com_platform-aspect") or k.get("container_name", "-")
    pod = _short_pod(k.get("pod_name"))
    logs = src.get("logs")
    if isinstance(logs, dict) and logs.get("origin") == "access-log":
        cm = logs.get("contextMap") or {}
        return ["%s ACCESS %s %s %s %s %sms" % (ts, aspect, pod, cm.get("statusCode", "-"),
                                               cm.get("requestLine", "-"), cm.get("commitMillis", "-"))]
    if isinstance(logs, dict) and ("message" in logs or "level" in logs):
        msg = str(logs.get("message", ""))
        if len(msg) > max_msg:
            msg = msg[:max_msg] + " …[truncated]"
        head = "%s %s %s %s [%s] %s - %s" % (ts, logs.get("level", "-"), aspect, pod,
                                            logs.get("thread", "-"), logs.get("loggerName", "-"), msg)
        return [head] + format_thrown(logs.get("thrown"), frames, own)
    raw = src.get("msg") if src.get("msg") not in (None, "-") else src.get("log", "")
    if isinstance(logs, dict) and not raw:
        raw = json.dumps(logs)[:max_msg]
    return ["%s RAW %s %s %s" % (ts, aspect, pod, str(raw)[:max_msg])]


def _total(resp):
    t = resp.get("hits", {}).get("total")
    return t.get("value") if isinstance(t, dict) else t


# ---------- commands ----------

def detect_label(origin, timeout):
    """Cached, else detected from the instance's own logs; never guessed."""
    lbl = envs.from_cache(origin)
    if lbl:
        return lbl
    for window in ("24h", "7d"):
        resp = search(origin, DEFAULT_INDEX, envs.detection_body(window), timeout)
        code = envs.code_from_buckets(resp.get("aggregations", {}).get("env", {}).get("buckets", []))
        if code:
            lbl = envs.label(code)
            envs.save_cache(origin, lbl)
            return lbl
    return envs.label("unknown", "unknown", "undetected")


def label_origins(project, origins, detect):
    """Split open instances into (this project's [(origin, label)], other origins).

    A configured env URL is authoritative. Envs configured with a code only are matched by
    detection. With no envs configured (zero-config), every open instance is used as detected.
    """
    envs_cfg = project.get("envs") or {}
    code_only = any(not e.get("logs") for e in envs_cfg.values())
    mine, other = [], []
    for o in origins:
        name, e = projcfg.env_for_origin(project, o)
        if name:
            mine.append((o, envs.label(e.get("code", name), name, "config")))
            continue
        if envs_cfg and not code_only:
            other.append(o)
            continue
        lbl = detect(o)
        if not envs_cfg:
            mine.append((o, lbl))
            continue
        name = projcfg.env_for_code(project, lbl["code"])
        if name:
            mine.append((o, envs.label(lbl["code"], name, lbl["source"])))
        else:
            other.append(o)
    return mine, other


def describe(lbl, project_name=None):
    env = "ENV=%s (%s)" % (lbl["name"], lbl["code"])
    return "PROJECT=%s %s" % (project_name, env) if project_name else env


def choose_env(labelled, wanted, project, project_name=None):
    """Pick one (origin, label) from the open instances; never guess between environments."""
    if wanted:
        hits = [(o, l) for o, l in labelled if envs.matches(l, wanted)]
        if not hits:
            url = projcfg.url_for_env(project, wanted)
            msg = "No open logging tab for env '%s'%s. Open %s in Chrome and log in." % (
                wanted, (" of project '%s'" % project_name) if project_name else "",
                url or "its Cloud Logging dashboard (Cloud Portal > environment > Logging)")
            if labelled:
                msg += "\nCurrently open: " + ", ".join(describe(l, project_name) for _, l in labelled)
            raise CliError(msg)
        if len(hits) > 1:
            raise CliError("Several tabs match env '%s'; pass --tab <substring>:\n  %s"
                           % (wanted, "\n  ".join(o for o, _ in hits)))
        return hits[0]
    if not labelled:
        where = "the browser started by 'kibana_cli.py chrome'" if chrome_session.current()[0] == "cdp" else "Chrome"
        raise CliError("No logging tab open in %s%s. Open the Cloud Logging dashboard and log in."
                       % (where, (" for project '%s'" % project_name) if project_name else ""))
    if len(labelled) > 1:
        raise CliError("Several environments are open; pass --env:\n  "
                       + "\n  ".join("%s  %s" % (describe(l, project_name), o) for o, l in labelled))
    return labelled[0]


def resolve_project(args):
    name, project = projcfg.resolve_project(projcfg.load(), args.project)
    args.project_name, args.own_packages = name, project.get("ownPackages") or []
    return project


def resolve_origin(args):
    project = resolve_project(args)
    origins = matching_origins(list_tab_urls(), args.tab_match, args.tab)
    mine, _ = label_origins(project, origins, lambda o: detect_label(o, args.timeout))
    origin, lbl = choose_env(mine, args.env, project, args.project_name)
    args.env_desc = describe(lbl, args.project_name)
    return origin


def cmd_tabs(args):
    project = resolve_project(args)
    origins = matching_origins(list_tab_urls(), args.tab_match, args.tab)
    if not origins:
        print("No matching tabs.")
    mine, other = label_origins(project, origins, lambda o: detect_label(o, args.timeout))
    for o, lbl in mine:
        print("%-40s source=%-10s %s" % (describe(lbl, args.project_name), lbl["source"], o))
    for o in other:
        print("%-40s %-17s %s" % ("(other project / not configured)", "", o))


def cmd_config(args):
    cfg = projcfg.load()
    print("sources: %s" % (", ".join(cfg["sources"]) or "none (zero-config: envs auto-detected)"))
    print("  repo file: <repo>/%s   user file: %s" % (projcfg.REPO_CONFIG, projcfg.USER_CONFIG))
    transport, port = chrome_session.current()
    if transport == "cdp":
        transport += (" (DevTools port %d)" % port) if port else \
            " (port of the debug browser, profile %s)" % browser_launch.default_profile()
    print("browser: %s" % transport)
    print("projects: %s" % (", ".join(sorted(cfg["projects"])) or "-"))
    name, project = projcfg.resolve_project(cfg, args.project)
    if not name:
        return
    print("\nactive project: %s" % name)
    for env, e in (project.get("envs") or {}).items():
        print("  env %-10s code=%-4s %s" % (env, e.get("code", "?"), e.get("logs", "(auto-detect by code)")))
    print("  ownPackages: %s" % (", ".join(project.get("ownPackages") or []) or "-"))
    if project.get("notes"):
        print("  notes: %s" % project["notes"])


def cmd_chrome(args):
    """Start the debug-enabled browser for the CDP transport, opening the project's dashboards."""
    urls = []
    for u in args.url or []:
        if not is_logging_url(u):
            raise CliError("--url %r is not an https URL under .hana.ondemand.com" % u)
        urls.append(u)
    if not args.url:
        _, project = projcfg.resolve_project(projcfg.load(), args.project)
        wanted = (args.env or "").lower()
        for name, e in (project.get("envs") or {}).items():
            if e.get("logs") and (not wanted or wanted in (name.lower(), str(e.get("code", "")).lower())):
                if not is_logging_url(e["logs"]):  # config.load() checks too; never pass anything else
                    raise CliError("env '%s': logs URL %r is not an https URL under .hana.ondemand.com"
                                   % (name, e["logs"]))
                urls.append(e["logs"])
    _, port = chrome_session.current()
    print(browser_launch.launch(port=port or 0, urls=urls))
    print("Opened: %s" % (", ".join(urls) if urls else "(no configured logs URL; open the Cloud "
                                                         "Logging dashboard in that window)"))
    print("Log in once in that window; the profile keeps the session. Then: --browser cdp tabs")


def cmd_patterns(args):
    origin = resolve_origin(args)
    data = call(origin, "GET", "/api/saved_objects/_find?type=index-pattern&fields=title"
                               "&fields=timeFieldName&per_page=100", timeout=args.timeout)
    print("# %s" % args.env_desc)
    for so in data.get("saved_objects", []):
        a = so.get("attributes", {})
        print("%-70s time=%s" % (a.get("title"), a.get("timeFieldName")))


def cmd_search(args):
    origin = resolve_origin(args)
    body = build_search_body(args)
    if args.dry_run:
        print(json.dumps(body, indent=2))
        return
    resp = search(origin, args.index, body, args.timeout)
    hits = resp.get("hits", {}).get("hits", [])
    if args.json:
        print(json.dumps([h.get("_source") for h in hits], indent=1))
        return
    print("# %s  index=%s  total=%s  shown=%d" % (args.env_desc, args.index, _total(resp), len(hits)))
    for h in hits:
        print("\n".join(format_hit(h.get("_source", {}), args.stack, args.max_msg, args.own_packages)))


def cmd_top(args):
    origin = resolve_origin(args)
    body = build_top_body(args)
    if args.dry_run:
        print(json.dumps(body, indent=2))
        return
    resp = search(origin, args.index, body, args.timeout)
    print("# %s  total=%s  top %s" % (args.env_desc, _total(resp), args.by))
    for b in resp.get("aggregations", {}).get("top", {}).get("buckets", []):
        print("%8d  %s" % (b["doc_count"], str(b["key"])[:300]))


def cmd_histogram(args):
    origin = resolve_origin(args)
    body = build_histogram_body(args)
    if args.dry_run:
        print(json.dumps(body, indent=2))
        return
    resp = search(origin, args.index, body, args.timeout)
    print("# %s  total=%s  interval=%s" % (args.env_desc, _total(resp), args.interval))
    for b in resp.get("aggregations", {}).get("h", {}).get("buckets", []):
        line = "%s %8d" % (b.get("key_as_string"), b["doc_count"])
        if args.split:
            line += "  " + ", ".join("%s=%d" % (s["key"], s["doc_count"]) for s in b.get("s", {}).get("buckets", []))
        print(line)


def add_filters(p):
    p.add_argument("--since", help="relative window, e.g. 15m, 2h, 1d (default 15m)")
    p.add_argument("--from", dest="frm", help="start: ISO time or date math (now-2h)")
    p.add_argument("--to", help="end: ISO time or date math (default now)")
    p.add_argument("--aspect", action="append", help="accstorefront, api, backgroundProcessing, backoffice (comma ok)")
    p.add_argument("--level", action="append", help="ERROR, WARN, INFO, DEBUG, SEVERE (comma ok)")
    p.add_argument("--logger", action="append", help="logger name; * wildcard allowed")
    p.add_argument("--text", action="append", help="phrase in the message (repeat = AND)")
    p.add_argument("--exclude", action="append", help="phrase that must NOT be in the message")
    p.add_argument("--pod", action="append")
    p.add_argument("--thread", action="append")
    p.add_argument("--origin", action="append", help="PLATFORM, access-log, catalina")
    p.add_argument("--container", action="append", help="platform, proxy, solr, ...")
    p.add_argument("--field", action="append", help="name=value phrase match; aliases: " + ", ".join(FIELD_ALIASES))
    p.add_argument("--has-exception", action="store_true", help="only entries with a stack trace")
    p.add_argument("--ours", action="store_true", help="only loggers in the project's ownPackages")
    p.add_argument("--lucene", help="extra Lucene query_string")
    p.add_argument("--index", default=DEFAULT_INDEX)
    p.add_argument("--dry-run", action="store_true", help="print the query body, do not run it")


def build_parser():
    ap = argparse.ArgumentParser(prog="kibana_cli", description=__doc__)
    ap.set_defaults(env_desc="ENV=?", project_name=None, own_packages=[])
    ap.add_argument("--tab-match", default=DEFAULT_TAB_MATCH, help="URL substring of logging tabs")
    ap.add_argument("--project", help="configured project; default from repo config, working dir or the only one")
    ap.add_argument("--env", help="env name or code (prod, stage, uat, p1, s1, ...); required when several are open")
    ap.add_argument("--tab", help="extra URL substring to choose among several instances")
    ap.add_argument("--timeout", type=int, default=90)
    ap.add_argument("--browser", choices=("auto", "applescript", "cdp"),
                    help="transport: applescript (macOS), cdp (any OS, Chrome with remote debugging); "
                         "default $SAP_COMMERCE_BROWSER or auto")
    ap.add_argument("--cdp-port", type=int, help="fixed DevTools port (default $SAP_COMMERCE_CDP_PORT, else the "
                                                 "random port of the browser started by `chrome`)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("config", help="show configuration, projects, envs and notes").set_defaults(fn=cmd_config)
    sub.add_parser("tabs", help="list open logging tabs with project/env labels").set_defaults(fn=cmd_tabs)
    sub.add_parser("patterns", help="list index patterns").set_defaults(fn=cmd_patterns)
    c = sub.add_parser("chrome", help="start Chrome with remote debugging for --browser cdp")
    c.add_argument("--url", action="append", help="dashboard URL to open (default: the project's logs URLs)")
    c.set_defaults(fn=cmd_chrome, force_cdp=True)

    s = sub.add_parser("search", help="fetch log entries")
    add_filters(s)
    s.add_argument("--size", type=int, default=50)
    s.add_argument("--asc", action="store_true", help="oldest first")
    s.add_argument("--stack", type=int, default=10, help="stack frames per exception (0 = none)")
    s.add_argument("--max-msg", type=int, default=2000)
    s.add_argument("--json", action="store_true", help="raw _source JSON")
    s.set_defaults(fn=cmd_search)

    t = sub.add_parser("top", help="count by field")
    add_filters(t)
    t.add_argument("--by", default="logger", help="logger, level, aspect, pod, message, exception, or a field")
    t.add_argument("--buckets", type=int, default=20)
    t.set_defaults(fn=cmd_top)

    h = sub.add_parser("histogram", help="counts over time")
    add_filters(h)
    h.add_argument("--interval", default="5m")
    h.add_argument("--split", help="sub-split each bucket by a field (top 5)")
    h.set_defaults(fn=cmd_histogram)
    return ap


def main(argv=None):
    args = build_parser().parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")  # e.g. a Windows console code page
    try:
        browser = "cdp" if getattr(args, "force_cdp", False) else args.browser
        chrome_session.configure(browser, args.cdp_port)
        args.fn(args)
    except (CliError, ChromeSessionError, projcfg.ConfigError) as e:
        print("ERROR: %s" % e, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
