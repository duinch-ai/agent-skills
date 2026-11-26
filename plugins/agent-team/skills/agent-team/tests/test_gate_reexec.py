import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import helpers as h  # noqa: E402
import config  # noqa: E402
import gate  # noqa: E402
import review  # noqa: E402
import store  # noqa: E402
import tasks  # noqa: E402


class GateReexecTests(unittest.TestCase):
    def test_gate_fails_when_check_fails_despite_green_verify_json(self):
        # Task check fails (hello.txt does not contain "missing-needle"),
        # even though verify-1.json was forged/recorded as ok=True on HEAD.
        task_text = (
            "# TASK-01 — Check re-exec\nStatus: In Progress\nPriority: P0\n\n"
            "## Acceptance criteria\n- [ ] Needle present\n  check: `grep -q missing-needle hello.txt`\n"
        )
        root = h.make_repo(task_text)
        ctx = h.ctx_for(root)
        t = tasks.load_task(ctx, "TASK-01")
        head = store.head_info(root)
        d = ctx.runs("TASK-01")
        store.write(d, "verify", {"ok": True, **head})
        ch = review.create_challenge(ctx, t, root)
        store.write(d, "review", {
            "mode": "same-vendor", "verdict": "approve", "findings": [],
            "nonce": ch["nonce"], "diff_sha256": ch["diff_sha256"], **head,
        })
        ok, reasons, _ = gate.evaluate(ctx, t, root, run_audit=False)
        self.assertFalse(ok)
        self.assertTrue(any("gate re-exec failed" in r for r in reasons), reasons)

    def test_gate_supports_external_state_dir(self):
        root = h.make_repo()
        with tempfile.TemporaryDirectory() as ext_dir:
            with mock.patch.dict(os.environ, {"AGENT_TEAM_STATE_DIR": ext_dir}):
                ctx = config.Ctx(root)
                self.assertEqual(ctx.runs("TASK-01"), Path(ext_dir) / "TASK-01")


if __name__ == "__main__":
    unittest.main()
