# Changelog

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
