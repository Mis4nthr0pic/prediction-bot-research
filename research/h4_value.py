"""
H4 (honest) — value rules on PERSISTED pre-lock reconstructions, with the
statistics done right:

  • VALIDATED rounds only (event-log sum == chain final pool). Unvalidated
    reconstructions have missing bets => fake underdog mispricing.
  • Significance = Monte-Carlo of the ACTUAL strategy net vs the random-side
    null at real final odds (the same standard as the H1 battery), plus a
    bootstrap CI on ROI/bet. Win%-vs-50% is meaningless for underdog books.
  • Sensitivity: results shown for validated vs all rounds, and per cutoff.
  • If bot #1's picks are cached (research/bot1_txs.csv), tests the value rule
    conditioned on "bot1 is in this round on the same side" — decide-time
    observable ONLY if you can see its bet before lock (it bets ~T-1s, so
    treat as DIAGNOSTIC, not deployable).

    python3 -m research.h4_value
"""
import csv
import math
import random
import statistics as st

from research.common import ROOT, FEE, GAS_UNITS, bh_fdr

PRELOCK = ROOT / "research" / "prelock.csv"
BOT1 = ROOT / "research" / "bot1_txs.csv"
CUTOFFS = ["2.0", "3.0", "5.0"]


def load():
    rows = []
    with open(PRELOCK) as f:
        for r in csv.DictReader(f):
            d = {"epoch": int(r["epoch"]), "outcome": r["outcome"],
                 "validated": int(r["validated"]),
                 "fb": float(r["final_bull"]), "fr": float(r["final_bear"])}
            for c in CUTOFFS:
                d[f"pb{c}"] = float(r[f"pre_bull_{c}"])
                d[f"pr{c}"] = float(r[f"pre_bear_{c}"])
            rows.append(d)
    rows.sort(key=lambda d: d["epoch"])
    return rows


def payout(ft, side_amt):
    return (ft * FEE / side_amt) if side_amt > 0 and ft > 0 else 1.94


def returns_for(rows, cutoff, lo, hi):
    """Bet the pre-lock underdog when its share is in [lo,hi); paid final odds."""
    rets, picks = [], []
    for d in rows:
        pb, pr = d[f"pb{cutoff}"], d[f"pr{cutoff}"]
        pt = pb + pr
        if pt < 0.05:
            continue
        side = "UP" if pb < pr else "DOWN"
        sh = (pb if side == "UP" else pr) / pt
        if not (lo <= sh < hi):
            continue
        ft = d["fb"] + d["fr"]
        fside = d["fb"] if side == "UP" else d["fr"]
        won = side == d["outcome"]
        rets.append(((payout(ft, fside) - 1) if won else -1.0) - GAS_UNITS)
        picks.append((d, side))
    return rets, picks


def mc_p(picks, actual_net, trials=4000, seed=5):
    rng = random.Random(seed)
    ge = 0
    pre = []
    for d, _ in picks:
        ft = d["fb"] + d["fr"]
        pre.append((payout(ft, d["fb"]), payout(ft, d["fr"]), d["outcome"]))
    for _ in range(trials):
        tot = 0.0
        for pu, pd, out in pre:
            if rng.random() < 0.5:
                tot += (pu - 1 - GAS_UNITS) if out == "UP" else (-1 - GAS_UNITS)
            else:
                tot += (pd - 1 - GAS_UNITS) if out == "DOWN" else (-1 - GAS_UNITS)
        if tot >= actual_net:
            ge += 1
    return max(ge, 1) / trials


def boot_ci(rets, trials=4000, seed=9):
    rng = random.Random(seed)
    out = []
    for _ in range(trials):
        s = [rets[rng.randrange(len(rets))] for _ in range(len(rets))]
        out.append(sum(s) / len(s) * 100)
    out.sort()
    return out[int(trials * 0.025)], out[int(trials * 0.975)]


def main():
    rows = load()
    val = [d for d in rows if d["validated"]]
    print("=" * 96)
    print(f"  H4 VALUE ON HONEST PRE-LOCK DATA — {len(rows)} rounds "
          f"({len(val)} validated, {len(rows)-len(val)} with incomplete logs)")
    print("=" * 96)

    bot1 = {}
    if BOT1.exists():
        with open(BOT1) as f:
            for r in csv.DictReader(f):
                bot1[int(r["epoch"])] = r["side"]

    bands = [(0.0, 0.50, "any underdog"), (0.35, 0.48, "35-48 band"),
             (0.42, 0.50, "42-50 band"), (0.20, 0.35, "20-35 deep dog")]
    for tag, data in (("VALIDATED-ONLY", val), ("all rounds (incl. suspect)", rows)):
        print(f"\n  ── {tag} ──")
        print(f"  {'cutoff':<8}{'band':<16}{'n':>5}{'win%':>7}{'ROI':>8}"
              f"{'CI95':>18}{'p(MC)':>8}")
        cells = []
        for c in CUTOFFS:
            for lo, hi, lab in bands:
                rets, picks = returns_for(data, c, lo, hi)
                if len(rets) < 30:
                    continue
                n = len(rets)
                wr = sum(1 for r in rets if r > 0) / n * 100
                roi = sum(rets) / n * 100
                clo, chi = boot_ci(rets)
                p = mc_p(picks, sum(rets))
                cells.append((c, lab, n, wr, roi, clo, chi, p))
        adj = bh_fdr([x[7] for x in cells])
        for (c, lab, n, wr, roi, clo, chi, p), a in zip(cells, adj):
            mark = " <== significant" if a < 0.05 and roi > 0 else ""
            print(f"  T-{c:<6}{lab:<16}{n:>5}{wr:>6.1f}%{roi:>+7.2f}%"
                  f"  [{clo:+6.2f},{chi:+6.2f}]{p:>8.3f}{mark}  (p.adj {a:.3f})")

    # diagnostic: bot1-coattail on validated rounds
    if bot1:
        print(f"\n  ── DIAGNOSTIC: ride bot #1 (same side) on validated rounds ──")
        for c in ["2.0"]:
            rets = []
            wr = 0
            for d in val:
                side = bot1.get(d["epoch"])
                if not side:
                    continue
                ft = d["fb"] + d["fr"]
                fside = d["fb"] if side == "UP" else d["fr"]
                won = side == d["outcome"]
                rets.append(((payout(ft, fside) - 1) if won else -1.0) - GAS_UNITS)
                wr += won
            if rets:
                n = len(rets)
                clo, chi = boot_ci(rets)
                print(f"  n={n} win {wr/n*100:.1f}% ROI {sum(rets)/n*100:+.2f}% "
                      f"CI95 [{clo:+.2f},{chi:+.2f}]  "
                      f"(NOT deployable: it bets ~T-1s — diagnostic only)")
    print("\n  Deploy bar: VALIDATED-ONLY, p.adj<0.05, CI excludes 0, n≥150, at T-2/T-3s.")
    print("=" * 96)


if __name__ == "__main__":
    main()
