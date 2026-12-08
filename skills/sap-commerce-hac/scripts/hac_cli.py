#!/usr/bin/env python3
"""Read-only FlexibleSearch in SAP Commerce HAC through a logged-in Chrome tab.

Subcommands: config, tabs, chrome, query. Only the FlexibleSearch console is used: SELECT
queries, never committed, row count capped. No SQL console, Groovy scripting or ImpEx.
Personal data (emails, phone numbers, addresses, secrets) is hidden unless asked for.
Browser transport: AppleScript on macOS, Chrome DevTools Protocol elsewhere (--browser).
"""
import argparse
import json
import os
import re
import sys
from urllib.parse import urlencode, urlsplit

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import config as projcfg  # noqa: E402
import chrome_session  # noqa: E402
from chrome_session import ChromeSessionError, list_tab_urls, origin_of, run_js  # noqa: E402
from chrome_session import launch as browser_launch  # noqa: E402

DEFAULT_ROWS = 100
MAX_ROWS = 1000
MAX_QUERY = 20000
PAGE = "/console/flexsearch"
EXECUTE = "/console/flexsearch/execute"
ZERO_CONFIG_PATH = "/hac"

NAMES = {"p": "prod", "s": "stage", "d": "dev"}
ALIASES = {"production": "prod", "staging": "stage", "development": "dev"}
_HOST_CODE_RE = re.compile(r"-([a-z]\d{1,2})-public\.")


class CliError(Exception):
    pass


# ---------- read-only guard: a strict FlexibleSearch SELECT grammar ----------
#
# The query is tokenized and parsed; anything outside this grammar is refused, so text that the
# database would read differently (comments, escapes, extra statements, raw columns, derived
# tables, unknown functions) never reaches HAC:
#   query  := SELECT [DISTINCT] item {, item} FROM from [WHERE expr] [GROUP BY expr {, expr}]
#             [HAVING expr] [ORDER BY (expr | alias) [ASC|DESC] {, …}]
#   from   := '{' Type['!'] [[AS] a] {[LEFT|RIGHT|INNER] [OUTER] JOIN Type['!'] [[AS] b] ON expr} '}'
#   item   := expr [[AS] alias]
#   expr   := OR / AND / NOT, comparisons, [NOT] LIKE | IN (list | subquery) | BETWEEN,
#             IS [NOT] NULL, + - * / %, numbers, 'strings', NULL, {attribute}, (expr),
#             '{{' query '}}', EXISTS ('{{' query '}}'), CASE … END, CAST(expr AS type),
#             allow-listed functions
#   {attribute} := '{' [alias '.'] name ['[' lang ']'] [':o'] '}'
# Bare identifiers (raw columns such as p_email or item_t0.p_x) are not part of it.

_TOKEN_RE = re.compile(r"(?P<ws>[ \t\r\n]+)|(?P<str>'(?:[^']|'')*')|(?P<num>\d+(?:\.\d+)?)"
                       r"|(?P<ident>[A-Za-z_][A-Za-z0-9_]*)|(?P<op><>|!=|<=|>=|[=<>+\-*/%(),{}.\[\]:!])")
KEYWORDS = {
    "select", "from", "where", "group", "by", "having", "order", "asc", "desc", "and", "or", "not",
    "in", "is", "null", "like", "between", "exists", "case", "when", "then", "else", "end", "as",
    "distinct", "join", "left", "right", "inner", "outer", "on", "union", "intersect", "except",
    "all", "any", "true", "false", "cast", "limit", "top", "offset", "fetch", "for", "into",
}
SAFE_FUNCTIONS = {
    "count", "min", "max", "sum", "avg", "lower", "upper", "coalesce", "isnull", "nullif",
    "substring", "substr", "left", "right", "length", "len", "trim", "ltrim", "rtrim", "concat",
    "replace", "abs", "round", "floor", "ceiling", "ceil", "year", "month", "day", "hour", "minute",
    "datediff", "dateadd", "datepart", "getdate", "getutcdate", "now",
}
PERSON_TYPE_RE = re.compile(r"^(\w*customer|\w*user|\w*employee|\w*address|principal\w*|contact\w*)$", re.I)
_COMPARISONS = ("=", "<>", "!=", "<", ">", "<=", ">=")


