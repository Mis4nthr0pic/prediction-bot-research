"""
THE DECISIVE TEST — every surviving question re-run on the extended ~110-day
window (rounds_ext.csv + rounds_cache), with the discovery month and the
extension months reported SEPARATELY:

  • Copy rule: bot #1's bet visible ≥3s before lock → copy its side at T-2s,
    paid final odds, net of our gas. Discovered at +5.91% (p≈0.06, n=1,047) on
    the May-June window. Pre-registered bar for the EXTENSION sample alone:
    ROI>0 with bootstrap CI excluding 0 (and we report the pooled result too).
  • H4 underdog bands at T-2s on the extension (out-of-discovery).
  • Bot #1 skill (win vs final-implied) per month — stationarity of the edge.

All rounds are validated (event-log sums must reproduce chain final pools);
non-validated rounds are EXCLUDED and counted.

    python3 -m research.h7_extended
"""
import csv
import gzip
import math
import random
import statistics as st
from collections import defaultdict

from research.common import ROOT, FEE, GAS_UNITS
from research.fetch_bets import ts_to_block, ANCH

BETS = ROOT / "research" / "bets.csv.gz"
EXT = ROOT / "research" / "rounds_ext.csv"
BOT1 = "0xc2fa81edf00a72dc05ae97ab1c381856b12e0491"
BLOCK_S = 0.45
DISCOVERY_FIRST = 478542          # epochs >= this were the discovery window


def payout(total, side_amt):
    return (total * FEE / side_amt) if side_amt > 0 and total > 0 else 1.94


def load_rounds_all():
    """epoch -> round dict with lock_ts, pools, outcome (cache + extension)."""
    out = {}
    with open(EXT) as f:
        for r in csv.DictReader(f):
            if r["outcome"] not in ("UP", "DOWN"):
                continue
            out[int(r["epoch"])] = {
                "lock_ts": int(r["lock_ts"]), "outcome": r["outcome"],
                "bull": float(r["bull"]), "bear": float(r["bear"]),
                "total": float(r["total"])}
    from research.common import load_rounds, load_lock_ts
    ts = load_lock_ts()
    for r in load_rounds():
        if r["epoch"] in ts:
            out[r["epoch"]] = {"lock_ts": ts[r["epoch"]][0],
                               "outcome": r["outcome"], "bull": r["bull"],
                               "bear": r["bear"], "total": r["total"]}
    return out


def boot_ci(rets, trials=3000, seed=17):
    rng = random.Random(seed)
    n = len(rets)
    out = sorted(st.mean([rets[rng.randrange(n)] for _ in range(n)]) * 100
                 for _ in range(trials))
    return out[int(trials * 0.025)], out[int(trials * 0.975)]


