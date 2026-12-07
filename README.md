# sap-commerce

SAP Commerce Cloud (CCv2) skills for coding agents: Claude Code, GitHub Copilot and other agents
that support [Agent Skills](https://agentskills.io).

> **Status: private pre-release (0.4.x).** For personal use while it is being tested. Not yet
> published.
>
> Not affiliated with, endorsed by or supported by SAP. "SAP" and "SAP Commerce Cloud" are
> trademarks of SAP SE.

| Skill | What it does |
|---|---|
| `logs` | Read-only search of CCv2 logs in SAP Cloud Logging / OpenSearch Dashboards ("Kibana"), for any project and environment |

Ask things like *"top errors on prod in the last hour"*, *"show stack traces from our code on
stage"*, *"did the cronjob run tonight?"* or *"which build is deployed on stage?"*.

## How it works

No credentials, tokens or API keys. The CLI finds the Cloud Logging tab you already have open in
Google Chrome and runs a same-origin request **inside that tab** (AppleScript
`execute javascript`). Chrome attaches your SSO session cookie; the result comes back as JSON.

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
- **Runs as you, in your own tab.** It can see exactly what you can see in the dashboard,
  nothing more. No credentials are read or stored.
- **No telemetry.** Nothing leaves your machine except the queries to your own logging instance.
- Logs can contain personal data. The skill tells the agent to quote only what an answer needs.

## Requirements

- macOS and Google Chrome (AppleScript). Python 3.9+, standard library only.
- Chrome: **View → Developer → Allow JavaScript from Apple Events** (turn it on once).
- macOS asks once to let your terminal (or IDE) control Chrome: allow it
  (System Settings → Privacy & Security → Automation).
- The environment's Cloud Logging dashboard open in Chrome and logged in
  (Cloud Portal → environment → Logging).

## Install

### Claude Code (plugin)

The repo is private, so the git credentials on your machine must have access to it
(`gh auth login` and `gh auth setup-git` do that).

```bash
claude plugin marketplace add nishanhegde/sap-commerce
claude plugin install sap-commerce@sap-commerce
```

Restart Claude Code. The skill is `sap-commerce:logs`; it also triggers on phrases such as
"check the prod logs".

To update: `claude plugin marketplace update sap-commerce`, then
`claude plugin update sap-commerce@sap-commerce`, then restart. Installed plugins are snapshots,
so an update needs a new `version` in `.claude-plugin/plugin.json` and `marketplace.json`.

For development, add your clone instead: `claude plugin marketplace add /path/to/sap-commerce`.

### GitHub Copilot (VS Code agent mode, Copilot CLI)

Copilot has no plugin marketplace for this; you install the skill folder itself. Each folder
under `skills/` is a self-contained Agent Skill (`SKILL.md` plus its scripts, no
Claude-specific paths), so the same folder works in Copilot.

**1. Install.** Clone the repo (anywhere; while it is private, `gh auth login` first), then run
the install script:

```bash
git clone https://github.com/nishanhegde/sap-commerce.git ~/src/sap-commerce
cd ~/src/sap-commerce
./install.sh --target copilot                      # personal: ~/.copilot/skills/logs, every project
./install.sh --dest /path/to/repo/.github/skills   # or: one repository only (--copy to commit it)
```

The default is a symlink to your clone, so `git pull` updates the skill. `--copy` copies the
folder instead (use it when you commit the skill into another repository's `.github/skills`,
since a symlink to your clone would not work for teammates). Uninstall with
`./install.sh --target copilot --remove`.

**2. Allow macOS to control Chrome.** Same requirements as above (Chrome *Allow JavaScript from
Apple Events*, dashboard tab open and logged in). The Automation prompt now names the app that
runs the command: **Visual Studio Code** for VS Code, or your terminal app for Copilot CLI.

**3. Use it.**

- **VS Code:** open Copilot Chat in **Agent** mode (skills are not used in Ask or Edit mode) and
  ask, e.g. *"top errors on prod in the last hour"*. Copilot picks the skill from its
  description; to call it explicitly, type `/logs` in the chat. Reload the window
  (*Developer: Reload Window*) after installing so the skill is discovered.
- **Copilot CLI:** start `copilot` in your project and ask the same way. `/skills list` shows
  whether `logs` was found; `/skills reload` picks it up without restarting.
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
can run terminal commands. `./install.sh --target claude` installs into `~/.claude/skills/logs`
for Claude Code without the plugin; don't combine that with the plugin, or Claude Code lists the
skill twice.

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

Repo file (one project). See [`skills/logs/examples/sap-commerce.json`](skills/logs/examples/sap-commerce.json):

```json
{
  "project": "acme",
  "ownPackages": ["com.acme"],
  "notes": "Optional project rules shown to the agent.",
  "envs": {
    "prod":  { "code": "p1", "logs": "https://dashboards-sf-<uuid>....hana.ondemand.com" },
    "stage": { "code": "s1", "logs": "https://dashboards-sf-<uuid>....hana.ondemand.com" },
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
S=skills/logs/scripts/kibana_cli.py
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

**Commands**

| Command | Options |
|---|---|
| `config`, `tabs`, `patterns` | none |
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
| *Timed out* | Narrow `--since` or add filters; or raise `--timeout` |
| An env label looks wrong | Delete `~/.cache/sap-commerce/env-cache.json` to re-detect |

## Development

```bash
python3 -m unittest discover -s tests       # offline, no Chrome needed
```

Live smoke test (needs a logged-in Cloud Logging tab): `python3 skills/logs/scripts/kibana_cli.py tabs`,
then `--env <env> top --since 15m --level ERROR --by aspect`.

## Limitations

- macOS + Chrome only (AppleScript). Edge, Brave, Arc, Windows and Linux are not supported yet.
- CCv2 Cloud Logging (OpenSearch Dashboards) only, not the legacy CCv2 Kibana stack.

## License

MIT, see [LICENSE](LICENSE). Changes: [CHANGELOG.md](CHANGELOG.md).
