"""External held-out checks executed only at gate time (never exposed to verify or coder prompts)."""
import json
import os
from pathlib import Path

import verify


def held_out_path(ctx, task_id):
    env_dir = os.environ.get("AGENT_TEAM_HELD_OUT_DIR")
    if env_dir:
        return Path(env_dir) / f"{task_id}.json"
    cfg_dir = ctx.cfg.get("held_out_dir")
    if cfg_dir:
        return Path(cfg_dir) / f"{task_id}.json"
    return ctx.runs(task_id) / "held-out.json"


def load_checks(ctx, task_id):
    p = held_out_path(ctx, task_id)
    if not p.is_file():
        return []
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    checks = data.get("checks") if isinstance(data, dict) else data
    if not isinstance(checks, list):
        return []
    return [str(c).strip() for c in checks if str(c).strip()]


def save_checks(ctx, task_id, checks):
    p = held_out_path(ctx, task_id)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"checks": list(checks)}, indent=2) + "\n", encoding="utf-8")
    return p


def run_checks(ctx, task, cwd):
    """Run external held-out checks at gate time and return failure reasons."""
    checks = load_checks(ctx, task.id)
    if not checks:
        return []
    t = ctx.cfg["check_timeout"]
    tail = ctx.cfg["output_tail_chars"]
    specs = [(f"#{i}", cmd) for i, cmd in enumerate(checks, 1)]
    results = verify.run_checks_parallel(specs, cwd, t, tail, max_workers=ctx.cfg.get("check_parallel", 4))
    return [f"held-out check {r['criterion']} failed: {r['cmd']}" for r in results if not r["ok"]]