def main():
    anchors = []
    with open(ANCH) as f:
        for r in csv.DictReader(f):
            anchors.append((int(r["ts"]), int(r["block"])))
    anchors.sort()
    rounds = load_rounds_all()
    print("loading bet events...")
    by_epoch = defaultdict(list)
    seen = set()
    with gzip.open(BETS, "rt") as f:
        for r in csv.DictReader(f):
            if not r["epoch"].isdigit():     # repeated header from gzip append
                continue
            key = (r["epoch"], r["block"], r["side"], r["amount"], r["sender"])
            if key in seen:
                continue
            seen.add(key)
            by_epoch[int(r["epoch"])].append(
                (int(r["block"]), r["side"], float(r["amount"]),
                 r["sender"].lower()))
    del seen

    # validate + lock blocks
    val = {}
    lockblk = {}
    n_bad = 0
    for ep, evs in by_epoch.items():
        rd = rounds.get(ep)
        if not rd or rd["total"] <= 0:
            continue
        rb = sum(a for _, s, a, _ in evs if s == "UP")
        rr = sum(a for _, s, a, _ in evs if s == "DOWN")
        if abs(rb - rd["bull"]) >= 0.02 or abs(rr - rd["bear"]) >= 0.02:
            n_bad += 1
            continue
        val[ep] = sorted(evs)
        lockblk[ep] = ts_to_block(anchors, rd["lock_ts"])
    eps = sorted(val)
    ext_eps = [e for e in eps if e < DISCOVERY_FIRST]
    dis_eps = [e for e in eps if e >= DISCOVERY_FIRST]
    print("=" * 96)
    print(f"  H7 EXTENDED — {len(eps)} validated rounds "
          f"({len(ext_eps)} extension + {len(dis_eps)} discovery; "
          f"{n_bad} failed validation)")
    span_days = (rounds[eps[-1]]["lock_ts"] - rounds[eps[0]]["lock_ts"]) / 86400
    print(f"  span: {span_days:.0f} days")
    print("=" * 96)

    # ── copy rule ──
    def copy_rets(sub_eps):
        rets = []
        wins = 0
        for ep in sub_eps:
            rd = rounds[ep]
            mine = [(blk, s) for blk, s, a, snd in val[ep] if snd == BOT1]
            if not mine:
                continue
            blk, side = mine[-1]
            if (lockblk[ep] - blk) * BLOCK_S < 3:
                continue
            won = side == rd["outcome"]
            wins += won
            fside = rd["bull"] if side == "UP" else rd["bear"]
            rets.append(((payout(rd["total"], fside) - 1) if won else -1.0)
                        - GAS_UNITS)
        return rets, wins

    print("\n  ── COPY RULE (bot#1 visible ≥3s → copy at T-2s, final odds, our gas) ──")
    for lab, sub in (("EXTENSION (out-of-discovery)", ext_eps),
                     ("discovery month", dis_eps), ("pooled", eps)):
        rets, wins = copy_rets(sub)
        if not rets:
            print(f"  {lab}: no bets")
            continue
        n = len(rets)
        lo, hi = boot_ci(rets)
        z = st.mean(rets) / (st.pstdev(rets) / math.sqrt(n))
        p = 0.5 * math.erfc(z / math.sqrt(2))
        print(f"  {lab:<28} n={n:>5} win {wins/n*100:5.1f}% "
              f"ROI {st.mean(rets)*100:+6.2f}% CI95 [{lo:+6.2f},{hi:+6.2f}] "
              f"p={p:.4f}")

    # ── bot #1 presence + skill per ~month ──
    print("\n  ── BOT #1 skill (win vs final-implied) by 30-day block ──")
    blocks = defaultdict(list)
    t0 = rounds[eps[0]]["lock_ts"]
    for ep in eps:
        rd = rounds[ep]
        mine = [(blk, s) for blk, s, a, snd in val[ep] if snd == BOT1]
        if not mine:
            continue
        side = mine[-1][1]
        won = side == rd["outcome"]
        fsh = (rd["bull"] if side == "UP" else rd["bear"]) / rd["total"]
        blocks[int((rd["lock_ts"] - t0) // (30 * 86400))].append((won, fsh))
    for b in sorted(blocks):
        g = blocks[b]
        n = len(g)
        w = sum(x for x, _ in g)
        impl = st.mean(f for _, f in g)
        z = (w - n * impl - 0.5) / math.sqrt(max(n * impl * (1 - impl), 1e-9))
        print(f"  month {b+1}: n={n:>5} win {w/n*100:5.1f}% implied {impl*100:5.1f}% "
              f"skill {(w/n-impl)*100:+5.1f}pts (z={z:+.2f})")

    # ── H4 bands on the extension only ──
    print("\n  ── UNDERDOG BANDS @T-2s — EXTENSION ONLY (out-of-discovery) ──")
    for lo_b, hi_b, lab in [(0.0, 0.5, "any underdog"), (0.35, 0.48, "35-48"),
                            (0.20, 0.35, "20-35 deep")]:
        rets = []
        wins = 0
        for ep in ext_eps:
            rd = rounds[ep]
            cb = lockblk[ep] - int(2 / BLOCK_S)
            pb = sum(a for blk, s, a, _ in val[ep] if s == "UP" and blk <= cb)
            pr = sum(a for blk, s, a, _ in val[ep] if s == "DOWN" and blk <= cb)
            tot = pb + pr
            if tot <= 0.05:
                continue
            side = "UP" if pb < pr else "DOWN"
            sh = min(pb, pr) / tot
            if not (lo_b <= sh < hi_b):
                continue
            won = side == rd["outcome"]
            wins += won
            fside = rd["bull"] if side == "UP" else rd["bear"]
            rets.append(((payout(rd["total"], fside) - 1) if won else -1.0)
                        - GAS_UNITS)
        if rets:
            n = len(rets)
            lo, hi = boot_ci(rets)
            print(f"  {lab:<14} n={n:>5} win {wins/n*100:5.1f}% "
                  f"ROI {st.mean(rets)*100:+6.2f}% CI95 [{lo:+6.2f},{hi:+6.2f}]")
    print("=" * 96)


if __name__ == "__main__":
    main()