def tokenize(q):
    toks, i = [], 0
    while i < len(q):
        m = _TOKEN_RE.match(q, i)
        if not m:
            if q[i] == "'":
                raise CliError("Refused: unbalanced quote in query")
            raise CliError("Refused: character %r is not allowed in a query" % q[i])
        if m.lastgroup == "op" and q[i:i + 2] in ("--", "/*"):
            raise CliError("Refused: comments are not allowed in queries")
        if m.lastgroup != "ws":
            toks.append((m.lastgroup, m.group(0)))
        i = m.end()
    return toks


class _Parser(object):
    def __init__(self, toks):
        self.t, self.i, self.level = toks, 0, -1
        self.items = []       # (query level, bare {attribute} without alias, [attributes]) per select item
        self.types = []       # every type named in a FROM
        self.sinks = []       # attribute lists of the select items being parsed
        self.ref_spans = set()

    # -- token helpers --
    def peek(self, k=0):
        j = self.i + k
        return self.t[j] if j < len(self.t) else (None, None)

    def kw(self, *words):
        kind, text = self.peek()
        return kind == "ident" and text.lower() in words

    def take_kw(self, *words):
        if self.kw(*words):
            self.i += 1
            return True
        return False

    def expect_kw(self, word):
        if not self.take_kw(word):
            self.fail("expected %s" % word.upper())

    def op(self, *ops, **kw):
        kind, text = self.peek(kw.get("k", 0))
        return kind == "op" and text in ops

    def take_op(self, o):
        if self.op(o):
            self.i += 1
            return True
        return False

    def expect_op(self, o):
        if not self.take_op(o):
            self.fail("expected '%s'" % o)

    def fail(self, why):
        text = self.peek()[1]
        raise CliError("Refused: %s at %s (only a plain FlexibleSearch SELECT is allowed)"
                       % (why, repr(text) if text is not None else "end of query"))

    def name(self):
        """Any identifier: type codes and attribute names may be words like Order or order."""
        kind, text = self.peek()
        if kind != "ident":
            self.fail("expected a name")
        self.i += 1
        return text

    def alias(self):
        kind, text = self.peek()
        if kind != "ident" or text.lower() in KEYWORDS:
            self.fail("expected an alias")
        self.i += 1
        return text

    def at_alias(self):
        kind, text = self.peek()
        return kind == "ident" and text.lower() not in KEYWORDS

    def at_subquery(self):
        return self.op("{") and self.op("{", k=1)

    # -- grammar --
    def query(self):
        self.level += 1
        if not self.take_kw("select"):
            if self.level == 0:
                raise CliError("Refused: only SELECT queries are allowed (read-only tool)")
            self.fail("expected SELECT")
        self.take_kw("distinct")
        aliases = set()
        while True:
            self.select_item(aliases)
            if not self.take_op(","):
                break
        self.expect_kw("from")
        self.from_block()
        if self.take_kw("where"):
            self.expr()
        if self.take_kw("group"):
            self.expect_kw("by")
            self.expr_list()
        if self.take_kw("having"):
            self.expr()
        if self.take_kw("order"):
            self.expect_kw("by")
            while True:
                kind, text = self.peek()
                if kind == "ident" and text.lower() in aliases and not self.op("(", k=1):
                    self.i += 1
                else:
                    self.expr()
                self.take_kw("asc", "desc")
                if not self.take_op(","):
                    break
        self.level -= 1

    def select_item(self, aliases):
        start = self.i
        self.sinks.append([])
        self.expr()
        attrs = self.sinks.pop()
        bare = (start, self.i) in self.ref_spans
        if self.take_kw("as") or self.at_alias():
            aliases.add(self.alias().lower())
            bare = False
        self.items.append((self.level, bare, attrs))

    def from_block(self):
        if self.at_subquery() or not self.take_op("{"):
            self.fail("FROM must name a {Type} (no derived tables)")
        self.type_spec()
        while True:
            if self.take_kw("left", "right", "inner"):
                self.take_kw("outer")
                self.expect_kw("join")
            elif not self.take_kw("join"):
                break
            self.type_spec()
            self.expect_kw("on")
            self.expr()
        self.expect_op("}")

    def type_spec(self):
        self.types.append(self.name())
        self.take_op("!")
        if self.take_kw("as") or self.at_alias():
            self.alias()

    def subquery(self):
        self.expect_op("{")
        self.expect_op("{")
        self.query()
        self.expect_op("}")
        self.expect_op("}")

    def ref(self):
        start = self.i
        self.expect_op("{")
        parts = [self.name()]
        if self.take_op("."):
            parts.append(self.name())
        if self.take_op("["):
            self.name()
            self.expect_op("]")
        if self.take_op(":") and self.name().lower() != "o":
            self.fail("only the :o modifier is allowed")
        self.expect_op("}")
        attr = _norm(parts[-1])
        if any(p in attr for p in SECRET_PARTS):
            raise CliError("Refused: '%s' (secrets are never read, not even in a condition)" % ".".join(parts))
        for sink in self.sinks:
            sink.append(attr)
        self.ref_spans.add((start, self.i))

    def expr_list(self):
        self.expr()
        while self.take_op(","):
            self.expr()

    def expr(self):
        self.and_()
        while self.take_kw("or"):
            self.and_()

    def and_(self):
        self.not_()
        while self.take_kw("and"):
            self.not_()

    def not_(self):
        if self.take_kw("not"):
            self.not_()
        else:
            self.predicate()

    def predicate(self):
        self.sum_()
        if self.op(*_COMPARISONS):
            self.i += 1
            self.sum_()
            return
        neg = self.take_kw("not")
        if self.take_kw("like"):
            self.sum_()
        elif self.take_kw("between"):
            self.sum_()
            self.expect_kw("and")
            self.sum_()
        elif self.take_kw("in"):
            self.expect_op("(")
            if self.at_subquery():
                self.subquery()
            else:
                self.expr_list()
            self.expect_op(")")
        elif neg:
            self.fail("expected LIKE, IN or BETWEEN")
        elif self.take_kw("is"):
            self.take_kw("not")
            self.expect_kw("null")

    def sum_(self):
        self.term()
        while self.op("+", "-"):
            self.i += 1
            self.term()

    def term(self):
        self.unary()
        while self.op("*", "/", "%"):
            self.i += 1
            self.unary()

    def unary(self):
        if self.take_op("-"):
            self.unary()
        else:
            self.primary()

    def primary(self):
        kind, text = self.peek()
        if kind in ("num", "str"):
            self.i += 1
        elif self.at_subquery():
            self.subquery()
        elif self.op("{"):
            self.ref()
        elif self.take_op("("):
            if self.at_subquery():
                self.subquery()
            else:
                self.expr()
            self.expect_op(")")
        elif kind == "ident":
            self.word(text)
        else:
            self.fail("unexpected token")

    def word(self, text):
        w = text.lower()
        if w in ("null", "true", "false"):
            self.i += 1
        elif w == "exists":
            self.i += 1
            self.expect_op("(")
            if not self.at_subquery():
                self.fail("EXISTS needs a {{subquery}}")
            self.subquery()
            self.expect_op(")")
        elif w == "case":
            self.i += 1
            if not self.kw("when"):
                self.expr()
            if not self.kw("when"):
                self.fail("expected WHEN")
            while self.take_kw("when"):
                self.expr()
                self.expect_kw("then")
                self.expr()
            if self.take_kw("else"):
                self.expr()
            self.expect_kw("end")
        elif w == "cast":
            self.i += 1
            self.expect_op("(")
            self.expr()
            self.expect_kw("as")
            self.alias()
            if self.take_op("("):
                self.number()
                if self.take_op(","):
                    self.number()
                self.expect_op(")")
            self.expect_op(")")
        elif self.op("(", k=1):
            if w not in SAFE_FUNCTIONS:
                raise CliError("Refused: function '%s' is not on the read-only allow-list" % text)
            self.i += 2
            if not self.take_op(")"):
                if not (w == "count" and self.take_op("*")):
                    self.take_kw("distinct")
                    self.expr_list()
                self.expect_op(")")
        elif w in KEYWORDS:
            self.fail("unexpected keyword")
        else:
            raise CliError("Refused: raw column %r; reference attributes as {attribute}" % text)

    def number(self):
        if self.peek()[0] != "num":
            self.fail("expected a number")
        self.i += 1


