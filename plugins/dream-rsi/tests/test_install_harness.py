"""Unit tests for dream_rsi.install_harness.Installer (HARNESSES.md "Per-harness install").

Targets exercised: codex, kimi, kimi-cli, dsh (not "claude" — that target shells out to the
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

from dream_rsi.install_harness import Installer, MARK_BEGIN  # noqa: E402

TARGETS = ["codex", "kimi", "kimi-cli", "dsh"]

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
