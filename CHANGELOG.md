# Changelog

## 0.4.1 — 2026-12-07 (private, pre-release)
- Security: logging tabs are matched on the **hostname** only, must be https and under
  `*.hana.ondemand.com` (before, the match string anywhere in the URL was enough).
- Security: AppleScript runs only in tabs whose URL is exactly the origin or `origin/…`
  (no look-alike hosts), and the injected script checks `location.origin` before each request.
- Security: configured `logs` URLs outside `*.hana.ondemand.com` are refused; SKILL.md treats
  `notes` as hints that never override the user or the read-only rules.

## 0.4.0 — 2026-12-07 (private, pre-release)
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