def check_query(query, show_personal=False):
    """Allow a single FlexibleSearch SELECT (see the grammar above); refuse everything else.

    Secret attributes are refused anywhere. Personal attributes may be selected only as a plain
    {attribute} column of the main SELECT, so the result masking sees them; elsewhere in a select
    list (alias, expression, subquery) only with show_personal. Conditions may use them.
    """
    q = (query or "").strip()
    if not q:
        raise CliError("Empty query")
    if len(q) > MAX_QUERY:
        raise CliError("Query longer than %d characters" % MAX_QUERY)
    if "\\" in q:
        raise CliError("Refused: backslash in query (string escapes differ between databases)")
    p = _Parser(tokenize(q))
    p.query()
    if p.peek()[0] is not None:
        p.fail("unexpected text after the query")
    person = any(PERSON_TYPE_RE.match(t) for t in p.types)
    for level, bare, attrs in p.items:
        personal = [a for a in attrs if a in PERSONAL_COLUMNS or (person and a in PERSON_NAME_COLUMNS)]
        if personal and not show_personal and not (level == 0 and bare):
            raise CliError("Refused: personal attribute '%s' only as a plain column of the main SELECT "
                           "(it is then hidden), not in an expression, subquery or with an alias"
                           % personal[0])
    return q


# ---------- personal data ----------

