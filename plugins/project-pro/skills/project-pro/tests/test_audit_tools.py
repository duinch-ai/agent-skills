import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import auditor  # noqa: E402


class AuditToolsTests(unittest.TestCase):
    def test_gitleaks_and_semgrep_adapters_unify_findings(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "app.py").write_text("x = 1\n", encoding="utf-8")

            def fake_which(name):
                if name in ("gitleaks", "semgrep"):
                    return f"/usr/local/bin/{name}"
                return None

            def fake_run(cmd, **kwargs):
                exe = Path(cmd[0]).name
                if exe == "gitleaks":
                    return SimpleNamespace(
                        returncode=1,
                        stdout=json.dumps([{"RuleID": "aws-access-token", "File": "app.py", "StartLine": 1}]),
                        stderr="",
                    )
                if exe == "semgrep":
                    return SimpleNamespace(
                        returncode=0,
                        stdout=json.dumps({
                            "results": [{
                                "check_id": "python.lang.security.audit.exec",
                                "path": "app.py",
                                "start": {"line": 1},
                                "extra": {"severity": "ERROR", "message": "Avoid exec()"},
                            }]
                        }),
                        stderr="",
                    )
                return SimpleNamespace(returncode=0, stdout="", stderr="")

            with mock.patch("auditor.shutil.which", side_effect=fake_which), \
                 mock.patch("auditor.subprocess.run", side_effect=fake_run):
                rep = auditor.audit_project(root)

            self.assertEqual(rep["status"], "FAIL")
            self.assertIn("gitleaks", rep["tools_used"])
            self.assertIn("semgrep/opengrep", rep["tools_used"])
            self.assertTrue(any("[gitleaks] aws-access-token" in e for e in rep["errors"]), rep["errors"])
            self.assertTrue(any("[semgrep] python.lang.security.audit.exec" in e for e in rep["errors"]), rep["errors"])

    def test_regex_fallback_when_tools_absent(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "app.py").write_text("x = 1\n", encoding="utf-8")
            with mock.patch("auditor.shutil.which", return_value=None):
                rep = auditor.audit_project(root)
            self.assertEqual(rep["tools_used"], ["regex-fallback"])


if __name__ == "__main__":
    unittest.main()
