"""
Task 0 — data inventory. Counts every table, sizes the honest pre-lock data,
and sanity-checks the rounds_cache export.

Run:  python3 -m research.inventory
"""
import sqlite3
import statistics as st

from research.common import DB_PATH, load_rounds


def main():
    rounds = load_rounds()
    print("=" * 80)
    print(f"  rounds_cache export: {len(rounds)} resolved rounds "
          f"({rounds[0]['epoch']}–{rounds[-1]['epoch']})")
    gaps = sum(1 for a, b in zip(rounds, rounds[1:]) if b["epoch"] != a["epoch"] + 1)
    up = sum(1 for r in rounds if r["outcome"] == "UP")
    zero_pool = sum(1 for r in rounds if r["total"] <= 0)
    bad_price = sum(1 for r in rounds if r["lock"] <= 0 or r["close"] <= 0)
    # outcome column consistency vs prices
    mismatch = sum(1 for r in rounds
                   if (r["close"] > r["lock"]) != (r["outcome"] == "UP")
                   and r["close"] != r["lock"])
    print(f"  epoch gaps: {gaps} | UP {up/len(rounds)*100:.2f}% | zero-pool rows "
          f"{zero_pool} | bad-price rows {bad_price} | outcome/price mismatches {mismatch}")
    pools = sorted(r["total"] for r in rounds if r["total"] > 0)
    print(f"  pool BNB: med {st.median(pools):.2f} | p10 {pools[len(pools)//10]:.2f} "
          f"| p90 {pools[9*len(pools)//10]:.2f}")
    # lock_t == close_{t-1}? (timing model check)
    eq = tot = 0
    for a, b in zip(rounds, rounds[1:]):
        if b["epoch"] == a["epoch"] + 1:
            tot += 1
            eq += abs(b["lock"] - a["close"]) < 1e-9
    print(f"  lock(t)==close(t-1) on contiguous pairs: {eq}/{tot} "
          f"({eq/tot*100:.1f}%) — timing-model check")

    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    print("\n  DB tables:")
    for (name,) in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"):
        n = conn.execute(f"SELECT COUNT(*) FROM '{name}'").fetchone()[0]
        print(f"    {name:<24}{n:>8} rows")
    for q, lab in [
        ("SELECT COUNT(*), SUM(resolved) FROM pool_snapshots", "pool_snapshots (pre-lock)"),
    ]:
        try:
            t, r = conn.execute(q).fetchone()
            print(f"\n  {lab}: {t} total, {r or 0} resolved")
        except sqlite3.OperationalError:
            pass
    try:
        rows = conn.execute("SELECT COUNT(*), MIN(created_at), MAX(created_at) FROM "
                            "snipe_paper WHERE resolved=1 AND side!='SKIP' "
                            "AND outcome IN ('UP','DOWN')").fetchone()
        print(f"  snipe_paper resolved real picks: {rows[0]}")
    except sqlite3.OperationalError:
        print("  snipe_paper: table missing")
    conn.close()
    print("=" * 80)


if __name__ == "__main__":
    main()
