"""Tests for TASK-AT-5: diff-scoped mutation probe for Risk: high tasks."""

import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import helpers as h  # noqa: E402

import gate  # noqa: E402
import mutation  # noqa: E402
import review  # noqa: E402
import store  # noqa: E402
import tasks  # noqa: E402
import verify  # noqa: E402


class TestMutationProbe(unittest.TestCase):
    def test_gate_runs_mutation_probe_on_risk_high_and_records_kill_ratio(self):
        task_text = (
            "# TASK-01 — High risk\nStatus: In Progress\nPriority: P2\nRisk: high\n\n"
            "## Acceptance criteria\n- [ ] Passes\n  check: `true`\n"
        )
        root = h.make_repo(task_text)
        h.sh(root, "git", "checkout", "-qb", "mut-branch")
        (root / "app.go").write_text("package main\n")
        h.sh(root, "git", "add", "app.go")
        h.sh(root, "git", "commit", "-qm", "add go file")

        ctx = h.ctx_for(root)
        t = tasks.load_task(ctx, "TASK-01")
        verify.verify_task(ctx, t, root)
        head = store.head_info(root)
        ch = review.create_challenge(ctx, t, root)
        store.write(ctx.runs("TASK-01"), "review", {
            "mode": "same-vendor", "verdict": "approve", "findings": [],
            "nonce": ch["nonce"], "diff_sha256": ch["diff_sha256"], **head,
        })

        fake_cp = subprocess.CompletedProcess(
            args=["gremlins", "unleash", "--diff", "main"],
            returncode=0,
            stdout="Test efficacy: 80.00% (4 killed / 5 total)\n",
            stderr="",
        )
        with mock.patch("mutation.shutil.which", side_effect=lambda name: "/usr/bin/gremlins" if name == "gremlins" else None), \
             mock.patch("mutation._exec", return_value=fake_cp) as run_mock:
            ok, reasons, warns = gate.evaluate(ctx, t, root, run_audit=False)
            self.assertTrue(ok, reasons)
            self.assertEqual(warns, [])
            self.assertEqual(run_mock.call_args.kwargs.get("timeout"), 60)

        ev = store.latest(ctx.runs("TASK-01"), "mutation")
        self.assertIsNotNone(ev)
        self.assertEqual(ev["tool"], "gremlins")
        self.assertAlmostEqual(ev["kill_ratio"], 0.8)

    def test_mutation_probe_handles_timeout_gracefully(self):
        task_text = (
            "# TASK-01 — Timeout\nStatus: In Progress\nPriority: P2\nRisk: high\n\n"
            "## Acceptance criteria\n- [ ] Passes\n  check: `true`\n"
        )
        root = h.make_repo(task_text)
        h.sh(root, "git", "checkout", "-qb", "mut-timeout")
        (root / "app.py").write_text("x = 1\n")
        h.sh(root, "git", "add", "app.py")
        h.sh(root, "git", "commit", "-qm", "add py file")

        ctx = h.ctx_for(root)
        t = tasks.load_task(ctx, "TASK-01")
        with mock.patch("mutation.shutil.which", side_effect=lambda name: "/usr/bin/mutmut" if name == "mutmut" else None), \
             mock.patch("mutation._exec", side_effect=subprocess.TimeoutExpired(cmd=["mutmut"], timeout=60)):
            ev = mutation.run_probe(ctx, t, root)
        self.assertTrue(ev["timed_out"])
        self.assertIsNone(ev["kill_ratio"])


if __name__ == "__main__":
    unittest.main()
