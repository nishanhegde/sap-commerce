# Changelog

## 0.9.1 — 2026-12-08
- `sap-commerce-hac` approval dialog hardening (security review of 0.9.0): the production
  warning also appears when the tab's hostname has a production env code, whatever the config
  calls the env; env names are shown on one line; the full sha256 is shown; the preview shows
  the start and the end of a long script, cuts long lines and makes control and invisible
  characters (bidi overrides, zero-width) visible; dialog programs are started by absolute
  path with a minimal environment; kdialog gets the message HTML-escaped.
- Windows: the approval box opens on top of all windows (TopMost owner), not behind the
  active one.

## 0.9.0 — 2026-12-08
- `sap-commerce-hac`: new **write** commands `impex` (ImpEx import through HAC's ImpEx console)
  and `groovy` (HAC scripting console; rolled back unless `--commit`). Each run needs an
  explicit `--env` and the user's approval in a native dialog (macOS osascript, Windows
  MessageBox, Linux zenity/kdialog; Cancel is the default) that shows the environment,
  production warning, mode, sha256 and the start of the script. Without a screen the terminal
  asks for the env name; without either the run is refused. No flag skips the approval.
  ImpEx code execution (`#%` lines) is off unless `--enable-code-execution`. Emails in the
  output are masked. `query` is unchanged and still read-only.

## 0.8.0 — 2026-12-08
- **New skill `sap-commerce-dynatrace`:** read-only Dynatrace API v2 (`problems`, `problem`,
  `entities`, `metric`, `events`) with the user's own read-only API token. The token is kept in
  the macOS Keychain, Windows Credential Manager or Linux Secret Service (or an environment
  variable), bound to its environment URL, never printed; `token set | check | delete`.
  `token set` started by the agent opens a native password dialog, so no terminal is needed.
- Config: new per-env key `dynatrace`. `config.py` no longer imports the browser code and reads
  config files as UTF-8.

## 0.7.3 — 2026-12-08
- `sap-commerce-hac`: the query check is now a tokenizer and parser for a strict FlexibleSearch
  `SELECT` grammar instead of text patterns, after a third security review found more ways
  around the pattern checks (`TRIM(FROM {secret})`, a derived table after a comma in `FROM`).
  Anything outside the grammar is refused: e.g. `LIMIT`/`TOP`, `N'…'`, `?params`, quoted
  identifiers, non-ASCII characters outside strings. Personal attributes in subquery select
  lists now need `--show-personal-data`.

## 0.7.2 — 2026-12-08
- `sap-commerce-hac`: close remaining ways around the data checks (security review of 0.7.1):
  raw database columns outside `{…}` (`p_email`, `item_t0.p_x`) are refused; secret attributes
  are refused anywhere in the query, also in conditions and subqueries; `FROM` must name a
  `{Type}` (no derived tables); `UNION`/`INTERSECT`/`EXCEPT` are refused.

## 0.7.1 — 2026-12-08
- `sap-commerce-hac` hardening (from a security review of 0.7.0):
  - Backslashes are refused (on MySQL `\'` does not end a string, so a statement could hide
    inside what looks like a literal).
  - Function calls are checked against an allow-list (aggregates, string and date functions);
    `{…}` must be a plain type/attribute reference; quoted identifiers and `@` variables refused.
  - Secret attributes (password, token, …) can no longer be selected at all; personal attributes
    only as a plain column, so an alias or expression (`{email} AS x`, `LOWER({email})`) cannot
    get around the masking. `--show-personal-data` allows them.

## 0.7.0 — 2026-12-08
- **New skill `sap-commerce-hac`:** read-only FlexibleSearch in HAC through the logged-in HAC
  tab (`hac_cli.py config | tabs | chrome | query`). One `SELECT` only, `commit=false`, rows
  capped (default 100, max 1000), personal data hidden (`--show-personal-data` to show; secrets
  always hidden). No SQL console, Groovy scripting or ImpEx.
