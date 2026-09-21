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

from dream_rsi.workers import build_command, run_worker, WorkerError, PLUGIN_ROOT  # noqa: E402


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
