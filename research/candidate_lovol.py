"""
Candidate under interrogation: FOLLOW the last fully-resolved round's direction
when trailing realized vol is LOW (bottom tercile of 12-round mean |move|).

Found by h2_regimes part (c): n=3269, 52.6%, +1.13%, p.adj=0.029, OOS +6.87%.
That screen had one soft spot: tercile cutoffs were computed on the FULL sample.
This script assumes the candidate is FAKE and runs every kill-test we have:

  1. HONEST walk-forward — cutoff estimated on train (60%) only, applied
     causally to test (40%). Also an expanding-window version (cutoff from all
     data before t — fully causal, deployable form).
  2. Parameter-robustness grid — vol windows {8,12,16,20} × quantiles
     {0.25,0.33,0.40} × {STRICT,NEAR}. A real effect is a plateau, not a spike.
  3. destroy.py battery — quarters, drop-top-5, bootstrap CI, 2x gas +
     self-dilution, sign-flip placebo.
  4. Mechanism — is the win% edge or a payout edge? avg payout on wins,
     crowd share of the followed side (is 'follow' secretly the underdog?).
  5. Week-by-week ROI timeline (stationarity).

    python3 -m research.candidate_lovol
"""
import statistics as st

from research.common import (load_rounds, eval_bets, mc_pvalue, payout_mult,
                             walk_forward)
from research.destroy import destroy


def ret(rd):
    return (rd["close"] - rd["lock"]) / rd["lock"] * 100 if rd["lock"] > 0 else 0.0


def make_rule(win, q, L):
    """lovol momentum-follow with CAUSAL expanding-quantile cutoff: vol cutoff
    at round t = q-quantile of trailing vols seen so far (no future info)."""
    def fn(rounds, _L=None):
        bets = []
        vols_seen = []
        warm = max(40, win + L + 2)
        # precompute per-round trailing vol
        tv = [None] * len(rounds)
        for i in range(warm, len(rounds)):
            tv[i] = st.mean(abs(ret(rounds[i - L - 1 - j])) for j in range(win))
        for i in range(warm, len(rounds)):
            v = tv[i]
            if len(vols_seen) >= 300:                 # need a stable quantile
                svols = sorted(vols_seen)
                cut = svols[int(len(svols) * q)]
                if v <= cut:
                    bets.append((i, rounds[i - L]["outcome"]))
            vols_seen.append(v)
        return bets
    return fn


def main():
    rounds = load_rounds()
    print("=" * 96)
    print("  CANDIDATE INTERROGATION — lovol momentum-follow")
    print("=" * 96)

    # ── 1. honest causal version (expanding quantile) ──
    print("\n  ── 1. CAUSAL (expanding-window cutoff — the deployable form) ──")
    for L, lab in ((2, "STRICT"), (1, "NEAR")):
        fn = make_rule(12, 1 / 3, L)
        bets = fn(rounds)
        r = eval_bets(rounds, bets)
        p = mc_pvalue(rounds, bets, trials=4000)
        tr, te = walk_forward(rounds, fn)
        print(f"  {lab}: n={r['n']} win {r['win_pct']:.1f}% ROI {r['roi']:+.2f}% "
              f"p={p:.4f} | train {tr['roi']:+.2f}% (n={tr['n']}) "
              f"test {te['roi']:+.2f}% (n={te['n']})")

    # ── 2. parameter robustness ──
    print("\n  ── 2. ROBUSTNESS GRID (causal, STRICT) — ROI/bet | n ──")
    print(f"  {'':>8}" + "".join(f"q={q:<11}" for q in (0.25, 1 / 3, 0.40)))
    for win in (8, 12, 16, 20):
        cells = []
        for q in (0.25, 1 / 3, 0.40):
            r = eval_bets(rounds, make_rule(win, q, 2)(rounds))
            cells.append(f"{r['roi']:+.2f}%|{r['n']:<5}")
        print(f"  win={win:<3} " + "  ".join(f"{c:<12}" for c in cells))

    # ── 3. destruction battery on the headline causal rule ──
    fn = make_rule(12, 1 / 3, 2)
    bets = fn(rounds)
    destroy(rounds, bets, label="lovol12 q33 momfollow STRICT causal")

    # ── 4. mechanism ──
    print("\n  ── 4. MECHANISM ──")
    win_pays, shares = [], []
    for i, side in bets:
        rd = rounds[i]
        if rd["total"] > 0:
            sh = (rd["bull"] if side == "UP" else rd["bear"]) / rd["total"]
            shares.append(sh)
        if side == rd["outcome"]:
            win_pays.append(payout_mult(rd, side))
    r = eval_bets(rounds, bets)
    print(f"  followed side's FINAL pool share: median {st.median(shares)*100:.1f}% "
          f"(if >50%, we're betting the favorite at <2x)")
    print(f"  avg payout on wins {st.mean(win_pays):.3f}x | win% {r['win_pct']:.2f}% "
          f"=> EV check {r['win_pct']/100*st.mean(win_pays)-1:+.4f}/bet")

    # ── 5. weekly timeline ──
    print("\n  ── 5. WEEKLY ROI (2016 rounds/week) ──")
    for w in range(5):
        lo, hi = w * 2016, min((w + 1) * 2016, len(rounds))
        sub = [(i, s) for i, s in bets if lo <= i < hi]
        rr = eval_bets(rounds, sub)
        if rr["n"]:
            print(f"  week {w+1}: n={rr['n']:>4} win {rr['win_pct']:5.1f}% "
                  f"ROI {rr['roi']:+6.2f}%")
    print("=" * 96)


if __name__ == "__main__":
    main()
