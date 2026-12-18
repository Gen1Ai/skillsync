#!/usr/bin/env python3
"""skillsync — scan, catalog, and install skills / plugins / MCP servers across coding agents.

Stdlib-only. Python 3.9+. Windows + POSIX.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

HOME = Path(os.path.expanduser("~"))
CATALOG_DIR = HOME / ".skillsync"
CATALOG_JSON = CATALOG_DIR / "catalog.json"
CATALOG_MD = CATALOG_DIR / "catalog.md"
CLONE_CACHE = CATALOG_DIR / "cache"
REDAC = "***redacted***"

SECRET_KEY_RE = re.compile(
    r"(api_?key|secret|token|password|passwd|credential|authorization|x-goog-api-key|bearer)",
    re.I,
)

# ---------------------------------------------------------------- agent registry
# Each agent: detection path, MCP config location (None = no MCP support),
# skill dirs (None = no skill support), plugin support.
AGENTS = {
    "claude": {
        "detect": [HOME / ".claude", HOME / ".claude.json"],
        "mcp_file": HOME / ".claude.json",
        "mcp_key": "mcpServers",
        "skill_dirs": [HOME / ".claude" / "skills"],
        "plugin": True,
    },
    "opencode": {
        "detect": [HOME / ".config" / "opencode", HOME / ".opencode"],
        "mcp_file": None,  # resolved at scan time (opencode.json or agent/mcp files)
        "mcp_key": None,
        "skill_dirs": [HOME / ".config" / "opencode" / "skill", HOME / ".opencode" / "skill"],
        "plugin": False,
    },
    "codex": {
        "detect": [HOME / ".codex"],
        "mcp_file": HOME / ".codex" / "config.toml",
        "mcp_key": "mcp_servers",
        "skill_dirs": None,
        "plugin": False,
    },
    "gemini": {
        "detect": [HOME / ".gemini"],
        "mcp_file": HOME / ".gemini" / "settings.json",
        "mcp_key": "mcpServers",
        "skill_dirs": None,
        "plugin": False,
    },
    "cursor": {
        "detect": [HOME / ".cursor"],
        "mcp_file": HOME / ".cursor" / "mcp.json",
        "mcp_key": "mcpServers",
        "skill_dirs": None,
        "plugin": False,
    },
    "cline": {
        "detect": [HOME / ".cline"],
        "mcp_file": None,  # resolved at scan time (clining settings JSON)
        "mcp_key": "mcpServers",
        "skill_dirs": None,
        "plugin": False,
    },
    "aider": {
        "detect": [HOME / ".aider"],
        "mcp_file": None,
        "mcp_key": None,
        "skill_dirs": None,
        "plugin": False,
    },
    "windsurf": {
        "detect": [HOME / ".windsurf"],
        "mcp_file": None,
        "mcp_key": None,
        "skill_dirs": [HOME / ".windsurf" / "workflows"],
        "plugin": False,
    },
}


def present(name: str) -> bool:
    a = AGENTS[name]
    return any(p.exists() for p in a["detect"])


# ---------------------------------------------------------------- utilities
def redact(value, key=""):
    if isinstance(value, str) and SECRET_KEY_RE.search(key):
        return REDAC
    return value


def deep_redact(obj, key=""):
    if isinstance(obj, dict):
        return {k: deep_redact(v, k) for k, v in obj.items()}
    if isinstance(obj, list):
        return [deep_redact(v, key) for v in obj]
    if isinstance(obj, str) and SECRET_KEY_RE.search(key):
        return REDAC
    return obj


def read_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        return None


def git_repo_root(start: Path) -> Path | None:
    p = start.resolve()
    while p != p.parent:
        if (p / ".git").exists():
            return p
        p = p.parent
    return None


def git_remote_url(repo_root: Path) -> str | None:
    try:
        out = subprocess.run(
            ["git", "-C", str(repo_root), "remote", "get-url", "origin"],
            capture_output=True, text=True, timeout=10,
        )
        url = out.stdout.strip()
        return url if out.returncode == 0 and url else None
    except (OSError, subprocess.SubprocessError):
        return None


def git_head_sha(repo_root: Path) -> str | None:
    try:
        out = subprocess.run(
            ["git", "-C", str(repo_root), "rev-parse", "HEAD"],
            capture_output=True, text=True, timeout=10,
        )
        sha = out.stdout.strip()
        return sha if out.returncode == 0 and len(sha) == 40 else None
    except (OSError, subprocess.SubprocessError):
        return None


def read_skill_meta(skill_dir: Path) -> dict:
    """Read frontmatter-ish metadata from SKILL.md (name, description)."""
    meta = {"name": skill_dir.name, "description": ""}
    skill_md = skill_dir / "SKILL.md"
    if skill_md.is_file():
        try:
            text = skill_md.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return meta
        m = re.search(r"^---\s*\n(.*?)\n---", text, re.S)
        if m:
            for line in m.group(1).splitlines():
                if line.startswith("description:"):
                    meta["description"] = line.split(":", 1)[1].strip().strip("'\"")[:300]
        if not meta["description"]:
            for line in text.splitlines():
                if line.strip() and not line.startswith("#") and not line.startswith("---"):
                    meta["description"] = line.strip()[:300]
                    break
    return meta


# ---------------------------------------------------------------- scanning
def _scan_claude(items: dict, agent_items: dict) -> None:
    # Plugins (github-sourced) — the authoritative record.
    installed = read_json(HOME / ".claude" / "plugins" / "installed_plugins.json")
    marketplaces = read_json(HOME / ".claude" / "plugins" / "known_marketplaces.json")
    marketplaces = marketplaces or {}
    plugin_names = set()
    for key, entries in (installed or {}).get("plugins", {}).items():
        plugin, _, mkt = key.partition("@")
        m = marketplaces.get(mkt, {})
        src = m.get("source", {})
        url = src.get("url")
        for e in entries:
            sha = e.get("gitCommitSha")
            ver = e.get("version")
            inst = Path(e.get("installPath", ""))
            plugin_names.add(plugin)
            # skill files this plugin provides
            skills_root = inst / "skills"
            provided = [d.name for d in skills_root.iterdir()
                       if d.is_dir() and (d / "SKILL.md").is_file()] if skills_root.is_dir() else []
            id_ = f"plugin:{plugin}"
            rec = items.setdefault(id_, {
                "id": id_, "kind": "plugin", "name": plugin,
                "marketplace": mkt, "version": ver,
                "origin": "github" if url else "local",
                "source": {"type": "git", "url": url, "sha": sha} if url else None,
                "links": {"repo": url.replace(".git", "") if url else None,
                          "marketplace_path": str(m.get("installLocation", ""))},
                "agents": {}, "provides_skills": provided,
            })
            rec["agents"]["claude"] = {"state": "installed", "path": str(inst)}
            rec["enabled"] = True
            agent_items.setdefault("claude", []).append(id_)

    # Local skills.
    skills_dir = HOME / ".claude" / "skills"
    if skills_dir.is_dir():
        for d in sorted(skills_dir.iterdir()):
            if not (d.is_dir() and (d / "SKILL.md").is_file()):
                continue
            if d.name in plugin_names:
                continue  # already covered by plugin record
            meta = read_skill_meta(d)
            id_ = f"skill:{d.name}"
            # maybe it is a clone of a repo
            root = git_repo_root(d)
            url = git_remote_url(root) if root else None
            rec = items.setdefault(id_, {
                "id": id_, "kind": "skill", "name": d.name,
                "description": meta["description"],
                "origin": "github" if url else "local",
                "source": {"type": "git", "url": url} if url else {"type": "local", "path": str(d)},
                "links": {"repo": url.replace(".git", "") if url else None,
                          "path": str(d)},
                "agents": {},
            })
            rec["agents"]["claude"] = {"state": "installed", "path": str(d)}
            agent_items.setdefault("claude", []).append(id_)

    # MCP servers from ~/.claude.json
    cj = read_json(HOME / ".claude.json")
    mcp = (cj or {}).get("mcpServers", {})
    for name, spec in mcp.items():
        id_ = f"mcp:{name}"
        origin, source, links = "custom", None, {"path": str(HOME / ".claude.json")}
        cmd = spec.get("command", "")
        # if the command points at a local file that lives inside a git checkout,
        # record that repo.
        resolved = None
        if spec.get("type") != "http" and cmd:
            cand = Path(cmd)
            if cand.exists():
                cand = cand.resolve()
                resolved = git_repo_root(cand.parent if cand.is_file() else cand)
        if resolved:
            url = git_remote_url(resolved)
            if url:
                origin = "github"
                source = {"type": "git", "url": url, "sha": git_head_sha(resolved)}
                links = {"repo": url.replace(".git", ""), "path": str(resolved)}
        rec = items.setdefault(id_, {
            "id": id_, "kind": "mcp", "name": name,
            "origin": origin, "source": source, "links": links,
            "config": deep_redact(spec), "agents": {},
        })
        rec["agents"]["claude"] = {"state": "configured", "file": str(HOME / ".claude.json")}
        agent_items.setdefault("claude", []).append(id_)

    # Project-scoped MCP (if run inside a repo with .mcp.json)
    here = Path.cwd()
    proj_mcp = here / ".mcp.json"
    if proj_mcp.is_file():
        data = read_json(proj_mcp) or {}
        for name, spec in data.get("mcpServers", {}).items():
            id_ = f"mcp:{name}"
            rec = items.setdefault(id_, {
                "id": id_, "kind": "mcp", "name": name,
                "origin": "local", "source": {"type": "local", "path": str(proj_mcp)},
                "links": {"path": str(proj_mcp)}, "config": deep_redact(spec), "agents": {},
            })
            rec["agents"]["claude"] = rec["agents"].get("claude", {})
            rec["agents"]["claude"]["project"] = {"state": "configured", "file": str(proj_mcp)}
            agent_items.setdefault("claude", []).append(id_)


def _scan_generic(items: dict, agent_items: dict, name: str) -> None:
    a = AGENTS[name]
    mcp_file = a["mcp_file"]
    if mcp_file == "auto":
        # opencode / cline style: resolve at runtime
        return
    if mcp_file and mcp_file.is_file():
        data = read_json(mcp_file) or {}
        mcp = data.get(a["mcp_key"]) if a["mcp_key"] else data
        if isinstance(mcp, dict):
            for sname, spec in mcp.items():
                id_ = f"mcp:{sname}"
                rec = items.setdefault(id_, {
                    "id": id_, "kind": "mcp", "name": sname,
                    "origin": "custom", "source": None,
                    "links": {"path": str(mcp_file)},
                    "config": deep_redact(spec), "agents": {},
                })
                rec["agents"][name] = {"state": "configured", "file": str(mcp_file)}
                agent_items.setdefault(name, []).append(id_)
    for sd in a.get("skill_dirs") or []:
        if sd.is_dir():
            for d in sorted(sd.iterdir()):
                if d.is_dir() and (d / "SKILL.md").is_file():
                    meta = read_skill_meta(d)
                    id_ = f"skill:{d.name}"
                    rec = items.setdefault(id_, {
                        "id": id_, "kind": "skill", "name": d.name,
                        "description": meta["description"],
                        "origin": "local",
                        "source": {"type": "local", "path": str(d)},
                        "links": {"path": str(d)}, "agents": {},
                    })
                    rec["agents"][name] = {"state": "installed", "path": str(d)}
                    agent_items.setdefault(name, []).append(id_)


def _scan_opencode(items: dict, agent_items: dict) -> None:
    for cfg_name in ("opencode.json", "config.json"):
        cfg = HOME / ".config" / "opencode" / cfg_name
        if not cfg.is_file():
            cfg = HOME / ".opencode" / cfg_name
            if not cfg.is_file():
                continue
        data = read_json(cfg) or {}
        mcp = data.get("mcp") or data.get("mcpServers") or {}
        for sname, spec in mcp.items():
            id_ = f"mcp:{sname}"
            remote = isinstance(spec, dict) and spec.get("type") == "remote"
            origin = "custom"
            source = None
            if remote:
                url = spec.get("url", "")
                if "github" in url or "gh" in url:
                    origin = "github"
                    source = {"type": "url", "url": url}
            rec = items.setdefault(id_, {
                "id": id_, "kind": "mcp", "name": sname,
                "origin": origin, "source": source,
                "links": {"url": spec.get("url") if remote else None, "path": str(cfg)},
                "config": deep_redact(spec) if isinstance(spec, dict) else {"raw": deep_redact(str(spec))},
                "agents": {},
            })
            rec["agents"]["opencode"] = {"state": "configured", "file": str(cfg)}
            agent_items.setdefault("opencode", []).append(id_)
        # local skills under opencode config dir
        for base in (cfg.parent / "skill", cfg.parent / "skills",
                    HOME / ".opencode" / "skill", HOME / ".opencode" / "skills"):
            if base.is_dir():
                for d in sorted(base.iterdir()):
                    if d.is_dir() and (d / "SKILL.md").is_file():
                        meta = read_skill_meta(d)
                        id_ = f"skill:{d.name}"
                        rec = items.setdefault(id_, {
                            "id": id_, "kind": "skill", "name": d.name,
                            "description": meta["description"],
                            "origin": "local",
                            "source": {"type": "local", "path": str(d)},
                            "links": {"path": str(d)}, "agents": {},
                        })
                        rec["agents"]["opencode"] = {"state": "installed", "path": str(d)}
                        agent_items.setdefault("opencode", []).append(id_)


def scan() -> dict:
    items: dict[str, dict] = {}
    agent_items: dict[str, list] = {}
    _scan_claude(items, agent_items)
    _scan_opencode(items, agent_items)
    for name in ("codex", "gemini", "cursor", "cline", "aider", "windsurf"):
        _scan_generic(items, agent_items, name)
    # only keep agents that actually exist on this machine (item stays if a
    # second agent also has it)
    present_agents = {n for n in AGENTS if present(n)}
    for rec in items.values():
        stale = [k for k in rec["agents"] if k not in present_agents]
        for k in stale:
            rec["agents"].pop(k, None)
        if rec["agents"]:
            rec["agents"]["_present"] = None  # placeholder dropped below
        rec["agents"].pop("_present", None)
    catalog = {
        "generated": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "agents_present": sorted(present_agents),
        "counts": {
            "total": len(items),
            "skills": sum(1 for r in items.values() if r["kind"] == "skill"),
            "plugins": sum(1 for r in items.values() if r["kind"] == "plugin"),
            "mcp": sum(1 for r in items.values() if r["kind"] == "mcp"),
        },
        "items": sorted(items.values(), key=lambda r: (r["kind"], r["name"])),
    }
    CATALOG_DIR.mkdir(parents=True, exist_ok=True)
    CLONE_CACHE.mkdir(parents=True, exist_ok=True)
    catalog["catalog_path"] = str(CATALOG_JSON)
    with open(CATALOG_JSON, "w", encoding="utf-8") as f:
        json.dump(catalog, f, indent=2, ensure_ascii=False)
    write_catalog_md(catalog)
    return catalog


def write_catalog_md(catalog: dict) -> None:
    lines = ["# skillsync catalog", "",
             f"_generated: {catalog['generated']}_",
             f"_agents on this machine: {', '.join(catalog['agents_present']) or 'none'}_",
             "", f"Totals: {catalog['counts']['total']} items "
                f"({catalog['counts']['skills']} skills, "
                f"{catalog['counts']['plugins']} plugins, "
                f"{catalog['counts']['mcp']} MCP servers)", ""]
    for kind in ("plugin", "skill", "mcp"):
        rows = [r for r in catalog["items"] if r["kind"] == kind]
        if not rows:
            continue
        lines += [f"## {kind}s ({len(rows)})", "",
                  "| name | origin | repo / link | version | in agents |",
                  "|---|---|---|---|---|"]
        for r in rows:
            link = (r.get("links") or {}).get("repo") or \
                   (r.get("links") or {}).get("url") or \
                   (r.get("links") or {}).get("path") or ""
            in_agents = ", ".join(k for k in r["agents"] if isinstance(r["agents"].get(k), dict))
            lines.append(f"| {r['name']} | {r['origin']} | {link} | "
                         f"{r.get('version') or ''} | {in_agents} |")
        lines.append("")
    CATALOG_MD.write_text("\n".join(lines), encoding="utf-8")


def load_catalog() -> dict:
    if not CATALOG_JSON.is_file():
        sys.exit("No catalog yet. Run: python main.py scan")
    return json.loads(CATALOG_JSON.read_text(encoding="utf-8"))


def find_item(catalog: dict, query: str) -> list[dict]:
    q = query.lower().lstrip(":")
    out = []
    for r in catalog["items"]:
        hay = " ".join(str(x) for x in [
            r["id"], r["name"], r.get("description", ""),
            (r.get("links") or {}).get("repo", ""),
            ((r.get("source") or {}).get("url") or ""),
        ]).lower()
        if q in hay:
            out.append(r)
    return out


# ---------------------------------------------------------------- installing
def install_one(rec: dict, target: str, dry: bool, log: list) -> None:
    a = AGENTS[target]
    kind = rec["kind"]
    if kind == "mcp":
        _install_mcp(rec, target, dry, log)
    elif kind == "skill":
        _install_skill(rec, target, dry, log)
    elif kind == "plugin":
        _install_plugin(rec, target, dry, log)


def _find_mcp_slot(target: str):
    """Return (path, key, is_json) where MCP servers live for target agent."""
    a = AGENTS[target]
    if target == "opencode":
        for cfg_name in ("opencode.json", "config.json"):
            for base in (HOME / ".config" / "opencode", HOME / ".opencode"):
                p = base / cfg_name
                if p.is_file():
                    return p, "mcp", True
        # create default location
        p = HOME / ".config" / "opencode" / "opencode.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        return p, "mcp", True
    if target == "cline":
        for cand in (HOME / ".cline" / "mcp_settings.json",
                     HOME / ".config" / "cline" / "mcp_settings.json"):
            if cand.is_file():
                return cand, "mcpServers", True
        p = HOME / ".cline" / "mcp_settings.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        return p, "mcpServers", True
    if target == "codex":
        return a["mcp_file"], "mcp_servers", False  # TOML
    if target in ("aider", "windsurf"):
        raise SkipInstall(f"{target} has no native MCP config format in skillsync v1")
    p, key = a["mcp_file"], a["mcp_key"]
    if p is None:
        raise SkipInstall(f"{target} not found on this machine")
    return p, key, True


class SkipInstall(Exception):
    pass


def _install_mcp(rec: dict, target: str, dry: bool, log: list) -> None:
    path, key, is_json = _find_mcp_slot(target)
    spec = rec.get("config") or {}
    if REDAC in json.dumps(spec):
        # catalog copy is redacted; re-read the live spec from the source file
        src_file = (rec.get("links") or {}).get("path")
        live = None
        if src_file and Path(src_file).is_file():
            src_data = read_json(src_file) or {}
            src_key = "mcpServers"
            if src_file.endswith("opencode.json"):
                live = (src_data.get("mcp") or {}).get(rec["name"])
            else:
                live = src_data.get(src_key, {}).get(rec["name"])
            if isinstance(live, dict) and REDAC not in json.dumps(live):
                spec = live
        if REDAC in json.dumps(spec):
            raise SkipInstall(
                f"{rec['name']}: stored config contains redacted secrets — "
                f"copy the spec from {(rec.get('links') or {}).get('path')} manually")
    data = None
    if path.is_file():
        data = json.loads(path.read_text(encoding="utf-8")) if is_json else {}
    else:
        data = {}
    if not is_json:
        # minimal TOML: top-level [mcp_servers.<name>] sections only
        mcp_spec = spec
        section = (f"[{key}.{json.dumps(rec['name'])}]\n"
                   f"command = {json.dumps(mcp_spec.get('command', ''))}\n"
                   + "".join(f"{k} = {json.dumps(v)}\n" for k, v in mcp_spec.items() if k != "command"))
        if dry:
            log.append(f"[dry] would add {section.strip()} to {path}")
            return
        with open(path, "a", encoding="utf-8") as f:
            f.write("\n" + section)
        log.append(f"added [{key}.{rec['name']}] to {path}")
        return
    mcp = data.get(key)
    if mcp is None:
        mcp = data.setdefault(key, {})
    if mcp.get(rec["name"]) == spec:
        log.append(f"{rec['name']} already configured in {target} — no-op")
        return
    if dry:
        log.append(f"[dry] would add {rec['name']} to {path} ({key})")
        return
    if path.is_file():
        shutil.copy2(path, str(path) + ".bak")
    mcp[rec["name"]] = spec
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    log.append(f"added {rec['name']} to {path} (backup at {path.name}.bak)")


def _install_skill(rec: dict, target: str, dry: bool, log: list) -> None:
    a = AGENTS[target]
    if target == "claude":
        dest_root = HOME / ".claude" / "skills"
    elif target == "opencode":
        dest_root = _resolve_opencode_skill_root()
    else:
        if not a.get("skill_dirs"):
            raise SkipInstall(f"{target} has no skill support in skillsync v1")
        dest_root = a["skill_dirs"][0]
    dest = dest_root / rec["name"]
    src = _skill_source_dir(rec)
    try:
        if dest.exists() and dest.samefile(src):
            log.append(f"{rec['name']} already at {dest} — no-op")
            return
    except OSError:
        pass
    if dry:
        log.append(f"[dry] would copy {src} -> {dest}")
        return
    dest_root.mkdir(parents=True, exist_ok=True)
    if dest.exists():
        shutil.copytree(dest, str(dest) + ".bak", dirs_exist_ok=True)
    shutil.copytree(src, dest, dirs_exist_ok=False)
    log.append(f"copied skill {rec['name']} -> {dest} (backup: {dest.name}.bak if pre-existing)")


def _resolve_opencode_skill_root() -> Path:
    for base in (HOME / ".config" / "opencode", HOME / ".opencode"):
        if base.is_dir():
            return base / "skill"
    p = HOME / ".config" / "opencode" / "skill"
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def _skill_source_dir(rec: dict) -> Path:
    """Where the skill content actually lives (git cache or local path)."""
    src = rec.get("source") or {}
    if src.get("type") == "git":
        return _ensure_clone(rec)
    p = src.get("path") or (rec.get("links") or {}).get("path")
    if not p or not Path(p).is_dir():
        raise SkipInstall(f"{rec['name']}: no local source found ({p})")
    return Path(p)


def _ensure_clone(rec: dict) -> Path:
    src = rec["source"]
    url, sha = src.get("url"), src.get("sha")
    if not url:
        raise SkipInstall(f"{rec['name']}: github source without URL")
    slug = re.sub(r"[^A-Za-z0-9._-]+", "_", url).strip("_")
    clone = CLONE_CACHE / slug
    if not (clone / ".git").exists():
        out = subprocess.run(
            ["git", "clone", "--depth", "1", url, str(clone)],
            capture_output=True, text=True, timeout=180)
        if out.returncode != 0:
            raise SkipInstall(f"{rec['name']}: clone failed: {out.stderr.strip()[:200]}")
    if sha:
        head = git_head_sha(clone)
        if head != sha:
            subprocess.run(["git", "-C", str(clone), "fetch", "--depth", "1", "origin", sha],
                           capture_output=True, text=True, timeout=180)
            subprocess.run(["git", "-C", str(clone), "checkout", "-q", sha],
                           capture_output=True, text=True, timeout=30)
    # skill may live at repo root, skills/<name>, or any subdirectory with SKILL.md
    if (clone / "SKILL.md").is_file():
        return clone
    exact = clone / "skills" / rec["name"]
    if (exact / "SKILL.md").is_file():
        return exact
    found = []
    for d in clone.iterdir():
        if d.is_dir() and not d.name.startswith(".") and (d / "SKILL.md").is_file():
            found.append(d)
    if len(found) == 1:
        return found[0]
    if found:
        by_name = [d for d in found if d.name == rec["name"]]
        if by_name:
            return by_name[0]
        found.sort(key=lambda d: d.name)
        return found[0]
    raise SkipInstall(f"{rec['name']}: could not locate SKILL.md in {clone}")


def _install_plugin(rec: dict, target: str, dry: bool, log: list) -> None:
    if target != "claude":
        raise SkipInstall(f"plugins are a Claude Code concept; skip {target}")
    cli = shutil.which("claude") or shutil.which("claude.cmd")
    key = f"{rec['name']}@{rec.get('marketplace') or rec['name']}"
    enabled = read_json(HOME / ".claude" / "settings.json") or {}
    if key in enabled.get("enabledPlugins", {}):
        log.append(f"plugin {key} already enabled — no-op")
        return
    if dry:
        log.append(f"[dry] would install+enable claude plugin {key}")
        return
    if cli:
        out = subprocess.run([cli, "plugin", "install", key, "--scope", "user"],
                             capture_output=True, text=True, timeout=180)
        log.append(f"claude plugin install {key}: {out.stdout.strip()[:120] or out.stderr.strip()[:120]}")
    else:
        mkt_file = (rec.get("links") or {}).get("marketplace_path")
        note = 'NOTE: no claude CLI found; enable manually: add "%s": true to enabledPlugins in ~/.claude/settings.json' % key
        if mkt_file:
            note += '; marketplace at ' + mkt_file
        log.append(note)


# ---------------------------------------------------------------- cli
def cmd_scan(args) -> None:
    cat = scan()
    print(f"agents detected: {', '.join(cat['agents_present']) or 'none'}")
    print(f"catalog: {CATALOG_JSON}")
    print(f"markdown: {CATALOG_MD}")
    c = cat["counts"]
    print(f"total {c['total']}  (skills {c['skills']}, plugins {c['plugins']}, mcp {c['mcp']})")


def cmd_list(args) -> None:
    cat = load_catalog()
    for r in cat["items"]:
        in_agents = ",".join(k for k in r["agents"] if isinstance(r["agents"].get(k), dict))
        link = (r.get("links") or {}).get("repo") or ((r.get("source") or {}).get("url") or "")
        print(f"{r['kind']:6} {r['name']:32} {r['origin']:6} {in_agents:12} {link}")


def cmd_search(args) -> None:
    cat = load_catalog()
    hits = find_item(cat, args.query)
    if not hits:
        print(f"no match for {args.query!r} — run: python main.py scan")
        return
    for r in hits:
        print(f"{r['id']}  [{r['origin']}]  "
              f"{(r.get('links') or {}).get('repo') or (r.get('links') or {}).get('path') or ''}")
        if r.get("description"):
            print(f"    {r['description'][:140]}")


def cmd_show(args) -> None:
    cat = load_catalog()
    hits = find_item(cat, args.query)
    for r in hits[:5]:
        print(json.dumps(r, indent=2, ensure_ascii=False))


def cmd_install(args) -> None:
    cat = load_catalog()
    targets = [t.strip() for t in (args.agents or "claude").split(",") if t.strip()]
    for t in targets:
        if t not in AGENTS:
            sys.exit(f"unknown agent {t!r} (known: {', '.join(AGENTS)})")
    for q in args.ids:
        hits = find_item(cat, q)
        if not hits:
            print(f"  ! {q}: not in catalog")
            continue
        for r in hits:
            for t in targets:
                log: list[str] = []
                try:
                    install_one(r, t, args.dry_run, log)
                except SkipInstall as e:
                    log.append(f"skip: {e}")
                for line in log:
                    print(f"  {r['id']} -> {t}: {line}")


def cmd_sync(args) -> None:
    cat = load_catalog()
    targets = [args.agent]
    if args.agent not in AGENTS:
        sys.exit(f"unknown agent {args.agent!r}")
    eligible = [r for r in cat["items"]
                if r["kind"] in ("skill", "mcp") or (r["kind"] == "plugin" and args.agent == "claude")]

    def work(r):
        log: list[str] = []
        try:
            install_one(r, args.agent, True, log)  # pre-flight dry check
        except SkipInstall as e:
            log.append(f"skip: {e}")
        return r, log

    results = list(eligible)
    print(f"syncing {len(results)} items into {args.agent} "
          f"(parallel clone stage, {min(4, os.cpu_count() or 1)} workers)")
    with ThreadPoolExecutor(max_workers=min(4, os.cpu_count() or 1)) as pool:
        for r, _ in pool.map(work, results):
            pass  # warm caches/validate
    for r in results:
        log = []
        try:
            install_one(r, args.agent, False, log)
        except SkipInstall as e:
            log.append(f"skip: {e}")
        if args.json:
            print(json.dumps({"id": r["id"], "log": log}, ensure_ascii=False))
        elif log:
            print(f"  {r['id']}: {' | '.join(log)}")


def main() -> None:
    p = argparse.ArgumentParser(prog="skillsync", description=__doc__.splitlines()[0])
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("scan", help="scan this machine and write the catalog")
    sub.add_parser("list", help="list catalog items")
    sp = sub.add_parser("search", help="search the catalog")
    sp.add_argument("query")
    sp = sub.add_parser("show", help="show full records for a query")
    sp.add_argument("query")
    sp = sub.add_parser("install", help="install catalog items into agents")
    sp.add_argument("ids", nargs="+")
    sp.add_argument("--agents", default="claude", help="comma list: claude,opencode,...")
    sp.add_argument("--dry-run", action="store_true")
    sp = sub.add_parser("sync", help="install every applicable catalog item into one agent")
    sp.add_argument("--agent", default="claude")
    sp.add_argument("--json", action="store_true")

    args = p.parse_args()
    {"scan": cmd_scan, "list": cmd_list, "search": cmd_search,
     "show": cmd_show, "install": cmd_install, "sync": cmd_sync}[args.cmd](args)


if __name__ == "__main__":
    main()
