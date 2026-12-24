"""Remembers who was written to and what happened. One file on this computer."""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

STAGES = ("ready", "sent", "replied", "won", "lost", "skipped")


def load(path) -> list[dict]:
    p = Path(path)
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else []


def save(path, rows: list[dict]) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(rows, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, p)


def log(path, key: str, stage: str, **more) -> dict:
    if stage not in STAGES:
        raise ValueError(f"stage must be one of: {', '.join(STAGES)}")
    rows = load(path)
    row = next((r for r in rows if r["id"] == key), None)
    if row is None:
        row = {"id": key, "history": []}
        rows.append(row)
    row.update({k: v for k, v in more.items() if v not in (None, "")})
    row["stage"] = stage
    row["history"].append([stage, time.strftime("%Y-%m-%d")])
    save(path, rows)
    return row


def stats(rows: list[dict]) -> dict:
    """What got replies, by problem. Counts only: a few messages are not enough for percentages."""
    out: dict = {"sent": 0, "replied": 0, "won": 0, "earned": {}, "by_problem": {}}
    for r in rows:
        been = {h[0] for h in r["history"]}
        if not been & {"sent", "replied", "won"}:
            continue
        p = out["by_problem"].setdefault(r.get("problem", "unknown"), {"sent": 0, "replied": 0, "won": 0})
        won = r["stage"] == "won"
        for box in (out, p):
            box["sent"] += 1
            box["replied"] += bool(been & {"replied", "won"})
            box["won"] += won
        if won and r.get("amount"):
            cur = r.get("currency", "USD")
            out["earned"][cur] = out["earned"].get(cur, 0) + r["amount"]
    return out
