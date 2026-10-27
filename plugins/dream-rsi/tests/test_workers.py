"""Unit tests for dream_rsi.workers: command builders per harness and run_worker (HARNESSES.md
"Worker command table")."""
from __future__ import annotations

import os
import shlex
import shutil
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS_DIR = os.path.join(ROOT, "scripts")
if SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, SCRIPTS_DIR)

from unittest import mock  # noqa: E402
from dream_rsi.workers import build_command, run_worker, WorkerError, PLUGIN_ROOT  # noqa: E402
from dream_rsi import workers as W  # noqa: E402


class TestBuildCommandClaude(unittest.TestCase):
    def test_no_model_argv_shape(self):
        cmd, kw = build_command("claude", "hello world", project_dir="/proj", node_dir="/proj/node",
                                 model=None, max_turns=40, prompt_file="/proj/node/PROMPT.md")
        self.assertEqual(kw, {})
        self.assertIsInstance(cmd, list)
        self.assertEqual(cmd[0], "claude")
        self.assertIn("-p", cmd)
        self.assertEqual(cmd[cmd.index("-p") + 1], "hello world")
        self.assertNotIn("--model", cmd)
        self.assertIn("--add-dir", cmd)
        self.assertEqual(cmd[cmd.index("--add-dir") + 1], "/proj/node")
        self.assertIn("--plugin-dir", cmd)
        self.assertEqual(cmd[cmd.index("--plugin-dir") + 1], PLUGIN_ROOT)

    def test_model_flag_only_when_given(self):
        cmd, _ = build_command("claude", "hi", project_dir="/proj", node_dir="/proj/node", model="sonnet",
                                max_turns=10, prompt_file="pf")
        self.assertIn("--model", cmd)
        self.assertEqual(cmd[cmd.index("--model") + 1], "sonnet")

    def test_extra_args_appended_last(self):
        cmd, _ = build_command("claude", "hi", project_dir="/proj", node_dir="/proj/node", model=None,
                                max_turns=10, prompt_file="pf", extra_args=["--verbose"])
        self.assertEqual(cmd[-1], "--verbose")


class TestBuildCommandCodex(unittest.TestCase):
    def test_prompt_is_last_argv_no_model(self):
        cmd, kw = build_command("codex", "do the thing", project_dir="/proj", node_dir="/proj/node",
                                 model=None, max_turns=40, prompt_file="pf")
        self.assertEqual(kw, {})
        self.assertEqual(cmd[-1], "do the thing")
        self.assertNotIn("-m", cmd)
        self.assertIn("-C", cmd)
        self.assertEqual(cmd[cmd.index("-C") + 1], "/proj")

    def test_model_flag_and_prompt_still_last(self):
        cmd, _ = build_command("codex", "do the thing", project_dir="/proj", node_dir="/proj/node",
                                model="o3", max_turns=40, prompt_file="pf", extra_args=["--foo"])
        self.assertEqual(cmd[-1], "do the thing")
        self.assertIn("-m", cmd)
        self.assertEqual(cmd[cmd.index("-m") + 1], "o3")
        self.assertIn("--foo", cmd)
        self.assertLess(cmd.index("--foo"), cmd.index("do the thing"))


class TestBuildCommandKimi(unittest.TestCase):
    def test_prompt_after_dash_p_no_model(self):
        cmd, kw = build_command("kimi", "solve it", project_dir="/proj", node_dir="/proj/node",
                                 model=None, max_turns=40, prompt_file="pf")
        self.assertEqual(kw, {})
        self.assertNotIn("-m", cmd)
        self.assertIn("-p", cmd)
        self.assertEqual(cmd[cmd.index("-p") + 1], "solve it")

    def test_prompt_after_dash_p_with_model(self):
        cmd, _ = build_command("kimi", "solve it", project_dir="/proj", node_dir="/proj/node",
                                model="k2", max_turns=40, prompt_file="pf")
        self.assertIn("-m", cmd)
        self.assertEqual(cmd[cmd.index("-m") + 1], "k2")
        self.assertEqual(cmd[cmd.index("-p") + 1], "solve it")


