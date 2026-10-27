"""Unit tests for dream_rsi.install_harness.Installer (HARNESSES.md "Per-harness install").

Targets exercised: codex, kimi, kimi-cli, dsh, agy (not "claude" — that target shells out to the
real `claude` CLI and is out of scope for a fast, offline unit test).
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import tomllib
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS_DIR = os.path.join(ROOT, "scripts")
if SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, SCRIPTS_DIR)

# Hermeticity (self-discovered 2026-10-26, same incident as test_async_eval.py): TestAgyStopHook
# below drives the real `dreamrsi` CLI via subprocess.run([dreamrsi, "init", ...]), which inherits
# this process's environment and has no hermeticity of its own otherwise — it depends entirely on
# run_tests.sh's ambient DREAMRSI_NO_MEMORY=1. Force it here too so this file is hermetic no matter
# how it's invoked (e.g. directly, without the run_tests.sh wrapper).
os.environ["DREAMRSI_NO_MEMORY"] = "1"

from dream_rsi.install_harness import Installer, MARK_BEGIN  # noqa: E402

TARGETS = ["codex", "kimi", "kimi-cli", "dsh", "agy"]

PERSONA_FIXTURE = """- id: something-before
  name: 'x'
- id: persona
  name: '@deepseek-ai/dsh-persona'
  config:
    suffix: original suffix
    prefix: |-
      original persona prefix
- id: skill-filesystem
  name: '@deepseek-ai/dsh-skill-filesystem'
- id: something-after
  name: 'y'
