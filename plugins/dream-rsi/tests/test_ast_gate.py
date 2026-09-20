"""Unit tests for dream_rsi.ast_gate (SPEC S6: the static allowlist for policy modules)."""
from __future__ import annotations

import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

from dream_rsi.ast_gate import check_policy_source, assert_policy_source, GateError

TEMPLATES_DIR = os.path.join(ROOT, "templates")
MOCK_POLICIES_DIR = os.path.join(TEMPLATES_DIR, "mock_policies")


def read(path):
    with open(path, "r", encoding="utf-8") as f:
        return f.read()


class TestAcceptsRealPolicies(unittest.TestCase):
    def test_accepts_baseline_policy(self):
        src = read(os.path.join(TEMPLATES_DIR, "policy_baseline.py"))
        self.assertEqual(check_policy_source(src), [])

    def test_accepts_mock_policies(self):
        for name in os.listdir(MOCK_POLICIES_DIR):
            if not name.endswith(".py"):
                continue
            with self.subTest(policy=name):
                src = read(os.path.join(MOCK_POLICIES_DIR, name))
                self.assertEqual(check_policy_source(src), [], f"{name} should pass the gate")

    def test_assert_policy_source_does_not_raise_for_a_clean_module(self):
        src = read(os.path.join(TEMPLATES_DIR, "policy_baseline.py"))
        assert_policy_source(src)   # should not raise


MINIMAL_OK = """
NAME = "OptimalPolicy"
class OptimalPolicy:
    def __init__(self, config=None):
        self.beta = 0.5
    def plan_grid(self, context):
        return None
    def solve(self, question, budget=None):
        return None
"""


class TestRejections(unittest.TestCase):
    def assert_rejected(self, src, expect_substr=None):
        problems = check_policy_source(src)
        self.assertTrue(problems, "expected at least one violation")
        if expect_substr:
            self.assertTrue(any(expect_substr in p for p in problems),
                            f"expected a violation containing {expect_substr!r}, got {problems}")
        with self.assertRaises(GateError):
            assert_policy_source(src)

    def test_rejects_import_os(self):
        self.assert_rejected("import os\n" + MINIMAL_OK, "os")

    def test_rejects_import_random(self):
        self.assert_rejected("import random\n" + MINIMAL_OK, "random")

    def test_rejects_open_call(self):
        src = MINIMAL_OK.replace("return None\n", "open('x'); return None\n", 1)
        self.assert_rejected(src, "open")

    def test_rejects_exec(self):
        src = MINIMAL_OK + "\nexec('1+1')\n"
        self.assert_rejected(src, "exec")

    def test_rejects_eval(self):
        src = MINIMAL_OK + "\neval('1+1')\n"
        self.assert_rejected(src, "eval")

    def test_rejects_dunder_import(self):
        src = MINIMAL_OK + "\n__import__('os')\n"
        self.assert_rejected(src, "__import__")

    def test_rejects_getattr_with_dunder_class_name(self):
        src = MINIMAL_OK + "\ngetattr(OptimalPolicy, '__class__')\n"
        self.assert_rejected(src, "getattr")

    def test_rejects_subclasses_attribute(self):
        src = MINIMAL_OK + "\nOptimalPolicy.__subclasses__()\n"
        self.assert_rejected(src, "__subclasses__")

    def test_rejects_relative_import(self):
        src = "from . import something\n" + MINIMAL_OK
        self.assert_rejected(src, "relative")

    def test_rejects_missing_optimal_policy_class(self):
        src = "NAME = 'OptimalPolicy'\nclass SomethingElse:\n    pass\n"
        self.assert_rejected(src, "must define class")

    def test_name_alias_is_respected(self):
        # if NAME points at a different class name, THAT class must exist instead.
        ok = "NAME = 'MyPolicy'\nclass MyPolicy:\n    def __init__(self, config=None): pass\n"
        self.assertEqual(check_policy_source(ok), [])
        missing = "NAME = 'MyPolicy'\nclass OptimalPolicy:\n    def __init__(self, config=None): pass\n"
        self.assert_rejected(missing, "must define class")

    def test_rejects_async_def(self):
        src = MINIMAL_OK + "\nasync def foo():\n    pass\n"
        self.assert_rejected(src, "async")

    def test_rejects_import_from_disallowed_module(self):
        src = "from subprocess import run\n" + MINIMAL_OK
        self.assert_rejected(src, "subprocess")

    def test_rejects_forbidden_globals_locals_vars(self):
        for name in ("globals", "locals", "vars"):
            with self.subTest(name=name):
                src = MINIMAL_OK + f"\n{name}()\n"
                self.assert_rejected(src, name)

    def test_syntax_error_is_reported(self):
        problems = check_policy_source("def broken(:\n")
        self.assertTrue(problems)
        self.assertTrue(any("syntax error" in p for p in problems))

    def test_allows_stdlib_modules_used_by_shipped_policies(self):
        src = "import math\nimport statistics\nimport collections\nimport itertools\n" + MINIMAL_OK
        self.assertEqual(check_policy_source(src), [])


if __name__ == "__main__":
    unittest.main()
