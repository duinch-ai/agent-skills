"""Escaped defect log & escalation-ladder enforcement."""
import json
import time
from pathlib import Path

MACHINE_RULES = {"type", "lint", "check"}


def defects_path(root):
    return Path(root) / ".agents" / "memory" / "escaped-defects.jsonl"


def load_defects(root):
    p = defects_path(root)
    if not p.is_file():
        return []
    items = []
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            items.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return items


def record_defect(root, task_id, note, category="general", machine_rule=None):
    """Append a structured escaped-defect record and return (path, record, warnings)."""
    p = defects_path(root)
    p.parent.mkdir(parents=True, exist_ok=True)
    norm_cat = (category or "general").strip().lower()
    norm_rule = (machine_rule or "none").strip().lower()
    rec = {
        "ts": int(time.time()),
        "task_id": task_id,
        "category": norm_cat,
        "note": note.strip(),
        "machine_rule": norm_rule,
    }
    with p.open("a", encoding="utf-8") as f:
        f.write(json.dumps(rec) + "\n")

    all_recs = load_defects(root)
    cat_recs = [r for r in all_recs if (r.get("category") or "").lower() == norm_cat]
    has_machine_rule = any((r.get("machine_rule") or "").lower() in MACHINE_RULES for r in cat_recs)
    warns = []
    if len(cat_recs) >= 2 and not has_machine_rule:
        warns.append(
            f"category '{norm_cat}' recurred {len(cat_recs)} times without a machine-enforced rule (type/lint/check)"
        )
    return p, rec, warns
