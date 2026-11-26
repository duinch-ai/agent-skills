"""Tests for TASK-AT-2: tautological check lint & red-before for features."""

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import helpers as h  # noqa: E402

import tasks  # noqa: E402
import verify  # noqa: E402


def _parse_text(text):
    with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False) as f:
        f.write(text)
        p = Path(f.name)
    try:
        return tasks.parse_task(p)
    finally:
        p.unlink(missing_ok=True)


class TestRedBeforeAndTautologicalLint(unittest.TestCase):
    def test_lint_rejects_broad_go_test_bare_pytest_and_grep_on_feature(self):
        for bad_cmd in ("go test ./...", "pytest", "python3 -m pytest", "grep -q foo bar.py"):
            t = _parse_text(
                f"# TASK-1 — Feat\nStatus: Backlog\nType: feature\n\n## Acceptance criteria\n- [ ] Works\n  check: `{bad_cmd}`\n"
            )
            problems = tasks.lint_task(t)
            self.assertTrue(problems, f"expected lint failure for {bad_cmd}")

    def test_lint_allows_named_go_test_and_targeted_pytest(self):
        for good_cmd in (
            "go test -run TestSpecific ./pkg",
            "pytest -k test_specific",
            "python3 -m unittest discover -s tests -p 'test_foo*.py'",
        ):
            t = _parse_text(
                f"# TASK-2 — Feat\nStatus: Backlog\nType: feature\n\n## Acceptance criteria\n- [ ] Works\n  check: `{good_cmd}`\n"
            )
            self.assertEqual(tasks.lint_task(t), [])

    def test_lint_allows_broad_check_on_chore(self):
        t = _parse_text(
            "# TASK-3 — Chore\nStatus: Backlog\nType: chore\n\n## Acceptance criteria\n- [ ] Clean\n  check: `pytest`\n"
        )
        self.assertEqual(tasks.lint_task(t), [])

    def test_repro_before_supports_feature_task_red_on_base(self):
        task_text = (
            "# TASK-01 — New feature\n"
            "Status: In Progress\n"
            "Type: feature\n"
            "Base: main\n\n"
            "## Acceptance criteria\n"
            "- [ ] Feature test passes\n"
            "  check: `python3 -c \"import sys; sys.exit(1)\"`\n"
        )
        root = h.make_repo(task_text)
        ctx = h.ctx_for(root)
        t = tasks.load_task(ctx, "TASK-01")
        out = verify.verify_task(ctx, t, root, repro_before=True)
        self.assertTrue(out["ok"], "red-on-base should return ok=True for repro-before")
        data = json.loads(Path(out["path"]).read_text())
        self.assertTrue(data["reproduced"])


if __name__ == "__main__":
    unittest.main()
