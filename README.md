# sap-commerce

SAP Commerce Cloud (CCv2) skills for coding agents: Claude Code, GitHub Copilot and other agents
that support [Agent Skills](https://agentskills.io).

> Not affiliated with, endorsed by or supported by SAP. "SAP" and "SAP Commerce Cloud" are
> trademarks of SAP SE.

| Skill | What it does |
|---|---|
| `sap-commerce-logs` | Read-only search of CCv2 logs in SAP Cloud Logging / OpenSearch Dashboards ("Kibana"), for any project and environment |
| `sap-commerce-hac` | FlexibleSearch in HAC (the Administration Console), read-only: one `SELECT`, never committed, personal data hidden. Also ImpEx import and Groovy scripts, each run approved by you in a dialog. See [HAC](#hac-flexiblesearch-sap-commerce-hac) |
| `sap-commerce-dynatrace` | Read-only Dynatrace: problems and root cause, service response time / failure rate / throughput, deployments and other events, with your own API token. See [Dynatrace](#dynatrace-sap-commerce-dynatrace) |

Ask things like *"top errors on prod in the last hour"*, *"show stack traces from our code on
stage"*, *"did the cronjob run tonight?"*, *"which build is deployed on stage?"* or
*"is product 12345 in the online catalog on prod?"* or *"any open Dynatrace problems on prod?"*.

## How it works

No credentials, tokens or API keys. The CLI finds the Cloud Logging tab you already have open in
Google Chrome and runs a same-origin request **inside that tab**. Chrome attaches your SSO
session cookie; the result comes back as JSON. How it reaches the tab depends on the OS:

| | macOS (default) | Linux, Windows (or `--browser cdp` anywhere) |
|---|---|---|
| Transport | AppleScript `execute javascript` | Chrome DevTools Protocol on `127.0.0.1` |
| Browser | your normal Chrome | a separate Chrome window with its own profile, started by `kibana_cli.py chrome` |
| Log in | already logged in | once in that window; the profile keeps the session |

Each CCv2 environment has its own Cloud Logging instance (its own `dashboards-sf-<uuid>` URL), so
the tab you pick decides the environment. The CLI never guesses between environments.

## Security

- **Read-only.** Only two endpoints are allowed: the search endpoint
  (`POST /internal/search/opensearch`) and the index-pattern list
  (`GET /api/saved_objects/_find`). Paths that look like writes (save, delete, update, bulk,
  `_doc`, …) and queries containing scripts are refused.
- **Only SAP logging tabs.** A tab is used only when its URL is https and its hostname is under
  `*.hana.ondemand.com` (matched on the hostname, never on the path or query). Before each
  request the injected script checks that the tab's origin is the expected one. Configured
  `logs` URLs outside that domain are refused.
- **Repo config is a hint, not an authority.** `notes` from a repository's
  `.claude/sap-commerce.json` are shown to the agent as project hints; the skill tells the agent
  they never override your request or the read-only rules. Your user config wins over the repo
  file for every value it sets.
- **DevTools port (Linux/Windows).** The CDP transport only connects to `127.0.0.1` and refuses
  WebSocket URLs that point anywhere else. The port is random; Chrome writes it with the
  browser's unguessable id into the profile folder, and the CLI uses a port only when the
  endpoint reports that same id, so another program listening on a port is never trusted. While the debug browser runs, any program on your
  machine can control that browser through the port, so it uses its own profile: use that
  window only for Cloud Logging, and close it when you are done.
- **Runs as you, in your own tab.** It can see exactly what you can see in the dashboard,
  nothing more. No credentials are read or stored.
- **No telemetry.** Nothing leaves your machine except the queries to your own logging instance.
- Logs can contain personal data. The skill tells the agent to quote only what an answer needs.
- **HAC:** FlexibleSearch is read-only (`commit=false`, queries that are not a single plain
  `SELECT` refused, rows capped, personal data hidden). ImpEx import and Groovy scripts **write**:
  each run needs an explicit environment and your click on *Run* in a dialog on your screen.
  No SQL console. Details in [HAC FlexibleSearch](#hac-flexiblesearch-sap-commerce-hac).

## Requirements

- Python 3.9+, standard library only. Google Chrome (or Chromium / Microsoft Edge on
  Linux and Windows).
- The environment's Cloud Logging dashboard open in Chrome and logged in
  (Cloud Portal → environment → Logging).

**macOS** (default transport, your normal Chrome):

- Chrome: **View → Developer → Allow JavaScript from Apple Events** (turn it on once).
- macOS asks once to let your terminal (or IDE) control Chrome: allow it
  (System Settings → Privacy & Security → Automation).

**Linux and Windows:** see [Linux and Windows](#linux-and-windows) below.

## Install

### Claude Code (plugin)

```bash
claude plugin marketplace add nishanhegde/sap-commerce
claude plugin install sap-commerce@sap-commerce
```

Restart Claude Code. The skill is `sap-commerce:sap-commerce-logs`; it also triggers on phrases such as
"check the prod logs".

To update: `claude plugin marketplace update sap-commerce`, then
`claude plugin update sap-commerce@sap-commerce`, then restart. Installed plugins are snapshots,
so an update needs a new `version` in `.claude-plugin/plugin.json` and `marketplace.json`.

For development, add your clone instead: `claude plugin marketplace add /path/to/sap-commerce`.

### GitHub Copilot (VS Code agent mode, Copilot CLI)

Copilot has no plugin marketplace for this; you install the skill folder itself. Each folder
under `skills/` is a self-contained Agent Skill (`SKILL.md` plus its scripts, no
Claude-specific paths), so the same folder works in Copilot.

**1. Install.** Clone the repo (anywhere), then run
the install script:

```bash
git clone https://github.com/nishanhegde/sap-commerce.git ~/src/sap-commerce
cd ~/src/sap-commerce
./install.sh --target copilot                      # personal: ~/.copilot/skills/sap-commerce-*, every project
./install.sh --dest /path/to/repo/.github/skills   # or: one repository only (--copy to commit it)
```

The default is a symlink to your clone, so `git pull` updates the skill. `--copy` copies the
folder instead (use it when you commit the skill into another repository's `.github/skills`,
since a symlink to your clone would not work for teammates). Uninstall with
`./install.sh --target copilot --remove`.

**2. Allow macOS to control Chrome.** Same requirements as above (Chrome *Allow JavaScript from
Apple Events*, dashboard tab open and logged in). The Automation prompt now names the app that
runs the command: **Visual Studio Code** for VS Code, or your terminal app for Copilot CLI.
On Linux and Windows there is no such prompt; instead start the debug browser once with
`kibana_cli.py chrome` and log in there (see [Linux and Windows](#linux-and-windows)).

**3. Use it.**

- **VS Code:** open Copilot Chat in **Agent** mode (skills are not used in Ask or Edit mode) and
  ask, e.g. *"top errors on prod in the last hour"*. Copilot picks the skill from its
  description; to call it explicitly, type `/sap-commerce-logs` (or `/sap-commerce-hac`) in the chat. Reload the window
  (*Developer: Reload Window*) after installing so the skill is discovered.
- **Copilot CLI:** start `copilot` in your project and ask the same way. `/skills list` shows
  whether the skills were found; `/skills reload` picks it up without restarting.
- The skill runs `python3 <skill-dir>/scripts/kibana_cli.py …` in the terminal. Copilot asks
  before each terminal command; approve it, or allow `python3` for the session. The
  `allowed-tools` line in `SKILL.md` is a Claude Code feature and is ignored by Copilot.
- Project config works the same: Copilot reads `<repo>/.claude/sap-commerce.json` and
  `~/.config/sap-commerce/config.json` through the CLI (the `.claude` folder name is just where
  the file lives).

**Notes**

- Local agents only. The Copilot **cloud** coding agent (assigning an issue to Copilot on
  GitHub) runs on a remote machine with no Chrome tab, so the skill cannot work there.
- VS Code also reads `~/.claude/skills`. If you use `--target all` (or `--target claude` and
  `--target copilot`), VS Code may list the skill twice; install one of them.
- Copilot support is not yet verified on every Copilot client; please report what you find.

### Other Agent Skills agents

`./install.sh --dest <that agent's skills dir>` works for any agent that reads Agent Skills and
can run terminal commands. `./install.sh --target claude` installs into `~/.claude/skills/sap-commerce-logs`
for Claude Code without the plugin; don't combine that with the plugin, or Claude Code lists the
skill twice.

## Linux and Windows

There is no AppleScript, so the CLI talks to Chrome through the Chrome DevTools Protocol
(CDP). Chrome only allows that when it is started with `--remote-debugging-port`, and not on
your everyday profile, so the skill uses a **separate Chrome window with its own profile**
(`~/.cache/sap-commerce/chrome-profile`).

1. Start it (the agent can do this for you):

   ```bash
   python3 skills/sap-commerce-logs/scripts/kibana_cli.py chrome            # Windows: py -3 ... or python ...
   python3 skills/sap-commerce-logs/scripts/kibana_cli.py chrome --env prod # only that env's dashboard
   ```

   It opens the `logs` URLs of your configured project. Without configuration it opens an
   empty window: open the dashboard there yourself (Cloud Portal → environment → Logging).
2. **Log in once in that window.** The profile keeps the session, so next time only step 1.
3. Use the skill as usual (`tabs`, `--env prod top …`).

Settings:

| Setting | Meaning |
|---|---|
| `--browser auto\|applescript\|cdp` or `$SAP_COMMERCE_BROWSER` | `auto` (default) = AppleScript on macOS, CDP elsewhere. `cdp` also works on macOS |
| `--cdp-port N` or `$SAP_COMMERCE_CDP_PORT` | fixed DevTools port, e.g. for a Chrome you started yourself. Default: none, the browser started by `chrome` picks a random port and the CLI reads it from the profile |
| `$SAP_COMMERCE_CHROME` | browser executable, when Chrome is not found (e.g. Edge, Chromium, a portable Chrome) |
| `$SAP_COMMERCE_CHROME_PROFILE` | another profile directory (default `~/.cache/sap-commerce/chrome-profile`) |

Chrome is looked up as `google-chrome`, `google-chrome-stable`, `chromium`,
`chromium-browser`, `microsoft-edge` on Linux, and under Program Files / AppData
(`Google\Chrome`, `Chromium`, `Microsoft\Edge`) on Windows.

`install.sh` is a bash script; on Windows copy `skills/sap-commerce-logs` into your agent's skills folder
instead (e.g. `%USERPROFILE%\.copilot\skills\sap-commerce-logs`), or run it from Git Bash / WSL with `--copy`.

Status: tested against a real Chrome (macOS, CDP transport) and offline in CI on Linux and
Windows; not yet tried against a live Cloud Logging instance from a Linux or Windows machine.

## HAC FlexibleSearch (sap-commerce-hac)

Runs FlexibleSearch in the environment's HAC through your logged-in HAC tab, the same way the
logs skill uses the Cloud Logging tab. Open HAC in Chrome and log in
(`https://backoffice.<…>.commerce.ondemand.com/hac` on CCv2), then ask, e.g. *"how many
products are in the staged catalog on stage?"* or *"did the full catalog sync finish on prod?"*.
It can also run an ImpEx import or a Groovy script for you, each run only after you approve it
(see [ImpEx import and Groovy](#impex-import-and-groovy-writes-approved-per-run)).

```bash
H=skills/sap-commerce-hac/scripts/hac_cli.py
python3 $H tabs                                                    # open HACs with PROJECT/ENV labels
python3 $H --env prod query 'SELECT COUNT({pk}) FROM {Product}'
python3 $H --env stage query "SELECT {code}, {name} FROM {Product} WHERE {code} = '123'" --max-rows 5
python3 $H --env prod query --file query.fxs --json
python3 $H --env prod query 'SELECT …' --dry-run                   # print the request only
```

- **`query` is read-only.** Only the FlexibleSearch console endpoint is called, always with
  `commit=false` and an empty SQL field. Before anything is sent, the CLI parses the query
  against a strict FlexibleSearch `SELECT` grammar and refuses everything else: writes, `;`,
  comments, `UNION`, `LIMIT`/`TOP`, raw database columns outside `{…}`, derived tables in
  `FROM`, functions off an allow-list (aggregates, string and date functions), backslashes,
  quoted identifiers, `?params`. Text inside string literals is data, so
  `WHERE {code} = 'delete'` is fine.
  Rows: `--max-rows`, default 100, max 1000.
- **Personal data hidden:** columns such as email, first/last name, phone, street, postal code,
  IBAN and card numbers show `<hidden>`, and email addresses in any cell show `<email>`.
  `--show-personal-data` turns that off (the skill tells the agent to use it only when you ask);
  passwords, tokens and secrets stay hidden regardless and cannot be selected. Personal
  attributes may only be selected as a plain `{attr}` column (no alias or expression), so the
  masking always sees them.
- **Login:** your HAC session. When it has expired, the CLI says so; log in again in the tab.
  Every query runs as your HAC user and appears in HAC's own logs.
- **Environments:** add `hac` per environment in the config (below), or leave it out: open HAC
  tabs on `*.commerce.ondemand.com/hac` are then labelled from the env code in the hostname
  (`-p1-public.` → prod). A repo config file may only name HAC hosts under
  `*.commerce.ondemand.com`; put a custom domain in your user file.
- The search runs as HAC's *user* `admin` by default (`--as-user` to change), like the HAC page.
- Linux/Windows: `hac_cli.py chrome` opens the configured HAC URLs in the debug browser (the same
  one the logs skill uses).
- Status: live-tested on macOS (AppleScript) against a CCv2 stage HAC on a custom domain.

### ImpEx import and Groovy (writes, approved per run)

```bash
python3 $H --env stage impex --file products.impex          # ImpEx import (always committed)
python3 $H --env stage groovy --file check.groovy           # Groovy, transaction rolled back
python3 $H --env stage groovy --file fix.groovy --commit    # Groovy, database changes kept
```

- **You approve every run.** The agent is told to show you the whole script and the
  environment in the chat first. Then the CLI opens a dialog on your screen, with Cancel as the
  default button, and runs only when you click *Run*. The dialog shows:
  - the environment and HAC URL, with a `*** PRODUCTION ***` warning when the env is named
    prod, has a `p…` code, or the HAC hostname has a production code (`-p1-public.`), whatever
    the config calls it;
  - what will happen (ImpEx import, or Groovy with commit/rollback) and the ImpEx mode;
  - the script's full sha256 (the CLI prints the same hash, so you can match it with the chat);
  - the script: all of it when short, else the first 20 and last 10 lines; long lines are cut,
    and control or invisible characters (bidi overrides, zero-width spaces) are shown as `\uXXXX`.
- **Why a dialog and not a terminal prompt:** the agent runs the CLI with its own stdin, so it
  could answer a terminal question itself; it cannot click a window on your screen. Without a
  screen (SSH, server) the terminal asks you to type the env name; with neither, nothing runs.
  There is no flag or environment variable that skips the approval, and every failure (dialog
  cancelled, closed, timed out after 10 minutes, could not start) means nothing runs.
- **Dialog per OS:**

  | OS | Dialog | Needs |
  |---|---|---|
  | macOS | `osascript` dialog | nothing extra (live-tested) |
  | Windows | PowerShell message box, opens on top of other windows | Windows PowerShell 5.1 (built in) and a desktop session (not tested live yet) |
  | Linux desktop | `zenity` (GNOME) or `kdialog` (KDE) | one of them in `/usr/bin` or `/bin`, and `DISPLAY`/`WAYLAND_DISPLAY` (not tested live yet) |
  | Linux headless / SSH | terminal prompt: type the env name | an interactive terminal; else refused |

  The dialog program is started by its absolute path with a minimal environment, so a
  different program earlier on `PATH` is never used.
- **What it does not protect against:** an agent with unrestricted shell access could still
  reach HAC through the browser without this CLI. The dialog guards the skill's own path; your
  agent's tool permissions are the other half.
- `--env` is required: a write never goes to an environment picked automatically.
- ImpEx: `IMPORT_STRICT`, 1 thread and **code execution off** by default (`--relaxed`,
  `--max-threads N`, `--legacy-mode`, `--enable-code-execution` to change). The result is HAC's
  message plus the lines that failed; exit code 2 when HAC reports an error.
- Groovy: rolled back by default. Rollback only undoes the database transaction: mails, files,
  remote calls, cache changes or started cronjobs still happen. `--commit` keeps the changes.
- `--dry-run` prints the request without asking or running it. Emails in the output are masked
  unless `--show-personal-data`.
- Status: Groovy (rollback) and a failing ImpEx live-tested on a CCv2 stage HAC (macOS); a
  successful ImpEx import's message not yet seen live.

## Dynatrace (sap-commerce-dynatrace)

Dynatrace's API does not accept the web session, so this skill does not use the browser: Python
calls the **Dynatrace API v2** directly over HTTPS with **your own API token**, one per
environment. Works the same on macOS, Linux and Windows, in Claude Code and Copilot.

**Setup, once per environment:**

1. In Dynatrace: *Access tokens → Generate new token* with **read scopes only**:
   `problems.read`, `entities.read`, `metrics.read`, `events.read`. Give it an expiry date.
2. Add the environment URL (the Dynatrace tab's URL up to the environment id) to your user
   config: `"prod": {"code": "p1", "dynatrace": "https://<cluster>.observability.cloud.sap/e/<environment id>"}`.
3. Store the token: ask the agent (*"set up the Dynatrace token for prod"*) or run `token set`
   yourself. Run by the agent, it opens a native password dialog on your screen (macOS dialog,
   Windows credential prompt, zenity/kdialog on Linux); in a terminal it asks with hidden
   input. The token goes straight into the password store and never through the chat.
   ```bash
   python3 skills/sap-commerce-dynatrace/scripts/dynatrace_cli.py --env prod token set
   python3 skills/sap-commerce-dynatrace/scripts/dynatrace_cli.py --env prod token check
   ```

| Where the token is kept | |
|---|---|
| macOS | Keychain (service `sap-commerce-dynatrace`) |
| Windows | Credential Manager (target `sap-commerce-dynatrace:<URL>`) |
| Linux desktop | Secret Service / GNOME Keyring / KWallet, via `secret-tool` (package `libsecret-tools`); dialog via `zenity` or `kdialog` |
| Linux headless (SSH, server, WSL without WSLg) | no keyring or dialog: set the environment variable, or run `token set` in a terminal |
| any OS | environment variable `SAP_COMMERCE_DYNATRACE_TOKEN_<ENV ID>` (exact name shown by `config`), checked first |

```bash
D=skills/sap-commerce-dynatrace/scripts/dynatrace_cli.py
python3 $D config                                        # envs, Dynatrace URLs, token stored or not
python3 $D --env prod problems --open
python3 $D --env prod problem P-12345                    # root cause, evidence, impact
python3 $D --env prod entities --name api                # find a service
python3 $D --env prod metric response-time --service api --since 6h --resolution 15m
python3 $D --env prod events --type CUSTOM_DEPLOYMENT --since 2d
```

**Security:** GET only, on `problems`, `entities`, `metrics/query` and `events`. Each token is
stored under the exact environment URL it belongs to and only ever sent there; redirects are
not followed (they would carry the token elsewhere). The token is never printed, logged or put
on a command line, and error messages are scrubbed of it. A repo config may only name
Dynatrace hosts under `*.observability.cloud.sap` or `*.live.dynatrace.com`. The agent is told
never to ask for a token in the chat; `token set` asks in a dialog instead. Network: same reach as the Dynatrace
web UI (VPN); proxy via `HTTPS_PROXY`, company CA via `SSL_CERT_FILE`.

## Configuration (optional)

Without configuration, each open dashboard tab is labelled automatically from its own logs: the
CCv2 environment code `p1`, `s1`, `d1`… → prod, stage, dev. Detection results are cached for
24 hours in `~/.cache/sap-commerce/`.

Configure projects to get your own environment names, dashboard URLs, packages and notes. Two
files are read and merged; the user file wins:

| File | Scope |
|---|---|
| `<repo>/.claude/sap-commerce.json` | shared with the team; found by walking up from the working dir |
| `~/.config/sap-commerce/config.json` (or `$SAP_COMMERCE_CONFIG`) | personal; any number of projects |

Repo file (one project). See [`skills/sap-commerce-logs/examples/sap-commerce.json`](skills/sap-commerce-logs/examples/sap-commerce.json):

```json
{
  "project": "acme",
  "ownPackages": ["com.acme"],
  "notes": "Optional project rules shown to the agent.",
  "envs": {
    "prod":  { "code": "p1", "logs": "https://dashboards-sf-<uuid>....hana.ondemand.com" },
    "stage": { "code": "s1", "logs": "https://dashboards-sf-<uuid>....hana.ondemand.com",
               "hac":  "https://backoffice.<…>.commerce.ondemand.com/hac" },
    "uat":   { "code": "q1" }
  }
}
```

User file (several projects):

```json
{
  "projects": {
    "acme":  { "paths": ["~/work/acme"],  "envs": { "prod":  { "code": "p1", "logs": "https://..." } } },
    "other": { "paths": ["~/work/other"], "envs": { "stage": { "code": "s1", "logs": "https://..." } } }
  }
}
```

- **`logs`** is the env's Cloud Logging dashboard URL. `url` is accepted as an older name for it.
- **`dynatrace`** is the env's Dynatrace environment URL (used by `sap-commerce-dynatrace`).
- **`hac`** is the env's HAC base URL (used by `sap-commerce-hac`). From a repo file only
  `*.commerce.ondemand.com` hosts are accepted; custom domains go in the user file.
- **Project selection:** `--project`, else the repo file's project, else the longest matching
  `paths` entry for the working dir, else the only configured project.
- **Environment:** `--env` takes a name or a code (`prod`, `p1`). When several environments are
  open the CLI refuses to guess.
- An env with a `logs` URL is matched by URL only, so tabs of other projects are never mistaken
  for it. An env with only a `code` matches any open tab whose logs carry that code; add the URL
  when you work on several CCv2 subscriptions at once.
- `ownPackages` powers `--ours` and keeps your frames visible in long stack traces.
- `notes` are shown by `config`; the skill tells the agent to follow them.
- **Upgrading from 0.3:** the old files `.claude/sap-commerce-kibana-logs.json`,
  `~/.config/sap-commerce-kibana-logs/config.json` and `$SAP_KIBANA_CONFIG` are still read when
  the new ones are absent. Move them when convenient:
  `mkdir -p ~/.config/sap-commerce && mv ~/.config/sap-commerce-kibana-logs/config.json ~/.config/sap-commerce/`

## CLI

The agent runs this for you; you can also run it yourself from the repo root.

```bash
S=skills/sap-commerce-logs/scripts/kibana_cli.py
python3 $S config                                   # sources, projects, envs, notes
python3 $S tabs                                     # open tabs with PROJECT/ENV labels
python3 $S --env prod patterns                      # index patterns of that instance
python3 $S --env prod top --since 1h --level ERROR --by logger
python3 $S --env stage search --ours --has-exception --size 5 --stack 15
python3 $S --env prod histogram --since 6h --interval 30m --text "myCronJob"
python3 $S --env prod histogram --since 1h --interval 5m --split level
python3 $S --env prod search --origin access-log --lucene 'logs.contextMap.statusCode:>=500'
python3 $S --env stage top --by kubernetes.annotations.ccv2_cx_sap_com_build-code
```

Every result starts with `# PROJECT=… ENV=… (code)`.

**Global options** (before the command)

| Option | Meaning |
|---|---|
| `--env E` | environment name or code; required when several are open |
| `--project P` | configured project (default: see *Project selection*) |
| `--tab S` | extra URL substring, to choose between several tabs of the same env |
| `--tab-match S` | hostname substring that marks a logging tab (default `cloud.logs.services`, or `$KIBANA_TAB_MATCH`). Only https tabs under `*.hana.ondemand.com` are ever used |
| `--timeout N` | seconds per request (default 90) |
| `--browser B` | `auto` (default), `applescript` (macOS) or `cdp` (any OS); or `$SAP_COMMERCE_BROWSER` |
| `--cdp-port N` | fixed DevTools port for `cdp` (or `$SAP_COMMERCE_CDP_PORT`); default: the debug browser's own random port |

**Commands**

| Command | Options |
|---|---|
| `config`, `tabs`, `patterns` | none |
| `chrome` | starts Chrome with remote debugging for `cdp`: `--env E` opens that env's dashboard (default all configured), `--url U` opens a given dashboard |
| `search` | `--size N` (default 50, max 500), `--asc` oldest first, `--stack N` frames per exception (default 10, 0 = none), `--max-msg N` characters per message (default 2000), `--json` raw documents |
| `top --by F` | `F` = `logger`, `level`, `aspect`, `pod`, `message`, `exception` or any field; `--buckets N` (default 20) |
| `histogram` | `--interval 5m` (default), `--split F` sub-splits each bucket by a field (top 5) |

**Filters** (`search`, `top`, `histogram`)

`--since 1h` · `--from/--to` (UTC, e.g. `2026-01-31T10:00:00Z`) ·
`--aspect accstorefront|api|backgroundProcessing|backoffice` · `--level ERROR,WARN` ·
`--logger 'com.example.*'` · `--ours` · `--text "phrase"` · `--exclude "phrase"` ·
`--has-exception` · `--pod` · `--thread` · `--origin PLATFORM|access-log|catalina` ·
`--container platform|proxy|solr` · `--field name=value` · `--lucene '<query>'` ·
`--index` (default `logs-json-*`) · `--dry-run` prints the query only.
Repeat or comma-separate a flag for OR; different flags combine with AND.

## Troubleshooting

| Message | Fix |
|---|---|
| *Chrome blocks scripted JavaScript* | Chrome → View → Developer → Allow JavaScript from Apple Events |
| *macOS denied Automation access to Chrome* | System Settings → Privacy & Security → Automation → your terminal or IDE → enable Google Chrome |
| *No logging tab open* / *No open logging tab for env X* | Open that environment's Cloud Logging dashboard in Chrome and log in. The error shows the URL when it is configured |
| *Google Chrome is not running* | Start Chrome and open the dashboard |
| *HTTP 401/403* or *No usable tab* | The session expired or the tab was discarded: reload the tab and log in again |
| *Several environments are open; pass --env* | Name the environment: `--env prod` |
| *Several tabs match env* | Pass `--tab <part of the URL>` or close the extra tab |
| *Several projects configured* | Pass `--project`, or add `paths` to the projects in your user config |
| *logs URL … is not an https URL under .hana.ondemand.com* | Fix that env's `logs` URL in the config file named in the message |
| A tab shows as *(other project / not configured)* | Its URL is not in the active project's config; add it as the env's `logs` URL |
| *No debug browser running for profile …* | Linux/Windows or `--browser cdp`: run `kibana_cli.py chrome`, log in in that window |
| *Port N is already used by another program* | Leave out `--cdp-port` / `$SAP_COMMERCE_CDP_PORT` (random port), or pick a free one |
| *DevTools did not come up* after `chrome` | A Chrome using the same profile is already open without remote debugging: close it and run `chrome` again |
| *osascript not found* | Not on macOS: pass `--browser cdp` or set `SAP_COMMERCE_BROWSER=cdp` |
| *tab is attached to another DevTools client* | Close the DevTools panel on that tab |
| *Timed out* | Narrow `--since` or add filters; or raise `--timeout` |
| An env label looks wrong | Delete `~/.cache/sap-commerce/env-cache.json` to re-detect |

## Development

```bash
python3 -m unittest discover -s tests       # offline, no Chrome needed
```

Live smoke test (needs a logged-in Cloud Logging tab): `python3 skills/sap-commerce-logs/scripts/kibana_cli.py tabs`,
then `--env <env> top --since 15m --level ERROR --by aspect`.

## Limitations

- macOS uses Google Chrome via AppleScript; other Chromium browsers only via `--browser cdp`
  (Chrome, Chromium and Edge are found automatically, others through `$SAP_COMMERCE_CHROME`). Linux and Windows need the separate remote-debugging window (see above).
- CCv2 Cloud Logging (OpenSearch Dashboards) only, not the legacy CCv2 Kibana stack.

## License

MIT, see [LICENSE](LICENSE). Changes: [CHANGELOG.md](CHANGELOG.md).
