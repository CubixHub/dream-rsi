"""Smoke tests for the dreamrsi CLI entry point (SPEC S11, S14.1)."""
from __future__ import annotations

import contextlib
import io
import os
import subprocess
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS_DIR = os.path.join(ROOT, "scripts")
sys.path.insert(0, SCRIPTS_DIR)

from dream_rsi import cli, __version__


class TestVersion(unittest.TestCase):
    def test_version_flag_via_subprocess(self):
        # argparse's `action="version"` calls sys.exit(); easiest to assert on the real CLI
        # entry point as a subprocess, exactly as a user would invoke it.
        env = {**os.environ, "PYTHONPATH": SCRIPTS_DIR}
        proc = subprocess.run([sys.executable, "-m", "dream_rsi", "--version"],
                              capture_output=True, text=True, env=env, timeout=15)
        self.assertEqual(proc.returncode, 0)
        self.assertIn(__version__, proc.stdout)

    def test_version_flag_in_process(self):
        buf = io.StringIO()
        with self.assertRaises(SystemExit) as ctx:
            with contextlib.redirect_stdout(buf):
                cli.main(["--version"])
        self.assertEqual(ctx.exception.code, 0)
        self.assertIn(__version__, buf.getvalue())


class TestSelftest(unittest.TestCase):
    def test_selftest_returns_zero(self):
        # dreamrsi selftest (SPEC S14.1): 2 iterations of the toy task, mock engine, in < 60s.
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = cli.main(["selftest"])
        self.assertEqual(rc, 0, buf.getvalue())
        self.assertIn('"selftest": "PASS"', buf.getvalue())


if __name__ == "__main__":
    unittest.main()
