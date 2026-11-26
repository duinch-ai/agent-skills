"""Outbox hygiene (provider-neutral, pure): group entries and find ones that can never apply."""
import re
from datetime import datetime, timezone

# `gh project item-list --limit`; a board this big may be truncated, so absence proves nothing.
BOARD_FETCH_LIMIT = 150


def _ts(value):
    try:
        dt = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _issue_number(url):
    m = re.search(r"/issues/(\d+)\s*$", url or "")
    return int(m.group(1)) if m else None


def plan_prune(outbox, remote_items, fetched_at, limit=BOARD_FETCH_LIMIT):
    """Split outbox into (kept, dropped) using a board snapshot that was fetched live at `fetched_at` (epoch).

    dropped = {"move": [...], "attach_issue": [...]}.
    - move: task has no card on the board AND entry was queued before the fetch (entry without queued_at is kept).
    - attach_issue: issue number/url is already a card on the board.
    A snapshot that hit the fetch limit may be truncated, so `move` is never dropped from it.
    """
    task_ids, issue_nums, issue_urls = set(), set(), set()
    for i in remote_items:
        m = re.match(r"^([A-Za-z0-9]+-\d+)", i.get("title", ""))
        if m:
            task_ids.add(m.group(1).upper())
        content = i.get("content") or {}
        if content.get("number") is not None:
            issue_nums.add(content["number"])
        if content.get("url"):
            issue_urls.add(content["url"].strip())
    complete = len(remote_items) < limit
    fetched = datetime.fromtimestamp(fetched_at, timezone.utc)

    kept, dropped = [], {"move": [], "attach_issue": []}
    for e in outbox:
        action = e.get("action")
        queued = _ts(e.get("queued_at"))
        if action == "move" and complete and queued and queued < fetched \
                and str(e.get("task_id", "")).upper() not in task_ids:
            dropped["move"].append(e)
        elif action == "attach_issue" and (
                (e.get("issue_url") or "").strip() in issue_urls or _issue_number(e.get("issue_url")) in issue_nums):
            dropped["attach_issue"].append(e)
        else:
            kept.append(e)
    return kept, dropped


def describe_dropped(dropped, dry_run=False):
    verb = "Would drop" if dry_run else "Dropped"
    labels = {"move": "move entries for tasks not on the board",
              "attach_issue": "attach_issue entries already on the board"}
    return [f"{verb} {len(v)} {labels[k]}" for k, v in dropped.items() if v]


def group_lines(outbox):
    """One line per (action, status) with a count."""
    counts = {}
    for e in outbox:
        key = (e.get("action", "?"), e.get("status", "-"))
        counts[key] = counts.get(key, 0) + 1
    return [f"  {a:<13} {s:<12} x{n}" for (a, s), n in sorted(counts.items())]
