"""Tests for TASK-AT-10: escaped defect log & escalation-ladder enforcement."""

import io
import json
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import helpers as h  # noqa: E402

import agent_team  # noqa: E402
import defects  # noqa: E402


class TestEscapedDefects(unittest.TestCase):
    def test_defect_logs_jsonl_and_warns_on_recurring_category_without_machine_rule(self):
        root = h.make_repo()
        buf1 = io.StringIO()
        with redirect_stdout(buf1):
            rc = agent_team.main(["--root", str(root), "defect", "TASK-01", "--note", "missed null check", "--category", "null-safety"])
        self.assertEqual(rc, 0)
        self.assertNotIn("warn:", buf1.getvalue())

        buf2 = io.StringIO()
        with redirect_stdout(buf2):
            rc = agent_team.main(["--root", str(root), "defect", "TASK-02", "--note", "another NPE", "--category", "null-safety"])
        self.assertEqual(rc, 0)
        self.assertIn("warn:", buf2.getvalue())
        self.assertIn("null-safety", buf2.getvalue())

        log_path = defects.defects_path(root)
        lines = log_path.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 2)
        self.assertEqual(json.loads(lines[1])["task_id"], "TASK-02")

        # Once a machine rule is added, warning stops
        buf3 = io.StringIO()
        with redirect_stdout(buf3):
            rc = agent_team.main(["--root", str(root), "defect", "TASK-03", "--note", "added lint", "--category", "null-safety", "--rule", "lint"])
        self.assertEqual(rc, 0)
        self.assertNotIn("warn:", buf3.getvalue())


if __name__ == "__main__":
    unittest.main()
