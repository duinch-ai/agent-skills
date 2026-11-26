"""Tests for TASK-PP-8: named_test_template per stack and project_pro helper."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import catalog  # noqa: E402
import project_pro  # noqa: E402


class TestNamedTestTemplates(unittest.TestCase):
    def test_every_stack_defines_valid_named_test_template(self):
        self.assertTrue(catalog.STACK_CATALOG)
        for stack_name, info in catalog.STACK_CATALOG.items():
            tpl = info.get("named_test_template")
            self.assertIsInstance(tpl, str, f"{stack_name} missing named_test_template")
            self.assertTrue(tpl.strip(), f"{stack_name} has empty named_test_template")
            self.assertIn("<", tpl, f"{stack_name} template should contain placeholder: {tpl}")
            self.assertEqual(project_pro.get_named_test_template(stack_name), tpl)

        self.assertIsNone(project_pro.get_named_test_template("unknown-stack"))
        self.assertIn("go test -run", project_pro.get_named_test_template("go"))
        self.assertIn("pytest -k", project_pro.get_named_test_template("python"))
        self.assertIn("--tests", project_pro.get_named_test_template("kmp"))


if __name__ == "__main__":
    unittest.main()
