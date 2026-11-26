"""Diff-scoped mutation probe (gremlins for Go, mutmut for Python) for Risk: high tasks."""
import re
import shutil
import subprocess

import store

DEFAULT_TIMEOUT = 60


def _changed_files(ctx, task, cwd):
    if not ctx.cfg.get("require_git", True):
        return []
    base = task.base or ctx.cfg.get("base_branch", "main")
    rc, out = store.git(cwd, "diff", "--name-only", f"{base}..HEAD")
    if rc != 0:
        return []
    return [line.strip() for line in out.splitlines() if line.strip()]


def _parse_kill_ratio(output):
    """Extract mutation kill ratio (0.0..1.0) from gremlins or mutmut stdout."""
    # gremlins: "Test efficacy: 80.00% (4 killed / 5 total)" or "killed: 4, lived: 1"
    m = re.search(r"efficacy:\s*([0-9]+(?:\.[0-9]+)?)%", output, re.IGNORECASE)
    if m:
        return round(float(m.group(1)) / 100.0, 4)
    km = re.search(r"killed[:\s]+(\d+)", output, re.IGNORECASE)
    lm = re.search(r"(?:lived|survived)[:\s]+(\d+)", output, re.IGNORECASE)
    if km and lm:
        killed, lived = int(km.group(1)), int(lm.group(1))
        total = killed + lived
        return round(killed / total, 4) if total > 0 else 1.0
    return None


def _exec(cmd, **kwargs):
    return subprocess.run(cmd, **kwargs)


def run_probe(ctx, task, cwd, timeout=DEFAULT_TIMEOUT, runner=None, which=None):
    """Run diff-scoped mutation probe when task.risk == 'high'. Returns evidence dict."""
    if task.risk != "high":
        return {"ran": False, "skipped": True, "reason": "risk is not high"}
    changed = _changed_files(ctx, task, cwd)
    go_files = [f for f in changed if f.endswith(".go")]
    py_files = [f for f in changed if f.endswith(".py")]
    which_fn = which or shutil.which
    run_fn = runner or _exec

    cmd = None
    tool = None
    if go_files and which_fn("gremlins"):
        tool = "gremlins"
        base = task.base or ctx.cfg.get("base_branch", "main")
        cmd = ["gremlins", "unleash", "--diff", base]
    elif py_files and which_fn("mutmut"):
        tool = "mutmut"
        cmd = ["mutmut", "run", "--paths-to-mutate", ",".join(py_files)]

    if not cmd:
        return {
            "ran": False,
            "skipped": True,
            "reason": "no matching mutation tool installed or no supported changed files",
            "changed_files": changed,
        }

    timed_out = False
    try:
        cp = run_fn(cmd, cwd=str(cwd), capture_output=True, text=True, timeout=timeout)
        out = (cp.stdout or "") + "\n" + (cp.stderr or "")
        ratio = _parse_kill_ratio(out)
        evidence = {
            "ran": True,
            "skipped": False,
            "tool": tool,
            "cmd": cmd,
            "exit": cp.returncode,
            "timed_out": False,
            "kill_ratio": ratio,
            "changed_files": changed,
        }
    except subprocess.TimeoutExpired:
        timed_out = True
        evidence = {
            "ran": True,
            "skipped": False,
            "tool": tool,
            "cmd": cmd,
            "exit": None,
            "timed_out": timed_out,
            "kill_ratio": None,
            "changed_files": changed,
        }
    store.write(ctx.runs(task.id), "mutation", evidence)
    return evidence
