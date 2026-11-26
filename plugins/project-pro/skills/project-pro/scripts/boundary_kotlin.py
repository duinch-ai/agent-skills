"""Kotlin / KMP / Android boundary config: Konsist architecture test + DAGP buildHealth."""

from __future__ import annotations

from pathlib import Path
from typing import Any

KONSIST_TEST = """package architecture

import com.lemonappdev.konsist.api.Konsist
import com.lemonappdev.konsist.api.verify.assertFalse
import kotlin.test.Test

class KmpArchitectureTest {
    @Test
    fun `commonMain does not import android or java packages`() {
        Konsist
            .scopeFromSourceSet("commonMain")
            .files
            .assertFalse { file ->
                file.hasImport { imp ->
                    imp.name.startsWith("android.") || imp.name.startsWith("java.")
                }
            }
    }

    @Test
    fun `domain layer does not depend on data, ui, or presentation`() {
        Konsist
            .scopeFromPackage("..domain..")
            .files
            .assertFalse { file ->
                file.hasImport { imp ->
                    imp.name.contains(".data.") ||
                        imp.name.contains(".ui.") ||
                        imp.name.contains(".presentation.") ||
                        imp.name.startsWith("androidx.compose.") ||
                        imp.name.startsWith("androidx.room.") ||
                        imp.name.startsWith("io.ktor.")
                }
            }
    }
}
"""

DAGP_GRADLE = """// Dependency Analysis Gradle Plugin (DAGP) — run `./gradlew buildHealth`
// Apply in root build.gradle.kts: plugins { id("com.autonomousapps.dependency-analysis") version "2.17.0" }
dependencyAnalysis {
    issues {
        all {
            onAny {
                severity("fail")
            }
        }
    }
}
"""


def generate(target: Path, arch: str, info: dict[str, Any]) -> list[str]:
    target = Path(target)
    is_kmp = "composeApp" in str(info.get("scaffold_dirs", {})) or "KMP" in str(info.get("label", ""))
    test_rel = (
        Path("composeApp/src/commonTest/kotlin/KmpArchitectureTest.kt")
        if is_kmp
        else Path("app/src/test/kotlin/KmpArchitectureTest.kt")
    )
    dagp_rel = Path("gradle/dependency-analysis.gradle.kts")

    notes: list[str] = []
    for rel, content, label in (
        (test_rel, KONSIST_TEST, "Konsist architecture test"),
        (dagp_rel, DAGP_GRADLE, "DAGP buildHealth config"),
    ):
        dest = target / rel
        if dest.exists():
            notes.append(f"kept existing `{rel.as_posix()}` ({label} not overwritten)")
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(content, encoding="utf-8")
        notes.append(f"wrote `{rel.as_posix()}` ({label})")
    return notes