class TestBuildCommandKimiCli(unittest.TestCase):
    def test_prompt_after_dash_p_no_model(self):
        cmd, kw = build_command("kimi-cli", "go", project_dir="/proj", node_dir="/proj/node",
                                 model=None, max_turns=40, prompt_file="pf")
        self.assertEqual(kw, {})
        self.assertNotIn("-m", cmd)
        self.assertEqual(cmd[cmd.index("-p") + 1], "go")
        self.assertIn("-w", cmd)
        self.assertEqual(cmd[cmd.index("-w") + 1], "/proj")
        self.assertIn("--yolo", cmd)
        self.assertIn("--final-message-only", cmd)

    def test_prompt_after_dash_p_with_model(self):
        cmd, _ = build_command("kimi-cli", "go", project_dir="/proj", node_dir="/proj/node",
                                model="k2", max_turns=40, prompt_file="pf")
        self.assertIn("-m", cmd)
        self.assertEqual(cmd[cmd.index("-m") + 1], "k2")
        self.assertEqual(cmd[cmd.index("-p") + 1], "go")


class TestBuildCommandDsh(unittest.TestCase):
    def test_prompt_is_last_argv(self):
        cmd, kw = build_command("dsh", "hey", project_dir="/proj", node_dir="/proj/node",
                                 model="ignored-by-dsh", max_turns=40, prompt_file="pf")
        self.assertEqual(kw, {})
        self.assertEqual(cmd[-1], "hey")
        self.assertEqual(cmd[:3], ["dsh", "--profile", "headless"])

    def test_extra_args_before_prompt(self):
        cmd, _ = build_command("dsh", "hey", project_dir="/proj", node_dir="/proj/node", model=None,
                                max_turns=40, prompt_file="pf", extra_args=["--flag"])
        self.assertEqual(cmd[-1], "hey")
        self.assertIn("--flag", cmd)
        self.assertLess(cmd.index("--flag"), cmd.index("hey"))


class TestBuildCommandCustom(unittest.TestCase):
    def test_template_substitution_and_shell_true(self):
        template = "echo {prompt_file} {node_dir} {project_dir} {model}"
        cmd, kw = build_command("custom", "ignored prompt", project_dir="/proj", node_dir="/proj/node",
                                 model="mm", max_turns=1, prompt_file="/proj/node/PROMPT.md",
                                 command_template=template)
        self.assertEqual(kw, {"shell": True})
        self.assertIsInstance(cmd, str)
        expected = "echo {} {} {} {}".format(
            shlex.quote("/proj/node/PROMPT.md"), shlex.quote("/proj/node"),
            shlex.quote("/proj"), shlex.quote("mm"))
        self.assertEqual(cmd, expected)

    def test_template_model_none_quotes_empty_string(self):
        cmd, _ = build_command("custom", "p", project_dir="/proj", node_dir="/proj/node", model=None,
                                max_turns=1, prompt_file="pf", command_template="run {model}")
        self.assertEqual(cmd, "run " + shlex.quote(""))

    def test_missing_template_raises(self):
        with self.assertRaises(WorkerError):
            build_command("custom", "p", project_dir="/proj", node_dir="/proj/node", model=None,
                          max_turns=1, prompt_file="pf", command_template=None)


class TestBuildCommandUnknown(unittest.TestCase):
    def test_unknown_worker_raises(self):
        with self.assertRaises(WorkerError):
            build_command("not-a-worker", "p", project_dir="/proj", node_dir="/proj/node", model=None,
                          max_turns=1, prompt_file="pf")


