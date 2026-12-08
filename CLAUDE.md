# sap-commerce — Claude Code plugin / Agent Skills for SAP Commerce Cloud

Personal repo, **public on GitHub** (`nishanhegde/sap-commerce`), pre-release. Skills, both
through the user's logged-in Chrome tab:
**`sap-commerce-logs`** — search CCv2 logs (SAP Cloud Logging / OpenSearch Dashboards, "Kibana");
**`sap-commerce-hac`** — FlexibleSearch in HAC (read-only) + ImpEx import / Groovy (writes, user-approved per run); **`sap-commerce-dynatrace`** — Dynatrace API v2
with the user's read-only API token (no browser). Must work in **Claude Code and GitHub Copilot**
(Agent Skills).

Next: live-test HAC via CDP and on a `*.commerce.ondemand.com` host (zero-config); 1.0.0 + tag.

## Current state (2026-12-08)
- Plugin `sap-commerce` v0.9.0, skills `sap-commerce-logs`, `sap-commerce-hac`, `sap-commerce-dynatrace` → `sap-commerce:<skill>`. Repo root = plugin root =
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
skills/sap-commerce-hac/             SELF-CONTAINED: SKILL.md, scripts/hac_cli.py (config | tabs | chrome | query),
                                     + identical copies of config.py and chrome_session/
tests/test_kibana_cli.py, test_cdp.py, test_hac_cli.py   unittest, offline (test_cdp: fake DevTools server)
skills/sap-commerce-dynatrace/       SELF-CONTAINED: SKILL.md, scripts/dynatrace_cli.py (config | token set|check|delete
                                     | problems | problem | entities | metric | events), token_store.py, + config.py copy
tests/test_dynatrace_cli.py          offline (fake opener; real Credential Manager round trip on Windows CI only)
tests/test_shared_code.py            fails when the shared copies differ between skills (SHARED_BY_SKILL)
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
- **HAC:** env key `hac` = HAC base URL (origin + context path, usually `/hac`). Repo file: host
  must be under `*.commerce.ondemand.com`; user file: any plain https URL (validated per source
  before merging). Zero-config: tabs on `*.commerce.ondemand.com` under `/hac`, env code from
  the hostname (`-p1-public.`). In the tab: GET `<base>/console/flexsearch` for the CSRF meta
  (also detects login redirect), then POST `<base>/console/flexsearch/execute` (form:
  flexibleSearchQuery, sqlQuery="", maxCount, user, locale, dataSource, commit=false).
  `check_query` = tokenizer + recursive-descent parser for a strict FlexibleSearch SELECT
  grammar (documented above `_TOKEN_RE`); anything outside it is refused. Don't go back to
  regex/denylist checks: three security-review rounds found bypasses in those. Extend the
  grammar instead. Secret attributes refused anywhere; personal ones only as a bare `{attr}`
  item of the main SELECT unless `--show-personal-data`; no raw columns, derived tables,
  UNION, comments, backslashes, functions off SAFE_FUNCTIONS.
  Live-tested 0.7.0 on stage (custom domain, AppleScript): response = {headers, resultList,
  resultCount, executionTime, exception, query, …}; COUNT columns have an empty header (→ colN).
  Personal-data columns masked + emails in any cell; secrets always; `name`/`displayName` too
  when the query reads Customer/User/Employee/Address/Principal*/Contact* types. No SQL console —
  never add it without an explicit decision.
- **HAC writes (decided 2026-12-08, 0.9.0):** `impex` (POST `<base>/console/impex/import`, form
  as HAC's page: scriptContent, validationEnum, maxThreads, encoding, Spring `_x=on` checkbox
  markers; result in `#impexResultSuccess|#impexResultFailed` data-level/data-result + `<pre>`)
  and `groovy` (POST `<base>/console/scripting/execute`: script, scriptType=groovy, commit;
  JSON executionResult/outputText/stacktraceText). Explicit `--env` required. Every run goes
  through `approval.ask` (scripts/approval.py, HAC only): native dialog with Cancel default,
  message via env var (never script source); terminal fallback needs the env name typed; else
  refused. Never add a --yes flag, env var or other bypass. ImpEx code execution off by default.
- **Dynatrace:** session auth is NOT possible: API v2 answers 401 to the web session, and the
  internal `/e/<env>/rest/…` UI endpoints refuse requests without the UI's CSRF token
  ("protected command", 499). Don't try to get around that (decided 2026-12-08); use the
  token. Env key `dynatrace` = env URL (`https://<cluster>.observability.cloud.sap/e/<id>`;
  repo file: only `*.observability.cloud.sap` / `*.live.dynatrace.com`). Token store account =
  that exact URL, so a token is only sent to the URL it was stored for; env var
  `SAP_COMMERCE_DYNATRACE_TOKEN_<ID>` keyed by env id. GET-only allow-list
  (problems, problems/{id}, entities, metrics/query, events); redirects never followed;
  token scrubbed from errors; `token set` asks via getpass on a TTY, else via a native dialog
  (osascript / PowerShell Get-Credential / zenity|kdialog) so the agent can start it without
  ever seeing the token (Windows/Linux dialogs untested live).

## Working rules
- **No project/company specifics in the source** (names, URLs, packages). They belong in the
  user's config. Before any commit/push, `grep -rniE` the tree for the names/hosts/packages/dashboard UUIDs
  in the user's config (`~/.config/sap-commerce/config.json`): must find nothing.
- Python 3.9+ compatible, **stdlib only**. macOS (AppleScript or CDP), Linux/Windows (CDP).
- Each skill folder must stay self-contained (Copilot copies the folder). Shared code
  (`scripts/config.py`, `scripts/chrome_session/`) is copied per skill: edit it in
  `sap-commerce-logs`, then copy to the other skills (dynatrace: config.py only);
  `test_shared_code` enforces identity. config.py does not import chrome_session.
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
