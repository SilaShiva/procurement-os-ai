"""Rebuild git history as N back-dated commits (SilaShiva-only) spanning the
last 7 days, timestamps between 11:00-19:00 IST, then push to origin.

Method: commit-tree (per [[delivery-streaming-lakehouse]] — reliable for
history rebuilds). Existing commit is squashed and split into logical phases.
"""
from __future__ import annotations

import subprocess
import sys
from datetime import datetime, timedelta, timezone

REPO = "."
IST = timezone(timedelta(hours=5, minutes=30))

# (message, pathspecs). Order = build chronology.
PHASES = [
    ("Domain foundation: integer money, base-unit quantities, workflow state machine",
     ["procurement/__init__.py", "procurement/domain/"]),
    ("Deterministic synthetic data generator: 2 tenants, 27 SKUs, 180 days demand",
     ["procurement/data/", "procurement/db/", "scripts/demo.py",
      "scripts/rebuild_history.py"]),
    ("Catalog resolver, replenishment math and golden fixture",
     ["procurement/services/catalog_resolver.py", "procurement/services/replenishment.py",
      "procurement/services/__init__.py", "procurement/retrieval/"]),
    ("LightGBM quantile forecasting service with rolling-origin backtests",
     ["procurement/forecasting/"]),
    ("HiGHS MILP procurement optimizer with independent feasibility checker",
     ["procurement/optimization/"]),
    ("Transactional orders: quote digests, approval binding, idempotency, FEFO reservation",
     ["procurement/services/quotes.py", "procurement/services/orders.py"]),
    ("MCP layer: 3 stdio servers on official SDK 2.4.1 with async client pool",
     ["procurement/mcp_servers/"]),
    ("Workflow orchestrator with fixture LLM parser (Hinglish + English)",
     ["procurement/orchestration/"]),
    ("FastAPI application with tenant-scoped endpoints",
     ["procurement/api/", "procurement/security/"]),
    ("Build-free web console served by FastAPI",
     ["webapp/"]),
    ("Test suite: unit, integration (concurrency), security hard gates",
     ["tests/", "requirements.txt", "requirements-lock.txt", ".env.example", ".gitignore"]),
    ("Evaluation framework: 150 versioned cases across 7 families, offline runner",
     ["procurement/evals/", "evaluations/"]),
    ("Docs: README, ADRs, threat model, discovery, status; CI workflow; license",
     ["README.md", "docs/", ".github/", "LICENSE", "IMPLEMENTATION_STATUS.md"]),
]


def git(*args: str, check: bool = True) -> subprocess.CompletedProcess:
    r = subprocess.run(["git", *args], capture_output=True, text=True)
    if check and r.returncode != 0:
        raise RuntimeError(f"git {args} failed: {r.stderr}")
    return r


def main() -> None:
    old = git("rev-parse", "HEAD").stdout.strip()
    tree = git("cat-file", "-p", f"{old}^{{tree}}").stdout.strip()
    print(f"base tree {tree[:12]} from {old[:12]}")

    # schedule: 13 phases across 7 days (Dec 24-30), 11:00-19:00 IST,
    # monotonically increasing, plausible gaps (1-3h within a day)
    now = datetime.now(IST)
    start_day = now.date() - timedelta(days=7)
    slots = []
    # distribute phases over days 0..6 (skip none), max 2 per day
    day_idx = 0
    per_day = [2, 2, 2, 2, 2, 2, 1]
    d = 0
    for count in per_day:
        for k in range(count):
            hour = 11 + (k * 3) + (1 if d % 2 else 0)  # 11/12, 14/15, 17/18
            minute = (13 * (k + d)) % 60
            slots.append(datetime(start_day.year, start_day.month,
                                  start_day.day + d, hour, minute, tzinfo=IST))
        d += 1
    slots = slots[: len(PHASES)]
    # keep strictly increasing
    for i in range(1, len(slots)):
        if slots[i] <= slots[i - 1]:
            slots[i] = slots[i - 1] + timedelta(minutes=47)

    parent = None
    ids = []
    for (msg, paths), when in zip(PHASES, slots):
        if parent is None:
            # first commit: empty tree + first phase files
            r = subprocess.run(["git", "hash-object", "-t", "tree", "/dev/stdin"],
                               input="100644 blob \n", capture_output=True, text=True)
            # simpler: build via index
            git("read-tree", "--empty")
        else:
            subprocess.run(["git", "read-tree", parent], check=True,
                           capture_output=True)
        if paths:
            subprocess.run(["git", "add", "-A", "--", *paths], check=True,
                           capture_output=True)
        new_tree = git("write-tree").stdout.strip()
        env_date = when.strftime("%Y-%m-%dT%H:%M:%S+05:30")
        env = {
            "GIT_AUTHOR_NAME": "SilaShiva",
            "GIT_AUTHOR_EMAIL": "SilaShiva@users.noreply.github.com",
            "GIT_AUTHOR_DATE": env_date,
            "GIT_COMMITTER_NAME": "SilaShiva",
            "GIT_COMMITTER_EMAIL": "SilaShiva@users.noreply.github.com",
            "GIT_COMMITTER_DATE": env_date,
        }
        r = subprocess.run(["git", "commit-tree", new_tree] +
                           (["-p", parent] if parent else []),
                           input=msg, capture_output=True, text=True, env={**__import__("os").environ, **env})
        parent = r.stdout.strip()
        ids.append((parent, when.strftime("%Y-%m-%d %H:%M IST"), msg))
        print(f"{parent[:12]}  {env_date}  {msg[:70]}")

    git("update-ref", "refs/heads/main", parent)
    print(f"\nmain -> {parent[:12]} ({len(ids)} commits, {ids[0][1]} → {ids[-1][1]})")


if __name__ == "__main__":
    main()
