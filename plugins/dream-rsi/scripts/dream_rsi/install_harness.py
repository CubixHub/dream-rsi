"""Install the Dream-RSI integration into other harnesses (HARNESSES.md "Per-harness install").

    dreamrsi-install-harness {codex|kimi|kimi-cli|dsh|agy|claude|all} [--dry-run] [--uninstall]

Every edit is idempotent, marker-delimited where a file is shared, and backed up (``*.bak-dreamrsi-<ts>``)
before the first modification. ``HOME`` is honoured so tests can run against a temporary home.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time

PLUGIN_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
INTEG = os.path.join(PLUGIN_ROOT, "integrations")
SKILL_DIR = os.path.join(PLUGIN_ROOT, "skills", "dream-rsi")
JEV_SKILL_DIR = os.path.join(os.path.dirname(PLUGIN_ROOT), "dream-rsi-jev", "skills", "dream-rsi-jev")   # variant, optional
MCP_BIN = os.path.join(PLUGIN_ROOT, "bin", "dreamrsi-mcp")
STOP_HOOK = os.path.join(PLUGIN_ROOT, "hooks", "scripts", "stop-hook.sh")
SESSION_HOOK = os.path.join(PLUGIN_ROOT, "hooks", "scripts", "session-start.sh")
KIMI_STOP_HOOK = os.path.join(INTEG, "kimi", "hooks", "stop-hook-kimi.sh")
AGY_STOP_HOOK = os.path.join(INTEG, "agy", "hooks", "stop-hook-agy.sh")
MARK_BEGIN = "# >>> dream-rsi >>>"
MARK_END = "# <<< dream-rsi <<<"
STANDARD_PRESET = "/opt/homebrew/lib/node_modules/@deepseek-ai/dsh/node_modules/@deepseek-ai/dsh-agent-presets/presets/standard"

DSH_PERSONA = '''- id: persona
  name: '@deepseek-ai/dsh-persona'
  config:
    suffix: Your working directory is {{cwd}}. All Dream-RSI state lives under .dream-rsi/ on disk, never in your context.
    prefix: |-
      You are {{model}}, running Dream-RSI mode on the DeepSeek Harness: the orchestrator of a recursive self-improving exploration loop (Zheng et al. 2026, arXiv:2609.14858).

      THE LOOP. A fixed discovery agent explores a search space in parallel branches; every attempt is recorded as a node (workspace, artifact, evaluator verdict, score) of a discovery tree. The frozen tree is a replay simulator over which alternative exploration policies are scored for free (Equation 1). A policy-development agent rewrites the executable policy from that replay feedback; the best version is redeployed. Only the exploration policy changes.

      YOUR JOB. All deterministic work is done by the `dreamrsi` CLI (bash) or the dream-rsi MCP tools (`dreamrsi_step`, `dreamrsi_status`, `dreamrsi_report`, `dreamrsi_init`, `dreamrsi_run_start`). You perform only the LLM actions `dreamrsi_step` returns:
      - `spawn_discovery`: for EVERY listed cell launch one `subagent` in parallel (background) whose brief is: "Perform the Dream-RSI attempt described in <prompt_file>; write only proposal.md, the artifact and AGENT_DONE in <node_dir>". When all have returned, call `dreamrsi_step` again. `waiting=true` means some cells lack AGENT_DONE: re-dispatch only those.
      - `spawn_developer`: one `subagent` per output file: "Follow <prompt_file>; write the complete policy module to exactly <output_file>". Then `dreamrsi_step`.
      - `evaluating`: a detached evaluator is scoring the finished attempts (done/total shown). Wait retry_after_sec (bash `sleep 30`), then call `dreamrsi_step` again. Never re-run evaluations or re-dispatch subagents while this is shown.
      - `busy`: another step holds the run lock; wait 5 s and call again.
      - `done`: `dreamrsi_report`, then summarize best-vs-baseline per iteration, selected policy versions and their replay scores, and the cost split.
      No run yet: `dreamrsi_init` (from_example "toy-task" for a demo; worker "dsh") and explain the three files a real task needs (problem.md, evaluator, baseline). Fallback without subagents: `dreamrsi_run_start` (worker "dsh") and poll `dreamrsi_run_status`.
      Rules: never write into .dream-rsi/ yourself; never `--force` to hurry; keep going until action is `done` (use the `ralph` tool for long runs); one line per round, then the report. Load the `dream-rsi` skill for the method and the policy API.
'''


class Installer:
    def __init__(self, dry_run: bool = False, uninstall: bool = False, out=None):
        self.dry = dry_run
        self.uninstall = uninstall
        self.out = out or sys.stdout
        self.home = os.path.expanduser("~")
        self.actions: list[str] = []
        self.ts = time.strftime("%Y%m%d-%H%M%S")

    # ---- helpers ------------------------------------------------------------------
    def say(self, msg: str) -> None:
        self.actions.append(msg)
        print(("[dry-run] " if self.dry else "") + msg, file=self.out)

    def _backup(self, path: str) -> None:
        if os.path.exists(path) and not self.dry:
            b = f"{path}.bak-dreamrsi-{self.ts}"
            if not os.path.exists(b):
                shutil.copy2(path, b)

    def write(self, path: str, content: str, mode: str = "w") -> None:
        exists = os.path.exists(path)
        if exists and mode == "w":
            try:
                with open(path, "r", encoding="utf-8") as f:
                    if f.read() == content:
                        self.say(f"unchanged {path}")
                        return
            except OSError:
                pass
        self.say(("update " if exists else "create ") + path)
        if self.dry:
            return
        os.makedirs(os.path.dirname(path), exist_ok=True)
        self._backup(path)
        with open(path, mode, encoding="utf-8") as f:
            f.write(content)

    def remove(self, path: str) -> None:
        if os.path.lexists(path):
            self.say(f"remove {path}")
            if not self.dry:
                if os.path.isdir(path) and not os.path.islink(path):
                    shutil.rmtree(path)
                else:
                    os.unlink(path)

    def symlink(self, target: str, link: str) -> None:
        if self.uninstall:
            if os.path.islink(link):
                self.remove(link)
            return
        if os.path.islink(link) and os.readlink(link) == target:
            self.say(f"unchanged {link} -> {target}")
            return
        self.say(f"symlink {link} -> {target}")
        if self.dry:
            return
        os.makedirs(os.path.dirname(link), exist_ok=True)
        if os.path.lexists(link):
            self._backup(link) if not os.path.islink(link) else None
            if os.path.isdir(link) and not os.path.islink(link):
                shutil.move(link, f"{link}.bak-dreamrsi-{self.ts}")
            else:
                os.unlink(link)
        os.symlink(target, link)

    def marked_block(self, path: str, block: str) -> None:
        """Insert/replace/remove a marker-delimited block in a text file (TOML/YAML append-safe)."""
        cur = ""
        if os.path.exists(path):
            with open(path, "r", encoding="utf-8") as f:
                cur = f.read()
        pat = re.compile(re.escape(MARK_BEGIN) + r".*?" + re.escape(MARK_END) + r"\n?", re.S)
        stripped = pat.sub("", cur)
        if self.uninstall:
            new = stripped.rstrip("\n") + ("\n" if stripped.strip() else "")
        else:
            new = stripped.rstrip("\n") + ("\n\n" if stripped.strip() else "") + f"{MARK_BEGIN}\n{block.rstrip()}\n{MARK_END}\n"
        if new == cur:
            self.say(f"unchanged {path}")
            return
        self.write(path, new)

    def json_merge(self, path: str, key_path: list[str], value) -> None:
        data = {}
        if os.path.exists(path):
            with open(path, "r", encoding="utf-8") as f:
                try:
                    data = json.load(f)
                except json.JSONDecodeError:
                    self.say(f"skip {path}: not valid JSON")
                    return
        node = data
        for k in key_path[:-1]:
            node = node.setdefault(k, {})
        leaf = key_path[-1]
        if self.uninstall:
            if leaf in node:
                del node[leaf]
            else:
                self.say(f"unchanged {path}")
                return
        else:
            if node.get(leaf) == value:
                self.say(f"unchanged {path}")
                return
            node[leaf] = value
        self.write(path, json.dumps(data, indent=2) + "\n")

    def _variant_skill(self, skills_dir: str) -> None:
        if os.path.isdir(JEV_SKILL_DIR) or self.uninstall:
            self.symlink(JEV_SKILL_DIR, os.path.join(skills_dir, "dream-rsi-jev"))

    # ---- harnesses ----------------------------------------------------------------
    def codex(self) -> None:
        codex_home = os.environ.get("CODEX_HOME", os.path.join(self.home, ".codex"))
        self.symlink(SKILL_DIR, os.path.join(codex_home, "skills", "dream-rsi"))
        self._variant_skill(os.path.join(codex_home, "skills"))
        pdir = os.path.join(codex_home, "prompts")
        for name in sorted(os.listdir(os.path.join(INTEG, "codex", "prompts"))):
            dst = os.path.join(pdir, name)
            if self.uninstall:
                self.remove(dst)
            else:
                with open(os.path.join(INTEG, "codex", "prompts", name), "r", encoding="utf-8") as f:
                    self.write(dst, f.read())
        # MCP server
        cfg = os.path.join(codex_home, "config.toml")
        block = (f'[mcp_servers.dream-rsi]\ncommand = "{MCP_BIN}"\nargs = []\nstartup_timeout_sec = 30\n'
                 'tool_timeout_sec = 1800\n# Codex auto-rejects MCP calls under approval_policy=never unless the server opts in:\n'
                 'default_tools_approval_mode = "auto"\n')
        self.marked_block(cfg, block)
        # hooks.json: Stop + SessionStart
        hpath = os.path.join(codex_home, "hooks.json")
        hooks = {"hooks": {}}
        if os.path.exists(hpath):
            with open(hpath, "r", encoding="utf-8") as f:
                try:
                    hooks = json.load(f)
                except json.JSONDecodeError:
                    self.say(f"skip {hpath}: not valid JSON")
                    hooks = None
        if hooks is not None:
            hooks.setdefault("hooks", {})
            changed = False
            for ev, script, timeout in (("Stop", STOP_HOOK, 60), ("SessionStart", SESSION_HOOK, 15)):
                groups = hooks["hooks"].setdefault(ev, [])
                mine = [g for g in groups if g.get("dreamrsi")]
                others = [g for g in groups if not g.get("dreamrsi")]
                entry = {"dreamrsi": True, "hooks": [{"type": "command", "command": f"bash '{script}'", "timeout": timeout}]}
                if self.uninstall:
                    if mine:
                        hooks["hooks"][ev] = others
                        changed = True
                elif mine != [entry]:
                    hooks["hooks"][ev] = others + [entry]
                    changed = True
            if changed:
                self.write(hpath, json.dumps(hooks, indent=2) + "\n")
                if not self.uninstall:
                    self.say("note: Codex requires trusting new hooks once — run `/hooks` in Codex and trust the dream-rsi entries")
            else:
                self.say(f"unchanged {hpath}")

    def kimi(self) -> None:
        kimi_home = os.environ.get("KIMI_CODE_HOME", os.path.join(self.home, ".kimi-code"))
        self.symlink(SKILL_DIR, os.path.join(self.home, ".agents", "skills", "dream-rsi"))
        self._variant_skill(os.path.join(self.home, ".agents", "skills"))
        adir = os.path.join(kimi_home, "agents")
        for name in sorted(os.listdir(os.path.join(INTEG, "kimi", "agents"))):
            dst = os.path.join(adir, name)
            if self.uninstall:
                self.remove(dst)
            else:
                with open(os.path.join(INTEG, "kimi", "agents", name), "r", encoding="utf-8") as f:
                    self.write(dst, f.read())
        self.json_merge(os.path.join(kimi_home, "mcp.json"), ["mcpServers", "dream-rsi"],
                        {"command": MCP_BIN, "args": [], "startupTimeoutMs": 30000, "toolTimeoutMs": 1800000})
        block = f'[[hooks]]\nevent = "Stop"\ncommand = "bash \'{KIMI_STOP_HOOK}\'"\ntimeout = 60\n'
        self.marked_block(os.path.join(kimi_home, "config.toml"), block)

    def kimi_cli(self) -> None:
        kdir = os.path.join(self.home, ".kimi")
        adir = os.path.join(kdir, "agents", "dream-rsi")
        for name in ("agent.yaml", "discovery.yaml", "developer.yaml"):
            dst = os.path.join(adir, name)
            if self.uninstall:
                self.remove(dst)
            else:
                with open(os.path.join(INTEG, "kimi-cli", name), "r", encoding="utf-8") as f:
                    self.write(dst, f.read().replace("~/", self.home + "/"))
        if self.uninstall and os.path.isdir(adir) and not os.listdir(adir):
            self.remove(adir)
        self.json_merge(os.path.join(kdir, "mcp.json"), ["mcpServers", "dream-rsi"], {"command": MCP_BIN, "args": []})
        if not self.uninstall:
            self.say(f"note: start with `kimi-cli --agent-file {os.path.join(adir, 'agent.yaml')}` (add an alias if you like)")

    def dsh(self) -> None:
        dsh_home = os.environ.get("DSH_HOME", os.path.join(self.home, ".dsh"))
        self.symlink(SKILL_DIR, os.path.join(dsh_home, "skills", "dream-rsi"))
        self._variant_skill(os.path.join(dsh_home, "skills"))
        with open(os.path.join(INTEG, "dsh", "mcp-row.yml"), "r", encoding="utf-8") as f:
            row = f.read().replace("__DREAMRSI_MCP__", MCP_BIN)
        for prof in ("web", "headless", "dsh-tui"):
            patch = os.path.join(dsh_home, "profiles", prof, "cordis.patch.yml")
            if not os.path.isdir(os.path.dirname(patch)):
                self.say(f"skip profile {prof}: not present")
                continue
            self.marked_block(patch, row)
        # agent preset derived from the shipped standard preset
        pdir = os.path.join(dsh_home, ".agent-presets", "dream-rsi")
        if self.uninstall:
            self.remove(pdir)
            return
        std = os.environ.get("DSH_STANDARD_PRESET", STANDARD_PRESET)
        src = os.path.join(std, "agent.cordis.yml")
        if not os.path.isfile(src):
            self.say(f"skip preset: standard preset not found at {std}")
            return
        with open(src, "r", encoding="utf-8") as f:
            text = f.read()
        text = re.sub(r"- id: persona\n  name: '@deepseek-ai/dsh-persona'\n  config:\n(?:    .*\n)+", DSH_PERSONA, text, count=1)
        text = text.replace("- id: skill-filesystem\n  name: '@deepseek-ai/dsh-skill-filesystem'\n",
                            "- id: skill-filesystem\n  name: '@deepseek-ai/dsh-skill-filesystem'\n  config:\n"
                            "    customSkillDirs:\n      - !!js \"process.getBuiltinModule('node:url').fileURLToPath(new URL('skills/', baseUrl))\"\n", 1)
        header = ("# The `dream-rsi` agent preset — generated by dreamrsi-install-harness from the installed\n"
                  f"# standard preset ({std}). Re-run the installer after a DSH core update.\n")
        self.write(os.path.join(pdir, "agent.cordis.yml"), header + text)
        for name in ("preset.yml", "README.md"):
            with open(os.path.join(INTEG, "dsh", "preset", name), "r", encoding="utf-8") as f:
                self.write(os.path.join(pdir, name), f.read())
        skill_dst = os.path.join(pdir, "skills", "dream-rsi")
        self.say(f"copy skill -> {skill_dst}")
        if not self.dry:
            if os.path.isdir(skill_dst):
                shutil.rmtree(skill_dst)
            shutil.copytree(SKILL_DIR, skill_dst)

    def agy(self) -> None:
        """Antigravity CLI: a plugin directory under the global customization root (``~/.gemini/config/plugins/``,
        the same place ``agy plugin install`` copies to), plus the MCP server in the global ``mcp_config.json``."""
        cfg_home = os.environ.get("AGY_CONFIG_HOME", os.path.join(self.home, ".gemini", "config"))
        pdir = os.path.join(cfg_home, "plugins", "dream-rsi")
        self.json_merge(os.path.join(cfg_home, "mcp_config.json"), ["mcpServers", "dream-rsi"],
                        {"command": MCP_BIN, "args": [], "env": {}})
        if self.uninstall:
            self.remove(pdir)
            return
        self.write(os.path.join(pdir, "plugin.json"), json.dumps(
            {"name": "dream-rsi", "description": "Dream-RSI: recursive self-improving exploration loop (arXiv:2609.14858)"}, indent=2) + "\n")
        self.symlink(SKILL_DIR, os.path.join(pdir, "skills", "dream-rsi"))
        self._variant_skill(os.path.join(pdir, "skills"))
        adir = os.path.join(pdir, "agents")
        with open(os.path.join(INTEG, "agy", "agents", "dream-rsi-orchestrator.md"), "r", encoding="utf-8") as f:
            self.write(os.path.join(adir, "dream-rsi-orchestrator.md"), f.read())
        # the two paper-prompt agents are the plugin's own agent files, re-labelled as agy subagents
        for src, name, desc in (("discovery-agent.md", "dream-rsi-discovery",
                                 "Dream-RSI discovery agent: one generation–evaluation attempt from an attempt PROMPT.md "
                                 "(writes proposal.md, the artifact and AGENT_DONE in its node_dir)."),
                                ("policy-developer.md", "dream-rsi-policy-developer",
                                 "Dream-RSI policy-development agent: rewrites the exploration policy module from replay feedback "
                                 "to exactly the output file it is given.")):
            with open(os.path.join(PLUGIN_ROOT, "agents", src), "r", encoding="utf-8") as f:
                text = f.read()
            body = text.split("\n---\n", 1)[1] if text.startswith("---\n") and "\n---\n" in text else text
            self.write(os.path.join(adir, name + ".md"),
                       f"---\nname: {name}\ndescription: {desc}\nsubagent: true\n---\n{body.lstrip()}")
        # DiscoveryRSI (docs/DISCOVERY-RSI.md): derive its seven role agents the same way, from this
        # plugin's own agents/discoveryrsi-*.md files -- small, additive, same pattern as above.
        discoveryrsi_agents_dir = os.path.join(PLUGIN_ROOT, "agents")
        for fname in sorted(os.listdir(discoveryrsi_agents_dir)):
            if not fname.startswith("discoveryrsi-") or not fname.endswith(".md"):
                continue
            role = fname[len("discoveryrsi-"):-len(".md")]
            name = f"dream-rsi-discoveryrsi-{role}"
            with open(os.path.join(discoveryrsi_agents_dir, fname), "r", encoding="utf-8") as f:
                text = f.read()
            body = text.split("\n---\n", 1)[1] if text.startswith("---\n") and "\n---\n" in text else text
            self.write(os.path.join(adir, name + ".md"),
                       f"---\nname: {name}\ndescription: DiscoveryRSI {role} role agent.\nsubagent: true\n---\n{body.lstrip()}")
        hooks = {"dream-rsi": {"Stop": [{"type": "command", "command": f"bash '{AGY_STOP_HOOK}'", "timeout": 60}]}}
        self.write(os.path.join(pdir, "hooks.json"), json.dumps(hooks, indent=2) + "\n")
        self.say("note: start the orchestrator with `agy --agent dream-rsi-orchestrator`; headless workers: "
                 "`dreamrsi run --engine headless --worker agy`")

    def claude(self) -> None:
        repo = os.path.dirname(os.path.dirname(PLUGIN_ROOT))
        if self.uninstall:
            self.say("run: claude plugin uninstall dream-rsi@dream-rsi")
            return
        if self.dry or not shutil.which("claude"):
            self.say(f"run: claude plugin marketplace add {repo} && claude plugin install dream-rsi@dream-rsi")
            return
        subprocess.run(["claude", "plugin", "marketplace", "add", repo], capture_output=True, text=True)
        p = subprocess.run(["claude", "plugin", "install", "dream-rsi@dream-rsi"], capture_output=True, text=True)
        self.say("claude plugin install: " + (p.stdout or p.stderr).strip()[-200:])

    def run(self, targets: list[str]) -> list[str]:
        for t in targets:
            self.say(f"== {t} ==")
            getattr(self, t.replace("-", "_"))()
        return self.actions


def main(argv=None) -> int:
    import argparse
    p = argparse.ArgumentParser(prog="dreamrsi-install-harness")
    p.add_argument("targets", nargs="+", choices=["codex", "kimi", "kimi-cli", "dsh", "agy", "claude", "all"])
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--uninstall", action="store_true")
    a = p.parse_args(argv)
    targets = ["codex", "kimi", "kimi-cli", "dsh", "agy", "claude"] if "all" in a.targets else a.targets
    Installer(dry_run=a.dry_run, uninstall=a.uninstall).run(targets)
    return 0


if __name__ == "__main__":
    sys.exit(main())
