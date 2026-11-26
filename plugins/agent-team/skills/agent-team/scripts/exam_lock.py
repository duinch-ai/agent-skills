"""Exam lock: snapshot existing test file hashes before coding and detect tampering at gate."""
import fnmatch
import hashlib
import json
import os
import time
from pathlib import Path

TEST_PATTERNS = ("*_test.go", "test_*.py", "*_test.py", "*Test.kt")
SKIP_DIRS = {
    ".git", ".worktrees", ".agent-team", ".agents",
    ".claude", ".codex", ".gemini", ".agy", "node_modules", "__pycache__",
    ".venv", "venv", "build", "dist", ".gradle", "target",
    "Pods", ".next", ".dart_tool", "DerivedData", "vendor",
}


def _is_test_file(name):
    return any(fnmatch.fnmatch(name, pat) for pat in TEST_PATTERNS)


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def snapshot_tests(root):
    """Return {relative_posix_path: sha256_hex} for all existing test files under root."""
    root = Path(root)
    hashes = {}
    if not root.is_dir():
        return hashes
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
        cur = Path(dirpath)
        for fname in sorted(filenames):
            if _is_test_file(fname):
                p = cur / fname
                if p.is_file():
                    hashes[p.relative_to(root).as_posix()] = _sha256(p)
    return hashes


def lock_path(ctx, task_id):
    return ctx.runs(task_id) / "exam-lock.json"


def record_lock(ctx, task_id, root, force=False):
    """Snapshot existing test files into exam-lock.json if not already recorded (or force=True)."""
    lp = lock_path(ctx, task_id)
    if lp.exists() and not force:
        return lp, json.loads(lp.read_text(encoding="utf-8"))
    lp.parent.mkdir(parents=True, exist_ok=True)
    data = {"ts": time.time(), "files": snapshot_tests(root)}
    lp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    return lp, data


def verify_lock(ctx, task, cwd):
    """Return list of exam-tamper problems if existing test files were modified/deleted."""
    if task.allow_test_edit:
        return []
    lp = lock_path(ctx, task.id)
    if not lp.is_file():
        return []
    try:
        data = json.loads(lp.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return [f"exam-tamper: invalid exam-lock.json: {exc}"]
    expected = data.get("files") or {}
    cwd = Path(cwd)
    problems = []
    for rel, sha in sorted(expected.items()):
        target = cwd / rel
        if not target.is_file():
            problems.append(f"exam-tamper: existing test file deleted: {rel}")
        elif _sha256(target) != sha:
            problems.append(f"exam-tamper: existing test file modified without Allow-Test-Edit: yes: {rel}")
    return problems
