"""Tests for TASK-PP-TRIM: <=150-line budget and machine-rung tags in AGENTS.md."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import agents_md  # noqa: E402
import catalog  # noqa: E402


class TestAgentsMdSizeAndTags(unittest.TestCase):
    def test_generated_agents_md_under_150_lines_with_enforcement_tags(self):
        tags = ("[type]", "[lint]", "[check]", "[prose]")
        for stack_name, info in catalog.STACK_CATALOG.items():
            content = agents_md.render_agents_md(
                name=f"demo-{stack_name}",
                info=info,
                arch=info["recommended_arch"],
                pattern=info["recommended_pattern"],
                repo=info["repos"][0]["repo"],
                repo_url=info["repos"][0]["url"],
                features=["solid-dry", "i18n", "task-tracking", "data-integrity"],
                locales=["vi", "en"],
                category="backend",
                task_provider="local",
                workflow_rule_exists=True,
                owner_guide=True,
            )
            lines = content.splitlines()
            self.assertLessEqual(
                len(lines),
                150,
                f"{stack_name} AGENTS.md exceeded 150 lines ({len(lines)})",
            )
            self.assertTrue(
                any(tag in content for tag in tags),
                f"{stack_name} AGENTS.md missing enforcement tags",
            )
            self.assertIn("[lint]", content)
            self.assertIn("[check]", content)
            self.assertIn("[type]", content)


if __name__ == "__main__":
    unittest.main()
