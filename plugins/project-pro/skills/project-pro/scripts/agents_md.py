"""Renderer for the root AGENTS.md (repo facts only: commands, layer rules, coding standards, security)."""

from __future__ import annotations

from typing import Any

import tasktracking


AGENTS_MD_MAX_LINES = 150

# Optional `data-integrity` capability; wording follows the hand-written rule in the agentry repo's AGENTS.md section 7.
DATA_INTEGRITY_SECTION = """
## 7. Data Integrity — Never Invent Values
- `[prose]` Every number, limit, price, quota, context length, version, flag or model id in code, fixtures, docs and reports must come from a verifiable source (CLI `--help`/output, official docs, API response). Leave unknown fields empty/`nil`; never guess defaults.
- `[prose]` Test fixtures for CLI/API parsers are **recorded from real runs** (note CLI name + version + date), not hand-written (except synthetic malformed edge cases).
- `[check]` Reports state only verified tool output (real test counts); anything unverified is labelled "not verified".
"""


def render_agents_md(
    name: str,
    info: dict[str, Any],
    arch: str,
    pattern: str,
    repo: str,
    repo_url: str,
    features: list[str],
    locales: list[str] | None = None,
    category: str | None = None,
    task_provider: str | None = None,
    workflow_rule_exists: bool = False,
    owner_guide: bool = False,
) -> str:
    cmds = info["commands"]
    feat_badges = ", ".join(f"`{f}`" for f in features) if features else "`solid-dry`"

    cat_line = ""
    cat_pointer = ""
    if category:
        from catalog import PRODUCT_CATEGORIES

        cat_title = PRODUCT_CATEGORIES.get(category, {}).get("label", category)
        cat_line = f"- **Product Category**: `{cat_title}` (`{category}`)\n"
        cat_pointer = " | [`category`](./.agents/rules/product-category.md)"

    if arch in {"clean", "modular-clean", "hexagonal"}:
        dep_rules = (
            "- `[check]` **Dependency Rule**: `Presentation/Entrypoints -> Domain <- Data/Adapters`.\n"
            "- `[lint]` **Domain Layer**: Pure language types; zero UI/HTTP/ORM/Data imports.\n"
            "- `[type]` **Data & Presentation**: Isolate `*Dto`/`*Entity` in Data; stateless UI + `Sealed UiState`."
        )
    elif arch == "vertical-slice":
        dep_rules = (
            "- `[check]` **Slice Flow**: `shared/core -> features/<slice> -> app`; cross-feature imports via public entrypoints only.\n"
            "- `[type]` **Boundary Isolation**: Keep transport DTOs separate from UI state."
        )
    else:
        dep_rules = (
            "- `[check]` **Modular Core**: Separate pure `core/` from I/O `adapters/` and entrypoints."
        )
    if info["label"].startswith("Rust "):
        dep_rules = (
            "- `[check]` **Dependency Rule**: Keep domain crates independent from UI, transport, DB, and runtime frameworks.\n"
            "- `[type]` **Rust Modeling**: Prefer ownership-based APIs, enums/newtypes, narrow traits, and `Result<T, E>`.\n"
            "- `[check]` **Platform Contract**: Build/test Linux, macOS, and Windows in CI; gate extra targets on provisioned SDKs."
        )
        solid_rules = "Use ownership, enums, and traits for invariants; wire/DB models only at real boundaries."
    else:
        solid_rules = "Separate `*Dto`, `*Entity`, `Domain`, and `*UiState`; sealed states over boolean flags."

    i18n_rule_line = ""
    i18n_pointer = ""
    if "i18n" in features and locales:
        loc_str = ", ".join(locales)
        std_name = info.get("i18n", {}).get("standard", "Platform i18n")
        i18n_rule_line = f"\n- `[lint]` **i18n**: Catalog `{std_name}` (locales: `{loc_str}`); zero hardcoded UI strings."
        i18n_pointer = " | [`i18n`](./.agents/rules/i18n-localization.md)"

    workflow_line = (
        "Agent working method: see [`.agents/rules/agent-workflow.md`](./.agents/rules/agent-workflow.md)"
        if workflow_rule_exists
        else "Agent working method: agent-team skill (optional)"
    )
    owner_line = "\n- Non-technical owner guide: START_HERE.md" if owner_guide else ""
    task_section = tasktracking.agents_md_section(task_provider) if "task-tracking" in features else ""

    data_section = DATA_INTEGRITY_SECTION if "data-integrity" in features else ""

    rendered = f"""# {name} — AI Agent Engineering & Security Contract

> Managed by `project-pro` (`.agents/project-profile.json`). Rules carry enforcement tags: `[type]`, `[lint]`, `[check]`, `[prose]`.

## 1. Architectural Profile
{cat_line}- **Stack**: {info['label']}
- **Architecture**: `{arch}` | **Flow / State Pattern**: `{pattern}`
- **Gold-Standard Reference Repo**: [`{repo}`]({repo_url})
- **Enabled Capabilities**: {feat_badges}

## 2. Canonical Commands
- **Build**: `{cmds['build']}`
- **Run All Tests**: `{cmds['test_all']}`
- **Run Single Test**: `{cmds['test_single']}`
- **Lint & Typecheck**: `{cmds['lint']}`
- **Security Audit**: `{cmds['sec_audit']}`

## 3. Layer & Module Dependency Rules
{dep_rules}{i18n_rule_line}
- `[check]` **Boundary Enforcement**: {info['boundary_tool']}

## 4. Coding Standards Checklist
1. `[lint]` **File Split**: 1 responsibility per file (`> 300 LOC` WARN, `> 450 LOC` FAIL). Touch only required files.
2. `[type]` **Modeling & Purity**: {solid_rules}
3. `[lint]` **No Leftovers & Security**: Zero hardcoded secrets, parameterized SQL, validated input, no `--no-verify`.
4. `[check]` **Tests**: Run `Single Test` -> `Lint/Typecheck` -> `audit` until green.

## 5. Scoped Rules & Docs (Read on Demand)
- Map & Lessons: [`.agents/CODEBASE_MAP.md`](./.agents/CODEBASE_MAP.md) | [`lessons.md`](./.agents/memory/lessons.md)
- Rules: [`execution`](./.agents/rules/execution-harness.md) | [`security`](./.agents/rules/security-gate.md) | [`domain`](./.agents/rules/domain-layer.md) | [`data`](./.agents/rules/data-layer.md) | [`presentation`](./.agents/rules/presentation-layer.md){i18n_pointer}{cat_pointer}
- ADR: [`docs/architecture/ADR-0001-architecture.md`](./docs/architecture/ADR-0001-architecture.md)
- {workflow_line}{owner_line}
{task_section}{data_section}"""
    lines = rendered.splitlines()
    if len(lines) > AGENTS_MD_MAX_LINES:
        lines = lines[:AGENTS_MD_MAX_LINES]
    return "\n".join(lines).rstrip() + "\n"
