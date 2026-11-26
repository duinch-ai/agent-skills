import unittest

import helpers as h  # noqa: E402
import exam_lock  # noqa: E402
import gate  # noqa: E402
import review  # noqa: E402
import store  # noqa: E402
import tasks  # noqa: E402
import verify  # noqa: E402


class ExamLockTests(unittest.TestCase):
    def _setup_repo_with_test(self, allow_edit=False):
        extra = "Allow-Test-Edit: yes\n" if allow_edit else ""
        task_text = (
            f"# TASK-01 — Exam lock\nStatus: In Progress\nPriority: P0\n{extra}\n"
            "## Acceptance criteria\n- [ ] Check passes\n  check: `grep -q hello hello.txt`\n"
        )
        root = h.make_repo(task_text)
        (root / "test_sample.py").write_text("def test_ok():\n    assert True\n")
        (root / "pkg_test.go").write_text("package pkg\n")
        (root / "AppTest.kt").write_text("class AppTest {}\n")
        h.sh(root, "git", "add", "-A")
        h.sh(root, "git", "commit", "-qm", "add existing tests")
        return root

    def _approve_and_gate(self, ctx, t, root):
        verify.verify_task(ctx, t, root)
        head = store.head_info(root)
        ch = review.create_challenge(ctx, t, root)
        store.write(ctx.runs("TASK-01"), "review", {
            "mode": "same-vendor", "verdict": "approve", "findings": [],
            "nonce": ch["nonce"], "diff_sha256": ch["diff_sha256"], **head,
        })
        return gate.evaluate(ctx, t, root, run_audit=False)

    def test_tampering_existing_test_fails_gate(self):
        root = self._setup_repo_with_test(allow_edit=False)
        ctx = h.ctx_for(root)
        t = tasks.load_task(ctx, "TASK-01")
        exam_lock.record_lock(ctx, t.id, root)

        # Coder modifies existing test file and commits
        (root / "test_sample.py").write_text("def test_ok():\n    assert True  # weakened\n")
        h.sh(root, "git", "commit", "-qam", "weaken test")

        ok, reasons, _ = self._approve_and_gate(ctx, t, root)
        self.assertFalse(ok)
        self.assertTrue(any("exam-tamper" in r and "test_sample.py" in r for r in reasons), reasons)

    def test_adding_new_test_or_allow_test_edit_passes(self):
        root = self._setup_repo_with_test(allow_edit=False)
        ctx = h.ctx_for(root)
        t = tasks.load_task(ctx, "TASK-01")
        exam_lock.record_lock(ctx, t.id, root)

        # Adding a brand-new test file is allowed
        (root / "test_new.py").write_text("def test_new():\n    assert 1 == 1\n")
        h.sh(root, "git", "add", "test_new.py")
        h.sh(root, "git", "commit", "-qm", "add new test")
        ok, reasons, _ = self._approve_and_gate(ctx, t, root)
        self.assertTrue(ok, reasons)

        # With Allow-Test-Edit: yes, modifying an existing test is allowed
        root2 = self._setup_repo_with_test(allow_edit=True)
        ctx2 = h.ctx_for(root2)
        t2 = tasks.load_task(ctx2, "TASK-01")
        exam_lock.record_lock(ctx2, t2.id, root2)
        (root2 / "pkg_test.go").write_text("package pkg // updated\n")
        h.sh(root2, "git", "commit", "-qam", "edit go test")
        ok2, reasons2, _ = self._approve_and_gate(ctx2, t2, root2)
        self.assertTrue(ok2, reasons2)


if __name__ == "__main__":
    unittest.main()
