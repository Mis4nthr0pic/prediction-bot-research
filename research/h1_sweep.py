"""
H1 — systematic NO-LOOKAHEAD feature sweep over the 9,845-round cache.

Information-timing model (stated per the brief):
  Betting on round t closes at lock(t). At the realistic bet point (~T-2s):
    • Rounds ≤ t-2 are fully RESOLVED (outcome + final pool).        [STRICT]
    • Round t-1 closes at the same moment t locks, but the live spot at T-2s
      ≈ close(t-1) within ~2s of drift, so outcome(t-1)/move(t-1) are knowable
      *approximately*. We test that mode separately and report how often the
      t-1 move is so small (<0.02%) that the 2s proxy could mis-sign it. [NEAR]
    • Round t-1's FINAL POOL froze at lock(t-1), 5 minutes before our bet —
      prior-round pool features are fully visible in BOTH modes.
  Decisions never touch round t's own pool/prices. Payouts are the realized
  final odds net of 3% fee + gas (what you'd actually be paid).

Run:  python3 -m research.h1_sweep
"""
import statistics as st

from research.common import (load_rounds, eval_bets, mc_pvalue, analytic_pvalue,
                             bh_fdr, walk_forward, HEADER, fmt_row)


def ret(rd):
    return (rd["close"] - rd["lock"]) / rd["lock"] * 100 if rd["lock"] > 0 else 0.0


def bull_share(rd):
    return rd["bull"] / rd["total"] if rd["total"] > 0 else 0.5


OPP = {"UP": "DOWN", "DOWN": "UP"}


# ── rule factory ─────────────────────────────────────────────────
# Each rule: fn(rounds, L) -> [(i, side)] where L = lag of the most recent
# usable round (1=NEAR, 2=STRICT). Warmup skips the first 30 rounds.

def streak(k, mode):
    def fn(rounds, L):
        bets = []
        for i in range(30, len(rounds)):
            outs = [rounds[i - L - j]["outcome"] for j in range(k)]
            if len(set(outs)) != 1:
                continue
            side = outs[0] if mode == "follow" else OPP[outs[0]]
            bets.append((i, side))
        return bets
    return fn


def momentum(m, mode):
    """Sign of the price change over the last m usable rounds."""
    def fn(rounds, L):
        bets = []
        for i in range(30, len(rounds)):
            a, b = rounds[i - L - m + 1], rounds[i - L]
            mv = b["close"] - a["lock"]
            if mv == 0:
                continue
            side = "UP" if mv > 0 else "DOWN"
            bets.append((i, side if mode == "follow" else OPP[side]))
        return bets
    return fn


def big_move(thresh, mode):
    """Last usable round moved ≥ thresh% — follow or fade it."""
    def fn(rounds, L):
        bets = []
        for i in range(30, len(rounds)):
            r1 = ret(rounds[i - L])
            if abs(r1) < thresh:
                continue
            side = "UP" if r1 > 0 else "DOWN"
            bets.append((i, side if mode == "follow" else OPP[side]))
        return bets
    return fn


def zscore_move(z_lo, mode, win=12):
    """Last usable round's move is a ≥z_lo-sigma outlier vs the prior `win`
    rounds' |moves| — fade or follow."""
    def fn(rounds, L):
        bets = []
        for i in range(40, len(rounds)):
            hist = [abs(ret(rounds[i - L - 1 - j])) for j in range(win)]
            sd = st.pstdev(hist) or 1e-9
            mu = st.mean(hist)
            r1 = ret(rounds[i - L])
            if abs(r1) < mu + z_lo * sd:
                continue
            side = "UP" if r1 > 0 else "DOWN"
            bets.append((i, side if mode == "follow" else OPP[side]))
        return bets
    return fn


def prior_crowd(mode, min_skew=0.5):
    """Bet with/against the side the PREVIOUS round's crowd favored (its final
    pool is fully visible). min_skew filters to lopsided prior crowds."""
    def fn(rounds, L):
        bets = []
        for i in range(30, len(rounds)):
            sh = bull_share(rounds[i - 1])      # pool of t-1 visible in both modes
            fav = "UP" if sh > 0.5 else "DOWN"
            if max(sh, 1 - sh) < min_skew:
                continue
            bets.append((i, fav if mode == "follow" else OPP[fav]))
        return bets
    return fn


def crowd_result(mode):
    """Condition on whether the prior usable round's crowd was RIGHT.
    mode='right_follow': crowd was right → follow that outcome next round, etc."""
    cond, act = mode.split("_")
    def fn(rounds, L):
        bets = []
        for i in range(30, len(rounds)):
            rd = rounds[i - L]
            fav = "UP" if bull_share(rd) > 0.5 else "DOWN"
            right = (fav == rd["outcome"])
            if (cond == "right") != right:
                continue
            side = rd["outcome"] if act == "follow" else OPP[rd["outcome"]]
            bets.append((i, side))
        return bets
    return fn


def pool_size(mode, q=0.25):
    """Prior round's pool unusually small/big vs trailing median → follow/fade
    last outcome. (Tests 'thin crowd rounds behave differently'.)"""
    which, act = mode.split("_")
    def fn(rounds, L):
        bets = []
        for i in range(40, len(rounds)):
            hist = sorted(rounds[i - 2 - j]["total"] for j in range(20))  # excl. i-1 itself
            lo, hi = hist[int(20 * q)], hist[int(20 * (1 - q))]
            tot = rounds[i - 1]["total"]
            if which == "small" and tot > lo:
                continue
            if which == "big" and tot < hi:
                continue
            out = rounds[i - L]["outcome"]
            bets.append((i, out if act == "follow" else OPP[out]))
        return bets
    return fn


