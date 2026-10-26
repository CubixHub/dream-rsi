"""Role prompt rendering, output validation, and Critique blinding (paper Section 3.1)."""
import unittest

from discovery_rsi import roles as R
from discovery_rsi.records import HypothesisNode


SECRET_HISTORY = "SECRET-HISTORY-ID-ZZZ"
SECRET_HARNESS = "v999-SECRET"
SECRET_MODEL = "SECRET-MODEL-NAME"
SECRET_PARENT = "SECRET-PARENT-ID"


def _secret_node():
    return HypothesisNode(id="h1", claim="the claim text", investigation_plan="the plan text",
                          decision_criteria={"support": "s", "weaken": "w", "unclear": "u"},
                          alternative_explanations=["alt1"], evidence=["src1"],
                          parents=[SECRET_PARENT], operation="evolve", history_id=SECRET_HISTORY,
                          harness=SECRET_HARNESS, model=SECRET_MODEL, round=3, cycle=1)


class TestBlinding(unittest.TestCase):
    def test_blind_hypothesis_strips_provenance(self):
        blind = R.blind_hypothesis(_secret_node().to_dict())
        self.assertNotIn("history_id", blind)
        self.assertNotIn("harness", blind)
        self.assertNotIn("model", blind)
        self.assertNotIn("parents", blind)
        self.assertNotIn("round", blind)
        self.assertNotIn("cycle", blind)
        self.assertEqual(blind["claim"], "the claim text")

    def test_critique_prompt_never_leaks_provenance(self):
        node = _secret_node()
        blind = R.blind_hypothesis(node.to_dict())
        text = R.render("critique", {
            "rubric": R.render_rubric(),
            "hypothesis_a": str(blind), "hypothesis_b": str(blind),
            "memory_recall": "", "output_file": "/tmp/out.json",
        })
        for secret in (SECRET_HISTORY, SECRET_HARNESS, SECRET_MODEL, SECRET_PARENT):
            self.assertNotIn(secret, text, f"{secret!r} leaked into a blinded critique prompt")
        self.assertIn("the claim text", text)

    def test_progress_prompt_is_ancestor_aware_and_may_show_lineage(self):
        # Progress is explicitly NOT blinded (paper: "ancestor-aware Progress") -- full node detail,
        # including lineage, is allowed in its prompt.
        text = R.render("progress", {"parents_detail": f"parent history={SECRET_HISTORY}",
                                     "revision_detail": "revision text", "memory_recall": "",
                                     "output_file": "/tmp/out.json"})
        self.assertIn(SECRET_HISTORY, text)


class TestOutputValidation(unittest.TestCase):
    def _write(self, tmp_path, data):
        import json
        with open(tmp_path, "w") as f:
            json.dump(data, f)

    def test_valid_generation_output(self):
        import tempfile, os
        fd, path = tempfile.mkstemp(suffix=".json")
        os.close(fd)
        self._write(path, {"claim": "c", "investigation_plan": "p", "decision_criteria": {}})
        out = R.validate_output("generation", path)
        self.assertEqual(out["claim"], "c")
        os.unlink(path)

    def test_missing_required_field_rejected(self):
        import tempfile, os
        fd, path = tempfile.mkstemp(suffix=".json")
        os.close(fd)
        self._write(path, {"claim": "c"})
        with self.assertRaises(R.RoleError):
            R.validate_output("generation", path)
        os.unlink(path)

    def test_enum_violation_rejected(self):
        import tempfile, os
        fd, path = tempfile.mkstemp(suffix=".json")
        os.close(fd)
        self._write(path, {"outcome": "not-a-valid-outcome"})
        with self.assertRaises(R.RoleError):
            R.validate_output("critique", path)
        os.unlink(path)

    def test_missing_output_file_rejected(self):
        with self.assertRaises(R.RoleError):
            R.validate_output("critique", "/nonexistent/path/out.json")


if __name__ == "__main__":
    unittest.main()