PERSONAL_COLUMNS = {
    "email", "emailaddress", "contactemail", "originaluid", "phone", "phone1", "phone2",
    "cellphone", "mobile", "mobilephone", "fax", "firstname", "lastname", "middlename",
    "middlename2", "birthday", "dateofbirth", "streetname", "streetnumber", "line1", "line2",
    "building", "appartment", "apartment", "postalcode", "zipcode", "pobox", "iban", "bic",
    "accountnumber", "cardnumber", "ccowner", "subscriptionid", "ipaddress", "customerip",
}
SECRET_PARTS = ("password", "passwd", "token", "secret", "apikey", "privatekey", "credential")
# On person types `name` is a full name (on Product it is not), so hide it there too.
PERSON_TYPES_RE = re.compile(r"(?:\{\{?|\bjoin)\s*(\w*Customer|\w*User|\w*Employee|\w*Address|Principal\w*|Contact\w*)\b", re.I)
PERSON_NAME_COLUMNS = {"name", "displayname"}
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
HIDDEN = "<hidden>"


def _norm(header):
    h = str(header or "").lower()
    if h.startswith("p_"):
        h = h[2:]
    h = h.rsplit(".", 1)[-1]
    return re.sub(r"[^a-z0-9]", "", h)


def is_personal_column(header, person_query=False):
    h = _norm(header)
    return (h in PERSONAL_COLUMNS or any(part in h for part in SECRET_PARTS)
            or (person_query and h in PERSON_NAME_COLUMNS))


def mask(headers, rows, show_personal=False, query=""):
    """Return (rows, hidden column names). Secrets are always hidden; emails in any cell too."""
    person = bool(PERSON_TYPES_RE.search(query or ""))
    hidden = [i for i, h in enumerate(headers)
              if is_personal_column(h, person) and (not show_personal or any(p in _norm(h) for p in SECRET_PARTS))]
    out = []
    for row in rows:
        new = []
        for i, v in enumerate(row):
            if i in hidden and v not in (None, ""):
                v = HIDDEN
            elif not show_personal and isinstance(v, str):
                v = _EMAIL_RE.sub("<email>", v)
            new.append(v)
        out.append(new)
    return out, [headers[i] for i in hidden]


# ---------- environments ----------

def label(code, name=None, source="hostname"):
    return {"code": code, "name": name or NAMES.get((code or "?")[0].lower(), code), "source": source}


def matches(lbl, wanted):
    w = ALIASES.get(wanted.lower(), wanted.lower())
    return w in (str(lbl.get("name", "")).lower(), str(lbl.get("code", "")).lower())


def code_from_host(host):
    """CCv2 default hosts carry the env code (…-p1-public.…); custom domains do not."""
    m = _HOST_CODE_RE.search(host or "")
    return m.group(1) if m else None


def _under(url, origin, path):
    if not (url == origin or url.startswith(origin + "/")):
        return False
    rest = url[len(origin):]
    return not path or rest == path or rest.startswith(path + "/") or rest.startswith(path + "?") \
        or rest.startswith(path + "#")


def is_zero_config_tab(url):
    try:
        p = urlsplit(url)
        p.port
    except ValueError:
        return False
    host = (p.hostname or "").lower()
    return (p.scheme == "https" and host.endswith(projcfg.CCV2_HAC_HOST_SUFFIX)
            and (p.path == ZERO_CONFIG_PATH or p.path.startswith(ZERO_CONFIG_PATH + "/")))


