# Repo plan — `sap-commerce` (personal, open source)

Goal: publish the SAP Commerce Cloud (CCv2) log skill from a personal repo, usable by anyone who
works with SAP Commerce, in **Claude Code and GitHub Copilot** (and other Agent Skills agents).

Status (2026-12-07): Phase A done as **0.4.0**, pushed to a **private** GitHub repo
`nishanhegde/sap-commerce` for personal testing. Not public yet.

## Decisions made
| Topic | Decision |
|---|---|
| Scope | SAP Commerce **CCv2 only** (Cloud Logging / OpenSearch Dashboards). No legacy Kibana/Elastic adapters. |
| Config | Both locations: repo `.claude/<name>.json` (team) + user `~/.config/<name>/config.json` (personal, wins). Projects × any number of envs. |
| Packaging | **One plugin, many skills** (`sap-commerce`), `logs` is the first skill → `sap-commerce:logs`. |
| Portability | Each skill folder is **self-contained** (SKILL.md + scripts, no `${CLAUDE_PLUGIN_ROOT}`) so the same folder works in Claude Code and Copilot. ✅ done for `logs`. |
| License | MIT. |

## Target layout
```
sap-commerce/                          git repo root
  .claude-plugin/
    marketplace.json                   {"name": "<marketplace>", "plugins": [{"name": "sap-commerce", "source": "./"}]}
    plugin.json                        name "sap-commerce", version, license, keywords
  skills/
    logs/                              self-contained Agent Skill
      SKILL.md
      scripts/kibana_cli.py, config.py, envs.py, chrome_session/
      examples/sap-commerce.json
    (later) hac/, cloud-portal/
  tests/                               not shipped inside skills
  install.sh                           copy/symlink skills for claude | copilot | all
  .github/workflows/test.yml           unittest on macOS, Python 3.9 + 3.13
  README.md  LICENSE  CHANGELOG.md
```
Shared code (`chrome_session`, `config.py`) is **copied into each skill** rather than shared, so
every skill folder stays self-contained for Copilot. Keep it small; a sync check in CI
(identical files) prevents drift once a second skill exists.

## Phases
### Phase A — repo + rename ✅ done (0.4.0; public 1.0.0 + tag still pending)
1. Create the git repo (`sap-commerce`) from the current folder; move the marketplace manifest
   to the repo root with `source: "./"`.
2. Rename plugin `sap-commerce-kibana-logs` → `sap-commerce`; skill stays `logs`.
3. Config/cache paths → `~/.config/sap-commerce/config.json`, `.claude/sap-commerce.json`,
   `~/.cache/sap-commerce/`. Read the old paths as a fallback for one release.
4. Env schema ready for several skills: per env `"logs": "<url>"` (keep `"url"` as alias for
   `logs`), leaving room for `"hac"`, `"backoffice"` later.
5. README: install for Claude Code and Copilot, "not affiliated with SAP" disclaimer, security
   section (read-only, runs in your own tab, no credentials stored, no telemetry).
6. `install.sh --target claude|copilot|all` (symlink by default, `--copy` option).
7. CHANGELOG, version `1.0.0` on first public release, git tag.
8. CI: unittest on macOS with Python 3.9 and 3.13.

### Phase B — own setup migration (next)
Uninstall `sap-commerce-kibana-logs@local-plugins`, remove the `local-plugins` marketplace,
`claude plugin marketplace add <user>/sap-commerce`, install `sap-commerce@<marketplace>`,
move `~/.config/sap-commerce-kibana-logs/config.json` → `~/.config/sap-commerce/config.json`.

### Phase C — Copilot verification
Install the skill for Copilot (VS Code agent mode / Copilot CLI) and run the same smoke tests:
`config`, `tabs`, `--env stage top`, `--env prod search --ours`. Confirm Copilot's current
skills directory names before documenting them (the spec is young and may move).
Note: the Copilot **cloud** coding agent cannot work (no Chrome tab) — documented as a limit.

### Phase D — optional, on demand
- **MCP server** wrapping the same modules (`logs_search`, `logs_top`, `logs_histogram`,
  `logs_tabs`) for any MCP client; the skill still carries the "confirm env first" rules.
- **hac** skill: read-only FlexibleSearch via the logged-in HAC tab (SELECT only, no Groovy,
  no ImpEx import, row limit, explicit `--env`).
- **cloud-portal** skill: build/deployment status per env ("did my fix reach stage?").
- ~~Windows/Linux via Chrome DevTools Protocol~~ → done in 0.5.0 (`--browser cdp`, `chrome` command);
  needs a live run on a Linux and a Windows machine. Other macOS browsers via AppleScript: open.

## Open decisions
1. ~~Host and username~~ → GitHub `nishanhegde`, private until fully tested.
2. ~~Repo / marketplace name~~ → repo `sap-commerce`, marketplace `sap-commerce`.
3. ~~Env schema~~ → `logs` key added, `url` kept as alias.
4. HAC skill in v1, or logs only.
5. Env without a URL matches any tab with that code — keep, or require a URL when several
   projects are configured.
6. Employer policy check before publishing (built on a work machine; source contains nothing
   project-specific — verified by scan).

## Pre-publish checklist
- [ ] Scan source for project names, URLs, personal data (`grep -rniE` on known names/hosts)
- [x] `python3 -m unittest discover -s tests` green on 3.9 and 3.14 (CI: 3.9 + 3.13)
- [x] SKILL.md has no agent-specific paths
- [ ] README install steps tried from a clean machine/user
- [ ] Make the repo public (`gh repo edit --visibility public`), version 1.0.0, tag
- [ ] Version bumped (installed copies are snapshots; `claude plugin update` needs a new version)
