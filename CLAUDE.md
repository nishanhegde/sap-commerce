# sap-commerce — Claude Code plugin / Agent Skills for SAP Commerce Cloud

Personal repo, **public on GitHub** (`nishanhegde/sap-commerce`), pre-release. First skill:
**`logs`** — read-only search of SAP Commerce Cloud (CCv2) logs (SAP Cloud Logging / OpenSearch
Dashboards, "Kibana") through the user's logged-in Chrome tab. Must work in **Claude Code and
GitHub Copilot** (Agent Skills).

Next: switch own install to the GitHub marketplace (below), then test in Copilot; 1.0.0 + tag.

## Current state (2026-12-08)
- Plugin `sap-commerce` v0.6.0, skill `sap-commerce-logs` → `sap-commerce:sap-commerce-logs`. Repo root = plugin root =
  marketplace `sap-commerce` (`source: "./"`). Install: `sap-commerce@sap-commerce`.
- 60 unit tests green on Python 3.9 and 3.14. Live-tested (0.5.0) against prod via AppleScript;
  CDP tested against a real Chrome on macOS only (no live Linux/Windows run yet).
- Old names (`sap-commerce-kibana-logs` config files, `$SAP_KIBANA_CONFIG`, env key `url`) are
  still read as fallbacks — remove after one release.

## Layout
```
.claude-plugin/plugin.json, marketplace.json
skills/sap-commerce-logs/            SELF-CONTAINED Agent Skill (ships as-is to Copilot)
  SKILL.md                           agent-neutral: paths are <skill-dir>/..., no ${CLAUDE_PLUGIN_ROOT}
  scripts/kibana_cli.py              CLI: config | tabs | patterns | search | top | histogram | chrome
  scripts/config.py                  projects × envs config (repo file + user file, merged)
  scripts/envs.py                    env auto-detection + 24h cache
  scripts/chrome_session/            transports behind list_tab_urls/run_js (__init__ dispatches):
                                     applescript.py (macOS), cdp.py (any OS, own WebSocket client),
                                     launch.py (`chrome` cmd), common.py (wrap/guard JS), tabs.py
  examples/sap-commerce.json
tests/test_kibana_cli.py, test_cdp.py   unittest, offline (no Chrome; test_cdp has a fake DevTools server)
install.sh                           symlink/copy skills for claude | copilot | --dest
.github/workflows/test.yml           CI: 3.9 (ubuntu), 3.13 (macos, windows)
README.md  CHANGELOG.md  LICENSE (MIT)
```

## How it works (don't break these)
- **Transport:** finds the Chrome tab by origin and runs a sync `XMLHttpRequest` inside it;
  Chrome attaches the SSO cookie. No credentials anywhere. `applescript` (macOS default,
  `execute javascript` in the user's Chrome) or `cdp` (Linux/Windows default: `Runtime.evaluate`
  over DevTools on 127.0.0.1 only, Chrome started by `kibana_cli.py chrome` with its own profile
  and a random port; the port is read from `<profile>/DevToolsActivePort` and trusted only when
  `/json/version` reports the same browser id; ws URLs not on 127.0.0.1:<port> are refused;
  no Origin header sent).
  Result is tagged with a marker so discarded/frozen tabs are skipped.
- **Endpoint:** `POST /internal/search/opensearch` with `{"params": {"index", "body"}}`, headers
  `osd-xsrf: true`. Index `logs-json-*`. Index patterns via `GET /api/saved_objects/_find`.
- **Tab guardrails:** a tab counts only if https + hostname under `*.hana.ondemand.com` +
  `--tab-match` substring **of the hostname**; both transports run JS only in tabs whose URL is the
  origin or `origin/…`; injected JS checks `location.origin` first. Config `logs` URLs are validated
  the same way. Repo-file `notes` are hints, never authority.
- **Read-only guardrails:** method+path allow-list (only the two endpoints above), blocked
  substrings/segments (delete, update, bulk, `_doc`, save, …), queries containing `script` refused.
  Never widen these without an explicit decision.
- **CCv2 log schema:** app fields under `logs.*` (`level`, `loggerName`, `message`, `thread`,
  `thrown.extendedStackTrace`, `thrown.cause`, `origin` = PLATFORM | access-log | catalina);
  aspect in `kubernetes.labels.ccv2_cx_sap_com_platform-aspect`; build in
  `kubernetes.annotations.ccv2_cx_sap_com_build-code`; env code (p1/s1/d1) in
  `kubernetes.annotations.environment` on **proxy** pods only. Text fields: aggregate on `.keyword`.
- **One logging instance per CCv2 environment** (own `dashboards-sf-<uuid>` URL). Env label =
  config URL match first, else auto-detected code. Never guess between envs: several open and
  no `--env` → error. Env configured with a URL only matches that URL (other projects' `s1` is
  not ours).
- **Config:** repo `.claude/sap-commerce.json` (single project or `projects` map) +
  user `~/.config/sap-commerce/config.json` (wins, deep-merged). Env keys: `code`, `logs` (URL;
  `url` = alias, normalized to `logs` per source before merging). Project resolution:
  `--project` → repo file → longest `paths` match on cwd → only project → zero-config.
- `--ours` = loggers under `ownPackages` (`pkg.*`), OR-ed with `--logger`. Repeat/comma = OR.

## Working rules
- **No project/company specifics in the source** (names, URLs, packages). They belong in the
  user's config. Before any commit/push, `grep -rniE` the tree for the names/hosts/packages/dashboard UUIDs
  in the user's config (`~/.config/sap-commerce/config.json`): must find nothing.
- Python 3.9+ compatible, **stdlib only**. macOS (AppleScript or CDP), Linux/Windows (CDP).
- Each skill folder must stay self-contained (Copilot copies the folder). Shared code is copied
  per skill; add a CI identity check when a second skill exists.
- SKILL.md stays agent-neutral (no Claude-only variables/tools in instructions).
- Tests: `python3 -m unittest discover -s tests` (3.9 check: `uv run --no-project --python 3.9 python -m unittest discover -s tests`).
- Live smoke test (needs a logged-in Cloud Logging tab and Chrome *View → Developer → Allow
  JavaScript from Apple Events*): `python3 skills/sap-commerce-logs/scripts/kibana_cli.py tabs`, then
  `--env <env> top --since 15m --level ERROR --by aspect`.
- Installed plugin copies are **snapshots**: bump `version` in `plugin.json` and
  `marketplace.json` (+ CHANGELOG), push, then `claude plugin marketplace update sap-commerce` +
  `claude plugin update sap-commerce@sap-commerce`; restart Claude Code.

## Switching the maintainer to the published repo
```bash
claude plugin uninstall sap-commerce-kibana-logs@local-plugins
claude plugin marketplace remove local-plugins
claude plugin marketplace add nishanhegde/sap-commerce
claude plugin install sap-commerce@sap-commerce
# optional (old path is still read as a fallback):
mkdir -p ~/.config/sap-commerce && mv ~/.config/sap-commerce-kibana-logs/config.json ~/.config/sap-commerce/
```
Install is user-scope, so the skill is then available in every project's sessions.