class TestRunWorkerCustom(unittest.TestCase):
    """run_worker with worker=custom, exercised via real subprocesses (no network, no real LLM)."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="dreamrsi-workers-test-")
        self.project_dir = os.path.join(self.tmp, "project")
        self.node_dir = os.path.join(self.project_dir, "node")
        os.makedirs(self.node_dir)
        self.prompt_file = os.path.join(self.node_dir, "PROMPT.md")
        with open(self.prompt_file, "w", encoding="utf-8") as f:
            f.write("do the thing")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_marker_file_written_with_project_dir_as_cwd(self):
        template = ("python3 -c \"import os,sys; open(os.path.join(sys.argv[1], 'marker.txt'), 'w')"
                    ".write(os.getcwd())\" {node_dir}")
        result = run_worker("custom", self.prompt_file, project_dir=self.project_dir, node_dir=self.node_dir,
                             model=None, max_turns=1, timeout=15, command_template=template)
        self.assertEqual(result.get("returncode"), 0, result)
        self.assertIn("stdout_tail", result)
        marker = os.path.join(self.node_dir, "marker.txt")
        self.assertTrue(os.path.isfile(marker), result)
        with open(marker, encoding="utf-8") as f:
            recorded_cwd = f.read().strip()
        self.assertEqual(os.path.realpath(recorded_cwd), os.path.realpath(self.project_dir))

    def test_timeout(self):
        result = run_worker("custom", self.prompt_file, project_dir=self.project_dir, node_dir=self.node_dir,
                             model=None, max_turns=1, timeout=1, command_template="sleep 5")
        self.assertEqual(result.get("error"), "timeout")


class TestRunWorkerHonchoHooksEnv(unittest.TestCase):
    """Live-bug fix (2026-10-26): a headless worker subprocess inherits this process's environment,
    including the Honcho Claude Code plugin's own ambient hooks + HONCHO_WORKSPACE; left alone, the
    plugin records the worker's raw prompt as a message from the user's own Honcho peer. run_worker
    must default every worker's child env to HONCHO_ENABLED=false, overridable per the precedence the
    docstring promises: honcho_hooks=True suppresses it, and an explicit env=... always wins over
    both. Exercised end to end via the real `custom` worker (no mocking of subprocess.run) dumping
    its actual os.environ to a receipt file, so what's asserted is exactly what the child saw."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="dreamrsi-workers-honcho-env-")
        self.project_dir = os.path.join(self.tmp, "project")
        self.node_dir = os.path.join(self.project_dir, "node")
        os.makedirs(self.node_dir)
        self.prompt_file = os.path.join(self.node_dir, "PROMPT.md")
        with open(self.prompt_file, "w", encoding="utf-8") as f:
            f.write("do the thing")
        self.receipt = os.path.join(self.tmp, "env_receipt.txt")
        self.template = (
            "python3 -c \"import os; open('" + self.receipt + "', 'w')"
            ".write(os.environ.get('HONCHO_ENABLED', '<unset>'))\""
        )

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _run(self, **kw):
        result = run_worker("custom", self.prompt_file, project_dir=self.project_dir, node_dir=self.node_dir,
                             model=None, max_turns=1, timeout=15, command_template=self.template, **kw)
        self.assertEqual(result.get("returncode"), 0, result)
        with open(self.receipt, encoding="utf-8") as f:
            return f.read().strip()

    def test_default_sets_honcho_disabled(self):
        self.assertEqual(self._run(), "false")

    def test_opt_out_via_honcho_hooks_flag_leaves_ambient_value(self):
        with mock.patch.dict(os.environ, {"HONCHO_ENABLED": "ambient-value"}):
            self.assertEqual(self._run(honcho_hooks=True), "ambient-value")

    def test_opt_out_via_honcho_hooks_flag_no_ambient_value(self):
        env = dict(os.environ)
        env.pop("HONCHO_ENABLED", None)
        with mock.patch.dict(os.environ, env, clear=True):
            self.assertEqual(self._run(honcho_hooks=True), "<unset>")

    def test_explicit_worker_env_wins_over_default(self):
        self.assertEqual(self._run(env={"HONCHO_ENABLED": "true"}), "true")

    def test_explicit_worker_env_wins_even_with_honcho_hooks_true(self):
        self.assertEqual(self._run(honcho_hooks=True, env={"HONCHO_ENABLED": "true"}), "true")


if __name__ == "__main__":
    unittest.main()


