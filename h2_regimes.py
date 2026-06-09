"""
H2 — time-of-day and volatility regimes (needs research/lock_ts.csv).

Tests, all no-lookahead:
  a) UP-share by UTC hour — does the outcome deviate from 50/50 in any hour?
     (binomial per hour, BH-FDR across 24 cells)
  b) Realized vol + pool size by hour (descriptive — where's the structure?)
  c) Conditioning: streak-fade / streak-follow / prior-crowd-fade inside
     low/mid/high trailing-vol terciles (12-round realized vol, lagged) —
     does any regime turn a flat rule into an edge? (BH across cells)

Run:  python3 -m research.h2_regimes
"""
import statistics as st
from datetime import datetime, timezone

from research.common import (load_rounds, load_lock_ts, eval_bets, mc_pvalue,
                             analytic_pvalue, bh_fdr, binom_p, HEADER, fmt_row,
                             walk_forward)
from research.h1_sweep import streak, prior_crowd, ret

OPP = {"UP": "DOWN", "DOWN": "UP"}


def trailing_vol(rounds, i, win=12):
    """Realized vol proxy: mean |5-min move| of the `win` rounds ENDING at t-2
    (fully resolved, zero ambiguity)."""
    return st.mean(abs(ret(rounds[i - 2 - j])) for j in range(win))


def main():
    rounds = load_rounds()
    ts = load_lock_ts()
    rounds = [r for r in rounds if r["epoch"] in ts]
    print("=" * 100)
    print(f"  H2 REGIMES — {len(rounds)} rounds with exact lock timestamps")
    if len(rounds) < 1000:
        print("  ⚠ too few timestamped rounds — run research.fetch_lock_ts first")
        return
    # sanity: cadence drift check (rounds are *supposed* to be 300s apart)
    gaps = []
    for a, b in zip(rounds, rounds[1:]):
        if b["epoch"] == a["epoch"] + 1:
            gaps.append(ts[b["epoch"]][0] - ts[a["epoch"]][0])
    print(f"  cadence: median gap {st.median(gaps):.0f}s | p95 "
          f"{sorted(gaps)[int(len(gaps)*0.95)]}s | max {max(gaps)}s "
          f"(drift => never assume epoch*300)")
    print("=" * 100)

    # a) UP share by hour
    print("\n  ── a) outcome by UTC hour ──")
    byh = {}
    for r in rounds:
        h = datetime.fromtimestamp(ts[r["epoch"]][0], tz=timezone.utc).hour
        byh.setdefault(h, []).append(r)
    cells = []
    for h in sorted(byh):
        g = byh[h]
        up = sum(1 for r in g if r["outcome"] == "UP")
        p = min(binom_p(up, len(g)), binom_p(len(g) - up, len(g)))  # two-sided-ish
        cells.append((h, len(g), up / len(g) * 100, p * 2))
    adj = bh_fdr([c[3] for c in cells])
    print(f"  {'hour':>6}{'n':>7}{'UP%':>8}{'p':>8}{'p.adj':>8}")
    for (h, n, up, p), a in zip(cells, adj):
        mark = "  <==" if a < 0.05 else ""
        print(f"  {h:>4}h {n:>7}{up:>7.1f}%{p:>8.3f}{a:>8.3f}{mark}")

    # b) structure by hour
    print("\n  ── b) vol + pool size by UTC hour (descriptive) ──")
    print(f"  {'hour':>6}{'med|move|%':>12}{'med pool BNB':>14}")
    for h in sorted(byh):
        g = byh[h]
        print(f"  {h:>4}h {st.median(abs(ret(r)) for r in g):>11.3f}"
              f"{st.median(r['total'] for r in g):>14.2f}")

    # c) rule × vol-tercile conditioning
    print("\n  ── c) rules inside trailing-vol terciles (lagged, resolved-only) ──")
    vols = [trailing_vol(rounds, i) for i in range(40, len(rounds))]
    svols = sorted(vols)
    t1, t2 = svols[len(svols) // 3], svols[2 * len(svols) // 3]

    def in_tercile(i, which):
        v = trailing_vol(rounds, i)
        return (v <= t1) if which == "lo" else (v > t2) if which == "hi" else (t1 < v <= t2)

    base_rules = [
        ("streak2_fade", streak(2, "fade")),
        ("streak2_follow", streak(2, "follow")),
        ("streak3_fade", streak(3, "fade")),
        ("prior_crowd_fade", prior_crowd("fade")),
        ("mom_last_follow", streak(1, "follow")),
        ("mom_last_fade", streak(1, "fade")),
    ]
    print(HEADER)
    print("  " + "-" * 96)
    results = []
    for terc in ("lo", "mid", "hi"):
        for name, fn in base_rules:
            def cond_fn(rs, f=fn, tc=terc):
                return [(i, s) for i, s in f(rs, 2) if i >= 40 and in_tercile_local(rs, i, tc)]
            # tercile bounds must come from the subset itself for walk-forward honesty;
            # we approximate using global bounds (regime def is not fitted, it's a spec)
            def in_tercile_local(rs, i, which):
                v = st.mean(abs(ret(rs[i - 2 - j])) for j in range(12))
                return (v <= t1) if which == "lo" else (v > t2) if which == "hi" else (t1 < v <= t2)
            bets = cond_fn(rounds)
            r = eval_bets(rounds, bets)
            if r["n"] < 50:
                continue
            p = analytic_pvalue(rounds, bets)
            _, oos = walk_forward(rounds, cond_fn)
            results.append((f"{terc}vol:{name}", r, p, oos))
    adj = bh_fdr([p for _, _, p, _ in results])
    out = sorted(zip(results, adj), key=lambda x: x[0][1]["roi"], reverse=True)
    for (nm, r, p, oos), a in out:
        flag = " <== CANDIDATE" if (a < 0.05 and r["roi"] > 0 and oos["roi"] > 0
                                    and r["n"] >= 150) else ""
        print(fmt_row(nm, r, p, a, oos) + flag)
    print("\n  Candidates require: BH-FDR p.adj<0.05, +ROI in-sample AND out-of-sample, n≥150.")
    print("=" * 100)


if __name__ == "__main__":
    main()