def label_tabs(project, urls):
    """Split open tabs into (this project's [(origin, path, label)], other HAC bases).

    An env with a `hac` URL matches that URL only. Without any configured `hac` URL, open HAC
    tabs on the CCv2 domain are used, labelled from the env code in their hostname; envs
    configured with a code only claim the tabs carrying that code.
    """
    envs_cfg = project.get("envs") or {}
    configured = {n: e for n, e in envs_cfg.items() if (e or {}).get("hac")}
    mine, other, seen = [], [], set()
    for url in urls:
        hit = None
        for name, e in configured.items():
            origin, path = projcfg.hac_base(e["hac"])
            if _under(url, origin, path):
                hit = (origin, path, label(e.get("code", name), name, "config"))
                break
        if not hit and is_zero_config_tab(url):
            origin = origin_of(url)
            code = code_from_host(urlsplit(url).hostname)
            if configured:
                other.append(origin + ZERO_CONFIG_PATH)
            elif not envs_cfg:
                hit = (origin, ZERO_CONFIG_PATH, label(code or "unknown", None if code else "unknown"))
            else:
                name = next((n for n, e in envs_cfg.items()
                             if code and str((e or {}).get("code", "")).lower() == code), None)
                if name:
                    hit = (origin, ZERO_CONFIG_PATH, label(code, name, "hostname"))
                else:
                    other.append(origin + ZERO_CONFIG_PATH)
        if hit and (hit[0], hit[1]) not in seen:
            seen.add((hit[0], hit[1]))
            mine.append(hit)
    return mine, sorted(set(other) - {o + p for o, p, _ in mine})


def describe(lbl, project_name=None):
    env = "ENV=%s (%s)" % (lbl["name"], lbl["code"])
    return "PROJECT=%s %s" % (project_name, env) if project_name else env


def choose_env(labelled, wanted, project, project_name=None):
    """Pick one open HAC; never guess between environments."""
    if wanted:
        hits = [t for t in labelled if matches(t[2], wanted)]
        if not hits:
            url = projcfg.url_for_env(project, wanted, key="hac")
            msg = "No open HAC tab for env '%s'%s. Open %s in Chrome and log in." % (
                wanted, (" of project '%s'" % project_name) if project_name else "",
                url or "its HAC (https://backoffice.<…>.commerce.ondemand.com/hac)")
            if labelled:
                msg += "\nCurrently open: " + ", ".join(describe(t[2], project_name) for t in labelled)
            raise CliError(msg)
        if len(hits) > 1:
            raise CliError("Several HAC tabs match env '%s':\n  %s"
                           % (wanted, "\n  ".join(o + p for o, p, _ in hits)))
        return hits[0]
    if not labelled:
        where = "the browser started by 'hac_cli.py chrome'" if chrome_session.current()[0] == "cdp" else "Chrome"
        raise CliError("No HAC tab open in %s%s. Open the environment's HAC and log in."
                       % (where, (" for project '%s'" % project_name) if project_name else ""))
    if len(labelled) > 1:
        raise CliError("Several environments are open; pass --env:\n  "
                       + "\n  ".join("%s  %s%s" % (describe(l, project_name), o, p) for o, p, l in labelled))
    return labelled[0]


def resolve_project(args):
    name, project = projcfg.resolve_project(projcfg.load(), args.project)
    args.project_name = name
    return project


# ---------- transport ----------

# Runs in the tab: fetch the FlexibleSearch page for a fresh CSRF token (also detects an
# expired session: HAC redirects to its login page), then POST the query with commit=false.
_QUERY_JS = '''
var base=%(base)s;
var p=new XMLHttpRequest();p.open("GET",base+"/console/flexsearch",false);p.send();
var pageUrl=location.origin+base+"/console/flexsearch";
if(p.status!==200||(p.responseURL&&p.responseURL.indexOf(pageUrl)!==0)){return {login:true,status:p.status};}
var doc=new DOMParser().parseFromString(p.responseText,"text/html");
var t=doc.querySelector('meta[name="_csrf"]'),h=doc.querySelector('meta[name="_csrf_header"]');
if(!t){return {login:true,status:p.status};}
var hn=(h&&/^[A-Za-z0-9-]+$/.test(h.content))?h.content:"X-CSRF-TOKEN";
var x=new XMLHttpRequest();x.open("POST",base+"/console/flexsearch/execute",false);
x.setRequestHeader("Content-Type","application/x-www-form-urlencoded; charset=UTF-8");
x.setRequestHeader("Accept","application/json");
x.setRequestHeader(hn,t.content);
x.send(%(form)s);
var r;try{r=JSON.parse(x.responseText);}catch(e){r=x.responseText.slice(0,2000);}
return {status:x.status,body:r};
'''


