"""Project / environment configuration.

Two optional sources, merged (user wins):
  * repo file  `.claude/sap-commerce.json`, found by walking up from the working dir;
    shared by a team, usually one project.
  * user file  `~/.config/sap-commerce/config.json` (override: $SAP_COMMERCE_CONFIG);
    personal, any number of projects.
The pre-0.4 names (`.claude/sap-commerce-kibana-logs.json`, `~/.config/sap-commerce-kibana-logs/`,
$SAP_KIBANA_CONFIG) are still read when the new ones are absent.

Schema (both files):
  {"projects": {"<project>": {
      "paths": ["~/work/<project>"],          # optional: working dirs that select this project
      "ownPackages": ["com.example"],         # optional: --ours filter, stack-frame highlighting
      "notes": "free text shown to the agent", # optional: project rules
      "envs": {"<env name>": {"code": "s1", "logs": "https://dashboards-sf-..."}}}}}
Per env, `logs` is the Cloud Logging dashboard URL (`url` is accepted as an alias).
A repo file may instead hold a single project: {"project": "<name>", "envs": {...}, ...}.
With no config at all, environments are auto-detected from the open tabs.
"""
import json
import os
from urllib.parse import urlsplit

from chrome_session.tabs import ALLOWED_HOST_SUFFIX, is_logging_url

REPO_CONFIG = os.path.join(".claude", "sap-commerce.json")
LEGACY_REPO_CONFIG = os.path.join(".claude", "sap-commerce-kibana-logs.json")
DEFAULT_USER_CONFIG = os.path.expanduser("~/.config/sap-commerce/config.json")
LEGACY_USER_CONFIG = os.path.expanduser("~/.config/sap-commerce-kibana-logs/config.json")


def _user_config_path():
    env = os.environ.get("SAP_COMMERCE_CONFIG") or os.environ.get("SAP_KIBANA_CONFIG")
    if env:
        return env
    if not os.path.isfile(DEFAULT_USER_CONFIG) and os.path.isfile(LEGACY_USER_CONFIG):
        return LEGACY_USER_CONFIG
    return DEFAULT_USER_CONFIG


USER_CONFIG = _user_config_path()


class ConfigError(Exception):
    pass


def _read(path):
    try:
        with open(path) as f:
            return json.load(f)
    except OSError:
        return None
    except ValueError as e:
        raise ConfigError("Invalid JSON in %s: %s" % (path, e))


def find_repo_config(start):
    d = os.path.abspath(start)
    while True:
        for name in (REPO_CONFIG, LEGACY_REPO_CONFIG):
            p = os.path.join(d, name)
            if os.path.isfile(p):
                return p
        parent = os.path.dirname(d)
        if parent == d:
            return None
        d = parent


def _normalize_env(e):
    """`url` is the pre-0.4 name of `logs`; when both are given, `logs` wins."""
    if not isinstance(e, dict) or "url" not in e:
        return e
    e = dict(e)
    url = e.pop("url")
    e.setdefault("logs", url)
    return e


def _normalize_project(p):
    if not isinstance(p, dict) or not isinstance(p.get("envs"), dict):
        return p
    p = dict(p)
    p["envs"] = {n: _normalize_env(e) for n, e in p["envs"].items()}
    return p


def normalize(data):
    """Return ({project: cfg}, default project name or None)."""
    if not data:
        return {}, None
    if "project" in data:
        cfg = {k: v for k, v in data.items() if k != "project"}
        return {data["project"]: _normalize_project(cfg)}, data["project"]
    projects = {n: _normalize_project(p) for n, p in data.get("projects", {}).items()}
    return projects, (next(iter(projects)) if len(projects) == 1 else None)


def deep_merge(base, over):
    out = dict(base)
    for k, v in over.items():
        out[k] = deep_merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def load(cwd=None, user_path=None):
    """Merged config: {"projects", "repoDefault", "sources"}."""
    repo_path = find_repo_config(cwd or os.getcwd())
    repo_projects, repo_default = normalize(_read(repo_path) if repo_path else None)
    user_path = user_path or USER_CONFIG
    user_projects, _ = normalize(_read(user_path))
    projects = deep_merge(repo_projects, user_projects)
    validate(projects)
    return {"projects": projects,
            "repoDefault": repo_default,
            "sources": [p for p in (repo_path, user_path if os.path.isfile(user_path) else None) if p]}


def validate(projects):
    """Refuse dashboard URLs outside SAP Cloud Logging hosts (a repo file is not trusted for that)."""
    for pname, p in projects.items():
        for ename, e in ((p or {}).get("envs") or {}).items():
            url = (e or {}).get("logs")
            if url and not is_logging_url(url):
                raise ConfigError("Project '%s', env '%s': logs URL %r is not an https URL under %s"
                                  % (pname, ename, url, ALLOWED_HOST_SUFFIX))


def _path_match_len(cwd, paths):
    cwd = os.path.abspath(cwd)
    best = 0
    for p in paths or []:
        p = os.path.abspath(os.path.expanduser(p))
        if cwd == p or cwd.startswith(p.rstrip(os.sep) + os.sep):
            best = max(best, len(p))
    return best


def resolve_project(cfg, requested=None, cwd=None):
    """Return (name, project cfg), or (None, {}) when nothing is configured (zero-config mode)."""
    projects = cfg["projects"]
    if requested:
        if requested not in projects:
            raise ConfigError("Unknown project '%s'. Configured: %s"
                              % (requested, ", ".join(sorted(projects)) or "none"))
        return requested, projects[requested]
    if cfg.get("repoDefault") in projects:
        return cfg["repoDefault"], projects[cfg["repoDefault"]]
    scored = sorted(((_path_match_len(cwd or os.getcwd(), p.get("paths")), n) for n, p in projects.items()),
                    reverse=True)
    if scored and scored[0][0] > 0:
        return scored[0][1], projects[scored[0][1]]
    if len(projects) == 1:
        name = next(iter(projects))
        return name, projects[name]
    if not projects:
        return None, {}
    raise ConfigError("Several projects configured and none matches the working dir; pass --project: "
                      + ", ".join(sorted(projects)))


def origin_of(url):
    p = urlsplit(url)
    return "%s://%s" % (p.scheme, p.netloc)


def env_for_origin(project, origin):
    for name, e in (project.get("envs") or {}).items():
        if e.get("logs") and origin_of(e["logs"]) == origin:
            return name, e
    return None, None


def env_for_code(project, code):
    for name, e in (project.get("envs") or {}).items():
        if not e.get("logs") and str(e.get("code", "")).lower() == str(code).lower():
            return name
    return None


def url_for_env(project, wanted):
    w = wanted.lower()
    for name, e in (project.get("envs") or {}).items():
        if w in (name.lower(), str(e.get("code", "")).lower()):
            return e.get("logs")
    return None
