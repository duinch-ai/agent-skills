import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import boundary  # noqa: E402
from catalog import STACK_CATALOG  # noqa: E402


class BoundaryKotlinTests(unittest.TestCase):
    def test_generates_konsist_and_dagp_for_kmp_and_android(self):
        with tempfile.TemporaryDirectory() as td:
            kmp_root = Path(td) / "kmp_app"
            kmp_root.mkdir()
            msgs = boundary.generate_boundary_config(kmp_root, "kmp", "clean", STACK_CATALOG["kmp"])
            konsist = kmp_root / "composeApp/src/commonTest/kotlin/KmpArchitectureTest.kt"
            dagp = kmp_root / "gradle/dependency-analysis.gradle.kts"
            self.assertTrue(konsist.is_file(), msgs)
            self.assertTrue(dagp.is_file(), msgs)
            kt = konsist.read_text(encoding="utf-8")
            self.assertIn('scopeFromSourceSet("commonMain")', kt)
            self.assertIn('startsWith("android.")', kt)
            self.assertIn('scopeFromPackage("..domain..")', kt)
            self.assertIn("buildHealth", dagp.read_text(encoding="utf-8"))

        with tempfile.TemporaryDirectory() as td:
            and_root = Path(td) / "android_app"
            and_root.mkdir()
            msgs2 = boundary.generate_boundary_config(and_root, "android", "modular-clean", STACK_CATALOG["android"])
            konsist2 = and_root / "app/src/test/kotlin/KmpArchitectureTest.kt"
            dagp2 = and_root / "gradle/dependency-analysis.gradle.kts"
            self.assertTrue(konsist2.is_file(), msgs2)
            self.assertTrue(dagp2.is_file(), msgs2)


if __name__ == "__main__":
    unittest.main()