class TestBuildCommandAgy(unittest.TestCase):
    """Antigravity CLI worker (v1.4.0)."""

    def test_headless_json_no_permission_prompts(self):
        cmd, kw = build_command("agy", "go", project_dir="/proj", node_dir="/proj/node",
                                 model=None, max_turns=40, prompt_file="pf")
        self.assertEqual(kw, {})
        self.assertEqual(cmd[:3], ["agy", "-p", "go"])
        self.assertEqual(cmd[cmd.index("--output-format") + 1], "json")
        self.assertIn("--dangerously-skip-permissions", cmd)
        self.assertEqual(cmd[cmd.index("--print-timeout") + 1], "0")
        self.assertEqual(cmd[cmd.index("--add-dir") + 1], "/proj/node")
        self.assertNotIn("--model", cmd)

    def test_model_flag(self):
        cmd, _ = build_command("agy", "go", project_dir="/proj", node_dir="/proj/node",
                                model="gemini-3.8-flash-high", max_turns=40, prompt_file="pf")
        self.assertEqual(cmd[cmd.index("--model") + 1], "gemini-3.8-flash-high")

    def test_result_parsing(self):
        import json as _json
        import os as _os
        import tempfile as _tf
        from unittest import mock
        from dream_rsi.workers import run_worker
        tmp = _tf.mkdtemp(prefix="dreamrsi-agy-")
        pf = _os.path.join(tmp, "PROMPT.md"); open(pf, "w").write("hi")
        fake = mock.Mock(returncode=0, stderr="", stdout=_json.dumps({"conversation_id": "c1", "status": "SUCCESS",
                                                                        "response": "done\n", "num_turns": 3,
                                                                        "usage": {"input_tokens": 10}}) + "\n")
        with mock.patch("dream_rsi.workers.subprocess.run", return_value=fake):
            r = run_worker("agy", pf, project_dir=tmp, node_dir=tmp, model=None, max_turns=1, timeout=5)
        self.assertEqual(r["session_id"], "c1"); self.assertEqual(r["stop_reason"], "SUCCESS")
        self.assertEqual(r["num_turns"], 3); self.assertEqual(r["result"], "done\n")


def _available(names):
    """Patch worker_available so only ``names`` report as present on PATH."""
    return mock.patch("dream_rsi.workers.worker_available", side_effect=lambda w: w in names)


class TestMixedWorkerPool(unittest.TestCase):
    """Mixed worker pool (1.5.0): parse_worker_pool / expand_pool / pick_worker / pool_names."""

    def test_single_string_unchanged(self):
        with _available({"claude"}):
            pool = W.parse_worker_pool("claude")
        self.assertEqual(pool, [("claude", 1)])
        self.assertEqual(W.expand_pool(pool), ["claude"])

    def test_comma_separated_string_equal_weight(self):
        with _available({"claude", "agy"}):
            pool = W.parse_worker_pool("claude,agy")
        self.assertEqual(sorted(pool), [("agy", 1), ("claude", 1)])
        expanded = W.expand_pool(pool)
        self.assertEqual(sorted(expanded), ["agy", "claude"])

    def test_list_form(self):
        with _available({"claude", "agy"}):
            pool = W.parse_worker_pool(["claude", "agy"])
        self.assertEqual(sorted(n for n, _ in pool), ["agy", "claude"])

    def test_weighted_dict(self):
        with _available({"claude", "agy"}):
            pool = W.parse_worker_pool({"claude": 2, "agy": 1})
        expanded = W.expand_pool(sorted(pool))
        self.assertEqual(expanded.count("claude"), 2)
        self.assertEqual(expanded.count("agy"), 1)

    def test_weighted_string_syntax(self):
        with _available({"claude", "agy"}):
            pool = W.parse_worker_pool("claude:2,agy:1")
        expanded = W.expand_pool(sorted(pool))
        self.assertEqual(expanded.count("claude"), 2)
        self.assertEqual(expanded.count("agy"), 1)

    def test_pick_worker_round_robin_by_position(self):
        expanded = ["claude", "claude", "agy"]
        self.assertEqual([W.pick_worker(expanded, i) for i in range(6)],
                         ["claude", "claude", "agy", "claude", "claude", "agy"])

    def test_unavailable_dropped_with_one_warning(self):
        warned = []
        with _available({"claude"}):
            pool = W.parse_worker_pool("claude,agy", warn=warned.append)
        self.assertEqual(pool, [("claude", 1)])
        self.assertEqual(len(warned), 1)
        self.assertIn("agy", warned[0])

    def test_raises_when_nothing_available(self):
        with _available(set()):
            with self.assertRaises(WorkerError):
                W.parse_worker_pool("claude,agy")

    def test_unknown_worker_name_raises(self):
        with self.assertRaises(WorkerError):
            W.parse_worker_pool("not-a-real-worker")

    def test_pool_names_never_checks_availability(self):
        # even with NOTHING available on PATH, pool_names must still return the configured names —
        # it is used for Honcho peer naming, which must never depend on PATH / never raise.
        with _available(set()):
            self.assertEqual(W.pool_names("claude,agy"), ["claude", "agy"])
            self.assertEqual(W.pool_names(["agy"]), ["agy"])
            self.assertEqual(W.pool_names({"agy": 3, "claude": 1}), ["agy", "claude"])
            self.assertEqual(W.pool_names(None), ["claude"])


