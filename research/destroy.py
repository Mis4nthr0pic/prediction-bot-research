"""
Adversarial self-check for any candidate rule that survives a sweep.
Assume it's a fluke; try to kill it. A candidate must survive ALL of:

  1. Quarter-split stability — ROI in each quarter of the window (a real edge
     shouldn't live in one lucky fortnight).
  2. Outlier dependence — drop the 5 most profitable bets; still +ROI?
  3. Bootstrap 95% CI on ROI/bet — lower bound above 0?
  4. Gas/realism stress — double gas, and a 1-tick adverse payout haircut
     (your own stake dilutes the winning side: payout recomputed with
     +0.002 BNB added to your side).
  5. Sign-flip placebo — the mirrored rule (opposite side) should be ~-ROI - rake,
     NOT also positive (if both sides look good, the test is broken).

Usage (from another script):
    from research.destroy import destroy
    destroy(rounds, bets, label="streak3_fade NEAR")
"""
import random
import statistics as st

from research.common import eval_bets, payout_mult, GAS_UNITS, FEE, BET_BNB


def _roi(rounds, bets, gas_mult=1.0, self_dilute=False):
    n = 0
    net = 0.0
    for i, side in bets:
        rd = rounds[i]
        n += 1
        gas = GAS_UNITS * gas_mult
        if side == rd["outcome"]:
            if self_dilute and rd["total"] > 0:
                win = (rd["bull"] if side == "UP" else rd["bear"]) + BET_BNB
                m = (rd["total"] + BET_BNB) * FEE / win
            else:
                m = payout_mult(rd, side)
            net += (m - 1) - gas
        else:
            net += -1.0 - gas
    return net / n * 100 if n else 0.0, n


def destroy(rounds, bets, label=""):
    print(f"\n  ╔═ DESTRUCTION TEST: {label} ({len(bets)} bets) ═╗")
    ok = True

    # 1. quarter splits
    cuts = [int(len(rounds) * q) for q in (0.25, 0.5, 0.75)]
    qrois = []
    for qi in range(4):
        lo = 0 if qi == 0 else cuts[qi - 1]
        hi = cuts[qi] if qi < 3 else len(rounds)
        sub = [(i, s) for i, s in bets if lo <= i < hi]
        roi, n = _roi(rounds, sub)
        qrois.append((roi, n))
    print("  1. quarters: " + " | ".join(f"Q{i+1} {r:+.1f}% (n={n})"
                                         for i, (r, n) in enumerate(qrois)))
    neg_q = sum(1 for r, n in qrois if n >= 20 and r < 0)
    if neg_q >= 2:
        ok = False
        print("     ✗ dies in ≥2 quarters — regime luck, not an edge")

    # 2. drop top-5 winners
    rets = []
    for i, side in bets:
        rd = rounds[i]
        rets.append(((payout_mult(rd, side) - 1) if side == rd["outcome"] else -1.0)
                    - GAS_UNITS)
    if len(rets) > 20:
        trimmed = sorted(rets)[:-5]
        troi = sum(trimmed) / len(trimmed) * 100
        print(f"  2. drop top-5 winners: ROI {troi:+.2f}%")
        if troi <= 0:
            ok = False
            print("     ✗ edge lives in 5 lucky payouts")

    # 3. bootstrap CI
    rng = random.Random(11)
    boots = []
    for _ in range(4000):
        s = [rets[rng.randrange(len(rets))] for _ in range(len(rets))]
        boots.append(sum(s) / len(s) * 100)
    boots.sort()
    lo95, hi95 = boots[100], boots[3899]
    print(f"  3. bootstrap ROI 95% CI: [{lo95:+.2f}%, {hi95:+.2f}%]")
    if lo95 <= 0:
        ok = False
        print("     ✗ CI includes 0 — not significant on its own bets")

    # 4. realism stress
    r2, _ = _roi(rounds, bets, gas_mult=2.0, self_dilute=True)
    print(f"  4. 2x gas + self-dilution: ROI {r2:+.2f}%")
    if r2 <= 0:
        ok = False
        print("     ✗ dies under realistic execution costs")

    # 5. placebo
    flip = [(i, "DOWN" if s == "UP" else "UP") for i, s in bets]
    rf, _ = _roi(rounds, flip)
    print(f"  5. sign-flip placebo: ROI {rf:+.2f}% (should be ≈ -ROI - rake)")
    if rf > 0:
        ok = False
        print("     ✗ mirrored rule ALSO positive — harness or data artifact")

    print(f"  ╚═ verdict: {'SURVIVES (still requires forward test)' if ok else 'DESTROYED'} ═╝")
    return ok