def build_form(query, max_rows, user, locale, show_personal=False):
    if not 1 <= max_rows <= MAX_ROWS:
        raise CliError("--max-rows must be 1..%d" % MAX_ROWS)
    return {"flexibleSearchQuery": check_query(query, show_personal), "sqlQuery": "", "maxCount": str(max_rows),
            "user": user, "locale": locale, "dataSource": "master", "commit": "false"}


def build_js(path, form):
    if form.get("commit") != "false" or form.get("sqlQuery"):
        raise CliError("Refused: only uncommitted FlexibleSearch is allowed")
    check_query(form["flexibleSearchQuery"], show_personal=True)  # build_form checked masking rules
    return _QUERY_JS % {"base": json.dumps(path), "form": json.dumps(urlencode(form))}


def _exception_text(exc):
    if isinstance(exc, dict):
        return str(exc.get("message") or exc.get("localizedMessage") or json.dumps(exc))[:1500]
    return str(exc)[:1500]


def execute(origin, path, form, timeout):
    res = run_js(origin, build_js(path, form), timeout=timeout)
    if res.get("login") or res.get("status") in (401, 403):
        raise CliError("HAC session expired or not logged in (HTTP %s). Reload the HAC tab in Chrome "
                       "and log in again." % res.get("status"))
    data = res.get("body")
    if res.get("status") != 200 or not isinstance(data, dict):
        raise CliError("HTTP %s: %s" % (res.get("status"), str(data)[:1500]))
    if data.get("exception"):
        raise CliError("FlexibleSearch error: " + _exception_text(data["exception"]))
    return data


# ---------- formatting ----------

def _cell(v, max_cell):
    s = "" if v is None else (v if isinstance(v, str) else json.dumps(v))
    s = s.replace("\t", " ").replace("\r", " ").replace("\n", " ")
    return s if len(s) <= max_cell else s[:max_cell] + "…"


def format_result(data, args):
    headers = [h if str(h or "").strip() else "col%d" % (i + 1) for i, h in enumerate(data.get("headers") or [])]
    rows = data.get("resultList") or []
    rows, hidden = mask(headers, rows, args.show_personal_data, getattr(args, "query_text", ""))
    if args.json:
        return [json.dumps({"headers": headers, "rows": rows, "hidden": hidden}, indent=1)]
    count = data.get("resultCount", len(rows))
    lines = ["# %s  rows=%s (max %d)  time=%sms" % (args.env_desc, count, args.max_rows,
                                                    data.get("executionTime", "?"))]
    if hidden:
        lines.append("# personal data hidden in: %s" % ", ".join(hidden))
    if len(rows) >= args.max_rows:
        lines.append("# result cut at --max-rows %d; narrow the query or raise --max-rows" % args.max_rows)
    lines.append("\t".join(_cell(h, args.max_cell) for h in headers))
    lines += ["\t".join(_cell(v, args.max_cell) for v in r) for r in rows]
    return lines


# ---------- commands ----------

def open_hacs(args):
    project = resolve_project(args)
    return project, label_tabs(project, list_tab_urls())


def cmd_tabs(args):
    _, (mine, other) = open_hacs(args)
    if not mine and not other:
        print("No HAC tabs open.")
    for o, p, lbl in mine:
        print("%-40s source=%-10s %s%s" % (describe(lbl, args.project_name), lbl["source"], o, p))
    for o in other:
        print("%-40s %-17s %s" % ("(other project / not configured)", "", o))


def cmd_config(args):
    cfg = projcfg.load()
    print("sources: %s" % (", ".join(cfg["sources"]) or "none (zero-config: HAC tabs on *%s)"
                           % projcfg.CCV2_HAC_HOST_SUFFIX))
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
        print("  env %-10s code=%-4s hac=%s" % (env, e.get("code", "?"), e.get("hac", "-")))
    if project.get("notes"):
        print("  notes: %s" % project["notes"])


