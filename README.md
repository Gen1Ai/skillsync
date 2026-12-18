# skillsync

One command to find, catalog, and install **skills, plugins, and MCP servers**
across every coding agent you run — Claude Code, Codex, opencode, Gemini CLI,
Cline, Cursor, Aider, Windsurf. Stop hunting through docs and GitHub for what
to install. Scan your machine once; install anything from the catalog anywhere,
fast.

```
scan  ->  catalog.json + catalog.md  ->  install into any agent
```

## Why

Installing a skill or MCP server into a second agent means: figure out what it
is, find the original repo, clone it, wire it into that agent's config format,
pray you got the schema right. skillsync does all of that from a single
catalog built from your own machine, with exact GitHub repos + pinned commit
SHAs so installs never drift.

## Install

No pip. No build. Python 3.9+ stdlib only. Works on Windows and POSIX.

```bash
git clone https://github.com/YOU/skillsync
cd skillsync
python main.py scan          # first run: builds the catalog
```

That's it. Optionally put the repo on your PATH for `skillsync` convenience,
or install it as a skill into Claude Code (copy the repo into
`~/.claude/skills/skillsync/`).

## Commands

| command | what it does | network? |
|---|---|---|
| `python main.py scan` | walk every agent config dir on this machine, build `~/.skillsync/catalog.json` + human-readable `catalog.md` | none (read-only) |
| `python main.py list` | table: name, kind, origin, repo link, which agents have it | none |
| `python main.py search <q>` | fuzzy match over names, repos, descriptions | none |
| `python main.py show <id>` | full JSON record incl. repo URL + SHA | none |
| `python main.py install <id...> --agents claude,opencode [--dry-run]` | install catalog items into target agents | only if cloning missing repos (cached after) |
| `python main.py sync --agent <a> [--json]` | every applicable catalog item into one agent, parallel clones | same |

## Origin detection

Every catalog item is classified, with zero network:

- **github** — plugin/skill whose source is a git repo. For Claude plugins the
  exact marketplace repo URL + commit SHA come straight from
  `~/.claude/plugins/installed_plugins.json` + `known_marketplaces.json`
  (e.g. `superpowers` → `https://github.com/obra/superpowers` @
  `22f0b463e7a5e579904dd6211a520321035526f7`).
- **local** — user-authored or copied, lives only on this machine.
- **builtin / custom** — shipped inside the agent, or a custom MCP server
  (e.g. `npx`-based). If the binary path sits inside a git checkout, the repo
  is recorded.

Installing a github item clones the **pinned SHA** into
`~/.skillsync/cache/` — the next install of the same item on the same machine
is zero-network.

## Agent support matrix

| agent | detected at | MCP config | skills | plugins |
|---|---|---|---|---|
| Claude Code | `~/.claude` | `~/.claude.json` → `mcpServers` | `~/.claude/skills/` | `claude plugin install <p>@<mkt>` or manual `enabledPlugins` |
| opencode | `~/.config/opencode` | `opencode.json` → `mcp` | `<cfg>/skill/` | — |
| Codex | `~/.codex` | `config.toml` → `mcp_servers` | — | — |
| Gemini CLI | `~/.gemini` | `settings.json` → `mcpServers` | — | — |
| Cursor | `~/.cursor` | `mcp.json` → `mcpServers` | — | — |
| Cline | `~/.cline` | `mcp_settings.json` | — | — |
| Aider / Windsurf | `~/.aider` / `~/.windsurf` | no native format in v1 | — | documented no-op |

Only agents whose config dir actually exists on the machine get touched;
absent agents are skipped with a printed message.

**Honest limits (v1):** codex/cursor/cline/gemini writers are code-reviewed
but only live-verified where their dirs exist (here: claude + opencode).
npx/MCP-remote servers without a local git checkout classify as `custom`;
their npm→repo link is a v2 item (keeps scan network-free).

## Safety

- Every config write backs up the file to `<file>.bak` first, then validates
  the JSON round-trips before replacing. Codex TOML writes append isolated
  `[mcp_servers.<name>]` sections.
- Secrets in MCP configs are redacted in the catalog. An install that would
  need a redacted value refuses and points at the source file.
- Installs are idempotent — same state means no-op.
- **No remove command, by design.** Uninstall = delete the files manually;
  the catalog entry stays so reinstall is one command.

## Extending to a new agent

Add one dict entry to `AGENTS` at the top of `main.py`:

```python
"myagent": {
    "detect": [HOME / ".myagent"],
    "mcp_file": HOME / ".myagent" / "mcp.json",
    "mcp_key": "mcpServers",
    "skill_dirs": [HOME / ".myagent" / "skills"],
    "plugin": False,
},
```

Done. Scanner, installer, catalog, and CLI all pick it up.

## Repo layout

```
skillsync/
  main.py      # the whole tool: scanner, classifier, catalog, installer, CLI
  SKILL.md     # agent-installable skill wrapping the CLI (Claude Code etc.)
  README.md    # this file
  LICENSE      # MIT
```

## License

MIT.
