#!/usr/bin/env python3
"""Read-only Dynatrace (API v2) for SAP Commerce Cloud environments, with an API token.

Subcommands: config, token set|check|delete, problems, problem, entities, metric, events.
Only GET on a few API v2 endpoints. The token comes from the OS password store (or an
environment variable), is bound to the environment URL it was stored for, is sent only there
(redirects are not followed) and is never printed.
"""
import argparse
import getpass
import json
import os
import re
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone
from urllib.parse import urlencode

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import config as projcfg  # noqa: E402
import token_store  # noqa: E402

ALLOWED_PATHS = re.compile(r"^/api/v2/(problems|problems/[A-Za-z0-9_-]+|entities|metrics/query|events)$")
ALIASES = {"production": "prod", "staging": "stage", "development": "dev"}
MAX_PAGE = 500

# name: (metric key, transform of each value, unit label)
METRICS = {
    "response-time": ("builtin:service.response.time", lambda v: v / 1000.0, "ms (avg)"),
    "failure-rate": ("builtin:service.errors.total.rate", lambda v: v, "% failed requests"),
    "throughput": ("builtin:service.requestCount.total", lambda v: v, "requests per interval"),
}
_REL_TIME = re.compile(r"^now(-\d+[smhdwMy])?$")
_ABS_TIME = re.compile(r"^\d{4}-\d{2}-\d{2}(T\d{2}:\d{2}(:\d{2}(\.\d+)?)?(Z|[+-]\d{2}:\d{2})?)?$|^\d{13}$")
_SINCE = re.compile(r"^\d+[smhdwMy]$")
_RESOLUTION = re.compile(r"^(\d+[smhdwMy]|Inf)$")


class CliError(Exception):
    pass


# ---------- selectors and times ----------

def sel_str(value):
    """A quoted value for an entity/problem/event selector (Dynatrace escapes with ~)."""
    return '"%s"' % str(value).replace("~", "~~").replace('"', '~"')


def time_params(args, default_since):
    since, frm, to = getattr(args, "since", None), getattr(args, "frm", None), getattr(args, "to", None)
    if since and (frm or to):
        raise CliError("Use either --since or --from/--to, not both")
    if since or not frm:
        since = since or default_since
        if not _SINCE.match(since):
            raise CliError("--since must look like 30m, 2h, 7d (got %r)" % since)
        out = {"from": "now-" + since}
    else:
        out = {"from": frm}
    if to:
        out["to"] = to
    for k, v in out.items():
        if not (_REL_TIME.match(v) or _ABS_TIME.match(v)):
            raise CliError("--%s must be now-2h, 2026-01-31T10:00:00Z or epoch milliseconds (got %r)" % (k, v))
    return out


def entity_selector(args, name=None, etype="SERVICE"):
    """entityId(...) from --entity, else type(...),entityName.contains/equals(name), else None."""
    if getattr(args, "entity", None):
        if not re.match(r"^[A-Z_]+-[0-9A-F]{16}$", args.entity):
            raise CliError("--entity must be an entity id like SERVICE-1234ABCD5678EF90")
        return "entityId(%s)" % sel_str(args.entity)
    if not name:
        return None
    if not re.match(r"^[A-Z_]+$", etype):
        raise CliError("--type must be an entity type such as SERVICE, PROCESS_GROUP, HOST")
    op = "equals" if getattr(args, "exact", False) else "contains"
    return "type(%s),entityName.%s(%s)" % (sel_str(etype), op, sel_str(name))


def fmt_time(ms):
    if ms in (None, -1):
        return "open"
    return datetime.fromtimestamp(ms / 1000.0, timezone.utc).strftime("%Y-%m-%d %H:%MZ")


# ---------- environments ----------