"""

ORIGINAL_CORDIS_ROW = "mcp_servers:\n  - id: preexisting-row\n    command: original-command\n"


class InstallHarnessTestBase(unittest.TestCase):
    """Builds a fresh temporary HOME with the pre-existing files the installer should not disturb."""

    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="dreamrsi-install-home-")
        self.std_preset_dir = tempfile.mkdtemp(prefix="dreamrsi-std-preset-")

        self.codex_home = os.path.join(self.home, ".codex")
        self.kimi_home = os.path.join(self.home, ".kimi-code")
        self.dsh_home = os.path.join(self.home, ".dsh")

        os.makedirs(self.codex_home)
        with open(os.path.join(self.codex_home, "config.toml"), "w", encoding="utf-8") as f:
            f.write('model = "x"\n')

        for prof in ("web", "headless"):
            pdir = os.path.join(self.dsh_home, "profiles", prof)
            os.makedirs(pdir)
            with open(os.path.join(pdir, "cordis.patch.yml"), "w", encoding="utf-8") as f:
                f.write(ORIGINAL_CORDIS_ROW)

        with open(os.path.join(self.std_preset_dir, "agent.cordis.yml"), "w", encoding="utf-8") as f:
            f.write(PERSONA_FIXTURE)

        self._env_keys = ("HOME", "CODEX_HOME", "KIMI_CODE_HOME", "DSH_HOME", "DSH_STANDARD_PRESET")
        self._saved_env = {k: os.environ.get(k) for k in self._env_keys}
        os.environ["HOME"] = self.home
        os.environ["CODEX_HOME"] = self.codex_home
        os.environ["KIMI_CODE_HOME"] = self.kimi_home
        os.environ["DSH_HOME"] = self.dsh_home
        os.environ["DSH_STANDARD_PRESET"] = self.std_preset_dir

    def tearDown(self):
        for k, v in self._saved_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(self.home, ignore_errors=True)
        shutil.rmtree(self.std_preset_dir, ignore_errors=True)

    def install(self, dry_run=False, uninstall=False, targets=TARGETS):
        return Installer(dry_run=dry_run, uninstall=uninstall).run(list(targets))


class TestDryRun(InstallHarnessTestBase):
    def test_dry_run_creates_nothing(self):
        self.install(dry_run=True)
        self.assertFalse(os.path.exists(os.path.join(self.codex_home, "skills", "dream-rsi")))
        self.assertFalse(os.path.exists(os.path.join(self.codex_home, "prompts")))
        self.assertFalse(os.path.exists(os.path.join(self.codex_home, "hooks.json")))
        self.assertFalse(os.path.exists(os.path.join(self.kimi_home, "agents")))
        self.assertFalse(os.path.exists(os.path.join(self.kimi_home, "mcp.json")))
        self.assertFalse(os.path.exists(os.path.join(self.home, ".kimi")))
        self.assertFalse(os.path.exists(os.path.join(self.dsh_home, ".agent-presets")))
        self.assertFalse(os.path.exists(os.path.join(self.home, ".gemini")))

        # pre-existing files must be untouched
        with open(os.path.join(self.codex_home, "config.toml"), encoding="utf-8") as f:
            self.assertEqual(f.read(), 'model = "x"\n')
        with open(os.path.join(self.dsh_home, "profiles", "web", "cordis.patch.yml"), encoding="utf-8") as f:
            self.assertEqual(f.read(), ORIGINAL_CORDIS_ROW)


class TestRealInstall(InstallHarnessTestBase):
    def setUp(self):
        super().setUp()
        self.install(dry_run=False)

    def test_codex_symlink_and_prompts(self):
        link = os.path.join(self.codex_home, "skills", "dream-rsi")
        self.assertTrue(os.path.islink(link))
        prompts_dir = os.path.join(ROOT, "integrations", "codex", "prompts")
        for name in os.listdir(prompts_dir):
            dst = os.path.join(self.codex_home, "prompts", name)
            self.assertTrue(os.path.isfile(dst), dst)
            with open(dst, encoding="utf-8") as f:
                dst_content = f.read()
            with open(os.path.join(prompts_dir, name), encoding="utf-8") as f:
                src_content = f.read()
            self.assertEqual(dst_content, src_content)

    def test_codex_config_toml_valid_and_preserves_original(self):
        path = os.path.join(self.codex_home, "config.toml")
        with open(path, "rb") as f:
            data = tomllib.load(f)
        self.assertEqual(data.get("model"), "x")
        self.assertIn("mcp_servers", data)
        self.assertIn("dream-rsi", data["mcp_servers"])

    def test_codex_hooks_json_valid_with_stop_and_sessionstart(self):
        path = os.path.join(self.codex_home, "hooks.json")
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        for event in ("Stop", "SessionStart"):
            groups = data["hooks"][event]
            mine = [g for g in groups if g.get("dreamrsi")]
            self.assertEqual(len(mine), 1, data)

    def test_kimi_mcp_json_and_config_toml_hooks(self):
        with open(os.path.join(self.kimi_home, "mcp.json"), encoding="utf-8") as f:
            mcp = json.load(f)
        self.assertIn("dream-rsi", mcp["mcpServers"])

        toml_path = os.path.join(self.kimi_home, "config.toml")
        with open(toml_path, "rb") as f:
            data = tomllib.load(f)
        hooks = data.get("hooks")
        self.assertTrue(hooks, data)
        stop_hooks = [h for h in hooks if h.get("event") == "Stop"]
        self.assertEqual(len(stop_hooks), 1, hooks)

    def test_kimi_cli_agent_files_and_mcp_json(self):
        adir = os.path.join(self.home, ".kimi", "agents", "dream-rsi")
        for name in ("agent.yaml", "discovery.yaml", "developer.yaml"):
            self.assertTrue(os.path.isfile(os.path.join(adir, name)))
        with open(os.path.join(self.home, ".kimi", "mcp.json"), encoding="utf-8") as f:
            mcp = json.load(f)
        self.assertIn("dream-rsi", mcp["mcpServers"])

    def test_agy_plugin_dir_agents_hooks_and_global_mcp(self):
        cfg = os.path.join(self.home, ".gemini", "config")
        pdir = os.path.join(cfg, "plugins", "dream-rsi")
        with open(os.path.join(pdir, "plugin.json"), encoding="utf-8") as f:
            self.assertEqual(json.load(f)["name"], "dream-rsi")
        self.assertTrue(os.path.islink(os.path.join(pdir, "skills", "dream-rsi")))
        for name in ("dream-rsi-orchestrator", "dream-rsi-discovery", "dream-rsi-policy-developer"):
            path = os.path.join(pdir, "agents", name + ".md")
            self.assertTrue(os.path.isfile(path), path)
            with open(path, encoding="utf-8") as f:
                text = f.read()
            self.assertTrue(text.startswith("---\nname: " + name + "\n"), text[:80])
        with open(os.path.join(pdir, "agents", "dream-rsi-discovery.md"), encoding="utf-8") as f:
            disc = f.read()
        self.assertIn("subagent: true", disc)
        self.assertIn("discovery agent", disc)                       # paper prompt body carried over
        self.assertEqual(disc.count("\n---\n"), 1)                   # exactly one frontmatter block
        with open(os.path.join(pdir, "hooks.json"), encoding="utf-8") as f:
            hooks = json.load(f)
        self.assertEqual(len(hooks["dream-rsi"]["Stop"]), 1)
        self.assertIn("stop-hook-agy.sh", hooks["dream-rsi"]["Stop"][0]["command"])
        with open(os.path.join(cfg, "mcp_config.json"), encoding="utf-8") as f:
            mcp = json.load(f)
        self.assertTrue(mcp["mcpServers"]["dream-rsi"]["command"].endswith("dreamrsi-mcp"))

    def test_dsh_cordis_patch_gets_exactly_one_marker_block(self):
        for prof in ("web", "headless"):
            path = os.path.join(self.dsh_home, "profiles", prof, "cordis.patch.yml")
            with open(path, encoding="utf-8") as f:
                content = f.read()
            self.assertEqual(content.count(MARK_BEGIN), 1, content)
            self.assertIn("preexisting-row", content)

    def test_dsh_preset_agent_cordis_yml(self):
        path = os.path.join(self.dsh_home, ".agent-presets", "dream-rsi", "agent.cordis.yml")
        with open(path, encoding="utf-8") as f:
            content = f.read()
        self.assertIn("Dream-RSI mode", content)
        self.assertIn("customSkillDirs", content)
        self.assertIn("something-before", content)   # untouched surrounding content preserved
        self.assertIn("something-after", content)


class TestInstallTwice(InstallHarnessTestBase):
    def test_second_run_reports_only_unchanged(self):
        self.install(dry_run=False)
        installer2 = Installer(dry_run=False, uninstall=False)
        actions2 = installer2.run(TARGETS)
        changed_prefixes = ("create ", "update ", "remove ", "symlink ")
        bad = [a for a in actions2 if a.startswith(changed_prefixes)]
        self.assertEqual(bad, [], f"second install should be a no-op, got: {bad}")


class TestUninstall(InstallHarnessTestBase):
    def setUp(self):
        super().setUp()
        self.install(dry_run=False)
        self.install(dry_run=False, uninstall=True)

    def test_symlinks_and_files_removed(self):
        self.assertFalse(os.path.lexists(os.path.join(self.codex_home, "skills", "dream-rsi")))
        prompts_dir = os.path.join(ROOT, "integrations", "codex", "prompts")
        for name in os.listdir(prompts_dir):
            self.assertFalse(os.path.exists(os.path.join(self.codex_home, "prompts", name)))
        self.assertFalse(os.path.exists(os.path.join(self.home, ".kimi", "agents", "dream-rsi", "agent.yaml")))
        self.assertFalse(os.path.exists(os.path.join(self.home, ".gemini", "config", "plugins", "dream-rsi")))
        with open(os.path.join(self.home, ".gemini", "config", "mcp_config.json"), encoding="utf-8") as f:
            self.assertNotIn("dream-rsi", json.load(f).get("mcpServers", {}))
        self.assertFalse(os.path.exists(os.path.join(self.dsh_home, ".agent-presets", "dream-rsi")))

    def test_codex_config_toml_preserves_original_only(self):
        path = os.path.join(self.codex_home, "config.toml")
        with open(path, encoding="utf-8") as f:
            content = f.read()
        self.assertNotIn(MARK_BEGIN, content)
        with open(path, "rb") as f:
            data = tomllib.load(f)
        self.assertEqual(data.get("model"), "x")
        self.assertNotIn("mcp_servers", data)

    def test_kimi_config_toml_marker_removed(self):
        path = os.path.join(self.kimi_home, "config.toml")
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                self.assertNotIn(MARK_BEGIN, f.read())

    def test_dsh_cordis_patch_preserves_original_only(self):
        for prof in ("web", "headless"):
            path = os.path.join(self.dsh_home, "profiles", prof, "cordis.patch.yml")
            with open(path, encoding="utf-8") as f:
                content = f.read()
            self.assertNotIn(MARK_BEGIN, content)
            self.assertIn("preexisting-row", content)


if __name__ == "__main__":
    unittest.main()


class TestAgyStopHook(unittest.TestCase):
    """The agy Stop hook answers the Antigravity contract (camelCase stdin, {"decision":"continue"} stdout)."""

    def test_continue_while_armed_and_noop_otherwise(self):
        import subprocess
        hook = os.path.join(ROOT, "integrations", "agy", "hooks", "stop-hook-agy.sh")
        proj = tempfile.mkdtemp(prefix="dreamrsi-agyhook-")
        try:
            dreamrsi = os.path.join(ROOT, "bin", "dreamrsi")
            root = os.path.join(proj, ".dream-rsi")
            subprocess.run([dreamrsi, "--root", root, "init", "--from-example", "toy-task", "--engine", "mock",
                            "--workers", "2", "--rounds", "1"], check=True, capture_output=True)
            payload = json.dumps({"conversationId": "conv-1", "workspacePaths": [proj], "terminationReason": "model_stop"})
            env = {k: v for k, v in os.environ.items() if k != "DREAMRSI_WORKER"}
            # not armed -> silent no-op
            p = subprocess.run(["bash", hook], input=payload, capture_output=True, text=True, env=env)
            self.assertEqual(p.returncode, 0); self.assertEqual(p.stdout.strip(), "")
            subprocess.run([dreamrsi, "--root", root, "loop", "start", "--iterations", "1"], check=True, capture_output=True)
            p = subprocess.run(["bash", hook], input=payload, capture_output=True, text=True, env=env)
            out = json.loads(p.stdout)
            self.assertEqual(out["decision"], "continue"); self.assertIn("spawn_discovery", out["reason"])
            # a headless worker attempt must never be held open by the hook
            p = subprocess.run(["bash", hook], input=payload, capture_output=True, text=True, env={**env, "DREAMRSI_WORKER": "agy"})
            self.assertEqual(p.stdout.strip(), "")
            # errors / max-steps terminations are not re-entered
            p = subprocess.run(["bash", hook], input=payload.replace("model_stop", "error"), capture_output=True, text=True, env=env)
            self.assertEqual(p.stdout.strip(), "")
        finally:
            shutil.rmtree(proj, ignore_errors=True)