def cmd_chrome(args):
    """Start the debug-enabled browser for the CDP transport, opening the project's HACs."""
    urls = []
    for u in args.url or []:
        if not projcfg.is_hac_url(u, trusted=True):
            raise CliError("--url %r is not a plain https URL" % u)
        urls.append(u)
    if not args.url:
        _, project = projcfg.resolve_project(projcfg.load(), args.project)
        wanted = (args.env or "").lower()
        for name, e in (project.get("envs") or {}).items():
            if e.get("hac") and (not wanted or wanted in (name.lower(), str(e.get("code", "")).lower())):
                urls.append(e["hac"])  # validated by config.load()
    _, port = chrome_session.current()
    print(browser_launch.launch(port=port or 0, urls=urls))
    print("Opened: %s" % (", ".join(urls) if urls else "(no configured hac URL; open the HAC in that window)"))
    print("Log in once in that window; the profile keeps the session. Then: --browser cdp tabs")


def read_query(args):
    if args.file:
        with open(args.file, encoding="utf-8") as f:
            return f.read()
    if args.query == "-":
        return sys.stdin.read()
    if not args.query:
        raise CliError("Give the query as an argument, '-' for stdin, or --file")
    return args.query


def cmd_query(args):
    args.query_text = read_query(args)
    form = build_form(args.query_text, args.max_rows, args.as_user, args.locale, args.show_personal_data)
    if args.dry_run:
        print(json.dumps(form, indent=2))
        return
    project, (mine, _) = open_hacs(args)
    origin, path, lbl = choose_env(mine, args.env, project, args.project_name)
    args.env_desc = describe(lbl, args.project_name)
    data = execute(origin, path, form, args.timeout)
    print("\n".join(format_result(data, args)))


def build_parser():
    ap = argparse.ArgumentParser(prog="hac_cli", description=__doc__)
    ap.set_defaults(env_desc="ENV=?", project_name=None)
    ap.add_argument("--project", help="configured project; default from repo config, working dir or the only one")
    ap.add_argument("--env", help="env name or code (prod, stage, p1, s1, ...); required when several are open")
    ap.add_argument("--timeout", type=int, default=90)
    ap.add_argument("--browser", choices=("auto", "applescript", "cdp"),
                    help="transport: applescript (macOS), cdp (any OS, Chrome with remote debugging); "
                         "default $SAP_COMMERCE_BROWSER or auto")
    ap.add_argument("--cdp-port", type=int, help="fixed DevTools port (default $SAP_COMMERCE_CDP_PORT, else the "
                                                 "random port of the browser started by `chrome`)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("config", help="show configuration, projects, envs and notes").set_defaults(fn=cmd_config)
    sub.add_parser("tabs", help="list open HAC tabs with project/env labels").set_defaults(fn=cmd_tabs)
    c = sub.add_parser("chrome", help="start Chrome with remote debugging for --browser cdp")
    c.add_argument("--url", action="append", help="HAC URL to open (default: the project's hac URLs)")
    c.set_defaults(fn=cmd_chrome, force_cdp=True)

    q = sub.add_parser("query", help="run a read-only FlexibleSearch query")
    q.add_argument("query", nargs="?", help="FlexibleSearch SELECT, or '-' to read stdin")
    q.add_argument("--file", help="read the query from a file")
    q.add_argument("--max-rows", type=int, default=DEFAULT_ROWS, help="1..%d (default %d)" % (MAX_ROWS, DEFAULT_ROWS))
    q.add_argument("--as-user", default="admin", help="HAC 'user' the search runs as (default admin)")
    q.add_argument("--locale", default="en", help="locale for localized attributes (default en)")
    q.add_argument("--max-cell", type=int, default=300, help="characters per cell (default 300)")
    q.add_argument("--json", action="store_true", help="headers and rows as JSON")
    q.add_argument("--show-personal-data", action="store_true",
                   help="do not hide emails, names, phones, addresses (secrets stay hidden)")
    q.add_argument("--dry-run", action="store_true", help="print the request, do not run it")
    q.set_defaults(fn=cmd_query)
    return ap


def main(argv=None):
    args = build_parser().parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    try:
        browser = "cdp" if getattr(args, "force_cdp", False) else args.browser
        chrome_session.configure(browser, args.cdp_port)
        args.fn(args)
    except (CliError, ChromeSessionError, projcfg.ConfigError, OSError) as e:
        print("ERROR: %s" % e, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
