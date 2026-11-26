"""Tests for TASK-AT-9: golden gate fixture contract shared between Python and Go."""

import json
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import helpers as h  # noqa: E402

import exam_lock  # noqa: E402
import gate  # noqa: E402
import review  # noqa: E402
import store  # noqa: E402
import tasks  # noqa: E402
import verify  # noqa: E402

FIXTURE_PATH = Path(__file__).resolve().parent / "fixtures" / "golden_gate.json"
GO_FIXTURE_PATH = Path("/Volumes/512GB/duinch/agentry-core/internal/team/service/testdata/golden_gate.json")
GO_TEAM_DIR = Path("/Volumes/512GB/duinch/agentry-core")


class TestGoldenGateContract(unittest.TestCase):
    def test_python_gate_matches_golden_fixtures(self):
        suite = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
        self.assertTrue(suite["scenarios"])

        for sc in suite["scenarios"]:
            with self.subTest(scenario=sc["name"]):
                check_cmd = "true" if sc["reexec_ok"] else "false"
                task_text = (
                    f"# TASK-01 — {sc['name']}\nStatus: In Progress\nPriority: P1\n\n"
                    f"## Acceptance criteria\n- [ ] Check\n  check: `{check_cmd}`\n"
                )
                root = h.make_repo(task_text)
                (root / "test_existing.py").write_text("def test_x():\n    assert True\n")
                h.sh(root, "git", "add", "test_existing.py")
                h.sh(root, "git", "commit", "-qm", "add test")

                ctx = h.ctx_for(root)
                t = tasks.load_task(ctx, "TASK-01")
                exam_lock.record_lock(ctx, "TASK-01", root)

                # Initial verify & review
                head = store.head_info(root)
                store.write(ctx.runs("TASK-01"), "verify", {"ok": sc["verify_ok"], **head})
                ch = review.create_challenge(ctx, t, root)
                decision = "approve" if sc["review_approved"] else "request-changes"
                review_head = head["head"] if sc["review_head_matches"] else "0000000"
                store.write(ctx.runs("TASK-01"), "review", {
                    "mode": "same-vendor",
                    "verdict": decision,
                    "findings": [],
                    "nonce": ch["nonce"],
                    "diff_sha256": ch["diff_sha256"],
                    "head": review_head,
                    "dirty": False,
                })

                if sc["test_tampered"]:
                    (root / "test_existing.py").write_text("def test_x():\n    pass\n")
                    h.sh(root, "git", "commit", "-qam", "tamper test")
                    # Re-sign verify/review on new commit so only exam_lock fails
                    head = store.head_info(root)
                    store.write(ctx.runs("TASK-01"), "verify", {"ok": True, **head})
                    ch = review.create_challenge(ctx, t, root)
                    store.write(ctx.runs("TASK-01"), "review", {
                        "mode": "same-vendor", "verdict": "approve", "findings": [],
                        "nonce": ch["nonce"], "diff_sha256": ch["diff_sha256"], **head,
                    })

                if not sc["clean"]:
                    (root / "dirty.txt").write_text("uncommitted\n")

                ok, reasons, _ = gate.evaluate(ctx, t, root, run_audit=False)
                self.assertEqual(ok, sc["expected_ok"], f"{sc['name']} reasons={reasons}")

    def test_go_golden_gate_contract_matches_if_present(self):
        if GO_FIXTURE_PATH.is_file():
            self.assertEqual(
                FIXTURE_PATH.read_text(encoding="utf-8"),
                GO_FIXTURE_PATH.read_text(encoding="utf-8"),
            )
        if (GO_TEAM_DIR / "internal" / "team" / "service").is_dir() and shutil.which("go"):
            cp = subprocess.run(
                ["go", "test", "./internal/team/service", "-run", "TestGoldenGateContract"],
                cwd=str(GO_TEAM_DIR),
                capture_output=True,
                text=True,
            )
            self.assertEqual(cp.returncode, 0, cp.stdout + cp.stderr)


if __name__ == "__main__":
    unittest.main()
