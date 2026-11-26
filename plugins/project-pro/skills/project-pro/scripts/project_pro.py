#!/usr/bin/env python3
"""
project-pro CLI — Thin modular entrypoint (100% Python 3 Standard Library).
Subcommands: detect, lookup, init, recommend, wizard, map, audit, report, check-commit-msg, agent-guard.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from agent_guard import run_agent_guard
from auditor import audit_project, check_commit_message, format_audit_markdown
from catalog import ARCH_CHOICES, PRESET_CHOICES, PRODUCT_CATEGORIES, STACK_CATALOG
from detector import detect_project, format_lookup_markdown, generate_codebase_map
from guided import cmd_recommend
from init_cmd import run_init
from tasktracking import DEFAULT_PROVIDER, TASK_PROVIDERS
from wizard import run_wizard


def get_named_test_template(stack: str) -> str | None:
    """Return the discriminating named-test command template for a supported stack."""
    info = STACK_CATALOG.get(stack)
    if not info:
        return None
    return info.get("named_test_template") or (info.get("commands") or {}).get("test_single")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="project-pro CLI: Detect, Lookup Reference Repos, Init Agent/Security Harness, Map, Guard & Audit."
    )
    sub = p.add_subparsers(dest="cmd", required=True)

    p_det = sub.add_parser("detect", help="Detect greenfield vs brownfield, stack & existing agent/hook harness.")
    p_det.add_argument("--target", default=".", help="Project directory path")

    p_lkp = sub.add_parser("lookup", help="Lookup curated gold-standard reference repos & patterns for a stack.")
    p_lkp.add_argument("--stack", choices=[*STACK_CATALOG.keys(), "all"], default="all")
    p_lkp.add_argument("--query", default=None, help="Optional topic to generate GitHub code search queries")
    p_lkp.add_argument("--json", action="store_true", help="Output raw JSON")

    p_init = sub.add_parser("init", help="Initialize agent harness, security hooks, profile & optional directories.")
    p_init.add_argument("--target", default=".", help="Target project directory")
    p_init.add_argument("--category", choices=list(PRODUCT_CATEGORIES.keys()), default=None, help="Product category / purpose")
    p_init.add_argument("--mode", choices=["expert", "guided"], default="expert",
                        help="expert (default): you choose --stack etc.; guided: derive them from --answers")
    p_init.add_argument("--answers", default=None, help="Guided mode: answers JSON file, or `-` for stdin")
    p_init.add_argument("--stack", choices=list(STACK_CATALOG.keys()), default=None, help="Required in expert mode")
    p_init.add_argument("--arch", choices=[k for k, _ in ARCH_CHOICES], default=None)
    p_init.add_argument("--pattern", default=None, help="Presentation/flow pattern (e.g. mvi, mvvm-udf, tca, bloc, fsd)")
    p_init.add_argument(
        "--features",
        default=None,
        help="Comma-separated base feature IDs, or `all` (every applicable feature); overrides --preset "
        "(Rust's recommended set adds the multi-platform CI workflow)",
    )
    p_init.add_argument(
        "--preset", choices=list(PRESET_CHOICES), default=None,
        help="minimal (audit + AGENTS.md only) | recommended (expert default) | all | guided (recommended + "
        "testing-ci + data-integrity + START_HERE.md + scripts/check.sh; guided-mode default); --features/--agents override it",
    )
    p_init.add_argument("--i18n", action="store_true", help="Enable multi-language i18n architecture preset")
    p_init.add_argument("--locales", default="vi,en", help="Comma-separated locale codes (default: vi,en)")
    p_init.add_argument(
        "--agents",
        default=None,
        help="Comma-separated agent & hook targets, or `all`; overrides --preset",
    )
    p_init.add_argument("--ref-repo", default=None, help="Override reference GitHub repo (owner/name)")
    p_init.add_argument("--name", default=None, help="Project display name")
    p_init.add_argument("--scaffold-dirs", action="store_true", help="Create canonical layer/module folders")
    p_init.add_argument("--task-provider", choices=list(TASK_PROVIDERS), default=DEFAULT_PROVIDER, help="Provider for the task-tracking capability")
    p_init.add_argument("--go-module", default=None, help="Go module path for the depguard boundary config (default: read go.mod)")
    p_init.add_argument("--force", action="store_true", help="Overwrite existing harness files")

    p_rec = sub.add_parser("recommend", help="Guided mode: recommend a stack from plain-language answers.")
    p_rec.add_argument("--answers", required=True, help="Answers JSON file, or `-` for stdin")
    p_rec.add_argument("--target", default=".", help="Project directory (existing code takes precedence)")
    p_rec.add_argument("--json", action="store_true", help="Output raw JSON")

    p_wiz = sub.add_parser("wizard", help="Interactive terminal checkbox TUI to configure a project.")
    p_wiz.add_argument("--target", default=".", help="Target project directory")
    p_wiz.add_argument("--force", action="store_true", help="Overwrite existing harness files")

    p_map = sub.add_parser("map", help="Generate compact Codebase Architecture Map (.agents/CODEBASE_MAP.md).")
    p_map.add_argument("--target", default=".", help="Target project directory")
    p_map.add_argument("--write", action="store_true", help="Write directly to <target>/.agents/CODEBASE_MAP.md")

    p_aud = sub.add_parser("audit", help="Audit project for Secrets, OWASP, Domain leaks, God-files & Agent Harness.")
    p_aud.add_argument("--target", default=".", help="Target project directory")
    p_aud.add_argument("--warn-lines", type=int, default=300, help="Soft warning threshold for file LOC")
    p_aud.add_argument("--max-lines", type=int, default=450, help="Hard failure threshold for file LOC")
    p_aud.add_argument("--staged", action="store_true", help="Scan only Git staged files (fast pre-commit mode)")
    p_aud.add_argument("--json", action="store_true", help="Output raw JSON")
    p_aud.add_argument("--fail-on-error", action="store_true", help="Exit code 1 if blocking errors exist")

    p_rep = sub.add_parser("report", help="Render real-time Markdown dashboard of project architecture & security status.")
    p_rep.add_argument("--target", default=".", help="Target project directory")

    p_msg = sub.add_parser("check-commit-msg", help="Validate Conventional Commits & scan commit msg for secrets.")
    p_msg.add_argument("--file", required=True, help="Path to .git/COMMIT_EDITMSG")

    sub.add_parser("agent-guard", help="PreToolUse runtime hook guard for Antigravity & Claude Code.")
    return p


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()

    if args.cmd == "detect":
        print(json.dumps(detect_project(Path(args.target)), indent=2, ensure_ascii=False))
        return 0

    if args.cmd == "lookup":
        if args.json:
            payload = STACK_CATALOG if args.stack == "all" else {args.stack: STACK_CATALOG[args.stack]}
            print(json.dumps(payload, indent=2, ensure_ascii=False))
        else:
            print(format_lookup_markdown(args.stack, args.query))
        return 0

    if args.cmd == "init":
        if args.mode == "expert" and not args.stack:
            parser.error("--stack is required in expert mode (or use --mode guided --answers ...)")
        return run_init(args)

    if args.cmd == "recommend":
        return cmd_recommend(args.answers, Path(args.target), args.json)

    if args.cmd == "wizard":
        return run_wizard(Path(args.target), force=args.force)

    if args.cmd == "map":
        md = generate_codebase_map(Path(args.target), write_file_out=args.write)
        print(f"WRITE: {Path(args.target).resolve() / '.agents' / 'CODEBASE_MAP.md'}" if args.write else md)
        return 0

    if args.cmd == "audit":
        report = audit_project(Path(args.target), warn_lines=args.warn_lines, max_lines=args.max_lines, staged_only=args.staged)
        print(json.dumps(report, indent=2, ensure_ascii=False) if args.json else format_audit_markdown(report))
        return 1 if (args.fail_on_error and report["errors"]) else 0

    if args.cmd == "report":
        target_p = Path(args.target).resolve()
        det = detect_project(target_p)
        aud = audit_project(target_p)
        prof = det.get("existing_profile") or {}
        ok = sum(1 for v in det["harness_present"].values() if v)
        total = len(det["harness_present"])
        print(f"# 📊 Project Pro Dashboard — `{target_p.name}`\n\n| Metric | Value |\n|---|---|")
        print(f"| **Mode** | `{det['mode']}` |")
        print(f"| **Detected Stack** | `{det['stack_label'] or det['detected_stack'] or 'Unconfigured'}` |")
        print(f"| **Architecture / Pattern** | `{prof.get('architecture', det['recommended_arch'])}` / `{prof.get('pattern', det['recommended_pattern'])}` |")
        print(f"| **Reference Repo Anchor** | `{prof.get('referenceRepo', det['recommended_ref_repo'] or 'N/A')}` |")
        print(f"| **Agent & Hook Readiness** | `{ok}/{total}` files active |")
        print(f"| **Task Tracking** | `{det['task_tracking']}` |")
        print(f"| **Audit & Security Gate** | **`{aud['status']}`** (`{len(aud['errors'])}` errors, `{len(aud['warnings'])}` warnings) |\n")
        print(format_audit_markdown(aud))
        return 0

    if args.cmd == "check-commit-msg":
        return check_commit_message(Path(args.file))

    if args.cmd == "agent-guard":
        return run_agent_guard()

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