def resolve_env(args):
    """(base URL, label) of the chosen env; never guess between several."""
    pname, project = projcfg.resolve_project(projcfg.load(), args.project)
    envs = {n: e for n, e in (project.get("envs") or {}).items() if (e or {}).get("dynatrace")}
    if not envs:
        raise CliError('No environment has a "dynatrace" URL in the config. Add it per env in '
                       '%s, e.g. "prod": {"code": "p1", "dynatrace": "https://<cluster>.observability'
                       '.cloud.sap/e/<environment id>"} (the URL of the Dynatrace tab up to the '
                       'environment id).' % projcfg.USER_CONFIG)
    if args.env:
        w = ALIASES.get(args.env.lower(), args.env.lower())
        hits = [n for n, e in envs.items() if w in (n.lower(), str(e.get("code", "")).lower())]
        if not hits:
            raise CliError("Env '%s' has no dynatrace URL configured. Configured: %s"
                           % (args.env, ", ".join(sorted(envs))))
        name = hits[0]
    elif len(envs) == 1:
        name = next(iter(envs))
    else:
        raise CliError("Several environments are configured; pass --env: " + ", ".join(sorted(envs)))
    e = envs[name]
    origin, path = projcfg.https_base(e["dynatrace"])
    args.env_name = name
    args.env_desc = "%sENV=%s (%s)" % ("PROJECT=%s " % pname if pname else "", name, e.get("code", "?"))
    return origin + path


def token_for(base, args):
    try:
        tok, _ = token_store.get_token(base)
    except token_store.TokenError as e:
        raise CliError(str(e))
    if not tok:
        raise CliError("No Dynatrace token stored for env %s (%s). Ask the user to run, in their own "
                       "terminal: python3 <skill-dir>/scripts/dynatrace_cli.py --env %s token set "
                       "(or to set %s)." % (args.env_name, base, args.env_name, token_store.env_var_name(base)))
    return tok


