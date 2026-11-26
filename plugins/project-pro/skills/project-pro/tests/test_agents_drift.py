import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import auditor  # noqa: E402


class AgentsDriftTests(unittest.TestCase):
    def test_flags_broken_paths_and_missing_make_targets(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "src").mkdir()
            (root / "src/real.py").write_text("x = 1\n", encoding="utf-8")
            (root / "Makefile").write_text("test:\n\techo ok\n", encoding="utf-8")
            (root / "AGENTS.md").write_text(
                "# Repo\n"
                "- Valid file: `src/real.py`\n"
                "- Missing file: `src/ghost.py`\n"
                "- Missing script: `python3 scripts/nope.py`\n"
                "- Valid target: `make test`\n"
                "- Missing target: `make deploy-prod`\n",
                encoding="utf-8",
            )

            drift = auditor.check_agents_drift(root)
            self.assertFalse(any("src/real.py" in d for d in drift), drift)
            self.assertFalse(any("make test" in d or "`test`" in d for d in drift), drift)
            self.assertTrue(any("src/ghost.py" in d for d in drift), drift)
            self.assertTrue(any("scripts/nope.py" in d for d in drift), drift)
            self.assertTrue(any("deploy-prod" in d for d in drift), drift)

            with mock.patch("auditor.shutil.which", return_value=None):
                rep = auditor.audit_project(root)
            self.assertTrue(any("AGENTS drift" in w for w in rep["warnings"]), rep["warnings"])


if __name__ == "__main__":
    unittest.main()
