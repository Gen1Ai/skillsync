---
name: skillsync
description: Scan, catalog, and install skills, plugins, and MCP servers across coding agents (Claude Code, Codex, opencode, Gemini CLI, Cline, Cursor, Aider, Windsurf). Use when the user wants to install skills/plugins/MCP into an agent without searching for them, catalog what is installed where, or sync catalog items across agents. Triggers: "install the X skill into opencode", "catalog my agents", "sync my plugins", "where is the repo for plugin Y".
---

# skillsync

One-file tool: scans every coding agent's config dir on this machine, builds a
single catalog (with exact GitHub repo URLs + commit SHAs for anything
installed from GitHub), and installs items into target agents fast and
idempotently. No remove step by design.

## When to use

- User wants a skill/plugin/MCP in an agent but not sure where it comes from.
- User wants to know which repo a plugin came from ("exact repo link").
- User wants to install the same set of items into a different agent.
- User wants a full machine-wide catalog of AI-agent tooling.

## Requirements

Python 3.9+ (stdlib only, no pip installs). Works on Windows and POSIX.

## Commands

All commands run from the folder containing `main.py`:

```bash
python main.py scan                    # build/refresh catalog (read-only, no network)
python main.py list                    # table of every catalog item
python main.py search <query>          # fuzzy match on name/repo/description
python main.py show <id>               # full JSON record + links
python main.py install <id...> --agents claude,opencode [--dry-run]
python main.py sync --agent <name> [--json]   # all applicable items into one agent
```

Catalog location: `~/.skillsync/catalog.json` (machine) and
`~/.skillsync/catalog.md` (human-readable). Clone cache: `~/.skillsync/cache/`.

## Workflow (agent-to-agent install)

1. `python main.py scan` — refresh so installed state is current.
2. `python main.py search <what they named>` — find the catalog id.
3. `python main.py show <id>` — confirm origin/repo before installing.
4. `python main.py install <id> --agents <target> --dry-run` — preview.
5. Re-run without `--dry-run`. Installs are idempotent; files are backed up
   to `<file>.bak` before any config merge.

If the dry run says "would copy/clone", the real run may hit the network
(cloning a pinned GitHub SHA). If it says "already ... no-op", it is local
and instant.

## Agent notes

| agent | MCP config | skills dir | plugins |
|---|---|---|---|
| claude | `~/.claude.json` → `mcpServers` | `~/.claude/skills/` | via `claude plugin install <p>@<marketplace>` (or manual `enabledPlugins` entry) |
| opencode | `~/.config/opencode/opencode.json` → `mcp` | `~/.config/opencode/skill/` | — |
| codex | `~/.codex/config.toml` → `mcp_servers` | — | — |
| gemini | `~/.gemini/settings.json` → `mcpServers` | — | — |
| cursor | `~/.cursor/mcp.json` → `mcpServers` | — | — |
| cline | `~/.cline/mcp_settings.json` | — | — |
| aider, windsurf | MCP-only / no native plugin system in v1 | — | — |

Agents whose config dir is absent on the machine are skipped with a message —
never guessed at.

## Safety rules

- Config writes always create a `.bak` backup first; JSON is round-trip
  validated before replacing.
- GitHub installs pin the exact commit recorded at scan time (no drift).
- Secrets in MCP configs are redacted in the catalog. If an install target
  needs a redacted value (e.g. an API key arg), skillsync refuses and points
  at the source file instead of guessing.
- No remove command exists. Removal is a manual file delete; the catalog
  entry stays so reinstall is one command.

## Extending

Add an agent by extending the `AGENTS` dict at the top of `main.py`
(detect paths, MCP file + key, skill dirs). Nothing else changes.