- Config: new per-env key `hac`. A repo file may only name hosts under
  `*.commerce.ondemand.com`; custom domains go in the user file.
- Browser messages are skill-neutral ("debug browser" instead of "logs browser").

## 0.6.0 — 2026-12-08
- **Renamed the skill `logs` → `sap-commerce-logs`** (folder `skills/sap-commerce-logs`), so it
  has a distinct name in Copilot and other agents. In Claude Code it is now
  `sap-commerce:sap-commerce-logs`. `install.sh` removes an old `logs` install it made; re-run it
  after pulling (a copied `logs` folder installed by hand must be deleted by hand).
- Repo is public.

## 0.5.1 — 2026-12-07 (private)
- Security (CDP): the browser started by `chrome` uses a **random** DevTools port. The CLI reads
  it from `<profile>/DevToolsActivePort` and trusts the endpoint only when `/json/version`
  reports the same browser id, so a program squatting on a port is never used. A fixed
  `--cdp-port` that another program already holds is refused by `chrome`.
- `--cdp-port` / `$SAP_COMMERCE_CDP_PORT` are now optional (no 9222 default).
  `chrome --profile` replaced by `$SAP_COMMERCE_CHROME_PROFILE`, used by every command.

## 0.5.0 — 2026-12-07 (private)
- **Linux and Windows:** new Chrome DevTools Protocol transport (`--browser cdp`, default
  outside macOS). It talks to a Chrome started with `--remote-debugging-port` and its own
  profile, on 127.0.0.1 only; standard library only (small built-in WebSocket client).
- New command `chrome`: starts that browser (Chrome, Chromium or Edge; `$SAP_COMMERCE_CHROME`)
  with the profile `~/.cache/sap-commerce/chrome-profile` and opens the project's dashboards.
- `chrome` passes only https URLs, after `--`, so none can be read as a Chrome flag.
- New options `--browser auto|applescript|cdp` (`$SAP_COMMERCE_BROWSER`) and `--cdp-port`
  (`$SAP_COMMERCE_CDP_PORT`). `config` shows the transport in use.
- Same guardrails on both transports: tab URL must be the origin or `origin/…`, the injected
  script checks `location.origin`, read-only allow-list unchanged.
- Output no longer fails on consoles that cannot print every character (Windows code pages).
- CI: tests also on Windows.

## 0.4.1 — 2026-12-07 (private)
- Security: logging tabs are matched on the **hostname** only, must be https and under
  `*.hana.ondemand.com` (before, the match string anywhere in the URL was enough).
- Security: AppleScript runs only in tabs whose URL is exactly the origin or `origin/…`
  (no look-alike hosts), and the injected script checks `location.origin` before each request.
- Security: configured `logs` URLs outside `*.hana.ondemand.com` are refused; SKILL.md treats
  `notes` as hints that never override the user or the read-only rules.

## 0.4.0 — 2026-12-07 (private)
- Renamed the plugin `sap-commerce-kibana-logs` → `sap-commerce`; the skill is `sap-commerce:logs`.
  The repo root is now the plugin root and its own marketplace (`sap-commerce`).
- Config files renamed: `.claude/sap-commerce.json`, `~/.config/sap-commerce/config.json`
  (`$SAP_COMMERCE_CONFIG`). The old names are still read when the new ones are absent.
- Cache moved to `~/.cache/sap-commerce/` (rebuilt automatically).
- Env setting `logs` for the dashboard URL; `url` stays accepted as an alias.
- `install.sh` to install the skill for Claude Code (without the plugin) or GitHub Copilot.
- README: install, troubleshooting, all CLI options, security notes, disclaimer.
- CI: unit tests on Python 3.9 (Linux) and 3.13 (macOS).

## 0.3.1
- Local-only plugin `sap-commerce-kibana-logs`: read-only search, top, histogram, env
  auto-detection, projects × envs configuration.
