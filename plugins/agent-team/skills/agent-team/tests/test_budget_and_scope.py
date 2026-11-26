"""Tests for TASK-AT-7: no_progress_stop, max_tokens budget, and Allowed-Files scope."""

import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import helpers as h  # noqa: E402

import gate  # noqa: E402
import review  # noqa: E402
import store  # noqa: E402
import tasks  # noqa: E402
import verify  # noqa: E402


class TestBudgetAndScope(unittest.TestCase):
    def test_no_progress_stop_triggers_on_two_identical_failures(self):
        task_text = (
            "# TASK-01 — Flaky\nStatus: In Progress\nPriority: P1\n\n"
            "## Acceptance criteria\n- [ ] Passes\n"
            "  check: `python3 -c \"import sys; print('AssertionError: boom at foo.py:12'); sys.exit(1)\"`\n"
        )
        root = h.make_repo(task_text)
        ctx = h.ctx_for(root)
        t = tasks.load_task(ctx, "TASK-01")
        r1 = verify.verify_task(ctx, t, root)
        self.assertFalse(r1["ok"])
        self.assertFalse(r1["halted_no_progress"])
        r2 = verify.verify_task(ctx, t, root)
        self.assertFalse(r2["ok"])
        self.assertTrue(r2["halted_no_progress"])

    def test_max_tokens_budget_exceeded_blocks_verify_and_gate(self):
        task_text = (
            "# TASK-01 — Budget\nStatus: In Progress\nPriority: P1\nMax-Tokens: 1000\n\n"
            "## Acceptance criteria\n- [ ] Passes\n  check: `true`\n"
        )
        root = h.make_repo(task_text)
        ctx = h.ctx_for(root)
        t = tasks.load_task(ctx, "TASK-01")
        r1 = verify.verify_task(ctx, t, root, tokens_used=600)
        self.assertTrue(r1["ok"])
        self.assertFalse(r1["budget_exceeded"])
        r2 = verify.verify_task(ctx, t, root, tokens_used=500)
        self.assertFalse(r2["ok"])
        self.assertTrue(r2["budget_exceeded"])

    def test_allowed_files_blocks_out_of_scope_edits_at_gate(self):
        task_text = (
            "# TASK-01 — Scoped\nStatus: In Progress\nPriority: P1\nAllowed-Files: src/*.py\n\n"
            "## Acceptance criteria\n- [ ] Passes\n  check: `true`\n"
        )
        root = h.make_repo(task_text)
        h.sh(root, "git", "checkout", "-qb", "scope-branch")
        (root / "secret.txt").write_text("oops\n")
        h.sh(root, "git", "add", "secret.txt")
        h.sh(root, "git", "commit", "-qm", "out of scope")

        ctx = h.ctx_for(root)
        t = tasks.load_task(ctx, "TASK-01")
        verify.verify_task(ctx, t, root)
        head = store.head_info(root)
        ch = review.create_challenge(ctx, t, root)
        store.write(ctx.runs("TASK-01"), "review", {
            "mode": "same-vendor", "verdict": "approve", "findings": [],
            "nonce": ch["nonce"], "diff_sha256": ch["diff_sha256"], **head,
        })
        ok, reasons, _ = gate.evaluate(ctx, t, root, run_audit=False)
        self.assertFalse(ok)
        self.assertTrue(any("out-of-scope file edit" in r for r in reasons), reasons)


if __name__ == "__main__":
    unittest.main()
