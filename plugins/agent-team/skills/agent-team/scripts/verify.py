"""Run a task's `check:` commands (deterministic verification) and store the evidence."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import re
import subprocess
import time

import safety
import store


def _error_hash(results):
    """Normalized hash of failing check outputs to detect zero-progress loops."""
    failing = [r for r in results if not r.get("ok")]
    if not failing:
        return None
    parts = []
    for r in failing:
        tail = r.get("output_tail") or ""
        norm = re.sub(r"\b0x[0-9a-fA-F]+\b", "0xADDR", tail)
        norm = re.sub(r":\d+(?::\d+)?", ":LINE", norm)
        norm = re.sub(r"\s+", " ", norm).strip()
        parts.append(f"{r.get('criterion', '')}:{norm}")
    return hashlib.sha256("\n".join(parts).encode("utf-8")).hexdigest()


def run_check(cmd, cwd, timeout, tail_chars):
    start = time.time()
    try:
        proc = subprocess.Popen(cmd, shell=True, cwd=str(cwd), env=safety.scrubbed_env(),
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                text=True, errors="replace", start_new_session=True)
    except OSError as exc:
        return {"cmd": cmd, "exit": None, "ok": False, "timed_out": False,
                "seconds": 0, "output_tail": f"cannot start: {exc}"}
    timed_out = False
    try:
        out, _ = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
        try:
            import os, signal
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            proc.kill()
        out, _ = proc.communicate()
    code = None if timed_out else proc.returncode
    return {"cmd": cmd, "exit": code, "ok": code == 0, "timed_out": timed_out,
            "seconds": round(time.time() - start, 2),
            "output_tail": safety.tail(safety.redact(out or ""), tail_chars)}


def run_checks_parallel(specs, cwd, timeout, tail_chars, max_workers=4):
    """Run [(criterion_id, cmd), ...] in parallel, deduplicating identical commands while preserving order."""
    unique_cmds = []
    seen = set()
    for _, cmd in specs:
        key = cmd.strip() if cmd else None
        if key and key not in seen:
            seen.add(key)
            unique_cmds.append(key)

    cmd_results = {}
    workers = max(1, min(int(max_workers or 1), len(unique_cmds))) if unique_cmds else 1
    if workers == 1:
        for key in unique_cmds:
            cmd_results[key] = run_check(key, cwd, timeout, tail_chars)
    else:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futs = {key: pool.submit(run_check, key, cwd, timeout, tail_chars) for key in unique_cmds}
            for key, fut in futs.items():
                cmd_results[key] = fut.result()

    results = []
    for crit_id, cmd in specs:
        if not cmd or not cmd.strip():
            results.append({"criterion": crit_id, "cmd": None, "ok": False, "exit": None,
                            "timed_out": False, "seconds": 0,
                            "output_tail": "criterion has no check command"})
            continue
        r = dict(cmd_results[cmd.strip()])
        r["criterion"] = crit_id
        results.append(r)
    return results


def verify_task(ctx, task, cwd, repro_before=False, tokens_used=0):
    """repro_before=True: the repro must FAIL on current main (proves the bug exists)."""
    cfg = ctx.cfg
    d = ctx.runs(task.id)
    t, tail = cfg["check_timeout"], cfg["output_tail_chars"]
    meta = store.head_info(cwd)
    if repro_before:
        ttype = task.meta.get("Type", "").lower()
        target_check = task.repro
        if not target_check and ttype == "feature":
            for c in task.criteria:
                if c.get("check"):
                    target_check = c["check"]
                    break
        if not target_check:
            raise SystemExit(f"{task.id} has no Repro or acceptance check")
        res = run_check(target_check, cwd, t, tail)
        reproduced = not res["ok"]
        path = store.write(d, "repro", {"reproduced": reproduced, "result": res, **meta})
        return {"ok": reproduced, "path": path, "results": [res], "label": "repro-before"}
    specs = []
    if task.repro:
        specs.append(("REPRO", task.repro))
    for c in task.criteria:
        specs.append((c["id"], c["check"]))
    results = run_checks_parallel(specs, cwd, t, tail, max_workers=cfg.get("check_parallel", 4))
    escape_policy = cfg.get("escape_hatch_policy", "warn")
    escape_hits = []
    if escape_policy != "off" and cfg.get("require_git", True):
        diff = safety.git_diff_for_scan(cwd, task.base or cfg.get("base_branch", "main"))
        escape_hits = safety.scan_escape_hatches(diff)
        if escape_hits and escape_policy == "fail":
            summary = "\n".join(f"{h['file']} [{h['rule']}]: {h['line']}" for h in escape_hits[:10])
            results.append({"criterion": "ESCAPE_HATCH", "cmd": "escape-hatch-scanner",
                            "ok": False, "exit": 1, "timed_out": False, "seconds": 0,
                            "output_tail": safety.tail(summary, tail)})
    prev = store.latest(d, "verify")
    cumulative_tokens = int((prev or {}).get("cumulative_tokens", 0)) + int(tokens_used or 0)
    budget = task.max_tokens if task.max_tokens is not None else cfg.get("max_tokens")
    budget_exceeded = budget is not None and cumulative_tokens > int(budget)
    if budget_exceeded:
        results.append({
            "criterion": "TOKEN_BUDGET",
            "cmd": "token-budget-check",
            "ok": False,
            "exit": 1,
            "timed_out": False,
            "seconds": 0,
            "output_tail": f"cumulative tokens {cumulative_tokens} exceeded max_tokens {budget}",
        })
    ok = bool(results) and all(r["ok"] for r in results)
    err_hash = _error_hash(results) if not ok else None
    halted_no_progress = bool(
        not ok
        and cfg.get("no_progress_stop", True)
        and prev is not None
        and not prev.get("ok")
        and err_hash
        and prev.get("error_hash") == err_hash
    )
    payload = {
        "ok": ok,
        "results": results,
        "escape_hatches": escape_hits,
        "error_hash": err_hash,
        "halted_no_progress": halted_no_progress,
        "cumulative_tokens": cumulative_tokens,
        "budget_exceeded": budget_exceeded,
        **meta,
    }
    path = store.write(d, "verify", payload)
    return {
        "ok": ok,
        "path": path,
        "results": results,
        "escape_hatches": escape_hits,
        "error_hash": err_hash,
        "halted_no_progress": halted_no_progress,
        "cumulative_tokens": cumulative_tokens,
        "budget_exceeded": budget_exceeded,
        "label": "verify",
    }