class TestResolveWorkerSpec(unittest.TestCase):
    def test_cli_arg_wins(self):
        self.assertEqual(W.resolve_worker_spec({"worker": "claude"}, cli_worker="agy", env={}), "agy")

    def test_env_default_used_only_when_unmodified(self):
        self.assertEqual(W.resolve_worker_spec({"worker": "claude"}, env={"DREAMRSI_DEFAULT_WORKER": "agy"}), "agy")
        self.assertEqual(W.resolve_worker_spec({"worker": "codex"}, env={"DREAMRSI_DEFAULT_WORKER": "agy"}), "codex")

    def test_task_default_worker_used_only_when_unmodified(self):
        self.assertEqual(W.resolve_worker_spec({"worker": "claude", "default_worker": "agy"}, env={}), "agy")
        self.assertEqual(W.resolve_worker_spec({"worker": "codex", "default_worker": "agy"}, env={}), "codex")

    def test_falls_back_to_claude(self):
        self.assertEqual(W.resolve_worker_spec({}, env={}), "claude")


class TestResolveDeveloperWorker(unittest.TestCase):
    def test_explicit_override_wins(self):
        self.assertEqual(W.resolve_developer_worker({"worker": "claude,agy", "developer_worker": "agy"}), "agy")

    def test_first_pool_entry_no_availability_check(self):
        with _available(set()):   # developer naming must never raise even if nothing is on PATH
            self.assertEqual(W.resolve_developer_worker({"worker": "codex,agy"}), "codex")

    def test_defaults_to_claude(self):
        self.assertEqual(W.resolve_developer_worker({}), "claude")


class TestResolveModel(unittest.TestCase):
    def test_override_wins(self):
        self.assertEqual(W.resolve_model({"model": "sonnet"}, "claude", "discovery", override="opus"), "opus")

    def test_worker_models_per_harness_per_role(self):
        cfg = {"worker_models": {"agy": {"discovery": "gemini-3.8-flash-high", "developer": "gemini-4-argon-high"}}}
        self.assertEqual(W.resolve_model(cfg, "agy", "discovery"), "gemini-3.8-flash-high")
        self.assertEqual(W.resolve_model(cfg, "agy", "developer"), "gemini-4-argon-high")

    def test_claude_harness_uses_model_fields(self):
        cfg = {"model": "sonnet", "developer_model": "opus"}
        self.assertEqual(W.resolve_model(cfg, "claude", "discovery"), "sonnet")
        self.assertEqual(W.resolve_model(cfg, "claude", "developer"), "opus")

    def test_other_harness_uses_legacy_worker_model_fields(self):
        cfg = {"worker_model": "k2", "developer_worker_model": "k2-dev"}
        self.assertEqual(W.resolve_model(cfg, "kimi", "discovery"), "k2")
        self.assertEqual(W.resolve_model(cfg, "kimi", "developer"), "k2-dev")

    def test_worker_models_takes_priority_over_legacy_fields(self):
        cfg = {"worker_model": "legacy", "worker_models": {"agy": {"discovery": "gemini-3.8-flash-high"}}}
        self.assertEqual(W.resolve_model(cfg, "agy", "discovery"), "gemini-3.8-flash-high")


