"""Tests for TASK-AT-4: external held-out checks executed only at gate time."""

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import helpers as h  # noqa: E402

import gate  # noqa: E402
import held_out  # noqa: E402
import review  # noqa: E402
import review_same  # noqa: E402
import store  # noqa: E402
import tasks  # noqa: E402
import verify  # noqa: E402


class TestHeldOutChecks(unittest.TestCase):
    def test_gate_runs_external_held_out_checks_while_verify_and_prompt_exclude_them(self):
        task_text = (
            "# TASK-01 — Secret exam\nStatus: In Progress\nPriority: P1\n\n"
            "## Acceptance criteria\n- [ ] Public check passes\n  check: `true`\n"
        )
        root = h.make_repo(task_text)
        with tempfile.TemporaryDirectory() as ext_dir:
            with mock.patch.dict(os.environ, {"AGENT_TEAM_HELD_OUT_DIR": ext_dir}):
                ctx = h.ctx_for(root)
                t = tasks.load_task(ctx, "TASK-01")
                held_out.save_checks(ctx, "TASK-01", ["grep -q secret_token_xyz hello.txt"])

                # verify passes without running held-out checks
                vres = verify.verify_task(ctx, t, root)
                self.assertTrue(vres["ok"])
                self.assertNotIn("secret_token_xyz", Path(vres["path"]).read_text())

                # review prompt does not leak held-out checks
                prompt = review_same.prompt_text(ctx, t, root)
                self.assertNotIn("secret_token_xyz", prompt)

                # review approves HEAD
                head = store.head_info(root)
                ch = review.create_challenge(ctx, t, root)
                store.write(ctx.runs("TASK-01"), "review", {
                    "mode": "same-vendor", "verdict": "approve", "findings": [],
                    "nonce": ch["nonce"], "diff_sha256": ch["diff_sha256"], **head,
                })

                # gate fails because held-out check fails
                ok, reasons, _ = gate.evaluate(ctx, t, root, run_audit=False)
                self.assertFalse(ok)
                self.assertTrue(any("held-out check #1 failed" in r for r in reasons), reasons)

                # satisfy held-out check and commit -> gate passes
                (root / "hello.txt").write_text("hello\nsecret_token_xyz\n")
                h.sh(root, "git", "commit", "-qam", "satisfy held-out")
                verify.verify_task(ctx, t, root)
                head = store.head_info(root)
                ch = review.create_challenge(ctx, t, root)
                store.write(ctx.runs("TASK-01"), "review", {
                    "mode": "same-vendor", "verdict": "approve", "findings": [],
                    "nonce": ch["nonce"], "diff_sha256": ch["diff_sha256"], **head,
                })
                ok, reasons, _ = gate.evaluate(ctx, t, root, run_audit=False)
                self.assertTrue(ok, reasons)


if __name__ == "__main__":
    unittest.main()