# ---------- HTTP ----------

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Never follow a redirect: urllib would re-send the Authorization header to the new host."""
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _scrub(text, token):
    return text.replace(token, "<token>") if token else text


def api_get(base, path, params, token, timeout=60, opener=None):
    if not ALLOWED_PATHS.match(path):
        raise CliError("Refused: %s is not on the read-only allow-list" % path)
    if not base.startswith("https://"):
        raise CliError("Refused: Dynatrace URL must be https")
    url = base + path + ("?" + urlencode(params) if params else "")
    req = urllib.request.Request(url, method="GET", headers={
        "Authorization": "Api-Token " + token, "Accept": "application/json"})
    opener = opener or urllib.request.build_opener(_NoRedirect)
    try:
        with opener.open(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            body = e.read()[:4000].decode("utf-8", "replace")
            msg = (json.loads(body).get("error") or {}).get("message") or body
        except (ValueError, AttributeError, OSError):
            msg = ""
        finally:
            e.close()
        msg = _scrub(str(msg)[:1000], token)
        if 300 <= e.code < 400:
            raise CliError("Refused to follow a redirect (HTTP %s); the token is only sent to the configured "
                           "URL. Check the env's dynatrace URL." % e.code)
        if e.code == 401:
            raise CliError("HTTP 401: the token is invalid or expired. Ask the user to create a new one and "
                           "store it with `token set`.")
        if e.code == 403:
            raise CliError("HTTP 403: the token is missing a scope for %s: %s" % (path, msg))
        raise CliError("HTTP %s: %s" % (e.code, msg))
    except urllib.error.URLError as e:
        raise CliError("Cannot reach %s: %s. Same network as the Dynatrace web UI (VPN)? Proxy: "
                       "HTTPS_PROXY. Company TLS inspection: SSL_CERT_FILE." % (base, _scrub(str(e.reason), token)))
    except ValueError:
        raise CliError("Dynatrace answered with something that is not JSON (is the URL the environment URL?)")


def get(args, path, params):
    base = resolve_env(args)
    return api_get(base, path, params, token_for(base, args), args.timeout)


# ---------- commands ----------

def _names(entities):
    return ", ".join(sorted({(x or {}).get("name") or ((x or {}).get("entityId") or {}).get("id", "?")
                             for x in entities or []})) or "-"


def cmd_config(args):
    cfg = projcfg.load()
    print("sources: %s" % (", ".join(cfg["sources"]) or "none"))
    print("  repo file: <repo>/%s   user file: %s" % (projcfg.REPO_CONFIG, projcfg.USER_CONFIG))
    b = token_store.backend()
    print("token store: %s" % (token_store.BACKEND_NAMES.get(b) if b else "none (use environment variables)"))
    name, project = projcfg.resolve_project(cfg, args.project)
    if not name:
        return
    print("\nactive project: %s" % name)
    for env, e in (project.get("envs") or {}).items():
        url = (e or {}).get("dynatrace")
        if not url:
            print("  env %-10s code=%-4s dynatrace=-" % (env, e.get("code", "?")))
            continue
        origin, path = projcfg.https_base(url)
        try:
            tok, src = token_store.get_token(origin + path)
        except token_store.TokenError as ex:
            tok, src = None, "error: %s" % ex
        print("  env %-10s code=%-4s dynatrace=%s\n      token: %s" % (
            env, e.get("code", "?"), origin + path,
            src if tok else "missing (`token set`, or %s)" % token_store.env_var_name(origin + path)))
    if project.get("notes"):
        print("  notes: %s" % project["notes"])


def cmd_token(args):
    base = resolve_env(args)
    if args.action == "set":
        prompt = "Dynatrace API token for %s (%s)" % (args.env_name, base)
        try:
            if sys.stdin.isatty():  # the user runs it in a terminal
                token = getpass.getpass(prompt + ", input hidden: ").strip()
            else:  # run by the agent: a dialog on the user's screen; the token never reaches the agent
                print("A dialog asks the user for the token on their screen …", flush=True)
                token = token_store.ask_token(prompt + ". Paste the token (read scopes only):")
            where = token_store.set_token(base, token)
        except token_store.TokenError as e:
            raise CliError(str(e))
        print("Stored in %s for %s." % (where, base))
        print("Check it with: --env %s token check" % args.env_name)
    elif args.action == "delete":
        print("deleted" if token_store.delete_token(base) else "nothing stored for %s" % base)
    else:
        token = token_for(base, args)
        print("# %s  %s" % (args.env_desc, base))
        checks = [("problems.read", "/api/v2/problems", {"pageSize": 1, "from": "now-2h"}),
                  ("entities.read", "/api/v2/entities", {"entitySelector": 'type("SERVICE")', "pageSize": 1}),
                  ("metrics.read", "/api/v2/metrics/query", {"metricSelector": "builtin:service.requestCount.total",
                                                            "resolution": "Inf", "from": "now-1h"}),
                  ("events.read", "/api/v2/events", {"pageSize": 1, "from": "now-2h"})]
        failed = 0
        for scope, path, params in checks:
            try:
                api_get(base, path, params, token, args.timeout)
                print("%-15s ok" % scope)
            except CliError as e:
                failed += 1
                print("%-15s %s" % (scope, str(e)[:200]))
                if "401" in str(e) or "Cannot reach" in str(e):
                    break
        if failed:
            raise CliError("token check: %d of %d failed" % (failed, len(checks)))


def problem_selector(args):
    parts = []
    if args.open:
        parts.append('status("OPEN")')
    if args.closed:
        parts.append('status("CLOSED")')
    if args.impact:
        parts.append("impactLevel(%s)" % sel_str(args.impact.upper()))
    if args.severity:
        parts.append("severityLevel(%s)" % sel_str(args.severity.upper()))
    return ",".join(parts) or None


def cmd_problems(args):
    params = time_params(args, "2h")
    params["pageSize"] = min(max(args.max, 1), MAX_PAGE)
    sel = problem_selector(args)
    if sel:
        params["problemSelector"] = sel
    es = entity_selector(args, args.service)
    if es:
        params["entitySelector"] = es
    data = get(args, "/api/v2/problems", params)
    probs = [p for p in data.get("problems", []) if not args.text or args.text.lower() in str(p.get("title", "")).lower()]
    if args.json:
        print(json.dumps(probs, indent=1))
        return
    print("# %s  problems=%d (total %s)  from=%s" % (args.env_desc, len(probs), data.get("totalCount", "?"), params["from"]))
    for p in probs:
        rc = (p.get("rootCauseEntity") or {}).get("name")
        print("%-8s %-7s %-14s %s → %s  %s\n         affected: %s%s" % (
            p.get("displayId", "?"), p.get("status", "?"),
            "%s/%s" % (p.get("severityLevel", "?"), p.get("impactLevel", "?")),
            fmt_time(p.get("startTime")), fmt_time(p.get("endTime")), p.get("title", ""),
            _names(p.get("affectedEntities")), ("  root cause: %s" % rc) if rc else ""))


def find_problem_id(args, ref):
    if not re.match(r"^P-\d+$", ref, re.I):
        if not re.match(r"^-?[0-9]+_[0-9]+V2$|^[A-Za-z0-9_-]{5,100}$", ref):
            raise CliError("Problem id must be a display id (P-12345) or a problem id from `problems --json`")
        return ref
    params = dict(time_params(args, "30d"), pageSize=MAX_PAGE)
    data = get(args, "/api/v2/problems", params)
    for p in data.get("problems", []):
        if str(p.get("displayId", "")).upper() == ref.upper():
            return p["problemId"]
    raise CliError("%s not found in the last %s (use --since 90d for older problems)" % (ref, args.since or "30d"))


def cmd_problem(args):
    pid = find_problem_id(args, args.id)
    p = get(args, "/api/v2/problems/" + pid, {"fields": "+evidenceDetails,+impactAnalysis,+recentComments"})
    if args.json:
        print(json.dumps(p, indent=1))
        return
    rc = p.get("rootCauseEntity") or {}
    lines = ["# %s  %s %s" % (args.env_desc, p.get("displayId", "?"), p.get("title", "")),
             "status: %s  severity: %s  impact: %s" % (p.get("status"), p.get("severityLevel"), p.get("impactLevel")),
             "time:   %s → %s" % (fmt_time(p.get("startTime")), fmt_time(p.get("endTime"))),
             "root cause: %s" % (rc.get("name") or "-"),
             "affected:   %s" % _names(p.get("affectedEntities")),
             "impacted:   %s" % _names(p.get("impactedEntities")),
             "management zones: %s" % (", ".join(z.get("name", "?") for z in p.get("managementZones") or []) or "-")]
    details = (p.get("evidenceDetails") or {}).get("details") or []
    if details:
        lines.append("evidence (%d):" % len(details))
        for d in details[:args.evidence]:
            lines.append("  %s%-18s %s  [%s]  %s" % (
                "* " if d.get("rootCauseRelevant") else "  ", d.get("evidenceType", "?"), d.get("displayName", ""),
                (d.get("entity") or {}).get("name", "?"), fmt_time(d.get("startTime"))))
        if len(details) > args.evidence:
            lines.append("  … %d more (--evidence N)" % (len(details) - args.evidence))
    impacts = (p.get("impactAnalysis") or {}).get("impacts") or []
    if impacts:
        lines.append("impact:")
        for i in impacts[:20]:
            lines.append("  %-22s %s  affected users: %s" % (i.get("impactType", "?"),
                         (i.get("impactedEntity") or {}).get("name", "?"), i.get("estimatedAffectedUsers", "-")))
    comments = (p.get("recentComments") or {}).get("comments") or []
    if comments:
        lines.append("comments:")
        lines += ["  %s  %s" % (fmt_time(c.get("createdAtTimestamp")), str(c.get("content", ""))[:300].replace("\n", " "))
                  for c in comments[:5]]
    print("\n".join(lines))


def cmd_entities(args):
    if not re.match(r"^[A-Z_]+$", args.type):
        raise CliError("--type must be an entity type such as SERVICE, PROCESS_GROUP, HOST")
    sel = entity_selector(args, args.name, args.type) or "type(%s)" % sel_str(args.type)
    params = dict(time_params(args, "3d"), entitySelector=sel, pageSize=min(max(args.max, 1), MAX_PAGE),
                  fields="+lastSeenTms")
    data = get(args, "/api/v2/entities", params)
    ents = data.get("entities", [])
    if args.json:
        print(json.dumps(ents, indent=1))
        return
    print("# %s  %s  entities=%d (total %s)" % (args.env_desc, sel, len(ents), data.get("totalCount", "?")))
    for e in sorted(ents, key=lambda x: -(x.get("lastSeenTms") or 0)):
        print("%-36s last seen %-17s  %s" % (e.get("entityId"), fmt_time(e.get("lastSeenTms")), e.get("displayName")))


def _stats(values):
    vals = [v for v in values if v is not None]
    if not vals:
        return "no data"
    return "min %.2f  avg %.2f  max %.2f  last %.2f  (%d points)" % (
        min(vals), sum(vals) / len(vals), max(vals), vals[-1], len(vals))


def cmd_metric(args):
    if args.selector:
        selector, transform, unit = args.selector, (lambda v: v), "as returned"
    elif args.name in METRICS:
        key, transform, unit = METRICS[args.name]
        selector = key + ":names"
    else:
        raise CliError("Metric must be one of %s, or pass --selector" % ", ".join(METRICS))
    es = entity_selector(args, args.service)
    if not es and not args.selector:
        raise CliError("Pass --service <name part> or --entity <SERVICE-…> (all services at once is heavy)")
    if args.resolution and not _RESOLUTION.match(args.resolution):
        raise CliError("--resolution must look like 1m, 5m, 1h or Inf")
    params = dict(time_params(args, "2h"), metricSelector=selector)
    if es:
        params["entitySelector"] = es
    if args.resolution:
        params["resolution"] = args.resolution
    data = get(args, "/api/v2/metrics/query", params)
    if args.json:
        print(json.dumps(data, indent=1))
        return
    print("# %s  %s  unit=%s  from=%s%s" % (args.env_desc, selector, unit, params["from"],
                                            ("  resolution=%s" % args.resolution) if args.resolution else ""))
    if not any(res.get("data") for res in data.get("result", [])):
        print("no data in this window for this selector (inactive entity? check `entities` for the "
              "most recently seen one)")
    for res in data.get("result", []):
        for series in res.get("data", [])[:args.max_series]:
            dims = series.get("dimensionMap") or {}
            label = next((v for k, v in dims.items() if k.endswith(".name")), None) or \
                ", ".join("%s" % v for v in dims.values()) or res.get("metricId")
            values = [transform(v) if v is not None else None for v in series.get("values", [])]
            print("%s: %s" % (label, _stats(values)))
            if args.points:
                for t, v in zip(series.get("timestamps", []), values):
                    print("  %s  %s" % (fmt_time(t), "-" if v is None else "%.2f" % v))
        if len(res.get("data", [])) > args.max_series:
            print("… %d more series (narrow --service or raise --max-series)" % (len(res["data"]) - args.max_series))


def cmd_events(args):
    params = dict(time_params(args, "1d"), pageSize=min(max(args.max, 1), 1000))
    if args.type:
        if not re.match(r"^[A-Z_]+$", args.type):
            raise CliError("--type must be an event type such as CUSTOM_DEPLOYMENT, PROCESS_RESTART")
        params["eventSelector"] = "eventType(%s)" % sel_str(args.type)
    es = entity_selector(args, args.service)
    if es:
        params["entitySelector"] = es
    data = get(args, "/api/v2/events", params)
    events = data.get("events", [])
    if args.json:
        print(json.dumps(events, indent=1))
        return
    print("# %s  events=%d (total %s)  from=%s" % (args.env_desc, len(events), data.get("totalCount", "?"), params["from"]))
    for e in events:
        print("%s  %-26s %-8s %s  [%s]" % (fmt_time(e.get("startTime")), e.get("eventType", "?"), e.get("status", ""),
                                           e.get("title", ""), (e.get("entityId") or {}).get("name", "-")))


def add_time(p, default):
    p.add_argument("--since", help="relative window, e.g. 30m, 2h, 7d (default %s)" % default)
    p.add_argument("--from", dest="frm", help="start: now-2h, ISO time (UTC) or epoch ms")
    p.add_argument("--to", help="end (default now)")


def build_parser():
    ap = argparse.ArgumentParser(prog="dynatrace_cli", description=__doc__)
    ap.set_defaults(env_desc="ENV=?", env_name="?")
    ap.add_argument("--project", help="configured project; default from repo config, working dir or the only one")
    ap.add_argument("--env", help="env name or code (prod, stage, p1, ...); required when several are configured")
    ap.add_argument("--timeout", type=int, default=60)
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("config", help="configuration, envs with dynatrace URL and token status").set_defaults(fn=cmd_config)
    t = sub.add_parser("token", help="token set (user, own terminal) | check | delete")
    t.add_argument("action", choices=("set", "check", "delete"))
    t.set_defaults(fn=cmd_token)

    p = sub.add_parser("problems", help="problems in a time window")
    add_time(p, "2h")
    p.add_argument("--open", action="store_true", help="only open problems")
    p.add_argument("--closed", action="store_true", help="only closed problems")
    p.add_argument("--impact", help="APPLICATION, SERVICES, INFRASTRUCTURE, ENVIRONMENT")
    p.add_argument("--severity", help="AVAILABILITY, ERROR, PERFORMANCE, RESOURCE_CONTENTION, CUSTOM_ALERT")
    p.add_argument("--service", help="only problems affecting services whose name contains this")
    p.add_argument("--text", help="title contains (case-insensitive)")
    p.add_argument("--max", type=int, default=50)
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_problems)

    d = sub.add_parser("problem", help="one problem: root cause, evidence, impact")
    d.add_argument("id", help="display id (P-12345) or problem id")
    add_time(d, "30d")
    d.add_argument("--evidence", type=int, default=15, help="evidence lines to show (default 15)")
    d.add_argument("--json", action="store_true")
    d.set_defaults(fn=cmd_problem)

    e = sub.add_parser("entities", help="find services, process groups, hosts … by name")
    e.add_argument("--type", default="SERVICE", help="SERVICE (default), PROCESS_GROUP, HOST, APPLICATION, …")
    e.add_argument("--name", help="name contains")
    e.add_argument("--exact", action="store_true", help="name equals")
    add_time(e, "3d")
    e.add_argument("--max", type=int, default=50)
    e.add_argument("--json", action="store_true")
    e.set_defaults(fn=cmd_entities)

    m = sub.add_parser("metric", help="service response time, failure rate, throughput (or any metric selector)")
    m.add_argument("name", nargs="?", help=", ".join(METRICS))
    m.add_argument("--selector", help="raw metric selector instead of a name")
    m.add_argument("--service", help="service name contains")
    m.add_argument("--exact", action="store_true", help="service name equals")
    m.add_argument("--entity", help="entity id, e.g. SERVICE-1234ABCD5678EF90")
    m.add_argument("--resolution", help="1m, 5m, 1h, Inf (default: Dynatrace picks)")
    m.add_argument("--points", action="store_true", help="print every data point")
    m.add_argument("--max-series", type=int, default=10)
    add_time(m, "2h")
    m.add_argument("--json", action="store_true")
    m.set_defaults(fn=cmd_metric)

    v = sub.add_parser("events", help="deployments, restarts, config changes …")
    add_time(v, "1d")
    v.add_argument("--type", help="event type, e.g. CUSTOM_DEPLOYMENT, PROCESS_RESTART, ERROR_EVENT")
    v.add_argument("--service", help="only events on services whose name contains this")
    v.add_argument("--max", type=int, default=50)
    v.add_argument("--json", action="store_true")
    v.set_defaults(fn=cmd_events)
    return ap


def main(argv=None):
    args = build_parser().parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    try:
        args.fn(args)
    except (CliError, projcfg.ConfigError, token_store.TokenError) as e:
        print("ERROR: %s" % e, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