def interaction(mode):
    """Selective-fading interactions: prior crowd skew × current streak.
    'heavy_with_streak': crowd ≥60% on the streak side last round AND streak ≥2
    → fade/follow the streak."""
    act = mode.split("_")[-1]
    def fn(rounds, L):
        bets = []
        for i in range(30, len(rounds)):
            o1, o2 = rounds[i - L]["outcome"], rounds[i - L - 1]["outcome"]
            if o1 != o2:                                  # need a 2-streak
                continue
            sh = bull_share(rounds[i - 1])
            crowd_side = "UP" if sh > 0.5 else "DOWN"
            heavy = max(sh, 1 - sh) >= 0.60
            if not (heavy and crowd_side == o1):          # crowd piled on the streak
                continue
            bets.append((i, o1 if act == "follow" else OPP[o1]))
        return bets
    return fn


def build_battery():
    rules = []
    for k in (1, 2, 3, 4, 5):
        rules.append((f"streak{k}_follow", streak(k, "follow")))
        rules.append((f"streak{k}_fade", streak(k, "fade")))
    for m in (3, 6, 12):
        rules.append((f"mom{m}_follow", momentum(m, "follow")))
        rules.append((f"mom{m}_fade", momentum(m, "fade")))
    for t in (0.1, 0.3):
        rules.append((f"bigmove{t}_follow", big_move(t, "follow")))
        rules.append((f"bigmove{t}_fade", big_move(t, "fade")))
    for z in (1.5, 2.5):
        rules.append((f"z{z}_follow", zscore_move(z, "follow")))
        rules.append((f"z{z}_fade", zscore_move(z, "fade")))
    for ms, tag in ((0.5, ""), (0.6, "60"), (0.65, "65")):
        rules.append((f"prior_crowd{tag}_follow", prior_crowd("follow", ms)))
        rules.append((f"prior_crowd{tag}_fade", prior_crowd("fade", ms)))
    for m in ("right_follow", "right_fade", "wrong_follow", "wrong_fade"):
        rules.append((f"crowd_{m}", crowd_result(m)))
    for m in ("small_follow", "small_fade", "big_follow", "big_fade"):
        rules.append((f"pool_{m}", pool_size(m)))
    for m in ("heavystreak_follow", "heavystreak_fade"):
        rules.append((f"ix_{m}", interaction(m)))
    return rules


def main():
    rounds = load_rounds()
    n = len(rounds)
    up = sum(1 for r in rounds if r["outcome"] == "UP")
    print("=" * 100)
    print(f"  H1 FEATURE SWEEP — {n} rounds, epochs {rounds[0]['epoch']}–{rounds[-1]['epoch']}"
          f" | base UP {up/n*100:.2f}%")
    # how trustworthy is the NEAR mode's t-1 proxy?
    tiny = sum(1 for r in rounds if abs(ret(r)) < 0.02)
    print(f"  NEAR-mode caveat: {tiny/n*100:.1f}% of rounds move <0.02% "
          f"(t-1 sign could flip in the last 2s on those)")
    print("=" * 100)

    battery = build_battery()
    for L, label in ((2, "STRICT (features from rounds ≤ t-2 — zero ambiguity)"),
                     (1, "NEAR (assumes T-2s spot proxies round t-1 — standard backtest mode)")):
        print(f"\n  ── mode: {label} ──")
        print(HEADER)
        print("  " + "-" * 96)
        results = []
        for name, fn in battery:
            bets = fn(rounds, L)
            r = eval_bets(rounds, bets)
            if r["n"] < 30:
                continue
            p = analytic_pvalue(rounds, bets)
            _, oos = walk_forward(rounds, lambda rs, f=fn: f(rs, L))
            results.append((name, fn, r, p, oos))
        adj = bh_fdr([p for _, _, _, p, _ in results])
        results = [(nm, fn, r, p, a, oos)
                   for (nm, fn, r, p, oos), a in zip(results, adj)]
        results.sort(key=lambda x: x[2]["roi"], reverse=True)
        for nm, fn, r, p, a, oos in results:
            cand = (a < 0.05 and r["roi"] > 0 and oos["roi"] > 0 and r["n"] >= 150)
            flag = ""
            if cand:   # confirm with the exact Monte-Carlo null before flagging
                pmc = mc_pvalue(rounds, fn(rounds, L), trials=4000)
                flag = (f" <== CANDIDATE (MC p={pmc:.4f})" if pmc < 0.05
                        else f"  [failed MC confirm p={pmc:.3f}]")
            print(fmt_row(nm, r, p, a, oos) + flag)
        results = [(nm, r, p, a, oos) for nm, fn, r, p, a, oos in results]
        sig = [x for x in results if x[3] < 0.05 and x[1]["roi"] > 0 and x[4]["roi"] > 0]
        print(f"\n  battery size {len(results)} | BH-FDR<0.05 with +ROI in AND out of sample: "
              f"{len(sig)}")
    print("\n  p = Monte-Carlo vs random side on the same rounds at real odds; "
          "p.adj = Benjamini-Hochberg across the battery.")
    print("  OOS = last 40% of the window. A real edge must be positive in BOTH "
          "columns with p.adj<0.05 and n≥150.")
    print("=" * 100)


if __name__ == "__main__":
    main()
