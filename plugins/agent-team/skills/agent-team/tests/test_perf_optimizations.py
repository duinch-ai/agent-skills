import contextlib
import io
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import helpers as h  # noqa: E402
import agent_team  # noqa: E402
import config  # noqa: E402
import exam_lock  # noqa: E402
import review  # noqa: E402
import store  # noqa: E402
import tasks  # noqa: E402
import verify  # noqa: E402


class PerfOptimizationTests(unittest.TestCase):
    def test_verify_runs_checks_in_parallel_and_deduplicates(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            counter = root / "count.txt"
            dup_cmd = f"{sys.executable} -c \"import time; open({str(counter)!r}, 'a').write('x'); time.sleep(0.2)\""
            c1 = f"{sys.executable} -c \"import time; time.sleep(0.2); print('one')\""
            c2 = f"{sys.executable} -c \"import time; time.sleep(0.2); print('two')\""
            specs = [
                ("AC1", dup_cmd),
                ("AC2", c1),
                ("AC3", dup_cmd),
                ("AC4", c2),
                ("AC5", None),
            ]
            t0 = time.perf_counter()
            res = verify.run_checks_parallel(specs, root, timeout=10, tail_chars=500, max_workers=4)
            elapsed = time.perf_counter() - t0

            self.assertEqual([r["criterion"] for r in res], ["AC1", "AC2", "AC3", "AC4", "AC5"])
            self.assertTrue(all(r["ok"] for r in res[:4]))
            self.assertFalse(res[4]["ok"])
            # dup_cmd ran only once despite appearing in AC1 and AC3
            self.assertEqual(len(counter.read_text()), 1)
            # 3 unique 0.2s checks ran in parallel (< 0.55s instead of >= 0.6s)
            self.assertLess(elapsed, 0.55)

    def test_same_vendor_prompt_file_and_stdin_record(self):
        root = h.make_repo()
        p = root / config.CONFIG_REL
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps({"review_mode": "same-vendor", "base_branch": "main"}))

        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = agent_team.main(["--root", str(root), "review", "TASK-01", "--cwd", str(root), "--prompt-file"])
        self.assertEqual(rc, 0, err.getvalue())
        self.assertNotIn("<<<DIFF", out.getvalue())
        prompt_path = root / ".agent-team/runs/TASK-01/review-prompt.md"
        self.assertTrue(prompt_path.is_file())
        content = prompt_path.read_text(encoding="utf-8")
        self.assertIn("<<<DIFF", content)
        self.assertIn('"required"', content)

        # Record verdict via stdin ('-')
        ch = json.loads((root / ".agent-team/runs/TASK-01/review-challenge.json").read_text())
        vobj = json.loads(h.APPROVE)
        vobj.update({"nonce": ch["nonce"], "diff_sha256": ch["diff_sha256"]})
        out2, err2 = io.StringIO(), io.StringIO()
        with mock.patch.object(sys, "stdin", io.StringIO(json.dumps(vobj))):
            with contextlib.redirect_stdout(out2), contextlib.redirect_stderr(err2):
                rc2 = agent_team.main(["--root", str(root), "review", "TASK-01", "--cwd", str(root),
                                       "--record", "-", "--reviewer", "rv"])
        self.assertEqual(rc2, 0, err2.getvalue())
        rec = store.latest(root / ".agent-team/runs/TASK-01", "review")
        self.assertEqual(rec["verdict"], "approve")

        # Mutually exclusive with --prompt
        out3, err3 = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out3), contextlib.redirect_stderr(err3):
            rc3 = agent_team.main(["--root", str(root), "review", "TASK-01", "--cwd", str(root),
                                   "--prompt", "--prompt-file"])
        self.assertEqual(rc3, 2)

    def test_review_diff_excludes_lockfiles_and_generated(self):
        root = h.make_repo()
        (root / "app.py").write_text("print('real code')\n")
        (root / "package-lock.json").write_text('{"lockfileVersion": 3, "noise": "12345"}\n')
        (root / "schema.pb.go").write_text("// generated protobuf\n")
        h.sh(root, "git", "add", "app.py", "package-lock.json", "schema.pb.go")
        h.sh(root, "git", "commit", "-qm", "add code and lockfile")

        ctx = h.ctx_for(root)
        t = tasks.load_task(ctx, "TASK-01")
        diff = review.get_diff(ctx, t, root)
        self.assertIn("app.py", diff)
        self.assertNotIn("package-lock.json", diff)
        self.assertNotIn("schema.pb.go", diff)

    def test_exam_lock_prunes_skip_dirs(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "test_real.py").write_text("assert True\n")
            for skip in ("node_modules", "build", ".venv", ".git"):
                d = root / skip / "nested"
                d.mkdir(parents=True)
                (d / "test_ignored.py").write_text("assert False\n")
            hashes = exam_lock.snapshot_tests(root)
            self.assertEqual(list(hashes.keys()), ["test_real.py"])


if __name__ == "__main__":
    unittest.main()