class TestAgyReverification(unittest.TestCase):
    """Re-verify the agy worker against agy 1.4.7 (--help/--effort unchanged; -p/--output-format
    json/--dangerously-skip-permissions/--print-timeout/--add-dir/--model still the contract)."""

    def test_command_shape_matches_1_4_7_help(self):
        cmd, kw = build_command("agy", "explore the search space", project_dir="/proj", node_dir="/proj/node",
                                model="gemini-3.8-flash-high", max_turns=40, prompt_file="pf")
        self.assertEqual(kw, {})
        self.assertEqual(cmd[0], "agy")
        self.assertEqual(cmd[cmd.index("-p") + 1], "explore the search space")
        self.assertEqual(cmd[cmd.index("--output-format") + 1], "json")
        self.assertIn("--dangerously-skip-permissions", cmd)
        self.assertEqual(cmd[cmd.index("--print-timeout") + 1], "0")
        self.assertEqual(cmd[cmd.index("--add-dir") + 1], "/proj/node")
        self.assertEqual(cmd[cmd.index("--model") + 1], "gemini-3.8-flash-high")

    def test_worker_args_can_pass_effort_flag(self):
        # --effort is new-ish on agy's surface; the generic worker_args passthrough already covers it
        # without a dedicated config key.
        cmd, _ = build_command("agy", "go", project_dir="/proj", node_dir="/proj/node", model=None,
                               max_turns=40, prompt_file="pf", extra_args=["--effort", "high"])
        self.assertEqual(cmd[cmd.index("--effort") + 1], "high")

    def test_fake_agy_on_path_argument_construction_and_json_parsing(self):
        """A fake `agy` script on PATH, exercised via the real run_worker() subprocess path."""
        tmp = tempfile.mkdtemp(prefix="dreamrsi-fakeagy-")
        fakebin = os.path.join(tmp, "bin")
        os.makedirs(fakebin, exist_ok=True)
        fake_agy = os.path.join(fakebin, "agy")
        receipt = os.path.join(tmp, "receipt.txt")
        with open(fake_agy, "w") as f:
            f.write(f"""#!/usr/bin/env python3
import json, sys
with open({receipt!r}, "w") as r:
    r.write(" ".join(sys.argv[1:]))
print(json.dumps({{"conversation_id": "fake-1", "status": "SUCCESS", "response": "ok", "num_turns": 2,
                   "usage": {{"input_tokens": 1}}}}))
""")
        os.chmod(fake_agy, 0o755)
        node_dir = os.path.join(tmp, "node")
        os.makedirs(node_dir, exist_ok=True)
        pf = os.path.join(node_dir, "PROMPT.md")
        with open(pf, "w") as f:
            f.write("do the research")
        env = {**os.environ, "PATH": fakebin + os.pathsep + os.environ.get("PATH", "")}
        with mock.patch.dict(os.environ, env, clear=True):
            r = run_worker("agy", pf, project_dir=tmp, node_dir=node_dir, model="gemini-3.8-flash-high",
                           max_turns=1, timeout=15)
        self.assertEqual(r["stop_reason"], "SUCCESS")
        self.assertEqual(r["session_id"], "fake-1")
        with open(receipt) as f:
            argv = f.read()
        self.assertIn("--model gemini-3.8-flash-high", argv)
        self.assertIn("--dangerously-skip-permissions", argv)
        shutil.rmtree(tmp, ignore_errors=True)

    def test_fake_agy_timeout(self):
        tmp = tempfile.mkdtemp(prefix="dreamrsi-fakeagy-timeout-")
        fakebin = os.path.join(tmp, "bin")
        os.makedirs(fakebin, exist_ok=True)
        fake_agy = os.path.join(fakebin, "agy")
        with open(fake_agy, "w") as f:
            f.write("#!/usr/bin/env python3\nimport time\ntime.sleep(5)\n")
        os.chmod(fake_agy, 0o755)
        node_dir = os.path.join(tmp, "node")
        os.makedirs(node_dir, exist_ok=True)
        pf = os.path.join(node_dir, "PROMPT.md")
        with open(pf, "w") as f:
            f.write("go")
        env = {**os.environ, "PATH": fakebin + os.pathsep + os.environ.get("PATH", "")}
        with mock.patch.dict(os.environ, env, clear=True):
            r = run_worker("agy", pf, project_dir=tmp, node_dir=node_dir, model=None, max_turns=1, timeout=1)
        self.assertEqual(r.get("error"), "timeout")
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
