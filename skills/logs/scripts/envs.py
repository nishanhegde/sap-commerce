"""Environment labels for logging instances, auto-detected and cached.

Each CCv2 environment (p1, s1, d1, ...) has its own Cloud Logging instance, so an origin maps
to exactly one environment. Detection reads the proxy pods' `environment` annotation.
Configured names (config.py) take precedence over the p/s/d naming heuristic used here.
"""
import json
import os
import time

CACHE_PATH = os.path.expanduser("~/.cache/sap-commerce/env-cache.json")
CACHE_TTL = 24 * 3600

NAMES = {"p": "prod", "s": "stage", "d": "dev"}
ALIASES = {"production": "prod", "staging": "stage", "development": "dev"}

ENV_FIELD = "kubernetes.annotations.environment.keyword"


def name_for_code(code):
    return NAMES.get((code or "?")[0].lower(), code)


def label(code, name=None, source="detected"):
    return {"code": code, "name": name or name_for_code(code), "source": source}


def matches(lbl, wanted):
    """True when `wanted` (prod/stage/dev, an alias, or a code like s1) names this label."""
    w = ALIASES.get(wanted.lower(), wanted.lower())
    return w in (str(lbl.get("name", "")).lower(), str(lbl.get("code", "")).lower())


def _read(path):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def from_cache(origin, now=None, path=None):
    entry = _read(path or CACHE_PATH).get(origin)
    if entry and (now or time.time()) - entry.get("at", 0) < CACHE_TTL:
        return label(entry["code"], entry.get("name"), "cache")
    return None


def save_cache(origin, lbl, path=None):
    path = path or CACHE_PATH
    data = _read(path)
    data[origin] = {"code": lbl["code"], "name": lbl["name"], "at": time.time()}
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        json.dump(data, f, indent=1)


def detection_body(window):
    return {"size": 0, "query": {"range": {"@timestamp": {"gte": "now-" + window}}},
            "aggs": {"env": {"terms": {"field": ENV_FIELD, "size": 5}}}}


def code_from_buckets(buckets):
    """Single environment code, or None when absent or mixed (never guess)."""
    keys = [b["key"] for b in buckets if b.get("doc_count")]
    return keys[0] if len(keys) == 1 else None
