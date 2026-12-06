"""Time reconciliation (NFR-14) and log queries (NFR-15) on synthetic batches.

Usage: uv run python scripts/timing.py
Runs a 250-letter batch with one hidden letter, times the end-of-batch reconciliation and a
regeneration after recovery, then times log queries across 10 dispatched batches.
"""

from __future__ import annotations

import time

from sealcheck.adapters.reconcile import Decision
from sealcheck.scenarios import SUPERVISOR, Run
from sealcheck.synthetic import Letter, recipients


def timed(label: str, fn, *args):  # type: ignore[no-untyped-def]
    started = time.perf_counter()
    result = fn(*args)
    print(f"{label}: {time.perf_counter() - started:.3f} s")
    return result


def main() -> None:
    with Run() as run:
        entries = recipients(250, seed=300)
        run.open_batch("T250", entries)
        hidden = Letter(entries[120])
        for i, entry in enumerate(entries):
            if i == 120:
                continue
            run.insert("T250", [Letter(entry), hidden] if i == 119 else [Letter(entry)])
        run.complete("T250")
        recon = timed("NFR-14 reconciliation, 250 items (limit 60 s)", run.reconcile, "T250")
        run.decide("T250", recon, Decision.HOLD, "open the suspect")
        run.recover("T250", 120)
        timed("NFR-14 regeneration after recovery (limit 30 s)", run.reconcile, "T250")

        for b in range(10):
            batch = recipients(30, seed=400 + b)
            run.open_batch(f"L{b}", batch)
            for entry in batch:
                run.insert(f"L{b}", [Letter(entry)])
            run.complete(f"L{b}")
            run.decide(f"L{b}", run.reconcile(f"L{b}"), Decision.DISPATCH)
        rows = run.conn.execute("SELECT COUNT(*) FROM mailed_log").fetchone()[0]
        name = recipients(30, seed=405)[7].name
        found = timed(
            f"NFR-15 log query across {rows} log entries (limit 5 s)",
            run.reconciler.inquire,
            name,
            SUPERVISOR,
        )
        print(f"  query for {name!r} returned {len(found)} entry")
        missing = timed(
            "NFR-15 log query, name not in any batch (limit 5 s)",
            run.reconciler.inquire,
            "Nobody Anywhere",
            SUPERVISOR,
        )
        print(f"  returned {len(missing)} entries (not_found)")


if __name__ == "__main__":
    main()
