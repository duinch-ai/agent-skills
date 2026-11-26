import json
import tempfile
import unittest
from pathlib import Path

import helpers as h  # noqa: E402
import gate  # noqa: E402
import review  # noqa: E402
import review_same  # noqa: E402
import store  # noqa: E402
import tasks  # noqa: E402
import verify  # noqa: E402


class ReviewNonceTests(unittest.TestCase):
    def _write_verdict(self, obj):
        f = Path(tempfile.mkdtemp()) / "verdict.json"
        f.write_text(json.dumps(obj), encoding="utf-8")
        return str(f)

    def test_record_rejects_missing_reused_and_stale_nonce_or_diff(self):
        root = h.make_repo()
        ctx = h.ctx_for(root)
        t = tasks.load_task(ctx, "TASK-01")
        verify.verify_task(ctx, t, root)

        # 1. Missing challenge
        base_v = json.loads(h.APPROVE)
        with self.assertRaises(SystemExit) as e1:
            review_same.record(ctx, t, root, self._write_verdict(base_v))
        self.assertIn("review-challenge.json", str(e1.exception))

        # 2. Prompt generates challenge; missing nonce in verdict is rejected
        review_same.prompt_text(ctx, t, root)
        ch = review.load_challenge(ctx, t.id)
        self.assertTrue(ch and ch["nonce"] and ch["diff_sha256"])
        with self.assertRaises(SystemExit) as e2:
            review_same.record(ctx, t, root, self._write_verdict(base_v))
        self.assertIn("nonce", str(e2.exception))

        # 3. Valid verdict succeeds and consumes nonce
        good_v = {**base_v, "nonce": ch["nonce"], "diff_sha256": ch["diff_sha256"]}
        _, rec = review_same.record(ctx, t, root, self._write_verdict(good_v))
        self.assertEqual(rec["nonce"], ch["nonce"])

        # 4. Reusing the same nonce is rejected
        with self.assertRaises(SystemExit) as e3:
            review_same.record(ctx, t, root, self._write_verdict(good_v))
        self.assertIn("already used", str(e3.exception))

        # 5. Stale diff_sha256 after a new commit is rejected
        review_same.prompt_text(ctx, t, root)
        ch2 = review.load_challenge(ctx, t.id)
        (root / "extra.txt").write_text("new change\n")
        h.sh(root, "git", "add", "extra.txt")
        h.sh(root, "git", "commit", "-qm", "extra")
        stale_v = {**base_v, "nonce": ch2["nonce"], "diff_sha256": ch2["diff_sha256"]}
        with self.assertRaises(SystemExit) as e4:
            review_same.record(ctx, t, root, self._write_verdict(stale_v))
        self.assertIn("stale", str(e4.exception))

    def test_gate_rejects_mismatched_or_stale_nonce(self):
        root = h.make_repo()
        ctx = h.ctx_for(root)
        t = tasks.load_task(ctx, "TASK-01")
        verify.verify_task(ctx, t, root)
        head = store.head_info(root)
        ch = review.create_challenge(ctx, t, root)
        store.write(ctx.runs("TASK-01"), "review", {
            "mode": "same-vendor", "verdict": "approve", "findings": [],
            "nonce": "wrong-nonce", "diff_sha256": ch["diff_sha256"], **head,
        })
        ok, reasons, _ = gate.evaluate(ctx, t, root, run_audit=False)
        self.assertFalse(ok)
        self.assertTrue(any("nonce" in r for r in reasons), reasons)


if __name__ == "__main__":
    unittest.main()
